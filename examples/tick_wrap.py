"""Bind one portable test to a synthetic 8-bit timer and run it offline."""
from pathlib import Path
import argparse
import sys

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / 'scripts'))
import case_packs
import contract_v2 as c
import release
import runner
import test_library as lib

CID = 'common-tick-wrap'


def capture(out, broken):
    measurements = {}
    for label, start in [('normal', 100), ('wrap', 253)]:
        ticks = [(start + i) % 256 for i in range(9)]
        elapsed = [t - start if broken else (t - start) % 256 for t in ticks]
        measurements[label] = {'ticks': ticks, 'triggers': [i for i, dt in enumerate(elapsed) if dt == 5]}
    c.save_json(out / 'ticks.json', measurements)


def run(out, broken):
    out.mkdir(parents=True, exist_ok=False)
    library = case_packs.compose(case_packs.select(case_packs.load_packs(), ids=[CID]))
    case = library['cases'][CID]
    source = f'raw/{CID}/ticks.json'
    case.update(pending_bindings=[], requirements=['TIMER-01'], adapter='timer',
                preconditions=['8 位模拟时钟，最大合法间隔 127 tick。'],
                steps=['分别从 100 和 253 起计，每次推进一拍，共观察 0 至 8 拍，定时值为 5。'],
                expected=['两组均仅在相对第 5 拍触发一次。'],
                artifacts=[{'path': source, 'observations': case['observations']}],
                criteria=[dict(id=k, kind='field', source=source, field=f'{k}.triggers', eq=[5])
                          for k in ('normal', 'wrap')])
    library['profiles']['timer-host'] = dict(title='本机模拟计时器', level='host', capabilities=['run-host-tests'])
    library['suites'] = {'timing': dict(title='计时回归', profile='timer-host', cases=[CID])}
    lib.validate_data(library)
    target = dict(level='host', baseline={'source_sha256': c.sha256_file(HERE)},
                  conditions={'bits': 8, 'implementation': 'broken' if broken else 'correct'})
    scope = dict(version=2, targets={'timer': target}, open_issues=[], requirements=[
        dict(id='TIMER-01', title='定时器跨零仍按时触发', source='演示规格 1', checks={'timer': [CID]})])
    c.save_json(out / 'library.json', library)
    c.save_json(out / 'scope.json', scope)
    root = runner.init_experiment(out / 'experiment', experiment_id='timer-' + target['conditions']['implementation'],
                                  plan=lib.plan(library, 'timing'), baseline=target['baseline'],
                                  conditions=target['conditions'], remaining_validation=[])
    command = ['{python}', '-B', str(HERE), '{case_dir}', '--capture'] + (['--broken'] if broken else [])
    runner.run_experiment(root, adapters={'timer': {'command': command}})
    report = release.audit(scope, library, [root])
    c.save_json(out / 'gate.json', report)
    print(release.render_markdown(report))
    return int(report['verdict'] != 'pass')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path)
    parser.add_argument('--broken', action='store_true', help='omit modular subtraction to demonstrate a failure')
    parser.add_argument('--capture', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.capture:
        capture(args.out, args.broken)
    else:
        raise SystemExit(run(args.out, args.broken))
