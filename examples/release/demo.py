"""Run a synthetic host-only release example in a NEW directory. No device access."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'scripts'))
import contract_v2 as c
import release
import runner
import test_library as lib


def main(out):
    scope = c.load_json(HERE / 'scope.json')
    library = lib.load_library(HERE / 'library.json')
    target = scope['targets']['host-a']
    plan = lib.plan(library, 'protocol')
    root = runner.init_experiment(out, experiment_id='demo-host', plan=plan, baseline=target['baseline'],
                                  conditions=target['conditions'], remaining_validation=[])
    command = ['{python}', '-c', 'import json,sys,pathlib; pathlib.Path(sys.argv[1]).write_text('
               'json.dumps(dict(negative=-128 & 255,positive=127 & 255)))', '{case_dir}/codes.json']
    runner.run_experiment(root, adapters={'encode': {'command': command}})
    report = release.audit(scope, library, [root])
    print(release.render_markdown(report))
    return int(report['verdict'] != 'pass')


if __name__ == '__main__':
    raise SystemExit(main(Path(sys.argv[1])))
