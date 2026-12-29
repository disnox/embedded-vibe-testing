from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import contract_v2 as c, design, release, runner, temporal, test_library as lib
from examples.temporal import demo


class TemporalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.scope, self.library = demo.inputs()
        self.case = self.library['cases']['stream']
        self.rule = self.case['criteria'][0]
        demo.capture('normal', self.root/'sample.json', 'E', 'stream')
        self.trace = c.load_json(self.root/'sample.json')
        self.segments = self.trace['segments']

    def check(self):
        return temporal.measure(self.rule, self.trace, experiment_id='E', case_id='stream')

    def test_draft_is_not_a_pass_and_never_overwrites(self):
        out = self.root/'out.json'
        cmd = [sys.executable, '-B', str(demo.HERE.parents[1]/'scripts/temporal.py'),
               str(demo.HERE/'rule.json'), '--out', str(out)]
        subprocess.run(cmd, check=True, capture_output=True)
        draft = c.load_json(out)
        self.assertFalse(draft['ready_to_execute'])
        self.assertEqual(draft['windows'], temporal.expand(self.rule))
        self.assertEqual(len(draft['windows']), 4)
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)

    def test_reject_empty_unknown_duplicate_ambiguous_and_oversized(self):
        for change in [dict(steps=[]), dict(extra=1), dict(expect={}), dict(expect={'action':'hold'}),
                       dict(steps=[{'a': [1, True]}]), dict(steps=[{'a':[0, 0]}]),
                       dict(steps=[{'a':list(range(17)), 'b':list(range(16))}])]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                temporal.expand(dict(self.rule, **change))

    def test_no_join_across_segments_even_with_adjacent_ticks(self):
        start, end = self.segments.pop('hold-high')
        self.segments.update(a=[start], b=[end])
        result = self.check()
        self.assertEqual((result['reached'], result['passed'], result['status']), (3, 3, 'inconclusive'))

    def test_later_mismatch_is_not_hidden_by_a_pass_or_missing_field(self):
        self.segments['repeat'] = deepcopy(self.segments['hold-high'])
        self.segments['repeat'][1]['seq_delta'] = 2
        del self.segments['rewrite-high'][1]['seq_delta']
        result = self.check()
        self.assertEqual(result['status'], 'fail')
        row = next(r for r in result['rows'] if r['failures'])
        self.assertEqual((row['hits'], row['checked'], row['counterexample']['tick']), (2, 2, 101))
        self.assertEqual(row['counterexample']['segment'], 'repeat')

    def test_missing_output_is_not_zero_and_true_is_not_one(self):
        for value in [None, True, 1.0, '1']:
            self.segments['hold-high'][1]['seq_delta'] = value
            result = self.check()
            self.assertEqual((result['status'], result['reached'], result['passed']), ('inconclusive', 4, 3))
            self.assertEqual(result['rows'][1]['missing']['fields'], ['seq_delta'])

    def test_multiple_ticks_and_write_zero_is_not_hold(self):
        self.rule.update(steps=[dict(write=[True]),dict(write=[False]),dict(position=[0])], expect=dict(trim=0))
        self.trace['segments'] = {'x':[dict(tick=0, write=True),dict(tick=1,write=True),dict(tick=2,position=0,trim=0)]}
        self.assertEqual(self.check()['status'], 'inconclusive')
        self.trace['segments']['x'][1]['write'] = False
        self.assertEqual(self.check()['status'], 'pass')

    def test_invalid_capture_and_foreign_identity_cannot_pass(self):
        c.save_json(self.root/'experiment.json', dict(experiment_id='E'))
        for patch in [dict(clock='other'),dict(case_id='other'),dict(experiment_id='old'),
                      dict(coverage_status='partial'),dict(segments={})]:
            c.save_json(self.root/self.rule['source'], dict(self.trace, **patch), overwrite=True)
            self.assertEqual(temporal.assess(self.root, self.rule, 'stream')['status'], 'inconclusive')
        for tick in [None, 99, 100, 102, True]:
            self.segments['hold-high'][1]['tick'] = tick
            with self.assertRaises(ValueError):
                self.check()

    def test_preflight_before_commands_and_design_unbound(self):
        plan = lib.plan(self.library, 'sensor')
        with self.assertRaisesRegex(ValueError, 'allowed_observations'):
            runner.init_experiment(self.root/'denied', experiment_id='E', plan=plan, baseline={'git_head':'abcd123'},
                                   conditions={}, remaining_validation=[], allowed_observations=['seq'])
        self.assertFalse((self.root/'denied').exists())
        req = dict(id='NEW', title='NEW', conditions={'rate':100}, criteria=[self.rule], observations=['other'])
        spec = design.design_from_requirements(dict(requirements=[req]), self.library)
        self.assertFalse(spec['ready_to_execute'])
        self.assertTrue(spec['draft_cases'])
        for change in [dict(artifacts=[]), dict(clock='other')]:
            with self.assertRaises(ValueError):
                lib.plan(dict(self.library, cases={'stream':dict(self.case, **change)}), 'sensor')

    def test_handoff_runner_and_replay(self):
        for mode, expected in [('normal','pass'),('dropped','fail'),('gap','inconclusive'),
                               ('backlog','inconclusive'),('unreached','inconclusive')]:
            self.assertEqual(demo.run(self.root, mode), (expected, 'pass' if mode == 'normal' else 'blocked'))
        root = self.root/'normal'
        debug = c.load_json(root/'handoff/debug_request.json')['cases'][0]
        self.assertEqual(debug['temporal'][0]['required'], 4)
        self.assertEqual(c.load_json(root/'handoff/analysis_request.json')['cases'][0]['criteria'], [self.rule])
        data = c.load_json(root/'results.json')
        data['cases'][0]['criteria'][0]['temporal']['reached'] = 99
        c.save_json(root/'results.json', data, overwrite=True)
        self.assertEqual(release.audit(self.scope, self.library, [root])['verdict'], 'blocked')
        c.save_json(root/self.rule['source'], self.trace, overwrite=True)
        with self.assertRaises(ValueError):
            release.audit(self.scope, self.library, [root])
