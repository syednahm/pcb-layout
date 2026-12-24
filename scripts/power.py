"""Measure the voltage drop of every power path in the plan on the copper that is really there.

pcb power BOARD --plan PLAN.md           every row of the plan's Power paths table
pcb power BOARD --plan PLAN.md --between "U4.9 > L1.1" --amps 3      any two sets of pads, for finding where a path loses

BOARD is a .kicad_pcb file or live:PROJECT_FOLDER, and is never changed. Pours, tracks, pads and vias on all layers count, so a narrow
neck or a missing via shows up. Fuses, switches and connectors in the path are not included. OVER breaks the plan.
"open" means the copper does not join yet. "At the pins" is the loss in the first 1.5 mm at each end.
"""
import argparse
import math
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pcbnew
import wx

from closeup import load, mm
from plan import Plan, number, optional
from solve_copper import solve

PLATING = .02  # mm of copper in a hole. Fabricators usually promise 18 to 25 µm


def resistivity(celsius):
    return 1.724e-5 * (1 + .00393 * (celsius - 20))  # ohm mm


def pads_of(board, names):
    found = []
    for name in names.split():
        ref, _, n = name.partition(".")
        part = board.FindFootprintByReference(ref)
        pads = [p for p in part.Pads() if p.GetNumber() == n] if part else []
        if not pads:
            raise SystemExit(f"No pad {name}")
        found += pads
    return found


def job(board, plan, start, end, step=.1):
    """The copper of one net as numbers for the solver, or None when it does not join the two ends."""
    a, b = pads_of(board, start), pads_of(board, end)
    nets = {p.GetNetname() for p in a + b}
    if len(nets) != 1:
        raise SystemExit(f"{start} and {end} are on different nets: {sorted(nets)}")
    net, rho = nets.pop(), resistivity(plan.setting("Copper temperature C", 85))
    stack, _ = plan.copper()
    layers, area, copper = [], 0, []
    ids = [board.GetLayerID(name) for name, _, _ in stack]
    rings = lambda shapes, i: [[(mm(q.x), mm(q.y)) for q in (r.CPoint(k) for k in range(r.PointCount()))]
                               for r in [shapes.Outline(i)] + [shapes.Hole(i, h) for h in range(shapes.HoleCount(i))]]
    for (_, thick, _), layer in zip(stack, ids):
        shapes = pcbnew.SHAPE_POLY_SET()
        for item in [*board.GetPads(), *board.GetTracks()]:
            if item.GetNetname() == net and item.IsOnLayer(layer):
                item.TransformShapeToPolygon(shapes, layer, 0, pcbnew.FromMM(.005), pcbnew.ERROR_INSIDE)
        for zone in board.Zones():
            if zone.GetNetname() == net and zone.IsOnLayer(layer) and zone.HasFilledPolysForLayer(layer):
                shapes.Append(zone.GetFilledPolysList(layer))
        shapes.Simplify()
        copper.append(shapes)
        area += mm(mm(shapes.Area()))
        layers.append({"sheet": 1000 * rho / thick, "shapes": [rings(shapes, i) for i in range(shapes.OutlineCount())]})
    holes = [(t.GetPosition(), t.GetDrillValue()) for t in board.GetTracks()
             if isinstance(t, pcbnew.PCB_VIA) and t.GetNetname() == net]
    holes += [(p.GetPosition(), p.GetDrillSize().x) for p in board.GetPads() if p.GetNetname() == net and p.GetDrillSize().x]
    group = {(n, i): (n, i) for n, shapes in enumerate(copper) for i in range(shapes.OutlineCount())}

    def root(piece):
        while group[piece] != piece:
            piece = group[piece]
        return piece

    def under(point, where):  # the separate pieces of copper this point lies on
        return [(n, i) for n in where for i in range(copper[n].OutlineCount()) if copper[n].Contains(point, i)]

    links = []
    for at, drill in holes:  # a point on the hole's rim, because some shapes leave the hole itself out
        joined = under(pcbnew.VECTOR2I(at.x + drill // 2 + pcbnew.FromMM(.05), at.y), range(len(stack)))
        for one, two in zip(joined, joined[1:]):
            group[root(two)] = root(one)
            size = max(mm(drill), .1) + PLATING
            links.append([mm(at.x), mm(at.y), one[0], two[0],
                          1000 * rho * (stack[two[0]][2] - stack[one[0]][2]) / (math.pi * size * PLATING)])
    side = lambda p: next(n for n, layer in enumerate(ids) if p.IsOnLayer(layer))
    # The solver's grid bridges gaps under 0.1 mm, so whether the pads are joined at all is decided on the exact shapes.
    if len({root(piece) for p in a + b for piece in under(p.GetPosition(), [side(p)])}) != 1:
        return None
    ends = [[], []]
    for pads, found in zip((a, b), ends):
        for p in pads:
            shape = pcbnew.SHAPE_POLY_SET()
            p.TransformShapeToPolygon(shape, ids[side(p)], 0, pcbnew.FromMM(.005), pcbnew.ERROR_INSIDE)
            found += [[side(p), rings(shape, i)] for i in range(shape.OutlineCount())]
    return {"step": step if area < 2500 else .2 if area < 12000 else .5, "layers": layers, "links": links,
            "from": ends[0], "to": ends[1]}


def warmth(volts, celsius=85):
    """How far a narrow piece of copper can rise above its ends, from the voltage across it alone, with no heat lost to
    the board (Wiedemann-Franz law). First with both ends cooled, then with one end cooled."""
    t = celsius + 273
    rise = lambda v: math.sqrt(t * t + v * v / (4 * 2.44e-8)) - t
    return rise(volts), rise(2 * volts)


def measure(board, plan, paths):
    """name -> {drop, pins, spot} in volts, or None when not connected"""
    jobs = [(name, job(board, plan, *piece)) for name, row in paths.items() for piece in row["pieces"]]
    with ProcessPoolExecutor(4) as pool:
        solved = list(pool.map(solve, [j for _, j in jobs if j]))
    results, stack = {}, plan.copper()[0]
    for name, row in paths.items():
        pieces = [solved.pop(0) if j else {"open": True} for n, j in jobs if n == name]
        if any("open" in p for p in pieces):
            results[name] = None
            continue
        amps = number(row["Peak A"], f"{name} peak current")
        worst = max(pieces, key=lambda p: p["milliohms"])
        spot = worst["narrowest"]
        results[name] = {"drop": amps * sum(p["milliohms"] for p in pieces), "pins": [amps * v for p in pieces for v in p["pins"]],
                         "milliohms": sum(p["milliohms"] for p in pieces),
                         "spot": f"tightest at {spot[1]:g}, {spot[2]:g} on {stack[spot[0]][0]}, "
                                 f"{worst['share_per_mm'] * amps:.1f} A/mm" if spot else ""}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("board", help="a .kicad_pcb file, or live:PROJECT_FOLDER")
    parser.add_argument("--between", action="append", help='pads to measure between, as "U4.9 > L1.1". Repeat for more')
    parser.add_argument("--plan", required=True)
    parser.add_argument("--amps", type=float, default=1)
    args = parser.parse_args()
    wx.Log.EnableLogging(False)
    app = wx.App(False)
    plan = Plan(args.plan)
    paths = plan.paths()
    if args.between:
        paths = {text: {"Peak A": str(args.amps), "Limit mV": "", "pieces": [tuple(s.strip() for s in text.split(">"))]}
                 for text in args.between}
    with tempfile.TemporaryDirectory() as temp:
        _, board = load(args.board, "board", Path(temp))
    over = False
    for name, r in measure(board, plan, paths).items():
        limit = optional(paths[name]["Limit mV"])
        if r is None:
            print(f"open {name}: not connected")
            continue
        bad = limit is not None and r["drop"] > limit
        over |= bad
        both, one = warmth(max(r["pins"]) / 1000)
        heat = f" Narrow copper there {both:.0f} to {one:.0f} °C above its ends at a constant peak." if one > 5 else ""
        print(f"{'OVER' if bad else 'OK  '} {name}: {r['drop']:.1f} mV" + (f", limit {limit:g} mV" if limit is not None else "")
              + f", {r['milliohms']:.2f} mΩ. At the pins {' + '.join(f'{v:.1f}' for v in r['pins'])} mV. {r['spot']}.{heat}")
    raise SystemExit(over)


if __name__ == "__main__":
    main()
