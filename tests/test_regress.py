import unittest
from scripts import regress as r


class Criteria(unittest.TestCase):
    def setUp(self):
        self.rule = dict(id='guard',metric=['i','rms'],field='delta',max=0,unit='A')
        self.pair = dict(comparable=True,candidate=dict(units={'i':'A'}),metrics={'i':{'rms':{'delta':.1}}})

    def test_limits(self):
        self.assertEqual(r.assess(self.pair,self.rule)['status'],'fail')
        self.assertEqual(r.assess(self.pair,dict(self.rule,max=.1))['status'],'pass')
        for change in [dict(unit='mA'),dict(metric=['j','rms']),dict(field='relative_pct',unit='%')]:
            self.assertEqual(r.assess(self.pair,dict(self.rule,**change))['status'],'inconclusive')
        with self.assertRaises(ValueError):r.assess(self.pair,dict(self.rule,min=.2))

    def test_aggregate(self):
        self.assertEqual(r.aggregate(['pass','fail','inconclusive']),'fail')
        self.assertEqual(r.aggregate(['pass','inconclusive']),'inconclusive')
        self.assertEqual(r.aggregate([]),'inconclusive')
