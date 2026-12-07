"""python3 tests/test_tado_quota.py - v1.3.192: what tado says of its allowance is kept from every reply heat.tado_get has,
a refusal (429) too, with when tado says its day starts again (RateLimit t=); nothing kept when no reply came. tado's
own day isn't midnight UTC (its count: 24 used at 22:13 UTC while the Pico had counted 2946 since midnight), so spend()
waits for tado's own refill time where it gave one."""
import ast, os, sys, tempfile, time, types
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
sys.path.insert(0, FW)
import tado as TD
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


os.chdir(tempfile.mkdtemp())
src = open(os.path.join(FW, 'heat.py')).read()
keep = [x for x in ast.parse(src).body if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)) and x.name in ('tado_get', 'tado_get_q', 'quota_keep', '_extra', 'tado_call', 'night_again')]
replies = []


def fake_api(host, path, token):
    # one reply: its headers read as tado.py reads every reply's (tado.quota), then its status checked (tado.check)
    st, head = replies.pop(0)
    if head is not None:
        TD.quota(head)
    if st is None:
        raise OSError('no reply from my.tado.com')  # (nothing came back: no headers read)
    TD.check(st, b'{}', path)
    return {'ok': 1}


TD.api = fake_api
g = {'tado': TD, 'time': time, 'gc': types.SimpleNamespace(collect=lambda: None, mem_free=lambda: 100000),
     'tado_st': {'tok': ('T', time.time() + 600), 'mem': None}, 'tado_token': lambda: 'T', 'make_room': lambda: None,
     'ph_on': lambda n: None, 'ph_off': lambda n: None, 'tlsres': types.SimpleNamespace(take=lambda: None),
     'asyncio': __import__('asyncio'), 'NIGHT_GAP': 0}
exec(compile(ast.Module(keep, []), 'heat.py', 'exec'), g)
today = int(time.time()) // 86400 - 10957
H = lambda r, t=None: ('HTTP/1.1 200 OK\r\nRateLimit-Policy: "perday";q=100;w=86400\r\nRateLimit: "perday";r=%d%s\r\n\r\n' % (r, ';t=%d' % t if t is not None else '')).encode()

s = TD.load_state()
s.update(used=[today, 10])
replies.append((200, H(57)))
g['tado_get'](TD.API, '/api/v2/me', s, today)
q = TD.load_state()['quota']
ok(q[:2] == [100, 57] and abs(q[2] - time.time()) < 5 and q[3] is None, 'a reply: allowance and what is left kept, no refill time (%s)' % q)

replies.append((429, H(0, 4 * 3600)))
try:
    g['tado_get'](TD.API, '/api/v2/me', s, today)
    ok(False, 'a 429 raises Limit')
except TD.Limit as ex:
    q = TD.load_state()['quota']
    ok(q[1] == 0 and q[3] and abs(q[3] - (time.time() + 4 * 3600)) < 5, "a 429: its 0 left and tado's refill time kept, though it raised (%s; %s)" % (q, ex))
try:
    TD.spend(TD.load_state(), today + 1)  # (the Pico's own day turned; tado's not yet)
    ok(False, "the next UTC day, tado's day not over: stops before sending")
except TD.Limit as ex:
    ok('in about 4 hours' in str(ex), "the next UTC day, tado's day not over: stops before sending (%s)" % ex)

before = TD.load_state()['quota']
replies.append((None, None))
try:
    g['tado_get'](TD.API, '/api/v2/me', s, today, spent=True)  # (counted already, as the night's day reports are: the guard above would stop it)
except OSError:
    pass
ok(TD.load_state()['quota'] == before, 'no reply at all: nothing new kept (no count carried over from an earlier reply as if fresh)')

# the night's day reports: fetched ahead (tado.Session.pre reads the reply's headers then), handed over by get() later
# without reading them again - what pre() read is what's kept (Codex, v1.3.192: tado_get cleared it in between)
import asyncio


class Sess:
    extra = 0

    def __init__(self, st, head):
        self.st, self.head = st, head

    async def pre(self, path, token):
        TD.quota(self.head)  # (as the real pre() does, from the reply it reads ahead)
        self.ready = (path, token, self.st)

    def get(self, path, token):
        r, self.ready = self.ready, None
        TD.check(r[2], b'{}', path)
        return {'ok': 1}

    def close(self):
        pass


TD.sget = lambda sess, path, token: sess.get(path, token)
s2 = TD.load_state()
s2.update(used=[today, 10], quota=[100, 50, int(time.time()) - 999])
TD.save_state(s2)
TD.QUOTA[:] = [100, 99, None]  # (left from some earlier reply: must not be what's kept)
asyncio.run(g['tado_get_q'](TD.API, '/api/v2/homes/1/zones/1/dayReport?date=2026-12-07', s2, today, Sess(200, H(41))))
q = TD.load_state()['quota']
ok(q[1] == 41 and q[3] is None, "a report fetched ahead: the count its own reply gave kept (%s)" % q)
try:
    asyncio.run(g['tado_get_q'](TD.API, '/api/v2/homes/1/zones/1/dayReport?date=2026-12-06', TD.load_state(), today, Sess(429, H(0, 7200))))
    ok(False, 'a 429 fetched ahead raises Limit')
except TD.Limit:
    q = TD.load_state()['quota']
    ok(q[1] == 0 and q[3] and abs(q[3] - (time.time() + 7200)) < 5, "...a 429 fetched ahead: its 0 and refill time kept (%s)" % q)

# the night's run refused that way: again just after tado's refill time, not the next night
st0 = TD.load_state()
st0['quota'] = [100, 0, int(time.time()), int(time.time()) + 5 * 3600]
TD.save_state(st0)
na = g['night_again']
ok(abs(na(TD.Limit('x'), time.time()) - (time.time() + 5 * 3600 + 60)) < 5, "refused for tado's allowance, its refill time given: the night's run again a minute after it")
ok(na(OSError('no reply'), time.time()) is None, 'any other failure: as before (its own retries)')
st0['quota'] = [100, 0, int(time.time()), int(time.time()) - 60]
TD.save_state(st0)
ok(na(TD.Limit('x'), time.time()) is None, 'a refill time already past: nothing special')
st0['quota'] = [100, 0, int(time.time())]
TD.save_state(st0)
ok(na(TD.Limit('x'), time.time()) is None, 'an older record (no refill time): as before')
sh = src.split('async def tado_task(')[1]
ok("at = night_again(ex, now)" in sh and "tado_st['ran'], tado_st['again'] = today - 1, at" in sh, "tado_task uses it: 'again' is what its next run waits for")

# a schedule written (schededit.tado_post): a 429's count and refill time kept too (Codex: before, only GETs kept them)
import schededit as SE
posts = []


def fake_req(host, method, path, body=None, token=None, *a, **k):
    st, head = posts.pop(0)
    TD.quota(head)
    return st, b''


TD.req = fake_req
gb = dict(g, SchedError=OSError, _sedit={0: 0}, tado_sched=None)
SE.bind(gb)
s3 = TD.load_state()
s3.update(used=[today, 10], quota=[100, 50, int(time.time()) - 999])
TD.save_state(s3)
posts.append((429, H(0, 1800)))
try:
    SE.tado_post(TD.HOPS, '/homes/1/rooms/1/schedule', '{}', s3, today)
    ok(False, 'a schedule write refused (429): raises Limit')
except TD.Limit:
    q = TD.load_state()['quota']
    ok(q[1] == 0 and q[3] and abs(q[3] - (time.time() + 1800)) < 5, "a schedule write refused (429): its 0 and refill time kept (%s)" % q)
# a login refused (401) and asked again: what the refusal said is kept before the retry is counted
s4 = TD.load_state()
s4.update(used=[today, 10], quota=[100, 50, int(time.time()) - 999])
TD.save_state(s4)
replies.append((401, H(2, 3600)))
try:
    g['tado_get'](TD.API, '/api/v2/me', s4, today)
    ok(False, 'tado said 2 left on the refusal: the retry stopped')
except TD.Limit:
    ok(not replies and TD.load_state()['quota'][1] == 2, "a 401 saying 2 left: kept, and the retry not sent (spend() stops it)")
replies.clear()
# a refill time more than tado's own day ahead (a clock put right since): never blocks longer than a day
s5 = TD.load_state()
s5.update(used=[today, 5], quota=[100, 0, int(time.time()), int(time.time()) + 3 * 86400])
TD.spend(s5, today)
ok(s5['used'][1] == 6, 'a refill time three days ahead (wrong clock): not believed, carries on')
TD.QUOTA[:] = [100, 0, 10 * 86400]
s6 = TD.load_state()
g['quota_keep'](s6)
ok(TD.load_state()['quota'][3] - time.time() <= 86400 + 5, 'tado saying t of 10 days: kept as a day at most')

st7 = TD.load_state()
st7['quota'] = [100, 0, int(time.time()), int(time.time()) + 3 * 86400]
TD.save_state(st7)
ok(g['night_again'](TD.Limit('x'), time.time()) is None, "a refill time days ahead (wrong clock): the night's run not put off for it")
s8 = TD.load_state()
now8 = int(time.time())
s8.update(used=[today, 5], quota=[100, 0, now8, now8 + 86400])
try:
    TD.spend(s8, today)
    ok(False, 'a refill time exactly a day ahead: believed, stops')
except TD.Limit:
    ok(True, 'a refill time exactly a day ahead: believed, stops')

sys.exit(1 if fails else 0)
