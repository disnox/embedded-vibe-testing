import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import case_packs, suggest, test_library

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'examples/fixture'


class SuggestTests(unittest.TestCase):
    def test_locations_and_unmatched_function(self):
        report = suggest.scan(FIXTURE, ['app.c', 'board.conf'], ['adc', 'can', 'positioning'])
        self.assertEqual(report['unmatched_features'], ['positioning'])
        self.assertEqual(set(report['signals']), {'adc', 'can', 'tick'})
        self.assertEqual(report['signals']['adc']['line'], 3)
        self.assertEqual(report['signals']['can']['file'], 'app.c')
        self.assertFalse(report['ready_to_execute'])
        self.assertNotIn('protocol-frame-boundary', report['proposed_ids'])
        self.assertNotIn('HAL_ADC1_Start', json.dumps(report))

    def test_no_comments_literals_or_explicitly_disabled_flags(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / 'config.h'
            src.write_text('/* ADC\nSPI */\n#define CONFIG_UART 0U\n// PWM\nchar *s="MQTT";\nint broadcast;\n#undef DMA\n')
            before = src.read_bytes()
            report = suggest.scan(d, ['config.h'])
            self.assertEqual(report['proposed_ids'], [])
            self.assertEqual(before, src.read_bytes())
            self.assertEqual(list(Path(d).iterdir()), [src])

    def test_confined_inputs_and_report(self):
        with self.assertRaises(ValueError):
            suggest.scan(FIXTURE, ['../tick_wrap.py'])
        with self.assertRaises(ValueError):
            suggest.scan(ROOT, ['examples/tick_wrap.py'])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'board.conf'
            path.write_text('CONFIG_MQTT=y\n')
            target = Path(d) / 'report.json'
            cmd = [sys.executable, '-B', str(ROOT/'scripts/suggest.py'), d, 'board.conf', '--out', str(target)]
            proc = subprocess.run(cmd, capture_output=True)
            self.assertEqual(proc.returncode, 2)
            self.assertFalse(target.exists())

    def test_reviewed_subset_stays_draft(self):
        catalog = case_packs.load_packs()
        self.assertTrue(all(set(ids) <= set(case_packs.select(catalog)) for ids in suggest.RULES.values()))
        report = suggest.scan(FIXTURE, ['app.c'])
        chosen = ['common-tick-wrap']
        self.assertTrue(set(chosen) <= set(report['proposed_ids']))
        data = case_packs.compose(case_packs.select(catalog, ids=chosen))
        self.assertEqual(test_library.plan(data, 'draft-common-host')['draft_cases'], chosen)
