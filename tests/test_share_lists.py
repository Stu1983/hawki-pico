"""python3 tests/test_share_lists.py - share._send's CA lists (v1.3.181): the default server checked against weather's
short list first, then ca.pem if that list refuses its certificate; a refusal sends nothing; any other error is not
retried; any other server is checked against ca.pem alone."""
import os, sys, tempfile, types
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
sys.path.insert(0, FW)

fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


# stand-ins: the kept contexts are labels; a "connection" refuses or answers by the label of its context
CERT = ValueError('\nThe certificate is not correctly signed by the trusted CA\n')
log = []  # (what each connection was checked against, what it sent)
plan = {}  # label -> what the handshake does: None (ok), or an exception


class Conn:
    def __init__(self, ctx):
        self.ctx = ctx
        self.done = False
        self.sent = b''
        self.reply = b'HTTP/1.0 201 Created\r\n\r\n{"ok":true}'

    def write(self, b):
        if not self.done:  # (the handshake: at the first write, as tlsres.wrap leaves it)
            clock[0] += plan.get('slow', 0)
            ex = plan.get(self.ctx)
            if ex is not None:
                log.append((self.ctx, b''))
                raise ex
            self.done = True
        self.sent += bytes(b)
        log.append((self.ctx, bytes(b)))
        return len(b)

    def read(self, n):
        if plan.get('read') is not None:
            raise plan['read']
        r, self.reply = self.reply[:n], self.reply[n:]
        return r

    def close(self):
        pass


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
        pass


clock = [1000.0]
tlsres = types.ModuleType('tlsres')
tlsres.ROOM = 1
tlsres.ctx = lambda name, make: name
tlsres.wrap = lambda ctx, s, host, room=0: Conn(ctx)
_src = open(os.path.join(FW, 'tlsres.py')).read()
exec(_src[_src.index('def refused(ex):'):_src.index('def _oom(ex):')], tlsres.__dict__)  # (the real one)
sys.modules['tlsres'] = tlsres
notify = types.ModuleType('notify')
notify._ctx = lambda: 'ca.pem'
notify._within = lambda *a: None
sys.modules['notify'] = notify
weather = types.ModuleType('weather')
weather.CA_WX = 'ca_wx.pem'
weather._make_ctx = lambda name='ca.pem': name
sys.modules['weather'] = weather

import share  # noqa: E402
share.socket.getaddrinfo = lambda *a: [(2, 1, 0, '', ('1.2.3.4', 443))]
share.socket.socket = Sock
share.time = types.SimpleNamespace(time=lambda: clock[0])

os.chdir(tempfile.mkdtemp())
with open('ca_wx.pem', 'w') as f:
    f.write('x')


def send(host=share.HOST):
    del log[:]
    return share._send('DELETE', host, '/u/HK-AAAA-BBBB', 'k' * 32)


# 1. the default server: the short list, one connection
plan.clear()
st = send()
ok(st[0] == 201 and [c for c, _ in log] == ['ca_wx.pem'], 'default server: checked against ca_wx.pem only, answered: %r' % log[:1])

# 2. the short list refuses it: ca.pem next, nothing sent on the refused connection, the request sent once
plan['ca_wx.pem'] = CERT
st = send()
sent = [(c, b) for c, b in log if b]
ok(st[0] == 201 and [c for c, _ in log] == ['ca_wx.pem', 'ca.pem'], 'refused by ca_wx.pem: tried again against ca.pem')
ok(len(sent) == 1 and sent[0][0] == 'ca.pem' and b'X-Key: ' + b'k' * 32 in sent[0][1], 'the key went only over the connection that was trusted')

# 2b. refused as mbedtls's error number instead of words
plan['ca_wx.pem'] = OSError(-0x2700)
st = send()
ok(st[0] == 201 and [c for c, _ in log] == ['ca_wx.pem', 'ca.pem'], 'MBEDTLS_ERR_X509_CERT_VERIFY_FAILED: tried again against ca.pem')

# 3. refused by both: the error, after two tries
plan['ca_wx.pem'] = plan['ca.pem'] = CERT
try:
    send()
    ok(False, 'refused by both lists: raises')
except ValueError:
    ok([c for c, _ in log] == ['ca_wx.pem', 'ca.pem'] and not any(b for _, b in log), 'refused by both lists: raises, nothing sent')

# 4. any other error: not retried
plan.clear()
plan['ca_wx.pem'] = OSError(104)
try:
    send()
    ok(False, 'connection reset: raises')
except OSError:
    ok([c for c, _ in log] == ['ca_wx.pem'], 'connection reset in the handshake: not tried again')
plan['ca_wx.pem'] = MemoryError()
try:
    send()
    ok(False, 'out of memory: raises')
except MemoryError:
    ok([c for c, _ in log] == ['ca_wx.pem'], 'out of memory: not tried again (as before)')

# 5. another server: ca.pem only
plan.clear()
st = send('my-own-share.example.org')
ok(st[0] == 201 and [c for c, _ in log] == ['ca.pem'], 'another server: ca.pem only')
plan['ca.pem'] = CERT
try:
    send('my-own-share.example.org')
    ok(False, 'another server refused: raises')
except ValueError:
    ok([c for c, _ in log] == ['ca.pem'], 'another server refused by ca.pem: raises, no other list')

# 6. no ca_wx.pem on the flash: ca.pem only
plan.clear()
os.remove('ca_wx.pem')
st = send()
ok(st[0] == 201 and [c for c, _ in log] == ['ca.pem'], 'no ca_wx.pem: ca.pem, as before')

# 7. a look-alike host never gets the short list
with open('ca_wx.pem', 'w') as f:
    f.write('x')
send('x' + share.HOST)
ok([c for c, _ in log] == ['ca.pem'], 'a look-alike name: ca.pem only')

# 8. a certificate-like error after the request has gone (reading the reply): never sent again
plan.clear()
plan['read'] = ValueError('\nThe certificate is not correctly signed by the trusted CA\n')
try:
    send()
    ok(False, 'error while reading the reply: raises')
except ValueError:
    sent = [c for c, b in log if b]
    ok(sent == ['ca_wx.pem'], 'error while reading the reply: the request sent once, never over ca.pem too: %r' % sent)

# 9. refused, but the time is up: no second connection, nothing sent
for slow in (61, 60):  # (60: refused exactly at the deadline: no time left either)
    plan.clear()
    plan['ca_wx.pem'] = CERT
    plan['slow'] = slow
    try:
        send()
        ok(False, 'refused after %d s: raises' % slow)
    except OSError as ex:
        ok([c for c, _ in log] == ['ca_wx.pem'] and 'too long' in str(ex), 'refused after %d s of 60: not tried again: %r' % (slow, ex))

# 9b. refused with 20 s of 60 used: the next connection's timeout is 15 (less than the 40 left); with 50 used, 10
for slow, want in ((20, 15), (50, 10)):
    plan.clear()
    plan['ca_wx.pem'] = CERT
    plan['slow'] = slow
    del waits[:]
    send()
    ok(waits[0] == 15 and abs(waits[-1] - want) < 0.01, 'refused after %d s: the next connection waits %r s at most (%r)' % (slow, want, waits))

# 9c. refused at 50 s, 9 s to connect again: its handshake gets the 1 s left; 11 s: stops before sending anything
plan.clear()
plan['ca_wx.pem'] = CERT
plan['slow'] = 50
plan['nconn'] = 1
plan['conn'] = 9
del waits[:]
send()
ok(abs(waits[-1] - 1) < 0.01, 'refused at 50 s, 9 s to connect again: its handshake gets the 1 s left (%r)' % waits)
plan['conn'] = 11
plan['nconn'] = 1
try:
    send()
    ok(False, 'no time left after connecting: raises')
except OSError as ex:
    ok('too long' in str(ex) and not [b for c, b in log if b], 'no time left after connecting again: stops, the key never sent (%r)' % ex)

# 9d. refused at 40 s (20 left: a 15 s timeout), 12 s to connect again: its handshake gets the 8 s left, not 15
plan.clear()
plan['ca_wx.pem'] = CERT
plan['slow'] = 40
plan['nconn'] = 1
plan['conn'] = 12
del waits[:]
send()
ok(waits[1] == 15 and abs(waits[-1] - 8) < 0.01, 'refused at 40 s, 12 s to connect again: its handshake gets the 8 s left (%r)' % waits)

# 10. refusals no other list can mend (expired, wrong name): not tried again
for msg in ('\nThe certificate validity has expired\n', '\nThe certificate Common Name (CN) does not match with the expected CN\n'):
    plan.clear()
    plan['ca_wx.pem'] = ValueError(msg)
    try:
        send()
        ok(False, 'raises: ' + msg.strip())
    except ValueError:
        ok([c for c, _ in log] == ['ca_wx.pem'], 'not tried again: ' + msg.strip())

print('%d failed' % fails)
sys.exit(1 if fails else 0)
