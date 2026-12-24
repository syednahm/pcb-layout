# pcb-layout

A skill for coding agents that lays out, checks and reviews printed circuit boards in KiCad 10. It works with any agent that reads
[Agent Skills](https://agentskills.io/specification), such as Claude Code, Codex, Cursor and Grok Build.

Each board keeps its numbers in one plan file inside its own project. The scripts read that plan and measure the real copper against it. Nothing about
a board is stored here. Start with a line such as "lay out this board, making 10". The method is in [SKILL.md](SKILL.md).

## Install for every project on this computer

```sh
git clone https://github.com/syednahm/pcb-layout.git ~/Developer/pcb-layout
~/Developer/pcb-layout/scripts/pcb install   # links it into ~/.agents/skills and ~/.claude/skills
~/Developer/pcb-layout/scripts/pcb setup     # builds the Python the scripts use, once
```

It needs KiCad 10, and `pdftotext` (poppler) to read datasheets. Tested on macOS only.

## Pin a version inside one repository

```sh
git submodule add https://github.com/syednahm/pcb-layout.git .agents/skills/pcb-layout
ln -s ../../.agents/skills/pcb-layout .claude/skills/pcb-layout      # from the repository root, for Claude Code
```

Others then run `git submodule update --init .agents/skills/pcb-layout` after cloning. Where both this and the install above exist, an agent may list the
skill twice. Both follow the same method.

## Change it

Edit the clone, never the submodule copy, so there is one place for changes. Then:

```sh
~/.local/share/pcb-layout/venv/bin/python3 -B tests/run.py
git commit -am "What changed" && git push
git submodule update --remote .agents/skills/pcb-layout      # in each repository that pins it, then commit there
```

Facts about one board belong in that board's plan or log, not here.

## License and credit

[MIT](LICENSE), except three reference pages. They come unchanged from [AI-PCB-layout](https://github.com/ChengminLi/AI-PCB-layout) and stay
under CC BY 4.0. See their [notice](references/power-pcb-design/NOTICE.md).
