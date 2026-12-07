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
keep = [x for x in ast.parse(src).body if isinstance(x, (ast.AsyncFunctionDef, ast.FunctionDef)) and x.name in ('tado_sched', 'sched_every')]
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
tdm.Session, tdm.sched_pick = Sess, pick
tl = types.SimpleNamespace(take=lambda: tl.n.append(1), n=[])
g = {'tado': tdm, 'tado_get': tado_get, 'web_quiet': web_quiet, 'gc': types.SimpleNamespace(collect=lambda: None), 'json': json, 'os': os,
     'asyncio': types.SimpleNamespace(sleep=lambda n: web_quiet()), 'tlsres': tl}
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
hs = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'heat.py')).read()
ok("'sched_err': s.get('sched_err')" in hs, "the tado view shows sched_err")
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
