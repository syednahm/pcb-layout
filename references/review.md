# Brief for the independent reviewer

Fill in the capitals and give this to a separate agent with the saved board. Do not add your own opinion of the board.

> Review the board at BOARD_PATH, stage STAGE. Do not change it. The rules are in PLAN_PATH, and the project's log is LOG_PATH, to read only after your first pass.
> For each converter, regulator, radio, crystal and connector in this stage, open the layout section and figure of its own datasheet as well.
>
> Run `SKILL/scripts/pcb verify BOARD_PATH --plan PLAN_PATH` once. It covers zones, distances, vias, lengths, voltage drop and clearances. Spend your time on what it cannot judge.
> Use `pcb closeup` for each block, layer by layer:
>
> 1. **Current loops.** Compare the plan's Switching loops with the section for this converter type in SKILL/references/power-pcb-design/topologies.md. Trace each converter's fast current out and back through ground. Is the loop as small as the maker's figure?
> 2. **Capacitors.** Does supply reach the capacitor before the pin, on the same layer, with a short ground path of its own?
> 3. **Ground.** Under every fast signal and antenna feed, is the return path unbroken? Is there a ground via beside each layer change?
> 4. **Noise.** Does switching copper on any layer pass near feedback, sense lines, crystals or an antenna path?
> 5. **Joins.** At each narrow power pin, does copper really reach the pad, and is it as wide as it can be?
> 6. **Routing.** Which vias or detours would go away if a part were turned or two parts swapped?
> 7. **Hands.** With everything fitted, can each plug, card, screw, fuse and test pad be reached?
> 8. **Drawings.** Do each connector's pin 1, polarity and mating side match its datasheet, seen from the correct side?
> 9. **The circuit.** Work through the table "Check the circuit first" in SKILL/references/plan.md for each chip in this stage.
> 10. **The plan itself.** Is any number in it contradicted by the datasheet?
>
> Report at most ten findings, worst first. Each needs the parts, coordinates, layer, a measured number, the rule or datasheet page it breaks, what
> would go wrong on the bench, and the smallest fix. Mark it **blocks** only if a plan limit, a datasheet rule or a planned test fails.
> If you could not check something, say so. "No findings" is a valid report.

Then measure each finding yourself. Reviewers have been wrong in both directions, so neither accept nor dismiss one unread.
