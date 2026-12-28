from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import contract_v2 as c, design, matrix, release, runner, test_library as lib


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'examples/release'
CID = 'distinct-endpoints'


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.library = lib.load_library(EXAMPLE / 'library.json')
        self.scope = c.load_json(EXAMPLE / 'scope.json')
        self.case = self.library['cases'][CID]
        self.target = self.scope['targets']['host-a']
        self.req = self.scope['requirements'][0]

    def run_case(self, name='host', *, positive=127, remaining=(), parent=None, command=None,
                 cleanup=None, baseline=None, conditions=None, plan=None):
        pl = plan or lib.plan(self.library, 'protocol')
        root = runner.init_experiment(self.root / name, experiment_id=name, plan=pl,
                                      baseline=baseline or self.target['baseline'], retest_of=parent,
                                      conditions=conditions or self.target['conditions'], remaining_validation=remaining)
        adapter = {'command': command or [sys.executable, '-c', 'from pathlib import Path; import json,sys; '
                   f'Path(sys.argv[1]).write_text(json.dumps(dict(negative=128, positive={positive})))',
                   '{case_dir}/codes.json']}
        if cleanup:
            adapter['cleanup'] = cleanup
        runner.run_experiment(root, adapters={'encode': adapter})
        c.verify_verification(root)
        return root

    def gate(self, *paths):
        return release.audit(self.scope, self.library, paths)

    def test_inventory_lists_missing_draft_and_unrun_separately(self):
        self.req['checks']['host-a'].extend(['missing', 'draft'])
        self.library['cases']['draft'] = dict(self.case, criteria=[])
        self.scope['targets']['bench'] = {'level': 'board', 'baseline': None, 'conditions': None}
        self.scope['requirements'].append(dict(self.req, id='no-tests', checks={}))
        report = self.gate()
        self.assertEqual(report['verdict'], 'blocked')
        self.assertEqual(report['total'], 3)
        rows = {row['case_id']: row for row in report['checks']}
        self.assertEqual(rows[CID]['status'], 'not_run')
        self.assertIn('missing case', rows['missing']['gaps'])
        self.assertIn('needs adapter and criteria', rows['draft']['gaps'])
        self.assertIn('no-tests: no checks defined', report['blockers'])
        self.assertIn('bench: unpinned baseline or conditions', report['blockers'])

    def test_success_and_cli_exit_codes(self):
        path = self.run_case()
        self.assertEqual(self.gate(path)['verdict'], 'pass')
        cmd = [sys.executable, '-B', '-X', 'utf8', str(ROOT / 'scripts/release.py'),
               str(EXAMPLE / 'scope.json'), str(EXAMPLE / 'library.json')]
        for args, code in [([], 1), ([path], 0), ([path, path], 2)]:
            out = subprocess.run(cmd + args, capture_output=True)
            self.assertEqual(out.returncode, code, out.stderr)

    def test_block_open_issue_unassigned_target_and_extra_required_level(self):
        path = self.run_case()
        self.scope['open_issues'] = ['unresolved behavior']
        self.assertEqual(self.gate(path)['verdict'], 'blocked')
        self.scope['open_issues'] = []
        self.scope['targets']['board-a'] = dict(level='board', baseline=dict(board_id='A',
            firmware_commit='abcdef1', firmware_sha256='1' * 64), conditions={'variant': 'A'})
        self.assertEqual(self.gate(path)['verdict'], 'blocked')
        self.req['checks']['board-a'] = [CID]
        self.assertIn('wrong level', self.gate(path)['checks'][0]['gaps'])

    def test_old_commit_wrong_conditions_and_changed_board_image_never_count(self):
        for path in (self.run_case('old', baseline={'git_head': '1234567'}),
                     self.run_case('other', conditions={'variant': 'B'})):
            self.assertEqual(self.gate(path)['passed'], 0)
        self.library['profiles']['offline']['level'] = self.case['level'] = self.target['level'] = 'board'
        self.target['baseline'] = dict(board_id='A', firmware_commit='abcdef1', firmware_sha256='1' * 64)
        path = self.run_case('board')  # synthetic metadata only
        self.assertEqual(self.gate(path)['verdict'], 'pass')
        self.target['baseline']['firmware_sha256'] = '2' * 64
        self.assertEqual(self.gate(path)['verdict'], 'blocked')

    def test_definition_drift_remaining_work_and_unlinked_retest(self):
        for path in [self.run_case('open', remaining=['board required']), self.run_case('retry', parent='absent')]:
            self.assertEqual(self.gate(path)['verdict'], 'blocked')
        path = self.run_case()
        self.case['steps'].append('new scenario')
        self.assertIn('host: case definition changed', self.gate(path)['checks'][0]['gaps'])

    def test_unresolved_condition_and_design_drift(self):
        self.target['conditions'] = {'variant': 'TBD'}
        self.assertEqual(self.gate(self.run_case())['verdict'], 'blocked')
        plan = lib.plan(self.library, 'protocol')
        plan['requirements'] = [dict(self.req, conditions={'variant': 'A'})]
        with self.assertRaisesRegex(ValueError, 'conditions differ'):
            self.run_case('drift', plan=plan, conditions={'variant': 'B'})

    def test_replay_criteria_and_reject_tampered_evidence(self):
        path = self.run_case()
        result = c.load_json(path / 'results.json')
        result['cases'][0]['criteria'] = []
        c.save_json(path / 'results.json', result, overwrite=True)
        self.assertEqual(self.gate(path)['verdict'], 'blocked')
        (path / 'raw' / CID / 'codes.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            self.gate(path)

    def test_failure_survives_pass_in_both_orders(self):
        failed = self.run_case('bad', positive=128)
        passed = self.run_case('good', parent='bad')
        for paths in [(failed, passed), (passed, failed)]:
            report = self.gate(*paths)
            self.assertEqual(report['verdict'], 'blocked')
            self.assertIn('flaky', report['checks'][0]['gaps'])
            self.assertEqual(matrix.build_matrix(paths)['verdict'], 'fail')

    def test_requirement_cannot_leak_across_versions(self):
        old = self.run_case('old', baseline={'git_head': '1234567'})
        self.case['requirements'] = ['OTHER']
        latest = self.run_case()
        report = matrix.build_matrix([old, latest], requirements_spec=self.scope)
        self.assertEqual(report['requirement_coverage']['uncovered_ids'], ['REQ-ENDPOINT'])
        self.assertEqual(report['verdict'], 'inconclusive')
        self.assertEqual(self.gate(latest)['verdict'], 'blocked')

    def test_log_alone_is_not_a_physical_measurement(self):
        self.case.pop('artifacts')
        self.case['criteria'] = [{'id': 'rc', 'kind': 'exit_code', 'eq': 0}]
        path = self.run_case(command=[sys.executable, '-c', "print('ok')"])
        self.assertEqual(self.gate(path)['checks'][0]['status'], 'inconclusive')
        self.assertEqual(c.load_json(path / 'results.json')['cases'][0]['evidence'][0]['observations'], [])

    def test_cleanup_missing_failed_or_coverage_missing(self):
        self.case['cleanup'] = ['restore']
        self.assertEqual(self.gate(self.run_case('missing'))['checks'][0]['status'], 'blocked')
        path = self.run_case('broken', cleanup=[sys.executable, '-c', 'raise SystemExit(1)'])
        self.assertEqual(self.gate(path)['checks'][0]['status'], 'inconclusive')
        with self.assertRaisesRegex(ValueError, 'unconfirmed'):
            runner.run_experiment(path, adapters={})
        self.case.update(cleanup=[], window_s=[0, 1])
        self.assertEqual(self.gate(self.run_case('window'))['checks'][0]['status'], 'inconclusive')

    def test_design_binding_drafts_capabilities_and_collisions(self):
        req = dict(id='NEW', title='new', level='host', observations=['endpoint-codes'],
                   conditions={'variant': 'A'}, criteria=self.case['criteria'])
        out = design.design_from_requirements({'requirements': [req]}, self.library)
        self.assertFalse(out['ready_to_execute'])
        self.assertEqual(out['reused_cases'], [])
        with self.assertRaisesRegex(ValueError, 'promote draft'):
            self.run_case(plan=out['plans_by_layer']['host'])
        with self.assertRaisesRegex(ValueError, 'collision'):
            design.design_from_requirements({'requirements': [req, dict(req, id='new')]}, self.library)
        before = deepcopy(self.library)
        req['id'] = self.req['id']
        self.assertTrue(design.design_from_requirements({'requirements': [req]}, self.library)['ready_to_execute'])
        blocked = design.design_from_requirements({'requirements': [req]}, self.library, available_capabilities=set())
        self.assertFalse(blocked['ready_to_execute'])
        self.assertEqual(self.library, before)
