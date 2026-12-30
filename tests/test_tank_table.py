"""python3 tests/test_tank_table.py - the measured tank's table worked out quickly (v1.3.116): tankcalc._rates gives
exactly what _rib_rate - _win_rate give, height by height, for all sorts of settings (6.7 s -> a fraction of a second
on the Pico); the table's key holds everything the table is made from; other settings don't make another table."""
import ast, os, random, re, sys
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
sys.path.insert(0, FW)
import tankcalc as T
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


def old_table(t, H, cap):  # the table as v1.3.115 and before worked it out
    n = int(H / T.STEP) + 1
    zs = [min(H, i * T.STEP) for i in range(n)]
    if zs[-1] < H:
        zs.append(H)
    vs = T.array('f', bytes(4 * len(zs)))
    prev_r, c = T._rib_rate(t, 0) - T._win_rate(t, 0), 0.0
    for i in range(1, len(zs)):
        r = T._rib_rate(t, zs[i]) - T._win_rate(t, zs[i])
        c += (r + prev_r) / 2 * (zs[i] - zs[i - 1])
        vs[i] = c
        prev_r = r
    a0 = (cap - c) / H
    for i in range(len(zs)):
        vs[i] += a0 * zs[i]
    return vs


R = random.Random(7)
BASE = {'shape': 'cuboid', 'window_model': 'measured', 'height_cm': 173, 'length_cm': 173, 'width_cm': 69, 'capacity_l': 1306, 'tank_l': 1306,
        'outlet_cm': 8, 'windows': 2, 'win_bottom_cm': 40, 'win_top_cm': 130, 'win_outer_w_cm': 30, 'win_inner_w_cm': 12, 'win_inner_h_cm': 60, 'win_flat_cm': 20,
        'ribs_cm': [35, 85, 135], 'rib_h_cm': 12, 'rib_depth_cm': 1.5, 'name': 'A', 'reserve_l': 100}
cases = [dict(BASE)]
for i in range(300):
    t = dict(BASE)
    for k in ('win_bottom_cm', 'win_top_cm', 'win_outer_w_cm', 'win_inner_w_cm', 'win_inner_h_cm', 'win_flat_cm', 'outlet_cm', 'rib_h_cm', 'rib_depth_cm', 'width_cm', 'length_cm', 'height_cm'):
        c = R.random()
        if c < 0.15:
            t.pop(k, None) if k not in ('width_cm', 'length_cm', 'height_cm') else None
        elif c < 0.25 and k not in ('width_cm', 'length_cm', 'height_cm'):
            t[k] = ''
        elif c < 0.35:
            t[k] = str(round(R.uniform(1, 150), 1))  # (a setting kept as text)
        else:
            t[k] = round(R.uniform(0.5, 180), 1)
    t['windows'] = R.choice([0, 1, 2, 3, '2', '', None])
    t['ribs_cm'] = R.choice([[], None, [R.uniform(0, 180) for _ in range(R.randint(1, 5))], ['35', 85.5]])
    cases.append(t)
same = worst = 0
for t in cases:
    rate = T._rates(t)
    H = float(t['height_cm']) * 10
    zs = [0, 0.0, H] + [R.uniform(-50, H + 50) for _ in range(40)] + [i * T.STEP for i in range(0, int(H / T.STEP) + 1, 7)]
    if all(rate(z) == T._rib_rate(t, z) - T._win_rate(t, z) for z in zs):
        same += 1
ok(same == len(cases), 'ribs minus windows at any height: the same to the last bit as _rib_rate - _win_rate, %d of %d sets of settings (missing, blank, text, no windows, no ribs)' % (same, len(cases)))
# odd settings: fail, or not, exactly as the per-height way did
def both(t, z):
    out = []
    for f in (lambda: T._rib_rate(t, z) - T._win_rate(t, z), lambda: T._rates(t)(z)):
        try:
            out.append(f())
        except Exception as ex:
            out.append(type(ex))
    return out


for why, t in (('no windows or ribs, an outlet that is not a number', {'windows': 0, 'ribs_cm': None, 'outlet_cm': 'bad'}),
               ('a window height that is not a number (nan), a width that is text', {'windows': 1, 'win_bottom_cm': 'nan', 'win_top_cm': 100, 'win_outer_w_cm': 'bad'}),
               ('ribs, an outlet that is not a number', {'windows': 0, 'ribs_cm': [30], 'outlet_cm': 'bad'}),
               ('a rib that is text', {'ribs_cm': ['x'], 'length_cm': 100, 'width_cm': 50}),
               ('windows that is not a number', {'windows': 'two'}),
               ('a window upside down', {'windows': 2, 'win_bottom_cm': 90, 'win_top_cm': 40, 'win_outer_w_cm': 'bad'})):
    o = both(t, 500)
    ok(o[0] == o[1], 'odd settings, %s: as before (%s)' % (why, o[1]))
T._tables.clear()
k1 = {'shape': 'cuboid', 'window_model': 'measured', 'height_cm': 100, 'capacity_l': 1000}
T._litres(k1, 500)
try:
    T._litres(dict(k1, windows='None'), 500)
    ok(False, "the text 'None' for windows: refused")
except ValueError:
    ok(True, "a missing setting and the text 'None' are not one key: the text is refused, as before")
tb = 0
for t in cases[:60]:
    T._tables.clear()
    H, cap = float(t['height_cm']) * 10, float(t['capacity_l'])
    new = T._measured_table(t, H, cap)[1]
    tb += list(new) == list(old_table(t, H, cap))
ok(tb == 60, 'the table itself: every figure as before (%d of 60 tanks)' % tb)
# the key: everything the table is worked out from
src = open(os.path.join(FW, 'tankcalc.py')).read()
fn = dict((x.name, ast.get_source_segment(src, x)) for x in ast.parse(src).body if isinstance(x, ast.FunctionDef))
used = set(re.findall(r"_f\(t, '(\w+)'", fn['_win_rate'] + fn['_rib_rate'] + fn['_rates'])) | set(re.findall(r"t\.get\('(\w+)'\)", fn['_win_rate'] + fn['_rib_rate'] + fn['_rates']))
ok(used and used <= set(T.SHAPE_KEYS), 'every setting the rates read is in the key (%s)' % sorted(used - set(T.SHAPE_KEYS)))
T._tables.clear()
a = T.reading(BASE, 700)
n1 = len(T._tables)
for k in T.SHAPE_KEYS:
    t = dict(BASE)
    t[k] = [36, 85, 135] if k == 'ribs_cm' else (3 if k == 'windows' else float(BASE[k]) + 1)
    T._tables.clear()
    T.reading(BASE, 700)
    T.reading(t, 700)
    ok(len(T._tables) == n1 + 1, 'a change to %s: its own table' % k)
T._tables.clear()
T.reading(BASE, 700)
T.reading(dict(BASE, name='B', reserve_l=50, mode='standby', group='g1', notes='x'), 700)
ok(len(T._tables) == n1, 'a linked tank (another name, reserve, mode): the same table, not another')
ok(a == T.reading(dict(BASE, name='B'), 700) and a[0] is not None, 'and the same reading (%s)' % (a,))
# reading(): what litres() and above() give, for every kind of tank and level
def old_reading(t, lvl):
    v = T.litres(t, lvl)
    if v is None:
        return None, None
    cap = T.above(t)
    return round(v, 1), (round(100.0 * v / cap, 1) if cap > 0 else None)


n = bad = 0
for t in cases[:120]:
    for extra in ({}, {'tank_l': ''}, {'tank_l': None}, {'window_model': 'standard'}, {'shape': 'horizontal'}, {'shape': 'vertical'}, {'outlet_cm': 0}, {'tank_l': 30}):
        t2 = dict(t, **extra)
        for lvl in (None, 16383, 16382, 0, -5, 1, 300, 700.5, 1290, 1729, 1730, 1731, 5000):
            n += 1
            try:
                want = old_reading(t2, lvl)
            except Exception as ex:
                want = type(ex)
            try:
                got = T.reading(t2, lvl)
            except Exception as ex:
                got = type(ex)
            if got != want:
                bad += 1
                if bad < 4:
                    print('   differs:', extra, lvl, got, want)
ok(bad == 0, 'reading() gives what litres() and above() give: %d tanks and levels (unknown, nearly empty, past either end, no whole-tank figure)' % n)
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
