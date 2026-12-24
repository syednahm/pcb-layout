"""Propose routes for minor nets. Changes nothing itself.

pcb autoroute BOARD --plan PLAN.md PWRKEY RESET_N "Net-(U4-CT)"         BOARD is a .kicad_pcb file or live:PROJECT_FOLDER

KiCadRoutingTools routes the named nets on a private copy, without network access. The result is
accepted only if every net connects, nothing else moved and KiCad's rule check finds nothing new.
It is saved as a batch for edit.py, with a picture to judge first. Nets in the plan's Signals and
Power paths tables, and switching, feedback and crystal nets, are refused: those are routed by hand.

It needs KiCadRoutingTools (MIT, local) in ~/Developer/KiCadRoutingTools or KICAD_ROUTING_TOOLS:
  git clone --depth 1 --branch v0.24.19 https://github.com/drandyhaas/KiCadRoutingTools.git ~/Developer/KiCadRoutingTools
  cd ~/Developer/KiCadRoutingTools && python3.12 -m venv .venv
  .venv/bin/pip install numpy scipy shapely pillow && .venv/bin/python build_router.py --tag v0.24.19
"""
import argparse
import collections
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pcbnew
import wx

from closeup import drc, file_copy, is_live, live_copy, mm, scratch
from plan import Plan, listed, matches, short

ROUTER = Path(os.environ.get("KICAD_ROUTING_TOOLS", Path.home() / "Developer/KiCadRoutingTools"))
VERSION = "0.24.19"
BY_HAND = re.compile(r"XTAL|OSC|ANT|USB_|(^|[-_/])(SW|FB|ILM|ILIM|TS|BTST|BST|BOOT|REGN|PMID|VCC|COMP|SENSE?[PN]?|INA[+-]|CC[12])\d?\)?$")
SANDBOX = """(version 1)(allow default)(deny network*)(deny file-write*)
(allow file-write* (subpath "{work}") (subpath "/private/var/folders") (literal "/dev/null"))"""


def pick(board, wanted, plan):
    """Full net names, refused when unknown, sensitive or not placed yet."""
    names = [str(n) for n in board.GetNetsByName().keys() if str(n)]
    edge = board.GetBoardEdgesBoundingBox()
    ruled = [p for row in plan.rows("Signals") for p in listed(row["Nets"])]
    pads = {pad for row in plan.paths().values() for piece in row["pieces"] for pad in " ".join(piece).split()}
    power = {p.GetNetname() for p in board.GetPads() if f"{p.GetParentFootprint().GetReference()}.{p.GetNumber()}" in pads}
    chosen = []
    for want in wanted:
        found = [n for n in names if n == want or short(n) == want]
        if len(found) != 1:
            raise SystemExit(f"Net {want} matches {found or 'nothing'}")
        name = found[0]
        if name in power or matches(name, ruled) or BY_HAND.search(name) or name in plan.grounds():
            raise SystemExit(f"{name} is routed by hand, by the plan's rules or because it is switching, sensing or ground.")
        off = {p.GetParentFootprint().GetReference() for p in board.GetPads()
               if p.GetNetname() == name and not edge.Contains(p.GetPosition())}
        if off:
            raise SystemExit(f"{name} needs {', '.join(sorted(off))}, still outside the board. Place it first.")
        chosen.append(name)
    return chosen


def contents(board):
    parts = {f.GetReference(): (f.GetPosition().x, f.GetPosition().y, f.GetOrientationDegrees(), f.GetLayer())
             for f in board.GetFootprints()}
    copper = set()
    for t in board.GetTracks():
        via = isinstance(t, pcbnew.PCB_VIA)
        copper.add(("via" if via else "track", t.GetNetname(), t.GetLayerName(), t.GetStart().x, t.GetStart().y,
                    t.GetEnd().x, t.GetEnd().y, t.GetWidth(pcbnew.F_Cu) if via else t.GetWidth(),
                    t.GetDrillValue() if via else 0))
    return parts, copper, len(board.Zones())


def errors(copy):
    # KiCad may name another piece of the same track for an old fault, so compare without lengths
    return collections.Counter((v["type"], tuple(sorted(re.sub(r", length.*| on [FBIn\\d.]+Cu.*", "", i["description"]) for i in v["items"])))
                               for v in drc(copy)["violations"] if v["severity"] == "error")


def open_joins(board, name):
    """How many separate pieces of copper the net's pads still form, less one."""
    links = board.GetConnectivity()
    left = {p.m_Uuid.AsString(): p for p in board.GetPads() if p.GetNetname() == name}
    pieces = 0
    while left:
        pieces += 1
        queue = [left.popitem()[1]]
        seen = set()
        while queue:
            for item in links.GetConnectedItems(queue.pop()):
                key = item.m_Uuid.AsString()
                if key not in seen and item.GetNetname() == name:
                    seen.add(key)
                    left.pop(key, None)
                    queue.append(item)
    return pieces - 1


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("board", help="a .kicad_pcb file, or live:PROJECT_FOLDER")
    parser.add_argument("nets", nargs="+", help="full or short net names")
    parser.add_argument("--plan", required=True)
    args = parser.parse_args()
    if not (ROUTER / "VERSION").is_file() or (ROUTER / "VERSION").read_text().strip() != VERSION:
        raise SystemExit(f"{ROUTER} must hold KiCadRoutingTools {VERSION}, an optional router. Get it from "
                         "github.com/drandyhaas/KiCadRoutingTools, or draw these nets by hand.")
    wx.Log.EnableLogging(False)
    app = wx.App(False)
    plan = Plan(args.plan)
    routable = [name for name, *_ in plan.copper()[0] if name not in {r["Layer"] for r in plan.rows("Planes")} or name == "B.Cu"]
    guard = shutil.which("sandbox-exec")  # macOS. Elsewhere the router runs without this guard
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp).resolve()
        copy, project = live_copy(work, args.board) if is_live(args.board) else file_copy(Path(args.board), work)
        out = scratch(copy, args.board)
        routed = work / f"{copy.stem}-routed.kicad_pcb"
        for end in (".kicad_pro", ".kicad_dru"):
            if (rules := (project / copy.stem).with_suffix(end)).is_file():
                copy.with_suffix(end).write_text(rules.read_text())
        before = pcbnew.LoadBoard(str(copy))
        nets = pick(before, args.nets, plan)
        profile = work / "router.sb"
        profile.write_text(SANDBOX.format(work=work))
        run = subprocess.run(
            [*([guard, "-f", profile] if guard else []), ROUTER / ".venv/bin/python", "-B", ROUTER / "py_router/route.py", copy,
             routed, "--nets", *nets, "--layers", *routable, "--fab-tier", "standard",
             "--escalation", "off"], capture_output=True, text=True, timeout=300)
        if not routed.is_file():
            raise SystemExit(f"The router failed: {(run.stdout + run.stderr)[-600:]}")
        for end in (".kicad_pro", ".kicad_dru"):  # the router rewrites rules, so judge it by ours
            if copy.with_suffix(end).is_file():
                routed.with_suffix(end).write_text(copy.with_suffix(end).read_text())
        after = pcbnew.LoadBoard(str(routed))
        after.BuildConnectivity()
        old, new = contents(before), contents(after)
        added = new[1] - old[1]
        problems = []
        if old[0] != new[0] or old[2] != new[2] or not old[1] <= new[1]:
            problems.append("it changed parts, pours or existing copper")
        if {a[1] for a in added} - set(nets):
            problems.append("it added copper on other nets")
        small = [p for p in after.GetPads() if p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD and mm(mm(p.GetBoundingBox().GetArea())) < 4]
        inside = sorted({f"{p.GetParentFootprint().GetReference()}.{p.GetNumber()}" for a in added if a[0] == "via" for p in small
                         if p.HitTest(pcbnew.VECTOR2I(a[3], a[4]))})
        if inside:
            problems.append("it put vias inside solder pads: " + ", ".join(inside))
        still = [short(n) for n in nets if open_joins(after, n)]
        if still:
            problems.append("not connected: " + ", ".join(still))
        with ThreadPoolExecutor() as pool:
            now, was = pool.map(errors, (routed, copy))
        fresh = now - was
        problems += sorted({f"new {kind}: {' / '.join(items)}" for kind, items in fresh})
        batch = {"track": [], "via": []}
        length = collections.Counter()
        for kind, net, layer, x1, y1, x2, y2, width, drill in sorted(added):
            if kind == "via":
                batch["via"].append({"net": net, "at": [[mm(x1), mm(y1)]], "size": mm(width), "drill": mm(drill)})
            else:
                batch["track"].append({"net": net, "layer": layer, "width": mm(width),
                                       "points": [[mm(x1), mm(y1)], [mm(x2), mm(y2)]]})
                length[net] += math.hypot(mm(x2 - x1), mm(y2 - y1))
        for net in nets:
            pads = [p.GetPosition() for p in after.GetPads() if p.GetNetname() == net]
            span = mm(max(p.x for p in pads) - min(p.x for p in pads) + max(p.y for p in pads) - min(p.y for p in pads))
            vias = sum(v["net"] == net for v in batch["via"])
            print(f"{short(net)}: {length[net]:.1f} mm, {vias} vias" + ("  DETOUR" if length[net] > 1.5 * span + 2 else ""))
        picture = out / f"{copy.stem}-proposal.kicad_pcb"
        picture.write_text(routed.read_text())
        for end in (".kicad_pro", ".kicad_dru"):
            if copy.with_suffix(end).is_file():
                picture.with_suffix(end).write_text(copy.with_suffix(end).read_text())
        job = out / f"{copy.stem}-proposal.json"
        job.unlink(missing_ok=True)
        if problems:
            raise SystemExit("REFUSED, no batch written:\n  " + "\n  ".join(problems[:15]) + f"\nLook at {picture}")
        job.write_text(json.dumps(batch))
        print(f"Look first: pcb closeup {picture} --at PARTS\nThen apply it: pcb edit {job}")


if __name__ == "__main__":
    main()
