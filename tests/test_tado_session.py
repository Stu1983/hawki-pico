"""python3 tests/test_tado_session.py - tado.Session: several replies over one kept-open connection (chunked and sized
bodies, a connection tado closed while idle, a reply cut short), the replies stood in for by a fake socket."""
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
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
