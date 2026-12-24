"""Check a board against its layout plan, for faults KiCad's rule check cannot see.

pcb check BOARD --plan PLAN.md           BOARD is a .kicad_pcb file or live:PROJECT_FOLDER, and is never changed

It covers parts already inside the outline, so run it after every batch. PROBLEM breaks the plan. EXPLAIN needs a
better route or a written reason. OPEN is a net whose parts are all placed but whose copper does not join yet.
"""
import argparse
import math
import re
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import pcbnew
import wx

from closeup import load, mm
from plan import Plan, corners, listed, matches, named, number, optional, pin_names, references, short


def extent(items):
    boxes = [i.GetBoundingBox() for i in items]
    return [mm(v) for v in (min(b.GetLeft() for b in boxes), min(b.GetTop() for b in boxes),
                            max(b.GetRight() for b in boxes), max(b.GetBottom() for b in boxes))]


def gap(a, b):
    return math.hypot(max(a[0] - b[2], b[0] - a[2], 0), max(a[1] - b[3], b[1] - a[3], 0))


def outline(part):
    yard = [g for g in part.GraphicalItems() if g.GetLayer() in (pcbnew.F_CrtYd, pcbnew.B_CrtYd)]
    return extent(yard or list(part.Pads()) or [part])


def placed(board):
    """Courtyard box of each part whose origin is inside the board edge."""
    edge = extent([d for d in board.GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts])
    inside = lambda p: edge[0] - 1 <= mm(p.x) <= edge[2] + 1 and edge[1] - 1 <= mm(p.y) <= edge[3] + 1
    return edge, {ref: outline(f) for ref, f in named(board).items() if inside(f.GetPosition())}


def pieces(board, net):
    """How many separate pieces of copper join the net's pads."""
    links = board.GetConnectivity()
    left = {p.m_Uuid.AsString(): p for p in board.GetPads() if p.GetNetname() == net}
    count = 0
    while left:
        count += 1
        queue, seen = [left.popitem()[1]], set()
        while queue:
            for item in links.GetConnectedItems(queue.pop()):
                key = item.m_Uuid.AsString()
                if key not in seen and item.GetNetname() == net:
                    seen.add(key)
                    left.pop(key, None)
                    queue.append(item)
    return count


def places(plan, parts, area, edge, problems, explain):
    # Plan coordinates start at the board's upper-left corner, wherever an older board has it on the sheet
    x, y = (round(v, 1) if abs(v) > .2 else 0 for v in edge[:2])
    shift = lambda b: [b[0] + x, b[1] + y, b[2] + x, b[3] + y]
    zones, homes = {n: shift(z) for n, z in plan.zones().items()}, plan.homes()
    room, at_edge, back = plan.setting("Edge room mm", 0), plan.parts("Edge parts"), plan.parts("Back parts")
    for ref, a in area.items():
        if ref in homes:
            middle = [(a[0] + a[2]) / 2, (a[1] + a[3]) / 2] * 2
            away = min(gap(middle, zones[z]) for z in homes[ref])
            if away > 2:
                problems.append(f"{ref} is {away:.0f} mm outside its zone, {' or '.join(homes[ref])}")
        elif homes:
            problems.append(f"{ref} is in no zone of the plan")
        near = min(a[0] - edge[0], a[1] - edge[1], edge[2] - a[2], edge[3] - a[3])
        if ref not in at_edge and near < room - .1:
            problems.append(f"{ref} is {near:.1f} mm from the board edge, under {room:g} mm")
        if parts[ref].IsFlipped() and ref not in back:
            explain.append(f"{ref} is on the back, and the plan's Back parts does not list it")
    heights = {ref: number(r["Height mm"]) for r in plan.rows("Part heights") for ref in references(r["Parts"])}
    for r in plan.rows("Low areas"):
        box, most = shift(corners(r["Box"], r["Area"])), number(r["Max height mm"])
        own = references(r["Area"])
        for ref, a in area.items():
            if ref not in own and min(a[2], box[2]) > max(a[0], box[0]) and min(a[3], box[3]) > max(a[1], box[1]) \
                    and not parts[ref].IsFlipped() and heights.get(ref, 99) > most:
                problems.append(f"{ref} is under {r['Area']}, where parts may be {most:g} mm tall. Its height is {heights.get(ref, 'not in the plan')}")

    def where(name):
        """A zone of that name, or the listed parts that are placed."""
        return {name: zones[name]} if name in zones else {ref: area[ref] for ref in references(name) if ref in area}

    for r in plan.rows("Distances"):
        least = number(r["At least mm"])
        for a, one in where(r["A"]).items():
            for b, two in where(r["B"]).items():
                if a != b and gap(one, two) < least:
                    problems.append(f"{a} is {gap(one, two):.1f} mm from {b}, under {least:g} mm. {r['Why']}")


def pin_parts(plan, board, parts, area, grounds, problems, explain):
    """Each listed part needs one of the pins on its net close by, and each pin one of the parts."""
    boxes = lambda pads: [(p.GetNetname(), extent([p])) for p in pads if p.GetNetname()]
    drops = [p for p in [*board.GetTracks(), *board.GetPads()] if p.GetNetname() in grounds
             and (isinstance(p, pcbnew.PCB_VIA) or isinstance(p, pcbnew.PAD) and p.GetDrillSize().x)]
    drops = boxes(drops)
    far = lambda one, two: min((gap(a, b) for n, a in one for m, b in two if n == m), default=None)
    bare = []
    for r in plan.rows("Parts at their pins"):
        limit = number(r["Limit mm"])
        pins = {}
        for pin in pin_names(r["Pins"]):
            ref, _, n = pin.partition(".")
            if ref not in parts:
                raise SystemExit(f"The plan names {pin}, and the board has no {ref}")
            pins[pin] = boxes(p for p in parts[ref].Pads() if p.GetNumber() == n)
        small = {ref: boxes(parts[ref].Pads()) for ref in references(r["Parts"]) if ref in parts}
        for one, two, whole in ((small, pins, False), (pins, small, True)):
            for name, pads in one.items():
                here = sum((v for k, v in two.items() if k.split(".")[0] in area), [])
                ready = all(k.split(".")[0] in area for k in two) if whole else True
                if name.split(".")[0] not in area or not ready:
                    continue
                away = far(pads, here)
                if away is not None and away > limit and not any(name in p for p in problems):
                    problems.append(f"{name} is {away:.1f} mm from {', '.join(two)}, limit {limit:g} mm")
        for ref in small:
            earth = [b for b in small[ref] if b[0] in grounds]
            if ref in area and ref[0] == "C" and earth and drops and far(earth, drops) > 1.5:
                bare.append(ref)
    if bare:
        explain.append(f"No ground via within 1.5 mm of the ground pad of {', '.join(dict.fromkeys(bare))}")


def loops(plan, parts, area, problems, explain):
    """The way round each switching loop through its pads, in the order the plan gives. Shorter is better, whatever
    the route, because no copper can be shorter than the distance between the pads."""
    found = []
    for r in plan.rows("Switching loops"):
        names = re.split(r"[\s>;]+", r["Pads"].strip())
        if any(n.partition(".")[0] not in area for n in names):
            continue
        spots = []
        for name in names:
            ref, _, n = name.partition(".")
            pads = [p for p in parts[ref].Pads() if p.GetNumber() == n]
            spots.append([(mm(p.GetPosition().x), mm(p.GetPosition().y)) for p in pads])
        # a pin with several pads counts where it is nearest to the pad before it
        path = [spots[0][0]]
        for choices in spots[1:]:
            path.append(min(choices, key=lambda q: math.dist(q, path[-1])))
        ring = list(zip(path, path[1:] + path[:1]))
        around = sum(math.dist(a, b) for a, b in ring)
        found.append(f"{r['Loop']} {around:.1f} mm around, pad to pad")
        if (most := optional(r["Limit mm"])) is not None and around > most:
            problems.append(f"The {r['Loop']} loop is {around:.1f} mm around, over {most:g} mm")
        if len({parts[n.partition(".")[0]].IsFlipped() for n in names}) > 1:
            explain.append(f"The {r['Loop']} loop has parts on both sides of the board")
    return found


def routes(plan, board, area, grounds, problems, explain):
    vias, length, ends, layers, thin = defaultdict(list), defaultdict(float), defaultdict(list), defaultdict(set), {}
    for t in board.GetTracks():
        net = t.GetNetname()
        if isinstance(t, pcbnew.PCB_VIA):
            vias[net].append(t.GetPosition())
        else:
            length[net] += mm(t.GetLength())
            layers[net].add(t.GetLayerName())
            thin[net] = min(thin.get(net, 99), mm(t.GetWidth()))
    for pad in board.GetPads():
        if pad.GetParentFootprint().GetReference() in area:
            ends[pad.GetNetname()].append(pad.GetPosition())
    power = {p.GetNetname() for row in plan.paths().values() for piece in row["pieces"] for name in " ".join(piece).split()
             for f in [board.FindFootprintByReference(name.partition(".")[0])] if f
             for p in f.Pads() if p.GetNumber() == name.partition(".")[2]}
    ruled = set()
    for r in plan.rows("Signals"):
        nets = [n for n in map(str, board.GetNetsByName().keys()) if n and matches(n, listed(r["Nets"]))]
        ruled |= set(nets)
        allowed, most, longest = listed(r["Layers"]), optional(r["Max vias"]), optional(r["Max length mm"])
        width, spread = optional(r["Width mm"]), optional(r["Mismatch mm"])
        for net in nets:
            if allowed and (wrong := layers[net] - set(allowed)):
                problems.append(f"{short(net)} runs on {', '.join(sorted(wrong))}. The plan allows {r['Layers']}")
            if most is not None and len(vias[net]) > most:
                problems.append(f"{short(net)} has {len(vias[net])} vias. The plan allows {most:g}")
            if longest is not None and length[net] > longest:
                problems.append(f"{short(net)} is {length[net]:.1f} mm, over {longest:g} mm")
            if width is not None and thin.get(net, 99) < width - .001:
                explain.append(f"{short(net)} narrows to {thin[net]:g} mm. The plan's width is {width:g} mm")
        done = [length[n] for n in nets if length[n]]
        if spread is not None and len(done) == len(nets) > 1 and max(done) - min(done) > spread:
            problems.append(f"{r['Signal']}: lengths differ by {max(done) - min(done):.2f} mm, over {spread:g} mm")
    coils = {p.GetNetname() for p in board.GetPads() if p.GetParentFootprint().GetReference()[0] == "L"}  # switching nodes are power
    signals = [n for n in vias if n not in grounds and n not in power and n not in coils]
    grounded = [p.GetPosition() for p in [*board.GetTracks(), *board.GetPads()] if p.GetNetname() in grounds
                and (isinstance(p, pcbnew.PCB_VIA) or isinstance(p, pcbnew.PAD) and p.GetDrillSize().x)]
    for net in sorted(signals):
        if len(vias[net]) > 2 and net not in ruled:
            explain.append(f"{short(net)} has {len(vias[net])} vias")
        alone = [v for v in vias[net] if min((mm((v - g).EuclideanNorm()) for g in grounded), default=999) > 1.6]
        if alone:  # 1.6 mm between centres is 1 mm between two 0.6 mm vias
            explain.append(f"{short(net)} has no ground via within 1 mm of its via at " + " and ".join(f"{mm(v.x):.1f}, {mm(v.y):.1f}" for v in alone[:4]))
    for net, run in sorted(length.items()):
        p = ends[net]
        if len(p) == 2 and net not in grounds:
            span = mm(abs(p[0].x - p[1].x) + abs(p[0].y - p[1].y))
            if run > 1.5 * span + 3:
                explain.append(f"{short(net)} runs {run:.0f} mm between pads {span:.0f} mm apart")
    surface = [p for p in board.GetPads() if p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD and mm(mm(p.GetBoundingBox().GetArea())) < 4]
    inside = Counter()
    for net, spots in vias.items():
        for v in spots:
            inside.update(f"{p.GetParentFootprint().GetReference()}.{p.GetNumber()}" for p in surface if p.HitTest(v))
    if inside:
        explain.append(f"Vias inside solder pads, which draw solder away unless filled: {', '.join(sorted(inside))}")
    return vias, signals


def planes(plan, board, problems, explain):
    for r in plan.rows("Planes"):
        layer = board.GetLayerID(r["Layer"])
        foreign = {i.GetNetname() for i in [*board.GetTracks(), *board.Zones()] if not isinstance(i, pcbnew.PCB_VIA)
                   and i.IsOnLayer(layer) and i.GetNetname() and i.GetNetname() != r["Net"]}
        if most := optional(r.get("Crossings mm", "")):  # a two-layer board needs short crossings in its ground layer
            for net in sorted(foreign):
                run = sum(mm(t.GetLength()) for t in board.GetTracks() if not isinstance(t, pcbnew.PCB_VIA)
                          and t.IsOnLayer(layer) and t.GetNetname() == net)
                if run > most:
                    problems.append(f"{short(net)} runs {run:.1f} mm on {r['Layer']}. The plan allows crossings of {most:g} mm in that ground")
        elif foreign:
            problems.append(f"{r['Layer']} should hold only {r['Net']} and has copper of {', '.join(sorted(map(short, foreign)))}")
        sheets = pcbnew.SHAPE_POLY_SET()
        for z in board.Zones():
            if z.IsOnLayer(layer) and z.GetNetname() == r["Net"] and z.HasFilledPolysForLayer(layer):
                sheets.Append(z.GetFilledPolysList(layer))
        sheets.Simplify()
        if sheets.OutlineCount() != 1:
            problems.append(f"The {r['Net']} sheet on {r['Layer']} is in {sheets.OutlineCount()} pieces")
        for i in range(sheets.OutlineCount()):
            for h in range(sheets.HoleCount(i)):
                b = sheets.Hole(i, h).BBox()
                if max(mm(b.GetWidth()), mm(b.GetHeight())) > 4:
                    explain.append(f"The {r['Layer']} sheet has a slot {mm(b.GetWidth()):.1f} x {mm(b.GetHeight()):.1f} mm "
                                   f"at {mm(b.GetCenter().x):.1f}, {mm(b.GetCenter().y):.1f}. Spread the vias or name the hole")


def study(board, plan):
    parts = named(board)
    edge, area = placed(board)
    grounds, problems, explain = plan.grounds(), [], []
    places(plan, parts, area, edge, problems, explain)
    pin_parts(plan, board, parts, area, grounds, problems, explain)
    found = loops(plan, parts, area, problems, explain)
    vias, signals = routes(plan, board, area, grounds, problems, explain)
    planes(plan, board, problems, explain)
    board.BuildConnectivity()
    owners = defaultdict(set)
    for p in board.GetPads():
        if p.GetNetname():
            owners[p.GetNetname()].add(p.GetParentFootprint().GetReference())
    loose = {n: c - 1 for n, refs in owners.items() if refs <= area.keys() and (c := pieces(board, n)) > 1}
    ground = sum(len(vias[n]) for n in grounds)
    mine = sum(len(vias[n]) for n in signals)
    head = (f"{len(area)} of {len(parts)} parts placed. {ground} ground vias, {mine} vias on {len(signals)} signal nets, "
            f"{sum(map(len, vias.values())) - ground - mine} on power nets")
    if found:
        head += "\nSwitching loops: " + "; ".join(found)
    return head, problems, explain, loose


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("board", help="a .kicad_pcb file, or live:PROJECT_FOLDER")
    parser.add_argument("--plan", required=True)
    args = parser.parse_args()
    wx.Log.EnableLogging(False)
    app = wx.App(False)
    with tempfile.TemporaryDirectory() as temp:
        _, board = load(args.board, "board", Path(temp))
    head, problems, explain, loose = study(board, Plan(args.plan))
    print(head)
    print("\n".join([f"PROBLEM {p}" for p in problems] + [f"EXPLAIN {e}" for e in explain]) or "No problems found")
    if loose:
        print(f"OPEN {len(loose)} nets of placed parts: " + ", ".join(f"{short(n)} ({c})" for n, c in sorted(loose.items(), key=lambda x: -x[1])[:60]))
    raise SystemExit(bool(problems))


if __name__ == "__main__":
    main()
