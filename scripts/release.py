"""Audit a declared release scope against a v2 library and candidate verification bundles."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

if __package__:
    from . import contract_v2 as c, evaluate, plan_contract, test_library as lib
else:
    import contract_v2 as c
    import evaluate
    import plan_contract
    import test_library as lib


def _key(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)


def _identity(meta):
    return _key([meta['level'], meta['baseline'], meta['conditions']])


def _pending(value):
    if isinstance(value, dict):
        return any(_pending(v) for v in value.values())
    if isinstance(value, list):
        return any(_pending(v) for v in value)
    return value is None or (isinstance(value, str) and value.strip().lower() in
                             ('', '?', 'tbd', 'todo', 'unknown', 'unverified', '待定', '待确认'))


def _targets(scope):
    targets = scope.get('targets')
    c.require(isinstance(targets, dict) and targets, 'declare release targets')
    identities = {}
    for name, target in targets.items():
        c.require(c.is_text(name) and isinstance(target, dict) and target.get('level') in c.LEVELS, 'invalid target')
        if _pending(target.get('baseline')) or _pending(target.get('conditions')):
            continue  # inventory mode, no evidence can match until the project pins this target
        c.check_experiment_meta(dict(target, format=c.EXP_FORMAT, version=2, experiment_id=name,
                                     kind='verification', remaining_validation=[]))
        base = target['baseline']
        c.require(any(re.fullmatch(r'[0-9a-f]{7,64}', base.get(k, '')) for k in ('git_head', 'firmware_commit'))
                  or re.fullmatch(r'[0-9a-f]{64}', base.get('source_sha256', '')),
                  f'{name}: pin a source identity, not only a build label')
        c.require(_identity(target) not in identities, f'{name}: duplicate release target')
        identities[_identity(target)] = name
    return identities


def _pass_gaps(root, case, result):
    """Require traceable observations and replay the declared checks from pinned files."""
    gaps = []
    cleanup = result.get('cleanup', {})
    if cleanup.get('status') == 'confirmed':
        if not c.is_text(cleanup.get('receipt')):
            gaps.append('missing cleanup receipt')
    elif cleanup.get('status') != 'not_needed' or case.get('cleanup'):
        gaps.append('unconfirmed cleanup')
    evidence = {ref['path']: ref for ref in result['evidence']}
    cid = result['case_id']
    log = f'raw/{cid}/output.log'
    observed = set()
    if log in evidence:
        allowed = set(case.get('log_observations', ['stdout-log']))
        if c.local_file(root, log).read_text(encoding='utf-8').strip() != '(empty)':
            observed.update(allowed.intersection(evidence[log]['observations']))
    for artifact in case.get('artifacts', []):
        path = artifact['path']
        if path not in evidence:
            gaps.append(f'missing artifact {path}')
        else:
            observed.update(set(artifact.get('observations', [])) & set(evidence[path]['observations']))
    if not set(case['observations']) <= observed:
        gaps.append('unbound observations')
    if case.get('coverage_path') and result.get('coverage', {}).get('path') != case['coverage_path']:
        gaps.append('missing coverage file')
    if 'coverage' in result:
        coverage = c.load_json(c.local_file(root, result['coverage']['path']))
        if coverage.get('status') != 'covered':
            gaps.append('incomplete coverage')
    rules = case['criteria']
    checks = c.indexed(result.get('criteria', []), 'id')
    chunks = {}
    for rule in rules:
        recorded = checks.get(rule['id'], {})
        if recorded.get('status') != 'pass' or _key(recorded.get('criterion')) != _key(rule):
            gaps.append(f"missing or changed criterion {rule['id']}")
        elif rule.get('source') and rule['source'] not in evidence:
            gaps.append(f"untracked source {rule['source']}")
        else:
            verdict, replay = evaluate.evaluate_criteria(root, [rule], exit_code=recorded.get('value'), case_id=cid,
                                                        chunk_evidence=chunks)
            if verdict != 'pass' or (rule.get('kind') == 'temporal' and _key(replay[0]) != _key(recorded)):
                gaps.append(f"cannot reproduce {rule['id']}")
    for path, digest in chunks.items():
        if evidence.get(path, {}).get('sha256') != digest:
            gaps.append(f'untracked chunk {path}')
    if chunks and 'coverage' in result and 'raw_sha256' in coverage:
        if coverage['raw_sha256'] != evidence.get(f'raw/{cid}/trace.json', {}).get('sha256'):
            gaps.append('coverage must reference the chunk manifest')
    return gaps


def audit(scope: dict, library: dict, directories=()) -> dict:
    """No directory is needed for a gap inventory. Only declared, verified targets count."""
    lib.validate_data(library)
    c.require(scope.get('version') == 2, 'scope requires version 2')
    by_identity = _targets(scope)
    requirements = c.indexed(scope.get('requirements'), 'id')
    c.require(bool(requirements), 'empty requirements')
    blockers = sorted(c.unique_strings(scope.get('open_issues'), 'open_issues'))
    for name in set(scope['targets']) - set(by_identity.values()):
        blockers.append(f'{name}: unpinned baseline or conditions')
    rows = []
    required = {}
    for rid, req in requirements.items():
        c.require(c.is_text(req.get('title')) and c.is_text(req.get('source')), f'{rid}: missing title or source')
        c.require(c.is_text(req.get('priority', 'P1')), f'{rid}: missing priority')
        checks = req.get('checks')
        c.require(isinstance(checks, dict), f'{rid}: checks must map target to case IDs')
        if not checks:
            blockers.append(f'{rid}: no checks defined')
        for name, ids in checks.items():
            c.require(name in scope['targets'], f'{rid}: unknown target {name}')
            c.require(c.unique_strings(ids, rid), f'{rid}: empty case list for {name}')
            for cid in ids:
                case = library['cases'].get(cid)
                gaps = []
                if not case:
                    gaps.append('missing case')
                else:
                    if plan_contract.pending_template(case):
                        gaps.append('pending template: ' + ', '.join(case.get('pending_bindings', [])))
                    if rid not in case.get('requirements', []):
                        gaps.append('missing requirement binding')
                    if case['level'] != scope['targets'][name]['level']:
                        gaps.append('wrong level')
                    if not c.is_text(case.get('adapter')) or _pending(case.get('adapter')) or not c.indexed(case.get('criteria', []), 'id'):
                        gaps.append('needs adapter and criteria')
                    elif _pending(case['criteria']):
                        gaps.append('unresolved criteria')
                row = dict(requirement=rid, title=req['title'], source=req['source'], target=name, case_id=cid,
                           priority=req.get('priority', 'P1'), gaps=gaps, runs=[])
                required.setdefault((name, cid), []).append(row)
                rows.append(row)
    for name in set(scope['targets']) - {r['target'] for r in rows}:
        blockers.append(f'{name}: target without required cases')

    seen = {}
    parents = {}
    for directory in directories:
        root = Path(directory).resolve(strict=True)
        summary, _ = c.verify_verification(root)
        exp = c.load_json(root / 'experiment.json')
        eid = exp['experiment_id']
        c.require(eid not in seen, f'duplicate experiment {eid}')
        name = by_identity.get(_identity(exp))
        seen[eid] = name
        if not name:
            blockers.append(f'{eid}: unexpected level, baseline or conditions')
            continue
        if exp.get('retest_of'):
            parents[eid] = exp['retest_of']
        plan = c.load_json(root / 'plan.json')
        if plan.get('unresolved_parameters') or plan.get('draft_cases'):
            blockers.append(f'{eid}: unresolved plan')
        blockers.extend(f'{eid}: {item}' for item in summary['remaining_validation'])
        definitions = c.indexed(plan['cases'])
        results = c.load_json(root / 'results.json')
        for result in results['cases']:
            cid = result['case_id']
            matches = required.get((name, cid), [])
            if not matches:
                if result['status'] != 'pass':
                    blockers.append(f"{eid}/{cid}: {result['status']} outside required cases")
                continue
            case = library['cases'].get(cid)
            gaps = []
            if not case or _key(case) != _key(definitions[cid]['definition']):
                gaps.append('case definition changed')
            elif result['status'] == 'pass' and case.get('criteria'):
                gaps.extend(_pass_gaps(root, case, result))
            for row in matches:
                row['runs'].append(dict(experiment_id=eid, status=result['status'], reason=result.get('reason')))
                row['gaps'].extend(f'{eid}: {gap}' for gap in gaps)
    for eid in parents:
        chain = set()
        current = eid
        while current in parents:
            chain.add(current)
            current = parents[current]
            if current in chain or seen.get(current) != seen[eid]:
                blockers.append(f'{eid}: missing, cyclic or mismatched original {current}')
                break

    for row in rows:
        statuses = {run['status'] for run in row['runs']}
        if {'pass', 'fail'} <= statuses:
            row['gaps'].append('flaky')
        if row['gaps']:
            statuses.add('blocked')
        row['status'] = c.aggregate_verdict(statuses)
    rows.sort(key=lambda r: (r['status'] == 'pass', r['priority'], r['requirement'], r['target'], r['case_id']))
    passed = sum(r['status'] == 'pass' for r in rows)
    return dict(version=2, verdict='pass' if rows and passed == len(rows) and not blockers else 'blocked',
                passed=passed, total=len(rows), targets=scope['targets'], blockers=sorted(blockers), checks=rows)


def render_markdown(report):
    labels = {'needs adapter and criteria': '需补执行入口或判据', 'unresolved criteria': '判据待确认',
              'missing case': '尚未入库', 'wrong level': '验证层不符', 'flaky': '同一候选出现通过和失败',
              'missing requirement binding': '用例未绑定该需求'}
    targets = [f"- `{name}` · {t['level']} · 基线 `{json.dumps(t.get('baseline'), ensure_ascii=False)}` · 工况 `{json.dumps(t.get('conditions'), ensure_ascii=False)}`"
               for name, t in report['targets'].items()]
    lines = ['# 候选版本必测范围', '', f"**{report['verdict']}**　通过 {report['passed']} / {report['total']} 项必测组合。",
             '', *targets, '', *[f'- {b}' for b in report['blockers']], '', '|优先级|需求|目标|用例|状态|缺口与实验|', '|---|---|---|---|---|---|']
    for row in report['checks']:
        notes = [labels.get(g, g) for g in row['gaps']] + [f"{r['experiment_id']} {r['status']} {r['reason'] or ''}" for r in row['runs']]
        cells = [row['priority'], row['requirement'] + ' ' + row['title'], row['target'], row['case_id'], row['status'], ' / '.join(notes)]
        lines.append('|' + '|'.join(s.replace('|', '\\|').replace('\n', ' ') for s in cells) + '|')
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scope', type=Path)
    parser.add_argument('library', type=Path)
    parser.add_argument('experiments', type=Path, nargs='*')
    parser.add_argument('--out', type=Path)
    parser.add_argument('--md', type=Path)
    args = parser.parse_args(argv)
    try:
        report = audit(c.load_json(args.scope), lib.load_library(args.library), args.experiments)
        if args.out:
            c.save_json(args.out, report, overwrite=True)
        if args.md:
            args.md.parent.mkdir(parents=True, exist_ok=True)
            args.md.write_text(render_markdown(report), encoding='utf-8', newline='\n')
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return int(report['verdict'] != 'pass')
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
