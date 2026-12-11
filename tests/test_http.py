"""python3 tests/test_http.py - the request handler copes with odd requests (firmware/app.py handle).

Drives the real handle() with stand-in streams: a big Cookie header (other sites on the same host name, via
Tailscale) no longer kills the request; more than 100 headers is a 431, never headers read as the body; a POST
whose body isn't a JSON object is a 400, not a dropped connection.
"""
import ast, asyncio, json, os, types

src = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'core.py')).read()
tree = ast.parse(src)
tree.body = [n for n in tree.body if not (isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') == 'serve1')]  # (core.py's own binding of it)
tree.body += [n for n in ast.parse(open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'webreq.py')).read()).body if getattr(n, 'name', '') == 'serve1']  # (handle()'s one request: webreq.py since v1.3.107)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


ms = [0]
T = types.SimpleNamespace(ticks_ms=lambda: ms[0], ticks_add=lambda a, b: a + b, ticks_diff=lambda a, b: a - b, time=lambda: 1795400000)
names = ('takes_gzip', 'handle', 'serve1', '_conn', 'KA_IDLE_MS', 'KA_MOST', 'KA_REQS', 'SEND_CHUNK', '_rd', 'CACHE_V', '_stamps', 'send', 'drained', 'parse_q', 'jb', 'BadRequest', '_Req', '_Resp', 'LOADS', 'ICON_PATHS', 'WEB_MANIFEST', 'MUTATING', 'read_body_to')
saved = []
g = {**__import__('_phstub').STUB, 'time': T, 'asyncio': asyncio, 'json': json, 'os': os, 'gc': __import__('gc'), 'conns': [0], 'req_s': [None], 'on_ap': lambda p: False,
     'net_proof': lambda: None, 'page_s': [None], 'mono_s': lambda: 0, 'cfg': {'tanks': {}, 'pin': 'x'}, 'TOKEN': 'tok',
     'authed': lambda a: a == 'good', 'save_cfg': lambda c: saved.append(dict(c)), 'print': lambda *a: None,
     'unset': types.SimpleNamespace(clear=lambda m: None), 'last_saved': {}, 'poke_st': {}, 'poke_info': {}, 'clock_st': {}, 'clock_info': {}, 'radio_busy': [False],
     'moff_info': {}, 'moff_want': set(), 'moff_try': {}, 'moff_seen': {}}
exec(compile(ast.Module([n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name in names
                         or isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in names for t in n.targets)], []), 'app.py', 'exec'), g)


def req(raw):
    w = g['_Resp']()
    try:
        asyncio.run(g['handle'](g['_Req'](raw), w))
    except Exception as ex:
        return 'raised %r' % ex
    return w.head.split(b'\r\n')[0].decode() or 'no answer'


ok(req(b'GET /nope HTTP/1.0\r\n\r\n').startswith('HTTP/1.0 404'), 'an ordinary request is answered')
r = req(b'GET /nope HTTP/1.0\r\nCookie: ' + b'a=1; ' * 1000 + b'\r\nHost: pico\r\n\r\n')
ok(r.startswith('HTTP/1.0 404'), 'a 5 KB Cookie header: the request is still answered (%s)' % r)
r = req(b'GET /nope HTTP/1.0\r\n' + b''.join(b'X-%d: 1\r\n' % i for i in range(60)) + b'\r\n')
ok(r.startswith('HTTP/1.0 404'), '60 headers: answered (%s)' % r)
r = req(b'GET /nope HTTP/1.0\r\n' + b''.join(b'X-%d: 1\r\n' % i for i in range(150)) + b'\r\n')
ok(r.startswith('HTTP/1.0 431'), '150 headers: 431, never headers read as the body (%s)' % r)
r = req(b'POST /api/maint HTTP/1.0\r\nX-Auth: good\r\nContent-Length:' + b' ' * 2100 + b'11\r\n\r\n{"on":true}')
ok(not r.startswith('HTTP/1.0 200'), 'an over-long Content-Length is refused, never dropped (the body would be lost) (%s)' % r)
r = req(b'GET /nope HTTP/1.0\r\n' + b''.join(b'X%d: ' % i + b'a' * 2095 + b'\r\n' for i in range(9)) + b'\r\n')
ok(not r.startswith('HTTP/1.0 404'), '9 over-long headers (19 KB): refused, the 16 KB cap counts everything (%s)' % r)
for body in (b'[]', b'not json', b'null'):
    r = req(b'POST /api/maint HTTP/1.0\r\nX-Auth: good\r\nContent-Length: %d\r\n\r\n' % len(body) + body)
    ok(r.startswith('HTTP/1.0 400'), 'POST /api/maint with %r: a 400, not a dropped connection (%s)' % (body, r))
body = b'{"on": true}'
r = req(b'POST /api/maint HTTP/1.0\r\nX-Auth: good\r\nContent-Length: %d\r\n\r\n' % len(body) + body)
ok(r.startswith('HTTP/1.0 200') and saved and saved[-1].get('maint') is True, 'a good body still works (%s)' % r)
# a typical year's oil (where the forecast starts): saved as a whole number, cleared by null, checked
g['num'] = lambda v, lo, hi: (float(v) if lo <= float(v) <= hi else (_ for _ in ()).throw(ValueError('out of range')))
for body, want, code in ((b'{"litres": 2100}', 2100, '200'), (b'{"litres": "1850.6"}', 1850, '200'), (b'{"litres": 5}', 1850, '400'),
                         (b'{"litres": "lots"}', 1850, '400'), (b'{"litres": null}', None, '200')):
    r = req(b'POST /api/year HTTP/1.0\r\nX-Auth: good\r\nContent-Length: %d\r\n\r\n' % len(body) + body)
    ok(r.startswith('HTTP/1.0 ' + code) and g['cfg'].get('year_l') == want, 'POST /api/year %r: %s, kept %r' % (body, r, g['cfg'].get('year_l')))
r = req(b'POST /api/year HTTP/1.0\r\nX-Auth: bad\r\nContent-Length: 16\r\n\r\n{"litres": 2100}')
ok(r.startswith('HTTP/1.0 401') and 'year_l' not in g['cfg'], 'the typical year needs the PIN (%s)' % r)
# deleting one of two linked tanks: the other is no longer linked, and the deleted one's alert state goes
A, B = 'c0:04:56:c4:0c:71', 'c6:76:1b:dc:39:1c'
g['cfg'].update(tanks={A: {'group': 'g1'}, B: {'group': 'g1'}}, alerted={A: {'reorder': 1}, B: {}})
body = json.dumps({'mac': A}).encode()
r = req(b'POST /api/tank/delete HTTP/1.0\r\nX-Auth: good\r\nContent-Length: %d\r\n\r\n' % len(body) + body)
ok(r.startswith('HTTP/1.0 200') and A not in g['cfg']['tanks'] and 'group' not in g['cfg']['tanks'][B] and A not in g['cfg']['alerted'],
   'delete one of two linked tanks: the other is unlinked, its alerts forgotten (%s, %r)' % (r, g['cfg']['tanks']))
# ---- connections kept open for the browser's next request (v1.3.102) ----
class KW:  # a browser's side of a connection: what was sent, and whether it was closed
    def __init__(self):
        self.out, self.closed = b'', False

    def get_extra_info(self, k):
        return ('192.168.1.50', 5000)

    def write(self, b):
        self.out += bytes(b)

    async def drain(self):
        pass

    def close(self):
        self.closed = True

    async def wait_closed(self):
        pass


class KR:  # requests handed over one read at a time; then the end (b''), or nothing more ever (hang)
    def __init__(self, parts, hang=False):
        self.parts, self.hang = list(parts), hang

    async def read(self, n):
        if self.parts:
            return self.parts.pop(0)
        if self.hang:
            await asyncio.sleep(3600)
        return b''

    async def readexactly(self, n):
        b = b''
        while len(b) < n and self.parts:
            b += self.parts.pop(0)
        return b


def conn(parts, hang=False, before=0):
    w = KW()
    g['conns'][0] = before
    asyncio.run(g['handle'](KR(parts, hang), w))
    heads = [x for x in w.out.split(b'HTTP/1.')[1:]]
    return w, [(b'HTTP/1.' + x).split(b'\r\n\r\n')[0].decode() for x in heads]


g['captive_to'] = lambda *a: None  # (not the setup network)
G1 = b'GET /nope HTTP/1.1\r\nHost: pico\r\n\r\n'
w, hs = conn([G1, G1, G1])
ok(len(hs) == 3 and all(h.startswith('HTTP/1.1 404') and 'Connection: keep-alive' in h and 'Content-Length:' in h for h in hs) and w.closed and g['conns'][0] == 0,
   'three requests down one connection: each answered, the connection kept between them, closed when the browser ends it')
w, hs = conn([b'GET /nope HTTP/1.0\r\n\r\n', G1])
ok(len(hs) == 1 and hs[0].startswith('HTTP/1.0 404') and 'Connection: close' in hs[0] and w.closed, 'an HTTP/1.0 request: answered and closed, as before')
w, hs = conn([b'GET /nope HTTP/1.1\r\nConnection: close\r\n\r\n', G1])
ok(len(hs) == 1 and 'Connection: close' in hs[0], 'a browser asking to close: closed')
body = b'{"on": true}'
w, hs = conn([b'POST /api/maint HTTP/1.1\r\nX-Auth: good\r\nContent-Length: %d\r\n\r\n' % len(body) + body, G1])
ok(len(hs) == 1 and hs[0].startswith('HTTP/1.0 200') and 'Connection: close' in hs[0], 'a POST: answered and closed (only plain GETs are kept)')
w, hs = conn([G1 + G1])
ok(len(hs) == 1 and 'Connection: close' in hs[0], 'two requests sent at once (no browser does): the first answered, then closed (never one read as the other)')
w, hs = conn([G1, G1], before=g['KA_MOST'])
ok(len(hs) == 1 and 'Connection: close' in hs[0] and g['conns'][0] == g['KA_MOST'], 'many connections open already: answered but not kept (the rest stay free for others)')
w, hs = conn([b'GET /nope HTTP/1.1\r\nConnection: close\r\nConnection: keep-alive\r\n\r\n', G1])
ok(len(hs) == 1 and 'Connection: close' in hs[0], 'close then keep-alive in two headers: closed (Codex)')
w, hs = conn([b'GET /nope HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n', b'1;x=" /nope HTTP/1.1"\r\nX\r\n0\r\n\r\n'])
ok(len(hs) == 1 and 'Connection: close' in hs[0], "a request with a chunked body: answered and closed, its body never read as a request (Codex)")
w, hs = conn([b'GET /nope HTTP/1.1\r\nTransfer-Encoding:' + b' ' * 2100 + b'chunked\r\n\r\n', b'1;x=" /nope HTTP/1.1"\r\nX\r\n0\r\n\r\n'])
ok(len(hs) == 1 and 'Connection: close' in hs[0], 'an over-long header was dropped (it could have said the body is chunked): answered and closed (Codex)')
# v1.3.130: the request's lines taken by position (no coroutine and no copy of the rest for each), headers nobody
# reads passed over: the same answers however the request arrives
def chop(b, n):
    return [b[i:i + n] for i in range(0, len(b), n)]


BRH = (b'Host: 192.168.1.225\r\nAccept: */*\r\nUser-Agent: Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) '
       b'Version/18.1 Mobile/15E148 Safari/604.1\r\nReferer: http://192.168.1.225/\r\nAccept-Encoding: gzip, deflate\r\nAccept-Language: en-GB,en;q=0.9\r\n')
cases = (
    ('a browser\'s request: answered and kept', b'GET /nope HTTP/1.1\r\n' + BRH + b'\r\n', lambda hs, w: len(hs) == 1 and hs[0].startswith('HTTP/1.1 404') and 'keep-alive' in hs[0]),
    ('Connection: close in capitals, among the others', b'GET /nope HTTP/1.1\r\n' + BRH + b'CONNECTION: Close\r\n\r\n', lambda hs, w: len(hs) == 1 and 'Connection: close' in hs[0]),
    ('a length written oddly (a space before the colon)', b'GET /nope HTTP/1.1\r\n' + BRH + b'Content-Length : 0\r\n\r\n', lambda hs, w: len(hs) == 1 and 'Connection: close' in hs[0]),
    ('a length on a line that begins with a space', b'GET /nope HTTP/1.1\r\n' + BRH + b' content-length: 0\r\n\r\n', lambda hs, w: len(hs) == 1 and 'Connection: close' in hs[0]),
    ('...or with a tab', b'GET /nope HTTP/1.1\r\n' + BRH + b'\tTransfer-Encoding: chunked\r\n\r\n', lambda hs, w: len(hs) == 1 and 'Connection: close' in hs[0]),
    ('TRANSFER-ENCODING in capitals', b'GET /nope HTTP/1.1\r\nTRANSFER-ENCODING: chunked\r\n' + BRH + b'\r\n', lambda hs, w: len(hs) == 1 and 'Connection: close' in hs[0]),
    ('a POST, its sign-in header in odd capitals, its body in the same read', b'POST /api/maint HTTP/1.1\r\n' + BRH + b'x-AUTH: good\r\nCONTENT-LENGTH: 12\r\n\r\n{"on": true}',
     lambda hs, w: len(hs) == 1 and hs[0].startswith('HTTP/1.0 200')),
    ('the same without signing in: refused', b'POST /api/maint HTTP/1.1\r\n' + BRH + b'X-Auth-Not: good\r\nContent-Length: 12\r\n\r\n{"on": true}',
     lambda hs, w: len(hs) == 1 and not hs[0].startswith('HTTP/1.0 200')),
    ('99 headers nobody reads, then the blank line: answered', b'GET /nope HTTP/1.1\r\n' + b'U-x: 1\r\n' * 99 + b'\r\n', lambda hs, w: len(hs) == 1 and ' 404' in hs[0]),
    ('101 of them: too many', b'GET /nope HTTP/1.1\r\n' + b'U-x: 1\r\n' * 101 + b'\r\n', lambda hs, w: len(hs) == 1 and ' 431' in hs[0]),
    ('an over-long header nobody reads: dropped, answered, closed', b'GET /nope HTTP/1.1\r\nUser-Agent: ' + b'u' * 3000 + b'\r\n' + BRH + b'\r\n',
     lambda hs, w: len(hs) == 1 and ' 404' in hs[0] and 'Connection: close' in hs[0]),
    ('an over-long sign-in header: never answered as if it were not there', b'GET /nope HTTP/1.1\r\nX-Auth: ' + b'u' * 3000 + b'\r\n' + BRH + b'\r\n', lambda hs, w: hs == [] and w.closed),
)
for name, rq, good in cases:
    seen = []
    for n in (len(rq), 1, 7, 256, 1024):
        w, hs = conn(chop(rq, n))
        seen.append((good(hs, w), [h.split('\r\n')[0] for h in hs]))
    ok(all(s[0] for s in seen) and all(s[1] == seen[0][1] for s in seen), name + ': whole, or 1, 7, 256, 1024 bytes at a time %s' % ('' if all(s[0] for s in seen) else seen))
same = True
for ch in range(33, 256):
    if chr(ch).lower() in 'cxihta:' or ch in (10, 13):
        continue
    w, hs = conn([b'GET /nope HTTP/1.1\r\nHost: pico\r\n' + bytes([ch]) + b'ontent-length: 5\r\n\r\n', G1])
    same = same and len(hs) == 2 and all('keep-alive' in h for h in hs)
ok(same, 'a header beginning with any other character is passed over: nothing it says changes the request')
# a file that grows or shrinks while it is sent: exactly the length said, or the connection closed
exec(compile(ast.Module([n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'send_file'], []), 'app.py', 'exec'), g)
import tempfile
fn = os.path.join(tempfile.mkdtemp(), 'h.bin')


class GW(KW):
    def __init__(self, how):
        KW.__init__(self)
        self.how, self.ka, self.done, self.k = how, True, False, 0

    async def drain(self):
        self.k += 1
        if self.k == 2:
            if self.how == 'grow':
                open(fn, 'ab').write(b'APPEND')
            elif self.how == 'shrink':
                open(fn, 'r+b').truncate(4096)


for how in ('grow', 'shrink'):
    open(fn, 'wb').write(b'x' * 20000)
    gw = GW(how)
    asyncio.run(g['send_file'](gw, fn, 'application/octet-stream'))
    bodylen = len(gw.out.split(b'\r\n\r\n', 1)[1])
    ok((bodylen == 20000 and gw.ka and b'APPEND' not in gw.out) if how == 'grow' else (bodylen < 20000 and not gw.ka),
       'a file that %ss while it is sent: %s (%d bytes)' % (how, 'exactly the length said, still kept' if how == 'grow' else 'short, so the connection is not kept', bodylen))
# sub (v1.3.256, /widget.js): put in once within the first 2 KB, the length said is the length sent, the rest as it is
for size, at in ((20000, 700), (20000, 2040), (1500, 100), (20000, 3000)):
    raw = bytearray(b'abcdefghij' * (size // 10))
    raw[at:at + 6] = b"'OLD!'"
    open(fn, 'wb').write(raw)
    gw = GW('none')
    asyncio.run(g['send_file'](gw, fn, 'text/plain', sub=(b"'OLD!'", b"'a-much-longer-name'")))
    hd, body = gw.out.split(b'\r\n\r\n', 1)
    want = bytes(raw).replace(b"'OLD!'", b"'a-much-longer-name'", 1) if at + 6 <= 2048 else bytes(raw)
    ok(body == want and b'Content-Length: %d' % len(want) in hd and gw.ka,
       'sub, %d bytes with it at %d: %s, length %d said and sent' % (size, at, 'put in' if at + 6 <= 2048 else 'past 2 KB: left (sent as it is)', len(body)))
for hd in (b'Content-Length: 5\r\nContent-Length: 0', b'Content-Length : 19', b'Transfer-Encoding : chunked', b'Content-Length: 0'):
    w, hs = conn([b'GET /nope HTTP/1.1\r\n' + hd + b'\r\n\r\n', b'GET /nope HTTP/1.1\r\n\r\n'])
    ok(len(hs) == 1 and 'Connection: close' in hs[0], 'a GET that speaks of a body (%s): answered and closed' % hd.decode().replace('\r\n', ' + '))
exec(compile(ast.Module([n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'send_parts'], []), 'app.py', 'exec'), g)
open(fn, 'wb').write(bytes(range(256)) * 40)
gw = KW(); gw.ka = True; gw.done = False
asyncio.run(g['send_parts'](gw, fn, [[0, 4], [1000, 3000], [9000, 1240]], 'application/octet-stream'))
hd, bd = gw.out.split(b'\r\n\r\n', 1)
allb = bytes(range(256)) * 40
ok(bd == allb[:4] + allb[1000:4000] + allb[9000:10240] and b'Content-Length: 4244' in hd and gw.ka and b'keep-alive' in hd, 'parts of a file as one answer: exactly those bytes, the length said, kept')
gw = KW(); gw.ka = True; gw.done = False
asyncio.run(g['send_parts'](gw, fn, [[0, 4], [10000, 5000]], 'application/octet-stream'))
ok(not gw.ka, '...parts past the end of the file (it changed): short, so not kept')
exec(compile(ast.Module([n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'send_stream'], []), 'app.py', 'exec'), g)


class DW(KW):
    def __init__(self):
        KW.__init__(self)
        self.drains = 0

    async def drain(self):
        self.drains += 1


dw = DW()
parts = [bytes([k]) * 2000 for k in range(33)]
asyncio.run(g['send_stream'](dw, iter(parts)))
ok(dw.out == b''.join(parts) and dw.drains <= 12, 'a stream of parts: every byte in order, handed over ~4 KB at a time (%d hand-overs for 33 parts)' % dw.drains)
dw = DW()
asyncio.run(g['send_stream'](dw, iter([b'abc'])))
ok(dw.out == b'abc' and dw.drains == 1, '...a short one still handed over')
dw = DW()
asyncio.run(g['send_stream'](dw, iter([])))
ok(dw.out == b'' and dw.drains == 1, "...and with nothing to send, the caller's headers still go")


def unchunk(b):
    # a chunked body as a browser reads it: the whole, or None if it is not ended properly
    out, i = b'', 0
    while True:
        j = b.find(b'\r\n', i)
        if j < 0:
            return None
        n = int(b[i:j], 16)
        if b[j + 2 + n:j + 4 + n] != b'\r\n':
            return None
        if n == 0:
            return out if j + 4 == len(b) else None
        out += b[j + 2:j + 2 + n]
        i = j + 4 + n


dw = DW()
asyncio.run(g['send_stream'](dw, iter(parts), True))
ok(unchunk(dw.out) == b''.join(parts) and dw.out.endswith(b'0\r\n\r\n') and dw.drains <= 12, 'in chunks (every room\'s quarter hours): each part with its length, an end mark, the same bytes once read (%d hand-overs)' % dw.drains)
dw = DW()
asyncio.run(g['send_stream'](dw, iter([b'ab', b'', b'cd']), True))
ok(unchunk(dw.out) == b'abcd', '...an empty part is passed over (it would read as the end)')
dw = DW()
asyncio.run(g['send_stream'](dw, iter([]), True))
ok(dw.out == b'0\r\n\r\n' and unchunk(dw.out) == b'', '...nothing to send: just the end mark')


def _cut():
    yield b'x' * 3000
    raise OSError(5)


dw = DW()
try:
    asyncio.run(g['send_stream'](dw, _cut(), True))
    ok(False, 'a file error part-way is raised')
except OSError:
    ok(unchunk(dw.out) is None and b'0\r\n\r\n' not in dw.out, '...cut off part-way (a file error): no end mark, so a browser knows it is not the whole and keeps none of it')
wq = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'webreq.py')).read()
qa = wq[wq.index("if f == 'qa':"):wq.index("if f == 'q':")]
ok("'HTTP/1.1 200 OK" in qa and 'Transfer-Encoding: chunked' in qa and 'Connection: close' in qa and 'Cache-Control: %s' in qa and 'send_stream(w, tado.q_all(d0, d1), True)' in qa and 'Content-Length' not in qa,
   "webreq f=qa: HTTP/1.1, chunked, closed after, the cache rule the request earned (kept only when asked for with its stamp)")
ok("if name.startswith('tq_') and sys.modules.get('tado'):\n                sys.modules['tado'].QGEN[0] += 1" in wq, 'webreq: a 15-minute day file put on by hand moves their stamp on')


# data answers asked for with their stamp (&v=): the browser may keep them; without: never (v1.3.106)
exec(compile(ast.Module([n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ('fstamp', 'data_stamps') or isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') in ('CACHE_V', 'STAMP_S', '_stamps')], []), 'app.py', 'exec'), g)
import types as _ty, binascii as _ba
clockS = [100]
g.update(mono_s=lambda: clockS[0], binascii=_ba, hist_name=lambda m: fn, weather=_ty.SimpleNamespace(FILE='w', FFILE='w1', WFILE='ww', FWFILE='wf'),
         boiler=_ty.SimpleNamespace(FILE='b', HFILE='bh'), tado=_ty.SimpleNamespace(HFILE='th', RFILE='tr', OFILE='to', KFILE='tk', SCHED='ts', SFILE='tn', QGEN=[7]), BOOT=258, price=_ty.SimpleNamespace(FILE='p', HFILE='ph'))
g['cfg']['tanks'] = {'aa:bb:cc:dd:ee:ff': {'name': 'T'}}
open(fn, 'wb').write(b'abc')
d1 = g['data_stamps']()
open(fn, 'ab').write(b'more')
d2 = g['data_stamps']()
clockS[0] += 61
d3 = g['data_stamps']()
ok(d1['h'] == d2['h'] and d3['h']['aa:bb:cc:dd:ee:ff'] != d1['h']['aa:bb:cc:dd:ee:ff'] and d1['w'] == '0' and set(d1) == {'h', 'c', 'w', 'w1', 'ww', 'wfw', 'b', 'bh', 'th', 'tr', 'to', 'tk', 'ts', 'tq', 'p', 'ph', 'd', 'tn'} and d1['tq'] == '102.7',
   'the stamps: worked out at most once a minute (kept between), every answer the pages stamp is there')
open(fn, 'ab').write(b'again')
body = b'{"on": true}'
req(b'POST /api/maint HTTP/1.0\r\nX-Auth: good\r\nContent-Length: %d\r\n\r\n' % len(body) + body)
ok(g['data_stamps']()['h'] != d3['h'], '...and afresh straight after a change made from a page')
g['cfg']['tanks'] = {}
open(fn, 'wb').write(b'abc')
s1 = g['fstamp'](fn)
open(fn, 'ab').write(b'd')
s2 = g['fstamp'](fn)
os.utime(fn, (1, 1))
ok(s1 != s2 and g['fstamp'](fn) != s2 and g['fstamp'](fn + '.none') == '0' and all(c in '0123456789abcdef' for c in s1), "a file's stamp changes when its size or its time does; '0' when it isn't there")
g['cfg']['tanks'] = {'aa:bb:cc:dd:ee:ff': {'name': 'T'}}
g['curve_json'] = lambda t: '[[0, 0], [100, 500]]'
g['num'] = lambda v, lo, hi: float(v)
w, hs = conn([b'GET /api/curve?mac=aa:bb:cc:dd:ee:ff&v=1f HTTP/1.1\r\n\r\n', b'GET /api/curve?mac=aa:bb:cc:dd:ee:ff HTTP/1.1\r\n\r\n', b'GET /nope?v=1 HTTP/1.1\r\n\r\n'])
ok(len(hs) == 3 and 'Cache-Control: private, max-age=604800, immutable' in hs[0] and 'Cache-Control: no-store' in hs[1] and 'no-store' in hs[2],
   'asked for with its stamp: kept by the browser; without: no-store; a stamp on anything else changes nothing')
r = req(b'GET /api/curve?mac=aa:bb:cc:dd:ee:ff&v=1f HTTP/1.0\r\n\r\n')
g['cfg']['tanks'] = {}


class TightFile:  # a heap with no 4 KB in one piece: reads over 1 KB fail
    def __init__(self):
        self.asked = []

    def read(self, n):
        self.asked.append(n)
        if n > 1024:
            raise MemoryError()
        return b'y' * n


tf = TightFile()
ok(g['_rd'](tf, 9000) == b'y' * 1024 and tf.asked == [4096, 1024] and g['_rd'](TightFile(), 300) == b'y' * 300, 'no room for a 4 KB piece: 1 KB at a time instead, never a failed page')
g['KA_IDLE_MS'] = 60
T.ticks_ms = lambda: int(__import__('time').monotonic() * 1000)
w, hs = conn([G1], hang=True)
ok(len(hs) == 1 and 'keep-alive' in hs[0] and w.closed and g['conns'][0] == 0, 'kept, and nothing more asked: closed quietly after the wait')
w, hs = conn([G1, b'GET /no'], hang=True)
ok(len(hs) == 1 and w.closed and g['conns'][0] == 0, 'kept, and half a request then silence: closed')
T.ticks_ms = lambda: ms[0]
g['KA_REQS'] = 5
w, hs = conn([G1] * 9)
ok(len(hs) == 5 and w.closed and 'keep-alive' in hs[3] and 'Connection: close' in hs[4], 'no more than KA_REQS requests down one connection, the last one saying it closes')
r = req(G1)
ok(r.startswith('HTTP/1.0 404'), "the Pico's own page check: never kept (HTTP/1.0, as its checker reads)")
exec(compile(ast.Module([n for n in tree.body if isinstance(n, (ast.ClassDef,)) and n.name == '_Resp2'], []), 'app.py', 'exec'), g)
w2 = g['_Resp2']()
g['conns'][0] = 5  # (a busy moment: the check is kept whatever else is open)
asyncio.run(g['handle'](g['_Req'](b'GET /nope HTTP/1.1\r\n\r\n', 2), w2))
ok(w2.lines == [b'HTTP/1.1 404', b'HTTP/1.1 404'], "...but its kept-connection check goes down the real path: two requests, two answers (%s)" % w2.lines)

# the collect-every-8-KB rule is never turned off for a web request (v1.3.120 did: memory broke up within minutes)
wsrc = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'webreq.py')).read()
ok('tlsres.hold' not in wsrc and 'tlsres.hold' not in src and 'gch' not in src, 'no hold of the collect rule in the request handler')

ok('h = ln(True)\n        if h is None:\n            h = await rl()' in wsrc and "return b'-'" in wsrc and 'r.read(1024)' in wsrc, 'a line already read is taken without a coroutine; a browser\'s request in one read')

# v1.3.152: deliveries and tado's room names kept by the browser too, when asked for with their stamp
ok("send_file(w, 'deliv.json', 'application/json', cc)" in wq and "json.dumps(tado.load_state().get('names') or {}), 'application/json', cc)" in wq,
   'webreq: /api/deliveries and /api/tado?f=n answer with the cache rule the request earned (kept only with its stamp)')

print('all ok' if not fails else '%d FAILED' % fails)
raise SystemExit(1 if fails else 0)
