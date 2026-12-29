"""Original host-only examples: a bounded FIFO and a toy persistent record."""
import argparse
from collections import deque
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'scripts'))
import contract_v2 as c
import stimuli
import temporal


def spec(name, basis, states, edges, steps):
    source = f'raw/{name}/trace.json'
    rule = dict(kind='temporal', id=name, clock='operation', source=source,
                steps=steps, expect={'agrees': True})
    model = dict(basis=basis, clock='operation', source=source, complete=True,
                 start=states[0], states=states, transitions=edges)
    return model, rule


def fifo():
    edges = []
    for n in range(3):
        # Distinct sentinels expose both an overwrite and a reversed read order.
        for op, value in [('push', (1, 2, 9)[n]), ('pop', 0)]:
            after = min(2, n+1) if op == 'push' else max(0, n-1)
            labels = dict(op=op, before=n, value=value)
            edges.append({'from': str(n), 'to': str(after), 'inputs': dict(op=op, value=value), 'labels': labels})
    return spec('fifo', 'Two slots; push 1/2/9 at occupancy 0/1/2. Reject at full. Pop returns oldest.',
                ['0', '1', '2'], edges, [dict(op=['push'], before=[2], value=[9]),
                dict(op=['pop'], before=[1, 2]), dict(op=['pop'])])


def queue_trace(inputs, faulty):
    reference = deque()
    slots = [None, None]
    head = used = 0
    frames = []
    agrees = True
    for tick, item in enumerate(inputs):
        op, value = item['op'], item['value']
        before = len(reference)
        if op == 'push':
            if before < 2:
                reference.append(value)
            actual = 'accepted' if used < 2 else 'rejected'
            if used < 2:
                slots[(head+used) % 2] = value
                used += 1
            elif faulty:
                slots[(head+1) % 2] = value  # rejected push damages the newest slot
            expected = 'accepted' if before < 2 else 'rejected'
        else:
            expected = reference.popleft() if reference else 'empty'
            actual = slots[head] if used else 'empty'
            if used:
                used -= 1
                head = (head+1) % 2
        # Temporal assertions read the terminal beat. Preserve every prior mismatch.
        agrees = agrees and expected == actual and used == len(reference)
        frames.append(dict(tick=tick, op=op, before=before, value=value, actual=actual,
                           expected=expected, agrees=agrees))
    return frames


def storage():
    states = ['blank', 'open']
    edges = []

    def edge(a, b, op, size):
        edges.append({'from': a, 'to': b, 'inputs': dict(op=op, size=size),
                      'labels': dict(op=op, size=size)})

    edge('blank', 'open', 'write', 5)
    for n in (3, 4, 5):
        trimmed, closed, ready = (f'{name}-{n}' for name in ('trim', 'closed', 'ready'))
        states.extend([trimmed, closed, ready])
        edge('open', trimmed, 'truncate', n)
        edge(trimmed, closed, 'unmount', 0)
        edge(closed, ready, 'mount', 0)
        edge(ready, ready, 'read', 6)
    return spec('storage', 'Five bytes; shrink or retain around four bytes, reopen, read past EOF.',
                states, edges, [dict(op=['truncate'], size=[3, 4, 5]), dict(op=['unmount']),
                                dict(op=['mount']), dict(op=['read'])])


def storage_trace(inputs, faulty):
    frames = []
    for tick, item in enumerate(inputs):
        op, size = item['op'], item['size']
        expected = actual = 'no-read'
        if op == 'write':
            data = bytearray(range(size))
            length = size
        elif op == 'truncate':
            length = size
            del data[size:]
        elif op == 'unmount':
            media = bytes(data)
            if faulty and len(media) == 4:
                media = media[:-1]  # wrong last byte count at the block boundary
            data = None
        elif op == 'mount':
            data = bytearray(media)
        elif op == 'read':
            expected = bytes(range(min(size, length))).hex()
            actual = data[:size].hex()
        frames.append(dict(tick=tick, op=op, size=size, expected=expected, actual=actual,
                           agrees=expected == actual))
    return frames


def threshold(out, source):
    model = c.load_json(HERE/'threshold.json')
    design = stimuli.plan(model, c.load_json(source/'review.json'))
    rule = c.load_json(source/'draft.json')
    ids = dict(experiment_id='synthetic', case_id='threshold')
    replay = stimuli.plan(model, rule, trace=c.load_json(source/'old-trace.json'), **ids)
    c.require(design['rows'] == replay['rows'] and replay['counts'] == {'planned': 2}, 'unexpected gaps')
    c.save_json(out/'design.json', design)
    c.save_json(out/'unreached.json', replay)
    for faulty in (False, True):
        mode = 'fault' if faulty else 'control'
        # Replay the ten original stimuli and the two planned ones on the same host variant.
        segments = {}
        for key, frames in c.load_json(source/'old-trace.json')['segments'].items():
            first, second = frames
            segments[key] = (first['request'], second['request'], second['sample'], second['enabled'])
        for row in replay['rows']:
            setting, sample = [edge['inputs'] for edge in row['path']]
            c.require(setting['op'] == 'set' and sample['op'] == 'sample', 'bad action')
            segments[row['id']] = (setting['value'], None, sample['value'], sample['enabled'])
        frames = {}
        for key, (initial, request, sample, enabled) in segments.items():
            update = request is not None
            ref = request if update else initial
            expected = enabled and sample >= ref
            actual = enabled and (sample > ref if faulty and not update else sample >= ref)
            relation = 'eq' if sample == ref else 'lt' if sample < ref else 'gt'
            frames[key] = [dict(tick=0, update=True, request=initial),
                           dict(tick=1, update=update, request=request, sample=sample, enabled=enabled,
                                sample_vs_reference=relation, expected=expected, actual=actual,
                                agrees=actual == expected)]
        trace = dict(experiment_id=mode, case_id='threshold', clock='cycle', coverage_status='covered',
                     segments=frames)
        result = temporal.measure(rule, trace, experiment_id=mode, case_id='threshold')
        c.require((result['reached'], result['passed']) == (12, 12-int(faulty)), 'threshold replay failed')
        c.save_json(out/f'{mode}-trace.json', trace)
        c.save_json(out/f'{mode}-result.json', result)
        print('threshold', mode, result['status'], 'reached/passed:', result['reached'], result['passed'])


def run(out, source=None):
    out.mkdir(parents=True, exist_ok=False)
    if source:
        threshold(out/'threshold', source)
    for make, simulate in [(fifo, queue_trace), (storage, storage_trace)]:
        model, rule = make()
        name = rule['id']
        folder = out/name
        c.save_json(folder/'model.json', model)
        c.save_json(folder/'rule.json', rule)
        short = stimuli.plan(model, rule, limit=4)
        c.save_json(folder/'depth-4.json', short)
        full = stimuli.plan(model, rule)
        c.save_json(folder/'planned.json', full)
        paths = [r for r in full['rows'] if r['status'] == 'planned']
        c.require(all(r['length'] == 5 for r in paths) and short['counts'].get('unknown') == len(paths),
                  'unexpected shortest paths or depth classification')
        for faulty in (False, True):
            key = 'fault' if faulty else 'control'
            segments = {}
            for row in paths:
                frames = simulate([edge['inputs'] for edge in row['path']], faulty)
                for frame, edge in zip(frames, row['path'], strict=True):
                    c.require(all(frame[k] == v for k, v in edge['labels'].items()), 'model mismatch')
                segments[row['id']] = frames
            trace = dict(segments=segments, experiment_id=key, case_id=name,
                         clock='operation', coverage_status='covered')
            result = temporal.measure(rule, trace, experiment_id=key, case_id=name)
            expected = 'fail' if faulty else ('inconclusive' if name == 'fifo' else 'pass')
            c.require(result['status'] == expected and result['reached'] == len(paths)
                      and result['passed'] == len(paths)-int(faulty),
                      'unexpected replay counts')
            c.save_json(folder/f'{key}-trace.json', trace)
            c.save_json(folder/f'{key}-result.json', result)
            print(name, key, result['status'], 'required/reached/passed:',
                  result['required'], result['reached'], result['passed'])


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('out', type=Path)
    cli.add_argument('--source', type=Path, help='optional source-review demo output directory')
    args = cli.parse_args()
    run(args.out, args.source)
