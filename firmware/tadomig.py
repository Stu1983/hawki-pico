"""tado's one-time conversions (moved out of tado.py in v1.3.187): the files from before v1.3.59 and the room days
from before v1.3.88 to the formats used now. Loaded by tado.migrate only when an old file is there, and let go after."""
import asyncio, os, struct
import tado

async def migrate(d='.', pause=None):
    """The old files (before v1.3.59) to the new ones, once: streamed a day at a time, and checked the same way (the
    old file read again beside the new, block for block: never the history in memory); the old file goes only once
    every block checks out. Every 20 days it lets the rest of the Pico run (pause: v1.3.59 held it up long enough
    for the watchdog to restart it). Returns {old name: (records, old KB, new KB)}."""
    import dayblk
    if pause is None:
        async def pause():
            await asyncio.sleep(0)
    j = lambda n: d + '/' + n
    out = {}
    r = await _to_r2(d, pause)  # (first: the oldest room file below is joined to this one at its new size)
    if r:
        out[RFILE] = r
    try:
        n_old = os.stat(j(OLDH))[6]
    except OSError:
        n_old = None
    if n_old is not None:
        def want():
            for dd, rs in dayblk.runs(j(OLDH), HREC, lambda r: dayblk.day_of_hour(r[0])[0], lambda r: dayblk.day_of_hour(r[0])[1]):
                yield dd, dict((k, bytes([_m(r[1]), _m(r[2])])) for k, r in rs.items())
        tmp = j(HFILE) + '.mig'
        k = 0
        with open(tmp, 'wb') as g:
            g.write(HMAG)
            for dd, hrs in want():
                g.write(dayblk.pack(dd, hrs, HSIZE))
                k += 1
                if k % 20 == 0:
                    await pause()
        n, it = await _check(want(), dayblk.blocks(tmp, HMAG, HSIZE), lambda w: len(w[1]), pause)
        if n is None:
            os.remove(tmp)
            raise OSError('converting %s did not check out' % OLDH)
        _swap_in(tmp, j(HFILE), HMAG)
        os.remove(j(OLDH))
        out[OLDH] = (n, n_old // 1024, os.stat(j(HFILE))[6] // 1024)
    try:
        n_old = os.stat(j(OLDR))[6]
    except OSError:
        n_old = None
    if n_old is not None:
        tmp = j(RFILE) + '.mig'
        try:
            os.remove(tmp)
        except OSError:
            pass

        def rows():
            for dd, rs in dayblk.runs(j(OLDR), RREC, lambda r: r[0], lambda r: r[1]):
                yield dd, [(r[1], r[2] * 60, r[3] * 60, None if r[4] == NONE16 else r[4] / 100, None if r[5] == NONE16 else r[5] / 100) for r in rs.values()]
        k = 0
        with open(tmp, 'wb') as g:  # (written straight through: no tail check per block on the way)
            g.write(RMAG)
            for dd, rw in rows():
                g.write(room_block(dd, rw))
                k += 1
                if k % 20 == 0:
                    await pause()

        def want():
            for dd, rw in rows():
                yield [(dd, r[0], (r[1] + 30) // 60, (r[2] + 30) // 60, _q4(r[3]), _q4(r[4]), UNK16) for r in rw if 0 <= int(r[0]) < 65536]
        n, it = await _check(want(), _room_blocks(tmp), len, pause)
        if n is None:
            os.remove(tmp)
            raise OSError('converting %s did not check out' % OLDR)
        _swap_in(tmp, j(RFILE), RMAG)
        os.remove(j(OLDR))
        out[OLDR] = (n, n_old // 1024, os.stat(j(RFILE))[6] // 1024)
    return out


def q_below(day, d='.'):
    """{room: minutes below its target} for a day from its 15-minute file (tq_<day>.bin), or {} without one: each quarter
    hour the room was on and its temperature below its target, as parse() counts them."""
    try:
        f = open(d + '/tq_%d.bin' % day, 'rb')
    except OSError:
        return {}
    out = {}
    with f:
        h = f.read(10)
        if len(h) < 10 or h[:4] != QMAG:
            return {}
        body = f.read()
    i = 0
    while i + 3 <= len(body):
        rm, n = struct.unpack_from('<HB', body, i)
        i += 3
        temps = body[i:i + n]
        i += n
        if i >= len(body):
            break
        k = body[i]
        tg = [(body[i + 1 + 2 * x], body[i + 2 + 2 * x]) for x in range(k)]
        i += 1 + 2 * k
        if i >= len(body):
            break
        i += 1 + 2 * body[i]
        tgt, ti, m = 255, 0, 0
        for s in range(len(temps)):
            while ti < len(tg) and tg[ti][0] <= s:
                tgt = tg[ti][1]
                ti += 1
            if temps[s] != 255 and tgt != 255 and temps[s] < tgt:
                m += 15
        out[rm] = m
    return out


def _r1_blocks(name):
    # the room days as kept before v1.3.88 (HKR1): [(day, room, minutes asking, minutes LOW, temp code, target code)]
    k = struct.calcsize(RITEM1)
    try:
        f = open(name, 'rb')
    except OSError:
        return
    with f:
        if f.read(4) != RMAG1:
            return
        while True:
            h = f.read(3)
            if len(h) < 3:
                return
            day, n = struct.unpack('<HB', h)
            body = f.read(n * k)
            if len(body) < n * k:
                return
            yield [(day,) + struct.unpack_from(RITEM1, body, i * k) for i in range(n)]


async def _to_r2(d, pause):
    """The room days from before v1.3.88 (HKR1) to HKR2, once: each day's minutes below target from its 15-minute file
    where there is one (the last month), else unknown. Streamed block by block, then checked block by block against the
    old file before it goes. -> (rows, old KB, new KB) or None (nothing to do)."""
    j = lambda n: d + '/' + n
    try:
        with open(j(RFILE), 'rb') as f:
            if f.read(4) != RMAG1:
                return None
        n_old = os.stat(j(RFILE))[6]
    except OSError:
        return None
    tmp = j(RFILE) + '.mig'

    def want():
        for blk in _r1_blocks(j(RFILE)):
            qb = q_below(blk[0][0], d) if blk else {}
            yield [r + ((qb[r[1]] if r[1] in qb else UNK16),) for r in blk]
    k = 0
    with open(tmp, 'wb') as g:
        g.write(RMAG)
        for blk in want():
            b = bytearray(struct.pack('<HB', blk[0][0] if blk else 0, len(blk)))
            for r in blk:
                b.extend(struct.pack(RITEM, *r[1:]))
            g.write(b)
            k += 1
            if k % 20 == 0:
                await pause()
    n, it = await _check(want(), _room_blocks(tmp), len, pause)
    if n is None:
        os.remove(tmp)
        raise OSError('converting the room days did not check out')
    os.rename(tmp, j(RFILE))  # (the same file, converted: replaced whole, not joined as _swap_in joins a new file to an older one)
    return (n, n_old // 1024, os.stat(j(RFILE))[6] // 1024)


async def _check(want, got, count, pause):
    """Two block streams side by side: the number of records if they match exactly, else None."""
    n = k = 0
    for w in want:
        if next(got, None) != w:
            return None, got
        n += count(w)
        k += 1
        if k % 20 == 0:
            await pause()
    return (n, got) if next(got, None) is None else (None, got)


def _room_blocks(name):
    """Each room-day block raw: [(day, room, minutes asking, minutes LOW, temp code, target code)]."""
    k = struct.calcsize(RITEM)
    try:
        f = open(name, 'rb')
    except OSError:
        return
    with f:
        if f.read(4) != RMAG:
            return
        while True:
            h = f.read(3)
            if len(h) < 3:
                return
            day, n = struct.unpack('<HB', h)
            body = f.read(n * k)
            if len(body) < n * k:
                return
            yield [(day,) + struct.unpack_from(RITEM, body, i * k) for i in range(n)]


def _swap_in(tmp, new, mag):
    # (a new file already started: the converted part first, the new after it, so the new figures win. Only "no new
    # file yet" is let by: a copy failing part-way (the flash full) stops it all, the old file kept)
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


_borrow(tado)
