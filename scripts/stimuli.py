"""Plan shortest host stimuli for consecutive temporal windows. Never run a target."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
import json
from pathlib import Path
import sys

if __package__:
    from . import contract_v2 as c, temporal
else:
    import contract_v2 as c
    import temporal


def canonical(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(',', ':'))


def digest(obj):
    return c.sha256_bytes(canonical(obj).encode('utf-8'))


def graph(model, rule):
    keys = {'basis', 'clock', 'source', 'start', 'states', 'complete', 'transitions'}
    c.require(isinstance(model, dict) and set(model) == keys and c.is_text(model['basis'])
              and type(model['complete']) is bool, 'review model basis, completeness and fields')
    c.require(model['clock'] == rule['clock'] and model['source'] == rule['source'],
              'model and window must use the same clock and trace source')
    states = c.unique_strings(model['states'], 'states')
    c.require(1 <= len(states) <= 256 and model['start'] in states, 'invalid state list or start')
    edges = model['transitions']
    c.require(isinstance(edges, list) and 1 <= len(edges) <= 512, 'expected 1..512 transitions')
    types = {}
    for step in rule['steps']:
        for k, values in step.items():
            c.require(types.setdefault(k, type(values[0])) is type(values[0]), f'inconsistent axis: {k}')
    table = defaultdict(list)
    seen = set()
    for i, edge in enumerate(edges):
        c.require(isinstance(edge, dict) and set(edge) == {'from', 'to', 'inputs', 'labels'}
                  and edge['from'] in states and edge['to'] in states, f'invalid transition {i}')
        inputs, labels = edge['inputs'], edge['labels']
        c.require(isinstance(inputs, dict) and 1 <= len(inputs) <= 32 and isinstance(labels, dict)
                  and set(labels) == set(types), f'{i}: supply concrete inputs and all condition labels')
        c.require(not set(inputs).intersection(rule['expect']) and all(
            c.is_text(k) and k != 'tick' and temporal.scalar(v) for k, v in inputs.items()),
            f'{i}: invalid input or expected output used as stimulus')
        for k, value in labels.items():
            c.require(temporal.scalar(value) and type(value) is types[k]
                      and (k not in inputs or canonical(inputs[k]) == canonical(value)),
                      f'{i}: invalid or conflicting label {k}')
        key = edge['from'], canonical(inputs)
        c.require(key not in seen, f'{i}: ambiguous state and input')
        seen.add(key)
        table[edge['from']].append(edge)
    for options in table.values():
        options.sort(key=lambda edge: canonical(edge['inputs']))
    return table


def shortest(table, start, steps, limit, complete):
    """BFS over (model state, length of contiguous match). Each edge costs one tick."""
    first = (start, 0)
    queue = deque([(first, 0)])
    parent = {first: None}
    cut = False
    matched = 0
    while queue:
        node, depth = queue.popleft()
        state, progress = node
        matched = max(matched, progress)
        if progress == len(steps):
            path = []
            while parent[node] is not None:
                node, edge = parent[node]
                path.append(edge)
            return dict(status='planned', length=depth, setup=depth-len(steps), path=path[::-1])
        for edge in table.get(state, ()):
            # The uncommitted branch can start a new window at ANY tick, including
            # after an overlapping prefix. A committed match cannot skip a beat.
            advances = [0] if progress == 0 else []
            if all(edge['labels'][k] == v for k, v in steps[progress].items()):
                advances.append(progress+1)
            for n in advances:
                nxt = edge['to'], n
                if nxt in parent:
                    continue
                if depth == limit:
                    cut = True
                    continue
                parent[nxt] = node, edge
                queue.append((nxt, depth+1))
    reason = 'depth_limit' if cut else 'model_exhausted' if complete else 'incomplete_model'
    return dict(status='unreachable_in_model' if reason == 'model_exhausted' else 'unknown',
                reason=reason, explored=len(parent), longest_prefix=matched)


def review_targets(review, rows):
    """Reconcile the full source review, including typed values, before selecting its gaps."""
    c.require(review.get('status') == 'design_only' and review.get('ready_to_execute') is False
              and review.get('required') == len(rows), 'expected complete design review')
    windows = c.indexed(review['windows'], 'id')
    c.require(len(windows) == len(rows), 'incomplete review')
    missing = []
    for row in rows:
        entry = windows[row['id']]
        c.require(canonical(entry['steps']) == canonical(row['steps']), 'review and draft disagree')
        if not c.unique_strings(entry['declared_by'], 'declared_by'):
            missing.append(entry)
    c.require(canonical(missing) == canonical(review['missing'])
              and review['declared'] == len(rows)-len(missing), 'review gap list is inconsistent')
    return {w['id'] for w in missing}


def plan(model, target, *, limit=32, trace=None, experiment_id=None, case_id=None):
    c.require(type(limit) is int and 1 <= limit <= 128, 'depth must be 1..128')
    c.require(isinstance(target, dict), 'supply temporal rule or source review')
    review = target.get('review', target)
    c.require(isinstance(review, dict), 'invalid review')
    rule = review.get('draft_rule', review)
    rows = temporal.expand(rule)
    table = graph(model, rule)
    metadata = {}
    if trace is not None:
        c.require(rule is review and c.is_text(experiment_id) and c.is_text(case_id)
                  and rule['source'] == f'raw/{case_id}/trace.json', 'trace needs original case rule and IDs')
        measured = temporal.measure(rule, trace, experiment_id=experiment_id, case_id=case_id)
        selected = {r['id'] for r in measured['rows'] if not r['hits']}
        metadata.update(experiment_id=experiment_id, case_id=case_id, trace_sha256=digest(trace),
                        observed_status=measured['status'],
                        failures=[r['id'] for r in measured['rows'] if r['failures']],
                        missing_outputs=[r['id'] for r in measured['rows'] if 'missing' in r])
        mode = 'unreached'
    else:
        c.require(experiment_id is None and case_id is None, 'IDs require a trace')
        if rule is review:
            selected = {r['id'] for r in rows}
            mode = 'all'
        else:
            selected = review_targets(review, rows)
            metadata.update(unbound_observations=review['unbound_observations'],
                            pending_bindings=review['pending_bindings'])
            mode = 'undeclared'
    results = [dict(row, **shortest(table, model['start'], row['steps'], limit, model['complete']))
               for row in rows if row['id'] in selected]
    return dict(status='draft', ready_to_execute=False, mode=mode, basis=model['basis'],
                complete=model['complete'], start=model['start'], limit=limit, rule=rule,
                model_sha256=digest(model), target_sha256=digest(target), required=len(rows),
                selected=len(results), counts=dict(Counter(r['status'] for r in results)),
                rows=results, **metadata)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('model', type=Path)
    cli.add_argument('target', type=Path, help='temporal rule, source review or discovery report with review')
    cli.add_argument('--depth', type=int, default=32)
    cli.add_argument('--trace', type=Path)
    cli.add_argument('--experiment-id')
    cli.add_argument('--case-id')
    cli.add_argument('--out', type=Path, required=True, help='new draft, never a runner input')
    args = cli.parse_args()
    try:
        trace = c.load_json(args.trace) if args.trace else None
        c.require(not args.trace or isinstance(trace, dict), 'expected trace object')
        result = plan(c.load_json(args.model), c.load_json(args.target), limit=args.depth,
                      trace=trace,
                      experiment_id=args.experiment_id, case_id=args.case_id)
        c.save_json(args.out, result)
        print(json.dumps({k: result[k] for k in ('status', 'mode', 'required', 'selected', 'counts',
                                                'observed_status', 'failures', 'missing_outputs') if k in result}))
        return 1 if any(r['status'] != 'planned' for r in result['rows']) else 0
    except (ValueError, OSError, KeyError, TypeError, RecursionError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
