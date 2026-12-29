"""Host-only fixed-rate sensor model. Separate capture slots from packet sequence."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'scripts'))
import contract_v2 as c
import release
import runner
import test_library as lib


def capture(mode, path, experiment_id, case_id):
    segments = {}
    # Stimuli deliberately independent of the denominator in rule.json.
    for command in ('hold', 'rewrite'):
        for load in ('normal', 'high'):
            sensitive = command == 'hold' and load == 'high'
            if sensitive and mode == 'unreached':
                continue
            seq = 12 if sensitive and mode in ('dropped', 'gap') else 11
            tick = 102 if sensitive and mode == 'gap' else 101
            delayed = sensitive and mode == 'backlog'
            segments[f'{command}-{load}'] = [
                dict(tick=100, action='update', load=load, seq=10, dev_drop=0, time_s=0),
                dict(tick=tick, action=command, load=load, seq=seq, seq_delta=seq-10,
                     dev_drop=int(sensitive and mode == 'dropped'), time_s=.04 if delayed else (tick-100)/100)]
    c.save_json(path, dict(experiment_id=experiment_id, case_id=case_id, clock='sample-slot',
                           coverage_status='partial' if mode == 'backlog' else 'covered', segments=segments))


def inputs():
    rule = c.load_json(HERE/'rule.json')
    fields = ['action', 'load', 'seq', 'seq_delta', 'dev_drop', 'time_s']
    case = dict(title='配置切换后的序号连续性', level='host', requirements=['REQ-SEQ'],
                requires=['sensor-model'], adapter='sensor', observations=fields, clock='sample-slot',
                preconditions=['固定采样率，不回绕，每个采样槽应收到一帧。'], steps=['切换配置，次拍保持或重写。'],
                expected=['两种负载下，次拍序号增量均为 1。'], criteria=[rule],
                artifacts=[dict(path=rule['source'], observations=fields)], evidence=['采样槽和报文序号'], cleanup=[])
    library = dict(version=2, cases={'stream': case},
                   profiles={'local': dict(title='合成传感器', level='host', capabilities=['sensor-model'])},
                   suites={'sensor': dict(title='切换复测', profile='local', cases=['stream'])})
    target = dict(level='host', baseline=dict(source_sha256=c.sha256_file(Path(__file__))),
                  conditions=dict(rate_hz=100, model='synthetic'))
    scope = dict(version=2, targets={'offline': target}, open_issues=[], requirements=[
        dict(id='REQ-SEQ', source='合成传感器接口 §1', title='切换时序号不跳变', checks={'offline': ['stream']})])
    return scope, lib.validate_data(library)


def run(out, mode):
    scope, library = inputs()
    target = scope['targets']['offline']
    root = runner.init_experiment(out/mode, experiment_id='sensor-'+mode, plan=lib.plan(library, 'sensor'),
                                  baseline=target['baseline'], conditions=target['conditions'], remaining_validation=[])
    cmd = ['{python}', '-B', str(HERE/'demo.py'), 'capture', mode, '{case_dir}/trace.json',
           '{experiment_id}', '{case_id}']
    result = runner.run_experiment(root, adapters={'sensor': {'command': cmd}})
    audit = release.audit(scope, library, [root])
    return result['verdict'], audit['verdict']


def demo(out):
    out.mkdir(parents=True, exist_ok=False)
    for mode, expected in [('normal', 'pass'), ('dropped', 'fail'), ('gap', 'inconclusive'),
                           ('backlog', 'inconclusive'), ('unreached', 'inconclusive')]:
        verdict, gate = run(out, mode)
        print(mode, verdict, 'release:', gate)
        c.require(verdict == expected and gate == ('pass' if expected == 'pass' else 'blocked'), mode)


if __name__ == '__main__':
    if len(sys.argv) == 6 and sys.argv[1] == 'capture':
        capture(sys.argv[2], Path(sys.argv[3]), sys.argv[4], sys.argv[5])
    elif len(sys.argv) == 2:
        demo(Path(sys.argv[1]))
    else:
        raise SystemExit('usage: demo.py NEW_DIRECTORY')
