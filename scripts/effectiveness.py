"""Check offline fault-detection experiments against an independent per-row oracle."""
from pathlib import Path
import argparse
import json
import sys

if __package__:
    from . import contract_v2 as c
else:
    import contract_v2 as c


def same(a, b):
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)


def assess(doc):
    c.require(isinstance(doc, dict) and c.is_text(doc.get('source')), 'missing experiment source')
    expected = doc['expected']
    c.require(isinstance(expected, dict) and all(c.is_text(k) and v is not None for k, v in expected.items()), 'invalid oracle')
    mutants = doc['mutants']
    c.require(isinstance(mutants, dict) and mutants and all(c.is_text(k) for k in mutants), 'no named mutants')

    def check(run, baseline=False):
        c.require(isinstance(run, dict) and set(run) <= {'outputs', 'error'}, 'invalid run')
        if 'error' in run:
            c.require(c.is_text(run['error']), 'empty run error')
            return dict(status='error', reason=run['error'])
        actual = run['outputs']
        c.require(isinstance(actual, dict) and actual.keys() <= expected.keys(), 'unexpected row')
        missing = sorted(k for k in expected if actual.get(k) is None)
        if not expected or missing:
            return dict(status='insufficient', missing=missing)
        for key, value in expected.items():
            if not same(actual[key], value):
                return dict(status='false_positive' if baseline else 'detected', row_id=key,
                            expected=value, actual=actual[key])
        return dict(status='clean' if baseline else 'survived')

    reference = check(doc['reference'], baseline=True)
    results = {k: check(v) if reference['status'] == 'clean' else dict(status='invalid_reference')
               for k, v in mutants.items()}
    detected = sum(item['status'] == 'detected' for item in results.values())
    return dict(source=doc['source'], rows=len(expected), reference=reference, mutants=results,
                detected=detected, total=len(results), all_detected=detected == len(results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    try:
        report = assess(c.load_json(args.data))
        if args.out:
            c.save_json(args.out, report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return int(not report['all_detected'])
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
