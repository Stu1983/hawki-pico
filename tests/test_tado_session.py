"""python3 tests/test_tado_session.py - tado.Session: several replies over one kept-open connection (chunked and sized
bodies, a connection tado closed while idle, a reply cut short), the replies stood in for by a fake socket."""
import time
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import tado as T
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


def chunked(body, size=7):
    out = b''
    for i in range(0, len(body), size):
        c = body[i:i + size]
        out += b'%x\r\n' % len(c) + c + b'\r\n'
    return out + b'0\r\n\r\n'


class Sock:
    def __init__(self, data):
        self.data, self.sent, self.closed = data, [], False

    def write(self, b):
        self.sent.append(b)

    def read(self, n):
        b, self.data = self.data[:n], self.data[n:]
        return b

    def close(self):
        self.closed = True


REP = {'interval': {'from': '2026-12-03T23:45:00.000Z', 'to': '2026-12-05T00:15:00.000Z'}, 'hoursInDay': 24,
       'callForHeat': {'dataIntervals': [{'from': '2026-12-03T23:45:00.000Z', 'to': '2026-12-05T00:15:00.000Z', 'value': 'NONE'}]},
       'measuredData': {'insideTemperature': {'dataPoints': []}}, 'settings': {'dataIntervals': []}}
rb = json.dumps(REP).encode()
H1 = b'HTTP/1.1 200 \r\nTransfer-Encoding: chunked\r\nConnection: keep-alive\r\nRateLimit-Policy: "perday";q=20000;w=86400\r\nRateLimit: "perday";r=8000\r\n\r\n'
H2 = b'HTTP/1.1 200 \r\nContent-Length: %d\r\n\r\n' % len(b'[1,2]')
opened = []
socks = []


def fake_open(self):
    opened.append(1)
    self.s = socks.pop(0)


T.Session._open = fake_open
socks.append(Sock(H1 + chunked(rb) + H2 + b'[1,2]' + H1 + chunked(rb, 3)))
ss = T.Session(T.API)
st, a = ss.get('/api/v2/homes/1/zones/2/dayReport?date=2026-12-04', 'tok')
st2, b = ss.get('/api/v2/homes/1/zones', 'tok')
st3, c = ss.get('/api/v2/homes/1/zones/3/dayReport?date=2026-12-04', 'tok')
ok(len(opened) == 1 and st == st2 == st3 == 200, 'three replies over one connection')
ok(T.parse(a) == T.parse(REP) and T.parse(c) == T.parse(REP) and b == [1, 2], '...each read whole (chunked, sized, chunked in small pieces)')
ok(T.QUOTA[0] == 20000 and T.QUOTA[1] == 8000, "...tado's allowance read from the headers")
# tado closed it while idle: opened again, asked again
socks.append(Sock(H2 + b'[1,2]'))
ss.s = Sock(b'')
st, b = ss.get('/api/v2/homes/1/zones', 'tok')
ok(st == 200 and b == [1, 2] and len(opened) == 2, 'closed while idle: opened again and asked again')
# a reply cut short: an error, and the connection dropped
ss.s = Sock(H1 + chunked(rb)[:40])
try:
    ss.get('/api/v2/homes/1/zones/2/dayReport?date=2026-12-04', 'tok')
    ok(False, 'a reply cut short: an error')
except Exception:
    ok(ss.s is None, 'a reply cut short: an error, the connection dropped (the next request opens a new one)')
# a 404 (no report): the body read past, the connection kept for the next
ss.s = Sock(b'HTTP/1.1 404 \r\nContent-Length: 9\r\n\r\nnot found' + H2 + b'[1,2]')
try:
    T.sget(ss, '/api/v2/homes/1/zones/9/dayReport?date=2026-12-04', 'tok')
    ok(False, 'a 404: NoReport')
except T.NoReport:
    st, b = ss.get('/api/v2/homes/1/zones', 'tok')
    ok(b == [1, 2] and len(opened) == 2, 'a 404: NoReport, and the next reply on the same connection read rightly')
# no length, the connection closing at the body's end: read to its end, the connection then closed
ss.s = Sock(b'HTTP/1.1 200 \r\nConnection: close\r\n\r\n[3,4]')
st, b = ss.get('/api/v2/homes/1/zones', 'tok')
ok(b == [3, 4] and ss.s is None, 'no length: the body read to the connection\'s end, then the connection closed')
ok(ss.extra == 1, 'the request asked again after an idle close: counted for the caller (%d)' % ss.extra)
# v1.3.132: Session.pre: the reply fetched ahead with the other tasks running, then get() only works it out
import asyncio as _aio
DR = '/api/v2/homes/1/zones/2/dayReport?date=2026-12-04'


def fresh(data):
    s_ = T.Session(T.API)
    s_.s = Sock(data)
    return s_


turns = [0]


async def _other():
    while True:
        turns[0] += 1
        await _aio.sleep(0)


async def _pre(sess, path, tok='tok'):
    t = _aio.ensure_future(_other())
    n0 = turns[0]
    await sess.pre(path, tok)
    t.cancel()
    return turns[0] - n0


def _nt(v, k=None):
    # a report with every time as text (v1.3.138: read as numbers where they lie whole in a piece of the reply, so which
    # are numbers depends on how the reply was cut up)
    if isinstance(v, dict):
        return dict((q, _nt(x, q)) for q, x in v.items())
    if isinstance(v, list):
        return [_nt(x) for x in v]
    if k in ('from', 'to', 'timestamp') and type(v) is int:
        return time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(v + T.D2000))
    return v


BIG = dict(REP, measuredData={'insideTemperature': {'dataPoints': [{'timestamp': '2026-12-04T%02d:%02d:00.000Z' % (i // 4, i % 4 * 15), 'value': {'celsius': 18.5 + i % 7 / 10, 'fahrenheit': 65.3}}
                                                                    for i in range(96)]}, 'humidity': {'dataPoints': [{'timestamp': 'x' * 24, 'value': 0.5}] * 96}})
rb = json.dumps(BIG).encode()
for name, hd, body in (('chunked', H1, chunked(rb, 300)), ('sized', b'HTTP/1.1 200 \r\nContent-Length: %d\r\n\r\n' % len(rb), rb)):
    a_ = fresh(hd + body + H2 + b'[1,2]')
    n = _aio.run(_pre(a_, DR))
    sent = len(a_.s.sent)
    left = len(a_.s.data)
    ok(a_.ready and a_.ready[0] == DR and a_.ready[2] == 200 and _nt(a_.ready[3]) == _nt(T.load_report(lambda n, q=[rb]: q.pop() if q else b'')) == _nt(T.load_report(lambda n, q=[rb]: q.pop() if q else b'', b'', tuple(list(T.KEEP)))) and _nt(a_.ready[3]) != a_.ready[3] and left == len(H2) + 5 and sent == 1,
       'pre (%s): the request sent once, the whole body read and decoded (as load_report), not a byte of the next reply taken' % name)
    ok(n >= len(rb) // 512 - 1 and len(rb) > 8000, '...the other tasks ran between its pieces, the decoding included (%d turns for %d bytes)' % (n, len(rb)))
    st, got = a_.get(DR, 'tok')
    ok(st == 200 and got == fresh(hd + body).get(DR, 'tok')[1] and T.parse(got) == T.parse(BIG) and 'humidity' not in got['measuredData'] and len(a_.s.sent) == 1 and a_.ready is None and a_.extra == 0,
       '...then get(): the same report as the plain way, nothing sent again, nothing counted twice')
    st, b2 = a_.get('/api/v2/homes/1/zones', 'tok')
    ok(st == 200 and b2 == [1, 2], '...and the next request on the same connection reads rightly')
rb = json.dumps(REP).encode()
a_ = fresh(H2 + b'[1,2]')
_aio.run(_pre(a_, '/api/v2/homes/1/zones'))
ok(a_.get('/api/v2/homes/1/zones', 'tok') == (200, [1, 2]), 'pre of a reply kept whole (no keep list): decoded the same')
a_ = fresh(b'HTTP/1.1 404 \r\nContent-Length: 9\r\n\r\nnot found' + H2 + b'[1,2]')
_aio.run(_pre(a_, DR))
try:
    T.sget(a_, DR, 'tok')
    ok(False, 'pre of a 404: NoReport from get')
except T.NoReport:
    ok(a_.get('/api/v2/homes/1/zones', 'tok') == (200, [1, 2]) and a_.extra == 0, 'pre of a 404: NoReport, and the next reply on the same connection read rightly')
a_ = fresh(b'HTTP/1.1 401 \r\nContent-Length: 0\r\n\r\n')
_aio.run(_pre(a_, DR))
try:
    T.sget(a_, DR, 'tok')
    ok(False, 'pre of a 401: Expired')
except T.Expired:
    ok(True, 'pre of a 401: the login is renewed as ever (Expired)')
# tado closed the connection while idle: opened again, asked again, counted
socks.append(Sock(H1 + chunked(rb)))
a_ = fresh(b'')
n_open = len(opened)
_aio.run(_pre(a_, DR))
ok(len(opened) == n_open + 1 and a_.extra == 1 and a_.ready and a_.get(DR, 'tok')[0] == 200, 'pre on a connection closed while idle: opened again, asked again, counted once more')
# a reply cut short while fetched ahead: no error from pre; get() does it the plain way, and the extra request is counted
a_ = fresh(H1 + chunked(rb)[:40])
_aio.run(_pre(a_, DR))
ok(a_.ready is None and a_.s is None and a_.extra == 1, 'pre cut short: nothing kept, the connection dropped, the request counted')
socks.append(Sock(H1 + chunked(rb)))
st, got = a_.get(DR, 'tok')
ok(st == 200 and T.parse(got) == T.parse(REP), '...and get() then asks the plain way')
# fetched ahead, then something else asked for (the login renewed between): the plain way, the first counted
a_ = fresh(H1 + chunked(rb) + H2 + b'[1,2]')
_aio.run(_pre(a_, DR))
st, b2 = a_.get('/api/v2/homes/1/zones', 'tok')
ok(st == 200 and b2 == [1, 2] and a_.extra == 1 and a_.ready is None, 'fetched ahead, then another request: asked the plain way, the one fetched ahead counted')
a_ = fresh(H1 + chunked(rb) + H1 + chunked(rb))
_aio.run(_pre(a_, DR))
st, got = a_.get(DR, 'another token')
ok(st == 200 and a_.extra == 1 and len(a_.s.sent) == 2, '...or the same request with another login: asked again with it')
# Codex: a reply fetched ahead never outlives its connection; a fetch cancelled part-way leaves nothing half-read
a_ = fresh(H1 + chunked(rb))
_aio.run(_pre(a_, DR))
a_.close()
socks.append(Sock(H2 + b'[1,2]'))
ok(a_.ready is None and a_.extra == 1, 'fetched ahead, then the connection closed: the reply dropped, the request counted')
ok(a_.get('/api/v2/homes/1/zones', 'tok') == (200, [1, 2]) and a_.extra == 1, '...and the next request is asked afresh')
a_ = fresh(b'HTTP/1.1 200 \r\nConnection: close\r\nContent-Length: 5\r\n\r\n[1,2]')
_aio.run(_pre(a_, '/api/v2/homes/1/zones'))
ok(a_.s is None and a_.ready and a_.extra == 0 and a_.get('/api/v2/homes/1/zones', 'tok') == (200, [1, 2]), 'a reply that says the connection closes: closed, the reply still handed over, counted once')


async def _cancelled():
    s_ = fresh(H1 + chunked(rb, 300) + H2 + b'[1,2]')
    t = _aio.ensure_future(s_.pre(DR, 'tok'))
    await _aio.sleep(0)
    await _aio.sleep(0)  # (part-way through the body)
    t.cancel()
    try:
        await t
    except _aio.CancelledError:
        pass
    return s_


a_ = _aio.run(_cancelled())
ok(a_.s is None and a_.ready is None and a_.extra == 1, 'a fetch ahead cancelled part-way: the connection dropped (never a half-read reply on it), the request counted')
rb = json.dumps(REP).encode()
a_ = fresh(H1 + chunked(b'{"interval": {"from": tru'))
_aio.run(_pre(a_, DR))
ok(a_.ready is None and a_.s is None and a_.extra == 1, 'a reply that is not JSON, met while fetching ahead: nothing kept, the connection dropped (get() then reports it the plain way)')
ok(not hasattr(T, '_feeder'), 'no pieces of a reply are kept any more: decoded as they arrive')
src_h = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'heat.py')).read()
ok(src_h.count('rep = await tado_get_q(') == 3 and 'rep = tado_get(tado.API' not in src_h, "heat.py: the night's three day-report loops all fetch ahead")
# v1.3.162: a plain JSON reply (a schedule, from hops) read as it comes, never joined in one piece; chunked or sized,
# followed by another reply on the same connection, and broken JSON refused
SCH = {'schedule': [{'dayType': 'MONDAY', 'start': '00:00', 'end': '07:00', 'setting': {'power': 'ON', 'temperature': {'value': 19.5}}}] * 40}
sb = json.dumps(SCH).encode()
socks.append(Sock(H1 + chunked(sb, 7) + (b'HTTP/1.1 200 \r\nContent-Length: %d\r\n\r\n' % len(sb)) + sb + H2 + b'[1,2]'))
hs = T.Session(T.HOPS)
r1 = hs.get('/homes/1/rooms/3/schedule', 'tok')
r2 = hs.get('/homes/1/rooms/4/schedule', 'tok')
r3 = hs.get('/api/v2/homes/1/zones', 'tok')
ok(r1 == (200, SCH) and r2 == (200, SCH) and r3 == (200, [1, 2]) and T.sched_parse(r1[1])[0] == ['MONDAY', '00:00', '07:00', 19.5],
   'a schedule read over a kept-open connection, chunked in small pieces and sized, the next reply after it intact')
socks.append(Sock(b'HTTP/1.1 200 \r\nContent-Length: 9\r\n\r\n{"a": [1,'))
try:
    hs.get('/homes/1/rooms/5/schedule', 'tok')
    ok(False, 'broken JSON refused')
except Exception as ex:
    ok(hs.s is None, 'broken JSON refused, the connection dropped (%r)' % ex)
src_t = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'tado.py')).read()
g0 = src_t.split('    def get(self, path, token')[1].split('\nasync def ')[0]
ok("b''.join" not in g0 and 'jsonstream' in g0, 'Session.get never joins a reply in one piece')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
