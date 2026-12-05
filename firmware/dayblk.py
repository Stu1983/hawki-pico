"""Day blocks: hourly figures stored a day at a time (runs on CPython and MicroPython).

The hourly files (the boiler's hours, tado's whole-house hours) used to keep a full timestamp on every hour, and the
quiet hours (most of the night) as records of zeros. A day block keeps the day once, a 24-bit map of the hours that
have figures, and only those hours' figures, each a few bytes. The Pico's MicroPython can't compress (no deflate
writer), and this does better than deflate would on these files anyway (4 to 6 times smaller than before).

  file:  MAGIC (4 bytes, tells the page this format from the old one), then blocks
  block: <H day (UTC days since 2000-01-01)> <3 bytes: bit k set = hour k of the day has figures (k = 0..23)>
         then, for each set bit, `size` bytes of that hour's figures (what they mean is the file's own: boiler.py, tado.py)

Blocks are appended as figures come in, so a day can be in several blocks (an hour at a time); a later block's hour
wins over an earlier one's. compact() merges every block of a day into one, wherever it sits, the days in order: it
runs once a day, streaming (a header index, then a day's blocks at a time), so the Pico never needs the file in memory.
"""
import os, struct

D2000 = 946684800
H0 = D2000 // 3600  # (hours since 1970 at 2000-01-01: hour h is day (h - H0) // 24, hour (h - H0) % 24)


def day_of_hour(h):
    return (h - H0) // 24, (h - H0) % 24


def hour_of(day, k):
    return H0 + day * 24 + k


def pack(day, hours, size):
    """One block: hours {k: bytes of `size`} for hour k (0..23) of the day."""
    m = 0
    for k in hours:
        m |= 1 << k
    out = bytearray(struct.pack('<HBBB', day, m & 255, (m >> 8) & 255, m >> 16))
    for k in range(24):
        if m >> k & 1:
            b = hours[k]
            if len(b) != size:
                raise ValueError('hour figures are %d bytes, not %d' % (len(b), size))
            out.extend(b)
    return bytes(out)


def runs(path, rec, key, sub):
    """Stream an old record file (fixed-size records) as runs: (k, {sub(r): record}) for each run of records sharing
    key(r), the last record for a sub-key winning (bounded: a day's hours, or its rooms, however many repeats)."""
    rs = __import__('struct').calcsize(rec)
    cur, acc = None, {}
    with open(path, 'rb') as f:
        while True:
            b = f.read(rs * 64)
            if len(b) < rs:
                break
            for i in range(0, len(b) - rs + 1, rs):
                r = __import__('struct').unpack_from(rec, b, i)
                k = key(r)
                if k != cur and acc:
                    yield cur, acc
                    acc = {}
                cur = k
                acc[sub(r)] = r
    if acc:
        yield cur, acc


def whole(name, mlen, body_len):
    """Trim a block cut short at the end (the power went mid-write), so what's appended next is read rightly: the
    block headers are read and the bodies skipped (seek), so it's quick on the Pico. body_len(header) -> body bytes;
    the header is 5 bytes for day blocks (tado's room days use their own: see tado.room_day)."""
    try:
        n = os.stat(name)[6]
    except OSError:
        return
    if n < mlen:
        os.remove(name)  # (the power went while the mark at the start was written: start the file again)
        return
    hl = 5 if body_len is None else body_len[0]
    good = mlen
    with open(name, 'rb') as f:
        f.seek(mlen)
        while True:
            h = f.read(hl)
            if len(h) < hl:
                break
            k = body_len[1](h)
            if f.seek(k, 1) > n or good + hl + k > n:
                break
            good += hl + k
    if good < n and n >= mlen:
        with open(name, 'rb') as f, open(name + '.tmp', 'wb') as g:
            left = good
            while left > 0:
                b = f.read(min(1024, left))
                if not b:
                    break
                g.write(b)
                left -= len(b)
        os.rename(name + '.tmp', name)


def _blen(size):
    def f(h):
        m = h[2] | h[3] << 8 | h[4] << 16
        c = 0
        for k in range(24):
            c += m >> k & 1
        return c * size
    return (5, f)


def append(name, magic, size, by_hour):
    """by_hour {unix hour: bytes}: written as one block per day (in day order)."""
    days = {}
    for h, b in by_hour.items():
        d, k = day_of_hour(h)
        days.setdefault(d, {})[k] = b
    if not days:
        return
    whole(name, len(magic), _blen(size))
    try:
        n = os.stat(name)[6]
    except OSError:
        n = 0
    with open(name, 'ab') as f:
        if n == 0:
            f.write(magic)
        for d in sorted(days):
            f.write(pack(d, days[d], size))


def blocks(name, magic, size):
    """Yield (day, {k: bytes}) for each block, in file order (a block cut short at the end, a power cut: dropped)."""
    try:
        f = open(name, 'rb')
    except OSError:
        return
    with f:
        if f.read(len(magic)) != magic:
            return
        while True:
            h = f.read(5)
            if len(h) < 5:
                return
            day, a, b, c = struct.unpack('<HBBB', h)
            m = a | b << 8 | c << 16
            n = 0
            for k in range(24):
                n += m >> k & 1
            body = f.read(n * size)
            if len(body) < n * size:
                return
            hrs, i = {}, 0
            for k in range(24):
                if m >> k & 1:
                    hrs[k] = body[i:i + size]
                    i += size
            yield day, hrs


def read(name, magic, size, since_day=None):
    """{unix hour: bytes}, the last block's hour winning (since_day: only days from it on: memory on the Pico)."""
    out = {}
    for d, hrs in blocks(name, magic, size):
        if since_day is not None and d < since_day:
            continue
        for k, b in hrs.items():
            out[hour_of(d, k)] = b
    return out


def _index(name, magic, size):
    """Each whole block's (day, offset) in file order, as two arrays (6 bytes a block: the Pico never holds the figures),
    and where the whole blocks end (a block cut short after it: dropped). None: no file or not this format."""
    from array import array
    try:
        f = open(name, 'rb')
    except OSError:
        return None
    days, offs = array('H'), array('I')
    with f:
        if f.read(len(magic)) != magic:
            return None
        at = len(magic)
        while True:
            h = f.read(5)
            if len(h) < 5:
                break
            m = h[2] | h[3] << 8 | h[4] << 16
            n = 0
            for k in range(24):
                n += m >> k & 1
            body = f.read(n * size)
            if len(body) < n * size:
                break
            days.append(h[0] | h[1] << 8)
            offs.append(at)
            at += 5 + n * size
    return days, offs, at


async def _nap():
    try:
        import asyncio
    except ImportError:
        import uasyncio as asyncio
    await asyncio.sleep(0)


async def compact(name, magic, size, pause=None, every=16):
    """One block a day: every block of a day merged into one wherever it sits in the file (a later block's hours
    winning), the days in order, and a block cut short at the end dropped. A day's blocks were only merged when next to
    each other before v1.3.89, so figures written again later (a recount, an import, a day read again) stayed in the
    file as copies nobody reads: two thirds of the boiler's hours file. Streaming: a header index first (6 bytes a
    block), then each day's blocks read by seeking. It lets the rest of the Pico run every `every` blocks (pause:
    measured on the Pico, 916 blocks took 8.3 s, the watchdog's limit); whole blocks added to the file meanwhile are
    copied on after the merged days (a later block wins, so they still do). Returns the bytes saved (0 when nothing
    was rewritten, the flash spared, or only the days put in order)."""
    try:
        old = os.stat(name)[6]
    except OSError:
        return 0
    ix = _index(name, magic, size)
    if ix is None:
        return 0
    days, offs, end = ix
    n = len(days)
    ok = end == old
    for i in range(1, n):  # (already one block a day, in order, nothing cut short: left alone)
        if days[i] <= days[i - 1]:
            ok = False
            break
    if ok:
        return 0
    if pause is None:
        pause = _nap
    d0 = min(days) if n else 0
    order = sorted(range(n), key=lambda i: (days[i] - d0) * n + i)  # (by day, then file order: unique keys, as MicroPython's sort isn't stable; from the first day, so a small int)
    tmp = name + '.cmp'  # (not append's '.tmp': its repair of a cut block may run while this pauses)
    with open(name, 'rb') as f, open(tmp, 'wb') as g:
        g.write(magic)
        cur, acc, at = None, None, -1
        for x, i in enumerate(order):
            if x and x % every == 0:
                await pause()
            d = days[i]
            if d != cur:
                if cur is not None:
                    g.write(pack(cur, acc, size))
                cur, acc = d, {}
            if offs[i] != at:  # (a seek only when not already there: most of a tidy file reads straight through)
                f.seek(offs[i])
            h = f.read(5)
            m = h[2] | h[3] << 8 | h[4] << 16
            c = 0
            for k in range(24):
                c += m >> k & 1
            body = f.read(c * size)
            at = offs[i] + 5 + c * size
            j = 0
            for k in range(24):
                if m >> k & 1:
                    acc[k] = body[j:j + size]
                    j += size
        if cur is not None:
            g.write(pack(cur, acc, size))
        # (no pause from here to the rename: whole blocks added while it ran copied on after the merged days, then the
        # file replaced. Read from the file as it is now, by name: append's repair of a cut block replaces the file, and
        # its new blocks start where the whole ones ended; a cut block still at the end is left out, as before)
        now = _tail(name, magic, size, end, g)
    new = os.stat(tmp)[6]
    os.rename(tmp, name)
    return max(0, now - new)


def _tail(name, magic, size, end, g):
    # the whole blocks of the file as it is now from `end` on, written to g -> the file's size now
    with open(name, 'rb') as f:
        n = os.stat(name)[6]
        f.seek(end)
        while True:
            h = f.read(5)
            if len(h) < 5:
                break
            m = h[2] | h[3] << 8 | h[4] << 16
            c = 0
            for k in range(24):
                c += m >> k & 1
            body = f.read(c * size)
            if len(body) < c * size:
                break
            g.write(h)
            g.write(body)
    return n
