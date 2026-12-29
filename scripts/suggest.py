"""Suggest templates from explicitly selected source files. No build, imports or device access."""
from pathlib import Path
import argparse
import json
import re
import sys

if __package__:
    from . import contract_v2 as c, case_packs
else:
    import contract_v2 as c
    import case_packs

# Identifiers, never commands. A token is only a lead, not proof of active firmware.
RULES = {
    'adc': ['common-adc-scan-map', 'common-adc-mux-settling'],
    'dma': ['common-dma-request-map', 'common-dma-transfer-layout'],
    'i2c': ['common-i2c-nack-stop'], 'uart': ['common-uart-error-clear'],
    'spi': ['common-spi-clock-mode', 'common-spi-chip-select'],
    'pwm': ['common-pwm-channel-map', 'common-pwm-break-route'],
    'gpio': ['common-gpio-mux', 'common-gpio-open-drain'],
    'sleep': ['common-sleep-entry-veto', 'common-sleep-peripheral-resume'],
    'watchdog': ['common-watchdog-vote'], 'queue': ['common-queue-full'],
    'tick': ['common-tick-wrap', 'common-period-drift'],
    'motor': ['motor-target-partition', 'motor-reverse-reentry', 'motor-limit-change'],
    'uvlo': ['power-uvlo'], 'mqtt': ['iot-reconnect', 'iot-offline-buffer'],
    'ota': ['iot-update-resume', 'common-trial-boot'],
    'can': ['protocol-field-endpoints'], 'modbus': ['protocol-field-endpoints', 'protocol-reply-order'],
}
TOKEN = re.compile(r'[A-Za-z][A-Za-z0-9]*')
LITERALS = re.compile(r'''/\*.*?(?:\*/|\Z)|//[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*' ''', re.S | re.X)
CONFIG = re.compile(r'(?:#\s*define\s+)?[A-Za-z_]\w*(?:\s*=\s*|\s+)(?:0[uUlL]*|n|off|false|disabled)', re.I)


def scan(root, files, features=()):
    root = Path(root).resolve(strict=True)
    c.require(root.is_dir() and 0 < len(files) <= 64, 'select 1..64 files under project root')
    templates = case_packs.select(case_packs.load_packs())
    hits, inspected = {}, []
    for rel in files:
        file = c.local_file(root, rel)
        c.require(file.suffix.lower() in {'.c', '.h', '.cpp', '.hpp', '.conf', '.ini', '.cfg'}, 'unsupported source type')
        c.require(file.stat().st_size <= 1024*1024, 'file exceeds 1 MiB')
        text = file.read_text(encoding='utf-8-sig')
        c.require('\0' not in text, 'not a text source')
        inspected.append(rel)
        config = file.suffix.lower() in {'.cfg', '.conf', '.ini'}
        cleaned = LITERALS.sub(lambda m: ' ' + '\n' * m.group().count('\n'), text)
        for line_no, line in enumerate(cleaned.splitlines(), 1):
            if config:
                line = re.split(r'[;#]', line, maxsplit=1)[0]
            line = line.strip()
            if not line or CONFIG.fullmatch(line) or line.startswith('#undef'):
                continue
            # HAL_ADC1_Start and adc_init -> adc. No substring matches like broadcast.
            for token in TOKEN.findall(line):
                key = token.lower().rstrip('0123456789')
                if key in RULES:
                    hits.setdefault(key, dict(file=rel, line=line_no, candidates=RULES[key]))
    for item in hits.values():
        c.require(set(item['candidates']) <= templates.keys(), 'rule references missing template')
    requested = {label.strip().lower() for label in features if label.strip()}
    return dict(status='review_required', files=inspected, signals=hits,
                unmatched_features=sorted(requested - hits.keys()),
                proposed_ids=sorted({cid for row in hits.values() for cid in row['candidates']}),
                ready_to_execute=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('files', nargs='+', help='project-relative UTF-8 C/C++ sources or configuration')
    parser.add_argument('--feature', action='append', default=[], help='declared feature label to cross-check')
    parser.add_argument('--out', type=Path, help='new review report outside the inspected tree')
    args = parser.parse_args()
    try:
        result = scan(args.root, args.files, args.feature)
        if args.out:
            c.require(not args.out.resolve().is_relative_to(args.root.resolve()), 'write report outside project root')
            c.save_json(args.out, result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result['proposed_ids'] and not result['unmatched_features'] else 1
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
