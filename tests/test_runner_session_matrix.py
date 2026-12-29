from pathlib import Path
import sys
import tempfile
import unittest

from scripts import contract_v2 as c, matrix, runner, session


def _plan(cases, level="host", caps=("run-host-tests",)):
    return {
        "version": 2,
        "profile_id": f"{level}-prof",
        "profile": {"level": level, "capabilities": list(caps)},
        "cases": [
            {
                "case_id": cid,
                "status": "eligible",
                "missing_capabilities": [],
                "level_matches": True,
                "definition": defn,
            }
            for cid, defn in cases
        ],
    }


def _base_case(adapter, *, level="host", caps=("run-host-tests",), criteria=None, reqs=None, timeout_s=10):
    d = {
        "title": f"case-{adapter}",
        "level": level,
        "requires": list(caps),
        "observations": ["stdout-log"],
        "expected": ["ok"],
        "adapter": adapter,
        "timeout_s": timeout_s,
    }
    if criteria is not None:
        d["criteria"] = criteria
    if reqs is not None:
        d["requirements"] = reqs
    return d


class RunnerSessionMatrixTests(unittest.TestCase):
    def test_cleanup_runs_on_failure_and_timeout_and_blocks_unauthorized_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cleanup_marker = root / "cleaned.txt"
            adapters = {
                "fail-case": {
                    "command": [sys.executable, "-c", "import sys; print('boom'); sys.exit(1)"],
                    "cleanup": [sys.executable, "-c", f"from pathlib import Path; Path(r'{cleanup_marker}').write_text('yes')"],
                },
                "timeout-case": {
                    "command": [sys.executable, "-c", "import time; time.sleep(5)"],
                    "cleanup": [sys.executable, "-c", "print('cleaned-after-timeout')"],
                    "timeout_s": 0.4,
                },
            }
            pl = _plan(
                [
                    ("c-fail", _base_case("fail-case")),
                    ("c-timeout", _base_case("timeout-case", timeout_s=0.4)),
                    ("c-unauth", _base_case("not-registered")),
                ]
            )
            exp_dir = runner.init_experiment(
                root / "EXP-1",
                experiment_id="EXP-1",
                plan=pl,
                baseline={"git_head": "1111111"},
                conditions={"rate_hz": 100},
                remaining_validation=["board check"],
            )
            res = runner.run_experiment(exp_dir, adapters=adapters)
            by_id = {x["case_id"]: x for x in res["cases"]}
            self.assertEqual(by_id["c-fail"]["status"], "fail")
            self.assertEqual(by_id["c-fail"]["cleanup"]["status"], "confirmed")
            self.assertTrue(cleanup_marker.is_file())
            self.assertEqual(by_id["c-timeout"]["status"], "inconclusive")
            self.assertEqual(by_id["c-timeout"]["cleanup"]["status"], "confirmed")
            self.assertEqual(by_id["c-unauth"]["status"], "blocked")
            # Full v2 verification passes on generated bundle
            summary, code = c.verify_experiment(exp_dir)
            self.assertEqual(code, 1)
            self.assertEqual(summary["verdict"], "fail")
            self.assertTrue((exp_dir / "handoff/debug_request.json").is_file())

    def test_checkpoint_pause_resume_and_safety_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adapters = {
                "ok": {"command": [sys.executable, "-c", "print('pass')"]},
            }
            pl = _plan([("c1", _base_case("ok")), ("c2", _base_case("ok"))])
            exp_dir = runner.init_experiment(
                root / "EXP-P",
                experiment_id="EXP-P",
                plan=pl,
                baseline={"git_head": "aaaaaaa"},
                conditions={},
                remaining_validation=[],
                owner="alice",
            )
            # Pause cleanly after 1 case
            res1 = runner.run_experiment(exp_dir, adapters=adapters, stop_after=1)
            self.assertEqual(res1["verdict"], "not_run")
            cp = c.load_json(exp_dir / "checkpoint.json")
            self.assertEqual(cp["completed_cases"], ["c1"])
            self.assertEqual(cp["pending_cases"], ["c2"])

            # Counterexample 1: baseline drift refuses resume
            out_drift, code_drift = session.resume_experiment(
                exp_dir, baseline="bbbbbbb", owner="alice", revision=cp["revision"], adapters=adapters
            )
            self.assertEqual(code_drift, 1)
            self.assertFalse(out_drift["resumed"])
            self.assertIn("baseline", out_drift["guard"]["blockers"])

            # Counterexample 2: unknown hardware operation refuses resume
            cp_bad = dict(cp)
            cp_bad["operations"] = list(cp["operations"]) + [
                {"id": "power-cycle", "intent": "power cycle board", "state": "unknown", "receipt": None}
            ]
            c.save_json(exp_dir / "checkpoint.json", cp_bad, overwrite=True)
            out_unk, code_unk = session.resume_experiment(
                exp_dir, baseline="aaaaaaa", owner="alice", revision=cp["revision"], adapters=adapters
            )
            self.assertEqual(code_unk, 1)
            self.assertFalse(out_unk["resumed"])

            # Confirm operation -> clean resume completes c2 and reaches pass
            c.save_json(exp_dir / "checkpoint.json", cp, overwrite=True)
            out_ok, code_ok = session.resume_experiment(
                exp_dir, baseline="aaaaaaa", owner="alice", revision=cp["revision"], adapters=adapters
            )
            self.assertEqual(code_ok, 0)
            self.assertTrue(out_ok["resumed"])
            self.assertEqual(out_ok["verdict"], "pass")

    def test_retest_chain_budget_and_multi_version_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ok_adapter = {"ok": {"command": [sys.executable, "-c", "print('ok')"]}}
            fail_adapter = {"ok": {"command": [sys.executable, "-c", "import sys; sys.exit(1)"]}}
            timeout_adapter = {"ok": {"command": [sys.executable, "-c", "import time; time.sleep(5)"], "timeout_s": 0.3}}

            # Only the timeout adapter gets a short deadline. A case-level
            # override also times out ordinary Windows interpreter startup.
            case = _base_case("ok", reqs=["REQ-1"])
            del case["timeout_s"]
            pl = _plan([("c1", case)])

            # Build v1.0 at rate 100 Hz -> pass
            e_b1 = runner.init_experiment(
                root / "E-V1",
                experiment_id="E-V1",
                plan=pl,
                baseline={"build": "v1.0"},
                conditions={"rate_hz": 100},
                remaining_validation=[],
            )
            self.assertEqual(runner.run_experiment(e_b1, adapters=ok_adapter)['verdict'], 'pass')

            # Build v2.0 first attempt -> inconclusive (timeout), then retest -> pass (preserving first round!)
            e_b2_0 = runner.init_experiment(
                root / "E-V2",
                experiment_id="E-V2",
                plan=pl,
                baseline={"build": "v2.0"},
                conditions={"rate_hz": 100},
                remaining_validation=[],
                retest_budget=1,
            )
            first = runner.run_experiment(e_b2_0, adapters=timeout_adapter)
            self.assertIn('timed out', first['cases'][0]['reason'])
            e_b2_1 = session.create_retest(e_b2_0, root / "E-V2-R1")
            runner.run_experiment(e_b2_1, adapters=ok_adapter)

            # Exceeding retest budget must raise ValueError
            with self.assertRaisesRegex(ValueError, "budget exhausted"):
                session.create_retest(e_b2_1, root / "E-V2-R2", include_fail=True)

            chain = session.summarize_chain([e_b2_0, e_b2_1])
            self.assertEqual(chain["first_round_verdict"], "inconclusive")
            self.assertEqual(chain["final_verdict"], "pass")
            self.assertTrue(chain["cases"][0]["had_initial_failure"])
            self.assertTrue(chain["cases"][0]["recovered_on_retest"])

            # Build v3.0 at rate 100 Hz -> fail (regression from v1.0) AND second run pass -> flaky!
            e_b3_a = runner.init_experiment(
                root / "E-V3-A",
                experiment_id="E-V3-A",
                plan=pl,
                baseline={"build": "v3.0"},
                conditions={"rate_hz": 100},
                remaining_validation=[],
            )
            self.assertEqual(runner.run_experiment(e_b3_a, adapters=ok_adapter)['verdict'], 'pass')
            e_b3_b = runner.init_experiment(
                root / "E-V3-B",
                experiment_id="E-V3-B",
                plan=pl,
                baseline={"build": "v3.0"},
                conditions={"rate_hz": 100},
                remaining_validation=[],
            )
            self.assertEqual(runner.run_experiment(e_b3_b, adapters=fail_adapter)['verdict'], 'fail')

            # Build v3.0 at DIFFERENT condition (rate 200 Hz) -> MUST be isolated in separate group!
            e_other = runner.init_experiment(
                root / "E-V3-200",
                experiment_id="E-V3-200",
                plan=pl,
                baseline={"build": "v3.0"},
                conditions={"rate_hz": 200},
                remaining_validation=[],
            )
            runner.run_experiment(e_other, adapters=ok_adapter)

            req_spec = {"requirements": [{"id": "REQ-1"}, {"id": "REQ-2"}]}
            mat = matrix.build_matrix([e_b1, e_b2_1, e_b3_a, e_b3_b, e_other], requirements_spec=req_spec)
            self.assertEqual(len(mat["groups"]), 2)  # strict condition isolation!
            self.assertEqual(len(mat["regressions"]), 1)
            self.assertEqual(len(mat["flaky_cases"]), 1)
            self.assertEqual(mat["requirement_coverage"]["uncovered_ids"], ["REQ-2"])
            self.assertEqual(mat["verdict"], "fail")
            md = matrix.render_markdown(mat)
            self.assertIn("退化项", md)
            self.assertIn("Flaky", md)

            # Tampering an evidence file must be rejected by matrix.build_matrix
            (e_b1 / "raw/c1/output.log").write_text("tampered\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                matrix.build_matrix([e_b1])


if __name__ == "__main__":
    unittest.main()
