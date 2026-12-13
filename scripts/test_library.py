"""Validate and preview a declarative embedded test library."""

import argparse
import json
from pathlib import Path
import re
import sys

if __package__:
    from .plan_contract import check_interop
else:
    from plan_contract import check_interop


BUILTIN_LIBRARY = Path(__file__).resolve().parents[1] / "assets" / "test-library.json"
LEVELS = ("host", "simulation", "board")
ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def check_object(value, path, fields=()):
    if not isinstance(value, dict):
        raise ValueError(f"{path} must be an object")
    missing = [field for field in fields if field not in value]
    if missing:
        raise ValueError(f"{path} is missing {', '.join(missing)}")


def check_list(value, path, *, nonempty=False, ids=False):
    if not isinstance(value, list) or (nonempty and not value):
        raise ValueError(f"{path} must be a {'non-empty ' if nonempty else ''}list")
    for item in value:
        if not isinstance(item, str) or not item.strip() or (ids and not ID.fullmatch(item)):
            raise ValueError(f"{path} has an invalid {'ID' if ids else 'text entry'}: {item!r}")
    if ids and len(set(value)) != len(value):
        raise ValueError(f"{path} contains duplicate IDs")


def load_library(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)
    check_object(data, "library", ("profiles", "cases", "suites"))
    for group in ("profiles", "cases", "suites"):
        check_object(data[group], group)
        for item_id, item in data[group].items():
            label = f"{group}.{item_id}"
            if not ID.fullmatch(item_id):
                raise ValueError(f"invalid ID {label}")
            check_object(item, label, ("title",))
            if not isinstance(item["title"], str) or not item["title"].strip():
                raise ValueError(f"{label}.title must be non-empty text")
            if group in ("profiles", "cases") and item.get("level") not in LEVELS:
                raise ValueError(f"{label}.level must be one of {', '.join(LEVELS)}")
            if group == "profiles":
                check_list(item.get("capabilities"), f"{label}.capabilities", ids=True)
            elif group == "cases":
                check_list(item.get("requires"), f"{label}.requires", ids=True)
                for field in ("preconditions", "steps", "expected", "evidence", "cleanup"):
                    check_list(item.get(field), f"{label}.{field}", nonempty=field in ("steps", "expected", "evidence"))
            else:
                profile_id = item.get("profile")
                if not isinstance(profile_id, str) or profile_id not in data["profiles"]:
                    raise ValueError(f"{label} references unknown profile {profile_id!r}")
                check_list(item.get("cases"), f"{label}.cases", nonempty=True, ids=True)
                unknown = [case_id for case_id in item["cases"] if case_id not in data["cases"]]
                if unknown:
                    raise ValueError(f"{label} references unknown cases: {', '.join(unknown)}")
    return data


def plan(data, suite_id=None, *, profile_id=None, case_ids=None):
    if suite_id is not None:
        if suite_id not in data["suites"]:
            raise ValueError(f"unknown suite {suite_id!r}")
        suite = data["suites"][suite_id]
        profile_id, case_ids = suite["profile"], suite["cases"]
    else:
        check_list(case_ids, "selected cases", nonempty=True, ids=True)
    if profile_id not in data["profiles"]:
        raise ValueError(f"unknown profile {profile_id!r}")
    profile = data["profiles"][profile_id]
    entries = []
    for case_id in case_ids:
        if case_id not in data["cases"]:
            raise ValueError(f"unknown case {case_id!r}")
        case = data["cases"][case_id]
        missing = sorted(set(case["requires"]) - set(profile["capabilities"]))
        level_matches = case["level"] == profile["level"]
        entries.append({"case_id": case_id, "definition": case, "missing_capabilities": missing,
                        "level_matches": level_matches, "status": "eligible" if level_matches and not missing else "blocked"})
    return {"suite_id": suite_id, "profile_id": profile_id, "profile": profile, "cases": entries}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("validate", "list", "plan"):
        command = commands.add_parser(action)
        command.add_argument("library", nargs="?", type=Path, default=BUILTIN_LIBRARY, help="project JSON library (default: bundled library)")
    plan_command = commands.choices["plan"]
    selection = plan_command.add_mutually_exclusive_group(required=True)
    selection.add_argument("--suite", help="select a suite with its configured profile")
    selection.add_argument("--case", dest="case_ids", action="append", help="select one or more cases with --profile")
    plan_command.add_argument("--profile", help="profile for a case selection")
    plan_command.add_argument("--interop", action="store_true", help="require v1 observation declarations on selected cases")
    args = parser.parse_args()
    if args.action == "plan":
        if args.case_ids and args.profile is None:
            plan_command.error("--case requires --profile")
        if args.suite is not None and args.profile is not None:
            plan_command.error("--suite uses the profile defined in the library")
    exit_code = 0
    try:
        data = load_library(args.library)
        if args.action == "validate":
            result = {key: len(data[key]) for key in ("profiles", "cases", "suites")}
        elif args.action == "list":
            result = {key: [{"id": item_id, "title": item["title"]} for item_id, item in data[key].items()]
                      for key in ("profiles", "cases", "suites")}
        else:
            result = plan(data, args.suite, profile_id=args.profile, case_ids=args.case_ids)
            if args.interop:
                check_interop(result)
            exit_code = int(any(case["status"] == "blocked" for case in result["cases"]))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
