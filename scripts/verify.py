"""Run every check on one board at once, for the end of a batch or a stage.

pcb verify BOARD --plan PLAN.md [--schematic TOP.kicad_sch]

KiCad's rule check, the plan check and the voltage drops run side by side on one snapshot. Findings listed in the
plan's Known findings table are set aside with their count. Anything else is printed. The snapshot is kept.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import wx

from closeup import CLI, OUT, load
from plan import Plan, number


# One unreadable rule makes KiCad drop all custom rules and still report success. This one always fires, so silence means that.
CANARY = '\n(rule "pcb verify canary" (condition "A.Layer == \'Edge.Cuts\'") (constraint assertion "1 == 2"))\n'


def unreadable(text, folder):
    """The names of the custom rules KiCad cannot read, found by trying each alone on an empty board."""
    import pcbnew

    board, line = pcbnew.BOARD(), pcbnew.PCB_SHAPE()
    line.SetLayer(pcbnew.Edge_Cuts), line.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(5), 0))
    board.Add(line)

    def fails(item):
        n, rule = item
        alone = folder / f"rule{n}.kicad_pcb"
        alone.with_suffix(".kicad_dru").write_text("(version 1)\n" + rule + CANARY)
        subprocess.run([CLI, "pcb", "drc", "--format", "json", "-o", alone.with_suffix(".json"), alone], capture_output=True)
        return "canary" not in alone.with_suffix(".json").read_text()

    rules = list(enumerate(re.split(r"(?m)^(?=\s*\(rule\b)", text)[1:]))
    folder.mkdir()
    for n, _ in rules:
        pcbnew.SaveBoard(str(folder / f"rule{n}.kicad_pcb"), board)
    with ThreadPoolExecutor(6) as pool:
        return [rule.strip().splitlines()[0][:90] for (_, rule), bad in zip(rules, pool.map(fails, rules)) if bad]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("board", help="a .kicad_pcb file, or live:PROJECT_FOLDER")
    parser.add_argument("--plan", required=True)
    parser.add_argument("--schematic", type=Path, help="also compare with this schematic")
    args = parser.parse_args()
    wx.Log.EnableLogging(False)
    app = wx.App(False)
    plan, here = Plan(args.plan), Path(__file__).parent
    OUT.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="verify-", dir=OUT))
    copy, board = load(args.board, "board", work)
    rules = [CLI, "pcb", "drc", "--severity-all", "--format", "json", "-o", copy.with_suffix(".json")]
    if args.schematic:  # KiCad compares with the schematic beside the board, and only reads it
        for sheet in args.schematic.parent.rglob("*.kicad_sch"):
            target = copy.parent / sheet.relative_to(args.schematic.parent)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(sheet, target if sheet != args.schematic else copy.with_suffix(".kicad_sch"))
        rules.append("--schematic-parity")
    custom = copy.with_suffix(".kicad_dru")
    if custom.is_file():
        custom.write_text(custom.read_text() + CANARY)
    start = lambda command: subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    tool = lambda name: start([sys.executable, here / f"{name}.py", copy, "--plan", args.plan])
    jobs = {"rules": start([*rules, copy]), "check": tool("check"), "power": tool("power")}
    said = {name: (*job.communicate(), job.returncode) for name, job in jobs.items()}
    if not copy.with_suffix(".json").is_file():
        raise SystemExit(f"KiCad's rule check did not run: {said['rules'][1][-400:]}")
    report = json.loads(copy.with_suffix(".json").read_text())
    kinds, bad = defaultdict(list), False
    if custom.is_file() and not any("canary" in v["description"] for v in report["violations"]):
        bad = True
        broken = unreadable(custom.read_text().replace(CANARY, ""), work / "rules")
        print("PROBLEM KiCad cannot read the custom rules of this board, so it checks NONE of them. Faulty: "
              + ("; ".join(broken) or "something outside the rules") + ". Fix it in Board Setup, Custom Rules, then Check rule syntax")
    groups = {"the rules": kinds, "the schematic": defaultdict(list)}
    for d in report.get("schematic_parity", []):
        if "field" not in d["type"]:  # text fields do not change the circuit
            groups["the schematic"][d["type"]].append(d["description"])
    for v in report["violations"]:
        if "canary" not in v["description"] and not v["type"].startswith(("silk_", "text_", "lib_footprint")):
            kinds[v["type"]].append(v["description"] + " | " + " / ".join(i["description"] for i in v["items"]))
    print("Rule check, lettering and library notes left out:")
    for group, kind, found in [(g, k, f) for g, some in groups.items() for k, f in sorted(some.items())]:
        for r in (r for r in plan.rows("Known findings") if r["Rule"] == kind):
            known = [f for f in found if r["Where"].lower() == "any" or any(w.strip() in f for w in r["Where"].split(","))]
            most = int(number(r["Count"]))
            print(f"  known  {kind}: {len(known)} of {most}, {r['Why accepted']}")
            found = [f for f in found if f not in known] + known[most:]
        if found:
            bad = True
            print(f"  NEW    {kind}{' (differs from the schematic)' if group == 'the schematic' else ''}: {len(found)}\n"
                  + "\n".join(f"           {f[:200]}" for f in list(dict.fromkeys(found))[:6]))
    if not any(groups.values()):
        print("  nothing")
    print(f"  missing connections: {len(report['unconnected_items'])}" + (" or more, KiCad stops there" if len(report["unconnected_items"]) >= 499 else ""))
    if args.schematic and not groups["the schematic"]:
        print("  same circuit as the schematic")
    for name in ("check", "power"):
        out, error, code = said[name]
        print(f"\n{name}:\n{out.strip()}" + (f"\n{error.strip()[-600:]}" if code and not out.strip() else ""))
        bad |= bool(code)
    print(f"\nSnapshot: {copy}")
    raise SystemExit(bad)


if __name__ == "__main__":
    main()
