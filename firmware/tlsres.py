"""A block of memory held for secure (TLS) connections (runs on CPython and MicroPython).

MicroPython never moves memory. After a while up, the Pico's free memory is in pieces: measured on the device
(v1.3.64, micropython.mem_info(1)), 179 KB free but no piece bigger than 10.6 KB, the upper heap sprinkled with small
long-lived objects every 1-2 KB. A TLS connection needs two buffers of ~17 KB each in one piece, so it failed with
plenty free. This keeps a 40 KB block from the start, while memory is still whole, and lets it go just before a TLS
connection is set up (free()), so the connection's big buffers land in the hole; take() gets it back once the
connection is done (when it can: a hole that small things have since landed in is retaken later).
"""
import gc

SIZE = 40 * 1024
_blk = [None]
stats = {'freed': 0, 'taken': 0, 'missed': 0}
_open = [0]  # kept-open connections (tado.Session): the block isn't taken back while one is open (its replies need room)


def opened():
    _open[0] += 1


def closed():
    _open[0] = max(0, _open[0] - 1)


def take():
    """Hold the block again (no-op if held, or while a kept-open connection is open). True if held."""
    if _blk[0] is not None:
        return True
    if _open[0]:
        return False
    try:
        _blk[0] = bytearray(SIZE)
        stats['taken'] += 1
        return True
    except MemoryError:
        stats['missed'] += 1
        return False


def free():
    """Let the block go (just before a TLS connection is set up), and collect, so its hole is there to be had."""
    if _blk[0] is not None:
        _blk[0] = None
        stats['freed'] += 1
    gc.collect()


def held():
    return _blk[0] is not None
