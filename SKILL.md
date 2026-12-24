---
name: pcb-layout
description: Lay out, route, check and review any printed circuit board in KiCad, from an approved schematic to files ready for the fabricator, with every number taken from datasheets and measured on the real copper. Use whenever the user wants to start, plan, place, route, pour, review or fix a PCB or a .kicad_pcb file, asks how a chip, capacitor, via, trace, ground plane or antenna feed should be laid out, asks whether a trace is wide enough or a voltage drop is acceptable, wants a board checked before ordering, or says to carry on with a layout. Works even when the request is one line. If the repository has its own skill or plan for that board, use both, and the board's own rules win.
compatibility: The scripts need KiCad 10 and its Python. Tested on macOS. The method works with any PCB tool.
---

# Lay out a PCB

A board can pass every rule check and still not work: a capacitor 20 mm from its pin, a pour that stops 0.03 mm short
of a pad, a return path cut in two. This skill finds those early. It keeps the board's numbers in one **plan**, takes
them from the makers' documents, and measures the copper against them after every change.

| File | Open it when |
|---|---|
| [references/plan.md](references/plan.md) | Writing or changing the plan, or finding what a part's maker recommends |
| [references/routing.md](references/routing.md) | Choosing widths, vias, limits, lanes and layers, or a path is over its limit |
| [references/kicad-traps.md](references/kicad-traps.md) | Before the first edit in KiCad, and when a result looks wrong |
| [references/power-pcb-design/topologies.md](references/power-pcb-design/topologies.md) | The board switches power. Read the section for its converter type only: which loop is the fast one, and what usually goes wrong |
| [references/power-pcb-design/insulation-and-copper.md](references/power-pcb-design/insulation-and-copper.md) and [regimes-and-standards.md](references/power-pcb-design/regimes-and-standards.md) | Mains, isolation, over about 60 V, or tens of amps |
| [references/review.md](references/review.md) | Handing a stage to a reviewer |
| [assets/plan-template.md](assets/plan-template.md) | Starting a plan. Copy it |

`SKILL` below stands for this folder. Run the tools as `SKILL/scripts/pcb TOOL`. Run `pcb setup` once per computer.

## Begin, or carry on

The user should not have to brief you. Find things out in this order, and ask only what is left:

1. **Is there a plan?** Look for a layout plan and a `layout-log.md` in the repository and beside the KiCad project. If
   they exist, read the log, then the plan's order of work and the section for the current stage. Compare the board with
   the last accepted copy. Then carry on from there.
2. **Is there an older plan in another form, or a board-specific skill?** Use it as it is. Do not convert it mid-board.
3. **Otherwise** read the schematic's netlist, parts list and any notes on the case, mounting, cables and quantity. Then ask
   the user, in one message, only what you could not find and cannot safely assume. Usually that is: how it is mounted and
   which way is up, which side each cable leaves, the size limit, how many will be built, and what must not change.
4. **Only a board file and no schematic?** Its pads and nets are then the circuit. Keep an untouched copy, and prove with `pcb compare` at each
   stage that every pad still has its net. Say that nobody could check the circuit itself.

Then settle the plan, and keep going until a stage needs the user.

**Default authority.** The user's own words override this table.

| You decide, and explain | Ask first, with evidence |
|---|---|
| Placement, rotation, routes, vias, pours, zones in your own plan | Swapping a part, changing the schematic |
| Correcting a plan number the datasheet contradicts | Raising a limit so that a result passes |
| Accepting a stage whose checks and review pass | Layer count, board size, connector sides once agreed |
| Rejecting a review finding you measured to be wrong | Ordering, uploading the design anywhere, deleting others' work |

## Only asked to check a board

"Can I order this?" needs no full plan. Copy the board, and never edit the original.

1. Do [the circuit check](references/plan.md#check-the-circuit-first) with the user's voltages and currents. This finds the worst faults, and no tool can.
2. Write a short plan with Board, Stackup and only the tables that matter here: Power paths, Switching loops, Parts at their pins, Heat.
3. Run `pcb verify COPY --plan PLAN --schematic TOP.kicad_sch` and `pcb heat`, then look at each block as in [the review brief](references/review.md).
4. Answer first with yes or no, then what must change, each with its measured number and smallest fix, then what you could not check.

## Stages

Hard things first, because a later part can move around an early route but not the other way round.

| Stage | Work | Finished when |
|---|---|---|
| 1 · Plan | [Check the circuit](references/plan.md#check-the-circuit-first), then fill the plan from the netlist and the makers' documents | `pcb plan PLAN BOARD` prints no FIX, and each UNKNOWN is one a later stage or the user will settle |
| 2 · Prepare | Create the board from the schematic, `pcb prepare` | Every rule finding is explained in the plan's Known findings |
| 3 · Edges | Connectors, mounting holes, lights, antennas | The user has checked a 1:1 print or the case drawing |
| 4 · Trial route | The tightest routes on the board, on a copy | They fit their length and via limits |
| 5 · Placement | Every part and test pad. Draw the lane of each wide or long route | No two lanes collide, and hands, plugs and probes reach |
| 6 · Power | Converter loops, then supply paths | `pcb power` and `pcb heat` have no OVER |
| 7 · Fast and radio | Antenna feeds, pairs, clocks, memory | Each meets its row in the Signals table |
| 8 · The rest | Sense lines by hand, then slow nets | No missing connections |
| 9 · Release | Final checks and an independent review | [Before ordering](#before-ordering) is done |

Merge stages on a small board. Do not skip the finish line of any.

## The loop for each block

1. **Evidence.** Open the maker's layout section for each chip in the block with `pcb datasheet FILE.pdf`, and look at the
   figure, not only the text. Check that the plan's rows for those pins agree with it.
2. **Place** the chip so its pins face where their nets go, then the parts from Parts at their pins, then the rest.
   Compare at least two rotations of the chip. A hard route is usually a placement fault.
3. **Rehearse.** Build the batch on a copy: `pcb edit BATCH.json --board IN --out TRIAL`. Run `pcb verify TRIAL` and look at
   `pcb closeup`. Try ideas here, several at once in parallel, because a copy costs nothing.
4. **Apply** the same batch to the open board: `pcb edit BATCH.json --project FOLDER`.
5. **Verify** the live board with `pcb verify live:FOLDER`, and `pcb compare TRIAL live:FOLDER` to prove that it equals the rehearsal. A new short, clearance error or PROBLEM means `pcb edit undo`, then a
   better batch. Patching on top of a bad batch hides the cause.
6. **Look yourself**, one layer at a time, the ground layer alone included. Follow each fast current out and back. Judge
   shapes from the picture and distances from the tools, because small gaps are easy to misread.
7. **Record** in the log and copy the saved board as the next `--before`.

A clean result from every tool is not a finished block. They see only what the plan has a row for, and they
cannot judge a badly shaped loop. Say what you looked at.

## When something does not fit

| Case | Do |
|---|---|
| The same fault returns after a second fix | Go back to the last accepted board and name the cause. Then change something one level up: the route, the rotation, the position, the neighboring block |
| Three different approaches failed | Stop. Show the user the picture, the three results and a recommendation |
| A result is over its limit | Find where the loss is with `pcb power --between`. Improve the copper first. Then see [when a limit is wrong](references/routing.md#when-a-limit-is-wrong). Never edit a limit just to pass |
| Two sources disagree | Say which is right and why, fix the plan, then continue |
| A number is not in any source | Write `?` in the plan and what would settle it. Never invent a size, pinout or part number |
| A tool reports something surprising | Suspect the tool and the board equally. Measure it a second way before acting on it |

## Review

At the end of placement, power, fast signals and before release, give the saved board to a **separate agent** with
[the brief](references/review.md), and nothing about what you think of it. Without subagents, ask the user to open a new session.
Measure each finding before acting on it. Fix it, or reject it in the log with the number that shows why. Have what
changed rechecked once, then move on. If you can start neither, review it yourself from the brief, and tell the user that it was not independent. Run a check again only when something it covers has changed.

## The log

Keep `layout-log.md` beside the KiCad project. It lets any agent continue after a lost context, and stops a failed idea being
tried twice. For each stage: the measured results against their limits, what was tried and rejected with the number that
decided it, every signal via's reason, review findings and their outcome, and what is still open. If the project is in
Git and the user wants it, commit each accepted stage under its name.

## Tools

`BOARD` is a file, or `live:FOLDER` for the board of that project folder open in KiCad, unsaved edits included. `pcb TOOL --help` gives the rest.

| Tool | Does |
|---|---|
| `plan PLAN [BOARD]` | Lists what the plan still lacks: chips without a maker's source, capacitors without a pin, nets that do not exist, crowded zones |
| `datasheet FILE.pdf` | Finds the layout pages, prints their rules, draws the figures |
| `prepare BOARD --plan PLAN` | Once per board: outline, zones, stackup, net classes, rules, planes, courtyards, parts parked by zone. `--rules` later, when the plan's limits changed |
| `edit BATCH` | Applies moves, tracks, vias, pours and deletions as one step, live or on a copy |
| `closeup BOARD --at U4,L1` | Draws any area with pad nets. `--drc`, `--net`, `--layers`, `--near`, `--pads`, `--before OLD` |
| `check BOARD --plan PLAN` | Zones, heights, distances, parts at their pins, switching loops, layers, vias, lengths, unbroken planes, open nets |
| `power BOARD --plan PLAN` | Solves each supply path's voltage drop from the real copper and shows how much the chip pins take |
| `heat BOARD --plan PLAN` | Estimates the board's temperature under each hot part from its copper, vias and air |
| `groundvias BOARD --plan PLAN -o BATCH` | Finds a free spot for each ground via still missing at capacitors, chips and signal vias, as a batch for `edit` |
| `verify BOARD --plan PLAN` | KiCad's rule check, `check` and `power` together. Add `--schematic TOP.kicad_sch` to compare with the circuit |
| `compare OLD NEW` | Says whether every pad kept its net, then lists every difference. Proves an undo or a schematic update |
| `autoroute BOARD --plan PLAN NET NET` | Proposes routes for slow nets only. Look before applying |

Edit the board only through the open window, never the file behind it. Several projects can be open and share a file name, so
`live:FOLDER` and `--project FOLDER` name the one you mean, and the tools refuse any other. Take the plan, the log and the folder from the project you are working on, never from another one.

## Before ordering

1. `pcb verify BOARD --plan PLAN --schematic TOP.kicad_sch` shows nothing new, no missing connection and no difference from the circuit.
2. Each layer viewed alone. Each block compared with its maker's figure by the reviewer.
3. Connector pin 1, polarity and mating side checked against the drawing, seen from the correct side.
4. A 1:1 print tried with the real plugs, or the user has accepted the risk.
5. The fabricator's stackup, smallest via, impedance and finish agree with the plan. Test pads are in no parts or paste file.
6. Silkscreen, set by hand in KiCad because `pcb edit` does not move text: pin 1, polarity and connector names are readable beside the fitted parts, and no text lies on a pad.
7. The files are exported from that same saved board with `kicad-cli pcb export gerbers`, `drill` and `pos`, then opened once and looked at.
8. A list of what only the built board can tell, each with the test that will settle it.

## Reporting

After each stage tell the user, in plain words: what was done and why, a before and after picture, the results against their limits,
and what is unsure. Name parts by what they do, not only by number.

When a lesson would help on any board, propose it to the user as one line for the matching reference here, with its cause and no names, paths or facts from the project,
because every project shares this skill and it is public. If this folder is a submodule, the change goes to the skill's own clone. Facts about one board belong in that board's plan or log.
