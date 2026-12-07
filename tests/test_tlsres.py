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
# read_head (v1.3.128): a reply's headers a byte at a time into ONE buffer, never a byte of the body
def feeder(data, sizes=None):
    pos, asked = [0], []

    def rd(n):
        asked.append(n)
        c = data[pos[0]:pos[0] + n]
        pos[0] += len(c)
        return c
    return rd, pos, asked


HD = b'HTTP/1.1 200 OK\r\nContent-Length: 5\r\nX-A: 1\r\n\r\n'
rd, pos, asked = feeder(HD + b'hello')
h, whole = tlsres.read_head(rd)
ok(h == HD and whole is True and isinstance(h, bytes) and pos[0] == len(HD) and set(asked) == {1}, 'the headers, to the blank line, and not a byte of the body taken')
for name, data in (('\\r\\r\\n\\r\\n (a stray CR before the end)', b'A: 1\r\r\n\r\nBODY'), ('\\r\\n\\r\\r\\n\\r\\n', b'A\r\n\r\r\n\r\nBODY'),
                   ('\\n\\n alone is not the end', b'A: 1\n\nB: 2\r\n\r\nBODY'), ('nothing but the blank line', b'\r\n\r\nBODY')):
    rd, pos, asked = feeder(data)
    h, whole = tlsres.read_head(rd)
    ok(whole and h == data[:data.index(b'\r\n\r\n') + 4] and h.endswith(b'\r\n\r\n') and data[pos[0]:] == b'BODY', 'ends exactly where endswith(CRLF CRLF) did: ' + name)
import random
rnd = random.Random(3)
same = True
for _ in range(400):
    data = bytes(rnd.choice(b'\r\nab') for _ in range(rnd.randrange(0, 40))) + (b'\r\n\r\n' if rnd.random() < 0.7 else b'') + b'xyz'
    rd, pos, asked = feeder(data)
    h, whole = tlsres.read_head(rd)
    old, i = b'', 0  # (as the loops were)
    while not old.endswith(b'\r\n\r\n') and i < len(data):
        old += data[i:i + 1]
        i += 1
    same = same and h == old and whole == old.endswith(b'\r\n\r\n')
ok(same, '400 random byte streams: the same bytes, and the same "complete or not", as head += c / endswith gave')
rd, pos, asked = feeder(b'')
ok(tlsres.read_head(rd) == (b'', False), 'the connection closed before a byte: nothing, not whole (a kept session asks again)')
rd, pos, asked = feeder(b'HTTP/1.1 200 OK\r\nX: ')
ok(tlsres.read_head(rd) == (b'HTTP/1.1 200 OK\r\nX: ', False), 'cut off part-way: what came, not whole')
rd, pos, asked = feeder(b'A' * 9000 + b'\r\n\r\n')
h, whole = tlsres.read_head(rd, 4000)
ok(not whole and len(h) == 4001 and pos[0] == 4001, 'headers past the cap: stopped there (never read for ever)')
n = [0]
rd, pos, asked = feeder(b'A' * 9000 + b'\r\n\r\n')
h, whole = tlsres.read_head(rd, None, lambda: (n.__setitem__(0, n[0] + 1), n[0] < 50)[1])
ok(not whole and len(h) == 50, 'the deadline passed (ok() says stop): stopped at that byte')
rd, pos, asked = feeder(HD)
ok(tlsres.read_head(rd, len(HD) - 1, lambda: False) == (HD[:1], False) and tlsres.read_head(feeder(b'\r\n\r\n')[0], 3) == (b'\r\n\r\n', True), 'complete on the very byte the cap is reached: whole')
for n_, f in (('tado.py', 3), ('weather.py', 1)):  # (tado: the one-off get, Session.get and Session.pre)
    src = open(os.path.join(fw, n_)).read()
    ok(src.count('read_head(') == f and 'head += c' not in src.replace("            head += c\n            k = head.find", '') and "head.endswith(b'\\r\\n\\r\\n')" not in src.split('def req(')[0] + src.split('def req(')[-1].split('finally:', 1)[-1],
       '%s: its byte-at-a-time header reads go through read_head (%d)' % (n_, f))
# v1.3.134: room for a long-chain handshake (ROOM), measured on the Pico: with too little memory mbedtls calls the
# certificate badly signed. The reserve is let go, then the other kept-open connections shut; a failure for lack of
# memory is reported as that.
class _GM(_GC):  # a collector that also says how much is free: BASE, plus the reserve when let go, plus 25 KB a
    def __init__(self, base):  # kept-open connection shut
        _GC.__init__(self, 8192)
        self.base = base

    def mem_free(self):
        return self.base + (0 if tlsres._blk else 21184) + 25000 * sum(1 for o in owners if o.s is None)


class _Own:
    def __init__(self):
        self.s = object()
        tlsres.opened(self)

    def close(self):
        if self.s is not None:
            self.s = None
            tlsres.closed(self)


class _TV(_T):
    def write(self, b):
        self.seen.append('write')
        raise ValueError('\nThe certificate is not correctly signed by the trusted CA\n')


def scene(base, n_owners=0, room=None, t=_T):
    global owners
    tlsres.gc = real_gc
    del tlsres._kept[:]
    tlsres._open[0] = 0
    tlsres._rule[0], tlsres._rule[1] = 0, None
    tlsres.take()
    owners = []
    owners = [_Own() for _ in range(n_owners)]
    for k in ('shut', 'short'):
        tlsres.stats.pop(k, None)
    g = tlsres.gc = _GM(base)
    c = tlsres.Conn(t(g), t(g), tlsres.ROOM if room is None else room)
    return g, c


ROOM = tlsres.ROOM
g, c = scene(ROOM + 5000)
c.write(b'GET')
ok(tlsres.held() and 'shut' not in tlsres.stats, 'room enough: the reserve stays held, nothing shut')
g, c = scene(ROOM - 5000)
c.write(b'GET')
ok(not tlsres.held() and 'shut' not in tlsres.stats and c.t.seen, '5 KB short: the reserve let go (21 KB), which is enough')
c.close()
ok(tlsres.held(), '...and held again when the connection is done')
g, c = scene(ROOM - 30000, 1)
c.write(b'GET')
ok(owners[0].s is None and tlsres.stats.get('shut') == 1 and not tlsres.held() and tlsres._kept == [] and c.t.seen, "30 KB short with tado's night connection open: the reserve let go, then that connection shut (it opens again by itself)")
c.close()
ok(tlsres.held() and tlsres._open[0] == 0, '...the reserve held again after')
g, c = scene(ROOM - 5000, 1)
c.write(b'GET')
ok(owners[0].s is not None and 'shut' not in tlsres.stats, 'only 5 KB short: the reserve is enough, the kept-open connection left alone')
g, c = scene(ROOM - 30000, 1, 0)
c.write(b'GET')
ok(owners[0].s is not None and tlsres._blk == [] or tlsres.held() and owners[0].s is not None, 'a connection that asks for no room (tado, Open-Meteo): nothing let go or shut for it, as before')
g, c = scene(ROOM - 30000, 0)
own = _Own()
own.s = c  # (the kept-open connection's own handshake)
owners.append(own)
c.write(b'GET')
ok(own.s is c and 'shut' not in tlsres.stats, "a kept-open connection's own handshake never shuts itself")
tlsres.closed(own)
g, c = scene(ROOM - 60000, 1, None, _TV)
try:
    c.write(b'GET')
    ok(False, 'short even after everything: the handshake refused')
except OSError as ex:
    ok(ex.args[0] == 12 and tlsres.stats.get('short') == 1 and tlsres._rule == [0, None], 'still short, and mbedtls says "certificate not correctly signed": reported as out of memory (errno 12), which callers retry or explain')
except ValueError:
    ok(False, 'still short: out of memory, not a certificate error')
c.close()
g, c = scene(ROOM + 5000, 0, None, _TV)
try:
    c.write(b'GET')
    ok(False, 'a bad certificate with room enough: refused')
except ValueError:
    ok('short' not in tlsres.stats, 'room enough and the certificate refused: that is a certificate error, as ever')
except OSError:
    ok(False, 'room enough and the certificate refused: a certificate error')
c.close()
g, c = scene(ROOM - 60000, 0, None, _T)
g2 = tlsres.gc


class _TO(_T):
    def write(self, b):
        raise OSError(-29312)


c = tlsres.Conn(_TO(g2), _TO(g2), ROOM)
try:
    c.write(b'GET')
except OSError as ex:
    ok(ex.args[0] == -29312, 'short, and the handshake fails some other way (the connection reset): that error, unchanged')
c.close()
tlsres.gc = real_gc
del tlsres._kept[:]
tlsres._open[0] = 0
tlsres.gc = type('g', (), {'collect': staticmethod(lambda: None)})  # (CPython: no mem_free)
c = tlsres.Conn(_T(_GC(8192)), _T(_GC(8192)), ROOM)
ok(tlsres._room(c) is False, 'where free memory cannot be asked (not a Pico): nothing done')
tlsres.gc = real_gc
ok(38000 <= ROOM <= 48000, 'ROOM is what was measured on the Pico: fine with 39 KB after the buffers, refused with 34 KB (%d)' % ROOM)
for n_, want in (('updater.py', 'tlsres.wrap(ctx, s, HOST, tlsres.ROOM)'), ('notify.py', 'tlsres.wrap(ctx, s, host, tlsres.ROOM)'), ('share.py', 'tlsres.wrap(ctx, s, host, tlsres.ROOM)'),
                 ('weather.py', "tlsres.wrap(ctx, s, host, 0 if name == CA_WX else tlsres.ROOM)"), ('tado.py', "__import__('tlsres').opened(self)")):
    ok(want in open(os.path.join(fw, n_)).read(), '%s: %s' % (n_, want))
# v1.3.135: the set-up itself (the record buffers) short of memory: a connection that asked for room has a third try,
# with the other kept-open connection shut (on the Pico: 43 KB free, tado's connection open -> ENOMEM, nothing shut)
def scene2(n_owners, held=True):
    global owners
    tlsres.gc = real_gc
    del tlsres._kept[:]
    tlsres._open[0] = 0
    tlsres.take() if held else tlsres.free()
    owners = [_Own() for _ in range(n_owners)]
    tlsres.stats.pop('shut', None)


scene2(1)
c = Ctx([OSError(12), OSError(12)])
ok(tlsres.wrap(c, 'sock', 'h', ROOM).t == 'tls' and len(c.calls) == 3 and owners[0].s is None and tlsres.stats.get('shut') == 1 and tlsres._kept == [],
   'set-up short with the blocks held and let go: the kept-open connection shut, a third try')
scene2(1, False)
c = Ctx([MemoryError()])
ok(tlsres.wrap(c, 'sock', 'h', ROOM).t == 'tls' and len(c.calls) == 2 and owners[0].s is None, '...with no blocks held to let go (not taken while a connection is kept open): shut at once, tried again')
scene2(1)
c = Ctx([OSError(12), OSError(12)])
try:
    tlsres.wrap(c, 'sock', 'h')
    ok(False, 'no room asked: two tries only')
except OSError:
    ok(len(c.calls) == 2 and owners[0].s is not None, 'a connection that asked for no room (tado, Open-Meteo): two tries as before, nothing shut for it')
scene2(0)
c = Ctx([OSError(12), OSError(12)])
try:
    tlsres.wrap(c, 'sock', 'h', ROOM)
    ok(False, 'nothing to shut: two tries only')
except OSError:
    ok(len(c.calls) == 2 and 'shut' not in tlsres.stats, 'room asked but nothing kept open to shut: two tries, the error as it is')
scene2(1)
c = Ctx([OSError(12), OSError(12), OSError(12)])
try:
    tlsres.wrap(c, 'sock', 'h', ROOM)
    ok(False, 'short even then: the error')
except OSError as ex:
    ok(ex.args[0] == 12 and len(c.calls) == 3, 'short even with the other connection shut: out of memory, after three tries and no more')
scene2(1)
c = Ctx([OSError(104)])
try:
    tlsres.wrap(c, 'sock', 'h', ROOM)
    ok(False, 'another error: raised')
except OSError as ex:
    ok(ex.args[0] == 104 and len(c.calls) == 1 and owners[0].s is not None and tlsres.held(), 'any other error: raised at once, nothing let go or shut')
scene2(0)
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
