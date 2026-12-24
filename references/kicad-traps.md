# KiCad traps

Each was met on a real board, with KiCad 10.0.8 and kicad-python 0.8.0.

**Working on the open board**

- Tools that read the saved file do not see unsaved work, so an unsaved board looks clean. `live:FOLDER` reads the window.
- A KiCad MCP server may be attached to the file while the window is open. Its edits are then lost or overwrite yours. Ask it which one it uses before any edit, and prefer `pcb edit`.
- KiCad gives a new via the net of any ground pour it lands in. `pcb edit` empties the pours first and checks the nets afterwards. Refill (key B) before saving.
- A pour made through the live API without a spoke gap joins every pad solidly, which is hard to solder. The rehearsal looked right, the board did not. `pcb edit` sets the gap, and `pcb compare` shows such a difference.
- Loose copper that touches another net after a move can change net. Check after every move.
- Pours in the window are stale after an edit. The tools refill their own copy, so trust their picture.
- The live API cannot change the net of a pad already on the board. After a schematic change use Tools > Update PCB from Schematic, then `pcb compare` with the last saved copy.
- Saving a board through KiCad's Python can rewrite the project file, net classes included. The tools restore it.
- Another agent or the user may be in the same window. One writer at a time.

**Results that mislead**

- One custom rule KiCad cannot read switches **all** custom rules off, and the command line still reports success. `pcb verify` adds a rule that must fire, and says so when it does not.
- OpenPE refuses boards with unusual pads, and treats each pad as a point, so a transistor's large tab reads about half as much again in resistance. Use it for its converter pages and pictures, and `pcb power` for the number.
- KiCad's report stops at 499 missing connections. `pcb check` lists the open nets in full.
- A pour can stop 0.03 mm short of a pad and look joined. A coarse resistance grid also bridges it. `pcb power` decides on the exact shapes.
- A footprint can hold copper with no net, such as a chip's tab, which keeps the pour away. The path shows as open.
- Footprints without a courtyard can overlap without a warning. `pcb prepare` adds the missing ones.
- A wrong pin number in a library symbol or footprint passes every check, because schematic and board agree. Only the maker's drawing shows it.
- Rule findings inside a connector's own footprint repeat on every run. Look into each once, then list it under Known findings with its count, so a new one stands out.
- Simplified copies for a heat calculation can lose the copper that matters. If the result is startling, look at the copy first.

**Files**

- Board versions often share one file name. Confirm the open folder.
- Never edit a `.kicad_pcb` or `.kicad_pro` while KiCad has it open. `~name.lck` beside the file shows that it is.
