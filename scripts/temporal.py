"""Expand discrete time windows before capture; check every occurrence in a v2 trace."""
from __future__ import annotations

import argparse
from itertools import product
import json
import math
from pathlib import Path
import sys

if __package__:
    from . import contract_v2 as c
else:
    import contract_v2 as c


MAX_WINDOWS = 256
MAX_TICKS = 100_000


def scalar(x):
    return type(x) in (int, bool) or c.is_text(x)


def expand(rule):
    """The verified rule, never the observed data, supplies the denominator."""
    keys = {'id', 'kind', 'clock', 'source', 'steps', 'expect'}
    c.require(isinstance(rule, dict) and set(rule) == keys and rule['kind'] == 'temporal'
              and all(c.is_text(rule[k]) for k in ('id', 'clock', 'source')), 'invalid temporal rule')
    steps, expected = rule['steps'], rule['expect']
    c.require(isinstance(steps, list) and 1 <= len(steps) <= 8, 'expected 1..8 ticks')
    c.require(isinstance(expected, dict) and 1 <= len(expected) <= 16 and all(
        c.is_text(k) and k != 'tick' and scalar(v) for k, v in expected.items()), 'invalid terminal oracle')
    axes = []
    for i, step in enumerate(steps):
        c.require(isinstance(step, dict) and 1 <= len(step) <= 16, 'empty or oversized tick')
        for key, values in sorted(step.items()):
            c.require(c.is_text(key) and key != 'tick' and key not in expected,
                      'do not filter by the output under test')
            c.require(isinstance(values, list) and 1 <= len(values) <= MAX_WINDOWS
                      and all(scalar(v) and type(v) is type(values[0]) for v in values)
                      and len(set(values)) == len(values), f'invalid or duplicate choices for {key}')
            axes.append((i, key, values))
    c.require(math.prod(len(a[2]) for a in axes) <= MAX_WINDOWS, 'window budget exceeded; split rules')
    rows = []
    for values in product(*(a[2] for a in axes)):
        window = [{} for _ in steps]
        for (i, key, _), value in zip(axes, values):
            window[i][key] = value
        rows.append(dict(id=f"{rule['id']}:{len(rows)+1}", steps=window))
    return rows


def request(rule):
    rows = expand(rule)
    return dict(id=rule['id'], source=rule['source'], clock=rule['clock'], depth=len(rule['steps']),
                required=len(rows), inputs=sorted({k for step in rule['steps'] for k in step}),
                outputs=sorted(rule['expect']))


def measure(rule, trace, *, experiment_id, case_id):
    rows = expand(rule)
    c.require(isinstance(trace, dict) and trace.get('experiment_id') == experiment_id
              and trace.get('case_id') == case_id and trace.get('clock') == rule['clock'],
              'wrong experiment, case or clock')
    c.require(trace.get('coverage_status') == 'covered', 'unverified capture; recapture required')
    segments = trace.get('segments')
    c.require(isinstance(segments, dict) and segments and sum(len(v) for v in segments.values()
              if isinstance(v, list)) <= MAX_TICKS, 'missing or oversized segments')
    depth = len(rule['steps'])
    axes = [(i, k) for i, step in enumerate(rule['steps']) for k in sorted(step)]

    def signature(frames, offset):
        # bool is an int subclass; False must never match a required zero.
        return tuple((type(frames[offset+i][k]), frames[offset+i][k]) for i, k in axes)

    index = {signature(row['steps'], 0): row for row in rows}
    for row in rows:
        row.update(hits=0, checked=0, failures=0)
    for segment, frames in segments.items():
        c.require(c.is_text(segment) and isinstance(frames, list) and frames, 'empty segment')
        for j, frame in enumerate(frames):
            c.require(isinstance(frame, dict) and type(frame.get('tick')) is int and frame['tick'] >= 0,
                      f'{segment}: missing or invalid tick')
            c.require(not j or frame['tick'] == frames[j-1]['tick'] + 1,
                      f"{segment}: nonconsecutive tick {frame['tick']}; recapture required")
        for start in range(len(frames)-depth+1):
            for i, key in axes:
                value = frames[start+i].get(key)
                c.require(scalar(value) and type(value) is type(rule['steps'][i][key][0]),
                          f'{segment}: missing or invalid input {key}')
            row = index.get(signature(frames, start))
            if row is None:
                continue
            last = frames[start+depth-1]
            loc = dict(segment=segment, tick=last['tick'])
            row['hits'] += 1
            row.setdefault('first', loc)
            missing = []
            wrong = {}
            for field, expected in rule['expect'].items():
                value = last.get(field)
                if not scalar(value) or type(value) is not type(expected):
                    missing.append(field)
                elif value != expected:
                    wrong[field] = dict(expected=expected, actual=value)
            if missing:
                row.setdefault('missing', dict(**loc, fields=missing))
            else:
                row['checked'] += 1
            if wrong:
                row['failures'] += 1
                row.setdefault('counterexample', dict(**loc, differences=wrong))
    for row in rows:
        row['status'] = ('fail' if row['failures'] else 'inconclusive' if not row['hits'] or 'missing' in row else 'pass')
    return dict(required=len(rows), reached=sum(x['hits'] > 0 for x in rows),
                passed=sum(x['status'] == 'pass' for x in rows), rows=rows,
                status=c.aggregate_verdict(x['status'] for x in rows))


def assess(root, rule, case_id):
    result = dict(id=rule['id'], criterion=rule, status='inconclusive')
    try:
        meta = c.load_json(c.local_file(root, 'experiment.json'))
        trace = c.load_json(c.local_file(root, rule['source']))
        c.require(c.is_text(case_id), 'case identity required')
        report = measure(rule, trace, experiment_id=meta['experiment_id'], case_id=case_id)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        return dict(result, reason=str(exc))
    result.update(status=report['status'], temporal=report)
    if report['status'] != 'pass':
        first = next(x for x in report['rows'] if x['status'] == report['status'])
        reason = ('输出不符' if first['failures'] else '缺少观测' if first['hits'] else '未触达')
        result['reason'] = f"窗口 {first['id'].rsplit(':', 1)[-1]} {reason}，触达 {report['reached']}/{report['required']}"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rule', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    try:
        rule = c.load_json(args.rule)
        data = dict(status='draft', ready_to_execute=False, request=request(rule),
                    windows=expand(rule), expect=rule['expect'])
        if args.out:
            c.save_json(args.out, data)
        print(json.dumps(data, ensure_ascii=False, indent=2))
    except (ValueError, OSError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
