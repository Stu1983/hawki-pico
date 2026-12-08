"""python3 tests/test_boost.py - boost groups (boost.py, v1.3.193): the groups checked and kept, a group boosted (each
room's temperature held for a time) and handed back to its schedules a room at a time, a second apart, each request
counted before it's sent; the group's last temperature and time kept as its next start; heat's loading (bound, let go
after) and the route."""
import ast, asyncio, json, os, sys, tempfile, time
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
sys.path.insert(0, FW)
import tado as TD
import boost as B
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


os.chdir(tempfile.mkdtemp())
NAMES = {'1': 'A', '2': 'B', '4': 'C', '5': 'D'}
st = TD.load_state()
st.update(home=77, gen='x', names=NAMES, used=[0, 0], quota=[20000, 19000, int(time.time())])
TD.save_state(st)

# the groups as the page sends them
ok(B.load() == [], 'no file: no groups')
g, v1 = B.save([{'n': '  Bedrooms ', 'r': ['1', 2, '2'], 't': 21, 'm': 60}, {'n': 'Hall', 'r': ['5'], 't': 40, 'm': 60}])
ok(g == [{'n': 'Bedrooms', 'r': ['1', '2'], 't': 21.0, 'm': 60}, {'n': 'Hall', 'r': ['5'], 't': None, 'm': None}],
   'kept: name trimmed, rooms as ids once each, a start out of range dropped (both, not half) (%s)' % g)
ok(B.load() == g, '...and read back the same')


def bad(gs, says):
    try:
        B.save(gs)
        ok(False, 'refused: ' + says)
    except ValueError as ex:
        ok(True, 'refused: %s (%s)' % (says, ex))
        ok(B.load() == g, '...and what was kept is untouched')


bad([{'n': '', 'r': ['1']}], 'no name')
bad([{'n': 'x' * 25, 'r': ['1']}], 'a name too long')
bad([{'n': 'Up', 'r': []}], 'no rooms')
bad([{'n': 'Up', 'r': ['9']}], "a room tado doesn't know")
bad([{'n': 'Up', 'r': ['1']}, {'n': 'up', 'r': ['2']}], 'two groups of the same name')
bad([{'n': 'G%d' % i, 'r': ['1']} for i in range(9)], 'more than 8 groups')
bad({'n': 'Up'}, 'not a list')
ok(B.temp(20.3) == 20.5 and B.temp(5) == 5.0 and B.mins(15) == 15, 'temperatures to the half degree; the shortest time 15 minutes')
for f, v in ((B.temp, 4.5), (B.temp, 25.5), (B.temp, True), (B.temp, '21'), (B.mins, 10), (B.mins, 721), (B.mins, 60.0)):
    try:
        f(v)
        ok(False, 'out of range refused: %r' % (v,))
    except ValueError:
        ok(True, 'out of range refused: %s(%r)' % (f.__name__, v))

# tado stood in for: each request recorded with the time it was sent
sent, naps, replies = [], [], []


def fake_call(fn, host, method, path, body, token, *a):
    sent.append((method, path, body, len(naps)))
    st_, head = replies.pop(0) if replies else (204, None)
    TD.QUOTA[1] = 18000
    return st_, b''


async def fake_nap(t):
    naps.append(t)

roomreads = []


async def fake_rooms(s, today):
    roomreads.append(today)
    return [{'id': 1, 'setting': {'power': 'ON', 'temperature': {'value': 22.0}}, 'manualControlTermination': {'type': 'TIMER', 'projectedExpiry': '2030-01-01T00:00:00Z'}}]

import ast as _ast


def real_sent(tok=lambda: 'T'):
    # heat.tado_sent itself (the count given back for a request that never left), bound to a token stand-in
    hs = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware', 'heat.py')).read()
    fn = [x for x in _ast.parse(hs).body if isinstance(x, _ast.FunctionDef) and x.name == 'tado_sent']
    d = {'tado': TD, 'tado_token': tok}
    exec(compile(_ast.Module(fn, []), 'heat.py', 'exec'), d)
    return d['tado_sent']


kept = []
tst = {'tok': ('T', time.time() + 600)}
B.bind({'now_keep': kept.append, 'quota_keep': lambda s: kept.append('quota'), 'tado_call': fake_call, 'tado_rooms': fake_rooms,
        'tado_st': tst, 'tado_token': lambda: 'T', 'tado_sent': real_sent()})
B.asyncio = type('A', (), {'sleep': staticmethod(fake_nap)})

r = asyncio.run(B.run('go', 0, 22, 90))
ok([x[:2] for x in sent] == [('POST', '/homes/77/rooms/1/manualControl'), ('POST', '/homes/77/rooms/2/manualControl')],
   'boosted: one POST a room of the group, nothing else (%s)' % [x[:2] for x in sent])
ok(json.loads(sent[0][2]) == {'setting': {'power': 'ON', 'temperature': {'value': 22.0}}, 'termination': {'type': 'TIMER', 'durationInSeconds': 5400}},
   "...each as tado X takes it: the temperature, held for the time (%s)" % sent[0][2])
ok(sent[1][3] > sent[0][3] and all(n >= 1 for n in naps), '...a second or more between requests (%s)' % naps)
ok(TD.load_state()['used'][1] == 2, '...each counted before it was sent (the rooms read again after count themselves: tado_rooms) (%s)' % TD.load_state()['used'])
ok(r['ok'] == ['1', '2'] and r['bad'] == {} and abs(r['until'] - (time.time() + 5400)) < 5, 'the result: both done, and when it ends (%s)' % r)
ok(B.load()[0]['t'] == 22.0 and B.load()[0]['m'] == 90 and r['groups'][0]['t'] == 22.0, "the group's temperature and time kept as its next start")
ok(roomreads and kept[-1][1]['1'][4] == TD.utc('2030-01-01T00:00:00Z'), 'every room read again after, the boost kept for the page to show')
ok(kept.count('quota') == 2, "what each reply said of tado's allowance kept")

sent.clear(); naps.clear()
replies[:] = [(404, None), (204, None)]
r = asyncio.run(B.run('stop', 0))
ok([x[0] for x in sent] == ['DELETE', 'DELETE'] and sent[0][2] is None and r['ok'] == ['1', '2'] and r['until'] is None,
   'stopped: one DELETE a room, back on its schedule; a room with no boost (404) is fine (%s)' % r)
ok(B.load()[0]['t'] == 22.0, "...and the group's start kept")

sent.clear()
replies[:] = [(401, None), (204, None), (500, None)]
tst['tok'] = ('T', 0)
r = asyncio.run(B.run('go', 0, 21, 30))
ok([x[0] for x in sent] == ['POST', 'POST', 'POST'] and tst['tok'] is None, 'a login refused: renewed and asked again once (%s)' % sent)
ok(r['ok'] == ['1'] and r['bad'] == {'2': 'tado said 500'}, 'a room tado refuses is said, the rest done (%s)' % r)

# before anything is sent
try:
    asyncio.run(B.run('go', 0, 21, 30, 'Hall'))
    ok(False, "a group's name not the one the page showed (changed on another page): refused")
except ValueError:
    ok(True, "a group's name not the one the page showed (changed on another page): refused")
try:
    asyncio.run(B.run('go', 0, 21, 30, 'Bedrooms', ['2']))
    ok(False, "same name, other rooms than the page showed (changed on another page): refused")
except ValueError:
    ok(True, "same name, other rooms than the page showed (changed on another page): refused")
sent.clear()
for args, says in ((('go', 5, 21, 30), 'no such group'), (('go', 0, 26, 30), 'a temperature out of range'), (('go', 0, 21, 5), 'too short a time'),
                   (('jump', 0), 'not boost or stop'), (('go', True, 21, 30), 'a group that is not a number')):
    try:
        asyncio.run(B.run(*args))
        ok(False, 'refused: ' + says)
    except ValueError:
        ok(not sent, 'refused, nothing sent: ' + says)
s = TD.load_state()
s['used'] = [s['used'][0], TD.budget(s) - 2]
TD.save_state(s)
try:
    asyncio.run(B.run('go', 0, 21, 30))
    ok(False, 'not enough of the allowance for every room: refused')
except TD.Limit as ex:
    ok(not sent, 'not enough of the allowance for every room (and the read after): refused before anything is sent (%s)' % ex)
s['used'][1] = TD.budget(s) - 4
TD.save_state(s)
B.save([{'n': 'Most', 'r': ['1', '2', '4']}])


def lim_call(fn, host, method, path, body, token, *a):
    sent.append(path)
    return 204, b''

B.tado_call = lim_call
r = asyncio.run(B.run('go', 0, 21, 30))
ok(len(sent) == 3 and r['ok'] == ['1', '2', '4'], 'just enough: every room (%s)' % r)
s = TD.load_state()
s['quota'] = [20000, 2, int(time.time())]  # (tado says next to none left; the Pico's own count fine)
s['used'][1] = 0
TD.save_state(s)
sent.clear()
try:
    asyncio.run(B.run('go', 0, 21, 30))
    ok(False, "tado says it's all but used up: refused")
except TD.Limit:
    ok(not sent, "tado says it's all but used up: refused before anything is sent")
s['quota'] = [20000, 19000, int(time.time())]
s['gen'] = 'v3'
TD.save_state(s)
try:
    asyncio.run(B.run('go', 0, 21, 30))
    ok(False, 'needs tado X')
except ValueError:
    ok(True, 'needs tado X: refused for the older tado')

# tado's own count (Codex): 5 left by tado's reckoning, its 3 kept back: 2 can go - a group of 2 (and the read after) refused
B.tado_call = lim_call
B.save([{'n': 'Two', 'r': ['1', '2']}])
s = TD.load_state()
s['gen'] = 'x'
s['used'][1] = 0
s['quota'] = [20000, 5, int(time.time())]
TD.save_state(s)
sent.clear()
try:
    asyncio.run(B.run('go', 0, 21, 30))
    ok(False, "tado says 5 left (3 kept back): a group of 2 refused before anything's sent")
except TD.Limit as ex:
    ok(not sent, "tado says 5 left (3 kept back): a group of 2 refused before anything's sent (%s)" % ex)
s['quota'] = [20000, 6, int(time.time())]
TD.save_state(s)
ok(B.left(TD.load_state(), int(time.time()) // 86400 - 10957) == 3, '...6 left: 3 can go')
s['quota'] = [20000, 5, int(time.time()) - 2 * 86400]
TD.save_state(s)
ok(B.left(TD.load_state(), int(time.time()) // 86400 - 10957) > 100, "...an old day's count from tado: not held against today")
s['quota'] = [20000, 0, int(time.time()), int(time.time()) + 3 * 86400]  # (a refill 3 days ahead: a clock gone back)
TD.save_state(s)
lt = B.left(TD.load_state(), int(time.time()) // 86400 - 10957)
try:
    s2 = TD.load_state(); TD.spend(s2, int(time.time()) // 86400 - 10957); sp = True
except TD.Limit:
    sp = False
ok(lt > 100 and sp, "...a refill time 3 days ahead (a clock gone back): not believed, left as spend() has it - both let requests go (%d, %s; Codex)" % (lt, sp))
s['quota'] = [20000, 19000, int(time.time())]
TD.save_state(s)
# another tado home connected (a new login): the old home's groups never used on its rooms
s['home'] = 78
TD.save_state(s)
ok(B.load() == [], "another home connected: the old home's groups not shown nor used")
s['home'] = 77
TD.save_state(s)
ok(B.load()[0]['n'] == 'Two', '...back on the first home: its groups again')

# --- Codex's bug hunt (2026-12-08), each a sequence that went wrong in v1.3.193-197
B.tado_call = lim_call
s = TD.load_state(); s.update(home=77, gen='x', names=NAMES, used=[s['used'][0], 0], quota=[20000, 19000, int(time.time())]); TD.save_state(s)
gs, v = B.save([{'n': 'Kids', 'r': ['1', '2']}, {'n': 'Hall', 'r': ['5']}])
h0, v0, _ = B.state()
ok(h0 == 77 and v0 == v, 'the page is told the home and how many saves so far (%s, %s)' % (h0, v0))
# 1. a page still showing home 77's groups, tado switched to home 78 (which has a room 1 too): never saved or boosted there
s['home'] = 78; TD.save_state(s)
for what, f in (('saved', lambda: B.save([{'n': 'Kids', 'r': ['1']}], 77, v0)), ('boosted', lambda: asyncio.run(B.run('go', 0, 21, 30, 'Kids', ['1', '2'], 77)))):
    sent.clear()
    try:
        f(); ok(False, 'a page showing another home: refused (%s)' % what)
    except ValueError as ex:
        ok(not sent and 'another home' in str(ex), "a page showing another home's groups: refused, nothing sent (%s: %s)" % (what, ex))
ok(B._file().get('h') == 77, "...and home 77's groups untouched on flash")
s['home'] = 77; TD.save_state(s)
# ...away to home 78, a group saved there, and back: home 77's old page still refused (the count never starts again, Codex)
ha, va, ga = B.state()
s['home'] = 78; TD.save_state(s); B.save([{'n': 'Theirs', 'r': ['1']}], 78, B.state()[1])
s['home'] = 77; TD.save_state(s); B.save([{'n': 'New here', 'r': ['2']}], 77, B.state()[1])
try:
    B.save([], 77, va); ok(False, 'a page from before a switch away and back: refused')
except ValueError:
    ok(B.load()[0]['n'] == 'New here', 'a page from before a switch to another home and back: its Delete refused (count %d, now %d)' % (va, B.state()[1]))
B.save(ga, 77, B.state()[1])
# 4. another page saved meanwhile: an old page's save refused (not saved over), and a boost's reply carries the groups as kept NOW
v0 = B.state()[1]
B.save([{'n': 'Kids', 'r': ['1', '2']}, {'n': 'Hall', 'r': ['5']}], 77, v0)
try:
    B.save([{'n': 'Old page', 'r': ['1']}], 77, v0); ok(False, 'a save from a page showing an older version: refused')
except ValueError as ex:
    ok('changed' in str(ex) and B.load()[0]['n'] == 'Kids', 'a save from a page showing an older version: refused, not saved over (%s)' % ex)
async def rename_meanwhile(t):
    naps.append(t)
    if len(naps) == 1:
        h, v, g2 = B.state(); g2[0]['n'] = 'Renamed on tab B'; B.save(g2, h, v)
B.asyncio = type('A', (), {'sleep': staticmethod(rename_meanwhile)})
naps.clear()
r = asyncio.run(B.run('go', 0, 21, 30, 'Kids', ['1', '2'], 77))
B.asyncio = type('A', (), {'sleep': staticmethod(fake_nap)})
ok(r['groups'][0]['n'] == 'Renamed on tab B' and r['v'] == B.state()[1], "a boost's reply: the groups as kept now (renamed meanwhile on another page), with their save count (%s)" % r['groups'][0]['n'])
# 2. tado took room 1 away: a change to another group still saves; the group with it keeps it until changed
h, v, gs = B.state()
s['names'] = {'2': 'B', '4': 'C', '5': 'D'}; TD.save_state(s)
gs[1]['n'] = 'Landing'
try:
    gs2, v = B.save(gs, h, v)
    ok(gs2[1]['n'] == 'Landing' and gs2[0]['r'] == ['1', '2'], "a room tado no longer has: other groups still change (%s)" % gs2)
except ValueError as ex:
    ok(False, "a room tado no longer has: other groups still change (%s)" % ex)
try:
    B.save(gs2 + [{'n': 'New', 'r': ['1']}], h, v); ok(False, '...but it is never put in a new group')
except ValueError:
    ok(True, '...but it is never put in a group that did not have it')
try:
    B.save([dict(gs2[0], n='Kids2')] + gs2[1:], h, v); ok(False, '...nor kept by a group renamed (a new group to the check)')
except ValueError:
    ok(True, '...a group renamed has to drop it (it counts as a new group)')
s['names'] = {}; TD.save_state(s)  # (tado lists no rooms at all now)
try:
    B.save(B.load() + [{'n': 'Sneak', 'r': ['1']}], *B.state()[:2]); ok(False, 'tado lists no rooms: a new group with an old room refused')
except ValueError:
    ok(True, 'tado lists no rooms: a new group with an old room refused (Codex)')
gs3, _ = B.save(B.load(), *B.state()[:2])
ok(gs3[0]['r'] == ['1', '2'], '...the groups as they were still save (%s)' % gs3)
s['names'] = NAMES; TD.save_state(s)
# 5. boost.json damaged (good JSON, a bad group): that group left out, the rest kept and usable
with open(B.FILE, 'w') as f:
    json.dump({'h': 77, 'v': 9, 'g': [{'n': 'broken', 'r': None}, {'n': 'Fine', 'r': ['2']}, 7, {'n': 'fine', 'r': ['4']}]}, f)
h, v, gs = B.state()
ok(gs == [{'n': 'Fine', 'r': ['2'], 't': None, 'm': None}] and v == 9, 'a damaged group (no rooms), a number, a second "fine": left out, the rest kept (%s)' % gs)
sent.clear()
r = asyncio.run(B.run('go', 0, 21, 30))
ok(r['ok'] == ['2'], '...and boosted all the same (%s)' % r)
# 3. the boost went but reading the rooms back failed: the rooms' last reading says so, so the page shows it (and Stop)
async def rooms_fail(s, today):
    raise OSError('connection reset')
tst['now'] = (int(time.time()) - 60, {'2': [19.0, 18.0, 0, 50, None]})
B.tado_rooms = rooms_fail
kept.clear()
r = asyncio.run(B.run('go', 0, 21.5, 45))
ok(tst['now'][1]['2'][4] == r['until'] and tst['now'][1]['2'][1] == 21.5 and kept, 'read back failed after a boost: the room shown boosted to 21.5 till its end all the same (%s)' % tst['now'][1]['2'])
r = asyncio.run(B.run('stop', 0))
ok(tst['now'][1]['2'][4] is None, '...and after a stop: back on its schedule (%s)' % tst['now'][1]['2'])
B.tado_rooms = fake_rooms

# heat: loaded only while used, the names it needs bound from heat, busy given back
src = open(os.path.join(FW, 'heat.py')).read()
tree = ast.parse(src)
htop = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))} | \
       {t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
ok(all(k in htop for k in B.NEEDS), 'every name boost takes from heat is one of heat\'s own (%s)' % [k for k in B.NEEDS if k not in htop])
bsrc = open(os.path.join(FW, 'boost.py')).read()
btop = {n.name for n in ast.parse(bsrc).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
used = {n.id for n in ast.walk(ast.parse(bsrc)) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
import builtins
bt = ast.parse(bsrc)
local = {n.id for n in ast.walk(bt) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} | {a.arg for n in ast.walk(bt) if isinstance(n, ast.arguments) for a in n.args} | \
        {n.name for n in ast.walk(bt) if isinstance(n, ast.ExceptHandler) and n.name}
loose = sorted(x for x in used - btop - local - set(B.NEEDS) - set(dir(builtins)) if x not in vars(B))
ok(not loose, 'boost.py: no name left unbound (%s)' % loose)
keep = [x for x in tree.body if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)) and x.name in ('_boost_mod', 'tado_boost', 'boost_groups')]
turns = []


async def turn():
    turns.append(1)
    hg['tado_st']['busy'] = True

hg = {'sys': sys, 'tado_st': {'busy': False}, 'tado_turn': turn, 'now_keep': kept.append, 'quota_keep': lambda s: None,
      'tado_call': lim_call, 'tado_rooms': fake_rooms, 'tado_token': lambda: 'T', 'tado_sent': real_sent()}
exec(compile(ast.Module(keep, []), 'heat.py', 'exec'), hg)
sys.modules.pop('boost', None)
ok(hg['boost_groups']()['groups'] == B.load() and B.load() and 'boost' not in sys.modules, 'the groups read through heat: boost.py let go after')
s['gen'] = 'x'
TD.save_state(s)
r = asyncio.run(hg['tado_boost']('go', 0, 21, 30))
ok(turns and r['ok'] and not hg['tado_st']['busy'] and 'boost' not in sys.modules, "a boost through heat: tado's turn taken, given back, boost.py let go (%s)" % r['ok'])
try:
    asyncio.run(hg['tado_boost']('go', 9, 21, 30))
except ValueError:
    pass
ok(not hg['tado_st']['busy'] and 'boost' not in sys.modules, '...refused: given back all the same')

# the route: in webreq, signed in to change anything
wr = open(os.path.join(FW, 'webreq.py')).read()
core = open(os.path.join(FW, 'core.py')).read()
ok("path == '/api/tado/boost'" in wr and "'tado_boost'" in wr and "'boost_groups'" in wr, 'the route in webreq.py, its names in NAMES')
ok("'/api/tado/boost'" in core.split('MUTATING = ')[1].split(')')[0], '...in MUTATING: a PIN needed to change anything')
sys.exit(1 if fails else 0)
