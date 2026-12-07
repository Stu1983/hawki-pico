"""python3 tests/test_sched_keep.py - v1.3.162: the nightly read of every room's schedule (heat.tado_sched) goes over one
kept-open connection, and a room that can't be read keeps the schedule it had (2026-12-07: 4 rooms of 18 read, and the
file written with those 4 alone). tado's answers stood in for."""
import ast, asyncio, json, os, sys, tempfile, types
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import tado as TD
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


src = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'heat.py')).read()
keep = [x for x in ast.parse(src).body if isinstance(x, (ast.AsyncFunctionDef, ast.FunctionDef)) and x.name in ('tado_sched', 'sched_every', 'tado_sched_retry', '_sched_keep') or isinstance(x, ast.Assign) and ('SCHED_RETRY_S' in ast.dump(x.targets[0]) or '_sedit' in ast.dump(x.targets[0]))]
os.chdir(tempfile.mkdtemp())
ROOMS = [str(i) for i in range(1, 19)]
OLD = dict((r, [['MONDAY', '00:00', '24:00', 10.0 + int(r)]]) for r in ROOMS)
OLD['_kinds'] = {'1': 'VA04', '7': 'RU04'}
calls = []
fail = [set()]
mem = [False]


def tado_get(host, path, s, today, sess=None):
    rid = path.split('/')[4]
    calls.append((host, rid, sess))
    if rid in fail[0]:
        raise OSError(12)
    return {'schedule': [{'dayType': 'MONDAY', 'start': '00:00', 'end': '24:00', 'setting': {'power': 'ON', 'temperature': {'value': 20.0}}}]}


async def web_quiet():
    pass


real_pick = TD.sched_pick


def pick(keys, name=None):
    if mem[0]:
        raise MemoryError()
    return real_pick(keys, name)


class Sess:
    made = []

    def __init__(self, host):
        self.host, self.closed = host, False
        Sess.made.append(self)

    def close(self):
        self.closed = True


tdm = types.SimpleNamespace(**{k: getattr(TD, k) for k in dir(TD) if not k.startswith('__')})
real_items = TD._top_items


def items(fh):  # (v1.3.169: the old file copied in one pass through tado._top_items; out of memory faked there too)
    if mem[0]:
        raise MemoryError()
    for kv in real_items(fh):
        if mem[0]:
            raise MemoryError()
        yield kv


tdm.Session, tdm.sched_pick, tdm._top_items = Sess, pick, items
tl = types.SimpleNamespace(take=lambda: tl.n.append(1), n=[])
g = {'tado': tdm, 'tado_get': tado_get, 'web_quiet': web_quiet, 'gc': types.SimpleNamespace(collect=lambda: None), 'json': json, 'os': os,
     'asyncio': types.SimpleNamespace(sleep=lambda n: web_quiet()), 'tlsres': tl, 'tado_st': {}, 'time': types.SimpleNamespace(time=lambda: CLK[0])}
CLK = [10 ** 9]
exec(compile(ast.Module(keep, []), 'heat.py', 'exec'), g)
saved = []
tdm.save_state = lambda s: saved.append(dict(s))
tdm.budget = lambda s: 20000


def run(failing=(), memerr=False):
    with open(TD.SCHED, 'w') as f:
        json.dump(OLD, f)
    calls.clear(); Sess.made.clear(); fail[0] = set(failing); mem[0] = memerr
    s = {'names': dict((r, 'Room ' + r) for r in ROOMS), 'gen': 'x', 'home': 1, 'used': [100, 0], 'sched_at': 0}
    asyncio.run(g['tado_sched'](s, 100))
    return s, json.load(open(TD.SCHED))


s, f = run(failing=[str(i) for i in range(5, 19)])
ok(len(Sess.made) == 1 and Sess.made[0].host == TD.HOPS and Sess.made[0].closed and all(c[2] is Sess.made[0] for c in calls),
   'one kept-open connection to hops for every room, closed after')
ok(len(calls) == 18, 'every room asked once')
ok(all(f[r] == [['MONDAY', '00:00', '24:00', 20.0]] for r in ['1', '2', '3', '4']), 'the rooms read have their new schedule')
ok(all(f[r] == OLD[r] for r in ROOMS[4:]), 'the 14 rooms not read keep the schedule they had (not lost)')
ok(f['_kinds'] == OLD['_kinds'], "the rooms' kinds kept")
ok(s['sched_err'] and s['sched_err'].startswith('14 of 18 rooms not read (5: '), 'the failure said in the state: ' + str(s['sched_err']))
ok(s['sched_at'] == 100 and tl.n, 'tried tonight (not again every minute), the TLS block held again')

s, f = run()
ok(all(f[r] == [['MONDAY', '00:00', '24:00', 20.0]] for r in ROOMS) and f['_kinds'] == OLD['_kinds'] and s['sched_err'] is None,
   'all read: all new, kinds kept, no error')

s, f = run(failing=ROOMS)
ok(f == OLD and s['sched_err'].startswith('18 of 18'), 'none read: the file untouched')

s, f = run(failing=['3'], memerr=True)
ok(f == OLD, 'the old file can\'t be read for the rooms not read (out of memory): the file untouched, nothing lost')

for txt in ('{"1": [["MONDAY", "00:0', '[1, 2]'):
    open(TD.SCHED, 'w').write(txt)
    calls.clear(); fail[0] = {'3'}; mem[0] = False
    s = {'names': dict((r, 'Room ' + r) for r in ROOMS), 'gen': 'x', 'home': 1, 'used': [100, 0], 'sched_at': 0}
    asyncio.run(g['tado_sched'](s, 100))
    ok(open(TD.SCHED).read() == txt, 'an old file that can\'t be read (%s), a room not read: the file untouched' % txt[:12])
    fail[0] = set()
    asyncio.run(g['tado_sched'](dict(s, sched_at=0), 100))
    ok(len(json.load(open(TD.SCHED))) == 18, '...and with every room read it is written fresh')
os.remove(TD.SCHED)
fail[0] = {'3'}
s = {'names': dict((r, 'Room ' + r) for r in ROOMS), 'gen': 'x', 'home': 1, 'used': [100, 0], 'sched_at': 0}
asyncio.run(g['tado_sched'](s, 100))
ok(len(json.load(open(TD.SCHED))) == 17, 'no file yet, a room not read: the 17 read written')
import builtins
ro = builtins.open
with open(TD.SCHED, 'w') as fh:
    json.dump(OLD, fh)
builtins.open = lambda n, m='r', *a, **k: (_ for _ in ()).throw(OSError(5)) if n == TD.SCHED and 'r' in m else ro(n, m, *a, **k)
try:
    ok(TD.sched_pick(['1']) is None, 'an old file that is there but can\'t be opened (EIO): None, not {}')
finally:
    builtins.open = ro
del OLD['_kinds']
s, f = run(failing=['2'])
ok('_kinds' not in f and f['2'] == OLD['2'] and f['1'][0][3] == 20.0, 'no kinds in the file: none made up')
OLD['_kinds'] = {'1': 'VA04'}
s = {'names': {'1': 'a', '30': 'new room'}, 'gen': 'x', 'home': 1, 'used': [100, 0], 'sched_at': 0}
with open(TD.SCHED, 'w') as fh:
    json.dump(OLD, fh)
fail[0] = {'30'}
asyncio.run(g['tado_sched'](s, 100))
f = json.load(open(TD.SCHED))
ok(set(f) == {'1', '_kinds'}, 'rooms tado no longer has go; a new room not read yet has nothing to keep')
# v1.3.163: the rooms not read are tried again later (every 20 minutes, 6 times a day), only those, sched_at untouched
st_file = {}
tdm.load_state = lambda: json.loads(json.dumps(st_file['s']))
tdm.save_state = lambda s: st_file.__setitem__('s', json.loads(json.dumps(s)))
with open(TD.SCHED, 'w') as fh:
    json.dump(OLD, fh)
fail[0] = set(ROOMS[6:])
s = {'names': dict((r, 'Room ' + r) for r in ROOMS), 'gen': 'x', 'home': 1, 'used': [100, 0], 'sched_at': 0}
asyncio.run(g['tado_sched'](s, 100))
ok(st_file['s']['sched_left'] == ROOMS[6:] and st_file['s']['sched_at'] == 100, 'the night: 12 not read, kept to try again')
calls.clear(); fail[0] = set(ROOMS[10:])
CLK[0] += 1300
asyncio.run(g['tado_sched_retry'](100))
ok([c[1] for c in calls] == ROOMS[6:], 'tried again: only the rooms not read')
f = json.load(open(TD.SCHED))
ok(all(f[r][0][3] == 20.0 for r in ROOMS[:10]) and all(f[r] == OLD[r] for r in ROOMS[10:]) and len([k for k in f if k != '_kinds']) == 18,
   '...the 4 read now saved, the rest still kept as they were')
ok(st_file['s']['sched_left'] == ROOMS[10:] and st_file['s']['sched_at'] == 100 and st_file['s']['sched_tries'] == [100, 1], '...the rest left for next time, sched_at untouched, one try counted')
calls.clear()
CLK[0] += 600
asyncio.run(g['tado_sched_retry'](100))
ok(not calls, 'not again within 20 minutes')
for k in range(8):
    CLK[0] += 1300
    asyncio.run(g['tado_sched_retry'](100))
ok(st_file['s']['sched_tries'] == [100, 6] and len(calls) == 5 * 8, '6 tries a day at most (%d requests)' % len(calls))
calls.clear(); fail[0] = set()
CLK[0] += 1300
asyncio.run(g['tado_sched_retry'](101))
ok(len(calls) == 8 and 'sched_left' not in st_file['s'] and st_file['s']['sched_err'] is None and all(json.load(open(TD.SCHED))[r][0][3] == 20.0 for r in ROOMS),
   'a new day: tried again, all read, nothing left, no error')
calls.clear(); CLK[0] += 1300
asyncio.run(g['tado_sched_retry'](101))
ok(not calls, 'nothing left: no requests')
# Codex: a retry of some rooms, all read, the old file not readable: never written with those rooms alone
with open(TD.SCHED, 'w') as fh:
    json.dump(OLD, fh)
st_file['s'] = dict(st_file['s'], sched_left=['2'])
mem[0] = True; CLK[0] += 1300; calls.clear()
asyncio.run(g['tado_sched_retry'](102))
mem[0] = False
ok(json.load(open(TD.SCHED)) == OLD and st_file['s']['sched_left'] == ['2'], 'a retry read, the old file unreadable: file untouched, the room left for next time')
# a room changed from the page while the read was on: the page's version stays
g['time'] = types.SimpleNamespace(time=lambda: CLK[0])
def tg2(host, path, s, today, sess=None):
    rid = path.split('/')[4]
    if rid == '1':
        g['_sedit'][0] += 1; g['_sedit']['1'] = g['_sedit'][0]  # (written from the page now)
    return tado_get(host, path, s, today, sess)
g['tado_get'] = tg2
OLD2 = dict(OLD); OLD2['1'] = [['MONDAY', '00:00', '24:00', 5.0]]
with open(TD.SCHED, 'w') as fh:
    json.dump(OLD2, fh)
s = {'names': dict((r, 'Room ' + r) for r in ROOMS), 'gen': 'x', 'home': 1, 'used': [100, 0], 'sched_at': 0}
asyncio.run(g['tado_sched'](s, 103))
f = json.load(open(TD.SCHED))
ok(f == OLD2 and st_file['s']['sched_left'] == ROOMS, 'a room written from the page during the read: what the page wrote stays (the read dropped, all again later)')
ok(not os.path.exists(TD.SCHED + '.new'), 'no half-written file left on the flash')
# Codex: a write failing part-way through a room: never renamed in, nothing left over
import builtins
ro2 = builtins.open
class BadF:
    def __init__(self, f): self.f, self.n = f, 0
    def write(self, b):
        self.n += 1
        if self.n == 6:
            self.f.write(b[:2]); raise OSError(28)
        return self.f.write(b)
    def close(self): self.f.close()
builtins.open = lambda n, m='r', *a, **k: BadF(ro2(n, m, *a, **k)) if n.endswith('.new') else ro2(n, m, *a, **k)
with open(TD.SCHED, 'w') as fh:
    json.dump(OLD, fh)
try:
    s = {'names': dict((r, 'Room ' + r) for r in ROOMS), 'gen': 'x', 'home': 1, 'used': [100, 0], 'sched_at': 0}
    asyncio.run(g['tado_sched'](s, 105))
finally:
    builtins.open = ro2
ok(json.load(open(TD.SCHED)) == OLD and not os.path.exists(TD.SCHED + '.new') and st_file['s']['sched_left'] == ROOMS and 'not saved' in st_file['s']['sched_err'],
   'a write failing part-way: old file kept, nothing left over, all again later (%s)' % st_file['s'].get('sched_err'))
# all rooms read, the old file's kinds can't be read for memory: nothing replaced (the kinds not lost)
mem[0] = True
with open(TD.SCHED, 'w') as fh:
    json.dump(OLD, fh)
asyncio.run(g['tado_sched'](dict(s, sched_at=0), 106))
mem[0] = False
ok(json.load(open(TD.SCHED)) == OLD, 'every room read but the kinds unreadable for memory: nothing replaced')
# tado says too many requests part-way: nothing written, no file left over
def tg3(host, path, s, today, sess=None):
    if path.split('/')[4] == '3':
        raise TD.Limit('too many')
    return tado_get(host, path, s, today, sess)
g['tado_get'] = tg3
with open(TD.SCHED, 'w') as fh:
    json.dump(OLD, fh)
try:
    asyncio.run(g['tado_sched'](dict(s, sched_at=0), 104))
    ok(False, 'Limit passed on')
except TD.Limit:
    ok(json.load(open(TD.SCHED)) == OLD and not os.path.exists(TD.SCHED + '.new'), 'tado says too many part-way: file untouched, nothing left over')
g['tado_get'] = tado_get
# Codex: a room not read this time, changed from the page while the others are copied over: the page's version stays
g['_sedit'].clear(); g['_sedit'][0] = 0
real_items2 = tdm._top_items
def items_edit(fh):
    for k, raw in real_items2(fh):
        if k == '5':  # (the page writes room 5 as the copy reaches it: to a new file put in place, as sched_put does)
            g['_sedit'][0] += 1; g['_sedit']['5'] = g['_sedit'][0]
            with open(TD.SCHED) as fh2: d = json.load(fh2)
            d['5'] = [['MONDAY', '00:00', '24:00', 7.0]]
            with open(TD.SCHED + '.tmp', 'w') as fh2: json.dump(d, fh2)
            os.replace(TD.SCHED + '.tmp', TD.SCHED)
        yield k, raw
tdm._top_items = items_edit
with open(TD.SCHED, 'w') as fh:
    json.dump(OLD, fh)
fail[0] = {'5'}
asyncio.run(g['tado_sched'](dict(s, sched_at=0), 107))
tdm._top_items = real_items2; fail[0] = set()
ok(json.load(open(TD.SCHED))['5'] == [['MONDAY', '00:00', '24:00', 7.0]], 'a room changed from the page while the others are copied: kept')
g['_sedit'][0] = max(g['_sedit'][0], 1)
ok(g['_sedit'][0] >= 1 and all(isinstance(v, int) and v < 1000 for v in g['_sedit'].values()), 'counted, not timed (%r)' % g['_sedit'])
hs = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'heat.py')).read()
ok("'sched_err': s.get('sched_err')" in hs, "the tado view shows sched_err")
# v1.3.169: one room read again copies the other 17 in one pass over the old file, never a look-up (a scan) each
scans = [0]
def items_count(fh):
    scans[0] += 1
    return real_items(fh)
tdm._top_items = items_count
picks = [0]
tdm.sched_pick = lambda keys, name=None: picks.__setitem__(0, picks[0] + 1) or real_pick(keys, name)
with open(TD.SCHED, 'w') as fh:
    json.dump(OLD, fh)
asyncio.run(g['tado_sched'](dict(s, sched_at=0), 108, ['7']))
fnew = json.load(open(TD.SCHED))
tdm._top_items, tdm.sched_pick = items, pick
ok(scans[0] == 1 and picks[0] == 0 and fnew['7'][0][3] == 20.0 and all(fnew[r] == OLD[r] for r in ROOMS if r != '7') and fnew['_kinds'] == OLD['_kinds'],
   'one room read: the other rooms and the kinds copied in one pass (%d scans, %d look-ups), exactly as they were' % (scans[0], picks[0]))
with open(TD.SCHED, 'w') as fh:
    json.dump(dict(OLD, **{'77': [['MONDAY', '00:00', '24:00', 3.0]], '_kinds': {}}), fh)
asyncio.run(g['tado_sched'](dict(s, sched_at=0), 109, ['7']))
fnew = json.load(open(TD.SCHED))
ok('77' not in fnew and '_kinds' not in fnew and len([k for k in fnew if k != '_kinds']) == len(ROOMS), 'a room no longer there and empty kinds: not copied')
# Codex: every room read, the copy's write of the kinds fails: an error, the old file kept (never a broken one put in)
OLDK = dict(OLD)
with open(TD.SCHED, 'w') as fh:
    json.dump(OLDK, fh)
ro3 = builtins.open
class BadK:
    def __init__(self, f): self.f = f
    def write(self, b):
        if 'VA' in b or '"_kinds"' in b:
            raise OSError(28)
        return self.f.write(b)
    def close(self): self.f.close()
builtins.open = lambda n, m='r', *a, **k: BadK(ro3(n, m, *a, **k)) if n.endswith('.new') else ro3(n, m, *a, **k)
try:
    st9 = dict(s, sched_at=0)
    asyncio.run(g['tado_sched'](st9, 110))
finally:
    builtins.open = ro3
ok(json.load(open(TD.SCHED)) == OLDK and 'not saved' in (st9.get('sched_err') or ''), 'every room read, writing the kinds fails: the old file kept, said so (%s)' % st9.get('sched_err'))
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
