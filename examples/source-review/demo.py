"""Pin a reviewed synthetic binding and compare a deliberately incomplete test design."""
from pathlib import Path
from itertools import product
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'scripts'))
import contract_v2 as c
import source_risks
import temporal
import test_library


def simulate(complete, faulty):
    """Independent host fixture. No source is compiled or executed."""
    segments = {}
    for update, offset, enabled in product([False, True], [-1, 0, 1], [False, True]):
        if not complete and not update and offset == 0:
            continue
        requested = 7 if update else 5
        sample = requested + offset
        expected = enabled and sample >= requested
        observed = enabled and (sample > requested if faulty and not update else sample >= requested)
        relation = 'lt' if sample < requested else 'eq' if sample == requested else 'gt'
        segments[str(len(segments))] = [dict(tick=0, update=True, request=5),
            dict(tick=1, update=update, sample_vs_reference=relation, enabled=enabled,
                 request=requested if update else None, sample=sample, observed=observed,
                 expected=expected, agrees=expected == observed)]
    return dict(experiment_id='synthetic', case_id='threshold', clock='cycle',
                coverage_status='covered', segments=segments)


def replay(out, criteria, draft):
    for mode, complete, faulty in [('old', False, True), ('control', True, False), ('fault', True, True)]:
        trace = simulate(complete, faulty)
        c.save_json(out/f'{mode}-trace.json', trace)
        results = [temporal.measure(rule, trace, experiment_id='synthetic', case_id='threshold')
                   for rule in [*criteria, draft]]
        c.require(all(r['status'] == 'pass' for r in results[:-1]), 'unexpected baseline result')
        expected = {'old':'inconclusive', 'control':'pass', 'fault':'fail'}[mode]
        c.require(results[-1]['status'] == expected, 'unexpected full-window result')
        c.save_json(out/f'{mode}-result.json', dict(previous=results[:-1], expanded=results[-1]))
        print(f'Synthetic {mode}: previous rules pass, full design {expected}')


def run(out):
    root = out / 'project'
    out.mkdir(parents=True, exist_ok=False)
    root.mkdir()
    shutil.copyfile(HERE/'limit.c', root/'limit.c')
    scan = source_risks.scan(root, ['limit.c'])
    c.save_json(out/'discovery.json', scan)
    candidate, = scan['candidates']
    c.require(candidate['state'] == 'limit' and candidate['write']['function'] == 'set_limit'
              and candidate['check']['expression'] == '(sample >= limit) && enabled', 're-review fixture')
    # This mapping is specific to this fixture. It must not be inferred for a real project.
    binding = dict(candidate=candidate['id'], case_id='threshold', requirement='REQ-1', clock='cycle',
                   write='update', predicate='sample_vs_reference', gate='enabled', expect={'agrees': True},
                   basis='Host example: compare the result against enabled && sample >= last requested limit')
    c.save_json(root/'binding.json', binding)
    fields = ['update', 'sample_vs_reference', 'enabled', 'agrees']
    source = 'raw/threshold/trace.json'
    criteria = []
    # Independent pre-existing design: equality is only tested with a second update.
    for update, levels in [(True, ['lt', 'eq', 'gt']), (False, ['lt', 'gt'])]:
        criteria.append(dict(id='rewrite' if update else 'hold', kind='temporal', clock='cycle', source=source,
                             steps=[{'update':[True]}, {'update':[update], 'sample_vs_reference':levels,
                                                        'enabled':[True, False]}], expect={'agrees':True}))
    case = dict(title='Threshold on next cycle', level='host', requirements=['REQ-1'], requires=[],
                preconditions=['Initialize reference state'], steps=['Update threshold, sample next cycle'],
                expected=['Match independent reference'], evidence=['Host trace'], cleanup=[], clock='cycle',
                observations=fields, artifacts=[dict(path=source, observations=fields)], criteria=criteria)
    library = dict(version=2, profiles={}, suites={}, cases={'threshold':case})
    c.save_json(root/'library.json', test_library.validate_data(library))
    review = source_risks.compare(scan, binding, library)
    c.save_json(out/'review.json', review)
    c.save_json(out/'draft.json', review['draft_rule'])
    c.require((review['required'], review['declared']) == (12, 10), 'wrong denominator')
    c.require(all(not r['steps'][1]['update'] and r['steps'][1]['sample_vs_reference'] == 'eq'
                  for r in review['missing']), 'wrong missing windows')
    print('Design: 10/12; add hold + equality with enable off and on. C source not executed.')
    replay(out, criteria, review['draft_rule'])


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: demo.py NEW_DIRECTORY')
    run(Path(sys.argv[1]))
