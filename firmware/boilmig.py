"""The boiler's one-time conversion (moved out of boiler.py in v1.3.187): the files from before v1.3.59 (a full
record an hour) to day blocks. Loaded by boiler.migrate only when an old file is there, and let go after."""
import os
import boiler
import dayblk

async def migrate(pause=None):
    """The old files (a full record an hour) to day blocks, once. Streamed a day's run of hours at a time, and checked
    the same way: the old file read again beside the new one, block for block, so the Pico never holds the history in
    memory; the old file goes only once every block checks out. Every 20 days it lets the rest of the Pico run
    (pause): on v1.3.59 a year of history held it up long enough for the watchdog to restart it. Returns
    {name: (hours, old KB, new KB)}."""
    pause = pause or _nap
    out = {}
    for old, new, rec, mag, size, enc in ((OLD, FILE, REC, MAG, SIZE, lambda r: bytes([_q(r[1]), _q(r[2]), min(255, r[3]), min(100, r[4])])),
                                          (OLDH, HFILE, HREC, EMAG, HSIZE, lambda r: bytes([_q(r[1])]))):
        try:
            n_old = os.stat(old)[6]
        except OSError:
            continue
        key = lambda r: dayblk.day_of_hour(r[0])[0]

        def want():  # (the blocks the old file makes, in order: once to write, once to check)
            for d, rs in dayblk.runs(old, rec, key, lambda r: dayblk.day_of_hour(r[0])[1]):
                yield d, dict((k, enc(r)) for k, r in rs.items())
        tmp = new + '.mig'
        k = 0
        with open(tmp, 'wb') as g:
            g.write(mag)
            for d, hrs in want():
                g.write(dayblk.pack(d, hrs, size))
                k += 1
                if k % 20 == 0:
                    await pause()
        n, ok, it = 0, True, dayblk.blocks(tmp, mag, size)
        for w in want():
            got = next(it, None)
            if got != w:
                ok = False
                break
            n += len(w[1])
            k += 1
            if k % 20 == 0:
                await pause()
        if not ok or next(it, None) is not None:
            os.remove(tmp)
            raise OSError('converting %s did not check out' % old)
        _swap_in(tmp, new, mag)
        os.remove(old)
        out[old] = (n, n_old // 1024, os.stat(new)[6] // 1024)
    return out


def _swap_in(tmp, new, mag):
    # (a new file already started: the converted part first, the new one's blocks after it, winning. Only "no new
    # file yet" is let by: a copy that fails part-way (the flash full) stops it all, the old file kept)
    try:
        os.stat(new)
    except OSError:
        os.rename(tmp, new)
        return
    with open(tmp, 'ab') as g, open(new, 'rb') as f:
        f.read(len(mag))
        while True:
            b = f.read(1024)
            if not b:
                break
            g.write(b)
    os.rename(tmp, new)


# the rest of the names these use (constants, the shared helpers): the module's own, borrowed once at import
def _borrow(m):
    g = globals()
    for k in dir(m):
        if k not in g:
            g[k] = getattr(m, k)


_borrow(boiler)
