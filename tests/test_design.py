import unittest

from scripts import design, test_library as lib


class DesignTests(unittest.TestCase):
    def test_reuses_existing_case_drafts_missing_and_splits_layers(self):
        library = lib.load_library(lib.BUILTIN_LIBRARY)
        spec = {
            "requirements": [
                {
                    "id": "REQ-COMM-ZERO-DROP",
                    "title": "100 Hz 传感器连续传输零丢帧",
                    "levels": ["simulation", "board"],
                    "conditions": {"rate_hz": 100, "duration_s": 600},
                    "observations": ["frame-sequence", "device-drop-counter"],
                    "fault_check": True,
                    "criteria": [
                        {"id": "zero-drop", "kind": "field", "source": "analysis/sequence.json", "field": "dropped_frames", "eq": 0},
                        {"id": "jitter", "kind": "field", "source": "analysis/sequence.json", "field": "interval_jitter_max_s", "max": 0.002, "unit": "s"},
                    ],
                }
            ]
        }
        out = design.design_from_requirements(spec, library)
        self.assertFalse(out["ready_to_execute"])
        self.assertEqual(out["unresolved_parameters"][0]["field"], "frame-stream-continuity")
        # Reused simulation case from builtin library, drafted board case + fault cases
        self.assertIn("frame-stream-continuity", out["reused_cases"])
        self.assertIn("req-comm-zero-drop-board", out["draft_cases"])
        self.assertEqual(set(out["plans_by_layer"].keys()), {"simulation", "board"})

    def test_missing_threshold_or_condition_blocks_execution(self):
        library = lib.load_library(lib.BUILTIN_LIBRARY)
        spec = {
            "requirements": [
                {
                    "id": "REQ-UNKNOWN-LIMIT",
                    "title": "未定阈值的低功耗唤醒",
                    "level": "board",
                    "conditions": {},
                    "criteria": [{"id": "wake-time", "kind": "field", "source": "analysis/wake.json", "field": "wake_s", "max": "TBD", "unit": "TBD"}],
                }
            ]
        }
        out = design.design_from_requirements(spec, library)
        self.assertFalse(out["ready_to_execute"])
        fields = {u["field"] for u in out["unresolved_parameters"]}
        self.assertIn("conditions", fields)
        self.assertIn("criteria.wake-time.threshold", fields)
        self.assertIn("criteria.wake-time.unit", fields)


if __name__ == "__main__":
    unittest.main()
