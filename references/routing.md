# Widths, vias, limits and lanes

Starting points for any board. The maker's document wins, then the fabricator's limits, then this page.

- [Place for the routes](#place-for-the-routes)
- [A voltage drop limit](#a-voltage-drop-limit)
- [Copper numbers](#copper-numbers)
- [Heat](#heat)
- [Vias](#vias)
- [Ground and return paths](#ground-and-return-paths)
- [Converters](#converters)
- [Fast signals and antennas](#fast-signals-and-antennas)
- [When a limit is wrong](#when-a-limit-is-wrong)

## Place for the routes

1. List the nets that leave the block and where each goes. Turn the chip so those pins face that way.
2. Where unrouted lines cross, turn or swap parts before thinking about layers.
3. Reserve a lane for each wide or long net, copper and clearance included, before small parts fill the space.
4. Order: edges, tightest signals, converter loops, wide power, antenna and pairs, sense lines, slow nets. Never move a finished hard route
   for a slow one.
5. Check hands and tools: plugs, screws, probe clips, a nozzle around tall parts, a lead that must be unsoldered.

A small capacitor's supply pad goes at the pin and its ground pad at the chip's ground or its own via. Supply
reaches the capacitor first, then the pin, on the same layer. Smallest value nearest. One capacitor per pin.

## A voltage drop limit

Set it from what the load can stand, not from a habit:

1. Take the lowest voltage the source can give and the lowest the load accepts, from their datasheets.
2. Take off everything else in the path: fuse, switch, connector, cable, sense resistor.
3. Give the copper a share of what is left, across the outgoing path. Look at the ground return as well when the path is long.
4. **Add the loss at the chip pins.** Three 0.2 mm wide pins on one board each lost about 3 mΩ in the first 1.5 mm, even with
   the pour widening at once. That is as much as five squares of wide pour. A budget worked out from pour width alone will be missed.

Peak current sets the drop. Average current sets the heat.

## Copper numbers

| Quantity | Value | Basis |
|---|---|---|
| 35 µm copper at 85 °C | 0.62 mΩ per square | Resistivity of copper |
| 15 µm inner copper | 1.4 mΩ per square, 2.3 times worse | Same |
| 0.30 mm hole through 1.6 mm | about 1.8 mΩ, with 20 µm plating | Same |
| Via current | 1 A each as a start. TI gives 1 to 2 A for a 0.25 mm via in one of its charger notes | One TI note |
| Pour minimum width | 0.2 mm. A gap as narrow as this can vanish, so join chip pins with a drawn track | Seen on a real board |

Squares are length divided by width. For heat on long traces use the fabricator's or an IPC-2152 calculator. Those charts are for long traces,
so they do not describe a 1 mm neck at a pin. `pcb power` prints a bound for that instead, from the voltage across the neck.

Use solid copper, not spokes, on power pads, unless the assembler asks otherwise.

## Heat

`pcb heat` compares layouts well and predicts absolute temperature roughly, because the air around the board is a guess. When a part is too hot, in order of effect: solid copper from its heat
pad on its own layer, vias from that pad into the ground sheet, more ground copper on the far side, then distance from other hot parts. A small regulator that drops several volts is
often the hottest part. Its package limit is reached long before its rated current, so work out volts lost times amps first.

## Vias

Each signal via needs a reason written in the log: it changes the return path, takes room on every layer and can hide a poor
placement. No vias in feedback, current sense, crystal or antenna lines.

- Put a ground via within 1 mm of every signal via that changes reference layer.
- Rows of vias can join their clearance holes into a slot in the ground sheet. Keep them about 1.1 mm apart for a 0.5 mm via and 1.25 mm for 0.6 mm. `pcb check` reports slots over 4 mm.
- The smallest usable via is set by hole **and** ring: a 0.3 mm hole with a 0.1 mm ring is 0.5 mm, whatever the diameter rule allows.
- A via in a solder pad draws solder away unless it is filled and capped. Ask the assembler about vias under heat pads.
- A slow net should need two at most. More than that usually means a part faces the wrong way.
- Several in parallel share current unevenly. Put them where the current crosses, not in a line behind each other.

## Ground and return paths

Current returns under its own trace on the nearest plane. Check, for each fast or heavy current, that nothing cuts that sheet on
the way. A route on an inner layer returns on whichever plane is nearest in the stackup, which may not be the one you had in mind. Do not
split ground under a mixed-signal chip unless its maker shows it.

A maker may ask for an opening in the ground sheet, for example under an antenna pad. Make only that opening, keep every
other route off it, and write it in the plan.

### Two layers only

Keep the bottom as ground and let other traces cross it briefly: give its Planes row a `Crossings mm` column with the most length one net may run there. Keep crossings
away from under chips, crystals and pairs, and side by side rather than end to end, so ground still flows around them. Join the ground on top to it with many vias. If supplies
or fast signals need long runs below, propose four layers.

## Converters

1. Find the loop whose current switches on and off: input capacitor in a buck, output capacitor in a boost. For anything else see [topologies](power-pcb-design/topologies.md). Place that capacitor first, on the chip's layer, at the pins.
2. Keep the switching node just large enough for its current. No quiet trace beside it or under the inductor.
3. Feedback parts at the feedback pin. Take the sense line from the output capacitor, away from the inductor.
4. Follow the maker's figure, turned as needed. If two rotations fit, choose the one whose output faces its load.

## Fast signals and antennas

- Take the width for an impedance from the fabricator's calculator for the exact stackup, or solve it and check it against a second formula. Order the board with impedance control if it matters.
- Antenna feed: one layer, no vias, unbroken ground below, matching parts with their pads on the line, ground vias along both sides.
- Pairs: same layer, same length inside the pair, over unbroken ground, protection parts in line with no stub.
- Clocks: three times the trace width from unrelated routes. Crystals against the chip, starting from a 3 mm limit to its pins, with nothing routed underneath. Place the crystal before the chip's other parts.
- Timing budgets count the path out and back, series resistors and vias included.

## When a limit is wrong

First improve the copper: move a part to widen the neck, use the pin's whole length, add parallel copper where the loss is, compare on copies.
If the limit still cannot be met, it may have been set without the pins or without the chip's own loss. Then:

1. Locate the loss with `pcb power --between`.
2. Look up how the maker's own board handles the same pins.
3. Work out what the extra loss changes at the new limit, with worst-case parts, for **everything on the path and beside it**: the load's minimum
   voltage, each monitor's trip point, start-up and switch-over between sources, regulation or charging sensed at that pin, heat in the
   neck and the parts next to it. Rerun the project's simulations with the added resistance.
4. A changed result is a finding, even if it looks like a threshold in the simulation. Check it against the real part values.
5. Take the evidence to the user with a proposed number. After they agree, change the plan, note the old value and why, and run `pcb power` again.
