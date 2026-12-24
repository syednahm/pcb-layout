"""Checks the tools on small boards made here. Needs KiCad, but no open window, and takes under a minute.

scripts/pcb setup, then  ~/.local/share/pcb-layout/venv/bin/python3 -B tests/run.py
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import pcbnew
import wx

import closeup

wx.Log.EnableLogging(False)
app = wx.App(False)
MM = pcbnew.VECTOR2I_MM

PLAN = """# Test
## Board
| Item | Value |
|---|---|
| Size mm | 40 × 30 |
| Copper layers | 2 |
| Copper temperature C | 20 |
| Clearance mm | 0.2 |
| Via mm | 0.6 / 0.3 |
| Edge room mm | 1 |
## Stackup
| Layer | Thickness | Dk |
|---|---|---|
| F.Cu | 35 µm | |
| gap core | 1.5 mm | 4.5 |
| B.Cu | 35 µm | |
## Planes
| Layer | Net |
|---|---|
| B.Cu | GND |
## Zones
| Zone | Box | Parts |
|---|---|---|
| All | 0, 0, 40, 30 | U1, C1, J1 |
## Layout sources
| Part | Document | Page | What it asks |
|---|---|---|---|
| U1, J1 | none published | – | – |
## Power paths
| Path | Average A | Peak A | Width mm | Limit mV | Pads | Basis |
|---|---|---|---|---|---|---|
| in | 1 | 1 | 1 | 20 | J1.1 > U1.1 | test |
## Signals
| Signal | Nets | Width mm | Gap mm | Layers | Max vias | Max length mm | Mismatch mm | Source |
|---|---|---|---|---|---|---|---|---|
| Sense | SENSE | 0.2 | | F.Cu | 0 | 20 | | test |
## Parts at their pins
| Parts | Pins | Limit mm | Source |
|---|---|---|---|
| C1 | U1.1 | 3.2 | test |
## Keep apart
| Nets | From | Clearance mm | Why |
|---|---|---|---|
| SENSE | VIN | 1 | test |
## Switching loops
| Loop | Pads | Limit mm | Source |
|---|---|---|---|
| hot | C1.1 > U1.1 > U1.2 > C1.2 | 15 | test |
## Heat
| Part | Watts | Board limit C | Source |
|---|---|---|---|
| U1 | 0.5 | 200 | test |
"""
PARTS = {"U1": ["VIN", "GND", "SENSE"], "C1": ["VIN", "GND"], "J1": ["VIN", "GND", "SENSE"]}
PLACED = {"move": {"J1": [6, 10, 0], "U1": [26, 10, 0], "C1": [30, 10, 0]},
          "track": [{"net": "VIN", "layer": "F.Cu", "width": 1, "points": ["J1.1", "U1.1"]},
                    {"net": "VIN", "layer": "F.Cu", "width": 1, "points": ["U1.1", "C1.1"]}]}


def make(folder):
    """A board as KiCad creates it from a schematic: every part at one point, no outline."""
    folder.mkdir(parents=True)
    path = folder / "main.kicad_pcb"
    board = pcbnew.NewBoard(str(path))
    nets = {}
    for name in ("VIN", "GND", "SENSE"):
        nets[name] = pcbnew.NETINFO_ITEM(board, name)
        board.Add(nets[name])
    for ref, names in PARTS.items():
        part = pcbnew.FOOTPRINT(board)
        part.SetReference(ref)
        for n, name in enumerate(names):
            pad = pcbnew.PAD(part)
            pad.SetNumber(str(n + 1)), pad.SetShape(pcbnew.PAD_SHAPE_RECTANGLE), pad.SetSize(MM(1, 1))
            pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD), pad.SetLayerSet(pcbnew.PAD.SMDMask())
            pad.SetPosition(MM(0, 3 * n)), pad.SetNet(nets[name])
            part.Add(pad)
        board.Add(part)
    pcbnew.SaveBoard(str(path), board)
    (folder / "plan.md").write_text(PLAN)
    return path


def pcb(*arguments, given=None):
    run = subprocess.run([ROOT / "scripts/pcb", *map(str, arguments)], input=given, capture_output=True, text=True)
    return run.returncode, run.stdout + run.stderr


class Tools(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        base = Path(cls.temp.name)
        # Two projects whose boards share a name, in folders with spaces
        cls.one, cls.two = make(base / "Project One"), make(base / "Project Two")
        cls.plan = cls.one.with_name("plan.md")
        code, said = pcb("prepare", cls.one, "--plan", cls.plan)
        assert code == 0, said
        cls.done = cls.one.with_name("done.kicad_pcb")
        code, said = pcb("edit", "-", "--board", cls.one, "--out", cls.done, given=json.dumps(PLACED))
        assert code == 0, said

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def edited(self, name, job, board=None):
        out = self.one.with_name(name + ".kicad_pcb")
        code, said = pcb("edit", "-", "--board", board or self.done, "--out", out, given=json.dumps(job))
        self.assertEqual(code, 0, said)
        return out

    def test_plan_has_nothing_to_fix(self):
        code, said = pcb("plan", self.plan, self.one)
        self.assertEqual(code, 0, said)

    def test_plan_names_a_missing_ground(self):
        plan = self.one.with_name("noground.md")
        plan.write_text(PLAN.replace("| B.Cu | GND |", "| B.Cu | AGND |"))
        self.assertIn("no ground net named AGND", pcb("plan", plan, self.one)[1])

    def test_resistance_equals_the_hand_calculation(self):
        # 20 mm of 1 mm track between 1 mm pads: 20 squares of 35 µm copper at 20 °C, 0.4926 mΩ each
        said = pcb("power", self.done, "--plan", self.plan)[1]
        drop = float(said.split("OK   in: ")[1].split(" mV")[0])
        self.assertAlmostEqual(drop, 20 * 1.724e-5 / .035 * 1000, delta=.6)

    def test_heat_runs_and_warms_the_board(self):
        code, said = pcb("heat", self.done, "--plan", self.plan, "--ambient", 25)
        self.assertEqual(code, 0, said)
        self.assertGreater(float(said.split("board ")[1].split(" ")[0]), 30)

    def test_far_capacitor_and_long_loop_are_problems(self):
        said = pcb("check", self.edited("far", {"move": {"C1": [30, 20, 0]}}), "--plan", self.plan)[1]
        self.assertIn("PROBLEM C1 is", said)
        self.assertIn("PROBLEM The hot loop", said)

    def test_plan_rules_reach_kicad(self):
        near = self.edited("near", {"track": [{"net": "SENSE", "layer": "F.Cu", "points": [[10, 11], [20, 11]]}]})
        self.assertIn("Keep SENSE from VIN", pcb("verify", near, "--plan", self.plan)[1])

    def test_an_unreadable_rule_is_named(self):
        bad = self.edited("bad", {"move": {"C1": [30, 10.1, 0]}})
        rules = bad.with_suffix(".kicad_dru")
        rules.write_text(rules.read_text() + '\n(rule "Typo" (condition "A.NetName == &&") (constraint clearance (min 1mm)))\n')
        said = pcb("verify", bad, "--plan", self.plan)[1]
        self.assertIn("checks NONE of them", said)
        self.assertIn('"Typo"', said)

    def test_a_bad_batch_writes_nothing(self):
        out = self.one.with_name("nothing.kicad_pcb")
        for job in ({"move": {"U99": [1, 1]}}, {"via": [{"net": "NOPE", "at": [[1, 1]]}]}, {"typo": [1]}):
            self.assertNotEqual(pcb("edit", "-", "--board", self.done, "--out", out, given=json.dumps(job))[0], 0)
            self.assertFalse(out.exists())
        self.assertNotEqual(pcb("edit", "-", "--board", self.done, "--out", self.done, given=json.dumps(PLACED))[0], 0)

    def test_groundvias_lie_on_ground(self):
        batch = self.one.with_name("vias.json")
        code, said = pcb("groundvias", self.done, "--plan", self.plan, "-o", batch)
        self.assertEqual(code, 0, said)
        job = json.loads(batch.read_text())
        self.assertTrue(job["via"])
        self.assertEqual({v["net"] for v in job["via"]}, {"GND"})
        self.assertNotIn("shorting", pcb("verify", self.edited("vias", job), "--plan", self.plan)[1])

    def test_boards_with_one_name_keep_separate_pictures(self):
        spots = [pcb("closeup", b, "--box=0,0,10,10")[1].strip().splitlines()[-1].split(".png")[0] for b in (self.one, self.two)]
        self.assertNotEqual(*spots)

    def test_live_must_name_its_project(self):
        """Two KiCad windows, both with main.kicad_pcb. Only the named project may be reached."""
        folders = {"ipc://one": self.one.parent, "ipc://two": self.two.parent}
        opened = lambda socket_path, timeout_ms: SimpleNamespace(socket=socket_path, get_board=lambda: SimpleNamespace(
            name="main.kicad_pcb", document=SimpleNamespace(project=SimpleNamespace(path=str(folders[socket_path])))))
        both = {folder.resolve(): [socket] for socket, folder in folders.items()}
        with mock.patch.object(closeup, "sessions", return_value=both), mock.patch("kipy.KiCad", side_effect=opened):
            for socket, folder in folders.items():
                self.assertEqual(closeup.live_board(folder)[0].socket, socket)
            for wrong in ("", self.one.parent.parent):
                with self.assertRaises(SystemExit) as stop:
                    closeup.live_board(wrong)
                self.assertIn("Project Two", str(stop.exception))
        twice = {self.one.parent.resolve(): ["ipc://one", "ipc://two"]}
        with mock.patch.object(closeup, "sessions", return_value=twice), self.assertRaises(SystemExit):
            closeup.live_board(self.one.parent)


if __name__ == "__main__":
    unittest.main()
