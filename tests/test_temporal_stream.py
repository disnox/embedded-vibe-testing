"""Synthetic traces only: split at storage boundaries, never at arbitrary resets."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import contract_v2 as c, release, runner, temporal, test_library as lib
from examples.temporal import demo


def frames(start, stop):
    return [dict(tick=i, action='hold', seq_delta=1) for i in range(start, stop)]


class StreamTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'E'
        self.header = dict(experiment_id='E', case_id='stream', clock='sample-slot', coverage_status='covered')
        self.rule = dict(c.load_json(demo.HERE / 'rule.json'), steps=[{'action': ['hold']}] * 2)
        self.source = self.root / self.rule['source']

    def write(self, batches):
        chunks = []
        for i, (name, rows) in enumerate(batches):
            path = f'raw/stream/chunks/{i:04d}.json'
            digest = c.save_json(self.root / path, dict(self.header, segments={name: rows}), overwrite=True)
            chunks.append(dict(path=path, segment=name, ticks=len(rows), sha256=digest))
        trace = dict(self.header, format='trace-chunks-v1', chunks=chunks, total_ticks=sum(r['ticks'] for r in chunks))
        c.save_json(self.source, trace, overwrite=True)
        return trace

    def measure(self, trace):
        return temporal.measure(self.rule, trace, experiment_id='E', case_id='stream', root=self.root)

    def test_equivalent_for_all_depths_including_overlap_missing_and_first_failure(self):
        a, b = frames(0, 15), frames(15, 25)
        del a[8]['seq_delta']
        a[10]['seq_delta'] = b[9]['seq_delta'] = 3
        inline = dict(self.header, segments={'a': a, 'b': b})
        split = self.write([('a', [x]) for x in a] + [('b', b[:1]), ('b', b[1:])])
        for depth in range(1, 9):
            with self.subTest(depth=depth):
                self.rule['steps'] = [{'action': ['hold']}] * depth
                report = self.measure(split)
                self.assertEqual(report, self.measure(inline))
                row = report['rows'][0]
                self.assertEqual(row['hits'], 25 - 2 * (depth - 1))
                self.assertEqual((row['checked'], row['failures']), (row['hits'] - 1, 2))
                self.assertEqual((row['missing']['tick'], row['counterexample']['tick']), (8, 10))

    def test_350k_ticks_failure_on_first_frame_of_next_chunk(self):
        def batches():
            for start in range(0, 350_000, 10_000):
                rows = frames(start, start + 10_000)
                if start in (10_000, 340_000):
                    rows[0]['seq_delta'] = 2
                yield 'long', rows

        self.rule['steps'] = [{'action': ['hold']}] * 8
        trace = self.write(batches())
        row = self.measure(trace)['rows'][0]
        self.assertEqual((row['hits'], row['checked'], row['failures']), (349_993, 349_993, 2))
        self.assertEqual((row['status'], row['first']['tick'], row['counterexample']['tick']), ('fail', 7, 10_000))

    def test_inline_limit_is_still_100k(self):
        rows = frames(0, 100_000)
        trace = dict(self.header, segments={'solo': rows})
        self.assertEqual(self.measure(trace)['rows'][0]['hits'], 99_999)
        rows.extend(frames(100_000, 100_001))
        with self.assertRaisesRegex(ValueError, 'oversized'):
            self.measure(trace)

    def test_resets_missing_ticks_and_missing_observations_do_not_pass(self):
        for tick in (0, 1):
            split = self.write([('a', frames(0, 1)), ('b', frames(tick, tick + 1))])
            self.assertEqual(self.measure(split)['status'], 'inconclusive')
        for tick in (0, 2):
            split = self.write([('a', frames(0, 1)), ('a', frames(tick, tick + 1))])
            with self.assertRaisesRegex(ValueError, 'nonconsecutive'):
                self.measure(split)
        split = self.write([('a', frames(0, 1)), ('b', frames(0, 1)), ('a', frames(1, 2))])
        with self.assertRaisesRegex(ValueError, 'reopened'):
            self.measure(split)
        for field in ('seq_delta', 'action', 'tick'):
            last = frames(2, 3)
            del last[0][field]
            self.write([('a', frames(0, 2)), ('a', last)])
            c.save_json(self.root / 'experiment.json', self.header, overwrite=True)
            self.assertEqual(temporal.assess(self.root, self.rule, 'stream')['status'], 'inconclusive')

    def test_invalid_manifest_or_chunk_never_falls_back_to_inline(self):
        trace = self.write([('a', frames(0, 2)), ('a', frames(2, 3))])
        first, second = trace['chunks']
        changes = [dict(format='other'), dict(segments={'a': frames(0, 2)}), dict(chunks=[first]),
                   dict(chunks=[first, first]), dict(chunks=[]), dict(coverage_status='unverified')]
        changes.extend(dict(total_ticks=x) for x in (True, 2, 4, 1_000_001))
        for update in [dict(segment='b'), dict(sha256='0' * 64), dict(ticks=True), dict(ticks=10_001),
                       dict(path='../outside.json'), dict(path='raw/other/chunks/0001.json'),
                       dict(path=str(self.root / second['path']))]:
            changes.append(dict(chunks=[first, dict(second, **update)]))
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.measure(dict(trace, **change))
        for key in ('MAX_CHUNKS', 'MAX_STREAM_TICKS', 'MAX_CHUNK_TICKS', 'MAX_CHUNK_BYTES'):
            with patch.object(temporal, key, 1), self.assertRaises(ValueError):
                self.measure(trace)
        absent = dict(second, path='raw/stream/chunks/0002.json')
        with self.assertRaises(FileNotFoundError):
            self.measure(dict(trace, chunks=[first, second, absent], total_ticks=4))
        path = self.root / second['path']
        block = c.load_json(path)
        for change in [dict(experiment_id='old'), dict(case_id='other'), dict(clock='other'),
                       dict(coverage_status='partial'), dict(segments={'a': []})]:
            second['sha256'] = c.save_json(path, dict(block, **change), overwrite=True)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.measure(trace)

    def test_replay_cli_and_tampered_bytes(self):
        trace = self.write([('a', frames(0, 1)), ('a', frames(1, 2))])
        c.save_json(self.root / 'experiment.json', self.header)
        c.save_json(self.root / 'rule.json', self.rule)
        cmd = [sys.executable, '-B', '-X', 'utf8', str(Path(temporal.__file__)), str(self.root / 'rule.json'),
               '--experiment', str(self.root), '--case-id', 'stream']
        run = subprocess.run(cmd, capture_output=True, check=True)
        self.assertEqual(json.loads(run.stdout)['temporal'], self.measure(trace))
        with (self.root / trace['chunks'][1]['path']).open('ab') as f:
            f.write(b'\n')
        run = subprocess.run(cmd, capture_output=True)
        self.assertEqual(run.returncode, 1)
        self.assertIn('hash mismatch', json.loads(run.stdout)['reason'])

    def run_fixture(self, *, single_chunk=False):
        scope, library = demo.inputs()
        case = library['cases']['stream']
        case['criteria'].append(dict(case['criteria'][0], id='also-check'))
        case.update(coverage_path='raw/stream/coverage.json', window_s=[0, 1])
        target = scope['targets']['offline']
        runner.init_experiment(self.root, experiment_id='E', plan=lib.plan(library, 'sensor'),
                               baseline=target['baseline'], conditions=target['conditions'], remaining_validation=[])
        demo.capture('normal', self.source, 'E', 'stream')
        segments = c.load_json(self.source)['segments']
        trace = self.write((key, [row]) for key, rows in segments.items() for row in rows)
        digest = trace['chunks'][0]['sha256'] if single_chunk else c.sha256_file(self.source)
        c.save_json(self.root / case['coverage_path'], dict(status='covered', clock='sample-slot', window_s=[0, 1],
                    actual_window_s=[0, 1], raw_sha256=digest))
        with patch.object(runner, '_run_subprocess', return_value=(0, '', '', False)):
            out = runner.run_experiment(self.root, adapters={'sensor': dict(command=['mock'])})
        return scope, library, trace, out

    def rebind_coverage(self, out, digest):
        ref = out['cases'][0]['coverage']
        path = self.root / ref['path']
        ref['sha256'] = c.save_json(path, dict(c.load_json(path), raw_sha256=digest), overwrite=True)
        c.save_json(self.root / 'results.json', out, overwrite=True)

    def test_single_chunk_cannot_prove_full_window(self):
        scope, library, _, out = self.run_fixture(single_chunk=True)
        self.assertEqual(out['verdict'], 'inconclusive')
        self.assertIn('coverage source mismatch', out['cases'][0]['reason'])
        self.assertEqual(release.audit(scope, library, [self.root])['verdict'], 'blocked')

    def test_runner_pins_blocks_once_and_release_requires_registration_and_replay(self):
        scope, library, trace, out = self.run_fixture()
        self.assertEqual(out['verdict'], 'pass')
        self.assertEqual(release.audit(scope, library, [self.root])['verdict'], 'pass')
        self.rebind_coverage(out, trace['chunks'][0]['sha256'])
        self.assertEqual(release.audit(scope, library, [self.root])['verdict'], 'blocked')
        self.rebind_coverage(out, c.sha256_file(self.root / 'raw/stream/output.log'))
        self.assertEqual(release.audit(scope, library, [self.root])['verdict'], 'blocked')
        self.rebind_coverage(out, c.sha256_file(self.source))
        refs = out['cases'][0]['evidence']
        evidence = c.indexed(refs, 'path')  # duplicate registration raises
        for ref in trace['chunks']:
            self.assertEqual(evidence[ref['path']]['sha256'], ref['sha256'])
        second = trace['chunks'][1]
        path = self.root / second['path']
        ref = evidence[second['path']]
        refs.remove(ref)
        c.save_json(self.root / 'results.json', out, overwrite=True)
        self.assertEqual(release.audit(scope, library, [self.root])['verdict'], 'blocked')
        refs.append(ref)
        c.save_json(self.root / 'results.json', out, overwrite=True)
        block = c.load_json(path)
        block['segments'][second['segment']][0]['seq_delta'] = 2
        digest = c.save_json(path, block, overwrite=True)
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            runner.run_experiment(self.root, adapters={})
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            release.audit(scope, library, [self.root])
        # Updated hashes do not replace recomputing the actual criterion.
        ref['sha256'] = second['sha256'] = digest
        evidence[self.rule['source']]['sha256'] = c.save_json(self.source, trace, overwrite=True)
        self.rebind_coverage(out, c.sha256_file(self.source))
        self.assertEqual(release.audit(scope, library, [self.root])['verdict'], 'blocked')
