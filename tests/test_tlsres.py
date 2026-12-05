"""python3 tests/test_tlsres.py - the block held for TLS (tlsres.py), and that every place opening a TLS connection lets
it go just before (a new one that doesn't would get no hole on a Pico with its memory in pieces)."""
import os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import tlsres
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


ok(tlsres.take() and tlsres.held() and [len(b) for b in tlsres._blk] == [16736, 4448], 'taken: the two record buffers\' sizes, incoming first')
ok(tlsres.take() and tlsres.stats['taken'] == 1, 'taken again while held: nothing new')
tlsres.free()
ok(not tlsres.held() and tlsres.stats['freed'] == 1, 'let go')
tlsres.free()
ok(tlsres.stats['freed'] == 1, 'let go again: nothing to let go')
ok(tlsres.take() and tlsres.stats['taken'] == 2, 'taken back')
tlsres.free()
tlsres.opened()
ok(not tlsres.take() and not tlsres.held(), 'not taken back while a kept-open connection is open (its replies need the room)')
tlsres.closed()
ok(tlsres.take() and tlsres.held(), '...taken back once it is closed')
import json, subprocess, tempfile
d = tempfile.mkdtemp()
with open(os.path.join(d, 'tlsres.json'), 'w') as f:
    json.dump({'sizes': [21584]}, f)
out = subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, %r); import tlsres; print(tlsres.SIZES)' % os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')], cwd=d, capture_output=True, text=True).stdout.strip()
ok(out == '(21584,)', 'tlsres.json: other sizes to try, read at the start (%s)' % out)
with open(os.path.join(d, 'tlsres.json'), 'w') as f:
    f.write('{"sizes": ["x"]}')
out = subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, %r); import tlsres; print(tlsres.SIZES)' % os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')], cwd=d, capture_output=True, text=True).stdout.strip()
ok(out == '(16736, 4448)', '...a bad one ignored: the measured sizes')
made = []
c1 = tlsres.ctx('x.pem', lambda: made.append(1) or object())
ok(tlsres.ctx('x.pem', lambda: made.append(1) or object()) is c1 and made == [1], 'a CA file\'s context made once and kept')
tlsres.forget()
ok(tlsres.ctx('x.pem', lambda: made.append(1) or object()) is not c1 and made == [1, 1], 'forget(): made again')
tlsres.forget()
fw = os.path.join(os.path.dirname(__file__), '..', 'firmware')


class Ctx:
    def __init__(self, errs):
        self.errs, self.calls = list(errs), []

    def wrap_socket(self, sock, server_hostname=None, do_handshake_on_connect=True):
        assert do_handshake_on_connect is False  # (setup only: the handshake at the first write, never retried)
        self.calls.append((tlsres.held(), server_hostname))
        if self.errs:
            raise self.errs.pop(0)
        return 'tls'


tlsres.take()
c = Ctx([])
ok(tlsres.wrap(c, 'sock', 'h').t == 'tls' and c.calls == [(True, 'h')] and tlsres.held(), 'memory enough: connected as it is, the blocks kept held')
c = Ctx([OSError(12)])
ok(tlsres.wrap(c, 'sock', 'h').t == 'tls' and c.calls == [(True, 'h'), (False, 'h')] and tlsres.stats['used'] == 1, 'short of memory (ENOMEM): the blocks let go, tried once more')
c = Ctx([MemoryError()])
tlsres.take()
ok(tlsres.wrap(c, 'sock', 'h').t == 'tls' and len(c.calls) == 2, '...MemoryError too')
tlsres.take()
c = Ctx([OSError(113)])
try:
    tlsres.wrap(c, 'sock', 'h')
    ok(False, 'another error: raised, not retried')
except OSError:
    ok(len(c.calls) == 1 and tlsres.held(), 'another error: raised, not retried, the blocks kept')
tlsres.free()
c = Ctx([OSError(12)])
try:
    tlsres.wrap(c, 'sock', 'h')
    ok(False, 'short of memory with no blocks held: raised')
except OSError:
    ok(len(c.calls) == 1, 'short of memory with no blocks held: raised (nothing to let go)')


class Sock:
    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1


class Tls:  # (MicroPython after a failed deferred handshake: the plain socket detached, close() does nothing)
    def write(self, b):
        raise ValueError('The certificate is not correctly signed by the trusted CA')

    def read(self, n):
        return b''

    def close(self):
        pass


class C2:
    def wrap_socket(self, sock, server_hostname=None, do_handshake_on_connect=True):
        return Tls()


raw = Sock()
conn = tlsres.wrap(C2(), raw, 'h')
try:
    conn.write(b'GET /')
except ValueError:
    pass
conn.close()
ok(raw.closed == 1, 'a handshake refused at the first write: close() still closes the plain socket')
tlsres.free()
conn = tlsres.wrap(C2(), Sock(), 'h')
ok(not tlsres.held(), '(blocks let go before this connection)')
conn.close()
ok(tlsres.held(), 'held again the moment a connection is closed, before its reply is decoded')
tlsres.free()
tlsres.opened()
conn = tlsres.wrap(C2(), Sock(), 'h')
conn.close()
ok(not tlsres.held(), '...but not while a kept-open connection is open')
tlsres.closed()
ok(tlsres.held(), '...held again when that one closes')
for n in sorted(os.listdir(fw)):
    if n.endswith('.py') and n != 'tlsres.py':
        src = open(os.path.join(fw, n)).read()
        ok('.wrap_socket(' not in src.replace("ctx.wrap_socket(s, server_hostname=h))", ''), '%s: TLS only through tlsres.wrap' % n)
core = open(os.path.join(fw, 'core.py')).read()
ok(re.search(r'^import tlsres; tlsres\.take\(\)', core, re.M) and core.index('tlsres.take(') < core.index('import notify'),
   'core.py takes it first thing, before the rest is loaded')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
