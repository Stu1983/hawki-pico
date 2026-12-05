"""Memory held for secure (TLS) connections (runs on CPython and MicroPython).

MicroPython never moves memory. After a while up, the Pico's free memory is in pieces: measured on the device
(v1.3.64, micropython.mem_info(1)), 179 KB free but no piece bigger than 10.6 KB, the upper heap sprinkled with small
long-lived objects every 1-2 KB. A TLS connection needs its record buffers in one piece each, so it failed with plenty
free (tado's night read, weather, prices: everything over HTTPS).

What a connection takes, measured on the Pico (heap maps before and with one open, v1.3.65; MicroPython 1.29's
mbedtls: 16 KB in, 4 KB out): a 16,736-byte block (the incoming records) and a 4,448-byte block (outgoing), allocated
one after the other, then smaller pieces (1-2 KB and many small) that fit anywhere. So two blocks of exactly those sizes
are held from the start (both or neither): let go just before a connection is set up (free()), each leaves a hole its
buffer fills exactly, with no spare room in it for small things to settle in (they take the bytearrays' own 16-byte
objects' places); take() holds them again once the connection is done. Tried on MicroPython 1.29's own allocator
against the Pico's pattern (small pieces before the buffers, results kept after): no block 367-482 connections of 500,
these two 500 of 500 and always taken back; one 40 KB block (v1.3.65: its spare half filled with small objects and it
was never whole again), one 21 KB block, with spare room or placed at the top of memory: all worse.
"""
import gc

SIZES = (16736, 4448)  # (the incoming then the outgoing record buffer, as the Pico's mbedtls allocates them)
try:  # (tlsres.json, if there: other sizes to try on the device, {"sizes": [..]}, read at the start: no release needed)
    import json
    with open('tlsres.json') as _f:
        _j = json.load(_f)
    if isinstance(_j, dict) and isinstance(_j.get('sizes'), list) and all(isinstance(n, int) and 0 < n < 65536 for n in _j['sizes']):
        SIZES = tuple(_j['sizes'])
    _f = _j = None
except (OSError, ValueError):
    pass
_blk = []
stats = {'freed': 0, 'taken': 0, 'missed': 0, 'used': 0}  # (used: connections that needed the blocks' hole)
_open = [0]  # kept-open connections (tado.Session): not taken back while one is open (its replies need the room)


def opened():
    _open[0] += 1


def closed():
    _open[0] = max(0, _open[0] - 1)
    take()  # (the kept-open connection is done: held again at once, before anything else settles in the hole)


def take():
    """Hold the blocks again (no-op if held, or while a kept-open connection is open). True if all are held."""
    if len(_blk) == len(SIZES):
        return True
    if _open[0]:
        return False
    try:
        while len(_blk) < len(SIZES):
            _blk.append(bytearray(SIZES[len(_blk)]))
        stats['taken'] += 1
        return True
    except MemoryError:
        del _blk[:]  # (both or neither: one held alone can leave the other's size nowhere to go when let go together)
        stats['missed'] += 1
        return False


def free():
    """Let the blocks go (just before a TLS connection is set up), and collect, so their hole is there to be had."""
    if _blk:
        del _blk[:]
        stats['freed'] += 1
    gc.collect()


def _gc_rule(back):
    """back None: collect, turn the collect-every-N-bytes rule off, -> what it was (None where there is no such rule:
    CPython, or it was already off). Otherwise: put it back as it was and collect."""
    try:
        if back is None:
            old = gc.threshold()
            if old is None or old < 0:
                return None
            gc.collect()
            gc.threshold(-1)
            return old
        gc.threshold(back)
        gc.collect()
    except (AttributeError, TypeError, ValueError):
        pass
    return None


def _oom(ex):
    return isinstance(ex, MemoryError) or isinstance(ex, OSError) and bool(ex.args) and ex.args[0] == 12  # (ENOMEM: mbedtls' MBEDTLS_ERR_SSL_ALLOC_FAILED)


class Conn:
    """A TLS connection that closes its plain socket too. When the deferred handshake fails (a certificate refused,
    memory short), MicroPython detaches the plain socket from the TLS one before raising, and the TLS one's close()
    then does nothing (extmod/modtls_mbedtls.c), so the plain socket would be left open: this closes both."""
    def __init__(self, t, raw):
        self.t, self.raw = t, raw
        self.shook = False  # (the handshake is done by the first write, or read: see _first)

    def read(self, n):
        t = self.t
        f = t.read if hasattr(t, 'read') else t.recv
        return f(n) if self.shook else self._first(f, n)

    def write(self, b):
        t = self.t
        f = t.write if hasattr(t, 'write') else t.sendall
        return f(b) if self.shook else self._first(f, b)

    def _first(self, f, x):
        """The first write or read, which does the handshake, with the collect-every-8-KB rule (core.gc_every) off.
        Measured on the Pico (v1.3.118): mbedtls allocates and drops some hundreds of KB of big numbers in a handshake,
        so that rule collected ~40 times in one, each ~60 ms with every page waiting: tado's login 3.3 s with it,
        0.95 s without; hops.tado.com 1.1 s -> 0.38 s. Memory is collected once before (all the room there is) and
        once after (what the handshake dropped goes at once, as the rule would have had it); in between MicroPython
        still collects by itself whenever an allocation doesn't fit."""
        self.shook = True
        old = _gc_rule(None)
        try:
            return f(x)
        finally:
            _gc_rule(old)

    recv = read
    sendall = write

    def close(self):
        try:
            self.t.close()
        except Exception:
            pass
        try:
            self.raw.close()
        except Exception:
            pass
        take()  # (held again the moment the connection is done, before its reply is decoded: measured on the Pico, the
        # tado login's tokens, decoded just after, settled in the hole and the blocks were never had back; not while
        # a kept-open connection is open: take() waits for that one's close)


def wrap(ctx, sock, host):
    """ctx.wrap_socket(sock, server_hostname=host), the held blocks used only if it runs out of memory without them:
    tried first as it is (memory that is still whole, at the start, needs no help, and the blocks' hole stays clean
    for later, when it does: v1.3.67 let them go for every connection, and the start's own fetches filled their hole
    before Tado's first read, measured on the Pico); then the blocks let go and tried once more.

    The handshake is left for the first write (do_handshake_on_connect=False), so wrap_socket only sets up: MicroPython
    allocates the record buffers in mbedtls_ssl_setup before anything is sent and leaves the socket open when that
    fails (extmod/modtls_mbedtls.c), so trying the setup again is safe; a failure in the handshake itself, after bytes
    have gone, is never retried here. (Tested on the Pico: a deferred handshake connects, and a server whose
    certificate isn't in the list is still refused, at the first write.)"""
    try:
        return Conn(ctx.wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False), sock)
    except Exception as ex:
        if not _oom(ex) or not _blk:
            raise
    free()
    stats['used'] += 1
    stats['by'] = host  # (the last connection that needed them)
    try:
        return Conn(ctx.wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False), sock)
    except Exception as ex:
        if _oom(ex):
            _dump()  # (short even with the blocks let go: the heap as it is then, for a look)
        raise


_dumped = [False]


def _dump():
    """MicroPython's heap map (micropython.mem_info(1)) into tlsfail.txt, once per start: what the memory looked like
    when a connection couldn't be set up even with the blocks let go (read by maintenance; nothing private in it)."""
    if _dumped[0]:
        return
    _dumped[0] = True
    try:
        import io, os, micropython

        class _Cap(io.IOBase):
            def __init__(self, f):
                self.f = f

            def write(self, b):
                self.f.write(b)
                return len(b)

            def readinto(self, b):
                return None

            def ioctl(self, op, arg):
                return 0

        if not hasattr(os, 'dupterm'):
            return
        gc.collect()
        with open('tlsfail.txt', 'wb') as f:
            old = os.dupterm(_Cap(f), 0)
            try:
                micropython.mem_info(1)
            finally:
                os.dupterm(old, 0)
    except Exception:
        pass


_ctxs = {}


def ctx(name, make):
    """The TLS context for a CA file (name), made once by make() and kept: every connection that trusts those roots
    shares it. Measured on the Pico (v1.3.72): reading ca.pem (7 KB, in one piece) and parsing it for every
    connection failed with 150 KB free and no piece that big left, and its parsing chopped memory up further; made
    once at the start, while memory is whole, it never needs that again. (MicroPython lets one context serve any
    number of connections: mbedtls shares its configuration read-only.)"""
    c = _ctxs.get(name)
    if c is None:
        c = _ctxs[name] = make()
    return c


def forget():
    _ctxs.clear()  # (tests: a context made with a stand-in ssl module)


def held():
    return len(_blk) == len(SIZES)


def view():
    return dict(stats, held=held(), sizes=list(SIZES))
