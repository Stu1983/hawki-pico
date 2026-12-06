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
# the handshake (the first write or read of a connection) with the collect-every-8-KB rule off, then back (v1.3.118)
class _GC:
    def __init__(self, th):
        self.th, self.log = th, []

    def threshold(self, *a):
        if a:
            self.log.append(('threshold', a[0]))
            self.th = a[0]
        return self.th if not a else None

    def collect(self):
        self.log.append(('collect', self.th))


class _T:
    def __init__(self, g, fail=False):
        self.g, self.fail, self.seen = g, fail, []

    def write(self, b):
        self.seen.append(('write', self.g.th))
        if self.fail:
            raise OSError(-9984)
        return len(b)

    def read(self, n):
        self.seen.append(('read', self.g.th))
        return b'x'

    def close(self):
        pass


real_gc = tlsres.gc


def fresh(th):
    tlsres._rule[0], tlsres._rule[1] = 0, None
    g = tlsres.gc = _GC(th)
    return g


ok(tlsres.LONG is False, 'as released: the rule is off for a handshake only (v1.3.120, off to the close, broke memory up)')
g = fresh(8192)
c = tlsres.Conn(_T(g), _T(g))
c.write(b'GET')
c.read(1)
c.close()
ok(c.t.seen == [('write', -1), ('read', 8192)] and g.th == 8192 and tlsres._rule == [0, None], 'a fetch: off for its handshake, back on for the rest (%s)' % c.t.seen)
tlsres.LONG = True  # (the rest: the whole-fetch way, kept for measuring)
g = fresh(8192)
c = tlsres.Conn(_T(g), _T(g))
c.write(b'GET')
c.read(1)
c.write(b'more')
ok(c.t.seen == [('write', -1), ('read', -1), ('write', -1)], 'from the first write (the handshake) the rule is off for the whole fetch (%s)' % c.t.seen)
ok(g.log == [('collect', 8192), ('threshold', -1)], 'collected once before, then the rule off (%s)' % g.log)
c.close()
ok(g.th == 8192 and g.log[2:] == [('threshold', 8192), ('collect', 8192)], 'closed: the rule back as it was, and collected (%s)' % g.log[2:])
c.close()
ok(g.th == 8192 and len(g.log) == 4 and tlsres._rule == [0, None], 'closed twice: nothing more')
g = fresh(8192)
c = tlsres.Conn(_T(g), _T(g))
c.recv(1)
c.sendall(b'x')
c.close()
ok(c.t.seen == [('read', -1), ('write', -1)] and g.th == 8192, 'a connection read first: the same (%s)' % c.t.seen)
g = fresh(8192)
c = tlsres.Conn(_T(g, fail=True), _T(g))
try:
    c.write(b'GET')
    ok(False, 'a handshake that fails: the error comes through')
except OSError:
    ok(g.th == 8192 and g.log[-1] == ('collect', 8192) and tlsres._rule == [0, None], 'a handshake that fails (a certificate refused): the rule is back at once')
c.close()
ok(g.th == 8192 and tlsres._rule == [0, None], '...and its close changes nothing more')
g = fresh(8192)
c = tlsres.Conn(_T(g), _T(g))
c.brief = True  # (tado.Session: kept open across other work)
c.write(b'GET')
c.read(1)
ok(c.t.seen == [('write', -1), ('read', 8192)] and tlsres._rule == [0, None], 'a kept-open connection (.brief): off for its handshake only (%s)' % c.t.seen)
c.close()
g = fresh(8192)
a, b = tlsres.Conn(_T(g), _T(g)), tlsres.Conn(_T(g), _T(g))
a.write(b'1')
b.write(b'2')
a.close()
ok(g.th == -1, 'two at once: still off while the second is open')
b.close()
ok(g.th == 8192 and tlsres._rule == [0, None], '...and back when the last one closes')
g = fresh(8192)
tlsres.hold()
tlsres.hold()
tlsres.release()
ok(g.th == -1, 'hold() twice, release() once: still off')
tlsres.release(collect=False)
ok(g.th == 8192 and ('collect', 8192) not in g.log, 'the last release puts it back (collect=False: no collection of its own)')
tlsres.release()
ok(g.th == 8192 and tlsres._rule == [0, None], 'a release too many: nothing')
g = fresh(-1)
c = tlsres.Conn(_T(g), _T(g))
c.write(b'GET')
c.close()
ok(g.th == -1 and not [x for x in g.log if x[0] == 'threshold'], 'no rule set (off already): never turned on by a connection')
tlsres.gc = real_gc
tlsres._rule[0], tlsres._rule[1] = 0, None
tlsres.LONG = False
c = tlsres.Conn(_T(_GC(0)), _T(_GC(0)))
ok(c.write(b'GET') == 3, "where there is no such rule (CPython's gc): just the write")
c.close()
ok(tlsres._rule == [0, None], '...and nothing left held')
src_t = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'tado.py')).read()
ok('self.s.brief = True' in src_t, "tado's kept-open session asks for the handshake only")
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
