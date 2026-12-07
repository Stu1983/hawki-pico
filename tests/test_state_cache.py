"""python3 tests/test_state_cache.py - /api/state without reading the flash for every answer (v1.3.127): tado's
figures from tado.json kept until that file changes (tado.SGEN), the update's two files kept 5 s (decisions ask fresh).
Measured on the Pico: 37 ms + 15 ms of a 76 ms answer, and enough memory to set a collection off."""
import ast, json, os, sys, tempfile, types
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
sys.path.insert(0, FW)
import tado
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


def pick(src, names):
    tree = ast.parse(src)
    return ast.Module([n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names
                       or isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in names for t in n.targets)], [])


os.chdir(tempfile.mkdtemp())
# ---- update_info
core = open(os.path.join(FW, 'core.py')).read()
clock, opens = [100], []
real_open = open


def counting_open(n, *a):
    opens.append(n)
    return real_open(n, *a)


stats = []
fos = types.SimpleNamespace(stat=lambda n: (stats.append(n), os.stat(n))[1])
g = {'json': json, 'os': fos, 'open': counting_open, 'mono_s': lambda: clock[0], 'VERSION': '1.3.127', 'boot_why': None, 'BOOT': 7}
exec(compile(pick(core, ('update_info', '_upd', 'UPD_KEEP_S')), 'core.py', 'exec'), g)
ui = g['update_info']
a = ui()
ok(a == {'version': '1.3.127', 'last': None, 'pending': False, 'why': None, 'boot': 7} and len(opens) == 1 and len(stats) == 1, 'the first answer looks at both files')
json.dump({'ok': True, 'to': '1.3.127'}, real_open('upd.last', 'w'))
real_open('upd.pending', 'w').write('{}')
clock[0] += 4
b = ui()
ok(b == a and len(opens) == 1 and len(stats) == 1, 'asked again within 5 s: the same answer, the flash not touched')
c = ui(True)
ok(c['pending'] is True and c['last'] == {'ok': True, 'to': '1.3.127'} and len(opens) == 2, 'asked fresh (a decision rests on it): looked up now')
ok(ui() == c and len(opens) == 2, "and the pages' copy is that one from then on")
os.remove('upd.pending')
clock[0] += 5
ok(ui()['pending'] is False and len(opens) == 3, '5 s on: looked up again (the update confirmed meanwhile shows)')
clock[0] -= 50
ok(ui() is not None and len(opens) == 4, 'the clock gone backwards: looked up, never an old copy kept for ever')
ok(g['UPD_KEEP_S'] <= 5, "kept 5 s at most (each page asks every 10 s: never two answers from one look for the same page)")
for where, n in (('core.py', 3), ('webreq.py', 2)):
    s = open(os.path.join(FW, where)).read()
    ok(s.count("update_info(True)['pending']") == n and "update_info()['pending']" not in s, where + ': every decision on "an update not yet confirmed" asks fresh')
# ---- tado_view
heat = open(os.path.join(FW, 'heat.py')).read()
day = [9800]
loads = [0]
real_load = tado.load_state


def load_counted(d='.'):
    loads[0] += 1
    return real_load(d)


tado.load_state = load_counted
cfg = {'tado': {'rt': 'x'}}
st = {'pending': None, 'err': None, 'at': 5, 'busy': False}
h = {'tado': tado, 'cfg': cfg, 'tado_st': st, 'time': types.SimpleNamespace(time=lambda: 1796500000), 'weather': types.SimpleNamespace(day_of=lambda t: day[0], D2000=946684800), 'NOW_KEEP': 5}
exec(compile(pick(heat, ('tado_view', '_tv', 'now_every', 'sched_every')), 'heat.py', 'exec'), h)
tv = h['tado_view']


def plain():  # (as it was before: everything from the file, every time)
    s = real_load()
    c = cfg.get('tado') or {}
    return {'on': bool(c.get('rt')), 'pending': None, 'err': st['err'], 'where': st.get('where'), 'at': st['at'], 'busy': st['busy'],
            'rooms': len(s.get('names') or {}), 'days': tado.done_n(s), 'used': s['used'][1] if s['used'][0] == day[0] else 0,
            'budget': tado.budget(s), 'quota': (s.get('quota') or [None])[0], 'now_every': h['now_every'](s), 'sched_every': h['sched_every'](s), 'sched_err': s.get('sched_err'),
            'filling': bool(c.get('rt')) and bool(tado.plan(dict(s, used=[day[0], 0]), day[0], len(s.get('names') or {}) or 1)[1:]),
            'now_gap': _gap(s)}


def _gap(s):  # (v1.3.191: the paced gap to the next 'now' reading, as heat.now_gap works it out)
    u = s['used'][1] if s['used'][0] == day[0] else 0
    left = tado.budget(s) - u - 5
    return None if left <= 0 else int(max(h['now_every'](s), (946684800 + (day[0] + 1) * 86400 - h['time'].time()) / left))


s = real_load()
s.update(home=1, names={'1': 'A', '2': 'B'}, used=[9800, 17], first=9790, quota=[20000, 19000, 0], gen='x')
tado.save_state(s)
v = tv()
ok(v == plain() and v['rooms'] == 2 and v['used'] == 17 and v['budget'] == 3000 and loads[0] == 1, 'the first answer reads tado.json: %s' % dict((k, v[k]) for k in ('rooms', 'used', 'budget', 'days', 'filling')))
for _ in range(5):
    v2 = tv()
ok(v2 == v and loads[0] == 1, 'five more answers: the same, the file not read')
st.update(err='tado said 500', busy=True, at=9)
v3 = tv()
ok(v3['err'] == 'tado said 500' and v3['busy'] is True and v3['at'] == 9 and v3 == plain() and loads[0] == 1, "what the task says now (busy, the error) is never kept: always this moment's")
v3['rooms'] = 99
ok(tv()['rooms'] == 2, 'an answer changed by its reader does not change the next')
s['used'] = [9800, 18]
tado.save_state(s)
ok(tv()['used'] == 18 and loads[0] == 2 and tv() == plain(), 'the state saved (a request counted): read again, once')
day[0] = 9801
ok(tv()['used'] == 0 and loads[0] == 3 and tv() == plain(), "a new day: read again (today's count starts at 0)")
cfg['tado'] = {}
ok(tv()['on'] is False and tv()['filling'] is False and loads[0] == 4 and tv() == plain(), 'tado let go: worked out again')
tado.forget()
ok(tv()['rooms'] == 0 and tv() == plain(), 'tado forgotten (its files gone): nothing of the old home shown')
wsrc = open(os.path.join(FW, 'webreq.py')).read()
ok("if name == 'tado.json' and sys.modules.get('tado'):\n                sys.modules['tado'].SGEN[0] += 1" in wsrc and tado.SFILE == 'tado.json', 'tado.json put on by maintenance: counted as a change too')
n0 = tado.SGEN[0]
try:
    tado.save_state({'x': object()})  # (cannot be written: the gen moved on all the same, before the write)
except TypeError:
    pass
ok(tado.SGEN[0] > n0, 'a save that fails part-way still counts as a change')
# v1.3.191: now_gap - the usual pace with plenty left, stretched to last to midnight (UTC) when little is, None when none
s7 = real_load()
day0 = day[0]
day[0] = (1796500000 - 946684800) // 86400  # (the pretend clock's own day: the rest of it is what the gap spreads over)
s7['quota'] = [20000, 19000, 0]  # (the big allowance: 3000 a day here)
for used_, want in ((17, 'usual'), (2990, 'stretched'), (2995, None), (None, 'unknown')):  # (budget 3000, 5 kept)
    s7['used'] = [day[0], used_ if used_ is not None else 0]
    tado.save_state(s7)
    h['_tv'][0] = None
    if used_ is None:
        h['time'] = types.SimpleNamespace(time=lambda: 946688400)
        dsave, day[0] = day[0], 1
        h['_tv'][0] = None
        g = h['tado_view']()
        day[0] = dsave
        h['time'] = types.SimpleNamespace(time=lambda: 1796500000)
        ok(g['now_gap'] is None and g['used'] is None, "the clock not set: no gap claimed")
        continue
    g = h['tado_view']()
    if want == 'usual':
        ok(g['now_gap'] == 900, 'plenty left: the usual 15 minutes (%s)' % g['now_gap'])
    elif want == 'stretched':
        ok(g['now_gap'] > 900 and g['now_gap'] == _gap(s7), 'five left beyond the kept five: stretched to last the day (%s s)' % g['now_gap'])
    else:
        ok(g['now_gap'] is None, 'none left beyond the kept five: none more today')
day[0] = day0
print('\n%d failed' % fails if fails else '\nall passed')
h['time'] = types.SimpleNamespace(time=lambda: 946688400)  # (a start before the clock is set: day_of says year 2000)
day[0] = 1
h['_tv'][0] = None
ok(h['tado_view']()['used'] is None, "the clock not set yet: tado's count today not known (None), not 0")
U = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware', 'ui.html')).read()
HH = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware', 'hist.html')).read()
ok("(t.used!=null?' · '+t.used+' of '+t.budget+' requests used today':'')" in U and "t.budget!=null&&t.used!=null?Math.max(0,t.budget-t.used):null" in HH,
   "...and the pages say nothing of it then (Config never 'null of 3000', the Heating page never counts it as 0: Codex)")
h['time'] = types.SimpleNamespace(time=lambda: 1796500000)
sys.exit(1 if fails else 0)
