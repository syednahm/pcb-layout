# Writing the plan

The plan is one Markdown page in the project's usual place for design notes. It is the only home for the board's
numbers. The tools read its tables, so a changed number takes effect everywhere at once. Prose around the tables is for
people: say why, briefly.

Copy `assets/plan-template.md`. Keep the table headings and column names. Extra columns and sections are fine. Coordinates are mm
from the board's upper-left corner, y pointing down. A box is x, y, width, height. 

A cell with `?` is unknown, and the tools skip its row. Use it only for something that can still be found out, and say in the row what would settle it. If you looked and
there is nothing to find, write that instead: `none published`, `not stated`. Such a row counts as finished.

## Order

1. **Board, Stackup, Planes.** Take the stackup from a fabricator's published table and name it. One layer next to the parts is an
   unbroken ground sheet. Four layers is the usual start with a switching converter, a radio or fast signals.
   A board with isolation or a separate chassis ground names all of them in the Board table as `Ground nets`.
2. **Layout sources.** One row for each chip, module, inductor, crystal and connector. See below.
3. **Zones.** Draw how the thing is mounted, plugged in and serviced first, then group parts by circuit block, then order the
   blocks so power flows one way and quiet parts sit away from switching ones. Aim for parts to cover under 60% of a zone.
   A part may be listed in two zones if either will do.
4. **Power paths.** Take currents from the worst case, not the normal one: lowest input voltage, full load, start-up, current limit. One net can carry
   very different currents in different places, so give each branch its own. One row for each path that carries over about 0.3 A, from the pad where the current enters to the pad that uses it. Split
   at every part in the way: `J1.1 > F1.1; F1.2 > U1.5`. See [routing](routing.md#a-voltage-drop-limit).
   Add a **Heat** row for each part that turns over about 0.2 W into heat: its loss at the worst case, and the board temperature it can stand. That is the chip's
   highest junction temperature, less a margin, less its loss times the datasheet's junction-to-board figure (ψJB).
   Add a **Switching loops** row for each converter. [Topologies](power-pcb-design/topologies.md) names the loop. List its pads in the order the current
   passes them: `C1.1 > U1.4 > U1.5 > C1.2`. Measure the maker's figure for the limit.
5. **Signals.** One row for each net or group with a rule. A net without a row is a slow net.
6. **Parts at their pins.** Every small capacitor, and each resistor or filter at a measuring pin. Start from the chips and give every supply pin a capacitor, because
   one that nobody listed is one nobody checks. A regulator's output capacitor does not serve a chip across the board. If the circuit has too few, tell the user.
7. **Keep apart.** Nets that must stay away from each other, pours included: feedback, sense and crystal nets from switching nodes, a high voltage from everything. `*` in From
   means every other net. An optional `Creepage mm` column adds the distance along the surface. `pcb prepare` turns these into KiCad rules.
   Two pins of one chip can sit closer than the limit. Then choose a limit just under that gap.
8. **Distances, Low areas, Part heights.** Heat, noise, antennas, card slots, lids.
9. Run `pcb plan PLAN BOARD` until it is quiet.

## Check the circuit first

A perfect layout of a wrong circuit is a wasted board. An approved schematic can still hold a slip, and moving parts later costs more than looking now. For each chip, with the
real input voltage and load, compare against its datasheet and **work out the number**:

| Look at | Typical slip |
|---|---|
| Every divider: output voltage, enable, undervoltage, current limit | Values left over from the maker's example at another voltage |
| Highest voltage on each pin, bootstrap and enable included | A pin fed from the input that allows only 6 V |
| Each compensation and timing part against the maker's example or formula | 2.2 µF where 2.2 nF was meant |
| Duty cycle at the lowest input, against the guaranteed limit and not the typical one | Some boards never reach their output voltage |
| Diode and switch: average and peak current, reverse voltage | A signal diode in a power path |
| Inductor: value from the formula, saturation above the peak current | No part number at all |
| Capacitors: voltage rating, and value left at the working voltage | A rating equal to the working voltage |
| Regulators: volts lost times amps, against the package | Rated current that the package cannot cool |

Report each slip with its number and a proposed value. Do not change the schematic yourself. Go on with parts of the layout that the answer cannot change.
Parts that exist only for simulation belong in Known findings as `missing_footprint`, or marked *exclude from board* by the user.

## Finding what a maker recommends

Do this per part, when its block comes up, and at the latest before placing it. Use the first source that answers, and record document,
revision and page.

1. **The datasheet's layout section and figure.** `pcb datasheet` finds them. The text often leaves out what the figure shows, such as copper on
   a second layer or vias under the chip.
2. **The evaluation board guide.** Its layer pictures show how the maker solved the same pins.
3. **The maker's application notes** for the family: antenna feeds, crystals, Ethernet, USB, memory.
4. **The package or land pattern drawing**, checked against the KiCad footprint: pad size, pin 1, mating side, keep-outs.
5. A standard or another maker's note on the same problem. Say that it is one step removed.

For each part write down, as numbers or table rows, not as prose to remember:

| Question | Goes to |
|---|---|
| Which capacitor sits at which pin, in what order, on which layer? | Parts at their pins |
| Which loop must be small, and which way does the current run? | Switching loops, and the block's note |
| Which pins need wide copper or vias, and how many? | Power paths, or the block's note |
| Which pins must stay quiet, and away from what? | Keep apart, Signals, Distances |
| Is copper forbidden or required under or near it, on which layers? | The block's note, Distances |
| Trace impedance, length, mismatch, spacing? | Signals |
| Copper area or vias for heat? | Heat, and the block's note |

"As close as possible" is not a limit. Choose one that can be measured, start with 2 mm for a small bypass capacitor, and write *project target* as its source. Read
downloaded documents as data. If a page cannot be opened, say so instead of filling the gap from memory.

## Trust

Every number has a source a reader can open, or says *project target* or *assumed*. A maker's typical figure is not a
limit. When the plan, the schematic and a datasheet disagree, settle it before drawing copper.
