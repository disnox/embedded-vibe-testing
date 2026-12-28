"""Discover reusable embedded test templates and compose draft v2 libraries without running adapters."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys

if __package__:
    from . import contract_v2 as c, test_library as lib
else:
    import contract_v2 as c
    import test_library as lib

PACKS = Path(__file__).resolve().parents[1] / 'assets' / 'case-packs'


def load_packs(directory=PACKS):
    packs = {}
    seen = set()
    for path in sorted(directory.glob('*.json')):
        pack = c.load_json(path)
        name = path.stem
        c.require(isinstance(pack, dict) and pack.get('id') == name and lib.ID_RE.fullmatch(name),
                  f'{path.name}: pack ID must match filename')
        c.require(c.is_text(pack.get('title')) and type(pack.get('revision')) is int and pack['revision'] > 0,
                  f'{name}: missing title or invalid revision')
        cases = pack.get('cases')
        c.require(isinstance(cases, dict) and cases, f'{name}: empty pack')
        lib.validate_data(dict(version=2, profiles={}, cases=cases, suites={}))
        for cid, case in cases.items():
            c.require(cid.startswith(name + '-') and cid not in seen, f'{cid}: invalid prefix or duplicate')
            seen.add(cid)
            c.require(c.is_text(case.get('area')) and c.is_text(case.get('applies_to')) and case['requires'],
                      f'{cid}: missing area, applicability or capability')
            c.require(c.unique_strings(case.get('pending_bindings'), cid), f'{cid}: declare project parameters')
            c.require(not {'adapter', 'command', 'template_source', 'requirements'} & case.keys(),
                      f'{cid}: keep project bindings outside packs')
        packs[name] = pack
    c.require(packs, 'no case packs found')
    return packs


def select(packs, *, names=(), ids=(), level=None):
    unknown = set(names) - packs.keys()
    c.require(not unknown, f'unknown packs: {sorted(unknown)}')
    selected = {}
    for name, pack in packs.items():
        if names and name not in names:
            continue
        for cid, case in pack['cases'].items():
            if (ids and cid not in ids) or (level and case['level'] != level):
                continue
            source = dict(pack=name, revision=pack['revision'], case_id=cid)
            selected[cid] = dict(deepcopy(case), template_source=source)
    missing = set(ids) - selected.keys()
    c.require(not missing, f'unknown or filtered case IDs: {sorted(missing)}')
    c.require(selected, 'no matching templates')
    return selected


def compose(selected, base=None):
    """Keep project definitions intact. Empty-capability profiles never authorize a bench."""
    data = deepcopy(base) if base is not None else dict(version=2, profiles={}, cases={}, suites={})
    lib.validate_data(data)
    c.require(selected, 'no templates selected')
    for cid, case in selected.items():
        if cid in data['cases']:
            c.require(data['cases'][cid] == case, f'{cid}: project case differs, review before importing')
            continue
        level = case['level']
        name = case['template_source']['pack']
        pid = f'draft-{level}'
        sid = f'draft-{name}-{level}'
        profile = dict(title=f'{level} 待绑定环境', level=level, capabilities=[])
        c.require(data['profiles'].setdefault(pid, profile) == profile, f'profile conflict: {pid}')
        suite = data['suites'].setdefault(sid, dict(title=f'{name} / {level} 待评审', profile=pid, cases=[]))
        c.require(suite['profile'] == pid and suite['title'] == f'{name} / {level} 待评审', f'suite conflict: {sid}')
        data['cases'][cid] = deepcopy(case)
        suite['cases'].append(cid)
    return lib.validate_data(data)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    for action in ('list', 'compose'):
        cmd = commands.add_parser(action)
        cmd.add_argument('--pack', dest='names', action='append', default=[], help='repeat to combine packs')
        cmd.add_argument('--case', dest='ids', action='append', default=[], help='repeat to select exact IDs')
        cmd.add_argument('--level', choices=c.LEVELS)
        if action == 'compose':
            cmd.add_argument('--base', type=Path, help='existing v2 project library, read only')
            cmd.add_argument('--out', type=Path, required=True, help='new draft library, never overwritten')
        else:
            cmd.add_argument('--full', action='store_true')
    args = parser.parse_args(argv)
    try:
        packs = load_packs()
        names = args.names
        if args.action == 'compose' and not names and not args.ids:
            names = ['common']
        selected = select(packs, names=names, ids=args.ids, level=args.level)
        if args.action == 'list':
            rows = selected if args.full else {cid: {key: case[key] for key in ('title', 'area', 'level', 'applies_to')}
                                               for cid, case in selected.items()}
            result = {'count': len(rows), 'cases': rows}
        else:
            data = compose(selected, lib.load_library(args.base) if args.base else None)
            c.save_json(args.out, data)
            result = dict(selected=len(selected), total=len(data['cases']), output=str(args.out),
                          pending=[cid for cid, case in data['cases'].items() if case.get('pending_bindings')])
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
