"""Say exactly what differs between two boards. pcb compare OLD NEW, each a .kicad_pcb file or live:PROJECT_FOLDER.

Use it after an undo, to prove the board is back, and after Update PCB from Schematic, to prove nothing else moved.
"""
import argparse
import tempfile
from pathlib import Path

import pcbnew
import wx

from closeup import load, mm


def contents(board):
    at = lambda p: (round(mm(p.x), 3), round(mm(p.y), 3))
    found = set()
    for f in board.GetFootprints():
        ref = f.GetReference()
        found.add(("part", ref, f.GetValue(), at(f.GetPosition()), round(f.GetOrientationDegrees() % 360, 1),
                   "back" if f.IsFlipped() else "front", f.GetFPIDAsString()))
        found |= {("pad", f"{ref}.{p.GetNumber()}", at(p.GetPosition()), at(p.GetSize()), p.GetNetname()) for p in f.Pads()}
    for t in board.GetTracks():
        via = isinstance(t, pcbnew.PCB_VIA)
        found.add(("via" if via else "track", t.GetNetname(), t.GetLayerName(), *sorted((at(t.GetStart()), at(t.GetEnd()))),
                   mm(t.GetWidth(pcbnew.F_Cu) if via else t.GetWidth())))
    for z in board.Zones():
        layers = " ".join(board.GetLayerName(n) for n in z.GetLayerSet().Seq())
        joint = z.GetPadConnection()  # the gap only matters where pads have spokes
        spokes = f"pads {joint}, gap {mm(z.GetThermalReliefGap()):.2f}" if joint in (pcbnew.ZONE_CONNECTION_THERMAL, pcbnew.ZONE_CONNECTION_THT_THERMAL) else f"pads {joint}"
        found.add(("clear" if z.GetIsRuleArea() else "pour", z.GetNetname(), z.GetZoneName(), layers, round(mm(mm(z.Outline().Area())), 2),
                   z.GetAssignedPriority(), "" if z.GetIsRuleArea() else spokes))
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("old"), parser.add_argument("new")
    args = parser.parse_args()
    wx.Log.EnableLogging(False)
    app = wx.App(False)
    with tempfile.TemporaryDirectory() as temp:
        old, new = (contents(load(b, n, Path(temp))[1]) for b, n in ((args.old, "old"), (args.new, "new")))
    links = [{(i[1], i[-1]) for i in side if i[0] == "pad"} for side in (old, new)]
    print("Every pad has the same net on both" if links[0] == links[1] else
          "Pads whose net differs: " + ", ".join(sorted({p for p, _ in links[0] ^ links[1]})[:40]))
    gone, added = sorted(old - new, key=str), sorted(new - old, key=str)
    print("The boards are the same" if not (gone or added) else f"{len(gone)} items only in the old board, {len(added)} only in the new")
    for mark, items in (("-", gone), ("+", added)):
        print("\n".join(f"{mark} {' '.join(map(str, i))}" for i in items[:40]))
    raise SystemExit(bool(gone or added))


if __name__ == "__main__":
    main()
