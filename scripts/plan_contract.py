"""Optional v1 preflight. Never assigns observations on the project's behalf."""
import math


def check_interop(plan):
    for case in plan['cases']:
        name = case['case_id']
        spec = case['definition']
        for field in ('observations', 'expected'):
            values = spec.get(field)
            if not (isinstance(values, list) and values and
                    all(isinstance(x, str) and x.strip() for x in values) and len(set(values)) == len(values)):
                raise ValueError(f'{name}: declare distinct, nonempty {field} for v1')
        if 'clock' in spec and not (isinstance(spec['clock'], str) and spec['clock'].strip()):
            raise ValueError(f'{name}: invalid clock')
        if 'window_s' in spec:
            pair = spec['window_s']
            if not (isinstance(pair, list) and len(pair) == 2 and
                    all(type(x) in (float, int) and -math.inf < x < math.inf for x in pair) and pair[0] < pair[1]):
                raise ValueError(f'{name}: window_s must have increasing finite bounds in seconds')
