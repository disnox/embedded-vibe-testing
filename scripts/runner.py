"""Controlled v2 test runner: setup -> execute -> collect -> evaluate -> guaranteed cleanup.

Security & safety guarantees:
  - Executes ONLY commands explicitly registered in profile['adapters'] (never shell strings from logs).
  - Always executes cleanup on error or timeout and records cleanup receipts.
  - Emits structured Debug/Analysis handoff requests when cases declare observations/analysis.
  - Persists checkpoint.json after every case for unattended pause/resume and writes schema-valid v2 results.json.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
import time

if __package__:
    from . import contract_v2 as c, evaluate as ev, plan_contract, temporal
else:
    import contract_v2 as c
    import evaluate as ev
    import plan_contract
    import temporal


def _format_cmd(template: list[str], context: dict[str, str]) -> list[str]:
    c.require(isinstance(template, list) and bool(template) and all(isinstance(x, str) for x in template),
              "adapter command must be a non-empty list of strings")
    return [arg.format(**context) for arg in template]


def _run_subprocess(cmd: list[str], *, cwd: Path, timeout_s: float) -> tuple[int, str, str, bool]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr, False
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return 124, out, err + f"\n[runner] timed out after {timeout_s}s\n", True
    except OSError as exc:
        return 127, "", f"[runner] cannot launch adapter: {exc}", False


def init_experiment(
    out_dir: Path,
    *,
    experiment_id: str,
    plan: dict,
    baseline: dict,
    conditions: dict,
    remaining_validation: list[str],
    owner: str = "engineer",
    allowed_observations: list[str] | None = None,
    retest_of: str | None = None,
    retest_reason: str | None = None,
    retest_attempt: int = 0,
    retest_budget: int = 2,
) -> Path:
    """Create a fresh v2 verification experiment directory with experiment.json, plan.json, and checkpoint.json."""
    plan_contract.check_plan_contract(plan, allowed_observations=allowed_observations)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=False)
    (out_dir / "raw").mkdir()
    (out_dir / "handoff").mkdir()

    level = plan["profile"]["level"]
    exp = {
        "format": c.EXP_FORMAT,
        "version": c.SCHEMA_VERSION,
        "experiment_id": experiment_id,
        "kind": "verification",
        "level": level,
        "baseline": baseline,
        "conditions": conditions,
        "remaining_validation": list(remaining_validation),
        "retest_of": retest_of,
        "retest_reason": retest_reason,
        "retest_attempt": retest_attempt,
    }
    if allowed_observations is not None:
        exp["allowed_observations"] = list(allowed_observations)
    c.check_experiment_meta(exp)

    c.save_json(out_dir / "experiment.json", exp)
    c.save_json(out_dir / "plan.json", plan)

    baseline_id = (
        baseline.get("firmware_sha256")
        or baseline.get("elf_sha256")
        or baseline.get("firmware_commit")
        or baseline.get("git_head")
        or baseline.get("source_sha256")
        or baseline.get("build")
    )
    checkpoint = {
        "version": c.SCHEMA_VERSION,
        "experiment_id": experiment_id,
        "baseline": baseline_id,
        "owner": owner,
        "revision": 0,
        "state": "running",
        "completed_cases": [],
        "pending_cases": [cs["case_id"] for cs in plan["cases"]],
        "operations": [],
        "retest_budget": retest_budget,
        "retest_used": retest_attempt,
    }
    c.save_json(out_dir / "checkpoint.json", checkpoint)
    _emit_handoff_requests(out_dir, exp, plan)
    return out_dir


def _emit_handoff_requests(root: Path, exp: dict, plan: dict) -> None:
    """Emit structured Debug & Analysis handoff manifests from case declarations."""
    debug_items = []
    analysis_items = []
    for entry in plan["cases"]:
        spec = entry["definition"]
        cid = entry["case_id"]
        debug_items.append(
            {
                "case_id": cid,
                "level": spec["level"],
                "observations": spec["observations"],
                "clock": spec.get("clock"),
                "window_s": spec.get("window_s"),
                "allowed_observations": exp.get("allowed_observations"),
            }
        )
        windows = [temporal.request(r) for r in spec.get('criteria', []) if r.get('kind') == 'temporal']
        if windows:
            debug_items[-1]['temporal'] = windows
        if windows or spec.get("analysis") or any(r.get("kind") in ("field", "coverage") for r in spec.get("criteria", [])):
            analysis_items.append(
                {
                    "case_id": cid,
                    "analysis": spec.get("analysis", {}),
                    "criteria": spec.get("criteria", []),
                }
            )
    c.save_json(
        root / "handoff/debug_request.json",
        {"version": c.SCHEMA_VERSION, "experiment_id": exp["experiment_id"], "cases": debug_items},
        overwrite=True,
    )
    if analysis_items:
        c.save_json(
            root / "handoff/analysis_request.json",
            {"version": c.SCHEMA_VERSION, "experiment_id": exp["experiment_id"], "cases": analysis_items},
            overwrite=True,
        )


def _save_case_log(root: Path, rel: str, content: str) -> tuple[str, str]:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    text = content if content.strip() else "(empty)\n"
    path.write_text(text, encoding="utf-8")
    return rel, c.sha256_file(path)


def _execute_single_case(root: Path, exp: dict, entry: dict, adapters: dict, cwd: Path, findings: dict | None) -> tuple[dict, list[dict]]:
    cid = entry["case_id"]
    spec = entry["definition"]
    ops: list[dict] = []

    if entry["status"] != "eligible":
        return (
            {
                "case_id": cid,
                "status": "blocked",
                "reason": f"missing capabilities: {', '.join(entry.get('missing_capabilities', [])) or 'level mismatch'}",
                "evidence": [],
                "cleanup": {"status": "not_needed"},
            },
            ops,
        )

    adapter_name = spec.get("adapter")
    if not adapter_name or adapter_name not in adapters:
        return (
            {
                "case_id": cid,
                "status": "blocked",
                "reason": f"adapter {adapter_name!r} is not authorized in profile.adapters",
                "evidence": [],
                "cleanup": {"status": "not_needed"},
            },
            ops,
        )

    adapter = adapters[adapter_name]
    if spec.get("cleanup") and not adapter.get("cleanup"):
        return ({"case_id": cid, "status": "blocked", "reason": "required cleanup not configured",
                 "evidence": [], "cleanup": {"status": "not_needed"}}, ops)
    case_dir = root / "raw" / cid
    case_dir.mkdir(parents=True, exist_ok=True)
    ctx = {
        "exp_dir": str(root),
        "experiment_id": exp['experiment_id'],
        "case_dir": str(case_dir),
        "case_id": cid,
        "python": sys.executable,
    }
    timeout_s = float(spec.get("timeout_s", adapter.get("timeout_s", 30.0)))

    # 1. Optional setup
    setup_failed = None
    if adapter.get("setup"):
        scmd = _format_cmd(adapter["setup"], ctx)
        src, sout, serr, stm = _run_subprocess(scmd, cwd=cwd, timeout_s=timeout_s)
        ops.append(
            {
                "id": f"{cid}:setup",
                "intent": f"Run setup for {cid}",
                "state": "confirmed" if src == 0 and not stm else "failed",
                "receipt": f"rc={src} timeout={stm}",
            }
        )
        if src != 0 or stm:
            setup_failed = f"setup failed (rc={src}, timeout={stm}): {(serr or sout).strip()[:200]}"

    # 2. Execute + guaranteed cleanup
    t0 = time.monotonic()
    rc, stdout, stderr, timed_out = 1, "", "", False
    cleanup_info = {"status": "not_needed"}
    try:
        if setup_failed is None:
            cmd = _format_cmd(adapter["command"], ctx)
            rc, stdout, stderr, timed_out = _run_subprocess(cmd, cwd=cwd, timeout_s=timeout_s)
            ops.append(
                {
                    "id": f"{cid}:execute",
                    "intent": f"Execute case {cid} via authorized adapter {adapter_name}",
                    "state": "confirmed" if not timed_out else "failed",
                    "receipt": f"rc={rc} timeout={timed_out}",
                }
            )
    finally:
        if adapter.get("cleanup"):
            ccmd = _format_cmd(adapter["cleanup"], ctx)
            crc, cout, cerr, ctm = _run_subprocess(ccmd, cwd=cwd, timeout_s=min(timeout_s, 15.0))
            cleanup_ok = crc == 0 and not ctm
            cleanup_info = {
                "status": "confirmed" if cleanup_ok else "failed",
                "receipt": f"rc={crc} timeout={ctm} {(cout or cerr).strip()[:120]}".strip(),
            }
            ops.append(
                {
                    "id": f"{cid}:cleanup",
                    "intent": f"Cleanup after {cid}",
                    "state": "confirmed" if cleanup_ok else "failed",
                    "receipt": cleanup_info["receipt"],
                }
            )
    elapsed_s = round(time.monotonic() - t0, 4)

    # 3. Archive logs & declared evidence files
    log_rel, log_sha = _save_case_log(root, f"raw/{cid}/output.log", f"{stdout}\n{stderr}".strip() + "\n")
    # An adapter returning 0 does not establish that a physical signal was captured.
    log_obs = spec.get("log_observations", [o for o in spec["observations"] if o == "stdout-log"])
    evidence_refs = [{"path": log_rel, "sha256": log_sha, "observations": log_obs if stdout.strip() else []}]
    gaps = []

    for extra in spec.get("artifacts", []):
        try:
            p = c.local_file(root, extra["path"])
        except (ValueError, OSError):
            gaps.append(f"missing artifact {extra['path']}")
            continue
        if p.stat().st_size > 0:
            evidence_refs.append(
                {
                    "path": extra["path"],
                    "sha256": c.sha256_file(p),
                    "observations": list(extra.get("observations", [])),
                }
            )
        else:
            gaps.append(f"empty artifact {extra['path']}")

    # Pin the files used by the evaluator even when they are not raw observations.
    for rule in spec.get("criteria", []):
        src = rule.get("source")
        if src and not any(ref["path"] == src for ref in evidence_refs):
            try:
                path = c.local_file(root, src)
                if path.stat().st_size:
                    evidence_refs.append({"path": src, "sha256": c.sha256_file(path), "observations": []})
                else:
                    gaps.append(f"empty criterion source {src}")
            except (ValueError, OSError):
                gaps.append(f"missing criterion source {src}")

    # Optional coverage file linking
    coverage_ref = None
    cov_rel = spec.get("coverage_path")
    if cov_rel or "window_s" in spec:
        try:
            path = c.local_file(root, cov_rel)
            cov = c.load_json(path)
            clock = spec.get("clock", "device-tick")
            c.require(isinstance(cov, dict) and cov.get("clock", clock) == clock, "coverage clock mismatch")
            c.require(cov.get("status") == "covered", "incomplete coverage")
            if "raw_sha256" in cov:
                c.require(any(r["sha256"] == cov["raw_sha256"] for r in evidence_refs), "coverage source mismatch")
            if "window_s" in spec:
                start, end = c.check_window(spec["window_s"])
                left, right = c.check_window(cov.get("actual_window_s"))
                c.require(cov.get("window_s") == spec["window_s"] and left <= start and right >= end,
                          "incomplete coverage window")
            coverage_ref = {"path": cov_rel, "sha256": c.sha256_file(path), "clock": clock}
        except (ValueError, OSError) as exc:
            gaps.append(f"coverage: {exc}")

    # 4. Evaluate verdict
    if setup_failed is not None:
        status = "blocked"
        reason = setup_failed
        actual = None
        crit_results = []
    elif rc == 127 and stderr.startswith("[runner] cannot launch adapter:"):
        status, reason, actual, crit_results = "blocked", stderr, None, []
    elif timed_out:
        status = "inconclusive"
        reason = f"case timed out after {timeout_s}s"
        actual = None
        crit_results = []
    else:
        criteria = spec.get("criteria") or [{"id": "exit-ok", "kind": "exit_code", "eq": 0}]
        status, crit_results = ev.evaluate_criteria(root, criteria, exit_code=rc, case_id=cid)
        failed_notes = [f"{r['id']}: {r.get('reason', r['status'])}" for r in crit_results if r["status"] != "pass"]
        actual = f"rc={rc}, criteria_pass={sum(r['status'] == 'pass' for r in crit_results)}/{len(crit_results)}"
        reason = "; ".join(failed_notes) if status != "pass" else None

    missing = set(spec["observations"]) - {o for ref in evidence_refs for o in ref["observations"]}
    if missing:
        gaps.append(f"missing observations: {sorted(missing)}")
    if cleanup_info["status"] == "failed":
        gaps.append("cleanup unconfirmed")
    if status == "pass" and rc != 0 and not any(r.get("kind") == "exit_code" for r in criteria):
        gaps.append(f"unexpected adapter exit {rc}")
    if status == "pass" and gaps:
        status, reason = "inconclusive", "; ".join(gaps)

    case_result: dict = {
        "case_id": cid,
        "status": status,
        "evidence": evidence_refs,
        "criteria": crit_results,
        "cleanup": cleanup_info,
        "duration_s": elapsed_s,
    }
    if status in ("pass", "fail") and actual:
        case_result["actual"] = actual
    if status != "pass":
        case_result["reason"] = reason or f"status={status}"
        advice = ev.extract_recapture_advice(findings)
        if advice:
            case_result["recapture_advice"] = advice
    if coverage_ref is not None:
        case_result["coverage"] = coverage_ref

    return case_result, ops


def run_experiment(
    root: Path,
    *,
    adapters: dict,
    cwd: Path | None = None,
    stop_after: int | None = None,
) -> dict:
    """Execute pending cases in a v2 verification experiment, updating checkpoint.json and results.json."""
    root = Path(root).resolve(strict=True)
    work_cwd = Path(cwd).resolve() if cwd else root
    exp = c.check_experiment_meta(c.load_json(c.local_file(root, "experiment.json")))
    plan = c.load_json(c.local_file(root, "plan.json"))
    plan_contract.check_plan_contract(plan, allowed_observations=exp.get('allowed_observations'))
    c.require(not plan.get("unresolved_parameters") and not plan.get("draft_cases")
              and not any(plan_contract.pending_template(entry['definition']) for entry in plan['cases']),
              "resolve parameters and promote draft cases before execution")
    selected = {rid for entry in plan["cases"] for rid in entry["definition"].get("requirements", [])}
    for req in plan.get("requirements", []):
        if isinstance(req, dict) and req.get("id") in selected:
            c.require(all(k in exp["conditions"] and exp["conditions"][k] == v
                          for k, v in req.get("conditions", {}).items()),
                      f"{req['id']}: experiment conditions differ from design")
    checkpoint = c.load_json(c.local_file(root, "checkpoint.json"))
    c.require(all(op.get("state") == "confirmed" and c.is_text(op.get("receipt"))
                  for op in checkpoint["operations"]), "unconfirmed prior operation, review checkpoint")
    findings = c.load_json(root / "findings.json") if (root / "findings.json").is_file() else None

    existing_results = {}
    if (root / "results.json").is_file():
        c.verify_verification(root)
        prev = c.load_json(root / "results.json")
        for item in prev.get("cases", []):
            existing_results[item["case_id"]] = item

    plan_by_id = {entry["case_id"]: entry for entry in plan["cases"]}
    executed_this_call = 0

    for cid in list(checkpoint["pending_cases"]):
        if stop_after is not None and executed_this_call >= stop_after:
            break
        entry = plan_by_id[cid]
        res, ops = _execute_single_case(root, exp, entry, adapters, work_cwd, findings)
        existing_results[cid] = res
        checkpoint["completed_cases"].append(cid)
        checkpoint["pending_cases"].remove(cid)
        checkpoint["operations"].extend(ops)
        checkpoint["revision"] += 1
        executed_this_call += 1
        checkpoint["state"] = "paused" if checkpoint["pending_cases"] else "completed"
        c.save_json(root / "checkpoint.json", checkpoint, overwrite=True)
        if res["cleanup"]["status"] == "failed":
            break

    # Assemble full results array in plan order (unexecuted pending cases marked not_run)
    ordered_cases = []
    for entry in plan["cases"]:
        cid = entry["case_id"]
        if cid in existing_results:
            ordered_cases.append(existing_results[cid])
        else:
            ordered_cases.append(
                {
                    "case_id": cid,
                    "status": "not_run",
                    "reason": "paused before execution",
                    "evidence": [],
                    "cleanup": {"status": "not_needed"},
                }
            )

    verdict = c.aggregate_verdict(item["status"] for item in ordered_cases)
    results = {
        "version": c.SCHEMA_VERSION,
        "experiment_id": exp["experiment_id"],
        "profile_id": plan["profile_id"],
        "level": exp["level"],
        "verdict": verdict,
        "evidence": {
            "experiment.json": c.sha256_file(root / "experiment.json"),
            "plan.json": c.sha256_file(root / "plan.json"),
        },
        "cases": ordered_cases,
    }
    if (root / "findings.json").is_file():
        results["evidence"]["findings.json"] = c.sha256_file(root / "findings.json")

    c.save_json(root / "results.json", results, overwrite=True)
    return results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("--adapters", type=Path, required=True, help="JSON mapping adapter_name -> {command, setup?, cleanup?, timeout_s?}")
    parser.add_argument("--cwd", type=Path, default=None)
    parser.add_argument("--stop-after", type=int, default=None, help="pause cleanly after N cases")
    args = parser.parse_args(argv)
    try:
        adapters = c.load_json(args.adapters)
        res = run_experiment(args.experiment, adapters=adapters, cwd=args.cwd, stop_after=args.stop_after)
        print(res["verdict"])
        return 0 if res["verdict"] == "pass" else 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
