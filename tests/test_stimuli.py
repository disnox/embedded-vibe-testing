from copy import deepcopy
from itertools import product
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import contract_v2 as c, stimuli, temporal
from examples.stimuli import demo


ROOT = Path(__file__).resolve().parents[1]


def binary_model(destinations, pattern):
    edges = []
    for i, dest in enumerate(destinations):
        if dest is not None:
            edges.append({'from': str(i//2), 'to': str(dest), 'inputs': {'bit': i%2},
                          'labels': {'bit': i%2}})
    return demo.spec('bits', 'two-state input machine', ['0', '1'], edges,
                     [{'bit': [b]} for b in pattern])


def enumerate_words(destinations, pattern):
    # Independent oracle: shortest prefix reaches one of two states in <= 1 step.
    # No graph pruning, matching automaton or search code shared with the planner.
    for n in range(len(pattern), len(pattern)+2):
        for word in product((0, 1), repeat=n):
            if word[-len(pattern):] != pattern:
                continue
            state = 0
            for bit in word:
                state = destinations[state*2+bit]
                if state is None:
                    break
            else:
                return word
    return None


class StimulusTests(unittest.TestCase):
    def test_exhaustive_two_state_oracle(self):
        count = 0
        for destinations in product((None, 0, 1), repeat=4):
            if all(d is None for d in destinations):
                continue
            for pattern in product((0, 1), repeat=3):
                model, rule = binary_model(destinations, pattern)
                row, = stimuli.plan(model, rule)['rows']
                expected = enumerate_words(destinations, pattern)
                if expected is None:
                    self.assertEqual(row['status'], 'unreachable_in_model')
                else:
                    self.assertEqual(tuple(e['inputs']['bit'] for e in row['path']), expected)
                    self.assertEqual(row['length'], len(expected))
                count += 1
        self.assertEqual(count, 640)

    def test_overlap_and_no_skipped_beats(self):
        model, rule = binary_model((0, 0, None, None), (0, 0, 1))
        model['states'] = [str(i) for i in range(5)]
        model['transitions'] = [{'from': str(i), 'to': str(i+1), 'inputs': {'bit': bit},
                                 'labels': {'bit': bit}} for i, bit in enumerate((0, 0, 0, 1))]
        row, = stimuli.plan(model, rule)['rows']
        self.assertEqual((row['setup'], row['length']), (1, 4))
        rule['steps'] = [{'bit': [i]} for i in (0, 1, 0)]
        model['transitions'][1]['inputs']['bit'] = model['transitions'][1]['labels']['bit'] = 1
        model['transitions'][2]['inputs']['bit'] = model['transitions'][2]['labels']['bit'] = 1
        model['transitions'][3]['inputs']['bit'] = model['transitions'][3]['labels']['bit'] = 0
        self.assertEqual(stimuli.plan(model, rule)['rows'][0]['status'], 'unreachable_in_model')

    def test_reachability_not_a_waiver(self):
        model, rule = demo.fifo()
        result = stimuli.plan(model, rule)
        blocked, ready = result['rows']
        self.assertEqual(blocked['reason'], 'model_exhausted')
        self.assertEqual((ready['length'], ready['setup']), (5, 2))
        self.assertEqual([e['inputs']['value'] for e in ready['path']], [1, 2, 9, 0, 0])
        self.assertEqual(result['required'], 2)
        self.assertFalse(result['ready_to_execute'])
        model['complete'] = False
        self.assertEqual(stimuli.plan(model, rule)['rows'][0]['reason'], 'incomplete_model')

    def test_bound_and_tie_break(self):
        model, rule = demo.storage()
        short = stimuli.plan(model, rule, limit=4)
        self.assertTrue(all(row['reason'] == 'depth_limit' for row in short['rows']))
        rows = stimuli.plan(model, rule, limit=5)['rows']
        self.assertEqual([row['length'] for row in rows], [5]*3)
        model['transitions'].reverse()
        self.assertEqual(rows, stimuli.plan(model, rule, limit=5)['rows'])
        for limit in (True, 0, 129):
            with self.assertRaises(ValueError):
                stimuli.plan(model, rule, limit=limit)

    def test_validate_model_before_search(self):
        original, rule = demo.fifo()
        for change in [dict(complete='yes'), dict(clock='other'), dict(source='raw/other/trace.json'),
                       dict(start='absent'), dict(states=['0','0']), dict(command='never'),
                       dict(transitions=original['transitions']*2)]:
            with self.assertRaises(ValueError):
                stimuli.plan(dict(original, **change), rule)
        for field, value in [('to','absent'), ('labels', {'op':'push', 'before':False, 'value':1}),
                             ('labels',{}), ('inputs',{'agrees':True}), ('inputs', {'op':'pop'})]:
            model = deepcopy(original)
            model['transitions'][0][field] = value
            with self.assertRaises(ValueError):
                stimuli.plan(model, rule)

    def test_measure_again_and_keep_failures(self):
        model, rule = demo.storage()
        segments = {}
        for row in stimuli.plan(model, rule)['rows'][1:]:
            segments[row['id']] = demo.storage_trace([e['inputs'] for e in row['path']], True)
        del segments['storage:3'][-1]['agrees']
        trace = dict(clock='operation', experiment_id='a', case_id='storage', segments=segments,
                     coverage_status='covered')
        def replan():
            return stimuli.plan(model, rule, experiment_id='a', case_id='storage', trace=trace)
        result = replan()
        self.assertEqual(result['failures'], ['storage:2'])
        self.assertEqual(result['missing_outputs'], ['storage:3'])
        self.assertEqual([r['id'] for r in result['rows']], ['storage:1'])
        self.assertEqual(result['observed_status'], 'fail')
        for key, value in [('clock','bad'), ('experiment_id','b'), ('coverage_status','partial')]:
            old, trace[key] = trace[key], value
            with self.assertRaises(ValueError):
                replan()
            trace[key] = old
        segments['storage:2'][-1]['tick'] = 6
        with self.assertRaises(ValueError):
            replan()

    def test_review_must_be_consistent(self):
        model, rule = demo.storage()
        rows = temporal.expand(rule)
        for row in rows:
            row['declared_by'] = []
        review = dict(status='design_only', ready_to_execute=False, required=3, declared=0,
                      draft_rule=rule, windows=rows, missing=deepcopy(rows), pending_bindings=[],
                      unbound_observations=['agrees'])
        self.assertEqual(stimuli.plan(model, {'review':review})['unbound_observations'], ['agrees'])
        review['missing'][0]['steps'][0]['size'] = 5
        with self.assertRaises(ValueError):
            stimuli.plan(model, review)

    def test_cli_and_replay(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)/'result'
            demo.run(out)
            fifo = out/'fifo'
            self.assertEqual(c.load_json(fifo/'control-result.json')['status'], 'inconclusive')
            self.assertEqual(c.load_json(fifo/'fault-result.json')['status'], 'fail')
            self.assertEqual(c.load_json(out/'storage/fault-result.json')['passed'], 2)
            cmd = [sys.executable, '-B', str(ROOT/'scripts/stimuli.py'), str(fifo/'model.json'),
                   str(fifo/'rule.json'), '--out', str(out/'new.json')]
            for code in (1, 2):
                run = subprocess.run(cmd, capture_output=True)
                self.assertEqual(run.returncode, code, run.stderr)
            self.assertEqual(c.load_json(out/'new.json'), c.load_json(fifo/'planned.json'))

    def test_previous_design_and_trace_yield_same_inputs(self):
        # Fixed review format; this tool itself does not import the optional C parser.
        model = c.load_json(ROOT/'examples/stimuli/threshold.json')
        rule = dict(kind='temporal', id='limit', source=model['source'], clock='cycle', expect={'agrees':True},
                    steps=[{'update':[True]}, {'update':[False, True], 'enabled':[True, False],
                                                'sample_vs_reference':['lt','eq','gt']}])
        rows = temporal.expand(rule)
        missing, segments = [], {}
        for row in rows:
            a, b = row['steps']
            if not b['update'] and b['sample_vs_reference'] == 'eq':
                row['declared_by'] = []
                missing.append(row)
            else:
                row['declared_by'] = ['previous']
                segments[row['id']] = [dict(a, tick=0), dict(b, tick=1, agrees=True)]
        review = dict(status='design_only', ready_to_execute=False, required=12, declared=10,
                      draft_rule=rule, windows=rows, missing=missing, pending_bindings=[],unbound_observations=[])
        old = dict(case_id='threshold', clock='cycle', experiment_id='e', coverage_status='covered', segments=segments)
        design = stimuli.plan(model, review)
        trace = stimuli.plan(model, rule, trace=old, experiment_id='e', case_id='threshold')
        self.assertEqual(trace['rows'], design['rows'])
        self.assertEqual(trace['counts'], {'planned':2})
        for row in trace['rows']:
            setting, sample = [e['inputs'] for e in row['path']]
            self.assertEqual((setting['value'], sample['value']), (5, 5))
            enabled = sample['enabled']
            observed = enabled and sample['value'] > setting['value']
            expected = enabled and sample['value'] >= setting['value']
            segments[row['id']] = [dict(update=True, tick=0), dict(update=False, tick=1, enabled=enabled,
                                        sample_vs_reference='eq', agrees=observed == expected)]
        measured = temporal.measure(rule, old, case_id='threshold', experiment_id='e')
        self.assertEqual((measured['reached'], measured['passed']), (12, 11))
