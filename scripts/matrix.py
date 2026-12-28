"""Multi-version regression matrix, strict condition isolation, flaky detection, and requirement coverage (v2)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

if __package__:
    from . import contract_v2 as c
else:
    import contract_v2 as c


def _build_id(exp: dict) -> str:
    b = exp["baseline"]
    return b.get("build") or b.get("firmware_commit") or b.get("git_head") or b.get("source_sha256", "unknown")[:12]


def _condition_key(level: str, conditions: dict) -> str:
    return json.dumps({"level": level, "conditions": conditions}, sort_keys=True, ensure_ascii=False)


def build_matrix(experiment_dirs: list[Path], *, requirements_spec: dict | None = None) -> dict:
    """Aggregate verified v2 experiments into condition-isolated comparison groups."""
    c.require(bool(experiment_dirs), "provide at least one experiment directory")
    grouped: dict[str, dict] = {}

    for directory in experiment_dirs:
        root = Path(directory).resolve(strict=True)
        # Always verify cryptographic integrity before trusting any result
        summary, _ = c.verify_experiment(root)
        exp = c.load_json(root / "experiment.json")
        res = c.load_json(root / "results.json")
        plan = c.load_json(root / "plan.json") if (root / "plan.json").is_file() else {}
        bindings = {entry["case_id"]: c.unique_strings(entry["definition"].get("requirements", []))
                    for entry in plan.get("cases", [])}

        key = _condition_key(exp["level"], exp["conditions"])
        grp = grouped.setdefault(
            key,
            {
                "level": exp["level"],
                "conditions": exp["conditions"],
                "experiments": [],
                "builds": {},
            },
        )
        build = _build_id(exp)
        grp["experiments"].append(
            {
                "experiment_id": exp["experiment_id"],
                "build": build,
                "verdict": summary["verdict"],
                "retest_of": exp.get("retest_of"),
            }
        )
        b_entry = grp["builds"].setdefault(build, {})
        for item in res.get("cases", []):
            cid = item["case_id"]
            b_entry.setdefault(cid, []).append(
                {
                    "experiment_id": exp["experiment_id"],
                    "status": item["status"],
                    "requirements": bindings.get(cid, set()),
                    "actual": item.get("actual"),
                    "reason": item.get("reason"),
                }
            )

    groups_out = []
    flaky_cases = []
    regressions = []
    group_verdicts = []
    req_latest_statuses: dict[str, list[str]] = {}

    for grp in grouped.values():
        build_order = list(grp["builds"].keys())
        all_cases = sorted({cid for bmap in grp["builds"].values() for cid in bmap})
        latest_build = build_order[-1]
        rows = []
        for cid in all_cases:
            per_build = {}
            for build in build_order:
                hist = grp["builds"][build].get(cid, [])
                statuses = [h["status"] for h in hist]
                if "pass" in statuses and "fail" in statuses:
                    flaky_cases.append(
                        {
                            "level": grp["level"],
                            "conditions": grp["conditions"],
                            "build": build,
                            "case_id": cid,
                            "statuses": statuses,
                        }
                    )
                per_build[build] = c.aggregate_verdict(statuses)
            # Only the current plan can establish a mapping. Never inherit a
            # requirement from a different version, level or condition.
            latest_runs = grp["builds"][latest_build].get(cid, [])
            for rid in set().union(*(h["requirements"] for h in latest_runs)):
                req_latest_statuses.setdefault(rid, []).append(per_build[latest_build])
            # Detect pass -> fail regression between earliest and latest observed build in same condition group
            if len(build_order) >= 2:
                first_b, last_b = build_order[0], build_order[-1]
                if per_build[first_b] == "pass" and per_build[last_b] == "fail":
                    regressions.append(
                        {
                            "level": grp["level"],
                            "conditions": grp["conditions"],
                            "case_id": cid,
                            "baseline_build": first_b,
                            "candidate_build": last_b,
                        }
                    )
            rows.append({"case_id": cid, "by_build": per_build})

        grp_verdict = c.aggregate_verdict(r["by_build"][latest_build] for r in rows)
        group_verdicts.append(grp_verdict)
        groups_out.append(
            {
                "level": grp["level"],
                "conditions": grp["conditions"],
                "builds": build_order,
                "experiments": grp["experiments"],
                "matrix": rows,
                "latest_verdict": grp_verdict,
            }
        )

    req_cov = {}
    if requirements_spec is not None:
        requirements = c.indexed(requirements_spec.get("requirements"), "id")
        c.require(bool(requirements), "empty requirements")
        all_reqs = list(requirements)
        passed = [r for r in all_reqs if req_latest_statuses.get(r) and c.aggregate_verdict(req_latest_statuses[r]) == "pass"]
        covered = [r for r in all_reqs if r in req_latest_statuses]
        uncovered = [r for r in all_reqs if r not in req_latest_statuses]
        req_cov = {
            "total": len(all_reqs),
            "covered": len(covered),
            "passed": len(passed),
            "uncovered_ids": uncovered,
            "coverage_pct": round(len(covered) / len(all_reqs) * 100.0, 2) if all_reqs else 100.0,
        }

    overall = c.aggregate_verdict(group_verdicts)
    if req_cov and req_cov["passed"] != req_cov["total"] and overall == "pass":
        overall = "inconclusive"
    if regressions and overall == "pass":
        overall = "fail"
    return {
        "version": c.SCHEMA_VERSION,
        "groups": groups_out,
        "flaky_cases": flaky_cases,
        "regressions": regressions,
        "requirement_coverage": req_cov,
        "verdict": overall,
    }


def render_markdown(matrix: dict) -> str:
    lines = [
        "# 多版本回归与覆盖矩阵",
        "",
        f"所给实验的趋势结论为 **{matrix['verdict']}**。按输入顺序比较各组构建。发布前另用 release.py 核对必测范围。",
        "",
    ]
    if matrix.get("requirement_coverage"):
        rc = matrix["requirement_coverage"]
        lines.append(
            f"需求覆盖率：{rc['covered']}/{rc['total']}（{rc['coverage_pct']}%），通过 {rc['passed']} 项"
            + (f"，未覆盖：{', '.join(rc['uncovered_ids'])}" if rc["uncovered_ids"] else "。")
        )
        lines.append("")

    for idx, grp in enumerate(matrix["groups"], 1):
        conds = "、".join(f"{k}={v}" for k, v in sorted(grp["conditions"].items())) or "默认工况"
        lines += [
            f"## 分组 {idx}：{grp['level']} · {conds}（最新构建结论：{grp['latest_verdict']}）",
            "",
            "| 用例 | " + " | ".join(grp["builds"]) + " |",
            "| :--- | " + " | ".join([":---"] * len(grp["builds"])) + " |",
        ]
        for row in grp["matrix"]:
            vals = [row["by_build"].get(b, "not_run") for b in grp["builds"]]
            lines.append(f"| `{row['case_id']}` | " + " | ".join(vals) + " |")
        lines.append("")

    if matrix["regressions"]:
        lines += ["## 退化项", ""]
        for reg in matrix["regressions"]:
            lines.append(
                f"- `{reg['case_id']}` 在 `{reg['baseline_build']}` → `{reg['candidate_build']}` 发生退化（`pass` → `fail`）。"
            )
        lines.append("")
    if matrix["flaky_cases"]:
        lines += ["## 波动（Flaky）用例", ""]
        for fl in matrix["flaky_cases"]:
            lines.append(f"- `{fl['case_id']}`（构建 `{fl['build']}`）：历史状态 {fl['statuses']}。")
        lines.append("")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiments", nargs="+", type=Path)
    parser.add_argument("--requirements", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--md", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        req_spec = c.load_json(args.requirements) if args.requirements else None
        mat = build_matrix(args.experiments, requirements_spec=req_spec)
        if args.out:
            c.save_json(args.out, mat, overwrite=True)
        if args.md:
            args.md.parent.mkdir(parents=True, exist_ok=True)
            args.md.write_text(render_markdown(mat), encoding="utf-8", newline="\n")
        print(json.dumps(mat, ensure_ascii=False, indent=2))
        return 0 if mat["verdict"] == "pass" else 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
