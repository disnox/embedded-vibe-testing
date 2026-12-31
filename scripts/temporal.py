"""Expand discrete time windows before capture; check every occurrence in a v2 trace."""
from __future__ import annotations

import argparse
from collections import deque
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
CHUNK_FORMAT = 'trace-chunks-v1'
MAX_CHUNKS = 1024
MAX_CHUNK_TICKS = 10_000
MAX_CHUNK_BYTES = 4 * 1024 * 1024
MAX_STREAM_TICKS = 1_000_000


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


def _batches(trace, root, chunk_evidence):
    """One inline segment or bounded chunk at a time; a chunk boundary is not a reset."""
    if 'chunks' not in trace and trace.get('format') != CHUNK_FORMAT:
        segments = trace.get('segments')
        c.require(isinstance(segments, dict) and segments and sum(len(v) for v in segments.values()
                  if isinstance(v, list)) <= MAX_TICKS, 'missing or oversized segments')
        yield from segments.items()
        return

    identity = {k: trace[k] for k in ('experiment_id', 'case_id', 'clock', 'coverage_status')}
    chunks, total = trace.get('chunks'), trace.get('total_ticks')
    c.require(root is not None and trace.get('format') == CHUNK_FORMAT
              and set(trace) == identity.keys() | {'format', 'chunks', 'total_ticks'}
              and isinstance(chunks, list) and 1 <= len(chunks) <= MAX_CHUNKS
              and type(total) is int and 1 <= total <= MAX_STREAM_TICKS, 'invalid chunk manifest or missing root')
    root = Path(root).resolve(strict=True)
    count = 0
    for i, ref in enumerate(chunks):
        rel = f"raw/{trace['case_id']}/chunks/{i:04d}.json"
        c.require(isinstance(ref, dict) and set(ref) == {'path', 'segment', 'ticks', 'sha256'}
                  and ref['path'] == rel and c.is_text(ref['segment']) and type(ref['ticks']) is int
                  and 1 <= ref['ticks'] <= MAX_CHUNK_TICKS, f'invalid chunk reference: expected {rel}')
        count += ref['ticks']
        c.require(count <= total, 'chunk count exceeds total_ticks')
        path = c.local_file(root, rel)
        c.require(path == root / rel, f'redirected chunk {rel}')
        with path.open('rb') as stream:
            raw = stream.read(MAX_CHUNK_BYTES + 1)
        c.require(0 < len(raw) <= MAX_CHUNK_BYTES, f'empty or oversized chunk {rel}')
        digest = c.sha256_bytes(raw)
        if chunk_evidence is not None:
            c.require(chunk_evidence.setdefault(rel, digest) == digest, f'chunk changed during evaluation: {rel}')
        c.require(digest == ref['sha256'], f'hash mismatch for {rel}')
        block = c.parse_json(raw.decode('utf-8-sig'))
        c.require(isinstance(block, dict) and set(block) == identity.keys() | {'segments'}
                  and all(block[k] == v for k, v in identity.items()), f'wrong or incomplete chunk {rel}')
        segments = block['segments']
        segment = ref['segment']
        c.require(isinstance(segments, dict) and set(segments) == {segment}
                  and isinstance(segments[segment], list) and len(segments[segment]) == ref['ticks'],
                  f'wrong segment or tick count in {rel}')
        yield segment, segments[segment]
    c.require(count == total, 'incomplete capture: chunk count differs from total_ticks')


def measure(rule, trace, *, experiment_id, case_id, root=None, chunk_evidence=None):
    rows = expand(rule)
    c.require(c.is_text(experiment_id) and c.is_text(case_id)
              and isinstance(trace, dict) and trace.get('experiment_id') == experiment_id
              and trace.get('case_id') == case_id and trace.get('clock') == rule['clock'],
              'wrong experiment, case or clock')
    c.require(trace.get('coverage_status') == 'covered', 'unverified capture; recapture required')
    depth = len(rule['steps'])
    axes = [(i, k) for i, step in enumerate(rule['steps']) for k in sorted(step)]

    def signature(frames):
        # bool is an int subclass; False must never match a required zero.
        return tuple((type(frames[i][k]), frames[i][k]) for i, k in axes)

    index = {signature(row['steps']): row for row in rows}
    for row in rows:
        row.update(hits=0, checked=0, failures=0)
    window = deque(maxlen=depth)
    seen, current = set(), None
    for segment, frames in _batches(trace, root, chunk_evidence):
        c.require(c.is_text(segment) and isinstance(frames, list) and frames, 'empty segment')
        if segment != current:
            c.require(segment not in seen, f'{segment}: reopened segment')
            seen.add(segment)
            current = segment
            window.clear()
        for last in frames:
            c.require(isinstance(last, dict) and type(last.get('tick')) is int and last['tick'] >= 0,
                      f'{segment}: missing or invalid tick')
            c.require(not window or last['tick'] == window[-1]['tick'] + 1,
                      f"{segment}: nonconsecutive tick {last['tick']}; recapture required")
            window.append(last)
            if len(window) < depth:
                continue
            for i, key in axes:
                value = window[i].get(key)
                c.require(scalar(value) and type(value) is type(rule['steps'][i][key][0]),
                          f'{segment}: missing or invalid input {key}')
            row = index.get(signature(window))
            if row is None:
                continue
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


def assess(root, rule, case_id, *, chunk_evidence=None):
    result = dict(id=rule['id'], criterion=rule, status='inconclusive')
    try:
        meta = c.load_json(c.local_file(root, 'experiment.json'))
        trace = c.load_json(c.local_file(root, rule['source']))
        report = measure(rule, trace, experiment_id=meta['experiment_id'], case_id=case_id,
                         root=root, chunk_evidence=chunk_evidence)
    except (ValueError, OSError, KeyError, TypeError, RecursionError) as exc:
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
    parser.add_argument('--experiment', type=Path, help='replay this rule on a local experiment, not a release audit')
    parser.add_argument('--case-id')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    try:
        rule = c.load_json(args.rule)
        c.require((args.experiment is None) == (args.case_id is None), 'supply both --experiment and --case-id')
        if args.experiment is not None:
            c.require(request(rule)['source'] == f'raw/{args.case_id}/trace.json', 'wrong temporal source')
            data = assess(args.experiment, rule, args.case_id)
        else:
            data = dict(status='draft', ready_to_execute=False, request=request(rule),
                        windows=expand(rule), expect=rule['expect'])
        if args.out:
            c.save_json(args.out, data)
        print(json.dumps(data, ensure_ascii=False, indent=2))
    except (ValueError, OSError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return int(args.experiment is not None and data['status'] != 'pass')


if __name__ == '__main__':
    raise SystemExit(main())
