import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import test_library as lib

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "test_library.py"


class PlanningTests(unittest.TestCase):
    def test_bundled_library_and_suites(self):
        data = lib.load_library(lib.BUILTIN_LIBRARY)
        self.assertEqual(data["version"], 2)
        for suite in data["suites"]:
            pl = lib.plan(data, suite)
            self.assertEqual(pl["version"], 2)
            self.assertTrue(all(c["status"] == "eligible" for c in pl["cases"]))

    def test_cross_layer_split_and_capability_matching(self):
        data = lib.load_library(lib.BUILTIN_LIBRARY)
        plans = lib.plan_split_layers(data, ["host-unit-smoke", "frame-stream-continuity", "boot-status"])
        self.assertEqual(set(plans.keys()), {"host", "simulation", "board"})
        for lvl, pl in plans.items():
            self.assertEqual(pl["profile"]["level"], lvl)
            self.assertTrue(all(cs["status"] == "eligible" for cs in pl["cases"]))

        ranked = lib.match_profiles(data, "board", {"read-status", "read-build-id"})
        self.assertEqual(ranked[0]["profile_id"], "bench-status")
        self.assertTrue(ranked[0]["compatible"])
        self.assertFalse(ranked[1]["compatible"])

    def test_library_crud_orphan_ref_protection_and_promotion(self):
        data = lib.load_library(lib.BUILTIN_LIBRARY)
        with self.assertRaisesRegex(ValueError, "still referenced"):
            lib.remove_case(data, "boot-status", cascade=False)
        removed = lib.remove_case(data, "boot-status", cascade=True)
        self.assertNotIn("boot-status", removed["cases"])

        promoted = lib.promote_criterion(
            data,
            case_id="sensor-zero-drop",
            title="传感器零丢帧长期回归",
            level="simulation",
            requires=["run-simulation", "sequence-analysis"],
            observations=["frame-sequence"],
            criterion={"id": "zero-drop", "kind": "field", "source": "analysis/sequence.json", "field": "dropped_frames", "eq": 0},
            suite_id="simulation-smoke",
        )
        self.assertIn("sensor-zero-drop", promoted["cases"])
        self.assertIn("sensor-zero-drop", promoted["suites"]["simulation-smoke"]["cases"])

    def test_cli_blocked_returns_one(self):
        proc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(SCRIPT), "plan", "--case", "parameter-persistence", "--profile", "bench-status"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 1)
        out = json.loads(proc.stdout)
        self.assertEqual(out["cases"][0]["status"], "blocked")
        self.assertIn("controlled-restart", out["cases"][0]["missing_capabilities"])


if __name__ == "__main__":
    unittest.main()
