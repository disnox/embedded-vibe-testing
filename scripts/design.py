"""Design a v2 test plan from structured requirements with reuse matching, draft generation, and fail-closed open parameters."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

if __package__:
    from . import contract_v2 as c, test_library as lib
else:
    import contract_v2 as c
    import test_library as lib


_PLACEHOLDER = re.compile(r"^(?:TBD|TODO|N/A|待定|待确认|待补充|<.*>|\?+)$", re.I)


def _slug(value: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    if not s or not s[0].isalpha():
        s = "req-" + (s or "case")
    return s


def _is_unresolved(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip() or bool(_PLACEHOLDER.match(value.strip()))
    return False


def _validate_requirement_criteria(req: dict) -> list[dict]:
    """Identify missing thresholds, units, or conditions so AI never invents acceptance bounds."""
    unresolved = []
    rid = req["id"]
    c.require(isinstance(req.get("conditions", {}), dict), f"{rid}: conditions must be an object")
    if not req.get("conditions") or any(_is_unresolved(v) for v in req["conditions"].values()):
        unresolved.append({"requirement_id": rid, "field": "conditions", "reason": "缺少运行工况（如速率、负载、温度或供电）"})
    criteria = req.get("criteria")
    if not isinstance(criteria, list) or not criteria:
        unresolved.append({"requirement_id": rid, "field": "criteria", "reason": "缺少可量化的通过判据"})
        return unresolved
    for idx, crit in enumerate(criteria):
        cid = crit.get("id", f"criterion-{idx}")
        kind = crit.get("kind", "field")
        if kind in ("field", "metric"):
            bounds = [crit[k] for k in ("min", "max", "eq", "neq", "in") if k in crit]
            if not bounds or any(_is_unresolved(value) for value in bounds):
                unresolved.append({"requirement_id": rid, "field": f"criteria.{cid}.threshold", "reason": "缺少明确上下限或目标值"})
            if kind == "metric" and _is_unresolved(crit.get("unit")):
                unresolved.append({"requirement_id": rid, "field": f"criteria.{cid}.unit", "reason": "缺少物理单位"})
            if kind == "field" and "unit" in crit and _is_unresolved(crit.get("unit")):
                unresolved.append({"requirement_id": rid, "field": f"criteria.{cid}.unit", "reason": "判据单位未定"})
    return unresolved


def _find_reusable_cases(library: dict, req: dict) -> list[str]:
    rid = req["id"]
    req_levels = set(req.get("levels") or [req.get("level", "host")])
    req_obs = set(req.get("observations", []))
    matched = []
    for cid, case in library["cases"].items():
        if case["level"] not in req_levels:
            continue
        case_reqs = set(case.get("requirements", []))
        case_obs = set(case.get("observations", []))
        if rid in case_reqs and req_obs <= case_obs:
            matched.append(cid)
    return sorted(matched)


def _draft_case(req: dict, level: str, *, variant: str = "nominal") -> tuple[str, dict]:
    base_slug = _slug(req["id"])
    case_id = f"{base_slug}-{level}" if variant == "nominal" else f"{base_slug}-{level}-{variant}"
    default_req = {
        "host": ["run-host-tests"],
        "simulation": ["run-simulation"],
        "board": ["read-telemetry"],
    }[level]
    requires = list(req.get("requires", default_req))
    observations = list(req.get("observations") or [f"{base_slug}-observation"])
    cond_text = "、".join(f"{k}={v}" for k, v in req.get("conditions", {}).items()) or "待确认工况"

    if variant == "nominal":
        title = f"{req['title']}（{level} 正常验证）"
        steps = [f"在工况 {cond_text} 下执行 {req['title']} 并采集所需观测数据。"]
        expected = [f"满足需求 {req['id']} 的全部定量判据与覆盖要求。"]
    else:
        title = f"{req['title']}（{level} 异常与采集缺口反例）"
        steps = [f"注入异常或采集断流反例，验证判定器能够区分真实故障与证据不足并按策略清理现场。"]
        expected = [f"异常反例准确判为 fail 或 inconclusive，且不会误报 pass。"]

    defn = {
        "title": title,
        "level": level,
        "requires": requires,
        "requirements": [req["id"]],
        "observations": observations,
        "criteria": list(req.get("criteria", [])),
        "preconditions": [f"已锁定基线构建身份与工况：{cond_text}。"],
        "steps": steps,
        "expected": expected,
        "evidence": ["原始观测数据、分析摘要 JSON 与覆盖核验结果。"],
        "cleanup": ["释放采集与测试资源，恢复初始状态。"],
    }
    if "clock" in req:
        defn["clock"] = req["clock"]
    if any(rule.get('kind') == 'temporal' for rule in defn['criteria']):
        defn['pending_bindings'] = ['确认逐拍字段、时钟和本用例的轨迹路径，绑定观测与执行入口']
    if "window_s" in req:
        defn["window_s"] = req["window_s"]
    return case_id, defn


def design_from_requirements(
    spec: dict,
    library: dict,
    *,
    available_capabilities: set[str] | None = None,
    include_fault_cases: bool = True,
) -> dict:
    """Map requirements to reusable library cases, draft missing cases, flag unresolved params, and build per-layer plans."""
    reqs = spec.get("requirements")
    c.require(isinstance(reqs, list) and bool(reqs), "requirements must be a non-empty array")

    working_lib = json.loads(json.dumps(library))
    unresolved: list[dict] = []
    traceability: list[dict] = []
    draft_cases: dict[str, dict] = {}
    selected_case_ids: list[str] = []
    seen_req_ids = set()

    for req in reqs:
        c.require(isinstance(req, dict) and c.is_text(req.get("id")) and c.is_text(req.get("title")),
                  "each requirement requires non-empty id and title")
        rid = req["id"]
        c.require(rid not in seen_req_ids, f"duplicate requirement id {rid!r}")
        seen_req_ids.add(rid)

        levels = req.get("levels") or ([req["level"]] if "level" in req else ["host"])
        for lvl in levels:
            c.require(lvl in c.LEVELS, f"{rid}: invalid level {lvl!r}")

        req_unresolved = _validate_requirement_criteria(req)
        unresolved.extend(req_unresolved)

        reused = _find_reusable_cases(library, req)
        reused_levels = {library["cases"][cid]["level"] for cid in reused}
        created_for_req = []

        for lvl in levels:
            if lvl not in reused_levels:
                cid, defn = _draft_case(req, lvl, variant="nominal")
                c.require(cid not in working_lib["cases"], f"{rid}: draft ID collision {cid}")
                working_lib["cases"][cid] = defn
                draft_cases[cid] = defn
                created_for_req.append(cid)
            if include_fault_cases and req.get("fault_check", False):
                fcid, fdefn = _draft_case(req, lvl, variant="fault")
                if fcid in working_lib["cases"]:
                    c.require(fcid in reused, f"{rid}: draft ID collision {fcid}")
                else:
                    working_lib["cases"][fcid] = fdefn
                    draft_cases[fcid] = fdefn
                    created_for_req.append(fcid)

        all_for_req = list(dict.fromkeys(reused + created_for_req))
        for cid in reused:
            case = library["cases"][cid]
            if any(rule not in case.get("criteria", []) for rule in req.get("criteria", [])) or any(
                k in req and req[k] != case.get(k) for k in ("clock", "window_s")
            ):
                issue = {"requirement_id": rid, "field": cid, "reason": "复用前需核对并补齐判据、时钟或窗口"}
                unresolved.append(issue)
                req_unresolved.append(issue)
        for cid in all_for_req:
            if cid not in selected_case_ids:
                selected_case_ids.append(cid)
        traceability.append(
            {
                "requirement_id": rid,
                "title": req["title"],
                "reused_cases": reused,
                "draft_cases": created_for_req,
                "unresolved_count": len(req_unresolved),
            }
        )

    lib.validate_data(working_lib)
    plans_by_layer = lib.plan_split_layers(
        working_lib,
        selected_case_ids,
        available_capabilities=available_capabilities,
    )
    for pl in plans_by_layer.values():
        pl["requirements"] = reqs
        pl["unresolved_parameters"] = unresolved
        pending = set(pl.get('draft_cases', [])) | draft_cases.keys()
        pl["draft_cases"] = [cs["case_id"] for cs in pl["cases"] if cs["case_id"] in pending]

    ready = not unresolved and not any(pl['draft_cases'] for pl in plans_by_layer.values()) and all(
        cs["status"] == "eligible" and c.is_text(cs["definition"].get("adapter"))
        for pl in plans_by_layer.values() for cs in pl["cases"]
    )
    return {
        "version": c.SCHEMA_VERSION,
        "ready_to_execute": ready,
        "unresolved_parameters": unresolved,
        "traceability": traceability,
        "reused_cases": sorted(set(selected_case_ids) - set(draft_cases)),
        "draft_cases": draft_cases,
        "plans_by_layer": plans_by_layer,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("requirements", type=Path)
    parser.add_argument("--library", type=Path, default=lib.BUILTIN_LIBRARY)
    parser.add_argument("--capabilities", help="comma-separated available environment capabilities")
    parser.add_argument("--out", type=Path, help="save design summary JSON")
    parser.add_argument("--out-plans", type=Path, help="optional directory to write per-layer plan-<level>.json")
    args = parser.parse_args(argv)
    try:
        spec = c.load_json(args.requirements)
        library = lib.load_library(args.library)
        avail = {x.strip() for x in args.capabilities.split(",") if x.strip()} if args.capabilities is not None else None
        result = design_from_requirements(spec, library, available_capabilities=avail)
        if args.out:
            c.save_json(args.out, result, overwrite=True)
        if args.out_plans:
            out_dir = args.out_plans
            out_dir.mkdir(parents=True, exist_ok=True)
            for lvl, pl in result["plans_by_layer"].items():
                c.save_json(out_dir / f"plan-{lvl}.json", pl, overwrite=True)
        sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ready_to_execute"] else 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
