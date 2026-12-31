from pathlib import Path
import unittest

from scripts import case_packs, contract_v2 as c, temporal


ROOT = Path(__file__).resolve().parents[1]


class ResultOrigin(unittest.TestCase):
    def setUp(self):
        self.rules = c.load_json(ROOT/'examples/result-origin.json')
        self.segments = {}
        for action in ('cancel', 'error'):
            events = [('start-9', dict(produced=9)), ('advance', dict(committed=9)),
                      ('read', dict(used=9, fresh=True, value=17)), (action, {}),
                      ('read', dict(used=8, fresh=False, success=False)),
                      ('restart-10', {}), ('read', dict(used=10, value=23, fresh=True))]
            self.segments[action] = [dict(tick=i, input=k, **v) for i, (k, v) in enumerate(events)]

    def results(self):
        ids = dict(experiment_id='host', case_id='origin')
        trace = dict(**ids, clock='slot', coverage_status='covered', segments=self.segments)
        return {r['id']: temporal.measure(r, trace, **ids)['status'] for r in self.rules}

    def test_equal_value_cannot_mask_missing_execution_or_stale_read(self):
        self.assertEqual(set(self.results().values()), {'pass'})
        for tick, key, field in [(0, 'produce', 'produced'), (1, 'commit', 'committed'), (2, 'consume', 'used')]:
            frame = self.segments['error'][tick]
            frame[field] = 8
            self.assertEqual(self.results()[key], 'fail')
            del frame[field]
            self.assertEqual(self.results()[key], 'inconclusive')
            frame[field] = 9

    def test_recovery_and_cancel_are_required(self):
        self.segments['error'][4]['success'] = True
        self.segments['cancel'][6]['used'] = 9
        self.assertEqual(self.results()['abort'], 'fail')
        self.assertEqual(self.results()['recover'], 'fail')
        del self.segments['error']
        self.assertEqual(self.results()['abort'], 'inconclusive')

    def test_review_index_matches_current_templates(self):
        selected = case_packs.select(case_packs.load_packs())
        self.assertTrue({'common-result-origin', 'common-aborted-result'} <= selected.keys())
        self.assertEqual((ROOT/'references/catalog.md').read_text('utf8'),
                         case_packs.catalog_markdown(selected, case_packs.inventory(selected)))
