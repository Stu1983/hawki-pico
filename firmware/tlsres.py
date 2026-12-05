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
stats = {'freed': 0, 'taken': 0, 'missed': 0}
_open = [0]  # kept-open connections (tado.Session): not taken back while one is open (its replies need the room)


def opened():
    _open[0] += 1


def closed():
    _open[0] = max(0, _open[0] - 1)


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


def held():
    return len(_blk) == len(SIZES)


def view():
    return dict(stats, held=held(), sizes=list(SIZES))
