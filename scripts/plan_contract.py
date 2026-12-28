"""v2 plan contract preflight. Never invents observations or thresholds on the project's behalf."""

from __future__ import annotations

if __package__:
    from . import contract_v2 as c
else:
    import contract_v2 as c


def pending_template(case: dict) -> bool:
    """A reusable template needs project ownership, parameters and an executable oracle."""
    return bool(case.get('pending_bindings') or ('template_source' in case and not (
        case.get('requirements') and case.get('criteria') and c.is_text(case.get('adapter'))
    )))


def check_plan_contract(plan: dict) -> None:
    c.require(type(plan.get("version")) is int and plan["version"] == c.SCHEMA_VERSION, "plan requires version 2")
    for case in plan["cases"]:
        name = case["case_id"]
        spec = case["definition"]
        for field in ("observations", "expected"):
            values = spec.get(field)
            c.require(
                isinstance(values, list)
                and bool(values)
                and all(c.is_text(x) for x in values)
                and len(set(values)) == len(values),
                f"{name}: declare distinct, non-empty {field} for v2",
            )
        if "clock" in spec:
            c.require(c.is_text(spec["clock"]), f"{name}: invalid clock")
        if "window_s" in spec:
            c.check_window(spec["window_s"])
        if "criteria" in spec:
            c.require(isinstance(spec["criteria"], list), f"{name}: criteria must be a list")
            seen = set()
            for rule in spec["criteria"]:
                c.require(isinstance(rule, dict) and c.is_text(rule.get("id")), f"{name}: criterion missing id")
                c.require(rule["id"] not in seen, f"{name}: duplicate criterion id {rule['id']!r}")
                seen.add(rule["id"])
