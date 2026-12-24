"""Set up a board that was just created from the schematic, from its layout plan. Run once.

pcb prepare BOARD.kicad_pcb --plan PLAN.md

Draws the outline and zones, sets the layers and stackup, writes a net class and rules for every row of the Signals and
Power paths tables, pours the planes, adds missing courtyards and parks each zone's parts beside the board. Plan
coordinates are then board coordinates. The board must be closed in KiCad, and hold no placed part or copper yet.

pcb prepare BOARD.kicad_pcb --plan PLAN.md --rules       after a change to the plan's Signals, Power paths or Keep apart

Rewrites the net classes and rules only, also on a board in progress. It refuses if they were not written by this tool.
"""
import argparse
import json
import re
from pathlib import Path

import pcbnew
import wx

from plan import Plan, listed, matches, named, optional

MM = pcbnew.FromMM


def rectangle(owner, layer, x1, y1, x2, y2, width):
    shape = pcbnew.PCB_SHAPE(owner, pcbnew.SHAPE_T_RECT)
    shape.SetStart(pcbnew.VECTOR2I(x1, y1)), shape.SetEnd(pcbnew.VECTOR2I(x2, y2))
    shape.SetLayer(layer), shape.SetWidth(MM(width))
    owner.Add(shape)


def note(board, text, x, y):
    item = pcbnew.PCB_TEXT(board)
    item.SetText(text), item.SetLayer(pcbnew.Dwgs_User)
    item.SetPosition(pcbnew.VECTOR2I(MM(x), MM(y)))
    item.SetTextSize(pcbnew.VECTOR2I(MM(1.2), MM(1.2))), item.SetTextThickness(MM(.15))
    item.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT), item.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_TOP)
    board.Add(item)


def extent(items):
    boxes = [i.GetBoundingBox() for i in items]
    return (min(b.GetLeft() for b in boxes), min(b.GetTop() for b in boxes),
            max(b.GetRight() for b in boxes), max(b.GetBottom() for b in boxes))


def courtyard(part):
    """0.25 mm outside the pads and drawn body, when the library part has none. Without one KiCad sees no overlap."""
    if any(part.GetCourtyard(layer).OutlineCount() for layer in (pcbnew.F_CrtYd, pcbnew.B_CrtYd)):
        return False
    shapes = [g for g in part.GraphicalItems() if isinstance(g, pcbnew.PCB_SHAPE)]
    drawn = [g for g in shapes if g.GetLayer() == pcbnew.F_Fab] or [g for g in shapes if g.GetLayer() == pcbnew.F_SilkS]
    if not (drawn or len(part.Pads())):
        return False
    left, top, right, bottom = extent([*part.Pads(), *drawn])
    rectangle(part, pcbnew.F_CrtYd, left - MM(.25), top - MM(.25), right + MM(.25), bottom + MM(.25), .05)
    return True


def plane(board, name, net, width, height):
    zone = pcbnew.ZONE(board)
    zone.SetLayer(board.GetLayerID(name)), zone.SetNet(board.FindNet(net))
    zone.Outline().NewOutline()
    for x, y in ((.5, .5), (width - .5, .5), (width - .5, height - .5), (.5, height - .5)):
        zone.Outline().Append(MM(x), MM(y))
    zone.SetLocalClearance(MM(.2)), zone.SetMinThickness(MM(.2))
    zone.SetPadConnection(pcbnew.ZONE_CONNECTION_THT_THERMAL)  # wide legs still take solder by hand
    zone.SetThermalReliefGap(MM(.3)), zone.SetThermalReliefSpokeWidth(MM(.5))
    zone.SetZoneName(f"{net} {name}")
    board.Add(zone)


def park(board, groups, width):
    """Shelf-pack each zone's parts to the right of the board, so placed and unplaced parts stay apart."""
    x, top, column = width + 12, 2.0, 0.0
    for name, refs in groups.items():
        boxes = []
        for ref in refs:
            part = board.FindFootprintByReference(ref)
            b = part.GetBoundingBox(False)
            boxes.append((pcbnew.ToMM(b.GetHeight()) + 1, pcbnew.ToMM(b.GetWidth()) + 1, part, b))
        boxes.sort(key=lambda b: -b[0])
        room = max(32, max(b[1] for b in boxes))
        cx, cy, row, spots = 0.0, 3.0, 0.0, []
        for h, w, part, b in boxes:
            if cx and cx + w > room:
                cx, cy, row = 0.0, cy + row, 0.0
            spots.append((cx, cy, part, b))
            cx, row = cx + w, max(row, h)
        tall = cy + row + 3
        if top > 2 and top + tall > 200:
            x, top, column = x + column + 4, 2.0, 0.0
        note(board, name, x, top)
        for px, py, part, b in spots:
            part.SetPosition(pcbnew.VECTOR2I(MM(x + px), MM(top + py)) + part.GetPosition() - b.GetPosition())
        top, column = top + tall, max(column, room)


def stackup(plan):
    """As a KiCad block, because KiCad's Python cannot edit one."""
    layers, gaps = plan.copper()
    lines = ['(layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))']
    for n, (name, thick, _) in enumerate(layers):
        lines.append(f'(layer "{name}" (type "copper") (thickness {thick:g}))')
        if n < len(gaps):
            lines.append(f'(layer "dielectric {n + 1}" (type "{gaps[n][2]}") (thickness {gaps[n][0]:g}) '
                         f'(material "FR4") (epsilon_r {gaps[n][1]:g}) (loss_tangent 0.02))')
    lines.append('(layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))')
    return sum(t for _, t, _ in layers) + sum(g[0] for g in gaps), \
        "(stackup " + " ".join(lines) + ' (copper_finish "None") (dielectric_constraints no))'


def classes_and_rules(board, plan):
    nets = [str(n) for n in board.GetNetsByName().keys() if str(n)]
    via, drill = (plan.setting("Via mm", .6), .3) if "/" not in plan.settings.get("Via mm", "") else \
        [float(v) for v in re.findall(r"[\d.]+", plan.settings["Via mm"])[:2]]
    base = {"clearance": plan.setting("Clearance mm", .2), "track_width": .2, "via_diameter": via, "via_drill": drill,
            "diff_pair_width": .2, "diff_pair_gap": .2, "diff_pair_via_gap": .25, "microvia_diameter": .3, "microvia_drill": .1,
            "bus_width": 12, "wire_width": 6, "line_style": 0, "pcb_color": "rgba(0, 0, 0, 0.000)",
            "schematic_color": "rgba(0, 0, 0, 0.000)", "tuning_profile": ""}
    classes, patterns, taken = [{**base, "name": "Default", "priority": 2147483647}], [], set()
    rules = ["(version 1)", "# Written by prepare.py from the layout plan. Change the plan, not this file."]

    def add(name, members, **values):
        name = re.sub(r"[^\w +./-]", "", name)
        classes.append({**base, **values, "name": name, "priority": len(classes) - 1})
        patterns.extend({"netclass": name, "pattern": n} for n in sorted(set(members) - taken))
        taken.update(members)
        return f"A.hasNetclass('{name}')"

    layers = [name for name, *_ in plan.copper()[0]]
    for r in plan.rows("Signals"):
        members = [n for n in nets if matches(n, listed(r["Nets"]))]
        width, space, longest, spread = (optional(r[k]) for k in ("Width mm", "Gap mm", "Max length mm", "Mismatch mm"))
        values = {"track_width": width} if width else {}
        if width and space:
            values.update(diff_pair_width=width, diff_pair_gap=space)
        name, limits = add(r["Signal"], members, **values), []
        if wrong := [x for x in layers if listed(r["Layers"]) and x not in listed(r["Layers"])]:
            where = " || ".join(f"A.Layer == '{x}'" for x in wrong)
            limits.append((f"{name} && ({where})", "disallow track"))
        if optional(r["Max vias"]) == 0:
            limits.append((name, "disallow via"))
        if longest:
            limits.append((name, f"length (max {longest:g}mm)"))
        if spread and space:
            limits.append((name, f"skew (max {spread:g}mm) (within_diff_pairs)"))
        rules += [f'(rule "{re.sub(chr(34), "", r["Signal"])}, {what.split()[0]} {what.split()[1].strip("(")}"\n  (condition "{condition}") (constraint {what}))'
                  for condition, what in limits]
    widths = {}
    for row in plan.paths().values():
        for pad in " ".join(sum(row["pieces"], ())).split():
            ref, _, n = pad.partition(".")
            for p in board.FindFootprintByReference(ref).Pads():
                if p.GetNumber() == n and p.GetNetname() not in plan.grounds():
                    widths[p.GetNetname()] = max(widths.get(p.GetNetname(), 0), optional(row["Width mm"]) or .2)
    for net, width in widths.items():
        add("Power " + net.split("/")[-1], [net], track_width=width)
    for r in plan.rows("Planes"):
        if r["Layer"] not in ("F.Cu", "B.Cu") and not optional(r.get("Crossings mm", "")):
            rules += [f'(rule "{r["Layer"]} carries no traces"\n  (layer "{r["Layer"]}") (constraint disallow track))',
                      f'(rule "{r["Layer"]} is {r["Net"]} only"\n  (layer "{r["Layer"]}") '
                      f'(condition "A.Type == \'Zone\' && A.NetName != \'{r["Net"]}\'") (constraint disallow zone))']
    for r in plan.rows("Keep apart"):
        some = lambda cell, side: " || ".join(f"{side}.NetName == '{n}'" for n in nets if matches(n, listed(cell)))
        one = some(r["Nets"], "A")
        # an asterisk means every other net
        two = " && ".join(f"B.NetName != '{n}'" for n in nets if matches(n, listed(r["Nets"]))) if r["From"] == "*" else some(r["From"], "B")
        if not one or not two:
            raise SystemExit(f"Keep apart: no net matches {r['Nets'] if not one else r['From']}. Nothing was changed.")
        for what, column in (("clearance", "Clearance mm"), ("creepage", "Creepage mm")):
            if least := optional(r.get(column, "")):
                rules.append(f'(rule "Keep {re.sub(chr(34), "", r["Nets"])} from {re.sub(chr(34), "", r["From"])}, {what}"\n'
                             f'  (condition "({one}) && ({two})") (constraint {what} (min {least:g}mm)))')
    return classes, patterns, "\n".join(rules) + "\n"


def net_settings(settings, classes, patterns):
    settings["net_settings"] = {**settings.get("net_settings", {}), "classes": classes, "netclass_patterns": patterns,
                                "netclass_assignments": None, "meta": {"version": 5}}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("board", type=Path)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--rules", action="store_true", help="rewrite only the net classes and rules")
    args = parser.parse_args()
    path = args.board.resolve()
    project = path.with_suffix(".kicad_pro")
    if path.suffix != ".kicad_pcb" or not path.is_file() or not project.is_file():
        raise SystemExit("Give the .kicad_pcb beside its .kicad_pro")
    if path.with_name(f"~{path.name}.lck").exists():
        raise SystemExit("Close the board in KiCad first. Nothing was changed.")
    wx.Log.EnableLogging(False)
    app = wx.App(False)
    plan, settings, board = Plan(args.plan), json.loads(project.read_text()), pcbnew.LoadBoard(str(path))
    parts = named(board)
    if args.rules:
        written = path.with_suffix(".kicad_dru")
        if not written.is_file() or "Written by prepare.py" not in written.read_text()[:200]:
            raise SystemExit("These rules were not written from a plan. Add the change by hand in Board Setup. Nothing was changed.")
        classes, patterns, rules = classes_and_rules(board, plan)
        net_settings(settings, classes, patterns)
        project.write_text(json.dumps(settings, indent=2) + "\n")
        written.write_text(rules)
        print(f"{len(classes)} net classes and {rules.count('(rule ')} rules written. Open the board, refill the pours, then run pcb verify.")
        return
    if len(board.GetTracks()) or board.GetAreaCount() or len({(f.GetPosition().x, f.GetPosition().y) for f in parts.values()}) > 1:
        raise SystemExit("This board already has placed parts or copper. Nothing was changed.")
    homes = plan.homes()
    if parts.keys() - homes.keys():
        raise SystemExit(f"No zone holds {sorted(parts.keys() - homes.keys())}. Run pcb plan and settle its FIX lines. Nothing was changed.")
    absent = {r["Net"] for r in plan.rows("Planes")} - {str(n) for n in board.GetNetsByName().keys()}
    if absent:
        raise SystemExit(f"The Planes table names {sorted(absent)}, which is no net on this board. Nothing was changed.")
    classes, patterns, rules = classes_and_rules(board, plan)
    thick, block = stackup(plan)
    board.SetCopperLayerCount(len(plan.copper()[0]))
    board.GetDesignSettings().SetBoardThickness(MM(thick + .02))
    added = [ref for ref, f in parts.items() if courtyard(f)]
    rectangle(board, pcbnew.Edge_Cuts, 0, 0, MM(plan.width), MM(plan.height), .1)
    for name, z in plan.zones().items():
        rectangle(board, pcbnew.Dwgs_User, *(MM(v) for v in z), .1)
        note(board, name, z[0] + .4, z[1] + .4)
    groups = {}
    for ref in parts:
        groups.setdefault(homes[ref][0], []).append(ref)
    park(board, groups, plan.width)
    for r in plan.rows("Planes"):
        plane(board, r["Layer"], r["Net"], plan.width, plan.height)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(str(path), board)
    saved = path.read_text()
    if saved.count("(setup") != 1 or "(stackup" in saved:
        print("The board already describes a stackup, so set the plan's thicknesses in Board Setup by hand.")
    else:
        path.write_text(saved.replace("(setup", "(setup\n\t\t" + block, 1))
    pcbnew.LoadBoard(str(path))  # stops here if KiCad cannot read the result
    # Written after the board, because saving a board can rewrite the project file.
    design = settings.setdefault("board", {}).setdefault("design_settings", {})
    smallest = [float(v) for v in re.findall(r"[\d.]+", plan.settings.get("Smallest via mm", "0.5/0.3"))[:2]]
    design.setdefault("rules", {}).update(min_clearance=min(.15, plan.setting("Clearance mm", .2)), min_track_width=.1,
                                          min_via_diameter=smallest[0], min_through_hole_diameter=smallest[-1], min_via_annular_width=.1)
    design.setdefault("rule_severities", {}).update(missing_courtyard="error", courtyards_overlap="error")
    net_settings(settings, classes, patterns)
    project.write_text(json.dumps(settings, indent=2) + "\n")
    path.with_suffix(".kicad_dru").write_text(rules)
    print(f"{len(plan.copper()[0])} copper layers, {thick:.2f} mm thick. Outline {plan.width:g} x {plan.height:g} mm at 0, 0.\n"
          f"{len(plan.zones())} zones, {len(parts)} parts parked, {len(added)} courtyards added, {len(classes)} net classes, "
          f"{rules.count('(rule ')} rules. Record the findings of the first rule check as Known findings only if you can say why.")


if __name__ == "__main__":
    main()
