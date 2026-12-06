"""python3 tests/test_jsonstream.py - JSON read as it arrives (firmware/jsonstream.py), and weather.get_json reading
Open-Meteo's reply through it: the same values as json.loads, only what's asked for kept."""
import json, os, random, sys, types
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import jsonstream as J
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


def reader(raw, size):
    pos = [0]

    def rd(n):
        b = raw[pos[0]:pos[0] + min(n, size)]
        pos[0] += len(b)
        return b
    return rd


rnd = random.Random(11)


def val(d=0):
    k = rnd.random()
    if d > 3 or k < 0.3:
        return rnd.choice([0, -7, 3.25, -0.5, 1e2, 12345678, True, False, None, '', 'a "q" \\ / é \U0001f6cf', 'x' * 40])
    if k < 0.65:
        return [val(d + 1) for _ in range(rnd.randint(0, 5))]
    return {'k%d' % i: val(d + 1) for i in range(rnd.randint(0, 5))}


same = True
for n in range(300):
    v = val()
    raw = json.dumps(v, indent=rnd.choice([None, 1])).encode()
    for size in (1, 3, 512):
        if J.load(reader(raw, size)) != json.loads(raw):
            same = False
ok(same, 'keep everything: the same as json.loads, for 300 random documents read 1, 3 and 512 bytes at a time')
ok(J.load(reader(b'7', 1)) == 7 and J.load(reader(b' -2.5 ', 2)) == -2.5 and J.load(reader(b'null', 9)) is None, 'a number alone: its end is the reply\'s end')
for cut in (b'[1, 2', b'{"a": 1', b'{"a": [1', b'[1, '):
    try:
        J.load(reader(cut, 3))
        ok(False, 'cut short inside an array or object: an error (%r)' % cut)
    except ValueError:
        pass
ok(True, 'cut short inside an array or object: an error')
raw = json.dumps({'a': {'b': [1, 2], 'c': 3}, 'd': {'fahrenheit': 1, 'e': 2}, 'f': 'x'}).encode()
ok(J.load(reader(raw, 4), b'', (('a', 'b'), ('d',)), ('fahrenheit',)) == {'a': {'b': [1, 2]}, 'd': {'e': 2}}, 'only the paths asked for; a dropped key nowhere')
try:
    J.load(reader(raw[:20], 512))
    ok(False, 'a reply cut short: an error')
except ValueError:
    ok(True, 'a reply cut short: an error')

try:
    J.load(reader(b'{"a": 1} junk', 3), b'', None, (), True)
    ok(False, 'whole: junk after the value is an error')
except ValueError:
    ok(J.load(reader(b'{"a": 1}  \n', 3), b'', None, (), True) == {'a': 1} and J.load(reader(b'7 ', 3), b'', None, (), True) == 7, 'whole: junk after the value is an error, white space is fine')
# as strict as json.loads: every document it refuses is refused, skipped parts included (the updater relies on this)
bad = [b'{"a": "\\v"}', b'{"a": 1 "b": 2}', b'{"a": 1,}', b'[1,]', b'[,1]', b'{,"a": 1}', b'{"a" 1}', b'[1 2]',
       b'{"a": tru}', b'{"a": nul}', b'[01]', b'[1.]', b'[.5]', b'[+1]', b'[1e]', b'[-]', b'["\\udc00"]', b'["\\ud800\\u0041"]',
       b'["\\ud800"]', b'["a\x01"]', b'["\\u12g4"]', b'["\\u+123"]', b'["\xff"]', b'["\xc3"]', b'{"a": [1, 2}', b'[NaN]',
       b'{1: 2}', b'{"a": 1} 2', b'[1]]', b'["\xe0\x80\x80"]', b'["\xf0\x80\x80\x80"]', b'["\xf4\x90\x80\x80"]',
       b'["\xed\xa0\x80"]', b'["\xc0\xaf"]', b'["\xc1\xbf"]', b'["\xf5\x80\x80\x80"]']
refused = []
for b in bad:
    for keep in (None, (('zz',),)):  # (kept, and skipped)
        try:
            J.load(reader(b, 3), b'', keep, (), True)
            refused.append((b, keep))
        except ValueError:
            pass
ok(not refused, 'invalid JSON refused, kept or skipped (%d cases): %s' % (len(bad), refused[:3]))
same, extra = True, []
docs = [json.dumps(val()).encode() for _ in range(60)]
for d in docs:
    for i in range(len(d)):
        for x in (b'"', b',', b'\\', b'}', b']', b'0', b'.', b'e', b' ', b'\x01', b'\xff', b'\xe0', b'\xed', b'\xf4', b'\x80'):
            m = d[:i] + x + d[i + 1:]
            try:
                want = json.loads(m)
                if '\ud800' <= str(want) and any(0xD800 <= ord(ch) < 0xE000 for ch in json.dumps(want, ensure_ascii=False)):
                    continue
            except (ValueError, UnicodeDecodeError, RecursionError):
                want = ValueError
            try:
                got = J.load(reader(m, 7), b'', None, (), True)
            except ValueError:
                got = ValueError
            try:
                J.load(reader(m, 5), b'', (('zz',),), (), True)  # (everything skipped: refused all the same)
                skipped_ok = True
            except ValueError:
                skipped_ok = False
            if want is ValueError and (got is not ValueError or skipped_ok):
                extra.append(m)
            elif want is not ValueError and got is not ValueError and got != want:
                same = False
ok(not extra, 'single-byte mutations of 60 documents: nothing json.loads refuses is accepted (%s)' % extra[:3])
ok(same, '...and where both accept, the same value')
# UTF-8 in strings (skipped ones too): every 2-byte sequence, and every lead with every second byte for 3 and 4
diff = []
seqs = [bytes([a, b]) for a in range(0x80, 0x100) for b in range(0x100)]
seqs += [bytes([a, b, 0x80]) for a in range(0xE0, 0xF0) for b in range(0x100)]
seqs += [bytes([a, b, 0x80, 0x80]) for a in range(0xF0, 0xF8) for b in range(0x100)]
for q in seqs:
    try:
        q.decode()
        want = True
    except UnicodeDecodeError:
        want = False
    doc = b'{"z": "' + q + b'"}'
    if b'"' in q[1:] or b'\\' in q[1:]:
        continue
    try:
        J.load(reader(doc, 512), b'', (('zz',),), (), True)
        got = True
    except ValueError:
        got = False
    if got != want:
        diff.append(q)
ok(not diff, 'UTF-8 checked as strictly as Python decodes it, for %d byte sequences (%s)' % (len(seqs), diff[:3]))
# weather.get_json against a fake server
import weather as W
days = ['2026-%02d-%02d' % (m, d) for m in range(1, 13) for d in range(1, 29)]
body = json.dumps({'latitude': 1, 'longitude': 2, 'generationtime_ms': 0.3, 'daily_units': {'time': 'iso8601', 'temperature_2m_min': 'C'},
                   'daily': {'time': days, 'temperature_2m_min': [round(rnd.uniform(-5, 10), 1) for _ in days],
                             'temperature_2m_max': [round(rnd.uniform(5, 20), 1) for _ in days], 'wind_speed_10m_mean': [rnd.choice([None, 12.5, 30.1]) for _ in days]}}).encode()
clock = [1000.0]
W.time = types.SimpleNamespace(time=lambda: clock[0])


class Srv:
    reply = b''
    chunk = 7
    step = 0
    closed = 0

    def __init__(self, *a):
        self.pos = 0

    def settimeout(self, x):
        pass

    def connect(self, a):
        pass

    def sendall(self, b):
        pass

    def recv(self, n):
        clock[0] += Srv.step
        b = Srv.reply[self.pos:self.pos + min(n, Srv.chunk)]
        self.pos += len(b)
        return b

    def close(self):
        Srv.closed += 1


class Ctx:
    verify_mode = None

    def __init__(self, *a):
        pass

    def load_verify_locations(self, **k):
        pass

    def wrap_socket(self, s, server_hostname=None, do_handshake_on_connect=True):
        return s


W.socket = types.SimpleNamespace(getaddrinfo=lambda *a: [(0, 0, 0, '', ('1.2.3.4', 443))], socket=Srv, SOCK_STREAM=1)
W.ssl = types.SimpleNamespace(SSLContext=Ctx, PROTOCOL_TLS_CLIENT=0, CERT_REQUIRED=0)
import tempfile
os.chdir(tempfile.mkdtemp())
open('ca.pem', 'wb').write(b'x')
Srv.reply = b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n' + body
got = W.get_json('archive.example', '/v1/archive', 25, W.WKEEP)
ok(W.parse(got) == W.parse(body.decode()) and W.parse_w(got) == W.parse_w(body.decode()) and len(W.parse(got)) == len(days),
   'a year of weather read as it arrives: the same days as decoding it whole (%d)' % len(days))
ok(set(got) == {'daily'} and set(got['daily']) == {'time', 'temperature_2m_min', 'temperature_2m_max', 'wind_speed_10m_mean'}, '...and nothing else kept')
Srv.reply = b'HTTP/1.1 200 OK\r\nX-Pad: ' + b'p' * 5000 + b'\r\n\r\n' + body
ok(W.parse(W.get_json('archive.example', '/x', 25, W.WKEEP)) == W.parse(body.decode()), 'long headers: read (the cap counts them, no limit of their own)')
Srv.reply = b'HTTP/1.1 404 Not Found\r\n\r\n{"error": true}'
try:
    W.get_json('archive.example', '/x', 25, W.WKEEP)
    ok(False, 'an error status: raised')
except OSError as ex:
    ok('404' in str(ex), 'an error status: raised (%s)' % ex)
Srv.reply = b'HTTP/1.1 200 OK\r\n\r\n' + b'[' + b'1,' * 40000 + b'1]'
try:
    W.get_json('archive.example', '/x', 25)
    ok(False, 'a reply over the cap: raised')
except OSError as ex:
    ok('too big' in str(ex), 'a reply over 60 KB: given up (%s)' % ex)
Srv.reply, Srv.chunk, Srv.step = b'HTTP/1.1 200 OK\r\n\r\n' + body, 1, 3
clock[0] = 1000
try:
    W.get_json('archive.example', '/x', 25, W.WKEEP)
    ok(False, 'a trickling server: given up')
except OSError as ex:
    ok(clock[0] - 1000 <= 28 and 'took too long' in str(ex), 'a server trickling a byte at a time: given up at the deadline (%d s)' % (clock[0] - 1000))
# the fast paths (v1.3.109: plain strings, numbers and the next character straight from the piece in hand) against
# json.loads, the reply arriving in pieces of every size, so every string and number is also met split across pieces
import io
rndF = random.Random(11)


def _val(d=0):
    k = rndF.random()
    if d > 4 or k < 0.25:
        return rndF.choice([0, -1, 3.5, 1e10, -2.5e-3, 123456, True, False, None, '', 'abc', 'with "quote"', 'back\\slash', 'tab\tnew\nline',
                            '\u00e9 \u00fcn\u00ef', 'emoji \U0001F600', 'x' * rndF.randint(0, 700)])
    if k < 0.6:
        return dict((rndF.choice(['a', 'b', 'id', 'name', 'k \u00e9', 'q"k']) + str(rndF.randint(0, 3)), _val(d + 1)) for _ in range(rndF.randint(0, 5)))
    return [_val(d + 1) for _ in range(rndF.randint(0, 5))]


def _run(data, chunk, whole=True):
    f = io.BytesIO(data)
    try:
        return J.load(lambda n: f.read(min(n, chunk)), b'', None, (), whole)
    except ValueError as ex:
        return 'ERR'


bad = 0
for it in range(600):
    v = _val()
    data = json.dumps(v, ensure_ascii=rndF.random() < 0.5, separators=rndF.choice([(',', ':'), (', ', ': ')])).encode()
    for chunk in (1, 2, 5, 61, 512):
        if _run(data, chunk) != v:
            bad += 1
    if len(data) > 3:  # ...and broken: refused whatever the pieces, as json.loads refuses it
        k = rndF.randrange(len(data))
        brk = data[:k] + bytes([rndF.choice([0, 9, 34, 92, 44, 125, 93, 128, 255])]) + data[k + 1:]
        try:
            want = json.loads(brk.decode())
        except (ValueError, UnicodeDecodeError):
            want = 'ERR'
        got = set(repr(_run(brk, c)) for c in (1, 7, 512))
        if len(got) != 1 or (want == 'ERR') != (got == {repr('ERR')}):
            bad += 1
ok(bad == 0, '600 random documents in pieces of 1, 2, 5, 61 and 512 bytes read as json.loads reads them; broken ones refused alike (%d wrong)' % bad)

# v1.3.129: skipped parts make no garbage (keys checked, not built; numbers checked where they lie): still exactly as
# strict, kept or skipped, whole in a piece or across pieces
def outcome(raw, size, keep):
    try:
        return ('v', J.load(reader(raw, size), b'', keep, (), True))
    except ValueError:
        return ('bad',)


def pruned(v, keep, path=()):  # (what keep leaves of a decoded value: the reference)
    if isinstance(v, list):
        return [pruned(x, keep, path) for x in v]
    if not isinstance(v, dict):
        return v
    out = {}
    for k, x in v.items():
        m = J._wanted(path + (k,), keep)
        if m == 2:
            out[k] = x
        elif m == 1:
            out[k] = pruned(x, keep, path + (k,))
    return out


def blank(v):  # (looked inside but not kept: None for a scalar, as the parser gives)
    if isinstance(v, list):
        return [blank(x) for x in v]
    return {} if isinstance(v, dict) else None


def pruned1(v, keep, path=()):
    if isinstance(v, list):
        return [pruned1(x, keep, path) for x in v]
    if not isinstance(v, dict):
        return v
    out = {}
    for k, x in v.items():
        m = J._wanted(path + (k,), keep)
        if m == 2:
            out[k] = x
        elif m == 1:
            out[k] = pruned1(x, keep, path + (k,)) if isinstance(x, (dict, list)) else x
    return out


rnd = random.Random(29)
CH = b'0123456789-+.eE,:[]{}" tfnul\\\r\n\x00\xe9'
agree, n_bad, n_good, kept_same = True, 0, 0, True
for n in range(500):
    v = val()
    raw = bytearray(json.dumps(v, indent=rnd.choice([None, 1])).encode())
    if n % 4:
        for _ in range(rnd.randint(1, 2)):
            raw[rnd.randrange(len(raw))] = rnd.choice(CH)
    raw = bytes(raw)
    try:
        want = json.loads(raw.decode(), parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
        json.dumps(want, ensure_ascii=False).encode()  # (half a surrogate pair: json.loads lets it by, this never has)
        good = True
    except ValueError:
        good = False
    n_good, n_bad = n_good + good, n_bad + (not good)
    for size in (1, 2, 5, 512):
        a = outcome(raw, size, None)
        s = outcome(raw, size, (('none of it',),))
        k1 = outcome(raw, size, (('k1',), ('k0', 'k2')))
        if (a[0] == 'v') != good or (s[0] == 'v') != good or (k1[0] == 'v') != good or good and a[1] != want:
            agree = False
            print('   differs:', raw, size, good, a[0], s[0], k1[0])
        if good and isinstance(want, dict) and k1[1] != pruned(want, (('k1',), ('k0', 'k2'))):
            kept_same = False
ok(agree and n_bad > 100 and n_good > 100, '500 documents, most with a byte or two changed: refused exactly when json.loads refuses, read whole, skipped whole or partly kept, in pieces of 1, 2, 5 and 512 (%d good, %d bad)' % (n_good, n_bad))
ok(kept_same, 'and what is kept of the good ones is what keep names of json.loads\'s value')
for bad in (b'[01]', b'[1.]', b'[.5]', b'[-]', b'[1e]', b'[1e+]', b'[+1]', b'[tru]', b'[truee]', b'[nul]', b'[1x]', b'[--1]', b'[1.2.3]', b'{"a":01}', b'{"a":fals}', b'{"a" 1}', b'{a:1}', b'{"a":1,}'):
    for keep in (None, (('zz',),)):
        for size in (1, 512):
            if outcome(bad, size, keep) != ('bad',):
                ok(False, 'refused, kept or skipped: %r %r %d' % (bad, keep, size))
ok(True, 'bad numbers, bad words and bad keys: refused whether the part is kept or skipped')
ok(J.load(reader(b'[0, -0, 10, 1.5, -2e3, 1E-2, 12345678901234567890, true, false, null]', 4)) == [0, 0, 10, 1.5, -2000.0, 0.01, 12345678901234567890, True, False, None]
   and type(J.load(reader(b'[1e2]', 2))[0]) is float and type(J.load(reader(b'[100]', 2))[0]) is int, 'numbers and words across pieces: the same values and types')
got = []
doc = json.dumps({'a': {'b': 'hook me', 'c': 1}, 'x': {'b': 'not me'}}).encode()
r_ = J.load(reader(doc, 3), b'', None, (), True, {('a', 'b'): lambda read: got.append(read(100)) or 'H'})
ok(r_ == {'a': {'b': 'H', 'c': 1}, 'x': {'b': 'not me'}} and got == [b'hook me'], 'a hook below a part kept whole still finds its path')
W = J._wanted
ok(W(('a',), (('a', 'b'),)) == 1 and W(('a', 'b'), (('a', 'b'),)) == 2 and W(('a', 'b', 'c'), (('a', 'b'),)) == 2 and W(('a', 'x'), (('a', 'b'),)) == 0
   and W(('b',), (('a', 'b'), ('b',))) == 2 and W((), (('a',),)) == 1 and W(('a',), ()) == 0, '_wanted: on the way to (1), at or below (2), elsewhere (0)')
# one frame for a whole reply (see _value): no call per value, and what IS called per value stays small
deep = b'[' * 3000 + b'{"a":' * 3000 + b'1' + b'}' * 3000 + b']' * 3000
v_ = J.load(reader(deep, 512), b'', None, (), True)
d_ = 0
while isinstance(v_, (list, dict)):
    v_ = v_[0] if isinstance(v_, list) else v_['a']
    d_ += 1
s_ = J.load(reader(deep, 7), b'', (('zz',),), (), True)
s_n = 0
while isinstance(s_, list) and s_:
    s_ = s_[0]
    s_n += 1
ok(d_ == 6000 and v_ == 1 and s_n == 3000 and s_ == {},
   '6,000 levels deep, kept or skipped: read (no call inside a call for each level)')
import inspect
src_v = inspect.getsource(J._value)
ok('_value(' not in src_v.split('"""', 2)[2] and inspect.getsource(J.load).count('_value(') == 1, '_value never calls itself: one frame for the whole reply')
small = [(f.__name__, f.__code__.co_nlocals) for f in (J._string, J._number, J._wanted, J._Reader.ch, J._Reader.nb) if f.__code__.co_nlocals > 6]
ok(not small, 'what is called for every value has 6 names at most (MicroPython puts a bigger frame on the heap, every call: 1.9 s for 3,000 calls on the Pico): %s' % small)
# v1.3.133: steps(): load() a step at a time (a pause after each piece read), for callers with other tasks to keep going
rnd = random.Random(5)
same, pauses_ok = True, True
for n in range(200):
    v = val()
    raw = json.dumps(v, indent=rnd.choice([None, 1])).encode()
    for size in (1, 16, 512):
        for keep in (None, (('k1',), ('k0', 'k2'))):
            out = list(J.steps(reader(raw, size), b'', keep, (), True))
            same = same and out[-1] == (J.load(reader(raw, size), b'', keep, (), True),) and all(x is None for x in out[:-1])
            pieces = -(-len(raw) // size)
            pauses_ok = pauses_ok and len(out) - 1 <= pieces + 1 and (size < 512 or len(raw) < 1024 or len(out) - 1 >= pieces - 1)
ok(same, 'steps(): 200 documents, kept whole or in part, 1, 16 and 512 bytes at a time: None at each pause, then (the value load() gives,)')
ok(pauses_ok, 'steps(): a pause for a piece read at most, and one for (nearly) every 512-byte piece')
big = json.dumps({'a': [{'t': 'x' * 20, 'v': i * 1.5} for i in range(400)], 'b': list(range(500))}).encode()
out = list(J.steps(reader(big, 512), b'', (('b',),)))
ok(out[-1] == ({'b': list(range(500))},) and len(out) - 1 >= len(big) // 512 - 1, 'steps(): a %d-byte reply mostly skipped: %d pauses' % (len(big), len(out) - 1))
for bad in (b'{"a": [1, 2', b'[1, tru]', b'{"a" 1}'):
    try:
        list(J.steps(reader(bad, 3)))
        ok(False, 'steps(): refuses what load() refuses (%r)' % bad)
    except ValueError:
        pass
ok(True, 'steps(): refuses what load() refuses, from whichever step meets it')
try:
    list(J.steps(reader(b'[1] x', 2), b'', None, (), True))
    ok(False, 'steps(whole): junk after the value refused')
except ValueError:
    ok(list(J.steps(reader(b'[1] x', 2)))[-1] == ([1],), 'steps(): junk after the value refused only when the whole reply is asked for, as load()')
# v1.3.138: conv: a kept 24-character string under a named key offered where it lies; None, or split between two
# pieces: the string as usual
seen = []


def fn(b, i):
    seen.append(bytes(b[i:i + 24]))
    return None if b[i] == 78 or min(b[i:i + 24]) < 32 else ('T', bytes(b[i:i + 24]).decode())  # (one beginning with N: left as text; fn
    # itself refuses what no JSON string may hold, as tado.stamp does: every character checked)


S24, N24 = 'A' * 24, 'N' + 'b' * 23
doc = {'from': S24, 'to': N24, 'other': S24, 'from2': {'from': S24 + 'x', 'to': S24[:23], 'list': {'to': [S24, {'from': S24}]}}, 'skip': {'from': S24}, 'timestamp': 5, 'e': {'from': 'A' * 22 + '\\"'}}
raw = json.dumps(doc).encode()
want = {'from': ('T', S24), 'to': N24, 'other': S24, 'from2': {'from': S24 + 'x', 'to': S24[:23], 'list': {'to': [S24, {'from': ('T', S24)}]}}, 'timestamp': 5, 'e': {'from': 'A' * 22 + '\\"'}}
keep = (('from',), ('to',), ('other',), ('from2',), ('timestamp',), ('e',))
got = J.load(reader(raw, len(raw)), b'', keep, (), True, None, (('from', 'to'), fn))
ok(got == want and seen == [S24.encode(), N24.encode(), S24.encode()],
   'conv: only kept strings of exactly 24 characters that are the value of a named key are offered (not longer, shorter, in a list, with an escape, or skipped); None leaves the text')
ok(J.load(reader(raw, len(raw)), b'', keep, (), True) == dict((k, v) for k, v in doc.items() if k != 'skip') == J.load(reader(raw, len(raw)), b'', keep, (), True, None, None), 'conv: none given: every string as it is')
same, n_conv, n_text = True, 0, 0
for size in (1, 2, 3, 5, 7, 11, 24, 25, 26, 31, 64, 512):
    for off in range(0, 30):
        raw2 = b' ' * off + json.dumps({'a': [{'from': S24, 'to': S24}] * 4}).encode()
        got = J.load(reader(raw2, size), b'', None, (), True, None, (('from', 'to'), fn))
        flat = [v for d in got['a'] for v in d.values()]
        same = same and all(v == ('T', S24) or v == S24 for v in flat) and len(flat) == 8
        n_conv += sum(v == ('T', S24) for v in flat)
        n_text += sum(v == S24 for v in flat)
        st = list(J.steps(reader(raw2, size), b'', None, (), True, None, (('from', 'to'), fn)))[-1][0]
        same = same and st == got
ok(same and n_conv > 400 and n_text > 500, 'conv: the reply in pieces of any size: a string whole in the piece in hand is offered (%d), one split between two is read as text (%d), nothing lost; steps() the same' % (n_conv, n_text))
for bad in (b'{"from": "' + S24.encode() + b'" 1}', b'{"from": "' + S24.encode() + b'"', b'{"from": "' + S24.encode()[:20] + b'\n234"}'):
    try:
        J.load(reader(bad, len(bad)), b'', None, (), True, None, (('from',), fn))
        ok(False, 'conv: bad JSON around a converted string refused (%r)' % bad[-8:])
    except ValueError:
        ok(True, 'conv: bad JSON around a converted string refused as ever (%r)' % bad[-8:])
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
