"""Propose the ground vias a board still lacks: beside capacitor and chip ground pads, and beside signal vias.

pcb groundvias BOARD --plan PLAN.md [--at U4,C1] -o BATCH.json

Finds a free spot for each within reach, clear of all other copper, holes and solder pads, and writes a batch for
"pcb edit". Changes nothing itself. NO ROOM means a part or route has to move. It does not fill space with a pattern.
"""
import argparse
import json
import math
import re
import tempfile
from pathlib import Path

import pcbnew
import wx

from check import extent, gap, named, placed, routes
from closeup import load, mm
from plan import Plan, short

MM = pcbnew.FromMM


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("board", help="a .kicad_pcb file, or live:PROJECT_FOLDER")
    parser.add_argument("--plan", required=True)
    parser.add_argument("--at", type=lambda s: s.split(","), help="only these parts, for one block")
    parser.add_argument("--reach", type=float, default=1.5, help="mm from pad edge to via centre")
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    wx.Log.EnableLogging(False)
    app = wx.App(False)
    plan = Plan(args.plan)
    with tempfile.TemporaryDirectory() as temp:
        _, board = load(args.board, "board", Path(temp))
    grounds, clear = plan.grounds(), plan.setting("Clearance mm", .2)
    size, drill = ([float(v) for v in re.findall(r"[\d.]+", plan.settings.get("Via mm", ""))[:2]] + [.6, .3])[:2] \
        if "/" in plan.settings.get("Via mm", "") else (.6, .3)
    edge, area = placed(board)
    copper = [*board.GetTracks(), *board.GetPads()]
    layers = [n for n in range(pcbnew.PCB_LAYER_ID_COUNT) if board.IsLayerEnabled(n) and pcbnew.IsCopperLayer(n)]

    def swollen(items, by, only=None):
        shape = pcbnew.SHAPE_POLY_SET()
        for item in items:
            for layer in ([only] if only is not None else layers):
                if item.IsOnLayer(layer):
                    item.TransformShapeToPolygon(shape, layer, MM(by), MM(.005), pcbnew.ERROR_OUTSIDE)
        shape.Simplify()
        return shape

    foreign = [i for i in copper if i.GetNetname() not in grounds]
    pours = [z for z in board.Zones() if z.GetNetname() not in grounds and not z.GetIsRuleArea()]
    blocked = swollen(foreign, clear + size / 2)
    blocked.Append(swollen([p for p in board.GetPads() if p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD], size / 2 + .05))
    for z in pours:
        for layer in layers:
            if z.IsOnLayer(layer):
                fill = pcbnew.SHAPE_POLY_SET(z.GetFilledPolysList(layer))
                fill.Inflate(MM(clear + size / 2), pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS, MM(.01))
                blocked.Append(fill)
    blocked.Simplify()
    sides = {layer: swollen(foreign, clear + .15, layer) for layer in (pcbnew.F_Cu, pcbnew.B_Cu)}
    holes = [(p.GetPosition(), mm(p.GetDrillSize().x)) for p in board.GetPads() if p.GetDrillSize().x]
    holes += [(t.GetPosition(), mm(t.GetDrillValue())) for t in board.GetTracks() if isinstance(t, pcbnew.PCB_VIA)]
    drops = [(t.GetPosition(), t.GetNetname()) for t in copper if t.GetNetname() in grounds
             and (isinstance(t, pcbnew.PCB_VIA) or isinstance(t, pcbnew.PAD) and t.GetDrillSize().x)]
    distance = lambda a, b: mm(math.hypot(a.x - b.x, a.y - b.y))
    batch, lost = {"via": [], "track": []}, []

    def place(centre, box, net, reach, layer=None):
        """Nearest free spot around a box. With a layer, a straight track to it must be free as well."""
        spots = []
        step = .1
        for i in range(int((box[2] - box[0] + 2 * reach) / step) + 1):
            for j in range(int((box[3] - box[1] + 2 * reach) / step) + 1):
                x, y = box[0] - reach + i * step, box[1] - reach + j * step
                away = gap([x, y, x, y], box)
                if away <= reach:
                    spots.append((away, math.hypot(x - mm(centre.x), y - mm(centre.y)), round(x, 2), round(y, 2)))
        for _, _, x, y in sorted(spots):
            at = pcbnew.VECTOR2I(MM(x), MM(y))
            if not (edge[0] + .5 + size / 2 < x < edge[2] - .5 - size / 2 and edge[1] + .5 + size / 2 < y < edge[3] - .5 - size / 2):
                continue
            if blocked.Contains(at) or any(distance(at, h) < (d + drill) / 2 + .8 - drill for h, d in holes):
                continue
            if layer is not None and any(sides[layer].Contains(pcbnew.VECTOR2I(int(centre.x + (at.x - centre.x) * k / 20),
                                                                              int(centre.y + (at.y - centre.y) * k / 20))) for k in range(21)):
                continue
            batch["via"].append({"net": net, "at": [[x, y]], "size": size, "drill": drill})
            holes.append((at, drill)), drops.append((at, net))
            return at
        return None

    parts = named(board)
    count = 0
    for ref in sorted(area):
        if ref[0] not in "CUQ" and not ref.startswith("IC") or args.at and ref not in args.at:
            continue
        for pad in parts[ref].Pads():
            net, box = pad.GetNetname(), extent([pad])
            if net not in grounds or pad.GetDrillSize().x or any(n == net and gap([mm(d.x), mm(d.y)] * 2, box) <= args.reach for d, n in drops):
                continue
            count += 1
            layer = pcbnew.B_Cu if parts[ref].IsFlipped() else pcbnew.F_Cu
            if at := place(pad.GetPosition(), box, net, args.reach, layer):
                batch["track"].append({"net": net, "layer": board.GetLayerName(layer) if board.GetLayerName(layer).endswith(".Cu") else "F.Cu", "width": .3,
                                       "points": [[mm(pad.GetPosition().x), mm(pad.GetPosition().y)], [mm(at.x), mm(at.y)]]})
            else:
                lost.append(f"{ref}.{pad.GetNumber()}")
    # Beside a signal via the ground via only helps where it joins two ground layers
    ground = sorted(grounds)[0]
    sheets = [z.GetFilledPolysList(n) for z in board.Zones() if z.GetNetname() == ground for n in layers if z.IsOnLayer(n) and z.HasFilledPolysForLayer(n)]
    signals, single = set(routes(plan, board, area, grounds, [], [])[1]), 0
    for t in list(board.GetTracks()):
        if isinstance(t, pcbnew.PCB_VIA) and t.GetNetname() in signals and not args.at \
                and min((distance(t.GetPosition(), d) for d, _ in drops), default=99) > 1.6:
            count += 1
            c = t.GetPosition()
            if sum(s.Collide(c, MM(1.6)) for s in sheets) < 2:
                single += 1
                continue
            if not place(c, [mm(c.x), mm(c.y)] * 2, ground, 1.6):
                lost.append(f"{short(t.GetNetname())} via at {mm(c.x):.1f}, {mm(c.y):.1f}")
    args.output.write_text(json.dumps(batch))
    print(f"{count} places lack a ground via, {len(batch['via'])} found a spot. Batch: {args.output}")
    if single:
        print(f"{single} signal vias have ground on one layer only. Pour ground on a second layer there first")
    if lost:
        print("NO ROOM within reach: " + ", ".join(lost))


if __name__ == "__main__":
    main()
