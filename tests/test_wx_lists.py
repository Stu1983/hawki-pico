"""python3 tests/test_wx_lists.py - weather._open (v1.3.182): Open-Meteo's hosts checked against ca_wx.pem (Let's
Encrypt's YE1-YE3 alone) first, then ca.pem when that list refuses the chain in the handshake; nothing retried for any
other error, nor after the deadline; any other host ca.pem alone. Both fetches (get, get_json) go through it."""
import os, sys, tempfile, types
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
sys.path.insert(0, FW)

fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


CERT = ValueError('\nThe certificate is not correctly signed by the trusted CA\n')
log, plan, clock, closed = [], {}, [1000.0], []
BODY = b'{"daily":{"time":[],"temperature_2m_min":[],"temperature_2m_max":[]}}'


class Conn:
    def __init__(self, ctx, room):
        self.ctx, self.room, self.done = ctx, room, False
        self.reply = b'HTTP/1.0 200 OK\r\n\r\n' + BODY

    def write(self, b):
        if not self.done:
            clock[0] += plan.get('slow', 0)
            ex = plan.get(self.ctx)
            if ex is not None:
                log.append((self.ctx, b''))
                raise ex
            self.done = True
        log.append((self.ctx, bytes(b)))
        return len(b)

    def read(self, n):
        r, self.reply = self.reply[:n], self.reply[n:]
        return r

    def readinto(self, b):  # (tlsres.Pieces reads this way)
        r = self.read(len(b))
        b[:len(r)] = r
        return len(r)

    def close(self):  # (as tlsres.Conn: the plain socket closed with it)
        closed.extend([self.ctx, 'raw'])


waits = []


class Sock:
    def __init__(self, *a):
        pass

    def settimeout(self, t):
        waits.append(t)

    def connect(self, a):
        clock[0] += plan.get('conn', 0) if plan.get('nconn', 0) <= 0 else 0
        plan['nconn'] = plan.get('nconn', 0) - 1

    def close(self):
        closed.append('raw')


import tlsres as real_tlsres  # noqa: E402
import weather  # noqa: E402
rooms = []
weather.tlsres = types.SimpleNamespace(ROOM=40960, ctx=lambda name, make: name, read_head=real_tlsres.read_head,
                                       wrap=lambda ctx, s, host, room=0: rooms.append(room) or Conn(ctx, room),
                                       refused=real_tlsres.refused, Pieces=real_tlsres.Pieces)
weather.socket = types.SimpleNamespace(getaddrinfo=lambda *a: [(2, 1, 0, '', ('1.2.3.4', 443))], socket=Sock, SOCK_STREAM=1)
weather.time = types.SimpleNamespace(time=lambda: clock[0])
weather._within = lambda *a, **k: None

os.chdir(tempfile.mkdtemp())
open(weather.CA_WX, 'wb').write(b'x')


def get(host='api.open-meteo.com', fn='get'):
    del log[:], rooms[:], closed[:]
    if fn == 'get':
        return weather.get(host, '/v1/forecast?x=1')
    return weather.get_json(host, '/v1/forecast?x=1')


ok(get() == BODY and [c for c, _ in log] == ['ca_wx.pem'] and rooms == [0], 'Open-Meteo: the short list, no room made (as before)')
ok(get(fn='json') is not None and [c for c, _ in log] == ['ca_wx.pem'], 'get_json too')
plan['ca_wx.pem'] = CERT
ok(get() == BODY and [c for c, _ in log] == ['ca_wx.pem', 'ca.pem'] and rooms == [0, weather.tlsres.ROOM],
   'refused by the short list: ca.pem next, with the full room')
ok('ca_wx.pem' in closed and 'raw' in closed, 'the refused connection closed')
ok(get(fn='json') is not None and [c for c, _ in log] == ['ca_wx.pem', 'ca.pem'], 'get_json falls back the same way')
plan['ca_wx.pem'] = OSError(-0x2700)
ok(get() == BODY and [c for c, _ in log] == ['ca_wx.pem', 'ca.pem'], 'MBEDTLS_ERR_X509_CERT_VERIFY_FAILED: ca.pem next')
for ex in (OSError(104), MemoryError(), OSError(12), ValueError('\nThe certificate validity has expired\n')):
    plan.clear()
    plan['ca_wx.pem'] = ex
    try:
        get()
        ok(False, 'raises: %r' % ex)
    except type(ex):
        ok([c for c, _ in log] == ['ca_wx.pem'], 'not tried again: %r' % ex)
plan.clear()
plan['ca_wx.pem'] = CERT
plan['slow'] = 25
try:
    get()
    ok(False, 'refused at the deadline: raises')
except OSError as ex:
    ok([c for c, _ in log] == ['ca_wx.pem'] and 'too long' in str(ex), 'refused when the 25 s are up: not tried again')
plan.clear()
plan['ca_wx.pem'] = CERT
plan['slow'] = 20
del waits[:]
ok(get() == BODY and waits[0] == 15 and abs(waits[-1] - 5) < 0.01, 'refused after 20 s of 25: the next list gets only the 5 s left (%r)' % waits)
plan['slow'] = 24.5
del waits[:]
get()
ok(waits[-1] == 1, 'refused with half a second left: at least 1 s (%r)' % waits)
plan.clear()
plan['ca_wx.pem'] = CERT
plan['slow'] = 20
plan['nconn'] = 1  # (the first connect instant, the next one 4 s)
plan['conn'] = 4
del waits[:]
get()
ok(abs(waits[-1] - 1) < 0.01 and len(waits) == 3, 'refused at 20 s, 4 s to connect again: its handshake gets only the 1 s left (%r)' % waits)
plan['conn'] = 6
plan['nconn'] = 1
try:
    get()
    ok(False, 'no time left after connecting: raises')
except OSError as ex:
    ok('too long' in str(ex) and not [b for c, b in log if c == 'ca.pem' and b], 'no time left after connecting again: stops, nothing sent (%r)' % ex)
plan.clear()
plan['ca.pem'] = CERT
try:
    get('www.cheapestoil.co.uk')
    ok(False, 'another host refused: raises')
except ValueError:
    ok([c for c, _ in log] == ['ca.pem'] and rooms == [weather.tlsres.ROOM], 'another host: ca.pem alone, the full room, no other list')
plan.clear()
get('open-meteo.com.evil.example')
ok([c for c, _ in log] == ['ca.pem'], 'a look-alike name: ca.pem alone')
os.remove(weather.CA_WX)
get()
ok([c for c, _ in log] == ['ca.pem'] and rooms == [weather.tlsres.ROOM], 'no ca_wx.pem on the flash: ca.pem alone, as before')
print('%d failed' % fails)
sys.exit(1 if fails else 0)
