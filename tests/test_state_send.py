"""python3 tests/test_state_send.py - the state's answer sent from memory kept for it (core.send_state, v1.3.139): the
same bytes as send(w, 200, json.dumps(obj)) whatever came before it; and the tanks' natural sort keys kept by name."""
import ast, asyncio, io, json, os, random, sys
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
src = open(os.path.join(FW, 'core.py')).read()
tree = ast.parse(src)
names = ('send_state', 'state_buf', '_sb', 'send', 'drained', '_conn', 'name_key', '_name_key', '_nk', 'mem_view', '_mf', 'MEM_KEEP_S', '_ff', 'FLASH_KEEP_S', 'mac_text', '_mac')
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


class Buf:  # MicroPython's io.BytesIO(n) as the Pico has it: json.dump writes bytes into it; no getbuffer()
    def __init__(self, n):
        made.append(n)
        self.b, self.p = bytearray(n), 0

    def seek(self, p):
        self.p = p

    def tell(self):
        return self.p

    def write(self, s):
        s = s.encode() if isinstance(s, str) else s
        if self.p + len(s) > len(self.b):
            self.b.extend(bytes(self.p + len(s) - len(self.b)))
        self.b[self.p:self.p + len(s)] = s
        self.p += len(s)
        return len(s)

    def readinto(self, ba):
        k = min(len(ba), len(self.b) - self.p)
        ba[:k] = self.b[self.p:self.p + k]
        self.p += k
        return k


class W:  # a connection: takes what it is given at once (as the socket does), by copy; or only part, the rest queued
    def __init__(self, ka=True, take=None):
        self.ka, self.out, self.writes, self.take, self.drained = ka, b'', [], take, 0

    def write(self, b):
        self.writes.append(len(b))
        self.out += bytes(b)

    async def drain(self):
        self.drained += 1


made = []
fake_io = type(sys)('io')
fake_io.BytesIO = Buf
sys.modules['io'] = fake_io
g = {'asyncio': asyncio, 'json': json}
exec(compile(ast.Module([n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names
                         or isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in names for t in n.targets)], []), 'core.py', 'exec'), g)
sys.modules['io'] = io
ok(g['_sb'] == [None, None], 'nothing kept until asked')


def both(obj, ka=True):
    w1, w2 = W(ka), W(ka)
    asyncio.run(g['send_state'](w1, obj))
    asyncio.run(g['send'](w2, 200, json.dumps(obj)))
    return w1, w2


w1, w2 = both({'a': 1})
ok(w1.out == w2.out and made == [], 'without the kept memory (none to be had at the start): sent the plain way')
sys.modules['io'] = fake_io
g['state_buf']()
g['state_buf']()
sys.modules['io'] = io
ok(made == [6144] and len(g['_sb'][1]) == 1024, 'state_buf: 6 KB for the JSON and 1 KB for the piece being sent, taken once')
rnd = random.Random(3)
same, sizes = True, []
for i in range(300):
    n = rnd.choice((0, 1, 5, 40, 41, 42, 200, 201, 260, 300, 500))  # (answers longer and shorter in turn, some past 6 KB)
    obj = {'tanks': [{'name': 'Tank %d é' % k, 'level': k * 1.5, 'x': None, 'ok': True} for k in range(n)], 'n': i}
    w1, w2 = both(obj, rnd.random() < 0.5)
    same = same and w1.out == w2.out and w1.drained == 1 and max(w1.writes[1:] or [0]) <= 1024
    sizes.append(len(w1.out))
ok(same and min(sizes) < 200 and max(sizes) > 12000, 'send_state: 300 answers of %d to %d bytes, longer and shorter in turn: byte for byte what send() sends (headers, length, body), in pieces of 1 KB at most, one wait for the connection' % (min(sizes), max(sizes)))
ok(len(made) == 1, '...all from the one buffer (it grows by itself)')
w1, _ = both({'k': 'v' * 1015})
ok(w1.out.endswith(b'"}') and b'Content-Length: 1024\r\n' in w1.out and w1.writes[1:] == [1024], 'an answer of exactly one piece: one write, nothing after it')
wsrc = open(os.path.join(FW, 'webreq.py')).read()
ok('await send_state(w, state(peer))' in wsrc and "'send_state'" in wsrc and 'json.dumps(state(' not in wsrc, "webreq: /api/state goes this way, and the name is in its list")
ok(src.count('\nstate_buf()\n') == 1, 'core: the memory is taken at the start, while it is whole')
# name_key kept by name
k1 = g['name_key']('Tank 10')
ok(k1 is g['name_key']('Tank 10') and k1 == g['_name_key']('Tank 10'), 'name_key: worked out once a name')
ns = ['Tank 10', 'tank 2', 'Tank 1', 'boiler 3', 'Boiler 12', '', 'Ω', 'Tank']
ok(sorted(ns, key=g['name_key']) == sorted(ns, key=g['_name_key']) and sorted(ns, key=g['name_key'])[:3] == ['', 'boiler 3', 'Boiler 12'], 'name_key: the same order as before (Tank 2 before Tank 10, case ignored)')
for i in range(40):
    g['name_key']('n%d' % i)
ok(len(g['_nk']) <= 16, 'name_key: what is kept never grows past 16 names')
ok(g['name_key'](5) == g['_name_key'](5) and g['name_key'](None) == g['_name_key'](None) and 5 not in g['_nk'], 'name_key: a name that is not text: worked out, not kept')
# v1.3.140: drained(): no timeout task when the connection took everything as it was written
class W2(W):
    def __init__(self, left):
        W.__init__(self)
        self.out_buf = left

    async def drain(self):
        self.drained += 1
        self.out_buf = b''


waits = []
real_wf = asyncio.wait_for


async def wf(aw, secs):
    waits.append(secs)
    return await real_wf(aw, secs)


g['asyncio'] = type('a', (), {'wait_for': staticmethod(wf), 'sleep_ms': staticmethod(lambda ms: asyncio.sleep(ms / 1000))})
turns = [0]


async def other():
    while True:
        turns[0] += 1
        await asyncio.sleep(0)


async def go(w):
    t = asyncio.ensure_future(other())
    await asyncio.sleep(0)
    n0 = turns[0]
    await g['send'](w, 200, '"x"')
    t.cancel()
    return turns[0] - n0


w = W2(b'')
n = asyncio.run(go(w))
ok(waits == [] and w.drained == 0 and n >= 1 and w.out.endswith(b'"x"'), 'drained: nothing left to go: no timeout made, and the other tasks still get a turn (%d)' % n)
w = W2(b'left over')
asyncio.run(go(w))
ok(waits == [20] and w.drained == 1, 'drained: something still to go: waited for, 20 s at most, as before')
w = W()
asyncio.run(go(w))
ok(waits == [20, 20] and w.drained == 1, 'drained: a connection that cannot say (no out_buf): waited for as before')
ok(src.count('asyncio.wait_for(w.drain(), 20)') == 1, 'core: every answer goes through drained()')
# the free memory counted at most every MEM_KEEP_S; this Pico's address worked out once
clock, counted = [100], [0]


def mem_free():
    counted[0] += 1
    return 50000 + counted[0]


vfs = [0]


def statvfs(p):
    vfs[0] += 1
    return (4096, 4096, 640, 265 - vfs[0], 265, 0, 0, 0, 0, 255)


g.update(os=type('o', (), {'statvfs': staticmethod(statvfs)}), mono_s=lambda: clock[0], gc=type('g', (), {'mem_free': staticmethod(mem_free)}), tlsres=type('t', (), {'view': staticmethod(lambda: {'held': True})}))
a = g['mem_view']()
b = g['mem_view']()
clock[0] += g['MEM_KEEP_S'] - 1
c = g['mem_view']()
clock[0] += 1
d = g['mem_view']()
ok(a == b == c == {'free': 50001, 'tls': {'held': True}, 'flash': 264 * 4} and d['free'] == 50002 and counted[0] == 2 and 1 <= g['MEM_KEEP_S'] <= 5, 'mem_view: the free memory counted once, kept MEM_KEEP_S seconds, then counted again')
clock[0] = 5  # (the clock it goes by started again)
ok(g['mem_view']()['free'] == 50003, 'mem_view: a clock that went back: counted again')
ok(vfs[0] == 2 and g['mem_view']()['flash'] == 263 * 4 and 120 <= g['FLASH_KEEP_S'] <= 900, 'mem_view: free flash in KB (v1.3.154), counted far less often (statvfs 26 ms on the Pico), and again when the clock goes back')
clock[0] += g['FLASH_KEEP_S']
ok(g['mem_view']()['flash'] == 262 * 4, '...and again after FLASH_KEEP_S')
def _bad(p):
    raise OSError(5)
g['os'] = type('o', (), {'statvfs': staticmethod(_bad)})
clock[0] += g['FLASH_KEEP_S']
ok(g['mem_view']()['flash'] == -1, 'statvfs failing: -1, the state still answers')
asked = [0]


def config(k):
    asked[0] += 1
    return b'\x28\xcd\xc1\x0a\x0b\xff'


g['wlan'] = type('w', (), {'config': staticmethod(config)})
ok(g['mac_text']() == '28:cd:c1:0a:0b:ff' == g['mac_text']() and asked[0] == 1 and "'mac': mac_text()" in src, "mac_text: this Pico's address as text, as the state gave it, worked out once")
del g['_mac'][:]
macs = [bytes(6), bytes(6), b'\x28\xcd\xc1\x0a\x0b\xff', b'\x01\x02\x03\x04\x05\x06']
g['wlan'] = type('w', (), {'config': staticmethod(lambda k: macs.pop(0))})
ok([g['mac_text']() for _ in range(5)] == ['00:00:00:00:00:00'] * 2 + ['28:cd:c1:0a:0b:ff'] * 3 and len(macs) == 1, 'mac_text: asked before the radio has its address (all zeros): not kept, asked again; kept once it is real (Codex)')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
