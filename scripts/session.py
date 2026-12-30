"""Unattended checkpoint resume guard and anomaly retest chain manager (v2)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

if __package__:
    from . import contract_v2 as c, runner
else:
    import contract_v2 as c
    import runner


def resume_experiment(
    root: Path,
    *,
    baseline: str,
    owner: str,
    revision: int,
    adapters: dict,
    cwd: Path | None = None,
) -> tuple[dict, int]:
    """Check checkpoint safety invariants before resuming pending cases. Refuses on drift or unknown operations."""
    root = Path(root).resolve(strict=True)
    checkpoint = c.load_json(c.local_file(root, "checkpoint.json"))
    guard, code = c.check_resume(checkpoint, baseline, owner, revision)
    if code != 0:
        return {"resumed": False, "guard": guard}, 1
    results = runner.run_experiment(root, adapters=adapters, cwd=cwd, resume_identity=(baseline, owner, revision))
    return {"resumed": True, "guard": guard, "verdict": results["verdict"], "results": results}, int(
        results["verdict"] != "pass"
    )


def create_retest(
    original_dir: Path,
    out_dir: Path,
    *,
    reason: str | None = None,
    include_fail: bool = False,
    new_baseline: dict | None = None,
    retest_budget: int | None = None,
) -> Path:
    """Create a linked v2 retest experiment preserving original failure/inconclusive evidence."""
    orig = Path(original_dir).resolve(strict=True)
    exp = c.check_experiment_meta(c.load_json(c.local_file(orig, "experiment.json")))
    plan = c.load_json(c.local_file(orig, "plan.json"))
    results = c.load_json(c.local_file(orig, "results.json"))
    checkpoint = c.load_json(c.local_file(orig, 'checkpoint.json')) if (orig / 'checkpoint.json').is_file() else {}

    c.require(exp['level'] == plan['profile']['level'] == results['level'], 'retest level mismatch')
    if exp['level'] == 'board':
        c.require(not (orig / '.runner.lock').exists(), 'board experiment busy or interrupted')
        c.verify_verification(orig)
        runner.check_board_checkpoint(exp, plan, checkpoint, results)
        c.require(checkpoint['state'] == 'completed' and not checkpoint['pending_cases'],
                  'finish or reconcile the board experiment before retest')
        c.require(new_baseline is None or new_baseline.get('board_id') == exp['baseline']['board_id'],
                  'new board requires a separate experiment')
        previous_budget, previous_used = checkpoint['retest_budget'], checkpoint['retest_used']
        c.require(type(previous_used) is int and previous_used == exp.get('retest_attempt', 0) and
                  type(previous_budget) is int and previous_budget >= 0, 'invalid board retest budget')
        c.require(retest_budget is None or (type(retest_budget) is int and 0 <= retest_budget <= previous_budget),
                  'cannot expand board retest budget')

    budget = retest_budget if retest_budget is not None else int(checkpoint.get("retest_budget", 2))
    used = int(checkpoint.get("retest_used", exp.get("retest_attempt", 0)))
    c.require(used < budget, f"retest budget exhausted ({used}/{budget})")

    target_statuses = {"inconclusive", "blocked"}
    if include_fail:
        target_statuses.add("fail")
    to_retry = [item["case_id"] for item in results["cases"] if item["status"] in target_statuses]
    c.require(bool(to_retry), f"no cases eligible for retest (statuses={sorted(target_statuses)})")

    retry_plan = dict(plan)
    retry_plan["cases"] = [entry for entry in plan["cases"] if entry["case_id"] in to_retry]

    attempt = int(exp.get("retest_attempt", 0)) + 1
    orig_id = exp.get("retest_of") or exp["experiment_id"]
    new_id = f"{orig_id}-R{attempt}"
    auto_reason = reason or "; ".join(
        f"{item['case_id']}({item['status']}): {item.get('reason', '')}"
        for item in results["cases"]
        if item["case_id"] in to_retry
    )

    return runner.init_experiment(
        out_dir,
        experiment_id=new_id,
        plan=retry_plan,
        baseline=new_baseline or exp["baseline"],
        conditions=exp["conditions"],
        remaining_validation=exp["remaining_validation"],
        owner=checkpoint.get("owner", "engineer"),
        allowed_observations=exp.get("allowed_observations"),
        retest_of=exp["experiment_id"],
        retest_reason=auto_reason,
        retest_attempt=attempt,
        retest_budget=budget,
    )


def summarize_chain(experiment_dirs: list[Path]) -> dict:
    """Aggregate an original experiment and its linked retests without ever hiding initial failures."""
    c.require(bool(experiment_dirs), "provide at least one experiment directory")
    rounds = []
    by_case: dict[str, list[dict]] = {}
    for idx, directory in enumerate(experiment_dirs):
        root = Path(directory).resolve(strict=True)
        summary, _ = c.verify_experiment(root)
        exp = c.load_json(root / "experiment.json")
        res = c.load_json(root / "results.json")
        if idx > 0:
            c.require(
                exp.get("retest_of") in {r["experiment_id"] for r in rounds},
                f"{exp['experiment_id']}: retest_of={exp.get('retest_of')!r} does not link to prior round",
            )
        rounds.append(
            {
                "experiment_id": exp["experiment_id"],
                "retest_of": exp.get("retest_of"),
                "retest_reason": exp.get("retest_reason"),
                "retest_attempt": exp.get("retest_attempt", 0),
                "level": exp["level"],
                "verdict": summary["verdict"],
                "results_sha256": c.sha256_file(root / "results.json"),
            }
        )
        for item in res["cases"]:
            by_case.setdefault(item["case_id"], []).append(
                {
                    "experiment_id": exp["experiment_id"],
                    "attempt": exp.get("retest_attempt", 0),
                    "status": item["status"],
                    "reason": item.get("reason"),
                    "actual": item.get("actual"),
                }
            )

    case_history = []
    for cid, hist in by_case.items():
        first_status = hist[0]["status"]
        latest_status = hist[-1]["status"]
        case_history.append(
            {
                "case_id": cid,
                "first_status": first_status,
                "latest_status": latest_status,
                "had_initial_failure": first_status in ("fail", "inconclusive"),
                "recovered_on_retest": first_status != "pass" and latest_status == "pass",
                "history": hist,
            }
        )

    final_verdict = c.aggregate_verdict(item["latest_status"] for item in case_history)
    return {
        "version": c.SCHEMA_VERSION,
        "origin_experiment_id": rounds[0]["experiment_id"],
        "rounds": rounds,
        "cases": case_history,
        "first_round_verdict": rounds[0]["verdict"],
        "final_verdict": final_verdict,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)

    res = sub.add_parser("resume")
    res.add_argument("experiment", type=Path)
    res.add_argument("--baseline", required=True)
    res.add_argument("--owner", required=True)
    res.add_argument("--revision", type=int, required=True)
    res.add_argument("--adapters", type=Path, required=True)
    res.add_argument("--cwd", type=Path, default=None)

    ret = sub.add_parser("retest")
    ret.add_argument("original", type=Path)
    ret.add_argument("--out", type=Path, required=True)
    ret.add_argument("--reason", default=None)
    ret.add_argument("--include-fail", action="store_true")
    ret.add_argument("--budget", type=int, default=None)

    ch = sub.add_parser("chain")
    ch.add_argument("experiments", nargs="+", type=Path)
    ch.add_argument("--out", type=Path, default=None)

    args = parser.parse_args(argv)
    try:
        if args.action == "resume":
            out, code = resume_experiment(
                args.experiment,
                baseline=args.baseline,
                owner=args.owner,
                revision=args.revision,
                adapters=c.load_json(args.adapters),
                cwd=args.cwd,
            )
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return code
        if args.action == "retest":
            path = create_retest(
                args.original,
                args.out,
                reason=args.reason,
                include_fail=args.include_fail,
                retest_budget=args.budget,
            )
            print(str(path))
            return 0
        summary = summarize_chain(args.experiments)
        if args.out:
            c.save_json(args.out, summary, overwrite=True)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0 if summary["final_verdict"] == "pass" else 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
