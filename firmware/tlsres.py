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


_kept = []  # the kept-open connections' owners (their .close() shuts them, their .s is the Conn): see _room


def opened(owner=None):
    _open[0] += 1
    if owner is not None:
        _kept.append(owner)


def closed(owner=None):
    if owner is not None and owner in _kept:
        _kept.remove(owner)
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


class Pieces:
    """A reply read a piece at a time, smaller pieces when the memory is broken up: tado's room list, read in 1 KB
    pieces, stopped at 8 KB on the Pico with 35 KB free but none of it in one piece of 1 KB (2026-12-12 02:46, after
    the handshake had taken the one 22 KB hole). Nothing is ever asked of the connection twice: memory is only
    allocated where a failure has taken nothing from it - the buffer read into (before the read: readinto, which makes
    nothing after it reads) and the copies out of that buffer (the data still in it) - each tried smaller, down to
    64 bytes, if it doesn't fit. (Retrying read(n) itself is not safe: MicroPython makes its bytes object after the
    read, so a MemoryError there has already taken the data - Codex 2026-12-12.) read() -> bytes, b'' at the end."""
    def __init__(self, s, size=1024):
        self.ri = s.readinto if hasattr(s, 'readinto') else s.recv_into  # (CPython's sockets: recv_into)
        self.size = self.cs = size
        self.mv, self.n, self.i = None, 0, 0

    def read(self):
        if self.i >= self.n:
            while self.mv is None:
                try:
                    self.mv = memoryview(bytearray(self.size))
                except MemoryError:
                    self._smaller('size')
            self.n, self.i = self.ri(self.mv) or 0, 0
            if not self.n:
                return b''
        while True:
            k = min(self.cs, self.n - self.i)
            try:
                c = bytes(self.mv[self.i:self.i + k])
                break
            except MemoryError:
                self._smaller('cs')
        self.i += k
        return c

    def _smaller(self, which):
        v = getattr(self, which)
        if v <= 64:
            raise MemoryError('no memory for a piece of the reply')
        setattr(self, which, v // 4)
        if which == 'size':
            self.cs = min(self.cs, self.size)
        gc.collect()


def free():
    """Let the blocks go (just before a TLS connection is set up), and collect, so their hole is there to be had."""
    if _blk:
        del _blk[:]
        stats['freed'] += 1
    gc.collect()


LONG = False  # Off for a whole fetch (to its close), not only its handshake. v1.3.120 had this on, together with the
# rule off for each web request, and within minutes of a start the biggest free piece of memory was 12-22 KB (62 KB
# before) and the blocks held for TLS were needed. Which of the two did it is not known yet: both off (as v1.3.118,
# measured sound) until each has been measured alone on the Pico, from a fresh start, with a browser's page loads.
_rule = [0, None]  # how many are holding the collect-every-N-bytes rule off, and what it was


def hold():
    """Turn the collect-every-8-KB rule (core.gc_every) off until release(): counted, so sections may overlap or nest.
    Nothing to do where there is no such rule (CPython) or it is off already."""
    if _rule[0] == 0:
        try:
            old = gc.threshold()
            if old is not None and old > 0:
                gc.threshold(-1)
                _rule[1] = old
        except (AttributeError, TypeError, ValueError):
            pass
    _rule[0] += 1


def release(collect=True):
    """The last one out puts the rule back as it was, and collects (what the section dropped goes at once, as the rule
    would have had it; collect=False where the caller collects anyway)."""
    _rule[0] = max(0, _rule[0] - 1)
    if _rule[0] == 0 and _rule[1] is not None:
        old, _rule[1] = _rule[1], None
        try:
            gc.threshold(old)
        except (AttributeError, TypeError, ValueError):
            pass
        if collect:
            gc.collect()


ROOM = 40960  # free memory a handshake with a long RSA chain needs, its record buffers already set up. Measured on the
# Pico (2026-12-06, GitHub: three certificates up to a 4096-bit root, memory taken away a KB at a time): fine with
# 60 KB free before the connection (39 KB once its 21 KB of buffers are there), refused with 55 KB, and refused as
# "The certificate is not correctly signed by the trusted CA": mbedtls ran out of memory checking a signature and
# called that a bad signature. With tado's night connection open the Pico has 35-74 KB: update checks failed at night
# with that message, and a phone alert could have. So a connection that says it needs the room (wrap(..., ROOM)) gets
# it before its handshake (_room), and if it still can't, the failure is called what it is: out of memory.


def _room(conn):
    """Room for conn's handshake: the held blocks let go if memory is short of conn.room, then the other kept-open
    connections shut (tado's night one opens again by itself at its next request). True if it is still short."""
    mf = getattr(gc, 'mem_free', None)
    if mf is None or mf() >= conn.room:
        return False
    if _blk:
        del _blk[:]
        stats['freed'] += 1
        gc.collect()
        if mf() >= conn.room:
            return False
    _shut(conn)
    return mf() < conn.room


def _shut(conn=None):
    """The kept-open connections shut, all but conn's own, for the room they take. True if any was."""
    shut = False
    for o in list(_kept):
        if getattr(o, 's', None) is not conn:
            try:
                o.close()
            except Exception:
                pass
            shut = True
    if shut:
        stats['shut'] = stats.get('shut', 0) + 1
        del _blk[:]  # (closed() held them again)
        gc.collect()
    return shut


def refused(ex):
    """A certificate chain the list doesn't trust, refused in the handshake (so before a byte of the request has gone):
    MicroPython's words for it, or MBEDTLS_ERR_X509_CERT_VERIFY_FAILED. Only this is worth trying another list for: an
    expired certificate or the wrong name is refused by every list alike. (Memory too short to check a chain at all
    comes as OSError(12): Conn._first.)"""
    return 'not correctly signed by the trusted CA' in str(ex) or bool(getattr(ex, 'args', None)) and ex.args[0] == -0x2700


def _oom(ex):
    return isinstance(ex, MemoryError) or isinstance(ex, OSError) and bool(ex.args) and ex.args[0] == 12  # (ENOMEM: mbedtls' MBEDTLS_ERR_SSL_ALLOC_FAILED)


class Conn:
    """A TLS connection that closes its plain socket too. When the deferred handshake fails (a certificate refused,
    memory short), MicroPython detaches the plain socket from the TLS one before raising, and the TLS one's close()
    then does nothing (extmod/modtls_mbedtls.c), so the plain socket would be left open: this closes both."""
    def __init__(self, t, raw, room=0):
        self.t, self.raw, self.room = t, raw, room  # (room: free memory its handshake needs: ROOM, or 0 = as it comes)
        self.shook = False  # (the handshake is done by the first write, or read: see _first)
        self.held = self.brief = False  # (held: this connection has the collect rule off; brief: only for its handshake)

    def read(self, n):
        t = self.t
        f = t.read if hasattr(t, 'read') else t.recv
        return f(n) if self.shook else self._first(f, n)

    def readinto(self, b):
        t = self.t
        f = t.readinto if hasattr(t, 'readinto') else t.recv_into  # (CPython's ssl sockets: recv_into)
        return f(b) if self.shook else self._first(f, b)

    def write(self, b):
        t = self.t
        f = t.write if hasattr(t, 'write') else t.sendall
        return f(b) if self.shook else self._first(f, b)

    def _first(self, f, x):
        """The first write or read, which does the handshake: from here until the connection is closed (or rest()) the
        collect-every-8-KB rule (core.gc_every) is off. Measured on the Pico: mbedtls allocates and drops some hundreds
        of KB of big numbers in a handshake, so the rule collected ~40 times in one, each ~60 ms with every page
        waiting (tado's login 3.3 s with it, 0.95 s without: v1.3.118); and the same went on while a reply was read and
        decoded (a forecast fetched whole: 2.9-5.8 s with it, 1.5 s without: v1.3.120). Memory is collected once before
        (all the room there is) and once when the rule goes back on; in between MicroPython still collects by itself
        whenever an allocation doesn't fit. Every fetch here is one blocking call from this write to its close(), so
        nothing else runs with the rule off; a connection kept open across other work (tado.Session) sets .brief and
        has the rule back straight after the handshake."""
        self.shook = True
        gc.collect()
        short = bool(self.room) and _room(self)
        hold()
        self.held = True
        try:
            r = f(x)
        except BaseException as ex:
            self.rest()  # (a handshake that failed: back at once, whatever the caller does next)
            if short and isinstance(ex, ValueError):  # (mbedtls's "certificate not correctly signed", with too
                stats['short'] = stats.get('short', 0) + 1  # little memory to check one: see ROOM)
                raise OSError(12)
            raise
        if self.brief or not LONG:
            self.rest()
        return r

    def rest(self):
        """The rule back on now (no-op if this connection isn't holding it off)."""
        if self.held:
            self.held = False
            release()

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
        self.rest()
        take()  # (held again the moment the connection is done, before its reply is decoded: measured on the Pico, the
        # tado login's tokens, decoded just after, settled in the hole and the blocks were never had back; not while
        # a kept-open connection is open: take() waits for that one's close)


def wrap(ctx, sock, host, room=0):  # (room: the free memory the handshake will need: ROOM, or 0: see _room)
    """ctx.wrap_socket(sock, server_hostname=host), the held blocks used only if it runs out of memory without them:
    tried first as it is (memory that is still whole, at the start, needs no help, and the blocks' hole stays clean
    for later, when it does: v1.3.67 let them go for every connection, and the start's own fetches filled their hole
    before Tado's first read, measured on the Pico); then the blocks let go and tried once more.

    The handshake is left for the first write (do_handshake_on_connect=False), so wrap_socket only sets up: MicroPython
    allocates the record buffers in mbedtls_ssl_setup before anything is sent and leaves the socket open when that
    fails (extmod/modtls_mbedtls.c), so trying the setup again is safe; a failure in the handshake itself, after bytes
    have gone, is never retried here. (Tested on the Pico: a deferred handshake connects, and a server whose
    certificate isn't in the list is still refused, at the first write.)

    A connection that asked for room (v1.3.135) has one more try: with the other kept-open connection shut (measured on
    the Pico: with 43 KB free and tado's night connection open, GitHub's set-up ran out even with the blocks let go)."""
    def setup():
        return Conn(ctx.wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False), sock, room)
    more = lambda: bool(room) and any(getattr(o, 's', None) is not None for o in _kept)  # (a connection to shut for it)
    try:
        return setup()
    except Exception as ex:
        if not _oom(ex) or not (_blk or more()):
            raise
    if _blk:
        free()
        stats['used'] += 1
        stats['by'] = host  # (the last connection that needed them)
        try:
            return setup()
        except Exception as ex:
            if not _oom(ex) or not more():
                if _oom(ex):
                    _dump(host, room, 'blocks let go')  # (short even with the blocks let go: the heap as it is then, for a look)
                raise
    _shut()
    try:
        return setup()
    except Exception as ex:
        if _oom(ex):
            _dump(host, room, 'kept connection shut')
        raise


_dumped = [False]


def _dump(host='', room=0, step=''):
    """MicroPython's heap map (micropython.mem_info(1)) into tlsfail.txt, once per start: what the memory looked like
    when a connection couldn't be set up even with the blocks let go (read by maintenance; nothing private in it).
    v1.3.159: headed by when and for which server (one was written at 22:40 on 2026-12-06 and nothing said whose);
    v1.3.160: and at which step it gave up, with the kept-open count and the blocks' counts."""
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
            try:  # (the map still comes if the heading can't be written)
                import time
                f.write(('at %d up %d s host %s room %d after %s; kept open %d; %r\n' % (time.time(), time.ticks_ms() // 1000, host, room or 0, step, _open[0], stats)).encode())
            except Exception:
                pass
            old = os.dupterm(_Cap(f), 0)
            try:
                micropython.mem_info(1)
            finally:
                os.dupterm(old, 0)
    except Exception:
        pass


def read_head(rd, cap=None, ok=None):
    """A reply's headers, a byte at a time (so not a byte of the body is read here) -> (the bytes, True once they end
    with the blank line). False: the connection ended first, they passed cap bytes, or ok() said stop (a deadline).
    Gathered in ONE bytearray: `head += c` on bytes makes a new, longer copy for every byte, and `head.endswith()`
    looks at it each time. Measured on the Pico for a 1.4 KB header (tado's): 947 ms that way, with a megabyte of
    copies for the collector to clear (a day report then held every page up for 4-5 s, 2026-12-06); 41 ms this way."""
    head, m = bytearray(), 0  # (m: how much of \r\n\r\n the last bytes make)
    while m < 4:
        c = rd(1)
        if not c:
            return bytes(head), False
        head += c
        m = m + 1 if c == (b'\r' if m in (0, 2) else b'\n') else 1 if c == b'\r' else 0
        if cap is not None and len(head) > cap or ok is not None and not ok():
            return bytes(head), m == 4
    return bytes(head), True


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
