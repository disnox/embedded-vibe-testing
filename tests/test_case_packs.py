from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import case_packs as packs, contract_v2 as c, design, release, runner, test_library as lib

ROOT = Path(__file__).resolve().parents[1]
CID = 'common-tick-wrap'


class PackTests(unittest.TestCase):
    def setUp(self):
        self.catalog = packs.load_packs()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name)

    def cli(self, file, *args, code=0):
        proc = subprocess.run([sys.executable, '-B', '-X', 'utf8', ROOT / file, *args], cwd=self.dest,
                              capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
        return proc.stdout

    def test_discover_default_and_extend_without_registering_code(self):
        expected = {'common', 'motor', 'power', 'iot', 'protocol'}
        self.assertTrue(expected <= self.catalog.keys())
        self.assertGreaterEqual(len(self.catalog['common']['cases']), 100)
        doc = dict(id='lighting', revision=1, title='灯具', cases={'lighting-timer': self.catalog['common']['cases'][CID]})
        c.save_json(self.dest / 'lighting.json', doc)
        self.assertIn('lighting-timer', packs.select(packs.load_packs(self.dest)))
        doc['cases']['lighting-timer']['adapter'] = 'should-not-be-bundled'
        c.save_json(self.dest / 'lighting.json', doc, overwrite=True)
        with self.assertRaisesRegex(ValueError, 'project bindings'):
            packs.load_packs(self.dest)

    def test_all_templates_validate_and_remain_drafts(self):
        all_cases = packs.select(self.catalog)
        self.assertEqual(packs.inventory(all_cases)['issues'], [])
        data = packs.compose(all_cases)
        selected = []
        for sid in data['suites']:
            plan = lib.plan(data, sid)
            self.assertTrue(all(entry['status'] == 'blocked' for entry in plan['cases']))
            self.assertEqual(plan['draft_cases'], data['suites'][sid]['cases'])
            selected.extend(plan['draft_cases'])
        self.assertCountEqual(selected, list(data['cases']))

    def test_domain_additions_do_not_borrow_project_evidence(self):
        project = lib.load_library(ROOT / 'examples/release/library.json')
        for name in ('power', 'motor', 'iot', 'protocol'):
            with self.subTest(domain=name):
                domain = self.catalog[name]['cases']
                self.assertGreaterEqual(len(domain), 5)
                chosen = packs.select(self.catalog, names=['common', name])
                merged = packs.compose(chosen, project)
                self.assertEqual(len(merged['cases']), len(chosen) + len(project['cases']))
                for cid in domain:
                    case = merged['cases'][cid]
                    self.assertEqual(case['template_source']['pack'], name)
                    self.assertNotIn('adapter', case)
                    self.assertNotIn('requirements', case)
                    self.assertNotIn('artifacts', case)
                    self.assertTrue(case['pending_bindings'])
                self.assertEqual(lib.plan(project, 'protocol'), lib.plan(merged, 'protocol'))

    def test_topic_inventory_and_explicit_area_filter(self):
        common = packs.select(self.catalog, names=['common'])
        audit = packs.inventory(common)
        self.assertEqual(audit['issues'], [])
        self.assertTrue({'时间与调度', '低功耗', '外设与采集', '固件升级', '版本回归'} <= audit['areas'].keys())
        self.assertEqual(sum(audit['levels'].values()), len(common))
        rows = packs.select(self.catalog, names=['common'], areas=['低功耗', '外设与采集'])
        self.assertEqual({case['area'] for case in rows.values()}, {'低功耗', '外设与采集'})
        with self.assertRaisesRegex(ValueError, 'filtered areas'):
            packs.select(self.catalog, areas=['低功耗', '不存在的分类'])
        md = self.dest / 'review.md'
        report = self.cli('scripts/case_packs.py', 'audit', '--pack', 'common', '--area', '低功耗', '--md', md)
        self.assertEqual(c.parse_json(report)['count'], audit['areas']['低功耗'])
        self.assertEqual(md.read_text(encoding='utf-8').count('`common-'), audit['areas']['低功耗'])
        self.cli('scripts/case_packs.py', 'audit', '--pack', 'common', '--md', md, code=2)

    def test_editorial_audit_detects_copy_and_unsafe_board_template(self):
        rows = packs.select(self.catalog, ids=[CID, 'common-reset-safe'])
        rows['common-copy'] = dict(rows[CID], title='换个名字')
        rows['common-reset-safe'].update(cleanup=[], expected=[], requires=['read-status'])
        problems = [p['reason'] for p in packs.inventory(rows)['issues']]
        self.assertIn('missing cleanup', problems)
        self.assertIn('missing controlled bench capability', problems)
        self.assertIn('insufficient expected', problems)
        self.assertIn('duplicate failure_mode: ' + CID, problems)
        self.assertIn('duplicate procedure: ' + CID, problems)

    def test_filter_and_unknown_ids(self):
        result = packs.select(self.catalog, names=['protocol', 'motor'], level='host')
        self.assertTrue(result)
        self.assertTrue(all(v['level'] == 'host' and k.startswith(('motor-', 'protocol-')) for k, v in result.items()))
        for args in [dict(names=['unknown']), dict(names=['power'], ids=[CID]), dict(ids=['unlisted']),
                     dict(ids=[CID], level='board')]:
            with self.assertRaises(ValueError):
                packs.select(self.catalog, **args)

    def test_merge_preserves_project_and_rejects_conflicts(self):
        project = lib.load_library(lib.BUILTIN_LIBRARY)
        before = deepcopy(project)
        templates = packs.select(self.catalog, names=['common', 'power', 'protocol', 'iot'])
        merged = packs.compose(templates, project)
        self.assertEqual(project, before)
        self.assertEqual(len(merged['cases']), len(project['cases']) + len(templates))
        self.assertEqual(packs.compose(templates, merged), merged)
        merged['cases'][CID]['title'] = 'project override'
        with self.assertRaisesRegex(ValueError, 'project case differs'):
            packs.compose(templates, merged)
        project['profiles']['draft-host'] = project['profiles']['host-test']
        with self.assertRaisesRegex(ValueError, 'profile conflict'):
            packs.compose(templates, project)

    def test_cli_defaults_to_common_and_never_overwrites(self):
        out = self.dest / 'project.json'
        cmd = 'scripts/case_packs.py'
        self.cli(cmd, 'compose', '--out', out)
        self.assertEqual(lib.load_library(out)['cases'].keys(), self.catalog['common']['cases'].keys())
        original = out.read_bytes()
        self.cli(cmd, 'compose', '--pack', 'power', '--base', out, '--out', out, code=2)
        self.assertEqual(out.read_bytes(), original)
        self.cli('scripts/test_library.py', 'plan', out, '--suite', 'draft-common-host', code=1)
        self.assertEqual(c.parse_json(self.cli(cmd, 'list', '--case', CID, '--full'))['count'], 1)

    def test_capability_alone_cannot_promote_template(self):
        library = packs.compose(packs.select(self.catalog, ids=[CID]))
        case = library['cases'][CID]
        case.update(adapter='timer', requirements=['REQ'], criteria=[dict(id='rc', kind='exit_code', eq=0)])
        library['profiles']['draft-host']['capabilities'] = ['run-host-tests']
        req = dict(id='REQ', title='timer', level='host', conditions={'width': 8}, criteria=case['criteria'])
        solution = design.design_from_requirements({'requirements': [req]}, library)
        self.assertFalse(solution['ready_to_execute'])
        plan = solution['plans_by_layer']['host']
        self.assertEqual(plan.pop('draft_cases'), [CID])
        exp = runner.init_experiment(self.dest / 'exp', experiment_id='e', plan=plan, baseline={'git_head': 'ab12345'},
                                     conditions={'width': 8}, remaining_validation=[])
        with self.assertRaisesRegex(ValueError, 'draft cases'):
            runner.run_experiment(exp, adapters={})
        scope = dict(version=2, open_issues=[], targets={'host': dict(level='host', baseline={'git_head': 'ab12345'},
                     conditions={'width': 8})}, requirements=[dict(req, source='spec', checks={'host': [CID]})])
        report = release.audit(scope, library)
        self.assertTrue(report['checks'][0]['gaps'][0].startswith('pending template'))

    def test_timer_example_detects_only_wrap_fault(self):
        for name, flags, expected in [('good', [], 'pass'), ('broken', ['--broken'], 'fail')]:
            out = self.dest / name
            self.cli('examples/tick_wrap.py', out, *flags, code=int(expected == 'fail'))
            checks = c.load_json(out / 'experiment/results.json')['cases'][0]['criteria']
            self.assertEqual([r['status'] for r in checks], ['pass', expected])
            self.assertEqual(c.load_json(out / 'gate.json')['checks'][0]['status'], expected)
            self.assertEqual(lib.load_library(out / 'library.json')['cases'][CID]['template_source']['case_id'], CID)
