"""Derive bounded, reproducible test vectors from explicit rules. Never execute project code."""
from itertools import combinations, product
from math import prod
from pathlib import Path
import argparse
import json
import sys

if __package__:
    from . import case_packs, contract_v2 as c
else:
    import case_packs
    import contract_v2 as c

LIMIT = 4096


def text(value):
    return c.is_text(value) and value.strip().lower() not in {'tbd', 'todo', '?', '待定', '待确认'}


def boundary(spec):
    field, unit = spec['field'], spec['unit']
    lo, hi, step = (spec[k] for k in ('min', 'max', 'step'))
    c.require(text(field) and text(unit) and all(type(n) is int for n in (lo, hi, step)), 'use integer ticks and explicit unit')
    c.require(step > 0 and lo <= hi and (hi-lo) % step == 0, 'invalid or unaligned bounds')
    values = sorted({v + d for v in (lo, hi) for d in (-step, 0, step)} | {lo + (hi-lo)//(2*step)*step})
    return [dict(inputs={field: v}, unit=unit, partition='inside' if lo <= v <= hi else 'outside') for v in values], {'points': len(values)}


def factor_rows(spec):
    factors = spec['factors']
    c.require(isinstance(factors, dict) and 1 <= len(factors) <= 12, 'expected 1..12 factors')
    for name, values in factors.items():
        c.require(text(name) and isinstance(values, list) and values and all(text(v) for v in values)
                  and len(set(values)) == len(values), 'use distinct string labels for each factor')
    c.require(prod(map(len, factors.values())) <= LIMIT, 'combination budget exceeded')
    names = sorted(factors)

    def pattern(item):
        c.require(isinstance(item, dict) and item and all(k in factors and v in factors[k] for k, v in item.items()),
                  f'unknown condition: {item}')
        return set(item.items())

    excluded = spec.get('exclude', [])
    c.require(isinstance(excluded, list) and len(excluded) <= 128, 'invalid exclusions')
    forbidden = [pattern(p) for p in excluded]
    candidates = [dict(zip(names, values)) for values in product(*(factors[k] for k in names))]
    valid = [row for row in candidates if not any(p <= row.items() for p in forbidden)]
    c.require(valid, 'no feasible rows')
    stats = dict(feasible=len(valid), excluded=len(candidates)-len(valid))
    rows = []
    if spec['method'] == 'decision':
        rules = spec['rules']
        c.require(isinstance(rules, list) and 1 <= len(rules) <= 128, 'invalid rule table')
        conditions = []
        for rule in rules:
            c.require(isinstance(rule, dict) and set(rule) == {'when', 'expected'} and text(rule['expected']), 'invalid rule')
            conditions.append(pattern(rule['when']))
        used = set()
        for row in valid:
            matches = [idx for idx, p in enumerate(conditions) if p <= row.items()]
            c.require(len(matches) == 1, f'unmatched or overlapping rules: {row}')
            idx = matches[0]
            used.add(idx)
            rows.append(dict(inputs=row, expected=rules[idx]['expected'], rule=idx+1))
        c.require(len(used) == len(rules), 'unreachable rule')
        stats['rules'] = len(used)
    else:
        c.require(len(names) >= 2, 'pairwise needs two factors')
        # Keep the first feasible row witnessing each still-unseen pair.
        covered = set()
        for row in valid:
            pairs = set(combinations(row.items(), 2))
            if pairs - covered:
                rows.append(dict(inputs=row))
                covered.update(pairs)
        stats['feasible_pairs'] = len(covered)
    return rows, stats


def sequences(spec):
    start, depth, edges = spec['start'], spec['depth'], spec['transitions']
    c.require(text(start) and type(depth) is int and 1 <= depth <= 12, 'invalid initial state or depth')
    c.require(isinstance(edges, list) and 1 <= len(edges) <= 256, 'invalid transition table')
    table = {}
    for edge in edges:
        c.require(isinstance(edge, list) and len(edge) == 3 and all(text(x) for x in edge), 'invalid transition')
        state, event, target = edge
        actions = table.setdefault(state, {})
        c.require(event not in actions, f'ambiguous transition: {state}/{event}')
        actions[event] = target
    rows, visited = [], set()
    frontier = [([start], [])]
    for _ in range(depth):
        following = []
        for states, events in frontier:
            state = states[-1]
            for event, target in sorted(table.get(state, {}).items()):
                c.require(len(rows) < LIMIT, 'sequence budget exceeded')
                visited.add((state, event))
                path = states + [target], events + [event]
                rows.append(dict(events=path[1], expected_states=path[0]))
                following.append(path)
        frontier = following
    unseen = sorted((s, e) for s, actions in table.items() for e in actions if (s, e) not in visited)
    c.require(not unseen, f'unreachable or beyond depth: {unseen}')
    return rows, dict(depth=depth, transitions=len(visited), paths=len(rows))


METHODS = {'boundary': (boundary, {'field', 'unit', 'min', 'max', 'step'}),
           'decision': (factor_rows, {'factors', 'rules', 'exclude'}),
           'pairwise': (factor_rows, {'factors', 'exclude'}),
           'sequence': (sequences, {'start', 'depth', 'transitions'})}


def generate(doc):
    c.require(isinstance(doc, dict) and set(doc) == {'designs'} and isinstance(doc['designs'], list)
              and 1 <= len(doc['designs']) <= 64, 'expected 1..64 designs')
    templates = case_packs.select(case_packs.load_packs())
    result, total = {}, 0
    for spec in doc['designs']:
        common = {'id', 'template', 'method', 'source'}
        c.require(isinstance(spec, dict) and all(text(spec.get(k)) for k in common), 'missing design metadata')
        key, method, cid = spec['id'], spec['method'], spec['template']
        c.require(key not in result and cid in templates and method in METHODS, f'invalid ID, template or method: {key}')
        function, fields = METHODS[method]
        c.require(not set(spec) - common - fields, f'{key}: unknown fields')
        rows, stats = function(spec)
        total += len(rows)
        c.require(total <= LIMIT, 'total vector budget exceeded')
        result[key] = dict(method=method, source=spec['source'], template_source=templates[cid]['template_source'],
                           coverage=stats, rows=[dict(row, row_id=f'{key}:{i}') for i, row in enumerate(rows, 1)])
    return dict(status='draft', ready_to_execute=False, count=total, designs=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    try:
        result = generate(c.load_json(args.spec))
        if args.out:
            c.save_json(args.out, result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (KeyError, ValueError, OSError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
