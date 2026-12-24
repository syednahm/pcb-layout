"""Read a layout plan, and check it against the board before anything is placed.

pcb plan PLAN.md [BOARD]

The plan is a Markdown page with fixed tables. It is the only home for the board's numbers: every other tool reads
them here. FIX must be settled now. UNKNOWN is a cell marked with a question mark, whose row the tools skip. Settle it
before the stage that needs it.
"""
import argparse
import fnmatch
import re
from pathlib import Path

# Heading -> the columns the tools read. A plan may add columns, and leave out a table that is not marked needed.
TABLES = {
    "Board": ["Item", "Value"], "Stackup": ["Layer", "Thickness", "Dk"], "Planes": ["Layer", "Net"],
    "Zones": ["Zone", "Box", "Parts"], "Layout sources": ["Part", "Document", "Page", "What it asks"],
    "Power paths": ["Path", "Average A", "Peak A", "Width mm", "Limit mV", "Pads", "Basis"],
    "Signals": ["Signal", "Nets", "Width mm", "Gap mm", "Layers", "Max vias", "Max length mm", "Mismatch mm", "Source"],
    "Parts at their pins": ["Parts", "Pins", "Limit mm", "Source"], "Distances": ["A", "B", "At least mm", "Why"],
    "Low areas": ["Area", "Box", "Max height mm"], "Part heights": ["Parts", "Height mm", "Source"],
    "Heat": ["Part", "Watts", "Board limit C", "Source"], "Switching loops": ["Loop", "Pads", "Limit mm", "Source"],
    "Keep apart": ["Nets", "From", "Clearance mm", "Why"],
    "Known findings": ["Rule", "Where", "Count", "Why accepted"],
}
NEEDED = ("Board", "Stackup")  # a review of a finished board can do with these and the tables it wants checked
FULL = ("Zones", "Layout sources", "Power paths", "Signals", "Parts at their pins")
SETTINGS = {"Size mm", "Copper layers", "Edge room mm", "Edge parts", "Back parts", "Copper temperature C",
            "Via mm", "Smallest via mm", "Clearance mm", "Ambient C", "Air W/m2K", "Ground nets"}


def number(cell, what="value"):
    found = re.search(r"\d+(?:\.\d+)?", cell)
    if not found:
        raise SystemExit(f"The plan has no number for {what}: '{cell}'")
    return float(found.group())


def optional(cell):
    return number(cell) if re.search(r"\d", cell) else None


def references(cell):
    """R1, R3–R5 -> R1 R3 R4 R5. Works with a hyphen or a dash."""
    found = []
    for a, first, last in re.findall(r"\b([A-Z]+)(\d+)(?:\s*[-–]\s*[A-Z]*(\d+))?", cell):
        found += [f"{a}{n}" for n in range(int(first), int(last or first) + 1)]
    return found


def listed(cell):
    return [part.strip() for part in cell.split(",") if part.strip() and part.strip().lower() not in ("none", "-", "–")]


def pin_names(cell):
    """U1.4, U1.5 or U1.4 U1.5"""
    return listed(re.sub(r"[\s;]+", ",", cell))


def clean(cell, keep_stars):
    """A cell without Markdown. In the Signals table a * is a wildcard, not bold."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", cell.replace("`", ""))
    return (text if keep_stars else text.replace("*", "")).strip()


def corners(cell, name):
    """x, y, width, height -> x1, y1, x2, y2"""
    n = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", cell)]
    if len(n) != 4:
        raise SystemExit(f"{name} needs a box as x, y, width, height, not '{cell}'")
    return [n[0], n[1], n[0] + n[2], n[1] + n[3]]


class Plan:
    def __init__(self, path):
        self.path, self.tables = Path(path), {}
        if not self.path.is_file():
            raise SystemExit(f"No plan at {path}. Start one from assets/plan-template.md.")
        heading, header = None, None
        for line in self.path.read_text().splitlines():
            if line.startswith("#"):
                heading, header = line.lstrip("#").strip(), None
            elif line.startswith("|") and heading in TABLES:
                cells = [clean(c, heading in ("Signals", "Keep apart")) for c in line.strip().strip("|").split("|")]
                if header is None:
                    header = cells
                    if missing := [c for c in TABLES[heading] if c not in header]:
                        raise SystemExit(f"The plan's '{heading}' table has no column {missing}")
                    self.tables.setdefault(heading, [])
                elif not set("".join(cells)) <= set("-: "):
                    if len(cells) != len(header):
                        raise SystemExit(f"'{heading}' has a row with {len(cells)} cells, expected {len(header)}: {line}")
                    self.tables[heading].append(dict(zip(header, cells)))
        if missing := [n for n in NEEDED if n not in self.tables]:
            raise SystemExit(f"The plan has no table under {missing}")
        self.settings = {r["Item"]: r["Value"] for r in self.tables["Board"]}
        size = re.findall(r"\d+(?:\.\d+)?", self.settings.get("Size mm", ""))
        if len(size) != 2:
            raise SystemExit("The plan's Board table needs 'Size mm' as width × height")
        self.width, self.height = map(float, size)

    def rows(self, name):
        return [r for r in self.tables.get(name, []) if "?" not in "".join(r.values())]

    def setting(self, name, default):
        value = self.settings.get(name, "")
        return number(value, name) if re.search(r"\d", value) else default

    def parts(self, name):
        return references(self.settings.get(name, ""))

    def zones(self):
        return {r["Zone"]: corners(r["Box"], r["Zone"]) for r in self.rows("Zones")}

    def homes(self):
        """Part -> every zone whose row lists it. A part may sit in any of them."""
        found = {}
        for r in self.rows("Zones"):
            for ref in references(r["Parts"]):
                found.setdefault(ref, []).append(r["Zone"])
        return found

    def grounds(self):
        """Every ground of the board. An isolated board has more than one, named under Ground nets."""
        return set(listed(self.settings.get("Ground nets", ""))) | {r["Net"] for r in self.rows("Planes") if "GND" in r["Net"].upper()} or {"GND"}

    def copper(self):
        """(name, thickness in mm, depth of its top) per copper layer, and the (thickness, Dk) of each gap."""
        layers, gaps, depth = [], [], 0.0
        for r in self.tables["Stackup"]:
            value = number(r["Thickness"], r["Layer"]) / (1000 if re.search("[µμu]m", r["Thickness"]) else 1)
            if r["Layer"].endswith(".Cu"):
                layers.append((r["Layer"], value, depth))
            else:
                gaps.append((value, number(r["Dk"], f"{r['Layer']} Dk"), "core" if "core" in r["Layer"].lower() else "prepreg"))
            depth += value
        if len(gaps) != len(layers) - 1:
            raise SystemExit("The plan's stackup needs one gap between each pair of copper layers")
        return layers, gaps

    def paths(self):
        """Power path name -> its row, with Pads as [(from pads, to pads), ...]"""
        found = {}
        for r in self.rows("Power paths"):
            pieces = [tuple(side.strip() for side in piece.split(">")) for piece in r["Pads"].split(";") if piece.strip()]
            if not pieces or any(len(p) != 2 or not all(p) for p in pieces):
                raise SystemExit(f"{r['Path']}: write Pads as 'J1.1 J1.2 > U1.5; U1.6 > C3.1'")
            found[r["Path"]] = {**r, "pieces": pieces}
        return found


def short(net):
    """/Power/SYS -> SYS and Net-(U4-SW) -> SW, but Net-(C1-Pad1) -> C1-Pad1"""
    name = net.split("/")[-1]
    if not name.startswith("Net-("):
        return name
    part, _, pin = name[5:-1].partition("-")
    return f"{part}-{pin}" if not pin or pin.startswith("Pad") else pin


def named(board):
    """The board's real parts by reference. Logos and fiducials without a number are left out."""
    return {f.GetReference(): f for f in board.GetFootprints() if re.fullmatch(r"[A-Z]+\d+", f.GetReference())}


def matches(net, patterns):
    """Full or last part of the net name. * stands for anything."""
    return any(fnmatch.fnmatchcase(name, p.replace("[", "[[]")) for p in patterns for name in (net, net.split("/")[-1], short(net)))


def study(plan, board=None):
    fix, unknown = [], []
    if absent := [n for n in FULL if n not in plan.tables]:
        fix.append(f"No table for {', '.join(absent)}. A layout needs them. A review of a finished board does not")
    for name, rows in plan.tables.items():
        for r in rows:
            for column, cell in r.items():
                if "?" in cell:
                    unknown.append(f"{name}, {next(iter(r.values()))}: {column}")
    if strange := plan.settings.keys() - SETTINGS:
        fix.append(f"The Board table has items no tool reads: {sorted(strange)}. Known items: {sorted(SETTINGS)}")
    layers, _ = plan.copper()
    if len(layers) != plan.setting("Copper layers", 0):
        fix.append(f"The stackup has {len(layers)} copper layers and the Board table says {plan.settings.get('Copper layers')}")
    zones = plan.zones()
    for name, z in zones.items():
        if z[0] < 0 or z[1] < 0 or z[2] > plan.width or z[3] > plan.height:
            fix.append(f"Zone {name} is outside the {plan.width:g} x {plan.height:g} mm board")
        for other, o in zones.items():
            if name < other and min(z[2], o[2]) - max(z[0], o[0]) > .01 and min(z[3], o[3]) - max(z[1], o[1]) > .01:
                fix.append(f"Zones {name} and {other} overlap")
    for name in plan.tables:
        for r in plan.rows(name):
            basis = r.get("Source", r.get("Basis", "x"))
            if basis in ("", "-", "–"):
                fix.append(f"{name}, {next(iter(r.values()))}: no source. Name the document and page, or write 'project target'")
    paths = plan.paths()
    if board is None:
        return fix, unknown, []

    import pcbnew
    area = lambda f: max((pcbnew.ToMM(pcbnew.ToMM(f.GetCourtyard(l).Area())) for l in (pcbnew.F_CrtYd, pcbnew.B_CrtYd)), default=0) \
        or pcbnew.ToMM(pcbnew.ToMM(f.GetBoundingBox(False).GetArea()))
    parts = named(board)
    nets = [str(n) for n in board.GetNetsByName().keys() if str(n)]
    seen = [f.GetReference() for f in board.GetFootprints()]
    if twice := sorted({r for r in seen if r in parts and seen.count(r) > 1}):
        fix.append(f"Two parts share a reference: {', '.join(twice)}. The tools would see only one of each")
    odd = sorted({f.GetReference() or "(blank)" for f in board.GetFootprints() if f.GetReference() not in parts and any(p.GetNetname() for p in f.Pads())})
    if odd:
        fix.append(f"The tools skip connected parts whose reference is not capital letters and a number: {', '.join(odd)}. Annotate them in the schematic")
    if not plan.grounds() & set(nets):
        fix.append(f"The board has no ground net named {', '.join(sorted(plan.grounds()))}. Name its ground in the Board table as Ground nets")
    homes = plan.homes()
    if (lost := sorted(parts.keys() - homes.keys())) and "Zones" in plan.tables:
        fix.append(f"In no zone: {', '.join(lost)}")
    for name, column in (("Zones", "Parts"), ("Part heights", "Parts"), ("Layout sources", "Part"), ("Parts at their pins", "Parts")):
        for r in plan.rows(name):
            if absent := [x for x in references(r[column]) if x not in parts]:
                fix.append(f"{name}, {next(iter(r.values()))}: not on the board: {', '.join(absent)}")

    def pad(name):
        ref, _, n = name.partition(".")
        found = [p for p in parts[ref].Pads() if p.GetNumber() == n] if ref in parts else []
        if not found:
            fix.append(f"No pad {name} on the board")
        return {p.GetNetname() for p in found}

    for name, row in paths.items():
        for a, b in row["pieces"]:
            joined = set().union(*(pad(p) for p in (a + " " + b).split()))
            if len(joined) > 1:
                fix.append(f"Power path {name}: {a} and {b} are on different nets {sorted(joined)}. Split it at the part between them with ;")
    for r in plan.rows("Signals"):
        for pattern in listed(r["Nets"]):
            if not any(matches(n, [pattern]) for n in nets):
                fix.append(f"Signals, {r['Signal']}: no net matches {pattern}")
    for r in plan.rows("Keep apart"):
        for pattern in listed(r["Nets"]) + listed(r["From"]):
            if pattern != "*" and not any(matches(n, [pattern]) for n in nets):
                fix.append(f"Keep apart: no net matches {pattern}")
    for r in plan.rows("Switching loops"):
        for name in re.split(r"[\s>;]+", r["Pads"].strip()):
            pad(name)
    for r in plan.rows("Heat"):
        if absent := [x for x in references(r["Part"]) if x not in parts]:
            fix.append(f"Heat: not on the board: {', '.join(absent)}")
    for r in plan.rows("Parts at their pins"):
        ends = set().union(*(pad(p) for p in pin_names(r["Pins"])))
        for ref in references(r["Parts"]):
            if ref in parts and not ends & {p.GetNetname() for p in parts[ref].Pads() if p.GetNetname()}:
                fix.append(f"Parts at their pins: {ref} shares no net with {r['Pins']}")
    covered = {x for r in plan.rows("Layout sources") for x in references(r["Part"])}
    chips = [ref for ref, f in parts.items() if re.match(r"(U|IC|Q|J|Y|X|L|T)\d", ref) and (len({p.GetNumber() for p in f.Pads()}) >= 5 or ref[0] in "YXL")]
    if bare := sorted(set(chips) - covered):
        fix.append(f"No layout source for {', '.join(bare)}. Read each maker's layout section, or write 'none published'")
    tied = {x for r in plan.rows("Parts at their pins") for x in references(r["Parts"])}
    ground = plan.grounds()
    if loose := sorted(r for r, f in parts.items() if re.match(r"C\d", r) and r not in tied and {p.GetNetname() for p in f.Pads()} & ground):
        fix.append(f"Capacitors with no pin and distance limit: {', '.join(loose)}")
    # Supply pins of chips that no capacitor is asked to serve. The pin type comes from the schematic, or else the net name
    held = {n for r in plan.rows("Parts at their pins") for n in pin_names(r["Pins"])}
    smooth = {p.GetNetname() for ref, f in parts.items() if re.match(r"C\d", ref) and {q.GetNetname() for q in f.Pads()} & ground
              for p in f.Pads()} - ground
    supply = re.compile(r"(?i)^\+|v(cc|dd|bus|bat|in|sys|ref|ana)|[1-9]v[0-9]|\dv$")
    left = []
    for ref in sorted(r for r in parts if re.match(r"(U|IC)\d", r)):
        pins = {p.GetNumber(): p.GetNetname() for p in parts[ref].Pads() if p.GetNetname() in smooth
                and ("power_in" in p.GetPinType() or not p.GetPinType() and supply.search(short(p.GetNetname())))}
        left += [f"{ref}.{n} ({short(net)})" for n, net in pins.items() if f"{ref}.{n}" not in held]
    if left:
        fix.append(f"Supply pins with no capacitor in Parts at their pins: {', '.join(left)}. Give each a part and a limit. "
                   "If the circuit has too few capacitors, tell the user")
    fill = []
    for name, z in zones.items():
        room = lambda n: (zones[n][2] - zones[n][0]) * (zones[n][3] - zones[n][1])
        # a part that may sit in several zones counts in each by its share of the space
        used = sum(area(parts[ref]) / sum(room(n) for n in h) for ref, h in homes.items() if name in h and ref in parts)
        fill.append((used, f"{name}: parts cover {used:.0%}" + (". Too full to route, aim under 60%" if used > .7 else "")))
    return fix, unknown, [t for _, t in sorted(fill, reverse=True)]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("plan")
    parser.add_argument("board", nargs="?", help="a saved .kicad_pcb with every part of the schematic on it")
    args = parser.parse_args()
    board = None
    if args.board:
        import pcbnew
        import wx
        wx.Log.EnableLogging(False)
        app = wx.App(False)
        board = pcbnew.LoadBoard(args.board)
    fix, unknown, fill = study(Plan(args.plan), board)
    print("\n".join([f"FIX {t}" for t in fix] + [f"UNKNOWN {t}" for t in unknown] + fill)
          or "The plan's tables are complete")
    raise SystemExit(bool(fix))


if __name__ == "__main__":
    main()
