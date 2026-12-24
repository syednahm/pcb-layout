"""Apply one batch of edits to the board open in KiCad, or to a scratch copy of a board. A bad batch changes nothing.

pcb edit BATCH.json --project PROJECT_FOLDER            the open window. One batch is one undo step
pcb edit undo --project PROJECT_FOLDER
pcb edit BATCH.json --board IN.kicad_pcb --out TRIAL.kicad_pcb      rehearse the same batch on a copy

BATCH is a file, or - for standard input. Every key is optional. Millimetres, and degrees counter-clockwise.
A net is its full name or an unmistakable short one, such as VOUT or "Net-(U4-FB)".
{"move":   {"U4": [100, 56, 0], "C2": [90, 40]},
 "track":  [{"net": "VOUT", "layer": "F.Cu", "width": 1, "points": ["C5.1", [103, 57], "U4.6"]}],
 "via":    [{"net": "GND", "at": [[107, 58], [108, 58]]}],
 "pour":   [{"net": "GND", "layer": "In1.Cu", "points": [[1, 1], [114, 1], [114, 164], [1, 164]]}],
 "clear":  [{"layer": "In1.Cu", "points": [[103, 66], [105, 66], [105, 67], [103, 67]]}],
 "delete": [{"net": "VOUT", "box": [98, 50, 110, 62], "kind": "track"}]}
Left out: a track takes its net class width, a via takes its net class size, a pour is solid on pads.
"clear" keeps pours out of an area. Tracks and vias may still cross it. A box is x1, y1, x2, y2. A pour can also have clearance (0.2), minimum (0.2), priority (0) and pads (solid, thermal, none).
{"flip": ["C2"]} puts parts on the other side. It has to be a batch of its own.
"""
import argparse
import json
import math
import shutil
import sys
from collections import Counter
from pathlib import Path

from closeup import live_board
from plan import short
from kipy.board_types import BoardLayer, Track, Via, Zone, ZoneType
from kipy.geometry import Angle, PolyLine, PolyLineNode, Vector2
from kipy.proto.board.board_types_pb2 import ZoneConnectionStyle
from kipy.util.units import from_mm, to_mm

LAYERS = {"F.Cu": BoardLayer.BL_F_Cu, "B.Cu": BoardLayer.BL_B_Cu,
          **{f"In{n}.Cu": BoardLayer.Value(f"BL_In{n}_Cu") for n in range(1, 31)}}
PADS = {"solid": ZoneConnectionStyle.ZCS_FULL, "thermal": ZoneConnectionStyle.ZCS_THERMAL,
        "none": ZoneConnectionStyle.ZCS_NONE}
FIELDS = {"track": {"net", "layer", "width", "points"}, "via": {"net", "at", "size", "drill"},
          "pour": {"net", "layer", "points", "clearance", "minimum", "priority", "pads"},
          "clear": {"layer", "points"},
          "delete": {"net", "box", "kind"}}


def fail(message):
    raise SystemExit(f"{message}. Nothing was changed.")


def set_angle(part, angle):
    """Turn a part without losing its 3D models, which kicad-python 0.8.0 drops when it rebuilds the footprint."""
    if abs((part.orientation.degrees - angle.degrees + 180) % 360 - 180) < 1e-6:
        return
    models = list(part.definition.models)
    part.orientation = angle
    kept = {m.filename for m in part.definition.models}
    for model in models:
        if model.filename not in kept:
            part.definition.add_item(model)


class Board:
    def __init__(self, folder):
        self.kicad, self.live = live_board(folder)  # refuses any other project
        self.parts = {f.reference_field.text.value: f for f in self.live.get_footprints()}
        self.nets = {n.name: n for n in self.live.get_nets() if n.name}
        self.enabled = set(self.live.get_enabled_layers())
        self.classes = {}
        self.moved = {}

    def net(self, name):
        if name in self.nets:
            return self.nets[name]
        found = [n for n in self.nets if short(n) == name]
        if len(found) != 1:
            fail(f"Net {name} matches {found or 'nothing'}")
        return self.nets[found[0]]

    def rules(self, net):
        if net.name not in self.classes:
            self.classes[net.name] = self.live.get_netclass_for_nets(net)[net.name]
        return self.classes[net.name]

    def layer(self, name):
        if LAYERS.get(name) not in self.enabled:
            fail(f"This board has no copper layer {name}")
        return LAYERS[name]

    def point(self, value, net, layer=None):
        """An [x, y] pair, or a pad such as U4.4 that must be on the net."""
        if not isinstance(value, str):
            x, y = value
            return Vector2.from_xy(from_mm(x), from_mm(y))
        ref, _, number = value.partition(".")
        pads = [p for p in self.parts[ref].definition.pads if p.number == number] if ref in self.parts else []
        if not pads:
            fail(f"No pad {value}")
        if {p.net.name for p in pads} != {net.name}:
            fail(f"Pad {value} is on {pads[0].net.name}, not {net.name}")
        if layer is not None and layer not in pads[0].padstack.layers:
            fail(f"Pad {value} has no copper on that layer")
        spot = pads[0].position
        if ref not in self.moved:
            return spot
        x, y, angle = self.moved[ref]  # KiCad reports old pad positions until the batch is finished
        part = self.parts[ref]
        turn = math.radians(angle - part.orientation.degrees)
        dx, dy = spot.x - part.position.x, spot.y - part.position.y
        return Vector2.from_xy(round(from_mm(x) + dx * math.cos(turn) + dy * math.sin(turn)),
                               round(from_mm(y) - dx * math.sin(turn) + dy * math.cos(turn)))


def changes(board, job):
    """Build every item first, so that a mistake is found before KiCad is touched."""
    new, moves, gone = [], [], []
    for ref, place in job.get("move", {}).items():
        part = board.parts.get(ref) or fail(f"No part {ref}")
        if part.locked:
            fail(f"{ref} is locked")
        x, y, angle = place if len(place) == 3 else [*place, part.orientation.degrees]
        moves.append((part, x, y, angle))
        board.moved[ref] = x, y, angle
    for t in job.get("track", []):
        net, layer = board.net(t["net"]), board.layer(t["layer"])
        width = from_mm(t["width"]) if "width" in t else board.rules(net).track_width
        points = [board.point(p, net, layer) for p in t["points"]]
        if len(points) < 2:
            fail("A track needs two points")
        for a, b in zip(points, points[1:]):
            item = Track()
            item.net, item.layer, item.width, item.start, item.end = net, layer, width, a, b
            new.append(item)
    for v in job.get("via", []):
        net = board.net(v["net"])
        rules = board.rules(net)
        for at in v["at"]:
            item = Via()
            item.position, item.net = board.point(at, net), net
            item.diameter = from_mm(v["size"]) if "size" in v else rules.via_diameter
            item.drill_diameter = from_mm(v["drill"]) if "drill" in v else rules.via_drill
            new.append(item)
    for z in [*job.get("pour", []), *job.get("clear", [])]:
        item = Zone()
        if len(z["points"]) < 3:
            fail("A pour or a clear area needs three points")
        if "net" in z:
            item.type, item.layers, item.net = ZoneType.ZT_COPPER, [board.layer(z["layer"])], board.net(z["net"])
            item.clearance = from_mm(z.get("clearance", 0.2))
            item.min_thickness = from_mm(z.get("minimum", 0.2))
            item.priority = z.get("priority", 0)
            joint = item._proto.copper_settings.connection
            joint.zone_connection = PADS[z.get("pads", "solid")]
            joint.thermal_spokes.gap.value_nm = joint.thermal_spokes.width.value_nm = from_mm(0.5)  # unset means 0, a solid pad
        else:
            item.type, item.layers = ZoneType.ZT_RULE_AREA, [board.layer(z["layer"])]
            item._proto.rule_area_settings.keepout_copper = True
        line = PolyLine()
        line.closed = True
        for x, y in z["points"]:
            line.append(PolyLineNode.from_xy(from_mm(x), from_mm(y)))
        item._proto.outline.polygons.add().outline.CopyFrom(line._proto)
        new.append(item)
    for d in job.get("delete", []):
        net, (x1, y1, x2, y2) = board.net(d["net"]), d["box"]
        kinds = {"track": board.live.get_tracks, "via": board.live.get_vias, "pour": board.live.get_zones}
        if d["kind"] not in kinds:
            fail("Delete one kind at a time: track, via or pour")
        for item in kinds[d["kind"]]():
            if not item.net or item.net.name != net.name:
                continue
            if d["kind"] == "track":
                spots = [item.start, item.end]
            elif d["kind"] == "via":
                spots = [item.position]
            else:
                spots = [n.point for n in item.outline.outline.nodes]
            if all(x1 <= to_mm(p.x) <= x2 and y1 <= to_mm(p.y) <= y2 for p in spots):
                gone.append(item)
    return new, moves, gone


def apply(board, new, moves, gone):
    live = board.live
    vias = Counter(item.net.name for item in new if isinstance(item, Via))
    if any("GND" not in net.upper() for net in vias):  # KiCad gives a via the net of any ground fill it lands in, so empty the pours first
        board.kicad.run_action("pcbnew.ZoneFiller.zoneUnfillAll")
        print("Pours emptied. Refill them before checking.")
    before = Counter(via.net.name for via in live.get_vias())
    commit = live.begin_commit()
    try:
        for part, x, y, angle in moves:
            part.position = Vector2.from_xy(from_mm(x), from_mm(y))
            set_angle(part, Angle.from_degrees(angle))
        if moves and len(live.update_items([m[0] for m in moves])) != len(moves):
            raise RuntimeError("KiCad did not accept every move")
        if gone:
            live.remove_items(gone)
        if new and len(live.create_items(new)) != len(new):
            raise RuntimeError("KiCad did not accept every new item")
    except Exception as error:
        live.drop_commit(commit)
        fail(f"KiCad refused the batch: {error}")
    live.push_commit(commit, "Agent layout edit")
    after = Counter(via.net.name for via in live.get_vias())
    wrong = {net: count for net, count in vias.items() if not gone and after[net] - before[net] != count}
    if wrong:
        raise SystemExit(f"KiCad changed the net of vias on {sorted(wrong)}. Undo this batch now")


class Copy:
    """The same batch on a copy of a saved board, through pcbnew. The source file is never written."""

    def __init__(self, source, out):
        import pcbnew

        self.k, self.source, self.out = pcbnew, Path(source).resolve(), Path(out).resolve()
        if self.out == self.source or self.out.suffix != ".kicad_pcb":
            fail("--out must be another .kicad_pcb file")
        if self.out.with_name(f"~{self.out.name}.lck").exists():
            fail(f"{self.out} is open in KiCad")
        self.live = pcbnew.LoadBoard(str(self.source))
        self.names = [str(n) for n in self.live.GetNetsByName().keys() if str(n)]

    def net(self, name):
        found = [name] if name in self.names else [n for n in self.names if short(n) == name]
        if len(found) != 1:
            fail(f"Net {name} matches {found or 'nothing'}")
        return self.live.FindNet(found[0])

    def layer(self, name):
        n = self.live.GetLayerID(name)
        if name not in LAYERS or not self.live.IsLayerEnabled(n):
            fail(f"This board has no copper layer {name}")
        return n

    def part(self, ref):
        part = self.live.FindFootprintByReference(ref) or fail(f"No part {ref}")
        return fail(f"{ref} is locked") if part.IsLocked() else part

    def spot(self, value, net, layer=None):
        if not isinstance(value, str):
            return self.k.VECTOR2I(*(self.k.FromMM(float(v)) for v in value))
        ref, _, number = value.partition(".")
        part = self.live.FindFootprintByReference(ref)
        pads = [p for p in part.Pads() if p.GetNumber() == number] if part else []
        if not pads:
            fail(f"No pad {value}")
        if {p.GetNetname() for p in pads} != {net.GetNetname()}:
            fail(f"Pad {value} is on {pads[0].GetNetname()}, not {net.GetNetname()}")
        if layer is not None and not pads[0].IsOnLayer(layer):
            fail(f"Pad {value} has no copper on that layer")
        return pads[0].GetPosition()

    def run(self, job):
        k, board, mm = self.k, self.live, self.k.FromMM
        lengths, new = Counter(), 0
        for ref in job.get("flip", []):
            part = self.part(ref)
            part.Flip(part.GetPosition(), k.FLIP_DIRECTION_LEFT_RIGHT)
        for ref, place in job.get("move", {}).items():
            part = self.part(ref)
            part.SetPosition(k.VECTOR2I(mm(float(place[0])), mm(float(place[1]))))
            if len(place) == 3:
                part.SetOrientationDegrees(place[2])
        gone = []
        for d in job.get("delete", []):
            net, (x1, y1, x2, y2) = self.net(d["net"]), d["box"]
            if d["kind"] not in ("track", "via", "pour"):
                fail("Delete one kind at a time: track, via or pour")
            for item in (board.Zones() if d["kind"] == "pour" else board.GetTracks()):
                if item.GetNetCode() != net.GetNetCode() or d["kind"] != "pour" and isinstance(item, k.PCB_VIA) != (d["kind"] == "via"):
                    continue
                ends = [item.Outline().CVertex(n) for n in range(item.Outline().TotalVertices())] if d["kind"] == "pour" \
                    else [item.GetStart(), item.GetEnd()]
                if all(mm(x1) <= p.x <= mm(x2) and mm(y1) <= p.y <= mm(y2) for p in ends):
                    gone.append(item)
        for item in {i.m_Uuid.AsString(): i for i in gone}.values():
            board.Delete(item)
        for t in job.get("track", []):
            net, layer = self.net(t["net"]), self.layer(t["layer"])
            width = mm(float(t["width"])) if "width" in t else net.GetNetClassSlow().GetTrackWidth()
            points = [self.spot(p, net, layer) for p in t["points"]]
            if len(points) < 2:
                fail("A track needs two points")
            for a, b in zip(points, points[1:]):
                item = k.PCB_TRACK(board)
                item.SetStart(a), item.SetEnd(b), item.SetWidth(width), item.SetLayer(layer), item.SetNet(net)
                board.Add(item)
                new += 1
                lengths[short(net.GetNetname()), k.ToMM(width)] += k.ToMM((a - b).EuclideanNorm())
        for v in job.get("via", []):
            net = self.net(v["net"])
            rules = net.GetNetClassSlow()
            for at in v["at"]:
                item = k.PCB_VIA(board)
                item.SetPosition(self.spot(at, net)), item.SetNet(net)
                item.SetWidth(mm(float(v["size"])) if "size" in v else rules.GetViaDiameter())
                item.SetDrill(mm(float(v["drill"])) if "drill" in v else rules.GetViaDrill())
                item.SetIsFree(True)  # keeps its net when it lands in another net's pour
                board.Add(item)
                new += 1
        for z in [*job.get("pour", []), *job.get("clear", [])]:
            if len(z["points"]) < 3:
                fail("A pour or a clear area needs three points")
            item = k.ZONE(board)
            item.SetLayer(self.layer(z["layer"]))
            item.Outline().NewOutline()
            for x, y in z["points"]:
                item.Outline().Append(mm(float(x)), mm(float(y)))
            if "net" not in z:
                item.SetIsRuleArea(True), item.SetDoNotAllowZoneFills(True)
                for allow in (item.SetDoNotAllowTracks, item.SetDoNotAllowVias, item.SetDoNotAllowPads, item.SetDoNotAllowFootprints):
                    allow(False)
                board.Add(item)
                new += 1
                continue
            item.SetNet(self.net(z["net"]))
            item.SetThermalReliefGap(mm(.5)), item.SetThermalReliefSpokeWidth(mm(.5))
            item.SetLocalClearance(mm(z.get("clearance", .2))), item.SetMinThickness(mm(z.get("minimum", .2)))
            item.SetAssignedPriority(z.get("priority", 0))
            item.SetPadConnection({"solid": k.ZONE_CONNECTION_FULL, "thermal": k.ZONE_CONNECTION_THERMAL,
                                   "none": k.ZONE_CONNECTION_NONE}[z.get("pads", "solid")])
            board.Add(item)
            new += 1
        k.ZONE_FILLER(board).Fill(board.Zones())
        k.SaveBoard(str(self.out), board)
        for end in (".kicad_pro", ".kicad_dru"):  # after saving, which rewrites the project file
            if (rules := self.source.with_suffix(end)).is_file():
                shutil.copy(rules, self.out.with_suffix(end))
        print(f"{len(job.get('move', {}))} parts moved, {new} copper items added, {len(gone)} removed in {self.out}")
        for (net, width), length in lengths.items():
            print(f"  {net}: {length:.2f} mm of track {width:g} mm wide")


def read(text):
    job = json.loads(text)
    unknown = job.keys() - {"move", "flip", *FIELDS} or {
        f"{kind}.{key}" for kind, allowed in FIELDS.items() for entry in job.get(kind, []) for key in entry.keys() - allowed}
    if unknown:
        fail(f"Unknown keys {sorted(unknown)}")
    if not any(job.values()):
        fail("The batch is empty")
    if job.get("flip") and len(job) > 1:
        fail("A flip has to be a batch of its own")
    return job


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("job", help="a JSON file, - for standard input, or undo")
    parser.add_argument("--project", help="folder of the KiCad project that must be open, to avoid editing another")
    parser.add_argument("--board", help="a saved board to copy, for a rehearsal")
    parser.add_argument("--out", help="where the rehearsal goes")
    args = parser.parse_args()
    if bool(args.project) == bool(args.board and args.out):
        parser.error("give --project for the open board, or --board and --out for a rehearsal")
    if args.board:
        import wx

        wx.Log.EnableLogging(False)
        app = wx.App(False)
        job = read(sys.stdin.read() if args.job == "-" else Path(args.job).read_text())
        try:
            return Copy(args.board, args.out).run(job)
        except (KeyError, ValueError, TypeError) as error:
            fail(f"Bad entry: {type(error).__name__} {str(error).splitlines()[0] if str(error) else ''}")
    board = Board(args.project)
    if args.job == "undo":
        board.kicad.run_action("common.Interactive.undo")
        return print("Undid the last step in KiCad")
    text = sys.stdin.read() if args.job == "-" else Path(args.job).read_text()
    job = read(text)
    if "flip" in job:
        parts = [board.parts.get(ref) or fail(f"No part {ref}") for ref in job["flip"]]
        return print(f"Flipped {len(board.live.flip_items(parts))} of {len(parts)} parts. Unsaved, one undo step.")
    try:
        new, moves, gone = changes(board, job)
    except (KeyError, ValueError, TypeError) as error:
        fail(f"Bad entry: {type(error).__name__} {str(error).splitlines()[0] if str(error) else ''}")
    if not (new or moves or gone):
        fail("The batch is empty or matched no copper")
    apply(board, new, moves, gone)
    print(f"{len(moves)} parts moved, {len(new)} copper items added, {len(gone)} removed. Unsaved, one undo step.")
    lengths = {}
    for item in new:
        if isinstance(item, Track):
            key = short(item.net.name), to_mm(item.width)
            lengths[key] = lengths.get(key, 0) + to_mm(math.hypot(item.start.x - item.end.x, item.start.y - item.end.y))
    for (net, width), length in lengths.items():
        print(f"  {net}: {length:.2f} mm of track {width:g} mm wide")


if __name__ == "__main__":
    main()
