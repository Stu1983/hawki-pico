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
    j, n = 0, len(keep)
    while j < n:  # (compared in place, with few names: see _value on what a call costs)
        k = keep[j]
        j += 1
        i = 0
        while i < len(k) and i < len(path) and path[i] == k[i]:
            i += 1
        if i == len(k):
            return 2
        if i == len(path):
            return 1
    return 0


class _Reader:
    def __init__(self, rd, first=b''):
        self.rd, self.b, self.i = rd, first, 0
        self.m = memoryview(first)  # (the piece in hand, to look at a part of it without copying it: _string)
        self.e = None  # (the character after the value just read, if one had to be read to find its end: _value)
        self.f = False  # (another piece has been read since _value last paused: it pauses at the next value)
        self.v = None  # (_value's result: it is a generator, so it leaves it here)

    def ch(self, end_ok=False):
        if self.i >= len(self.b):
            self.b, self.i = self.rd(512), 0
            self.m = memoryview(self.b)
            self.f = True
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
    # goes the careful way, exactly as before. Looked at where it lies (r.m), not copied; and few names here, so that
    # MicroPython keeps this call's frame on the stack (see _value).
    i = r.i
    j = r.b.find(b'"', i)
    if j == i:
        r.i = j + 1
        return '' if keep else None
    if j > 0 and r.b.find(b'\\', i, j) < 0:
        seg = r.m[i:j]
        if min(seg) >= 32 and max(seg) < 128:
            r.i = j + 1
            return str(seg, 'utf-8') if keep else None
    return _string_slow(r, keep)


def _string_slow(r, keep):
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


_LIT = {b'true': True, b'false': False, b'null': None}


def _number(t, i, n):
    # JSON's number syntax exactly: -?(0|[1-9][0-9]*)(.[0-9]+)?([eE][+-]?[0-9]+)?  (t[i:n], bytes: read where it lies)
    if i < n and t[i] == 45:
        i += 1
    if i < n and t[i] == 48:
        i += 1
    elif i < n and 49 <= t[i] <= 57:
        while i < n and 48 <= t[i] <= 57:
            i += 1
    else:
        return False
    if i < n and t[i] == 46:
        i += 1
        j = i
        while i < n and 48 <= t[i] <= 57:
            i += 1
        if i == j:
            return False
    if i < n and (t[i] == 101 or t[i] == 69):
        i += 1
        if i < n and (t[i] == 43 or t[i] == 45):
            i += 1
        j = i
        while i < n and 48 <= t[i] <= 57:
            i += 1
        if i == j:
            return False
    return i == n


def _value(r, c, path, mode, keep, drop, hooks=None, conv=None):
    """The value starting with character c: built (mode 2), looked inside (1) or skipped (0); leaves the value in r.v,
    and in r.e the character after it if one had to be read to find its end, else None. Anything json.loads would
    refuse is an error, skipped parts too.

    A generator: it pauses (yields None) at the next value after each piece read from rd, so a caller with other
    tasks to keep going (steps(): tado's day reports, 22 KB each) can give them their turn about every 512 bytes;
    load() just runs it to the end.

    ONE loop with its own stacks for the objects and arrays that are open, not a call for each value inside. Measured
    on the Pico (2026-12-06): MicroPython keeps a call's frame on the heap, not the stack, when the function has more
    than about 11 names and working values (3,000 calls: 1.9 s, against 21 ms for a small one), and that memory counts
    towards the collect-every-8-KB rule. A call per value and one per string made a 22 KB day report set off a
    collection for every 512 bytes read: 4.5 s with every page waiting, of which 3 s collecting. This way the whole
    reply is read in one frame; what is called for each value (_string, _number, _wanted, the reader) is small."""
    cs, ts, ps, ms, ks = [], [], [], [], []  # open objects/arrays: what is built, { or [, and its own path, mode, key
    k, key = None, False
    while True:
        if r.f:
            r.f = False
            yield
        if key:  # an object's next key (c: its opening quote), then the value's first character
            key = False
            if c != 34:
                raise ValueError('bad JSON: a key')
            mode, path = ms[-1], ps[-1]
            if mode:
                k = _string(r, True)
                if r.nb() != 58:
                    raise ValueError('bad JSON')
                if mode == 1 or hooks:  # (the path built only where it is looked at: finding what to keep, or a hook)
                    path = path + (k,)
                mode = 0 if k in drop else 2 if mode == 2 else _wanted(path, keep)
            else:  # (a skipped object's keys are checked, not built)
                _string(r, False)
                if r.nb() != 58:
                    raise ValueError('bad JSON')
            c = r.nb()
        if c == 123 or c == 91:  # { or [
            v = ({} if c == 123 else []) if mode else None
            e = r.nb()
            if e != (125 if c == 123 else 93):  # (not empty: open, and on to its first key or value)
                cs.append(v)
                ts.append(c)
                ps.append(path)
                ms.append(mode)
                ks.append(k)
                key = c == 123
                c = e
                continue
            e = None
        elif c == 34:
            if mode and hooks and path in hooks:  # (a string handed over as it's decoded, never built: hooks in load)
                st = _Str(r)
                v = hooks[path](st.read)
                while st.read(512):
                    pass
            else:
                v = None
                if conv is not None and mode and ts and ts[-1] == 123 and k in conv[0]:
                    i = r.i  # (a time, say: read as a number where it lies, if it is whole in the piece in hand)
                    if r.b.find(b'"', i, i + 25) == i + 24:
                        v = conv[1](r.b, i)
                        if v is not None:
                            r.i = i + 25
                if v is None:
                    v = _string(r, mode)
            e = None
        else:
            if c in (44, 58, 93, 125, -1):
                raise ValueError('bad JSON: a value expected')
            # a number, true, false or null: up to the next , } ] or space
            b, i, n = r.b, r.i, len(r.b)
            a = i - 1  # (where c itself lies, in the piece in hand)
            while i < n:
                e = b[i]
                if e == 44 or e == 125 or e == 93 or e == 32 or e == 9 or e == 10 or e == 13:
                    break
                i += 1
            if i < n and a >= 0 and b[a] == c:  # (the usual case, whole in the piece in hand: checked where it lies)
                s, z = b, i
                r.i = i + 1
            else:  # (running on into the next piece: gathered)
                s = bytearray(1)
                s[0] = c
                s.extend(b[r.i:i])
                r.i = i
                while True:
                    e = r.ch(True)
                    if e in (44, 125, 93, 32, 9, 10, 13, -1):
                        break
                    s.append(e)
                a, z = 0, len(s)
            if e in (32, 9, 10, 13):
                e = r.nb(True)
            c = s[a]
            v = b = None
            if (c == 116 or c == 102 or c == 110) and bytes(s[a:z]) in _LIT:
                if mode:
                    v = _LIT[bytes(s[a:z])]
            elif not _number(s, a, z):
                raise ValueError('bad JSON: %s' % bytes(s[a:z]).decode()[:20])
            elif mode:
                v = bytes(s[a:z]).decode()
                v = float(v) if '.' in v or 'e' in v or 'E' in v else int(v)
            s = None
        while True:  # the value v is whole (e: the character after it, if one was read): into what it is in, and on
            if not cs:
                r.e = e
                r.v = v
                return
            if e == -1:
                raise ValueError('the reply ended early')
            if ts[-1] == 123:
                if mode and cs[-1] is not None:
                    cs[-1][k] = v
                if e is None:
                    e = r.nb()
                if e == 44:
                    key = True
                elif e != 125:
                    raise ValueError('bad JSON: , or } expected')
            else:
                if mode:
                    cs[-1].append(v)
                if e is None:
                    e = r.nb()
                if e != 44 and e != 93:
                    raise ValueError('bad JSON: , or ] expected')
            if e == 44:
                c = r.nb()
                break
            v = cs.pop()  # (closed: itself a whole value now, where it was begun)
            path = ps.pop()
            mode = ms.pop()
            k = ks.pop()
            ts.pop()
            e = None


def load(rd, first=b'', keep=None, drop=(), whole=False, hooks=None, conv=None):
    """The JSON value read from rd (rd(n) -> bytes, b'' at the end; `first`: bytes already read), only what `keep`
    names (None: all of it). whole: read on to the end, and anything but white space after the value is an error (as
    json.loads). hooks: {path: fn}: a string kept at that path is handed to fn as it's decoded (fn(read) -> what to keep
    in its place; read(n) gives its UTF-8 bytes, b'' at its end), never built whole (the update manifest's signed body:
    hashed and parsed as it goes, v1.3.74). conv: (key names, fn): a kept string of exactly 24 characters that is the
    value of one of those keys is offered to fn(piece, i) where it lies (piece[i:i + 24], bytes, the closing quote
    after it), and what fn gives is kept in its place; None from fn, or a string split between two pieces: the string
    as usual (fn must give None for anything a JSON string may not hold as it stands: a control character, a backslash) (tado's times, kept as numbers: 225 texts a day report never built, v1.3.138)."""
    r = _Reader(rd, first)
    for _ in _value(r, r.nb(), (), 2 if keep is None else 1, keep or (), drop, hooks, conv):
        pass
    return _end(r, whole)


def steps(rd, first=b'', keep=None, drop=(), whole=False, hooks=None, conv=None):
    """load() a step at a time: a generator that yields None after each piece read from rd (the place to let other
    tasks run: `await asyncio.sleep(0)`), and last of all a one-item tuple holding the value. Errors as load()."""
    r = _Reader(rd, first)
    for _ in _value(r, r.nb(), (), 2 if keep is None else 1, keep or (), drop, hooks, conv):
        yield None
    yield (_end(r, whole),)


def _end(r, whole):
    c = r.e
    if whole:
        if c is None:
            c = r.nb(True)
        if c != -1:
            raise ValueError('bad JSON: more after the value')
    v, r.v = r.v, None
    return v
