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
        i = self.i
        if i < len(self.b):  # (the usual case, straight from the piece in hand: no call to ch())
            c = self.b[i]
            if c > 32:
                self.i = i + 1
                return c
        c = self.ch(end_ok)
        while c in (32, 9, 10, 13):
            c = self.ch(end_ok)
        return c


_HEX = b'0123456789abcdefABCDEF'
_ESC = {34: 34, 92: 92, 47: 47, 98: 8, 102: 12, 110: 10, 114: 13, 116: 9}


def _hex4(r):
    b = bytes([r.ch(), r.ch(), r.ch(), r.ch()])
    for x in b:
        if x not in _HEX:
            raise ValueError('bad JSON: a \\u escape')
    return int(b, 16)


class _Str:
    """A JSON string's text as UTF-8 bytes, read as it's decoded (its opening quote already read): read(n) -> up to n
    bytes, b'' after its closing quote. As strict as json.loads (v1.3.72: the updater reads its manifest with this):
    only JSON's escapes, no control characters, no half of a surrogate pair alone, UTF-8 that is whole."""
    def __init__(self, r):
        self.r, self.done, self.left = r, False, b''
        self.more, self.lo, self.hi = 0, 0x80, 0xBF  # (UTF-8 continuation bytes still due, and the next one's range)

    def read(self, n):
        if self.done and not self.left:
            return b''
        out = bytearray(self.left)
        self.left = b''
        r = self.r
        while len(out) < n and not self.done:
            c = r.ch()
            if self.more:
                if not self.lo <= c <= self.hi:
                    raise ValueError('bad JSON: not UTF-8')
                self.more, self.lo, self.hi = self.more - 1, 0x80, 0xBF
            elif c >= 0x80:
                m = 1 if 0xC2 <= c < 0xE0 else 2 if 0xE0 <= c < 0xF0 else 3 if 0xF0 <= c < 0xF5 else -1
                if m < 0:
                    raise ValueError('bad JSON: not UTF-8')
                # (the second byte's own limits: no overlong forms, no surrogates, nothing past U+10FFFF)
                self.more = m
                self.lo, self.hi = {0xE0: (0xA0, 0xBF), 0xED: (0x80, 0x9F), 0xF0: (0x90, 0xBF), 0xF4: (0x80, 0x8F)}.get(c, (0x80, 0xBF))
            elif c == 34:  # "
                self.done = True
                break
            elif c < 32:
                raise ValueError('bad JSON: a control character in a string')
            elif c == 92:  # backslash
                c = r.ch()
                if c == 117:  # \uXXXX
                    h = _hex4(r)
                    if 0xD800 <= h < 0xDC00:  # (the first half of a pair: an emoji in a room's name, say)
                        if r.ch() != 92 or r.ch() != 117:
                            raise ValueError('bad JSON: half a surrogate pair')
                        h2 = _hex4(r)
                        if not 0xDC00 <= h2 < 0xE000:
                            raise ValueError('bad JSON: half a surrogate pair')
                        h = 0x10000 + ((h - 0xD800) << 10) + (h2 - 0xDC00)
                    elif 0xDC00 <= h < 0xE000:
                        raise ValueError('bad JSON: half a surrogate pair')
                    out.extend(chr(h).encode())
                    continue
                if c not in _ESC:
                    raise ValueError('bad JSON: an escape')
                c = _ESC[c]
            out.append(c)
        if len(out) > n:
            self.left = bytes(out[n:])
            out = out[:n]
        return bytes(out)


def _string(r, keep):
    # the usual string, whole in the piece in hand, plain ASCII with no escapes: found and checked in one go (v1.3.109:
    # a character at a time through _Str, a day report took 6.4 s to read on the Pico and the room list 3.7 s, the Pico
    # answering nobody meanwhile). Anything else (an escape, a control character, not ASCII, or running past the piece)
    # goes the careful way, exactly as before.
    b, i = r.b, r.i
    j = b.find(b'"', i)
    if j >= 0:
        if j == i:
            r.i = j + 1
            return '' if keep else None
        seg = b[i:j]
        if b'\\' not in seg and min(seg) >= 32 and max(seg) < 128:
            r.i = j + 1
            return seg.decode() if keep else None
    s = _Str(r)
    if not keep:
        while s.read(512):
            pass
        return None
    out = bytearray()
    while True:
        b = s.read(512)
        if not b:
            return out.decode()
        out.extend(b)


def _number(t):
    # JSON's number syntax exactly: -?(0|[1-9][0-9]*)(.[0-9]+)?([eE][+-]?[0-9]+)?
    i, n = 0, len(t)
    if i < n and t[i] == '-':
        i += 1
    if i < n and t[i] == '0':
        i += 1
    elif i < n and '1' <= t[i] <= '9':
        while i < n and '0' <= t[i] <= '9':
            i += 1
    else:
        return False
    if i < n and t[i] == '.':
        i += 1
        j = i
        while i < n and '0' <= t[i] <= '9':
            i += 1
        if i == j:
            return False
    if i < n and t[i] in 'eE':
        i += 1
        if i < n and t[i] in '+-':
            i += 1
        j = i
        while i < n and '0' <= t[i] <= '9':
            i += 1
        if i == j:
            return False
    return i == n


def _value(r, c, path, mode, keep, drop, hooks=None):
    """The value starting with character c: built (mode 2), looked inside (1) or skipped (0); returns (value, the
    character after it if one had to be read to find its end, else None). Anything json.loads would refuse is an error,
    skipped parts too."""
    if c == 34:
        if mode and hooks and path in hooks:  # (a string handed over as it's decoded, never built: hooks in load)
            st = _Str(r)
            v = hooks[path](st.read)
            while st.read(512):
                pass
            return v, None
        return _string(r, mode), None
    if c == 123:  # {
        out = {} if mode else None
        c = r.nb()
        if c == 125:
            return out, None
        while True:
            if c != 34:
                raise ValueError('bad JSON: a key')
            k = _string(r, True)
            if r.nb() != 58:
                raise ValueError('bad JSON')
            m = 0 if k in drop else 2 if mode == 2 else _wanted(path + (k,), keep) if mode else 0
            v, c = _value(r, r.nb(), path + (k,), m, keep, drop, hooks)
            if c == -1:
                raise ValueError('the reply ended early')
            if m and out is not None:
                out[k] = v
            if c is None:
                c = r.nb()
            if c == 125:
                return out, None
            if c != 44:
                raise ValueError('bad JSON: , or } expected')
            c = r.nb()
    if c == 91:  # [
        out = [] if mode else None
        c = r.nb()
        if c == 93:
            return out, None
        while True:
            v, c = _value(r, c, path, mode, keep, drop, hooks)
            if c == -1:
                raise ValueError('the reply ended early')
            if mode:
                out.append(v)
            if c is None:
                c = r.nb()
            if c == 93:
                return out, None
            if c != 44:
                raise ValueError('bad JSON: , or ] expected')
            c = r.nb()
    if c in (44, 58, 93, 125, -1):
        raise ValueError('bad JSON: a value expected')
    s = bytearray([c])  # a number, true, false or null: up to the next , } ] or space
    b, i, n = r.b, r.i, len(r.b)
    while i < n:  # (from the piece in hand, no call a character)
        c = b[i]
        if c == 44 or c == 125 or c == 93 or c == 32 or c == 9 or c == 10 or c == 13:
            break
        s.append(c)
        i += 1
    r.i = i
    while True:  # (the terminator, or on into the next piece)
        c = r.ch(True)
        if c in (44, 125, 93, 32, 9, 10, 13, -1):
            break
        s.append(c)
    if c in (32, 9, 10, 13):
        c = r.nb(True)
    t = s.decode()
    if t in ('true', 'false', 'null'):
        return ({'true': True, 'false': False, 'null': None}[t] if mode else None), c
    if not _number(t):
        raise ValueError('bad JSON: %s' % t[:20])
    if not mode:
        return None, c
    return (float(t) if '.' in t or 'e' in t or 'E' in t else int(t)), c


def load(rd, first=b'', keep=None, drop=(), whole=False, hooks=None):
    """The JSON value read from rd (rd(n) -> bytes, b'' at the end; `first`: bytes already read), only what `keep`
    names (None: all of it). whole: read on to the end, and anything but white space after the value is an error (as
    json.loads). hooks: {path: fn}: a string kept at that path is handed to fn as it's decoded (fn(read) -> what to keep
    in its place; read(n) gives its UTF-8 bytes, b'' at its end), never built whole (the update manifest's signed body:
    hashed and parsed as it goes, v1.3.74)."""
    r = _Reader(rd, first)
    v, c = _value(r, r.nb(), (), 2 if keep is None else 1, keep or (), drop, hooks)
    if whole:
        if c is None:
            c = r.nb(True)
        if c != -1:
            raise ValueError('bad JSON: more after the value')
    return v
