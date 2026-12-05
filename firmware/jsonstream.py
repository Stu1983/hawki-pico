"""Reading JSON as it arrives, keeping only what's asked for (runs on CPython and MicroPython).

A reply decoded whole is one big block (the reply joined, a copy of its body) and then thousands of small objects; on
the Pico that leaves memory in pieces too small for the next secure connection. load() reads straight from the
connection, builds only the values `keep` names and skips the rest as it goes by (from tado.py, v1.3.71: tado's day
reports and room list, and Open-Meteo's weather, use it).

keep: paths of keys from the top, e.g. (('daily', 'time'),): a value whose path starts with one is kept whole; one
on the way to one is looked inside; anything else is skipped. Arrays don't add to the path. None keeps everything.
drop: key names never kept, wherever they are (tado's every temperature in Fahrenheit too).
"""


def _wanted(path, keep):
    """2: keep this whole value; 1: look inside it; 0: skip it."""
    for k in keep:
        n = min(len(k), len(path))
        if path[:n] == k[:n]:
            return 2 if len(path) >= len(k) else 1
    return 0


class _Reader:
    def __init__(self, rd, first=b''):
        self.rd, self.b, self.i = rd, first, 0

    def ch(self, end_ok=False):
        if self.i >= len(self.b):
            self.b, self.i = self.rd(512), 0
            if not self.b:
                if end_ok:  # (after a number at the top level, the end is where it stops)
                    return -1
                raise ValueError('the reply ended early')
        c = self.b[self.i]
        self.i += 1
        return c  # (an int: bytes indexing)

    def nb(self, end_ok=False):  # the next character that isn't white space
        c = self.ch(end_ok)
        while c in (32, 9, 10, 13):
            c = self.ch(end_ok)
        return c


def _string(r, keep):
    out = bytearray() if keep else None
    while True:
        c = r.ch()
        if c == 34:  # "
            return out.decode() if keep else None
        if c == 92:  # backslash
            c = r.ch()
            if c == 117:  # \uXXXX
                h = int(bytes([r.ch(), r.ch(), r.ch(), r.ch()]), 16)
                if 0xD800 <= h < 0xDC00:  # (the first half of a pair: an emoji in a room's name, say)
                    if r.ch() == 92 and r.ch() == 117:
                        lo = int(bytes([r.ch(), r.ch(), r.ch(), r.ch()]), 16)
                        h = 0x10000 + ((h - 0xD800) << 10) + (lo - 0xDC00) if 0xDC00 <= lo < 0xE000 else 0xFFFD
                    else:
                        raise ValueError('bad JSON')
                elif 0xDC00 <= h < 0xE000:
                    h = 0xFFFD  # (a second half alone)
                if keep:
                    out.extend(chr(h).encode())
                continue
            c = {98: 8, 102: 12, 110: 10, 114: 13, 116: 9}.get(c, c)
        if keep:
            out.append(c)


def _value(r, c, path, mode, keep, drop):
    """The value starting with character c: built (mode 2), looked inside (1) or skipped (0); returns (value, the
    character after it if one had to be read to find its end, else None)."""
    if c == 34:
        return _string(r, mode), None
    if c == 123:  # {
        out = {} if mode else None
        c = r.nb()
        while c != 125:
            if c == 44:
                c = r.nb()
            k = _string(r, True)
            if r.nb() != 58:
                raise ValueError('bad JSON')
            m = 0 if k in drop else 2 if mode == 2 else _wanted(path + (k,), keep) if mode else 0
            v, c = _value(r, r.nb(), path + (k,), m, keep, drop)
            if c == -1:
                raise ValueError('the reply ended early')
            if m and out is not None:
                out[k] = v
            if c is None:
                c = r.nb()
        return out, None
    if c == 91:  # [
        out = [] if mode else None
        c = r.nb()
        while c != 93:
            if c == 44:
                c = r.nb()
            v, c = _value(r, c, path, mode, keep, drop)
            if c == -1:
                raise ValueError('the reply ended early')
            if mode:
                out.append(v)
            if c is None:
                c = r.nb()
        return out, None
    s = bytearray([c])  # a number, true, false or null: up to the next , } ] or space
    while True:
        c = r.ch(True)
        if c in (44, 125, 93, 32, 9, 10, 13, -1):
            break
        s.append(c)
    if c in (32, 9, 10, 13):
        c = r.nb(True)
    if not mode:
        return None, c
    t = s.decode()
    if t in ('true', 'false', 'null'):
        return {'true': True, 'false': False, 'null': None}[t], c
    return (float(t) if '.' in t or 'e' in t or 'E' in t else int(t)), c


def load(rd, first=b'', keep=None, drop=(), whole=False):
    """The JSON value read from rd (rd(n) -> bytes, b'' at the end; `first`: bytes already read), only what `keep`
    names (None: all of it). whole: read on to the end, and anything but white space after the value is an error (as
    json.loads)."""
    r = _Reader(rd, first)
    v, c = _value(r, r.nb(), (), 2 if keep is None else 1, keep or (), drop)
    if whole:
        if c is None:
            c = r.nb(True)
        if c != -1:
            raise ValueError('bad JSON: more after the value')
    return v
