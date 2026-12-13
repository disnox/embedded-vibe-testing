import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import test_library as t


class Planning(unittest.TestCase):
    def setUp(self):
        self.library = t.load_library(t.BUILTIN_LIBRARY)

    def test_bundled_suites(self):
        original = copy.deepcopy(self.library)
        selected = set()
        for suite in self.library['suites']:
            plan = t.plan(self.library, suite)
            t.check_interop(plan)
            selected.update(c['case_id'] for c in plan['cases'])
        self.assertEqual(selected, set(self.library['cases']))
        self.assertEqual(self.library, original)

    def test_selected_only(self):
        self.library['cases']['boot-status'].pop('observations')
        t.check_interop(t.plan(self.library, 'host-smoke'))
        with self.assertRaisesRegex(ValueError, 'boot-status'):
            t.check_interop(t.plan(self.library, 'board-smoke'))

    def test_invalid_declarations(self):
        for update in (dict(observations=[]), dict(observations=['x','x']), dict(window_s=[1,0]),
                       dict(window_s=[False,1]), dict(clock=' ')):
            plan = t.plan(copy.deepcopy(self.library), 'host-smoke')
            plan['cases'][0]['definition'].update(update)
            with self.subTest(update=update), self.assertRaises(ValueError):
                t.check_interop(plan)

    def test_legacy_cli_and_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'old.json'
            self.library['cases']['host-unit-smoke'].pop('observations')
            path.write_text(json.dumps(self.library), encoding='utf-8')
            cmd = [sys.executable,'-B',t.__file__,'plan',path]
            for args, expected in [(['--suite','host-smoke'],0), (['--suite','host-smoke','--interop'],2),
                                   (['--case','boot-status','--profile','host-test','--interop'],1)]:
                proc = subprocess.run(cmd+args, capture_output=True, timeout=10)
                self.assertEqual(proc.returncode, expected, proc.stderr)
