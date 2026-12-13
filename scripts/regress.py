"""Evaluate all primary and guardrail criteria without treating missing data as a pass."""
import argparse
from pathlib import Path
import sys

if __package__:
    from . import trial_io as t
else:
    import trial_io as t


def assess(pair, rule):
    group, key = rule['metric']
    field = rule['field']
    low, high = rule.get('min'),rule.get('max')
    t.require(isinstance(rule['id'],str) and rule['id'].strip() and field in ('after','delta','relative_pct')
              and (low is not None or high is not None) and all(v is None or t.number(v) for v in (low,high))
              and (low is None or high is None or low<=high), 'invalid threshold or criterion')
    result = dict(id=rule['id'],status='inconclusive',criterion=rule)
    if not pair['comparable']:
        return dict(result,reason=pair['reason'])
    item = pair['metrics'].get(group,{}).get(key,{})
    value = item.get(field)
    if not t.number(value):
        return dict(result,reason='missing measurement or undefined relative change')
    if group in pair['candidate']['units']:
        unit = pair['candidate']['units'][group]
    elif group.startswith('measure.') and key.endswith('_s'):
        unit = 's'
    elif group.startswith('measure.') and key.endswith('_pct'):
        unit = '%'
    elif group.startswith('measure.') and key.endswith('_hz'):
        unit = 'Hz'
    elif group=='measure.tracking' and key not in ('samples','count'):
        unit = rule.get('signal') and pair['candidate']['units'].get(rule['signal'])
    else:
        unit = None
    if field=='relative_pct':
        unit = '%'
    if not unit or unit!=rule['unit']:
        return dict(result,reason='unconfirmed measurement unit')
    accepted = (low is None or low<=value) and (high is None or value<=high)
    return dict(result,value=value,status='pass' if accepted else 'fail')


def aggregate(statuses):
    if 'fail' in statuses:
        return 'fail'
    return 'pass' if statuses and all(v=='pass' for v in statuses) else 'inconclusive'


def regress(root):
    spec,evidence = t.check(root,'debug')
    cases = spec['criteria']
    t.require(0<len(cases)==len({r['id'] for r in cases}), 'empty or duplicate criteria')
    comparison = t.load(root/'analysis/comparisons.json')
    runs = []
    for i,pair in enumerate(comparison['results'],1):
        results = [assess(pair,r) for r in cases]
        runs.append(dict(run=i,criteria=results,verdict=aggregate([r['status'] for r in results])))
    return dict(experiment_id=spec['experiment_id'],environment=spec['environment'],evidence=evidence,
                runs=runs,verdict=aggregate([r['verdict'] for r in runs]))


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('trial',type=Path)
    a = cli.parse_args()
    try:
        verdict = regress(a.trial)
        t.save(a.trial/'regression.json',verdict)
        print(verdict['verdict'])
        sys.exit(0 if verdict['verdict']=='pass' else 1)
    except (OSError,KeyError,ValueError,TypeError) as exc:
        cli.error(str(exc))
