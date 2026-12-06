"""python3 tests/test_state_send.py - the state's answer sent from memory kept for it (core.send_state, v1.3.139): the
same bytes as send(w, 200, json.dumps(obj)) whatever came before it; and the tanks' natural sort keys kept by name."""
import ast, asyncio, io, json, os, random, sys
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
src = open(os.path.join(FW, 'core.py')).read()
tree = ast.parse(src)
names = ('send_state', 'state_buf', '_sb', 'send', '_conn', 'name_key', '_name_key', '_nk')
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
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
