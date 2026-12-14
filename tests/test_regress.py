from pathlib import Path
import tempfile
import unittest

from scripts import contract_v2 as c, evaluate as ev, regress as r


class CriteriaTests(unittest.TestCase):
    def test_metric_limits_and_unit_guard(self):
        pair = dict(
            comparable=True,
            candidate=dict(units={"output": "V"}),
            metrics={"measure.step": {"rise_time_s": dict(relative_pct=-30)}, "output": {"peak_abs": dict(after=1.1)}},
        )
        self.assertEqual(
            r.assess(pair, dict(id="a", metric=["measure.step", "rise_time_s"], field="relative_pct", max=-30, unit="%"))["status"],
            "pass",
        )
        self.assertEqual(
            r.assess(pair, dict(id="b", metric=["output", "peak_abs"], field="after", max=1.09, unit="V"))["status"],
            "fail",
        )
        self.assertEqual(
            r.assess(pair, dict(id="c", metric=["output", "peak_abs"], field="after", max=1.1, unit="A"))["status"],
            "inconclusive",
        )

    def test_aggregate_priority(self):
        self.assertEqual(r.aggregate(["pass", "pass"]), "pass")
        self.assertEqual(r.aggregate(["pass", "inconclusive"]), "inconclusive")
        self.assertEqual(r.aggregate(["inconclusive", "fail"]), "fail")
        self.assertEqual(r.aggregate(["blocked", "pass"]), "blocked")
        self.assertEqual(r.aggregate([]), "not_run")

    def test_field_coverage_and_log_criteria(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            c.save_json(
                root / "analysis/sequence.json",
                {"dropped_frames": 0, "interval_jitter_max_s": 0.001, "coverage_status": "covered"},
            )
            c.save_json(root / "waveforms/coverage.json", {"status": "covered"})
            (root / "raw").mkdir()
            (root / "raw/run.log").write_text("OK: 100 frames verified\n", encoding="utf-8")

            criteria = [
                {"id": "cov", "kind": "coverage", "source": "waveforms/coverage.json"},
                {"id": "drop", "kind": "field", "source": "analysis/sequence.json", "field": "dropped_frames", "eq": 0},
                {"id": "jit", "kind": "field", "source": "analysis/sequence.json", "field": "interval_jitter_max_s", "max": 0.002},
                {"id": "rc", "kind": "exit_code", "eq": 0},
                {"id": "log", "kind": "regex", "source": "raw/run.log", "pattern": r"100 frames verified"},
            ]
            verdict, items = ev.evaluate_criteria(root, criteria, exit_code=0)
            self.assertEqual(verdict, "pass")
            self.assertEqual(len(items), 5)

            # Interrupted coverage must yield inconclusive, never pass
            c.save_json(
                root / "analysis/sequence.json",
                {"dropped_frames": 0, "interval_jitter_max_s": 0.001, "coverage_status": "partial"},
                overwrite=True,
            )
            verdict2, _ = ev.evaluate_criteria(root, criteria, exit_code=0)
            self.assertEqual(verdict2, "inconclusive")

    def test_extract_recapture_advice_from_findings(self):
        findings = {
            "runs": [
                {"run": 1, "state": "recapture", "missing": ["actuator", "limit"], "channels": {"limit": {"candidate": "g_lim"}}}
            ]
        }
        advice = ev.extract_recapture_advice(findings)
        self.assertEqual(len(advice), 1)
        self.assertEqual(advice[0]["missing"], ["actuator", "limit"])


if __name__ == "__main__":
    unittest.main()
