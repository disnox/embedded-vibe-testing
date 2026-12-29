import unittest
from examples.faults import experiment
from scripts.effectiveness import assess


class EffectTests(unittest.TestCase):
    def test_detects_three_faults_and_preserves_first_witness(self):
        report = assess(experiment())
        self.assertEqual(report['reference']['status'], 'clean')
        self.assertEqual(report['detected'], 3)
        self.assertTrue(report['all_detected'])
        for item in report['mutants'].values():
            self.assertNotEqual(item['expected'], item['actual'])
            self.assertIn(':', item['row_id'])

    def test_missing_upper_vector_reveals_survivor(self):
        report = assess(experiment(True))
        self.assertFalse(report['all_detected'])
        self.assertEqual(report['detected'], 2)
        self.assertEqual(report['mutants']['upper-exclusive']['status'], 'survived')

    def test_missing_outputs_and_errors_do_not_count(self):
        doc = experiment()
        doc['mutants']['lost-fault-input'] = {'error': 'unavailable'}
        doc['mutants']['unsafe-reenable']['outputs'].popitem()
        report = assess(doc)
        self.assertEqual(report['detected'], 1)
        self.assertEqual(report['mutants']['lost-fault-input']['status'], 'error')
        self.assertEqual(report['mutants']['unsafe-reenable']['status'], 'insufficient')

    def test_wrong_reference_and_empty_inputs_block(self):
        doc = experiment()
        doc['reference']['outputs']['CFG-01:1'] = 'inside'
        report = assess(doc)
        self.assertEqual(report['detected'], 0)
        self.assertEqual(report['reference']['status'], 'false_positive')
        empty = {'outputs': {}}
        report = assess(dict(source='spec', expected={}, reference=empty, mutants={'m': empty}))
        self.assertEqual(report['reference']['status'], 'insufficient')
        self.assertFalse(report['all_detected'])
