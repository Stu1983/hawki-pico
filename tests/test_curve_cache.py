"""python3 tests/test_curve_cache.py - v1.3.170: core.curve kept per tank settings (~350 ms of work on the Pico each
time, measured): the same settings computed once, any change (a trial tank_l too) computed again, the last few kept,
and what a caller gets back never the kept copy itself."""
import ast, json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import tankcalc
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


src = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'core.py')).read()
keep = [x for x in ast.parse(src).body if isinstance(x, ast.FunctionDef) and x.name in ('curve', 'curve_json', '_curve')
        or isinstance(x, ast.Assign) and getattr(x.targets[0], 'id', '') in ('_curve_c', 'CURVE_KEEP')]
calls = [0]


def litres_many(t, levels):
    calls[0] += 1
    return tankcalc.litres_many(t, levels)


g = {'json': json, 'litres_many': litres_many}
exec(compile(ast.Module(keep, []), 'core.py', 'exec'), g)
T = {'shape': 'rect', 'height_cm': 120, 'length_cm': 150, 'width_cm': 70, 'tank_l': 1200, 'outlet_cm': 5, 'mode': 'on'}
want = g['_curve'](T)
calls[0] = 0
a = g['curve'](T)
b = g['curve'](dict(T))
ok(a == want == b and calls[0] == 1, 'the same settings: worked out once (%d), the same answer as before' % calls[0])
a['l'][0] = -1
ok(g['curve'](T) == want and calls[0] == 1, 'a caller changing what it got: the kept copy unchanged')
c = g['curve'](dict(T, tank_l=1100))
ok(calls[0] == 2 and c == g['_curve'](dict(T, tank_l=1100)), 'a trial tank_l: worked out for it')
calls[0] = 0
for n in (1000, 1050, 1150):
    g['curve'](dict(T, tank_l=n))
g['curve'](dict(T, tank_l=1150))
ok(calls[0] == 3 and len(g['_curve_c']) == g['CURVE_KEEP'], 'the last %d kept, no more (%d worked out)' % (g['CURVE_KEEP'], calls[0]))
calls[0] = 0
g['curve'](T)
ok(calls[0] == 1, 'one pushed out by newer ones: worked out again')
calls[0] = 0
g['curve'](dict(T, height_cm=121))
ok(calls[0] == 1, 'the settings changed (height): worked out again')
ok(all(isinstance(v, str) for k, v in g['_curve_c']) and json.loads(g['curve_json'](T)) == want, 'kept as JSON text (not ~2 KB of float objects a curve on the Pico)')
ws = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'webreq.py')).read()
ok('curve_json(t), cache=cc' in ws and "'curve_json'" in ws, '/api/curve sends the kept text as it is (curve_json in webreq.NAMES)')
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
