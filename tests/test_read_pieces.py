"""python3 tests/test_read_pieces.py - a reply read in smaller pieces when the memory is broken up (tlsres.Pieces):
tado's room list stopped at 8 KB on the Pico (2026-12-12 02:46) with 35 KB free but no free piece of 1 KB. Memory
over a limit is refused (tlsres's bytearray and bytes stood in for), and the whole reply must still come, through
tado.req and weather.get alike; a failure inside the read itself (data may be gone) is never retried (Codex)."""
import builtins, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import tlsres
import tado as T
import weather as W
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


LIM = [None, 0]  # [largest piece of memory there is (None: any), allocations refused]


def _cap(n):
    if LIM[0] is not None and n > LIM[0]:
        LIM[1] += 1
        raise MemoryError('memory allocation failed, allocating %d bytes' % n)


def _bytearray(n):
    _cap(n if isinstance(n, int) else len(n))
    return builtins.bytearray(n)


def _bytes(x=b''):
    _cap(len(x))
    return builtins.bytes(x)


COLLECTS = [0]
_gc = tlsres.gc


class _GC:
    def collect(self):
        COLLECTS[0] += 1
        _gc.collect()

    def __getattr__(self, k):
        return getattr(_gc, k)


tlsres.bytearray, tlsres.bytes, tlsres.gc = _bytearray, _bytes, _GC()


class Conn:
    """A TLS connection: readinto fills what it can (a blocking read fills the buffer, as mp_stream_rw does).
    fail_at: that read takes its data off the connection, then fails (MemoryError after the read)."""
    def __init__(self, data, fail_at=None):
        self.data, self.sizes, self.sent, self.fail_at = data, [], [], fail_at

    def readinto(self, b):
        self.sizes.append(len(b))
        if self.fail_at is not None and len(self.sizes) == self.fail_at:
            self.data = self.data[len(b):]
            raise MemoryError('after the read')
        n = min(len(b), len(self.data))
        b[:n] = self.data[:n]
        self.data = self.data[n:]
        return n

    def write(self, b):
        self.sent.append(b)

    def settimeout(self, t):
        pass

    def close(self):
        pass


def drain(p):
    out = b''
    while True:
        c = p.read()
        if not c:
            return out
        out += c


data = builtins.bytes(range(256)) * 20
LIM[:] = [None, 0]
c = Conn(data)
ok(drain(tlsres.Pieces(c)) == data and set(c.sizes) == {1024} and LIM[1] == 0,
   'Pieces: memory whole: 1 KB reads, nothing refused')
LIM[:] = [970, 0]
COLLECTS[0] = 0
c = Conn(data)
p = tlsres.Pieces(c)
ok(drain(p) == data, 'Pieces: the whole 5120 bytes with no piece over 970 to be had')
ok(set(c.sizes) == {256} and p.size == 256, 'Pieces: a 256-byte buffer from the first refusal on (%s)' % sorted(set(c.sizes)))
ok(COLLECTS[0] == 1 and LIM[1] == 1, 'Pieces: one refusal, one collect, the smaller size kept (%d, %d)' % (COLLECTS[0], LIM[1]))
LIM[:] = [100, 0]
c = Conn(data)
ok(drain(tlsres.Pieces(c)) == data and set(c.sizes) == {64}, 'Pieces: down to 64-byte pieces (%s)' % sorted(set(c.sizes)))
LIM[:] = [32, 0]
c = Conn(data)
try:
    tlsres.Pieces(c).read()
    ok(False, 'Pieces: no piece of 64 bytes: MemoryError raised')
except MemoryError:
    ok(c.sizes == [] and c.data == data, 'Pieces: no piece of 64 bytes: MemoryError raised, nothing read')
LIM[:] = [None, 0]
c = Conn(data)
p = tlsres.Pieces(c)
first = p.read()
LIM[:] = [300, 0]
rest = drain(p)
ok(first + rest == data and LIM[1] >= 1 and set(c.sizes) == {1024},
   'Pieces: a copy out of the 1 KB buffer refused: copied smaller from the same buffer, nothing lost (%d refused)' % LIM[1])
LIM[:] = [None, 0]
c = Conn(data, fail_at=2)
p = tlsres.Pieces(c)
p.read()
try:
    drain(p)
    ok(False, 'Pieces: a failure inside the read is raised, never retried')
except MemoryError:
    ok(len(c.sizes) == 2, 'Pieces: a failure inside the read (data may be gone) is raised, never retried')

# tado.req and weather.get: a 9.3 KB reply, no 1 KB piece to be had from the start
body = (b'[' + b','.join(b'{"id":%d,"name":"r%d","pad":"%s"}' % (i, i, b'p' * 300) for i in range(28)) + b']')
reply = b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n' % len(body) + body


class RawSock:
    def __init__(self, *a):
        pass

    def settimeout(self, t):
        pass

    def connect(self, a):
        pass

    def close(self):
        pass


import socket
og, osock, otls, oq, oopen = socket.getaddrinfo, socket.socket, T._tls, T.quota, W._open
try:
    socket.getaddrinfo = lambda *a: [(2, 1, 6, '', ('1.2.3.4', 443))]
    socket.socket = RawSock
    T.quota = lambda h: None
    LIM[:] = [970, 0]
    conn = Conn(reply)
    T._tls = lambda s, host: conn
    st, b = T.req('hops.tado.com', 'GET', '/homes/1/rooms', token='t')
    ok(st == 200 and b == body and set(conn.sizes) == {256},
       'tado.req: the whole room list (%d bytes) in 256-byte pieces' % len(b))
    LIM[:] = [970, 0]
    conn = Conn(reply)
    W._open = lambda host, rq, t0, dl: (RawSock(), conn)
    b = W.get('api.open-meteo.com', '/v1/forecast')
    ok(b == body and set(conn.sizes) == {256}, 'weather.get: the whole reply in 256-byte pieces')
    LIM[:] = [None, 0]
    conn = Conn(reply, fail_at=3)
    try:
        T.req('hops.tado.com', 'GET', '/homes/1/rooms', token='t')
        ok(False, 'tado.req: a failure inside a read: MemoryError raised')
    except MemoryError:
        ok(len(conn.sizes) == 3, 'tado.req: a failure inside a read: MemoryError raised (heat.py: short of memory), not retried')
finally:
    socket.getaddrinfo, socket.socket, T._tls, T.quota, W._open = og, osock, otls, oq, oopen
    tlsres.bytearray, tlsres.bytes, tlsres.gc = builtins.bytearray, builtins.bytes, _gc

class RecvOnly:  # CPython's ssl socket: recv_into, no readinto
    def __init__(self, data): self.d = data
    def recv_into(self, b):
        n = min(len(b), len(self.d)); b[:n] = self.d[:n]; self.d = self.d[n:]; return n
pc, got = tlsres.Pieces(RecvOnly(b'x' * 3000)), b''
while True:
    c = pc.read()
    if not c:
        break
    got += c
ok(got == b'x' * 3000, 'Pieces: a socket with only recv_into (CPython) reads the whole reply')
class TOnly:
    def __init__(self): self.t, self.shook = RecvOnly(b'abc'), True
b = bytearray(8)
ok(tlsres.Conn.readinto(TOnly(), b) == 3 and bytes(b[:3]) == b'abc', 'Conn.readinto: falls back to recv_into (CPython)')

print('%d failed' % fails if fails else 'all ok')
sys.exit(1 if fails else 0)
