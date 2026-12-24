"""Estimate how warm the board gets under each hot part, from the copper that is really there.

pcb heat BOARD --plan PLAN.md            every row of the plan's Heat table together
pcb heat BOARD --plan PLAN.md --watts U4=0.5,L1=0.2      other numbers, for comparing two layouts

Heat enters through each part's pads, spreads through all copper layers, vias and board material, and leaves both faces to
the air. The result is the temperature of the board under the part, not of the chip inside it. The air is the largest
unknown: 10 W/m²K per face suits an open board in still air, and a closed box is worse. Use it to compare layouts and
to find a part that needs more copper, then measure the built board. Against a finite-element solver the temperature rise was
within 15 % on two small boards. OVER breaks the plan.
"""
import argparse
import math
import tempfile
from pathlib import Path

import numpy as np
import pcbnew
import wx
from PIL import Image, ImageDraw
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import cg

from check import placed
from closeup import load, mm
from plan import Plan, named, number, optional, references

COPPER, BOARD, PLATING = .39, .0003, .02  # W/mm K, W/mm K, mm. The board value is low on purpose
FINE = 4  # samples across one cell when measuring how much of it is copper


def polygons(shapes):
    for i in range(shapes.OutlineCount()):
        yield 1, [(mm(p.x), mm(p.y)) for p in (shapes.Outline(i).CPoint(k) for k in range(shapes.Outline(i).PointCount()))]
        for h in range(shapes.HoleCount(i)):
            yield 0, [(mm(p.x), mm(p.y)) for p in (shapes.Hole(i, h).CPoint(k) for k in range(shapes.Hole(i, h).PointCount()))]


def cover(shapes, edge, step, size):
    """The copper as FINE x FINE samples in each cell."""
    image = Image.new("L", (size[1] * FINE, size[0] * FINE))
    draw = ImageDraw.Draw(image)
    for fill, points in polygons(shapes):
        if len(points) > 2:
            draw.polygon([((x - edge[0]) / step * FINE - .5, (y - edge[1]) / step * FINE - .5) for x, y in points], fill=fill)
    return np.asarray(image, float)


def share(samples):
    return samples.reshape(samples.shape[0] // FINE, FINE, -1, FINE).mean((1, 3))


def crossing(samples):
    """The share of each border between neighbouring cells where copper goes across, sideways and downwards. Two pads
    with a gap at the border stay apart, which an average over the cell would hide."""
    side = samples[:, FINE - 1:-1:FINE] * samples[:, FINE::FINE]
    down = samples[FINE - 1:-1:FINE] * samples[FINE::FINE]
    return side.reshape(-1, FINE, side.shape[1]).mean(1), down.reshape(down.shape[0], -1, FINE).mean(2)


def solve(board, plan, watts, ambient, air, cell=None):
    """Part -> hottest board temperature under its pads, then the hottest spot anywhere as (C, x, y)."""
    edge, _ = placed(board)
    wide, tall = edge[2] - edge[0], edge[3] - edge[1]
    step = cell or max(.15, math.sqrt(wide * tall / 200000))
    size = (max(1, round(tall / step)), max(1, round(wide / step)))
    stack, _ = plan.copper()
    ids = [board.GetLayerID(name) for name, *_ in stack]
    rim = pcbnew.SHAPE_POLY_SET()
    inside = share(cover(rim, edge, step, size)) > .5 if board.GetBoardPolygonOutlines(rim, True) else np.ones(size, bool)
    sheets = []
    for layer in ids:
        shapes = pcbnew.SHAPE_POLY_SET()
        for item in [*board.GetPads(), *board.GetTracks()]:
            if item.IsOnLayer(layer):
                item.TransformShapeToPolygon(shapes, layer, 0, pcbnew.FromMM(.01), pcbnew.ERROR_INSIDE)
        for zone in board.Zones():
            if not zone.GetIsRuleArea() and zone.IsOnLayer(layer) and zone.HasFilledPolysForLayer(layer):
                shapes.Append(zone.GetFilledPolysList(layer))
        shapes.Simplify()
        sheets.append(cover(shapes, edge, step, size))
    count, cells = len(stack), size[0] * size[1]
    index = np.arange(count * cells).reshape(count, *size)
    rows, columns, values = [], [], []

    def join(a, b, g):
        good = np.broadcast_to(g, a.shape) > 0
        rows.append(a[good]), columns.append(b[good]), values.append(np.broadcast_to(g, a.shape)[good])

    gaps = [stack[n + 1][2] - stack[n][2] - stack[n][1] for n in range(count - 1)]
    for n, (_, thick, _) in enumerate(stack):
        resin = sum(gaps[k] / 2 for k in (n - 1, n) if 0 <= k < count - 1)
        side, down = crossing(sheets[n])
        join(index[n, :, :-1], index[n, :, 1:], (inside[:, :-1] & inside[:, 1:]) * (side * thick * COPPER + resin * BOARD))
        join(index[n, :-1], index[n, 1:], (inside[:-1] & inside[1:]) * (down * thick * COPPER + resin * BOARD))
        if n < count - 1:
            join(index[n], index[n + 1], np.where(inside, BOARD * step * step / gaps[n], 0))
    spot = lambda p: (min(size[0] - 1, max(0, int((mm(p.y) - edge[1]) / step))), min(size[1] - 1, max(0, int((mm(p.x) - edge[0]) / step))))
    holes = [(t.GetPosition(), mm(t.GetDrillValue())) for t in board.GetTracks() if isinstance(t, pcbnew.PCB_VIA)]
    holes += [(p.GetPosition(), mm(p.GetDrillSize().x)) for p in board.GetPads() if p.GetDrillSize().x and p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH]
    for at, drill in holes:
        r, c = spot(at)
        for n, gap in enumerate(gaps):
            join(index[n, r, c:c + 1], index[n + 1, r, c:c + 1], np.array([COPPER * math.pi * (drill + PLATING) * PLATING / gap]))
    a, b, g = map(np.concatenate, (rows, columns, values))
    total = np.bincount(a, g, count * cells) + np.bincount(b, g, count * cells)
    cooling = np.zeros((count, *size))
    cooling[0] += inside * air * 1e-6 * step * step
    cooling[-1] += inside * air * 1e-6 * step * step
    total = total + cooling.ravel()
    used = total > 0
    matrix = (diags(np.where(used, total, 1)) - coo_matrix((np.r_[g, g], (np.r_[a, b], np.r_[b, a])), (count * cells,) * 2)).tocsr()
    heat, pads = np.zeros((count, *size)), {}
    parts = named(board)
    for ref, power in watts.items():
        shapes = pcbnew.SHAPE_POLY_SET()
        for p in parts[ref].Pads():
            side = next((l for l in (ids[0], ids[-1]) if p.IsOnLayer(l) and (l == ids[-1]) == parts[ref].IsFlipped()), None)
            if side is not None:
                p.TransformShapeToPolygon(shapes, side, 0, pcbnew.FromMM(.01), pcbnew.ERROR_INSIDE)
        area = share(cover(shapes, edge, step, size)) * inside
        if not area.sum():
            raise SystemExit(f"{ref} has no pads on the board")
        layer = count - 1 if parts[ref].IsFlipped() else 0
        heat[layer] += power * area / area.sum()
        pads[ref] = (layer, area > 0)
    start = np.full(count * cells, sum(watts.values()) / max(cooling.sum(), 1e-12))
    scale = diags(1 / matrix.diagonal())
    rise, failed = cg(matrix, heat.ravel(), x0=start * used, M=scale, maxiter=20000, **TOLERANCE)
    out = float((rise * cooling.ravel()).sum())
    if failed or abs(out - sum(watts.values())) > .01 * sum(watts.values()):
        raise SystemExit(f"The heat solve did not settle: {sum(watts.values()):.3f} W in, {out:.3f} W out")
    rise = rise.reshape(count, *size) + ambient
    hot = max((rise[n].max(), *np.unravel_index(rise[n].argmax(), size)) for n in (0, count - 1))
    return {ref: float(rise[layer][area].max()) for ref, (layer, area) in pads.items()}, \
        (float(hot[0]), edge[0] + (hot[2] + .5) * step, edge[1] + (hot[1] + .5) * step), step


try:  # the argument was renamed in SciPy 1.12
    cg(diags([1.0]).tocsr(), np.ones(1), rtol=1e-8)
    TOLERANCE = {"rtol": 1e-8}
except TypeError:
    TOLERANCE = {"tol": 1e-8}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("board", help="a .kicad_pcb file, or live:PROJECT_FOLDER")
    parser.add_argument("--plan", required=True)
    parser.add_argument("--watts", help="instead of the Heat table, as U4=0.5,L1=0.2")
    parser.add_argument("--ambient", type=float, help="C. Default from the plan's Ambient C, or 25")
    parser.add_argument("--air", type=float, help="W/m²K for each face. Default from the plan's Air W/m2K, or 10")
    parser.add_argument("--cell", type=float, help="mm. Halve it to see whether a result depends on it")
    args = parser.parse_args()
    wx.Log.EnableLogging(False)
    app = wx.App(False)
    plan = Plan(args.plan)
    ambient = args.ambient if args.ambient is not None else plan.setting("Ambient C", 25)
    air = args.air or plan.setting("Air W/m2K", 10)
    limits = {}
    if args.watts:
        watts = {k.strip(): float(v) for k, v in (x.split("=") for x in args.watts.split(","))}
    else:
        rows = [(ref, r) for r in plan.rows("Heat") for ref in references(r["Part"])]
        watts = {ref: number(r["Watts"], f"{ref} watts") for ref, r in rows}
        limits = {ref: optional(r["Board limit C"]) for ref, r in rows}
    if not watts:
        raise SystemExit("The plan has no Heat table. Add one, or give --watts")
    with tempfile.TemporaryDirectory() as temp:
        _, board = load(args.board, "board", Path(temp))
    if lost := watts.keys() - named(board).keys():
        raise SystemExit(f"Not on the board: {', '.join(sorted(lost))}")
    found, hot, step = solve(board, plan, watts, ambient, air, args.cell)
    print(f"{sum(watts.values()):.2f} W at {ambient:g} °C, air {air:g} W/m²K per face, {step:.2f} mm cells. "
          f"Hottest copper {hot[0]:.0f} °C at {hot[1]:.1f}, {hot[2]:.1f}")
    over = False
    for ref, t in sorted(found.items(), key=lambda x: -x[1]):
        bad = limits.get(ref) is not None and t > limits[ref]
        over |= bad
        print(f"{'OVER' if bad else 'OK  '} {ref}: {watts[ref]:g} W, board {t:.0f} °C under it" + (f", limit {limits[ref]:g} °C" if limits.get(ref) else ""))
    raise SystemExit(over)


if __name__ == "__main__":
    main()
