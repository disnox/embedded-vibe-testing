"""No devices or external commands: only a mock adapter with synthetic board metadata."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import contract_v2 as c, runner, session


class BoardCycle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'B'
        self.retry = self.root.parent / 'retry'
        cases = [dict(case_id=name, status='eligible', missing_capabilities=[], level_matches=True,
                      definition=dict(title=name, level='board', adapter='fixture', requires=['capture'],
                                      observations=['stdout-log'], expected=['sample'])) for name in ('first', 'next')]
        plan = dict(version=2, profile_id='fixture', profile=dict(level='board', capabilities=['capture']), cases=cases)
        self.base = dict(board_id='synthetic-A', firmware_commit='abcdef1', firmware_sha256='a' * 64)
        runner.init_experiment(self.root, experiment_id='B', plan=plan, baseline=self.base,
                               conditions={}, remaining_validation=[], retest_budget=2)
        self.adapters = {'fixture': {'command': ['mock-{case_id}'], 'cleanup': ['mock-cleanup']}}
        self.good = (0, 'sample', '', False)
        self.timeout = (124, '', '', True)
        fake = patch.object(runner, '_run_subprocess', return_value=self.good)
        self.run_mock = fake.start()
        self.addCleanup(fake.stop)

    def run_cases(self, **kwargs):
        return runner.run_experiment(self.root, adapters=self.adapters, **kwargs)

    def checkpoint(self):
        return c.load_json(self.root / 'checkpoint.json')

    def test_normal_resume_only_runs_remaining_case(self):
        self.run_cases(stop_after=1)
        cp = self.checkpoint()
        with self.assertRaisesRegex(ValueError, 'session resume'):
            self.run_cases()
        out, rc = session.resume_experiment(self.root, baseline=cp['baseline'], owner=cp['owner'],
                                            revision=cp['revision'], adapters=self.adapters)
        self.assertEqual((rc, out['verdict']), (0, 'pass'))
        self.assertEqual([v.args[0][0] for v in self.run_mock.call_args_list],
                         ['mock-first', 'mock-cleanup', 'mock-next', 'mock-cleanup'])
        self.assertEqual(c.verify_experiment(self.root)[1], 0)

    def test_interrupted_setup_still_cleans_up_and_leaves_marker(self):
        self.adapters['fixture']['setup'] = ['mock-setup']
        self.run_mock.side_effect = [KeyboardInterrupt, self.good]
        with self.assertRaises(KeyboardInterrupt):
            self.run_cases()
        self.assertEqual([x.args[0][0] for x in self.run_mock.call_args_list], ['mock-setup', 'mock-cleanup'])
        self.assertEqual(self.checkpoint()['operations'][-1]['state'], 'pending')

    def test_stale_identity_or_other_writer_cannot_dispatch(self):
        cp = self.checkpoint()
        with self.assertRaisesRegex(ValueError, 'checkpoint changed'):
            self.run_cases(resume_identity=(cp['baseline'], cp['owner'], 99))
        (self.root / '.runner.lock').touch()
        with self.assertRaisesRegex(ValueError, 'busy'):
            self.run_cases()
        self.run_mock.assert_not_called()

    def test_unexpected_exit_stops_but_declared_negative_case_can_continue(self):
        plan = c.load_json(self.root / 'plan.json')
        plan['cases'][0]['definition']['criteria'] = [dict(id='rejected', kind='exit_code', eq=3)]
        c.save_json(self.root / 'plan.json', plan, overwrite=True)
        self.run_mock.side_effect = [(3, 'rejected', '', False), self.good, (1, '', '', False), self.good]
        out = self.run_cases()
        self.assertEqual([row['status'] for row in out['cases']], ['pass', 'fail'])
        self.assertEqual(self.checkpoint()['state'], 'blocked')
        with self.assertRaisesRegex(ValueError, 'unconfirmed'):
            session.create_retest(self.root, self.retry, include_fail=True)

    def test_foreign_or_mutated_checkpoint_and_observations_stop_before_dispatch(self):
        cp = self.checkpoint()
        for change in [dict(experiment_id='other'), dict(baseline='b' * 64), dict(state='blocked'),
                       dict(operations=[dict(id='first:execute', intent='test', state='confirmed', receipt='ok')])]:
            c.save_json(self.root / 'checkpoint.json', dict(cp, **change), overwrite=True)
            with self.assertRaises(ValueError):
                self.run_cases()
        c.save_json(self.root / 'checkpoint.json', cp, overwrite=True)
        meta = c.load_json(self.root / 'experiment.json')
        c.save_json(self.root / 'experiment.json', dict(meta, allowed_observations=['other']), overwrite=True)
        with self.assertRaisesRegex(ValueError, 'allowed_observations'):
            self.run_cases()
        self.run_mock.assert_not_called()

    def test_parent_evidence_and_cleanup_receipts_must_be_intact(self):
        self.run_mock.return_value = (0, '', '', False)
        self.run_cases()
        cp = self.checkpoint()
        c.save_json(self.root / 'checkpoint.json', dict(cp, operations=cp['operations'][:-1]), overwrite=True)
        with self.assertRaisesRegex(ValueError, 'cleanup receipt'):
            session.create_retest(self.root, self.retry)
        c.save_json(self.root / 'checkpoint.json', cp, overwrite=True)
        (self.root / 'raw/first/output.log').write_text('changed', encoding='utf-8')
        with self.assertRaises(ValueError):
            session.create_retest(self.root, self.retry)
        self.assertFalse(self.retry.exists())

    def test_level_drift_cannot_bypass_board_retest_checks(self):
        self.run_mock.side_effect = [self.timeout, self.good]
        self.run_cases()
        meta = c.load_json(self.root / 'experiment.json')
        c.save_json(self.root / 'experiment.json', dict(meta, level='host'), overwrite=True)
        with self.assertRaisesRegex(ValueError, 'level mismatch'):
            session.create_retest(self.root, self.retry)
        self.assertFalse(self.retry.exists())

    def test_interruption_latches_before_dispatch(self):
        self.run_mock.side_effect = [KeyboardInterrupt, self.good]
        with self.assertRaises(KeyboardInterrupt):
            self.run_cases()
        self.assertEqual(self.checkpoint()['operations'][-1]['state'], 'pending')
        with self.assertRaisesRegex(ValueError, 'unconfirmed'):
            self.run_cases()
        self.assertEqual(self.run_mock.call_count, 2)

    def test_timeout_stops_batch_and_prevents_retest_bypass(self):
        self.run_mock.side_effect = [self.timeout, self.good, self.good, self.good]
        result = self.run_cases()
        self.assertEqual([v['status'] for v in result['cases']], ['inconclusive', 'not_run'])
        self.assertEqual(self.run_mock.call_count, 2)
        self.assertEqual(self.checkpoint()['pending_cases'], ['next'])
        with self.assertRaisesRegex(ValueError, 'unconfirmed'):
            session.create_retest(self.root, self.retry)
        self.assertFalse(self.retry.exists())

    def test_cleanup_failure_does_not_authorize_retry(self):
        self.run_mock.side_effect = [self.good, self.timeout]
        self.run_cases()
        with self.assertRaisesRegex(ValueError, 'unconfirmed'):
            session.create_retest(self.root, self.retry)

    def test_setup_failure_stops_before_next_case(self):
        self.adapters['fixture']['setup'] = ['mock-setup']
        self.run_mock.side_effect = [(1, '', 'fault', False), self.good] + [self.good] * 3
        self.assertEqual(self.run_cases()['cases'][1]['status'], 'not_run')
        self.assertEqual(self.run_mock.call_count, 2)

    def test_scope_and_budget_cannot_drift_in_retest(self):
        self.run_mock.return_value = (0, '', '', False)  # missing observation, command did finish
        self.assertEqual(self.run_cases()['verdict'], 'inconclusive')
        for change in (dict(new_baseline=dict(self.base, board_id='other')), dict(retest_budget=3),
                       dict(retest_budget=True)):
            with self.assertRaises(ValueError):
                session.create_retest(self.root, self.retry, **change)
            self.assertFalse(self.retry.exists())
        updated = dict(self.base, firmware_sha256='b' * 64)
        session.create_retest(self.root, self.retry, new_baseline=updated)
        self.assertEqual(c.load_json(self.retry / 'experiment.json')['baseline'], updated)
        self.assertEqual(self.run_mock.call_count, 4)  # preparing a retest never executes it

    def test_refuse_duplicate_or_reordered_queue(self):
        cp = self.checkpoint()
        for pending in (['first', 'first'], ['next', 'first']):
            c.save_json(self.root / 'checkpoint.json', dict(cp, pending_cases=pending), overwrite=True)
            with self.assertRaises(ValueError):
                self.run_cases()
        self.run_mock.assert_not_called()
