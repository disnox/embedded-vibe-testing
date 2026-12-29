"""Exercise explicit synthetic defects, never mutate project sources or operate hardware."""
from pathlib import Path
import argparse
import sys

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / 'scripts'))
import contract_v2 as c
import vectors


def experiment(omit=False):
    designs = vectors.generate(c.load_json(HERE.with_name('vectors.json')))['designs']
    rows = [r for name in ('CFG-01', 'RUN-01', 'FSM-01') for r in designs[name]['rows']]
    if omit:
        rows = [r for r in rows if r.get('inputs', {}).get('gain') != 8]
    expected = {r['row_id']: next(r[k] for k in ('partition', 'expected', 'expected_states') if k in r) for r in rows}

    def model(row, fault):
        x = row.get('inputs', {})
        if 'gain' in x:
            limit = 7 if fault == 'upper-exclusive' else 8
            return 'inside' if 0 <= x['gain'] <= limit else 'outside'
        if 'ready' in x:
            if x['fault'] == 'yes' and fault != 'lost-fault-input':
                return 'inhibit'
            return 'run' if x['ready'] == 'yes' else 'wait'
        states = ['idle']
        for event in row['events']:
            state = states[-1]
            if event == 'enable' and (state != 'fault' or fault == 'unsafe-reenable'):
                state = 'run'
            elif event in ('clear', 'stop'):
                state = 'idle'
            elif event == 'trip':
                state = 'fault'
            states.append(state)
        return states

    def run(fault):
        return dict(outputs={r['row_id']: model(r, fault) for r in rows})
    return dict(source='synthetic-v1: gain, interlock, state guard', expected=expected, reference=run(None),
                mutants={key: run(key) for key in ('upper-exclusive', 'lost-fault-input', 'unsafe-reenable')})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path)
    parser.add_argument('--omit-upper', action='store_true')
    args = parser.parse_args()
    c.save_json(args.out, experiment(args.omit_upper))
