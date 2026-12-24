# BOARD NAME layout plan

What the board does, how it is mounted, which side each cable leaves, how many will be built, and what may not change. Replace every `?`.
Tables keep their headings and column names, because `pcb` reads them.

## Order of work

| Stage | Work | Finished when |
|---|---|---|
| 1 · Plan | This page | `pcb plan` is quiet |

## Board

Back parts are the ones allowed on the underside. Edge parts may be closer to the edge than the edge room.

| Item | Value |
|---|---|
| Size mm | ? × ? |
| Copper layers | 4 |
| Edge room mm | 3 |
| Edge parts | ? |
| Back parts | none |
| Clearance mm | 0.2 |
| Via mm | 0.6 / 0.3 |
| Smallest via mm | 0.5 / 0.3 |
| Copper temperature C | 85 |
| Ambient C | 40 |
| Air W/m2K | 10 |

## Stackup

From FABRICATOR, STACK NAME, link. Each gap between copper layers needs its thickness and Dk. Write "gap core" for the thick one.

| Layer | Thickness | Dk | Use |
|---|---|---|---|
| F.Cu | 35 µm | | Parts, converter loops, power, fast signals |
| gap | ? mm | ? | |
| In1.Cu | ? µm | | Unbroken ground |
| gap core | ? mm | ? | |
| In2.Cu | ? µm | | Medium power, crossings |
| gap | ? mm | ? | |
| B.Cu | 35 µm | | Ground, slow signals |

## Planes

Layers that hold one net only, in one unbroken sheet.

| Layer | Net |
|---|---|
| In1.Cu | GND |

## Zones

Boxes are x, y, width, height in mm from the upper-left corner. Test pads and mounting holes belong to zones too.

| Zone | Box | Parts | Why here |
|---|---|---|---|
| ? | ?, ?, ?, ? | ? | ? |

## Layout sources

| Part | Document | Page | What it asks |
|---|---|---|---|
| ? | ? | ? | ? |

## Power paths

Pads: `J1.1 > F1.1; F1.2 > U1.5`. Several pads at one end are separated by spaces. Basis: why the load can stand this limit.

| Path | Average A | Peak A | Width mm | Limit mV | Pads | Basis |
|---|---|---|---|---|---|---|
| ? | ? | ? | ? | ? | ? | ? |

## Signals

Nets are full names or their last part, and `*` stands for anything. Leave a cell empty when there is no rule. Gap is for pairs. Mismatch compares all nets in the row.

| Signal | Nets | Width mm | Gap mm | Layers | Max vias | Max length mm | Mismatch mm | Source |
|---|---|---|---|---|---|---|---|---|
| ? | ? | ? | | F.Cu | 0 | ? | | ? |

## Parts at their pins

Each part must be within the limit of a listed pin on its net, and each pin needs a listed part, pad edge to pad edge.

| Parts | Pins | Limit mm | Source |
|---|---|---|---|
| ? | ? | 2 | ? |

## Switching loops

Pads in the order the current passes them.

| Loop | Pads | Limit mm | Source |
|---|---|---|---|

## Keep apart

| Nets | From | Clearance mm | Why |
|---|---|---|---|

## Heat

| Part | Watts | Board limit C | Source |
|---|---|---|---|

## Distances

A and B are zone names or lists of parts.

| A | B | At least mm | Why |
|---|---|---|---|

## Low areas

Space under a card, lid or cable. Parts inside need a row in Part heights. The area's own parts are exempt when named in Area.

| Area | Box | Max height mm |
|---|---|---|

## Part heights

| Parts | Height mm | Source |
|---|---|---|

## Known findings

Rule check findings that have been looked into. Where is `any`, or words found in the finding, separated by commas.

| Rule | Where | Count | Why accepted |
|---|---|---|---|

## Notes by block

For each block: the loop that must be small, the chip's rotation and why, copper and vias the maker asks for, and what to keep away.
