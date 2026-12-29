from itertools import product, combinations
from pathlib import Path
import unittest

from scripts import vectors, contract_v2 as c


class VectorTests(unittest.TestCase):
    def setUp(self):
        self.spec = c.load_json(Path(__file__).resolve().parents[1] / 'examples/vectors.json')
        self.bound, self.table, self.pair, self.seq = self.spec['designs']

    def test_deterministic_draft_and_source(self):
        report = vectors.generate(self.spec)
        self.assertEqual(vectors.generate(self.spec), report)
        self.assertFalse(report['ready_to_execute'])
        rows = [r for design in report['designs'].values() for r in design['rows']]
        self.assertEqual(len({r['row_id'] for r in rows}), report['count'])
        for item in self.spec['designs']:
            design = report['designs'][item['id']]
            self.assertEqual(design['source'], item['source'])
            self.assertEqual(design['template_source']['case_id'], item['template'])

    def test_integer_bounds_and_singleton(self):
        rows, _ = vectors.boundary(self.bound)
        self.assertEqual([x['inputs']['gain'] for x in rows], [-1, 0, 1, 4, 7, 8, 9])
        rows, _ = vectors.boundary(dict(self.bound, min=-2, max=-2, step=2))
        self.assertEqual([r['partition'] for r in rows], ['outside', 'inside', 'outside'])
        for change in [dict(step=0), dict(min=9), dict(step=3), dict(unit='TBD'), dict(max=True)]:
            with self.assertRaises(ValueError):
                vectors.boundary(dict(self.bound, **change))

    def test_independent_all_pairs_oracle(self):
        rows, stats = vectors.factor_rows(self.pair)
        keys = list(self.pair['factors'])
        legal = [dict(zip(keys, row)) for row in product(*self.pair['factors'].values())
                 if not (row[0]=='eco' and row[1]=='high')]
        self.assertTrue(all(r['inputs'] in legal for r in rows))
        self.assertLess(len(rows), len(legal))
        count = 0
        for i, j in combinations(keys, 2):
            expected = {(r[i], r[j]) for r in legal}
            self.assertEqual(expected, {(r['inputs'][i], r['inputs'][j]) for r in rows})
            count += len(expected)
        self.assertEqual(stats['feasible_pairs'], count)

    def test_decisions_and_conflicts(self):
        rows, _ = vectors.factor_rows(self.table)
        for row in rows:
            x = row['inputs']
            self.assertEqual(row['expected'], 'inhibit' if x['fault']=='yes' else ('run' if x['ready']=='yes' else 'wait'))
        rules = self.table['rules']
        for bad in [rules[:-1], rules+rules[:1], [{'when':{'unknown':'yes'},'expected':'wait'}]]:
            with self.assertRaises(ValueError):
                vectors.factor_rows(dict(self.table, rules=bad))

    def test_paths_and_ambiguous_or_unreachable_states(self):
        paths, stats = vectors.sequences(self.seq)
        self.assertEqual(stats, dict(depth=3, transitions=6, paths=10))
        cases = {tuple(r['events']):r['expected_states'] for r in paths}
        self.assertEqual(cases[('enable','trip','enable')], ['idle','run','fault','fault'])
        self.assertEqual(cases[('enable','trip','clear')][-1], 'idle')
        for extra in [['idle','enable','fault'], ['unknown','stop','idle']]:
            with self.assertRaises(ValueError):
                vectors.sequences(dict(self.seq, transitions=self.seq['transitions']+[extra]))
        with self.assertRaisesRegex(ValueError,'beyond depth'):
            vectors.sequences(dict(self.seq, depth=1))

    def test_budgets_and_unsupported_constraints_fail_closed(self):
        for item in [dict(self.pair, factors={str(i):list('abc') for i in range(9)}),
                     dict(self.seq, depth=12), dict(self.pair, exclusions=[]),
                     dict(self.table, source='?'),dict(self.pair, template='unknown')]:
            with self.assertRaises(ValueError):
                vectors.generate({'designs':[item]})
