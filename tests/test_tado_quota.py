"""python3 tests/test_tado_quota.py - v1.3.192: what tado says of its allowance is kept from every reply heat.tado_get has,
a refusal (429) too, with when tado says its day starts again (RateLimit t=); nothing kept when no reply came. tado's
own day isn't midnight UTC (its count: 24 used at 22:13 UTC while the Pico had counted 2946 since midnight), so spend()
waits for tado's own refill time where it gave one."""
import ast, os, sys, tempfile, time, types
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
sys.path.insert(0, FW)
import tado as TD
REAL_REQ = TD.req  # (stood in for further down: the real one for the socket cases)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


os.chdir(tempfile.mkdtemp())
src = open(os.path.join(FW, 'heat.py')).read()
keep = [x for x in ast.parse(src).body if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)) and x.name in ('tado_get', 'tado_get_q', 'quota_keep', '_extra', 'tado_call', 'night_again', 'tado_sent')]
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

# --- Codex bug hunt on the accounting (2026-12-08), each case first shown failing on v1.3.199
import asyncio
now = int(time.time())
# 1. fetched ahead: tado said 429 (0 left, refill in an hour), then reading its body failed: the plain way not sent
sent1 = []
class SessFail:
    extra = 0
    ready = None
    async def pre(self, path, tok):
        TD.quota(H(0, 3600))  # (its headers read: _frame)
        self.extra += 1  # (as pre() does when it fails after sending: the plain way's request counted)
        self.ready = None
g['tado_get'], tg0 = (lambda *a, **k: sent1.append(a) or {'x': 1}), g['tado_get']
s = TD.load_state(); s.update(used=[today, 10], quota=[100, 50, now, None]); TD.save_state(s)
g['tado_st']['tok'] = ('T', time.time() + 600)  # (a login good for a while: fetched ahead)
try:
    asyncio.run(g['tado_get_q'](TD.API, '/api/v2/homes/1/zones/1/dayReport?date=2026-12-01', s, today, SessFail()))
    ok(False, 'a 429 fetched ahead whose body failed: refused (sent %s, %s)' % (sent1, TD.load_state()))
except TD.Limit:
    q = TD.load_state()
    ok(not sent1 and q['used'] == [today, 11] and q['quota'][1] == 0, "a 429 fetched ahead, its body failed: not asked again (it was at once), its 0 left kept, only the one sent counted (%s, %s)" % (q['used'], q['quota']))
g['tado_get'] = tg0
# 2. answers lost: each request comes off what tado last said is left
s = TD.load_state(); s.update(used=[today, 10], quota=[100, 5, now, None, [today, 10]])
TD.spend(s, today); TD.spend(s, today)
try:
    TD.spend(s, today)
    ok(False, 'tado said 5, two sent since: a third refused')
except TD.Limit:
    ok(TD.left(s, today) == 0, 'tado said 5 left, two sent since (answers lost): a third refused, its reserve of 3 kept; left() says 0 (six went before)')
s.update(quota=[100, 5, now, None])  # (a count from before v1.3.200: nothing to take off)
ok(TD.left(s, today) == 2, '...a count kept by an older version: as before (%d)' % TD.left(s, today))
# ...and after it the plain way failed with no reply: its request still comes off tado's 0 (kept again, it was given back)
g['tado_st']['tok'] = ('T', time.time() + 600)
s = TD.load_state(); s.update(used=[today, 10], quota=[100, 50, now, None]); TD.save_state(s)
class SessFail5(SessFail):
    async def pre(self, path, tok):
        TD.quota(H(5))
        self.extra += 1
    def get(self, path, tok):
        raise OSError('no reply from my.tado.com')  # (the plain way: sent, its answer lost)
    def close(self):
        pass
try:
    asyncio.run(g['tado_get_q'](TD.API, '/api/v2/homes/1/zones/1/dayReport?date=2026-12-01', s, today, SessFail5()))
except OSError:
    pass
q = TD.load_state()
ok(q['quota'][1] == 5 and q['quota'][4] == [today, 11] and TD.left(q, today) == 1, "fetched ahead (5 left), then the plain way's answer lost: tado's 5 kept from before it, so it comes off (left %d, %s)" % (TD.left(q, today), q['quota']))
# ...asked again inside pre() before tado's reply (4 left), its body then failed: the plain way may still go
g['tado_st']['tok'] = ('T', time.time() + 600)
s = TD.load_state(); s.update(used=[today, 10], quota=[100, 50, now, None]); TD.save_state(s)
got = []
class SessRetry(SessFail):
    async def pre(self, path, tok):
        self.extra += 1  # (tado had closed it while idle: asked again)
        self.xh = self.extra
        TD.quota(H(4))
        self.extra += 1  # (the body failed: the plain way's request)
    def get(self, path, tok):
        got.append(path)
        return 200, {'ok': 1}
    def close(self):
        pass
TD.sget = lambda sess, path, token: TD.check(*sess.get(path, token), path)
asyncio.run(g['tado_get_q'](TD.API, '/api/v2/homes/1/zones/1/dayReport?date=2026-12-01', s, today, SessRetry()))
q = TD.load_state()
ok(got and q['used'] == [today, 13] and q['quota'][4] == [today, 12], "asked again inside pre() before tado said 4 left, then its body failed: the plain way still sent (4 left: one may go), all three counted (%s, %s)" % (q['used'], q['quota']))
# ...the same for a 401 that came after asking again (EOF on an idle connection): counted before what it said is kept
s = TD.load_state(); s.update(used=[today, 10], quota=[100, 50, now, None]); TD.save_state(s)
class Sess401:
    extra = 0
    calls = 0
    def get(self, path, tok):
        self.calls += 1
        if self.calls == 1:
            self.extra += 1
            TD.quota(H(5))
            return 401, None
        raise OSError('no reply from my.tado.com')
    def close(self):
        pass
try:
    g['tado_get'](TD.API, '/api/v2/homes/1/rooms/4/schedule', s, today, Sess401())
except OSError:
    pass
q = TD.load_state()
ok(q['used'] == [today, 13] and q['quota'][4] == [today, 12] and TD.left(q, today) == 1, "asked again, then 401 saying 5 left, then the retry's answer lost: both before it counted before it's kept (left %d, %s %s)" % (TD.left(q, today), q['used'], q['quota']))
# ...a reply fetched ahead (4 left), then dropped in the pause after (the connection shut for another): the plain way's
# request comes off what that reply said, kept with the count it belongs to
s = TD.load_state(); s.update(used=[today, 10], quota=[100, 50, now, None]); TD.save_state(s)
g['tado_st']['tok'] = ('T', time.time() + 600)
class SessDrop:
    extra = 0
    xh = 0
    ready = None
    async def pre(self, path, tok):
        self.xh = 0
        TD.quota(H(4))
        self.ready = (path, tok, 200, {'ok': 1})
    def get(self, path, tok):
        raise OSError('no reply from my.tado.com')
    def close(self):
        if self.ready:
            self.ready = None
            self.extra += 1  # (as Session.close: a reply fetched ahead dropped, the plain way asks again)
sd = SessDrop()
class _Asy:
    @staticmethod
    async def sleep(t):
        sd.close()
ga0 = g['asyncio']; g['asyncio'] = _Asy
try:
    asyncio.run(g['tado_get_q'](TD.API, '/api/v2/homes/1/zones/1/dayReport?date=2026-12-01', s, today, sd))
except OSError:
    pass
g['asyncio'] = ga0
q = TD.load_state()
ok(q['used'] == [today, 12] and q['quota'][4] == [today, 11] and TD.left(q, today) == 0, "fetched ahead (4 left), dropped in the pause, the plain way's answer lost: it comes off the 4 (left %d, %s %s)" % (TD.left(q, today), q['used'], q['quota']))
# ...the same when the login is about to be renewed after it (tado_get would shut the connection, the reply with it)
s = TD.load_state(); s.update(used=[today, 10], quota=[100, 50, now, None]); TD.save_state(s)
sd = SessDrop()
g['tado_st']['tok'] = ('T', time.time() + 35)
sent2 = []
def tget2(*a, **k):
    sent2.append(a)
    return {}
g['tado_get'], tg0 = tget2, g['tado_get']
class SessDrop3(SessDrop):
    async def pre(self, path, tok):
        self.xh = 0
        TD.quota(H(3))
        self.ready = (path, tok, 200, {'ok': 1})
sd = SessDrop3()
try:
    asyncio.run(g['tado_get_q'](TD.API, '/api/v2/homes/1/zones/1/dayReport?date=2026-12-01', s, today, sd))
    ok(False, 'the login about to be renewed after a reply saying 3 left: the plain way refused')
except TD.Limit:
    q = TD.load_state()
    ok(not sent2 and q['used'] == [today, 11], "fetched ahead (3 left), the login then about to be renewed: the reply dropped here, the plain way refused, not counted (%s)" % q['used'])
g['tado_get'] = tg0
g['tado_st']['tok'] = ('T', time.time() + 600)
# ...a 429 fetched ahead and handed over: its message still says when tado carries on
s = TD.load_state(); s.update(used=[today, 10], quota=[100, 50, now, None]); TD.save_state(s)
class Sess429:
    extra = 0
    xh = 0
    ready = None
    async def pre(self, path, tok):
        TD.quota(H(0, 3600))
        self.ready = (path, tok, 429, None)
    def get(self, path, tok):
        r, self.ready = self.ready, None
        return r[2], r[3]
    def close(self):
        pass
try:
    asyncio.run(g['tado_get_q'](TD.API, '/api/v2/homes/1/zones/1/dayReport?date=2026-12-01', s, today, Sess429()))
except TD.Limit as ex:
    ok('in about 60 minutes' in str(ex) and TD.load_state()['quota'][1] == 0, "a 429 fetched ahead: its message says when tado carries on (%s)" % ex)
# 2b. ...and across midnight UTC (tado's own day goes on): the ones since still come off
s = TD.load_state(); s.update(used=[today, 10], quota=[100, 5, now, now + 6 * 3600, [today, 10]])
TD.spend(s, today); TD.spend(s, today)
s['used'] = [today, 12]
try:
    TD.spend(s, today + 1)
    ok(False, 'midnight UTC, two lost before it: refused')
except TD.Limit:
    ok(s['quota'][1] == 3 and s['quota'][4] == [today + 1, 0], "tado said 5, two answers lost before midnight UTC, its refill time after it: refused after midnight too (it said 5 again) (%s)" % s['quota'])
# 4. the day's count only moves forward: the clock going back (or not set) never starts it again
s = TD.load_state(); s.update(used=[today, 3000], quota=[20000, 19000, now, None])
try:
    TD.spend(s, today - 1)
    ok(False, 'the clock a day back: still the day\'s count')
except TD.Limit:
    ok(s['used'] == [today, 3000], "the clock a day back: the day's 3000 still counted, refused at the budget (it started again from 0)")
ok(TD.used(s, 0) == 3000 and TD.used(s, today + 1) == 0, '...the year 2000 the same; the next day starts again')
# 5. the headers: several policies in one; a reply without the policy header
TD.QUOTA[:] = [None, None, None]
TD.quota(b'HTTP/1.1 200 OK\r\nratelimit-policy: "short";q=50;w=60, "perday";q=20000;w=86400\r\nratelimit: "short";r=20;t=60, "perday";r=0;t=3600\r\n\r\n')
ok(TD.QUOTA == [20000, 0, 3600], 'several policies in a header: the perday one read (%s)' % TD.QUOTA)
TD.QUOTA[:] = [None, None, None]
TD.quota(b'HTTP/1.1 200 OK\r\nRateLimit: "perday";r=0, "short";r=20;t=60\r\n\r\n')
ok(TD.QUOTA[1] == 0 and TD.QUOTA[2] is None, "perday's 0 first, short's t after: 0 left, short's t not taken for tado's day (%s)" % TD.QUOTA)
TD.QUOTA[:] = [None, None, None]
TD.quota(b'HTTP/1.1 200 OK\r\nRateLimit:"perday" ; r = 7 ; t=9\r\n\r\n')
ok(TD.QUOTA[1:] == [7, 9], 'odd spacing (%s)' % TD.QUOTA)
s = TD.load_state(); s.update(used=[today, 3], quota=[20000, 900, now - 60, None]); TD.save_state(s)
TD.QUOTA[:] = [None, 0, 3600]
g['quota_keep'](s)
q = TD.load_state()['quota']
ok(q[:2] == [20000, 0] and q[4] == [today, 3], 'a reply without the policy header: its 0 left kept, the allowance known before (it was dropped) (%s)' % q)
# 7. a request that never left: its count given back
s = TD.load_state(); s.update(used=[today, 40], quota=[20000, 19000, now, None]); TD.save_state(s)
def api_ns(host, path, token):
    raise TD.NotSent(-2)
TD.api = api_ns
try:
    g['tado_get'](TD.API, '/api/v2/me', s, today)
except TD.NotSent:
    pass
ok(TD.load_state()['used'] == [today, 40], 'no address / connection / handshake (NotSent): its count given back (%s)' % TD.load_state()['used'])
def tok_fail():
    raise OSError('no reply from login.tado.com')
g['tado_token'] = tok_fail
try:
    g['tado_get'](TD.API, '/api/v2/me', s, today)
except OSError:
    pass
ok(TD.load_state()['used'] == [today, 40], 'the login could not be renewed: nothing sent to tado, its count given back')
g['tado_token'] = lambda: 'T'
def api_lost(host, path, token):
    raise OSError('no reply from my.tado.com')
TD.api = api_lost
try:
    g['tado_get'](TD.API, '/api/v2/me', s, today)
except OSError:
    pass
ok(TD.load_state()['used'] == [today, 41], '...but sent and the answer lost: still counted (tado had it)')
# 3 + 7 in req() itself: a fake socket
import weather
class FakeSock:
    def __init__(self, chunks): self.c = list(chunks)
    def settimeout(self, t): pass
    def connect(self, a): pass
    def sendall(self, b): pass
    def recv(self, n): return self.c.pop(0) if self.c else b''
    def readinto(self, b):  # (tlsres.Pieces reads this way: a chunk at a time, any rest kept for the next)
        if not self.c:
            return 0
        c = self.c.pop(0)
        if len(c) > len(b):
            self.c.insert(0, c[len(b):])
            c = c[:len(b)]
        b[:len(c)] = c
        return len(c)
    def close(self): pass
class FakeSocketMod:
    SOCK_STREAM = 1
    chunks = []
    fail = False
    @classmethod
    def getaddrinfo(cls, *a):
        if cls.fail:
            raise OSError(-2)
        return [(2, 1, 0, '', ('1.2.3.4', 443))]
    @classmethod
    def socket(cls, *a): return FakeSock(cls.chunks)
real_sock, real_tls, real_within = sys.modules.get('socket'), TD._tls, weather._within
sys.modules['socket'] = FakeSocketMod
TD._tls = lambda s, host: s
weather._within = lambda *a: None
try:
    TD.QUOTA[:] = [None, None, None]
    FakeSocketMod.chunks = [b'HTTP/1.1 429 Too Many\r\nRateLimit-Policy: "perday";q=100\r\nRateLimit: "perday";r=0;t=3600\r\n\r\n'] + [b'x' * 1024] * 5
    try:
        REAL_REQ('h', 'GET', '/x', cap=2000)
        ok(False, 'a body too big raises')
    except OSError:
        ok(TD.QUOTA == [100, 0, 3600], "a 429 whose body then failed (too big): its headers kept all the same (%s)" % TD.QUOTA)
    FakeSocketMod.fail = True
    try:
        REAL_REQ('h', 'GET', '/x')
        ok(False, 'no address raises')
    except TD.NotSent as ex:
        ok(ex.args == (-2,), 'no address: NotSent, the error number kept (%s)' % (ex.args,))
    try:
        TD.get_json('h', '/x', 'T')
        ok(False, 'get_json: no address raises')
    except TD.NotSent:
        ok(True, 'get_json the same')
finally:
    if real_sock is not None:
        sys.modules['socket'] = real_sock
    TD._tls, weather._within = real_tls, real_within

sys.exit(1 if fails else 0)
