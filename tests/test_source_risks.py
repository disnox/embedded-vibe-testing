from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import contract_v2 as c, source_risks as risks


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT/'scripts/source_risks.py'
DEMO = ROOT/'examples/source-review/demo.py'


class OptionalParser(unittest.TestCase):
    def test_no_installs_or_fallback(self):
        proc = subprocess.run([sys.executable, '-B', '-S', str(CLI), '.', 'x.c'], capture_output=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn(b'pycparser', proc.stderr)


@unittest.skipUnless(risks.ast, 'requires optional pycparser 3')
class SourceRisks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.root = self.tmp/'project'
        self.root.mkdir()

    def scan(self, source):
        (self.root/'m.c').write_text(source, encoding='utf-8')
        return risks.scan(self.root, ['m.c'])['candidates']

    def test_cross_function_and_masked_alternative(self):
        row, = self.scan('static int x;\nvoid write(int y){x=y;}\nint read(int n){if(x == n) return 0; return n;}')
        self.assertEqual((row['declaration'], row['write']['line'], row['check']['line']), (1, 2, 3))
        self.assertTrue(row['cross_function'])
        self.assertEqual([e['expression'] for e in row['check']['effects']], ['return 0;', 'return n;'])
        self.assertIn('eq', row['steps'][1]['predicate'])
        self.assertEqual(row, self.scan((self.root/'m.c').read_text())[0])

    def test_scopes_and_for_shadowing(self):
        self.assertFalse(self.scan('int x; void w(void){x=4;} int r(int x){if(x)return 3;return 0;}'))
        self.assertFalse(self.scan('void f(void){{static int x; x++;}{static int x; if(x) return;}}'))
        self.assertFalse(self.scan('int x; void f(void){for(int x=0;x<2;x++){} if(x)return;}'))
        self.assertFalse(self.scan('int f(void){int x=0;x++;if(x)return 1;return 0;}'))

    def test_members_and_translation_units(self):
        src = 'static struct {int a,b;} v; void f(void){v.a++;if(v.b)return;}'
        self.assertFalse(self.scan(src))
        self.assertEqual(self.scan(src.replace('v.b','v.a'))[0]['state'], 'v.a')
        self.scan('static int z; void f(void){z=2;}')
        (self.root/'r.c').write_text('static int z; void r(void){if(z)return;}')
        self.assertFalse(risks.scan(self.root,['m.c','r.c'])['candidates'])

    def test_directives_and_fake_writes(self):
        src = ('#include "never.h"\nstatic int x;\n#if 0\nvoid f(){x++;}\n#else\n'
               'void f(){ /* x++; */ const char *s="if (x) x++;"; if(0)x++; if(x)return; }\n#endif')
        self.assertFalse(self.scan(src))
        self.assertEqual(self.scan(src.replace('if(0)', 'if(1)'))[0]['write']['line'], 6)
        for bad in ['#ifdef BUILD\n#endif', '#endif', '#if 0', '/* open', 'int broken(']:
            with self.assertRaises(ValueError):
                self.scan(bad)

    def test_nested_guard_and_gated_counter(self):
        rows = self.scan('int f(int on,int block){static int n; if(!on)n=0;else if(n<5)n++;'
                         'if(!block && n==5)return 3;else return 0;}')
        row, = [r for r in rows if r['check']['gate'] and r['write']['operation']=='p++']
        self.assertEqual([g['outcome'] for g in row['write']['guards']], [False, True])
        self.assertEqual(row['check']['subject'], 'n == 5')
        self.assertEqual(row['check']['gate']['expression'], '!block')
        self.assertEqual(row['steps'][1]['gate'], [False, True])
        self.assertIn('中途打断', ''.join(row['contrast']))

    def test_read_then_rearm(self):
        row, = self.scan('int f(int a,int b){static int z;if(z || b)return 2;if(a)z=1;return 0;}')
        self.assertIn('先读后写', ''.join(row['contrast']))
        self.assertIn('真转假', ''.join(row['contrast']))

    def test_budgets_and_paths(self):
        with self.assertRaisesRegex(ValueError, '256'):
            self.scan('int a;void f(void){' + 'a++;'*257 + 'if(a)return;}')
        for files in [['../out.c'], ['m.c','m.c'], [], ['m.c']*33]:
            with self.assertRaises(ValueError):
                risks.scan(self.root, files)

    def fixture(self):
        out = self.tmp/'run'
        proc = subprocess.run([sys.executable,'-B','-X','utf8',str(DEMO),str(out)], capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return out, c.load_json(out/'discovery.json'), c.load_json(out/'project/binding.json'), c.load_json(out/'project/library.json')

    def test_design_vs_actual_and_mutation(self):
        out, report, binding, library = self.fixture()
        comparison = risks.compare(report,binding,library)
        self.assertEqual((comparison['required'],comparison['declared']), (12,10))
        self.assertEqual(len(comparison['missing']),2)
        self.assertFalse(comparison['ready_to_execute'])
        for scenario, counts in [('old',(10,10)),('control',(12,12)),('fault',(12,11))]:
            result = c.load_json(out/f'{scenario}-result.json')['expanded']
            self.assertEqual((result['reached'],result['passed']), counts)
        failed, = [r for r in result['rows'] if r['failures']]
        self.assertEqual(failed['steps'][-1], {'update':False, 'enabled':True, 'sample_vs_reference':'eq'})

    def test_stale_binding_and_wrong_oracle(self):
        out, report, binding, library = self.fixture()
        for change in [dict(requirement='OTHER'),dict(clock='wall'),dict(write='enabled'),dict(expect={'update':True})]:
            with self.assertRaises(ValueError):
                risks.compare(report, dict(binding, **change), library)
        self.assertEqual(risks.compare(report,dict(binding,expect={'agrees':1}),library)['declared'],0)
        (out/'project/limit.c').write_text('int x;int f(void){if(x)return 1;x++;return 0;}')
        with self.assertRaisesRegex(ValueError, 'stale'):
            risks.compare(risks.scan(out/'project',['limit.c']),binding,library)

    def test_no_double_counting_and_missing_observation(self):
        _, report, binding, library = self.fixture()
        case = library['cases']['threshold']
        case['criteria'].append(dict(deepcopy(case['criteria'][0]), id='repeat'))
        self.assertEqual(risks.compare(report,binding,library)['declared'],10)
        other = risks.compare(report,dict(binding, gate='another'),library)
        self.assertEqual(other['unbound_observations'],['another'])
        self.assertEqual(other['declared'],0)

    def test_cli_read_only(self):
        out, _, _, _ = self.fixture()
        project = out/'project'
        before = {p:c.sha256_bytes(p.read_bytes()) for p in project.iterdir()}
        for name, code in [('inside',2), ('report',0), ('report',2)]:
            path = (project if name == 'inside' else out)/(name+'.json')
            cmd = [sys.executable,'-B','-X','utf8',str(CLI),str(project),'limit.c',
                   '--library','library.json','--binding','binding.json','--out',str(path)]
            proc = subprocess.run(cmd,capture_output=True)
            self.assertEqual(proc.returncode,code,proc.stderr)
        self.assertEqual(before,{p:c.sha256_bytes(p.read_bytes()) for p in project.iterdir()})
