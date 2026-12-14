"""Evaluate v2 regression experiments, consume Debug findings, and emit unified v2 results.json."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

if __package__:
    from . import contract_v2 as c, evaluate as ev
else:
    import contract_v2 as c
    import evaluate as ev


def assess(pair: dict, rule: dict) -> dict:
    return ev.assess_metric(pair, rule)


def aggregate(statuses) -> str:
    return c.aggregate_verdict(statuses)


def regress(root: Path) -> dict:
    root = Path(root).resolve(strict=True)
    spec, evidence = c.verify_regression(root, through="debug")
    criteria = spec["criteria"]
    c.require(0 < len(criteria) == len({r["id"] for r in criteria}), "empty or duplicate criteria")
    comparison = c.load_json(root / "analysis/comparisons.json")
    findings = c.load_json(root / "findings.json")
    advice = ev.extract_recapture_advice(findings)

    runs = []
    cases = []
    comp_sha = evidence["analysis/comparisons.json"]
    for i, pair in enumerate(comparison["results"], 1):
        results = [assess(pair, r) for r in criteria]
        run_verdict = aggregate(r["status"] for r in results)
        build = spec["comparison"]["runs"][i]["build"]
        runs.append(dict(run=i, build=build, criteria=results, verdict=run_verdict))
        for item in results:
            case_id = f"run-{i}-{item['id']}"
            case_entry = {
                "case_id": case_id,
                "status": item["status"],
                "criteria": [item],
                "evidence": [
                    {
                        "path": "analysis/comparisons.json",
                        "sha256": comp_sha,
                        "observations": [f"regression.{item['id']}"],
                    }
                ],
            }
            if item["status"] in ("pass", "fail"):
                case_entry["actual"] = f"{item['id']}={item['value']} {item['criterion']['unit']}"
            if item["status"] != "pass":
                case_entry["reason"] = item.get("reason") or f"{item['id']} exceeded threshold"
                if advice:
                    case_entry["recapture_advice"] = advice
            cases.append(case_entry)

    verdict = aggregate(r["verdict"] for r in runs)
    return {
        "version": c.SCHEMA_VERSION,
        "experiment_id": spec["experiment_id"],
        "profile_id": "regression",
        "level": spec["level"],
        "verdict": verdict,
        "evidence": evidence,
        "runs": runs,
        "cases": cases,
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("experiment", type=Path)
    a = cli.parse_args()
    try:
        verdict = regress(a.experiment)
        c.save_json(a.experiment / "results.json", verdict)
        print(verdict["verdict"])
        sys.exit(0 if verdict["verdict"] == "pass" else 1)
    except (OSError, KeyError, ValueError, TypeError) as exc:
        cli.error(str(exc))
