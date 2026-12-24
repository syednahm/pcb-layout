"""Draw a close-up of part of a KiCad board. Reads the board and never changes it.

pcb closeup live:PROJECT_FOLDER --at U4,L1 --drc        the board open in KiCad, unsaved edits included
pcb closeup BOARD.kicad_pcb --box=10,20,40,50 --layers In1.Cu,Edge.Cuts
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

import cairosvg
import pcbnew
import wx
from PIL import Image

from plan import Plan, short

CLI = os.environ.get("KICAD_CLI") or shutil.which("kicad-cli") or "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
OUT = Path(tempfile.gettempdir()) / "kicad-closeup"
mm = pcbnew.ToMM


def sessions():
    """Project folder -> socket, for every board open in any KiCad window. A second KiCad gets a socket of its own."""
    from kipy import KiCad
    from kipy.errors import ApiError, ConnectionError
    from kipy.kicad import _default_socket_path

    first = _default_socket_path()
    here = Path(first.replace("ipc://", ""))
    others = [f"ipc://{p}" for p in sorted(here.parent.glob("api*.sock"))] if here.parent.is_dir() else []
    found = {}
    for socket in dict.fromkeys([first, *others]):
        try:
            board = KiCad(socket_path=socket, timeout_ms=5000).get_board()
            found.setdefault(Path(board.document.project.path).resolve(), []).append(socket)
        except (ApiError, ConnectionError):
            continue
    return found


def live_board(folder):
    """KiCad and the board of this project folder. Never another board that happens to be open."""
    from kipy import KiCad

    wanted, found = Path(folder).expanduser().resolve() if folder else None, sessions()
    if not found:
        raise SystemExit("No live board. Open it in KiCad's PCB editor with Preferences > Plugins > Enable KiCad API ticked.")
    if wanted not in found:
        names = "\n".join(f"  live:{p}" for p in found)
        raise SystemExit(("Say which board you mean, because several projects can be open." if wanted is None
                          else f"KiCad does not have {wanted} open.") + f" Nothing was changed. Open now:\n{names}")
    if len(found[wanted]) > 1:
        raise SystemExit(f"{wanted} is open in {len(found[wanted])} KiCad windows. Close all but one. Nothing was changed.")
    kicad = KiCad(socket_path=found[wanted][0], timeout_ms=20000)
    return kicad, kicad.get_board()


def is_live(source):
    return str(source).split(":", 1)[0] == "live"


def scratch(copy, project):
    """A temporary folder for this one board, because boards of different projects share file names."""
    project = str(project).partition(":")[2] if is_live(project) else project
    folder = OUT / f"{copy.stem}-{hashlib.sha1(str(Path(project).expanduser().resolve()).encode()).hexdigest()[:8]}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def live_copy(folder, source):
    """The board on screen in KiCad, unsaved edits included. Source is live:PROJECT_FOLDER"""
    _, board = live_board(source.partition(":")[2])
    copy = folder / board.name
    copy.write_text(board.get_as_string())
    return copy, Path(board.document.project.path)


def file_copy(source, folder):
    if source.suffix != ".kicad_pcb" or not source.is_file():
        raise SystemExit(f"Not a saved .kicad_pcb file: {source}")
    return Path(shutil.copy(source, folder)), source.parent


def load(source, name, work):
    folder = work / name
    folder.mkdir()
    copy, project = live_copy(folder, source) if is_live(source) else file_copy(Path(source), folder)
    rules = [r for end in (".kicad_pro", ".kicad_dru") if (r := project / (copy.stem + end)).is_file()]
    for rule in rules:
        shutil.copy(rule, folder)
    board = pcbnew.LoadBoard(str(copy))
    if len(board.Zones()):  # stale or empty pours would hide connections and spoil a heat calculation
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
        pcbnew.SaveBoard(str(copy), board)
        for rule in rules:  # saving can rewrite the project file
            shutil.copy(rule, folder)
    return copy, board


def box(item):
    b = item.GetBoundingBox(False) if isinstance(item, pcbnew.FOOTPRINT) else item.GetBoundingBox()
    return [mm(v) for v in (b.GetLeft(), b.GetTop(), b.GetRight(), b.GetBottom())]


def union(boxes):
    a, b, c, d = zip(*boxes)
    return [min(a), min(b), max(c), max(d)]


def selected(source):
    """Parts the user has selected in KiCad, directly or through one of their pads."""
    _, board = live_board(source.partition(":")[2])
    chosen = list(board.get_selection())
    ids = {i.id.value for i in chosen}
    parts = [f for f in board.get_footprints()
             if f.id.value in ids or ids & {p.id.value for p in f.definition.pads}]
    if not parts:
        raise SystemExit("Nothing with a part reference is selected in KiCad")
    return [f.reference_field.text.value for f in parts]


def touches(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def area(board, args):
    if args.box:
        return args.box
    if not args.at:
        edge = board.GetBoardEdgesBoundingBox()
        r = [mm(v) for v in (edge.GetLeft(), edge.GetTop(), edge.GetRight(), edge.GetBottom())]
    else:
        parts = {ref: board.FindFootprintByReference(ref) for ref in args.at}
        missing = [ref for ref, part in parts.items() if part is None]
        if missing:
            raise SystemExit("No part " + " ".join(missing))
        r = union([box(p) for p in parts.values()])
    return [r[0] - args.margin, r[1] - args.margin, r[2] + args.margin, r[3] + args.margin]


def drc(copy):
    report = copy.with_suffix(".json")
    subprocess.run([CLI, "pcb", "drc", "--refill-zones", "--severity-all", "--format", "json",
                    "-o", report, copy], capture_output=True, text=True)
    if not report.is_file():
        raise SystemExit("KiCad's rule check did not run")
    found = json.loads(report.read_text())
    # These compare a part with its library, which courtyards added by prepare.py always change.
    found["violations"] = [v for v in found["violations"] if not v["type"].startswith("lib_footprint")]
    lettering = [v for v in found["violations"] if v["type"].startswith("silk_") or v["type"].startswith("text_")]
    found["violations"] = [v for v in found["violations"] if v not in lettering]
    found["lettering"] = len(lettering)
    return found


def net_shapes(board, nets, layer):
    """Outlines of every pad, track, via and filled zone on the named nets."""
    shapes = pcbnew.SHAPE_POLY_SET()
    items = [*board.GetPads(), *board.GetTracks()]
    for item in items:
        if item.GetNetname() in nets and item.IsOnLayer(layer):
            item.TransformShapeToPolygon(shapes, layer, 0, pcbnew.FromMM(0.005), pcbnew.ERROR_INSIDE)
    for zone in board.Zones():
        if zone.GetNetname() in nets and zone.IsOnLayer(layer) and zone.HasFilledPolysForLayer(layer):
            shapes.Append(zone.GetFilledPolysList(layer))
    shapes.Simplify()
    path = []
    for i in range(shapes.OutlineCount()):
        rings = [shapes.Outline(i)] + [shapes.Hole(i, h) for h in range(shapes.HoleCount(i))]
        for ring in rings:
            points = [ring.CPoint(k) for k in range(ring.PointCount())]
            path.append("M" + "L".join(f"{mm(p.x):.4f},{mm(p.y):.4f}" for p in points) + "Z")
    return "".join(path)


def draw(copy, board, r, args, report):
    """One SVG in board millimetres: copper layers, then names, ruler and rule errors."""
    w, h = r[2] - r[0], r[3] - r[1]
    px = args.size / max(w, h)
    small = 11 / px  # text height that stays readable, in mm
    folder = copy.parent / "svg"
    command = [CLI, "pcb", "export", "svg", "--mode-multi", "--exclude-drawing-sheet", "--check-zones",
               "--page-size-mode", "0", "--layers", ",".join(args.layers), "-o", folder, copy]
    result = subprocess.run(command, capture_output=True, text=True)
    art = []
    for layer in args.layers:
        name = board.GetLayerName(board.GetLayerID(layer)).replace(".", "_")
        found = list(folder.glob(f"*-{name}.svg"))
        if not found:
            raise SystemExit(f"KiCad drew no {layer}: {result.stderr.strip()[-300:]}")
        text = found[0].read_text()
        body = text[text.index("<g"):text.rindex("</svg>")]
        solid = 0.3 if args.net and layer.endswith(".Cu") else 0.75 if layer.endswith(".Cu") else 1
        art.append(f'<g opacity="{solid}">{body}</g>')
    for layer in args.layers:
        if args.net and layer.endswith(".Cu"):
            path = net_shapes(board, args.net, board.GetLayerID(layer))
            colour = {"F.Cu": "#ff5a5a", "B.Cu": "#5aa0ff"}.get(layer, "#e8d44d")
            art.append(f'<path d="{path}" fill="{colour}" fill-opacity=".85" fill-rule="evenodd"/>')

    def label(x, y, text, size, colour="#fff", anchor="middle", turn=0):
        # Outline first, then fill, so that text stays readable on copper.
        for style in (f'stroke="#001023" stroke-width="{size * .25:.3f}" stroke-linejoin="round"', ""):
            art.append(f'<text x="{x:.3f}" y="{y + size * .35:.3f}" font-size="{size:.3f}" text-anchor="{anchor}" '
                       f'font-family="Helvetica" fill="{colour}" transform="rotate({turn} {x:.3f} {y:.3f})" '
                       f'{style}>{escape(text)}</text>')

    shown = {board.GetLayerID(l) for l in args.layers}
    parts = [f for f in board.GetFootprints() if touches(box(f), r)
             and any(p.IsOnLayer(l) for p in f.Pads() for l in shown)]
    for part in parts:
        for pad in part.Pads():
            b = box(pad)
            if not touches(b, r) or not any(pad.IsOnLayer(l) for l in shown):
                continue
            text = " ".join(filter(None, (pad.GetNumber(), short(pad.GetNetname()))))
            wide, tall = b[2] - b[0], b[3] - b[1]
            fit = min(max(wide, tall) / max(len(text), 1) * 1.55, min(wide, tall) * .7)
            if fit * px >= 8:
                label((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, text, min(fit, small * 1.3), turn=-90 if tall > wide else 0)
    for part in parts:
        b = box(part)
        if max(b[2] - b[0], b[3] - b[1]) * px < 14 and part.GetReference() not in (args.at or []):
            continue  # zoomed out too far to read
        label((b[0] + b[2]) / 2, b[1] - small * .4, part.GetReference(), small * 1.2, "#7dffb0")

    notes = []
    if report:
        for link in report["unconnected_items"]:
            (a, b) = [i["pos"] for i in link["items"][:2]]
            if touches([min(a["x"], b["x"]), min(a["y"], b["y"]), max(a["x"], b["x"]), max(a["y"], b["y"])], r):
                art.append(f'<line x1="{a["x"]}" y1="{a["y"]}" x2="{b["x"]}" y2="{b["y"]}" stroke="#fff" '
                           f'stroke-opacity=".5" stroke-width="{1.2 / px}" stroke-dasharray="{5 / px}"/>')
        for v in sorted(report["violations"], key=lambda v: v["severity"]):
            # Pads and vias are where the fault is. KiCad gives a track's start point only.
            at = [i["pos"] for i in sorted(v["items"], key=lambda i: i["description"].startswith("Track"))]
            here = [p for p in at if touches([p["x"], p["y"], p["x"], p["y"]], r)]
            if not here:
                continue
            notes.append(f'{v["severity"]} {v["type"]}: {v["description"]} | '
                         + " / ".join(i["description"] for i in v["items"]))
            p = here[0]
            art.append(f'<circle cx="{p["x"]}" cy="{p["y"]}" r="{9 / px}" fill="none" stroke="#ff2bd6" stroke-width="{2.5 / px}"/>')
            label(p["x"] + 12 / px, p["y"] - 12 / px, str(len(notes)), small * 1.2, "#ff2bd6")

    step = next(s for s in (.1, .2, .5, 1, 2, 5, 10, 20, 50, 100) if max(w, h) / s <= 14)
    for axis in (0, 1):
        k = math.ceil(r[axis] / step)
        while k * step <= r[axis + 2]:
            v = k * step
            line = (v, r[1], v, r[3]) if axis == 0 else (r[0], v, r[2], v)
            art.append('<line x1="%f" y1="%f" x2="%f" y2="%f" stroke="#fff" stroke-opacity=".12" stroke-width="%f"/>' % (*line, 1 / px))
            at = (v, r[1] + small * .8) if axis == 0 else (r[0] + small * .3, v)
            label(*at, f"{v:g}", small * .9, "#9ab", "middle" if axis == 0 else "start")
            k += 1
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
           f'width="{w * px:.0f}" height="{h * px:.0f}" viewBox="{r[0]} {r[1]} {w} {h}">'
           f'<rect x="{r[0]}" y="{r[1]}" width="{w}" height="{h}" fill="#001023"/>{"".join(art)}</svg>')
    png = copy.with_suffix(".png")
    cairosvg.svg2png(bytestring=svg.encode(), write_to=str(png))
    return Image.open(png).convert("RGB"), notes


def near(board, ref, plan):
    """Distance from the small parts around this chip to its closest pad on the same net, nearest first.
    With a plan, only the parts of the chip's own zones. Rule checks do not catch a far capacitor."""
    chip = board.FindFootprintByReference(ref)
    if not chip:
        raise SystemExit(f"No part {ref}")
    homes = Plan(plan).homes() if plan else {}
    block = {r for r, h in homes.items() if set(h) & set(homes.get(ref, []))} or {f.GetReference() for f in board.GetFootprints()}
    found = []
    for part in board.GetFootprints():
        if part.GetReference() not in block or part.GetReference()[0] not in "CRLDY" or not 2 <= len(part.Pads()) <= 4:
            continue
        gaps = [(mm(math.dist(a.GetPosition(), b.GetPosition())), b.GetNumber(), short(a.GetNetname()))
                for a in part.Pads() for b in chip.Pads()
                if a.GetNetname() and a.GetNetname() == b.GetNetname() and "GND" not in a.GetNetname()]
        if gaps:
            gap, pin, net = min(gaps)
            text = f"{part.GetReference()} {part.GetValue()}: {gap:.1f} mm to {ref}.{pin} {net}"
            ground = [mm(math.dist(a.GetPosition(), b.GetPosition())) for a in part.Pads() for b in chip.Pads()
                      if a.GetNetname() == b.GetNetname() and "GND" in a.GetNetname()]
            if ground:
                text += f", {min(ground):.1f} mm to its GND"
            found.append((gap, text))
    return [text for _, text in sorted(found)[:40]]


def pads(board, refs):
    """Pad centres, sizes and courtyard as placed, for working out moves and pours."""
    lines = []
    for ref in refs:
        part = board.FindFootprintByReference(ref)
        if not part:
            raise SystemExit(f"No part {ref}")
        at, yard = part.GetPosition(), [g for g in part.GraphicalItems() if g.GetLayer() in (pcbnew.F_CrtYd, pcbnew.B_CrtYd)]
        room = " ".join(f"{v:.2f}" for v in union([box(g) for g in yard])) if yard else "none"
        lines.append(f"{ref} at {mm(at.x):.3f}, {mm(at.y):.3f}, {part.GetOrientationDegrees():g} degrees, courtyard {room}")
        for pad in filter(lambda p: p.GetNumber(), part.Pads()):
            b = box(pad)
            lines.append(f"  {pad.GetNumber()} {short(pad.GetNetname()) or 'no net'}: "
                         f"{(b[0] + b[2]) / 2:.3f}, {(b[1] + b[3]) / 2:.3f}, {b[2] - b[0]:.2f} x {b[3] - b[1]:.2f}")
    return lines


def changes(old, new):
    def places(board):
        return {f.GetReference(): (round(mm(f.GetPosition().x), 3), round(mm(f.GetPosition().y), 3),
                                   round(f.GetOrientationDegrees(), 1), "back" if f.IsFlipped() else "front")
                for f in board.GetFootprints()}

    def copper(board):
        return {(t.GetClass(), t.GetNetname(), t.GetLayerName(), t.GetStart().x, t.GetStart().y, t.GetEnd().x,
                 t.GetEnd().y, t.GetWidth(pcbnew.F_Cu) if isinstance(t, pcbnew.PCB_VIA) else t.GetWidth())
                for t in board.GetTracks()}

    a, b = places(old), places(new)
    lines = [f"{ref}: {a.get(ref, 'absent')} -> {b.get(ref, 'absent')}" for ref in sorted(a.keys() | b.keys())
             if a.get(ref) != b.get(ref)]
    a, b = copper(old), copper(new)
    if a != b:
        lines.append(f"tracks and vias: {len(b - a)} added, {len(a - b)} removed")
    return lines or ["no part or track changes"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("board", help="a .kicad_pcb file, or live:PROJECT_FOLDER for the board open in KiCad")
    p.add_argument("--at", type=lambda s: s.split(","), help="parts to frame, for example U4,L1, or selected")
    p.add_argument("--box", type=lambda s: [float(v) for v in s.split(",")], help="x1,y1,x2,y2 in board mm")
    p.add_argument("--margin", type=float, default=3, help="mm around the parts")
    p.add_argument("--layers", type=lambda s: s.split(","), default=["B.Cu", "F.Cu", "F.CrtYd", "Edge.Cuts"],
                   help="drawn in this order, last on top")
    p.add_argument("--net", type=lambda s: s.split(","), help="nets to light up; other copper is dimmed")
    p.add_argument("--drc", action="store_true", help="mark KiCad rule errors and missing connections")
    p.add_argument("--near", help="also list how far small parts are from this chip's pins, for example U4")
    p.add_argument("--plan", help="layout plan, so that --near lists only the chip's own zone")
    p.add_argument("--pads", type=lambda s: s.split(","), help="also list pad centres and sizes of these parts, for example U4,L1")
    p.add_argument("--before", help="older .kicad_pcb to draw on the left of the same area")
    p.add_argument("--size", type=int, default=1200, help="longest side in pixels, per picture")
    p.add_argument("-o", "--output", type=Path, help="PNG path, default in the temporary folder")
    args = p.parse_args()
    wx.Log.EnableLogging(False)
    app = wx.App(False)  # KiCad's Python needs one, and it must stay referenced
    if args.at == ["selected"]:
        args.at = selected(args.board)
        print("Selected in KiCad:", ", ".join(args.at))
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        copy, board = load(args.board, "new", work)
        names = {n for n in map(str, board.GetNetsByName().keys())}
        if args.net and set(args.net) - names:
            raise SystemExit("No net " + " ".join(sorted(set(args.net) - names)))
        if args.near:
            print("\n".join(near(board, args.near, args.plan)))
        if args.pads:
            print("\n".join(pads(board, args.pads)))
        r = area(board, args)
        if r[2] <= r[0] or r[3] <= r[1]:
            raise SystemExit("Empty area. The box is x1,y1,x2,y2 with the smaller values first.")
        report = drc(copy) if args.drc else None
        board.BuildConnectivity()
        missing = board.GetConnectivity().GetUnconnectedCount(False)
        picture, notes = draw(copy, board, r, args, report)
        if args.before:
            old_copy, old = load(args.before, "old", work)
            left, _ = draw(old_copy, old, r, args, None)
            both = Image.new("RGB", (left.width + picture.width + 12, picture.height), "white")
            both.paste(left, (0, 0))
            both.paste(picture, (left.width + 12, 0))
            picture = both
            print("\n".join(changes(old, board)))
        output = args.output or scratch(copy, args.board) / f"{'-'.join(args.at or ['area'])[:40]}.png"
        picture.save(output)
        # Keep the drawn board beside the picture, ready to be the next --before.
        shutil.copy(copy, output.with_suffix(".kicad_pcb"))
    print(f"{output}  {picture.width}x{picture.height}  area {', '.join(f'{v:.1f}' for v in r)} mm")
    if args.drc:
        print(f"{len(notes)} rule findings here, {len(report['violations'])} on the board, "
              f"{missing} missing connections on the board, {report['lettering']} silkscreen warnings not shown")
        if len(report["unconnected_items"]) < missing:
            print("KiCad lists only the first 499 missing connections, so dashed lines may be absent here.")
        print("\n".join(f"{i}. {n}" for i, n in enumerate(notes[:25], 1)))


if __name__ == "__main__":
    main()
