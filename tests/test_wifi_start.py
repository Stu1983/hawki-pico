"""python3 tests/test_wifi_start.py - a start that never gets onto the Wi-Fi (v1.3.141, core.py): what each failed try
saw is kept, the update check's reason says it, and the Pico restarts once if the trouble looks like its own. Also: no
firmware module uses a name at its top level before it is defined (the other tests run pieces cut out of the modules,
which cannot see that; the Pico would not start)."""
import ast, json, os, sys, tempfile
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
src = open(os.path.join(FW, 'core.py')).read()
tree = ast.parse(src)
names = ('WIFI_FILE', 'WIFI_RST_TRIES', 'wifi_dbg', 'wifi_up_once', 'wifi_rst_prev', 'wifi_kept', 'wifi_fail', 'wifi_keep', 'wifi_said', 'wifi_restart_due', 'wifi_try', 'wifi_joined', 'wifi_rst_blocked')
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


clock, status = [100], [1]
g = {'json': json, 'open': open, 'installing': [False], 'mono_s': lambda: clock[0], 'BOOT': 257, 'VERSION': '1.3.141', 'print': lambda *a: None,
     'wlan': type('w', (), {'status': staticmethod(lambda: status[0])})}
exec(compile(ast.Module([n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names
                         or isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in names for t in n.targets)], []), 'core.py', 'exec'), g)
os.chdir(tempfile.mkdtemp())
due = g['wifi_restart_due']
N = g['WIFI_RST_TRIES']
ours = [(0, 7, 2, -60, 1)] * 3   # the network heard, joins failing
deaf = [(0, 0, 0, None, 1)] * 3  # nothing heard at all
scanx = [(0, -1, 0, None, 1)] * 3  # the scan itself failing
gone = [(0, 5, 0, None, -2)] * 3  # other networks heard, not this one: it is not there
ok(due(N, False, ours, None) and due(N, False, deaf, None) and due(N, False, scanx, None) and due(N + 20, False, ours, None),
   'never on the Wi-Fi this start, %d tries on, the network heard (or nothing heard, or the scan failing): restart' % N)
ok(not due(N - 1, False, ours, None), '...not before that many tries')
ok(not due(N, False, gone, None) and not due(N, False, ours[:2] + gone[:1], None) and not due(N, False, gone[:1] + ours[:2], None),
   'the network not heard among others, in any of the last three tries: it is simply not there, no restart')
ok(not due(N, True, ours, None), 'a Pico that has been on the Wi-Fi since it started: never (a dropped connection is not this)')
ok(not due(N, False, ours, {'boot': 256}), 'the start before restarted for this: not again (once, never a loop)')
ok(not due(N, False, ours[:2], None), 'fewer than three tries noted: no')
ok(6 <= N <= 15, 'about three minutes of tries before it (%d)' % N)
# what is noted
g['wifi_try'][0] = 0
for k in range(1, 31):
    g['wifi_try'][0] = k
    clock[0] += 20
    status[0] = -1 if k % 2 else 1
    g['wifi_fail'](7, 2, (-61, 6, b'x') if k % 3 else None)
    if k == 3:
        ok(not os.path.exists(g['WIFI_FILE']), 'the first tries: nothing written')
    if k == 4:
        first = json.load(open(g['WIFI_FILE']))
        os.remove(g['WIFI_FILE'])
    if k == 11:
        ok(not os.path.exists(g['WIFI_FILE']), '...nor at every try after')
    if k == 12:
        second = json.load(open(g['WIFI_FILE']))
        os.remove(g['WIFI_FILE'])
ok(first['tries'] == 4 and len(first['log']) == 4 and first['boot'] == 257 and first['v'] == '1.3.141' and first['log'][0] == [120, 7, 2, -61, -1],
   'the 4th failed try: the spell so far kept in %s (when, networks heard, ours among them, the signal of the one tried, status)' % g['WIFI_FILE'])
ok(second['tries'] == 12 and len(second['log']) == 12 and not os.path.exists(g['WIFI_FILE']), 'the 12th: again; never after (30 tries: two writes)')
ok(len(g['wifi_dbg']) == 12 and g['wifi_dbg'][-1][0] == clock[0] and g['wifi_dbg'][-1][3] is None, 'the last 12 tries are held, no more')
ok(g['wifi_said']() == ' (30 tries; the last: 7 networks heard, 2 of them this network, status 1)', 'in words for the update check: %s' % g['wifi_said']())
del g['wifi_dbg'][:]
ok(g['wifi_said']() == '', '...nothing to say when no try failed')
g['wifi_dbg'].append((1, -1, 0, None, None))
ok('the scan failed' in g['wifi_said'](), '...a scan that failed said as such')
g['wifi_keep']('restart')
ok(json.load(open(g['WIFI_FILE']))['why'] == 'restart', 'kept with why it was written (restart / joined)')
# the count standing still (a radio call failing before the try is counted): written once, not at every turn
for f_ in (g['WIFI_FILE'],):
    os.path.exists(f_) and os.remove(f_)
g['wifi_try'][0], g['wifi_kept'][0] = 4, 0
g['wifi_fail'](7, 2, None)
w1 = os.path.exists(g['WIFI_FILE'])
os.remove(g['WIFI_FILE'])
for _ in range(5):
    g['wifi_fail'](7, 2, None)
ok(w1 and not os.path.exists(g['WIFI_FILE']), 'the count stuck at 4 (the radio refusing before a try is counted): written once, not each time round')
# joined: the count and the spell start again; a long spell is kept first
g['wifi_try'][0] = 6
g['wifi_joined']()
kept = json.load(open(g['WIFI_FILE']))
ok(kept['why'] == 'joined' and kept['tries'] == 6 and g['wifi_try'][0] == 0 and g['wifi_kept'][0] == 0 and g['wifi_up_once'][0] is True and g['wifi_dbg'] == [],
   'joined after 6 failed tries: the spell kept to read, then the count and the list start again, and it has been on the Wi-Fi')
os.remove(g['WIFI_FILE'])
g['wifi_try'][0] = 2
g['wifi_dbg'].append((1, 7, 2, -60, 1))
g['wifi_joined']()
ok(not os.path.exists(g['WIFI_FILE']) and g['wifi_try'][0] == 0 and g['wifi_dbg'] == [], 'joined after a try or two: nothing written')
# an update not yet confirmed: only its first start may be restarted for the Wi-Fi (it is allowed three)
blocked = g['wifi_rst_blocked']
ok(blocked() is False, 'no update waiting to be confirmed: the restart is allowed')
res = []
for boots in (0, 1, 2, 3):
    json.dump({'from': '1.3.140', 'to': '1.3.141', 'stage': 'installed', 'boots': boots}, open('upd.pending', 'w'))
    res.append(blocked())
ok(res == [False, False, True, True], "an update on its first start: allowed (that start is the one seen stuck); on its second or third: never (this restart must not be the one that puts a good version back) %s" % res)
open('upd.pending', 'w').write('{"boots": 1')
ok(blocked() is True, 'an update note that cannot be read: no restart')
json.dump([1], open('upd.pending', 'w'))
ok(blocked() is True, '...nor one that is not what it should be')
res = []
for p_ in ({}, {'boots': 1}, {'stage': 'undoing', 'boots': 1}, {'stage': 'swapping', 'boots': 0}, {'stage': 'installed', 'boots': -5}, {'stage': 'installed', 'boots': '1'}, {'stage': 'installed'}):
    json.dump(p_, open('upd.pending', 'w'))
    res.append(blocked())
ok(res == [True] * 7, '...nor with one in any state but installed, on its first start (being undone, half swapped, an odd count) %s' % res)
os.remove('upd.pending')


def _eio(*a):
    raise OSError(5)


g['open'] = _eio
ok(blocked() is True, 'the note cannot be opened (not: there is none): no restart')
g['open'] = open
ok(blocked() is False, '...there is none: allowed')
g['installing'][0] = True
ok(blocked() is True, 'an install under way: no restart')
g['installing'][0] = False
ok('def boot_check(max_boots=3)' in open(os.path.join(FW, 'rollback.py')).read(), 'rollback.py still allows an unconfirmed update three starts (the rule above rests on it)')
status[0] = None


def boom():
    raise OSError('radio')


g['wlan'] = type('w', (), {'status': staticmethod(boom)})
g['wifi_fail'](3, 1, None)
ok(g['wifi_dbg'][-1][4] is None, 'a radio that will not even say its status: noted, no error')
# the keeper, as written
k = src[src.index('async def wifi_keeper'):src.index('# ---------- history')]
ok(k.index('heard, ours = -1, 0') < k.index('wlan.disconnect()  # (a connect still under way'), 'wifi_keeper: what the scan heard has a value before anything that can fail')
ok("if wifi_restart_due(wifi_try[0], wifi_up_once[0], wifi_dbg, wifi_rst_prev[0]) and not wifi_rst_blocked():" in k
   and "if leave_note('wifi.rst', {'boot': BOOT, 'tries': wifi_try[0]}):  # (no note, no restart: the note\n                        restart()" in k
   and 'if not wlan.isconnected() and not joining():\n                wifi_fail(heard, ours, keeper_hit[0])' in k, 'wifi_keeper: a failed try is noted, then the restart rule asked; the note left before restarting')
ok(k.count('wifi_joined()') == 2 and k.index("print('wifi ok'") < k.index('wifi_joined()') < k.index('await ntp_sync()'),
   'wifi_keeper: joined is marked where it is first seen, before the clock is asked (a connection that drops meanwhile was still a join), and wherever it is found joined')
a_ = k[k.index('if not wlan.isconnected() and not joining():'):k.index("if join[0] and join[0]['state'] == 'ok'")]
ok('await' not in a_, 'wifi_keeper: nothing else runs between the checks and the restart')
ok("wifi_rst_prev[0] = take_note('wifi.rst')" in src and src.index("def take_note(") < src.index("wifi_rst_prev[0] = take_note('wifi.rst')"), "the last start's note is read once, at the start, after take_note exists")
ok("why += wifi_said()" in src, 'update_guard: the reason for putting the old version back says what the last try saw')


# every firmware module: nothing used at its top level before it is defined. Statements are followed in the order they
# run, into if / try / with / for / while blocks and class bodies (every branch taken as run); what is inside a
# function or lambda runs later and is not looked at.
def early(code, known=()):
    defined = set(dir(__builtins__)) | set(known)
    bad = []

    def loads(node):
        # the names an expression (or simple statement) reads now, comprehension variables apart
        later, own, first = set(), set(), set()
        for sub in ast.walk(node):
            if isinstance(sub, ast.Lambda):
                now = {id(n) for d in sub.args.defaults + [d for d in sub.args.kw_defaults if d] for n in ast.walk(d)}
                later |= {id(n) for n in ast.walk(sub)} - now  # (its defaults are worked out at once)
            if isinstance(sub, (ast.ListComp, ast.GeneratorExp, ast.DictComp, ast.SetComp)):
                for gen in sub.generators:
                    own |= {n.id for n in ast.walk(gen.target) if isinstance(n, ast.Name)}
                first |= {id(n) for n in ast.walk(sub.generators[0].iter)}  # (read outside it: its own names don't count)
            if isinstance(sub, ast.NamedExpr):
                own.add(sub.target.id)
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and id(n) not in later and n.id not in defined and (n.id not in own or id(n) in first):
                bad.append((n.lineno, n.id))
        if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name) and node.target.id not in defined:
            bad.append((node.lineno, node.target.id))  # (x += 1 reads x)

    def stores(node):
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                defined.add(n.id)

    def block(body):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for d in node.decorator_list + node.args.defaults + [d for d in node.args.kw_defaults if d]:
                    loads(d)
                defined.add(node.name)
            elif isinstance(node, ast.ClassDef):
                for d in node.decorator_list + node.bases:
                    loads(d)
                outer = set(defined)
                block(node.body)  # (a class body runs at once; its own names stay its own)
                defined.intersection_update(outer)
                defined.add(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for a in node.names:
                    defined.add((a.asname or a.name).split('.')[0])
            elif isinstance(node, (ast.If, ast.While)):
                loads(node.test)
                block(node.body)
                block(node.orelse)
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                loads(node.iter)
                stores(node.target)
                block(node.body)
                block(node.orelse)
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for it in node.items:
                    loads(it.context_expr)
                    if it.optional_vars is not None:
                        stores(it.optional_vars)
                block(node.body)
            elif isinstance(node, ast.Try):
                block(node.body)
                for h in node.handlers:
                    if h.type is not None:
                        loads(h.type)
                    if h.name:
                        defined.add(h.name)
                    block(h.body)
                block(node.orelse)
                block(node.finalbody)
            else:
                loads(node)
                stores(node)

    block(ast.parse(code).body)
    return bad


ok(early("a = 1\nb = f(a)\ndef f(x):\n    return g2(x)\ndef g2(x):\n    return x\n") == [(2, 'f')] and early("def f():\n    return later\nx = [f() for _ in range(2)]\nlater = 1\n") == []
   and early("x = [None]\ny = take('n')\ndef take(n):\n    return n\n") == [(2, 'take')], 'the check itself: a call before its def is caught, a use inside a function is not')
ok(early("try:\n    x = take('n')\n    def take(n):\n        return n\nexcept OSError:\n    pass\n") == [(2, 'take')]
   and early("if True:\n    x = take('n')\n    def take(n):\n        return n\n") == [(2, 'take')]
   and early("if False:\n    x = take('n')\ndef take(n):\n    return n\n") == [(2, 'take')]
   and early("class C:\n    a = later()\ndef later():\n    return 1\n") == [(2, 'later')]
   and early("def f(a=later):\n    return a\nlater = 1\n") == [(1, 'later')]
   and early("for i in range(2):\n    y = i\nwith open('x') as f:\n    z = f\ntry:\n    import q\nexcept ImportError as ex:\n    q = ex\nw = [k for k in (y, z, q)]\n") == [],
   '...also inside try / if blocks, class bodies and default arguments; names made by for / with / except / import are known')
ok(early("class C:\n    x = 1\n    z = x\ny = x\n") == [(4, 'x')] and early("xs = [i for i in i]\n") == [(1, 'i')] and early("f = lambda x=missing: x\n") == [(1, 'missing')]
   and early("x += 1\n") == [(1, 'x')] and early("x = 1\nx += 1\nf = lambda a=x: later\nys = [i for i in range(x)]\n") == [],
   "...a class's own names are not the module's; x += 1 reads x; a lambda's defaults and a comprehension's first source are read at once")
for name in sorted(os.listdir(FW)):
    if name.endswith('.py'):
        bad = early(open(os.path.join(FW, name)).read(), ('FRONT', '__name__', '__file__', 'const'))
        ok(not bad, '%s: nothing used at the top level before it is defined %s' % (name, bad[:5] if bad else ''))
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
