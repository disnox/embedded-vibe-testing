"""Validate, maintain, match, and plan a v2 declarative embedded test library."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

if __package__:
    from . import contract_v2 as c, plan_contract
else:
    import contract_v2 as c
    import plan_contract

BUILTIN_LIBRARY = Path(__file__).resolve().parents[1] / "assets" / "test-library.json"
ID_RE = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")


def _check_list(value, path: str, *, nonempty: bool = False, ids: bool = False) -> None:
    c.require(isinstance(value, list) and (not nonempty or bool(value)), f"{path} must be a {'non-empty ' if nonempty else ''}list")
    for item in value:
        c.require(
            isinstance(item, str) and bool(item.strip()) and (not ids or bool(ID_RE.fullmatch(item))),
            f"{path} has an invalid {'ID' if ids else 'text entry'}: {item!r}",
        )
    if ids:
        c.require(len(set(value)) == len(value), f"{path} contains duplicate IDs")


def validate_data(data: dict) -> dict:
    c.require(isinstance(data, dict), "library must be an object")
    c.require(type(data.get("version")) is int and data["version"] == c.SCHEMA_VERSION, "library requires version 2")
    for group in ("profiles", "cases", "suites"):
        c.require(isinstance(data.get(group), dict), f"library.{group} must be an object")
        for item_id, item in data[group].items():
            label = f"{group}.{item_id}"
            c.require(bool(ID_RE.fullmatch(item_id)), f"invalid ID {label}")
            c.require(isinstance(item, dict) and c.is_text(item.get("title")), f"{label}.title must be non-empty text")
            if group in ("profiles", "cases"):
                c.require(item.get("level") in c.LEVELS, f"{label}.level must be one of {', '.join(c.LEVELS)}")
            if group == "profiles":
                _check_list(item.get("capabilities"), f"{label}.capabilities", ids=True)
            elif group == "cases":
                _check_list(item.get("requires"), f"{label}.requires", ids=True)
                _check_list(item.get("observations"), f"{label}.observations", nonempty=True)
                for field in ("preconditions", "steps", "expected", "evidence", "cleanup"):
                    _check_list(item.get(field), f"{label}.{field}", nonempty=field in ("steps", "expected", "evidence"))
                if "requirements" in item:
                    c.unique_strings(item["requirements"], f"{label}.requirements")
                if "pending_bindings" in item:
                    c.unique_strings(item["pending_bindings"], f"{label}.pending_bindings")
                if "log_observations" in item:
                    c.require(c.unique_strings(item["log_observations"], label) <= set(item["observations"]),
                              f"{label}: undeclared log observations")
                if "artifacts" in item:
                    for artifact in c.indexed(item["artifacts"], "path").values():
                        c.require(c.unique_strings(artifact.get("observations", []), label) <= set(item["observations"]),
                                  f"{label}: undeclared artifact observations")
                if "window_s" in item:
                    c.check_window(item["window_s"])
                if "clock" in item:
                    c.require(c.is_text(item["clock"]), f"{label}.clock must be non-empty text")
            else:
                profile_id = item.get("profile")
                c.require(isinstance(profile_id, str) and profile_id in data["profiles"],
                          f"{label} references unknown profile {profile_id!r}")
                _check_list(item.get("cases"), f"{label}.cases", nonempty=True, ids=True)
                unknown = [cid for cid in item["cases"] if cid not in data["cases"]]
                c.require(not unknown, f"{label} references unknown cases: {', '.join(unknown)}")
    return data


def load_library(path: Path) -> dict:
    return validate_data(c.load_json(path))


def save_library(path: Path, data: dict) -> None:
    validate_data(data)
    c.save_json(path, data, overwrite=True)


def match_profiles(data: dict, level: str, available_capabilities: set[str]) -> list[dict]:
    """Rank profiles matching level by capability coverage against available environment capabilities."""
    c.require(level in c.LEVELS, f"invalid level {level!r}")
    ranked = []
    for pid, prof in data["profiles"].items():
        if prof["level"] != level:
            continue
        prof_caps = set(prof["capabilities"])
        missing = sorted(prof_caps - available_capabilities)
        matched = sorted(prof_caps & available_capabilities)
        ranked.append(
            {
                "profile_id": pid,
                "title": prof["title"],
                "level": level,
                "compatible": not missing,
                "matched_capabilities": matched,
                "missing_capabilities": missing,
            }
        )
    ranked.sort(key=lambda item: (not item["compatible"], len(item["missing_capabilities"]), -len(item["matched_capabilities"]), item["profile_id"]))
    return ranked


def plan(data: dict, suite_id: str | None = None, *, profile_id: str | None = None, case_ids: list[str] | None = None) -> dict:
    if suite_id is not None:
        c.require(suite_id in data["suites"], f"unknown suite {suite_id!r}")
        suite = data["suites"][suite_id]
        profile_id, case_ids = suite["profile"], suite["cases"]
    else:
        _check_list(case_ids, "selected cases", nonempty=True, ids=True)
    c.require(profile_id in data["profiles"], f"unknown profile {profile_id!r}")
    profile = data["profiles"][profile_id]
    entries = []
    for cid in case_ids:
        c.require(cid in data["cases"], f"unknown case {cid!r}")
        case = data["cases"][cid]
        missing = sorted(set(case["requires"]) - set(profile["capabilities"]))
        level_matches = case["level"] == profile["level"]
        entries.append(
            {
                "case_id": cid,
                "definition": case,
                "missing_capabilities": missing,
                "level_matches": level_matches,
                "status": "eligible" if level_matches and not missing else "blocked",
            }
        )
    result = {
        "version": c.SCHEMA_VERSION,
        "suite_id": suite_id,
        "profile_id": profile_id,
        "profile": profile,
        "cases": entries,
    }
    drafts = [entry['case_id'] for entry in entries if plan_contract.pending_template(entry['definition'])]
    if drafts:
        result['draft_cases'] = drafts
    plan_contract.check_plan_contract(result)
    return result


def plan_split_layers(
    data: dict,
    case_ids: list[str],
    *,
    profiles_by_level: dict[str, str] | None = None,
    available_capabilities: set[str] | None = None,
) -> dict[str, dict]:
    """Automatically split a multi-layer case selection into one valid v2 plan per test level."""
    _check_list(case_ids, "selected cases", nonempty=True, ids=True)
    grouped: dict[str, list[str]] = {}
    for cid in case_ids:
        c.require(cid in data["cases"], f"unknown case {cid!r}")
        lvl = data["cases"][cid]["level"]
        grouped.setdefault(lvl, []).append(cid)

    plans: dict[str, dict] = {}
    for lvl, cids in grouped.items():
        pid = (profiles_by_level or {}).get(lvl)
        if pid is None:
            needed = set().union(*(data["cases"][cid]["requires"] for cid in cids))
            if available_capabilities is not None:
                candidates = match_profiles(data, lvl, available_capabilities)
                if candidates:
                    pid = min(candidates, key=lambda x: (len(needed - set(x["matched_capabilities"])),
                                                         len(x["missing_capabilities"]), x["profile_id"]))["profile_id"]
            else:
                # Pick profile at this level that satisfies the most required capabilities
                level_profs = [
                    (len(needed - set(p["capabilities"])), -len(p["capabilities"]), k)
                    for k, p in data["profiles"].items()
                    if p["level"] == lvl
                ]
                c.require(bool(level_profs), f"no profile defined for level {lvl!r}")
                level_profs.sort()
                pid = level_profs[0][2]
        c.require(pid is not None, f"no profile available for level {lvl!r}")
        plans[lvl] = plan(data, profile_id=pid, case_ids=cids)
        if available_capabilities is not None:
            pl = plans[lvl]
            caps = set(pl["profile"]["capabilities"]) & available_capabilities
            pl["profile"] = dict(pl["profile"], capabilities=sorted(caps))
            for entry in pl["cases"]:
                missing = sorted(set(entry["definition"]["requires"]) - caps)
                entry.update(missing_capabilities=missing, status="blocked" if missing else "eligible")
    return plans


def add_case(data: dict, case_id: str, case_def: dict, *, suites: list[str] | None = None, replace: bool = False) -> dict:
    c.require(bool(ID_RE.fullmatch(case_id)), f"invalid case_id {case_id!r}")
    if not replace:
        c.require(case_id not in data["cases"], f"case {case_id!r} already exists")
    updated = json.loads(json.dumps(data))
    updated["cases"][case_id] = case_def
    for sid in suites or []:
        c.require(sid in updated["suites"], f"unknown suite {sid!r}")
        if case_id not in updated["suites"][sid]["cases"]:
            updated["suites"][sid]["cases"].append(case_id)
    return validate_data(updated)


def remove_case(data: dict, case_id: str, *, cascade: bool = False) -> dict:
    c.require(case_id in data["cases"], f"unknown case {case_id!r}")
    refs = [sid for sid, s in data["suites"].items() if case_id in s["cases"]]
    if refs and not cascade:
        raise ValueError(f"case {case_id!r} is still referenced by suites: {', '.join(refs)} (pass cascade=True)")
    updated = json.loads(json.dumps(data))
    del updated["cases"][case_id]
    for sid in refs:
        remaining = [cid for cid in updated["suites"][sid]["cases"] if cid != case_id]
        c.require(bool(remaining), f"removing {case_id!r} would leave suite {sid!r} empty")
        updated["suites"][sid]["cases"] = remaining
    return validate_data(updated)


def promote_criterion(
    data: dict,
    *,
    case_id: str,
    title: str,
    level: str,
    requires: list[str],
    observations: list[str],
    criterion: dict,
    suite_id: str | None = None,
) -> dict:
    """Promote a verified regression/verification criterion into a permanent reusable library case."""
    c.require(isinstance(criterion, dict) and c.is_text(criterion.get("id")), "criterion must have non-empty id")
    case_def = {
        "title": title,
        "level": level,
        "requires": list(requires),
        "observations": list(observations),
        "criteria": [criterion],
        "preconditions": ["已核对本轮工况、基线构建身份与观测通道配置。"],
        "steps": [f"执行受控采集与分析，按判据 {criterion['id']} 核验实测结果。"],
        "expected": [f"判据 {criterion['id']} 满足预设阈值与覆盖门禁。"],
        "evidence": ["原始记录、分析结果 JSON 及覆盖核验文件。"],
        "cleanup": ["结束采集并恢复设备默认状态。"],
    }
    return add_case(data, case_id, case_def, suites=[suite_id] if suite_id else None)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("validate", "list", "plan", "split-plan", "match-profile", "add-case", "remove-case"):
        cmd = commands.add_parser(action)
        cmd.add_argument("library", nargs="?", type=Path, default=BUILTIN_LIBRARY)

    plan_cmd = commands.choices["plan"]
    sel = plan_cmd.add_mutually_exclusive_group(required=True)
    sel.add_argument("--suite")
    sel.add_argument("--case", dest="case_ids", action="append")
    plan_cmd.add_argument("--profile")
    plan_cmd.add_argument("--out", type=Path)

    split_cmd = commands.choices["split-plan"]
    split_cmd.add_argument("--case", dest="case_ids", action="append", required=True)
    split_cmd.add_argument("--capabilities", help="comma-separated available capabilities")
    split_cmd.add_argument("--out-dir", type=Path)

    match_cmd = commands.choices["match-profile"]
    match_cmd.add_argument("--level", choices=c.LEVELS, required=True)
    match_cmd.add_argument("--capabilities", required=True, help="comma-separated available capabilities")

    add_cmd = commands.choices["add-case"]
    add_cmd.add_argument("--id", required=True)
    add_cmd.add_argument("--spec", type=Path, required=True)
    add_cmd.add_argument("--suite", action="append")
    add_cmd.add_argument("--replace", action="store_true")

    rm_cmd = commands.choices["remove-case"]
    rm_cmd.add_argument("--id", required=True)
    rm_cmd.add_argument("--cascade", action="store_true")

    args = parser.parse_args(argv)
    if args.action == "plan":
        if args.case_ids and args.profile is None:
            plan_cmd.error("--case requires --profile")
        if args.suite is not None and args.profile is not None:
            plan_cmd.error("--suite uses the profile defined in the library")

    exit_code = 0
    try:
        data = load_library(args.library)
        if args.action == "validate":
            result = {k: len(data[k]) for k in ("profiles", "cases", "suites")}
        elif args.action == "list":
            result = {
                k: [{"id": item_id, "title": item["title"]} for item_id, item in data[k].items()]
                for k in ("profiles", "cases", "suites")
            }
        elif args.action == "plan":
            result = plan(data, args.suite, profile_id=args.profile, case_ids=args.case_ids)
            if args.out:
                c.save_json(args.out, result, overwrite=True)
            exit_code = int(bool(result.get('draft_cases')) or any(case["status"] == "blocked" for case in result["cases"]))
        elif args.action == "split-plan":
            avail = {x.strip() for x in args.capabilities.split(",") if x.strip()} if args.capabilities is not None else None
            result = plan_split_layers(data, args.case_ids, available_capabilities=avail)
            if args.out_dir:
                args.out_dir.mkdir(parents=True, exist_ok=True)
                for lvl, pl in result.items():
                    c.save_json(args.out_dir / f"plan-{lvl}.json", pl, overwrite=True)
            exit_code = int(any(pl.get('draft_cases') or any(cs["status"] == "blocked" for cs in pl['cases'])
                                for pl in result.values()))
        elif args.action == "match-profile":
            avail = {x.strip() for x in args.capabilities.split(",") if x.strip()}
            result = match_profiles(data, args.level, avail)
            exit_code = 0 if any(r["compatible"] for r in result) else 1
        elif args.action == "add-case":
            updated = add_case(data, args.id, c.load_json(args.spec), suites=args.suite, replace=args.replace)
            save_library(args.library, updated)
            result = {"added": args.id, "cases": len(updated["cases"])}
        else:
            updated = remove_case(data, args.id, cascade=args.cascade)
            save_library(args.library, updated)
            result = {"removed": args.id, "cases": len(updated["cases"])}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
