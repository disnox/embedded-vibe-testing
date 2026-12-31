"""Generalized v2 criterion evaluation engine (metric, field, coverage, regex/exit_code) with Debug findings linkage."""

from __future__ import annotations

from pathlib import Path
import re

if __package__:
    from . import contract_v2 as c, temporal
else:
    import contract_v2 as c
    import temporal


def _extract_path(obj, path: list[str] | str):
    keys = path.split(".") if isinstance(path, str) else list(path)
    cur = obj
    for key in keys:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return None, False
    return cur, True


def assess_metric(pair: dict, rule: dict) -> dict:
    """Assess a paired comparison metric (after, delta, relative_pct) with strict unit verification."""
    group, key = rule["metric"]
    field = rule["field"]
    low, high = rule.get("min"), rule.get("max")
    c.require(
        c.is_text(rule.get("id"))
        and field in ("after", "delta", "relative_pct")
        and (low is not None or high is not None)
        and all(v is None or c.is_number(v) for v in (low, high))
        and (low is None or high is None or low <= high),
        "invalid metric criterion",
    )
    result = dict(id=rule["id"], status="inconclusive", criterion=rule)
    if not pair.get("comparable"):
        return dict(result, reason=pair.get("reason", "not comparable"))
    item = pair["metrics"].get(group, {}).get(key, {})
    value = item.get(field)
    if not c.is_number(value):
        return dict(result, reason="missing measurement or undefined relative change")
    if group in pair["candidate"]["units"]:
        unit = pair["candidate"]["units"][group]
    elif group.startswith("measure.") and key.endswith("_s"):
        unit = "s"
    elif group.startswith("measure.") and key.endswith("_pct"):
        unit = "%"
    elif group.startswith("measure.") and key.endswith("_hz"):
        unit = "Hz"
    elif group == "measure.tracking" and key not in ("samples", "count"):
        unit = rule.get("signal") and pair["candidate"]["units"].get(rule["signal"])
    else:
        unit = None
    if field == "relative_pct":
        unit = "%"
    if not unit or unit != rule.get("unit"):
        return dict(result, reason="unconfirmed measurement unit")
    accepted = (low is None or low <= value) and (high is None or value <= high)
    return dict(result, value=value, status="pass" if accepted else "fail")


def assess_field(root: Path, rule: dict, *, artifact_cache: dict | None = None) -> dict:
    """Assess any JSON artifact field (e.g., sequence.json dropped_frames == 0, jitter <= 0.002)."""
    cid = rule.get("id")
    c.require(c.is_text(cid), "field criterion missing id")
    result = dict(id=cid, status="inconclusive", criterion=rule)
    src = rule.get("source")
    c.require(c.is_text(src), f"{cid}: field criterion requires source path")
    try:
        path = c.local_file(root, src)
        data = artifact_cache[src] if artifact_cache is not None and src in artifact_cache else c.load_json(path)
        if artifact_cache is not None:
            artifact_cache[src] = data
    except (OSError, ValueError) as exc:
        return dict(result, reason=f"missing or invalid source {src}: {exc}")

    # Optional coverage guard embedded in source (e.g., sequence.json coverage_status)
    if rule.get("require_covered", True) and data.get("coverage_status") in ("partial", "unverified"):
        return dict(result, reason=f"incomplete coverage ({data.get('coverage_status')}) in {src}")

    value, found = _extract_path(data, rule["field"])
    if not found or value is None:
        return dict(result, reason=f"missing field {rule['field']!r} in {src}")

    if "eq" in rule:
        ok = value == rule["eq"]
        return dict(result, value=value, status="pass" if ok else "fail",
                    **({} if ok else {"reason": f"{value!r} != {rule['eq']!r}"}))
    if "neq" in rule:
        ok = value != rule["neq"]
        return dict(result, value=value, status="pass" if ok else "fail",
                    **({} if ok else {"reason": f"{value!r} == {rule['neq']!r}"}))
    if "in" in rule:
        c.require(isinstance(rule["in"], list), f"{cid}: 'in' must be a list")
        ok = value in rule["in"]
        return dict(result, value=value, status="pass" if ok else "fail",
                    **({} if ok else {"reason": f"{value!r} not in {rule['in']!r}"}))

    low, high = rule.get("min"), rule.get("max")
    c.require(
        (low is not None or high is not None)
        and all(v is None or c.is_number(v) for v in (low, high))
        and (low is None or high is None or low <= high),
        f"{cid}: invalid numeric bounds",
    )
    if not c.is_number(value):
        return dict(result, value=value, status="inconclusive", reason="non-numeric value for numeric bound")
    accepted = (low is None or low <= value) and (high is None or value <= high)
    out = dict(result, value=value, status="pass" if accepted else "fail")
    if not accepted:
        out["reason"] = f"value {value} outside [{low}, {high}]"
    return out


def assess_coverage(root: Path, rule: dict) -> dict:
    """Fail-closed coverage gate: partial or unverified coverage yields inconclusive, never pass."""
    cid = rule.get("id", "coverage-gate")
    result = dict(id=cid, status="inconclusive", criterion=rule)
    src = rule.get("source")
    c.require(c.is_text(src), f"{cid}: coverage criterion requires source path")
    try:
        data = c.load_json(c.local_file(root, src))
    except (OSError, ValueError) as exc:
        return dict(result, reason=f"missing coverage file {src}: {exc}")
    status = data.get("status") or data.get("coverage_status")
    if status == "covered":
        return dict(result, value=status, status="pass")
    return dict(result, value=status, status="inconclusive", reason=f"coverage status is {status!r}")


def assess_log(root: Path, rule: dict, *, exit_code: int | None = None) -> dict:
    """Assess command exit code or regex match against a captured log file."""
    cid = rule.get("id")
    c.require(c.is_text(cid), "log criterion missing id")
    result = dict(id=cid, status="inconclusive", criterion=rule)
    kind = rule.get("kind")
    if kind == "exit_code":
        expected = rule.get("eq", 0)
        if exit_code is None:
            return dict(result, reason="missing exit_code")
        ok = exit_code == expected
        return dict(result, value=exit_code, status="pass" if ok else "fail",
                    **({} if ok else {"reason": f"exit_code {exit_code} != {expected}"}))
    src = rule.get("source")
    c.require(c.is_text(src) and c.is_text(rule.get("pattern")), f"{cid}: regex criterion requires source and pattern")
    try:
        content = c.local_file(root, src).read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError) as exc:
        return dict(result, reason=f"missing log {src}: {exc}")
    matched = bool(re.search(rule["pattern"], content, re.M))
    expect_match = rule.get("match", True)
    ok = matched == expect_match
    return dict(result, value=matched, status="pass" if ok else "fail",
                **({} if ok else {"reason": f"pattern {rule['pattern']!r} match={matched}"}))


def evaluate_criteria(root: Path, criteria: list[dict], *, exit_code: int | None = None,
                      case_id: str | None = None, chunk_evidence: dict | None = None) -> tuple[str, list[dict]]:
    cache: dict = {}
    evaluated = []
    for rule in criteria:
        kind = rule.get("kind", "field")
        if kind == "coverage":
            res = assess_coverage(root, rule)
        elif kind == "temporal":
            res = temporal.assess(root, rule, case_id, chunk_evidence=chunk_evidence)
        elif kind in ("exit_code", "regex"):
            res = assess_log(root, rule, exit_code=exit_code)
        elif kind == "field":
            res = assess_field(root, rule, artifact_cache=cache)
        else:
            raise ValueError(f"unsupported criterion kind {kind!r}")
        evaluated.append(res)
    return c.aggregate_verdict(r["status"] for r in evaluated), evaluated


def extract_recapture_advice(findings: dict | None) -> list[dict]:
    """Consume Debug findings.json to produce structured recapture advice for Testing."""
    if not isinstance(findings, dict):
        return []
    advice = []
    for run in findings.get("runs", []):
        missing = run.get("missing") or []
        state = run.get("state")
        if state == "recapture" or missing:
            advice.append(
                {
                    "run": run.get("run"),
                    "state": state,
                    "reason": run.get("reason") or "debug requested recapture or missing diagnostic roles",
                    "missing": list(missing),
                    "channels": run.get("channels", {}),
                }
            )
    return advice
