"""Find persistent writes and branch reads in explicitly selected C files. No build or execution."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys

if __package__:
    from . import contract_v2 as c, suggest, temporal, test_library
else:
    import contract_v2 as c
    import suggest
    import temporal
    import test_library

try:
    from pycparser import c_ast as ast, c_generator, c_parser
    from pycparser.c_parser import ParseError
except ImportError:
    ast = None  # Optional: other testing commands must work without a C parser.


MAX_PAIRS = 256
COMPARE = {'<', '<=', '>', '>=', '==', '!='}


def prepare(source):
    """Keep physical line numbers. Never follow includes, expand macros or guess a build variant."""
    source = source.replace('\r\n', '\n').replace('\r', '\n')
    c.require('\0' not in source and not re.search(r'\\\r?\n', source), 'NUL or continued line: provide plain C')

    def hide(match):
        text = match[0]
        if text.startswith('/*'):
            c.require(text.endswith('*/'), 'unterminated C comment')
        return re.sub(r'[^\n]', ' ', text) if text.startswith('/') else text

    clean = suggest.LITERALS.sub(hide, source)
    lines, active, stack, ignored = [], True, [], []
    for line, raw in enumerate(clean.split('\n'), 1):
        text = raw.strip()
        if not text.startswith('#'):
            lines.append(raw if active else '')
            continue
        lines.append('')
        directive = text[1:].strip()
        if re.fullmatch(r'if\s+[01]', directive):
            stack.append((active, False))
            active = active and directive[-1] == '1'
        elif directive == 'else' and stack and not stack[-1][1]:
            parent, _ = stack[-1]
            stack[-1] = (parent, True)
            active = parent and not active
        elif directive == 'endif' and stack:
            active = stack.pop()[0]
        elif re.match(r'(?:include\b|pragma\b|line\b|\d)', directive):
            ignored.append(line)
        else:
            raise ValueError(f'line {line}: unresolved preprocessor directive; supply reviewed plain C')
    c.require(not stack, 'unterminated conditional')
    return '\n'.join(lines), ignored


def location(node):
    return dict(line=node.coord.line, column=node.coord.column)


def storage_path(node, env):
    """Only direct objects with a known lifetime; no guessed pointee or array aliasing."""
    if isinstance(node, ast.ID):
        return env.get(node.name)
    if isinstance(node, ast.StructRef) and node.type == '.':
        parent = storage_path(node.name, env)
        if parent:
            return (*parent[:-1], parent[-1] + '.' + node.field.name)
    return None


def reads(node, env):
    if node is None or isinstance(node, ast.UnaryOp) and node.op in ('sizeof', '&', '*'):
        return set()
    if isinstance(node, (ast.ID, ast.StructRef)):
        path = storage_path(node, env)
        return {path} if path else set()
    if isinstance(node, ast.ArrayRef):
        return reads(node.subscript, env)
    if isinstance(node, ast.Assignment) and node.op == '=':
        return reads(node.rvalue, env)
    result = set()
    for _, child in node.children():
        result.update(reads(child, env))
    return result


class Unit:
    def __init__(self):
        self.writes = defaultdict(list)
        self.checks = defaultdict(list)
        self.generator = c_generator.CGenerator()
        self.function = None
        self.skipped = set()

    def condition(self, node):
        text = self.generator.visit(node)
        if len(text) > 160 or '"' in text or "'" in text:
            text = '[inspect source]'
        return dict(**location(node), expression=text)

    def effects(self, child, outcome):
        items = (child.block_items or []) if isinstance(child, ast.Compound) else [child]
        effects = []
        for item in items:
            if isinstance(item, (ast.Return, ast.Assignment, ast.FuncCall)):
                effects.append(dict(**self.condition(item), outcome=outcome))
            if isinstance(item, ast.Return) or len(effects) == 6:
                break
        return effects

    def branch(self, node, env, guards, effects=None):
        condition = self.condition(node)
        for symbol in reads(node, env):
            subject, gate = node, None
            if isinstance(node, ast.BinaryOp) and node.op in ('&&', '||'):
                left, right = symbol in reads(node.left, env), symbol in reads(node.right, env)
                if left != right:
                    subject = node.left if left else node.right
                    gate = dict(**self.condition(node.right if left else node.left), connective=node.op)
            comparison = isinstance(subject, ast.BinaryOp) and subject.op in COMPARE
            check = dict(**condition, function=self.function, guards=guards, gate=gate,
                         subject=self.condition(subject)['expression'], effects=effects or [],
                         operator=subject.op if comparison else 'truth')
            self.checks[symbol].append(check)
        self.walk(node, env, guards)
        return condition

    def walk(self, node, env, guards, following=None):
        if node is None:
            return
        if isinstance(node, ast.Compound):
            inner = env.copy()
            items = node.block_items or []
            for i, item in enumerate(items):
                self.walk(item, inner, guards, items[i+1] if i+1 < len(items) else None)
            return
        if isinstance(node, ast.Decl):
            if node.name:
                if 'static' in node.storage:
                    env[node.name] = (self.function, node.coord.line, node.coord.column, node.name)
                elif 'extern' not in node.storage:
                    env[node.name] = None
            self.walk(node.init, env, guards)
            return
        if isinstance(node, (ast.If, ast.TernaryOp)):
            if isinstance(node.cond, ast.Constant) and node.cond.value in ('0','1'):
                self.walk(node.iftrue if node.cond.value == '1' else node.iffalse, env.copy(), guards)
                return
            effects = self.effects(node.iftrue, True)
            if node.iffalse is not None:
                effects.extend(self.effects(node.iffalse, False))
            elif isinstance(following, ast.Return) and effects and effects[-1]['expression'].startswith('return'):
                effects.extend(self.effects(following, False))
            cond = self.branch(node.cond, env, guards, effects)
            for outcome, child in [(True, node.iftrue), (False, node.iffalse)]:
                self.walk(child, env.copy(), guards + [dict(cond, outcome=outcome)])
            return
        if isinstance(node, (ast.For, ast.While, ast.DoWhile)):
            inner = env.copy()
            if isinstance(node, ast.For):
                self.walk(node.init, inner, guards)
                self.walk(node.next, inner, guards)
            if node.cond:
                cond = self.branch(node.cond, inner, guards)
                if not isinstance(node, ast.DoWhile):
                    guards = guards + [dict(cond, outcome=True)]
            self.walk(node.stmt, inner, guards)
            return
        if isinstance(node, ast.Switch):
            self.skipped.add(node.coord.line)  # case fall-through needs control-flow analysis
            return
        if isinstance(node, ast.UnaryOp) and node.op == 'sizeof':
            return
        target = None
        if isinstance(node, ast.Assignment):
            target = node.lvalue
        elif isinstance(node, ast.UnaryOp) and node.op in ('p++', 'p--', '++', '--'):
            target = node.expr
        if target is not None:
            key = storage_path(target, env)
            if key:
                self.writes[key].append(dict(**self.condition(node), function=self.function,
                                             operation=node.op, guards=guards))
            elif not isinstance(target, ast.ID):
                self.skipped.add(target.coord.line)
        if (isinstance(node, ast.StructRef) and node.type == '->') or isinstance(node, ast.ArrayRef):
            self.skipped.add(node.coord.line)
        for _, child in node.children():
            self.walk(child, env, guards)

    def collect(self, unit):
        visible = {}
        for item in unit.ext:
            if isinstance(item, ast.Decl) and item.name and not isinstance(item.type, ast.FuncDecl):
                visible.setdefault(item.name, ('file', item.coord.line, item.coord.column, item.name))
            if isinstance(item, ast.FuncDef):
                self.function = item.decl.name
                local = visible.copy()
                params = item.decl.type.args
                for p in params.params if params else []:
                    if getattr(p, 'name', None):
                        local[p.name] = None
                self.walk(item.body, local, [])


def contrast(writer, check, writes):
    """Describe paired histories, not asserted control flow or expected product behavior."""
    previous = f"{writer['function']}:{writer['line']} {writer['expression']}"
    others = [f"{w['function']}:{w['line']} {w['expression']}" for w in writes if w is not writer]
    target = f"{check['function']}:{check['line']} {check['expression']}"
    hints = [f"前拍触发 {previous}，对照前拍未触发；次拍固定相同输入，在不改写时比较 {target}。"]
    if others:
        hints.append('替换前拍历史，逐一对比：' + '；'.join(others[:4]) + '。')
    if writer['operation'] in ('p++', '++', 'p--', '--', '+=', '-='):
        hints.append('连续触发到门限，与中途打断后重启对照；再多跑一拍，检查保持、饱和或回绕。')
    if check['operator'] in COMPARE:
        hints.append(f"对 {check['subject']} 按左右操作数小于、恰等、大于分组，先确认可达性。")
    if check['gate']:
        gate = check['gate']
        seq = '假转真' if gate['connective'] == '&&' else '真转假'
        hints.append(f"写入时让另一条件 {gate['expression']} 保持一拍后{seq}，对照它一直未切换的结果。")
    if writer['function'] != check['function']:
        hints.append('分别在读取前和读取后调用写入函数，确认实际调度与读取时刻。')
    elif (writer['line'], writer['column']) > (check['line'], check['column']):
        hints.append('源码先读后写。对比首次放行同拍再写与不再写，追踪下一拍是否重复或遗漏。')
    if check['effects']:
        for value, label in [(True, '成立'), (False, '不成立')]:
            actions = [f"{e['line']} {e['expression'].rstrip(';')}" for e in check['effects'] if e['outcome'] == value]
            if actions:
                hints.append(f'条件{label}时，比较各段历史的分支动作：' + '；'.join(actions) + '。')
        if len({e['outcome'] for e in check['effects']}) == 2:
            hints.append('选取能让两种分支结果不同的输入，避免输出相同掩盖状态变化。')
    else:
        hints.append('尚未定位直接输出，沿后续数据流补充观测点。')
    return hints


def proposal(path, digest, symbol, writer, check, writes):
    owner, line, column, name = symbol
    identity = [path, digest, symbol, writer, check]
    key = c.sha256_bytes(json.dumps(identity, sort_keys=True).encode())[:20]
    axis = [True, False] if check['operator'] == 'truth' else ['lt', 'eq', 'gt']
    final = {'write': [False, True], 'predicate': axis}
    if check['gate']:
        final['gate'] = [False, True]
    return dict(id=key, file=path, state=name, scope=owner, declaration=line, declaration_column=column,
                write=writer, check=check, cross_function=writer['function'] != check['function'],
                contrast=contrast(writer, check, writes), steps=[{'write': [True]}, final])


def scan(root, files):
    c.require(ast is not None, 'C review needs optional pycparser 3; other testing tools are independent')
    root = Path(root).resolve(strict=True)
    c.require(root.is_dir() and 1 <= len(files) <= 32 and c.unique_strings(files), 'select 1..32 unique C files')
    inspected, findings, seen = [], [], set()
    for rel in files:
        path = c.local_file(root, rel)
        c.require(path.suffix in ('.c', '.i') and path not in seen, 'select distinct .c or .i files')
        seen.add(path)
        c.require(path.stat().st_size <= 1024*1024, 'file exceeds 1 MiB')
        blob = path.read_bytes()
        digest = c.sha256_bytes(blob)
        source, ignored = prepare(blob.decode('utf-8-sig'))
        try:
            tree = c_parser.CParser().parse(source, filename=rel)
        except ParseError as exc:
            raise ValueError(f'{rel}: invalid or unsupported C: {exc}') from exc
        unit = Unit()
        unit.collect(tree)
        inspected.append(dict(file=rel, sha256=digest, ignored_directives=ignored,
                              unsupported_lines=sorted(unit.skipped)))
        for symbol, writes in unit.writes.items():
            for writer in writes:
                for check in unit.checks.get(symbol, []):
                    c.require(len(findings) < MAX_PAIRS, 'more than 256 pairs: narrow the review scope')
                    findings.append(proposal(rel, digest, symbol, writer, check, writes))
    findings.sort(key=lambda r: (not r['cross_function'], r['check']['operator'] not in ('==', '!='),
                                 r['file'], r['check']['line'], r['write']['line'], r['id']))
    return dict(status='review_required', ready_to_execute=False, files=inspected, candidates=findings,
                limitations=['syntactic pairs only; verify scheduling, aliases, reachability and oracle',
                             'no inter-file linkage, indirect data flow or proof of execution'])


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)


def compare(report, binding, library):
    """Use one reviewed state/clock/observation mapping. Match complete windows, not isolated factors."""
    c.require(isinstance(binding, dict), 'invalid review binding')
    candidate = c.indexed(report['candidates'], 'id').get(binding.get('candidate'))
    c.require(candidate, 'candidate not found; source changed or review is stale')
    axes = set(candidate['steps'][-1])
    fields = {'candidate', 'case_id', 'requirement', 'clock', 'expect', 'basis'} | axes
    c.require(set(binding) == fields
              and all(c.is_text(binding[k]) for k in fields - {'expect'}), 'invalid review binding')
    c.require(len({binding[k] for k in axes}) == len(axes), 'axes need distinct fields')
    cid = binding['case_id']
    case = test_library.validate_data(library)['cases'].get(cid)
    c.require(case and binding['requirement'] in case.get('requirements', []), 'missing case or requirement')
    c.require(case.get('clock') == binding['clock'], 'case clock mismatch')
    rule = dict(kind='temporal', id='risk-'+candidate['id'], clock=binding['clock'],
                source=f'raw/{cid}/trace.json', expect=binding['expect'],
                steps=[{binding[k]: v for k, v in step.items()} for step in candidate['steps']])
    rows = temporal.expand(rule)
    needed = {binding[k] for k in axes} | set(rule['expect'])
    artifact = c.indexed(case.get('artifacts', []), 'path').get(rule['source'], {})
    unbound = sorted(needed - (set(case['observations']) & set(artifact.get('observations', []))))
    evidence = defaultdict(list)
    for other in c.indexed(case.get('criteria', []), 'id').values():
        if other.get('kind') != 'temporal':
            continue
        existing = temporal.expand(other)
        if any(canonical(other[k]) != canonical(rule[k]) for k in ('source', 'expect', 'clock')):
            continue
        for row in existing:
            evidence[canonical(row['steps'])].append(row['id'])
    for row in rows:
        row['declared_by'] = evidence.get(canonical(row['steps']), [])
    missing = [row for row in rows if not row['declared_by']]
    return dict(status='design_only', ready_to_execute=False, binding=binding, draft_rule=rule,
                required=len(rows), declared=len(rows)-len(missing), missing=missing, windows=rows,
                unbound_observations=unbound, pending_bindings=case.get('pending_bindings', []))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('root', type=Path)
    cli.add_argument('files', nargs='+')
    cli.add_argument('--binding', help='reviewed mapping relative to root')
    cli.add_argument('--library', help='v2 case library relative to root')
    cli.add_argument('--out', type=Path, help='new full JSON report outside root')
    args = cli.parse_args()
    try:
        c.require(bool(args.binding) == bool(args.library), 'supply --binding and --library together')
        report = scan(args.root, args.files)
        if args.binding:
            binding = c.load_json(c.local_file(args.root, args.binding))
            library = c.load_json(c.local_file(args.root, args.library))
            report['review'] = compare(report, binding, library)
        if args.out:
            c.require(not args.out.resolve().is_relative_to(args.root.resolve()), 'report must be outside project')
            c.save_json(args.out, report)
            review = report.get('review', {})
            print(json.dumps(dict(status=report['status'], candidates=len(report['candidates']),
                                  declared=review.get('declared'), required=review.get('required'), out=str(args.out))))
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report['candidates'] else 1
    except (ValueError, KeyError, TypeError, OSError, RecursionError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
