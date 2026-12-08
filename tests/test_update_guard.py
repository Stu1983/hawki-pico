"""python3 tests/test_update_guard.py - an update is only confirmed once its web pages work (firmware/app.py).

update_guard used to confirm a new version after 2 minutes with Wi-Fi: one that imported fine but whose page was
broken was then kept for good, and (on a friend's Pico) could never be updated again from that page. Now the
state API and the main page must answer 200 through the real handle(), or after 10 minutes the old version goes back.
"""
import ast, asyncio, os, sys, types

src = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'core.py')).read()
tree = ast.parse(src)
names = ('_Req', '_Resp', '_Resp2', 'web_ok', 'update_guard', '_commit', 'updater_done', 'wifi_said', 'wifi_dbg', 'wifi_try', 'wifi_err')
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


class Reset(BaseException):
    pass


clock = [0]


DBG = []  # the Wi-Fi keeper's failed tries, as it notes them


def run(handle, wifi=True, commits=None):
    # commits: what each commit() returns in turn (default: confirmed); upd.pending goes only with a confirmation
    log = []
    clock[0] = 0
    P = {'pending': True}
    seq = list(commits or [{'to': 'x'}])

    def commit():
        log.append('commit')
        r = seq.pop(0) if len(seq) > 1 else seq[0]
        if isinstance(r, dict) and 'to' in r:
            P['pending'] = False
        return r
    sys.modules['updater'] = types.SimpleNamespace(commit=commit)
    sys.modules['rollback'] = types.SimpleNamespace(undo=lambda why: log.append('undo: ' + why) or True)

    async def nap(s):
        clock[0] += s
    g = {**__import__('_phstub').STUB, 'asyncio': types.SimpleNamespace(sleep=nap, wait_for=lambda c, t: c), 'os': os, 'print': lambda *a: None,
         'mono_s': lambda: clock[0],
         'update_info': lambda fresh=False: {'pending': P['pending']}, 'wlan': types.SimpleNamespace(isconnected=lambda: wifi),
         'cfg': {'ssid': 'home'}, 'machine': types.SimpleNamespace(reset=lambda: (_ for _ in ()).throw(Reset())),
         'handle': handle, 'restart': lambda: (_ for _ in ()).throw(Reset()), 'wifi_dbg': list(DBG), 'wifi_try': [len(DBG) and 28], 'wifi_err': [None, 0], '_ff': [1, 0], 'drop_pages': lambda: None,
         'with_room': lambda f, *a: f(*a), 'sys': sys, 'gc': types.SimpleNamespace(collect=lambda: None)}
    exec(compile(ast.Module([n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name in names], []),
                 'app.py', 'exec'), g)
    um = sys.modules['updater']
    g['updater_done'] = lambda: sys.modules.__setitem__('updater', um)  # (let go and loaded again from flash, on the Pico)
    try:
        asyncio.run(g['update_guard']())
    except Reset:
        log.append('reset@%d' % clock[0])
    return log, g


async def good(r, w, kept=True):
    line = await r.read(256)
    assert line.startswith(b'GET ')
    if getattr(w, 'kept', False):  # (the kept connection's check: two requests down it, each answered)
        if not kept:
            raise NameError('kept connections broken')
        while line:
            w.write(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: keep-alive\r\n\r\n')
            w.write(b'{}')
            line = await r.read(256)
        return
    w.write(b'HTTP/1.0 200 OK\r\nContent-Type: text/html\r\nContent-Length: 5000\r\n\r\n')
    for _ in range(5):
        w.write(b'x' * 1000)
        await w.drain()


async def no_keep(r, w):  # the pages answer, but a kept connection's second request doesn't
    await good(r, w, False)


async def cut_off(r, w):  # the page file fails part-way: headers say 5000, 1024 sent
    w.write(b'HTTP/1.0 200 OK\r\nContent-Length: 5000\r\n\r\n')
    w.write(b'x' * 1024)


async def slow(r, w):  # every check stalls for its 30 s
    clock[0] += 30


async def broken(r, w):
    raise NameError('the new version broke the page')


async def err500(r, w):
    w.write(b'HTTP/1.0 500 OK\r\n\r\n')


log, g = run(good)
ok(log == ['commit'], 'pages working: the update is confirmed (%s)' % log)
log, _ = run(good, commits=[None, None, {'to': 'x'}])
ok(log == ['commit'] * 3, "upd.pending couldn't be removed twice: tried again each 10 s, confirmed the third time - never left pending (it returned, installs refused until a restart, Codex) (%s)" % log)
log, _ = run(good, commits=[None])
ok(log[-2:] == ['undo: the update could not be confirmed (its journal could not be removed)', 'reset@600'] and log.count('commit') > 40, '...never removable: the old version back after 10 minutes, said why (%d tries)' % log.count('commit'))
log, _ = run(good, commits=[{'undo': 'the old version was only partly put back (app.py): finishing it'}])
ok(log == ['commit', 'undo: the old version was only partly put back (app.py): finishing it', 'reset@120'], 'an install found not whole (a rollback cut off part-way): finished at once, restarted (it was confirmed, every backup lost, Codex) (%s)' % log)
log, _ = run(no_keep)
ok(log[:1] == ['undo: the web page of the new version is not working'], 'pages answer but kept connections fail (what browsers use): back to the old version (%s)' % log)
log, _ = run(broken)
ok(log[:1] == ['undo: the web page of the new version is not working'] and log[-1].startswith('reset'), 'page code raising: back to the old version (%s)' % log)
log, _ = run(err500)
ok(log[:1] == ['undo: the web page of the new version is not working'], 'pages answering 500: back to the old version (%s)' % log)
log, _ = run(good, wifi=False)
ok(log[:1] == ['undo: no Wi-Fi after the update'], 'no Wi-Fi for 10 minutes: back to the old version, as before (%s)' % log)
DBG[:] = [(580, 7, 2, -61, 1)]
log, _ = run(good, wifi=False)
ok(log[:1] == ['undo: no Wi-Fi after the update (28 tries; the last: 7 networks heard, 2 of them this network, status 1)'], '...and the reason says what the last failed join saw (%s)' % log)
log, _ = run(broken)
ok(log[:1] == ['undo: the web page of the new version is not working'], '...only that reason: a page fault is said as before (%s)' % log)
DBG[:] = []
log, _ = run(cut_off)
ok(log[:1] == ['undo: the web page of the new version is not working'], 'a page cut off part-way: not counted as working (%s)' % log)
log, _ = run(slow)
at = int(log[-1].split('@')[1]) if log and '@' in log[-1] else None
ok(at is not None and at <= 640, 'checks that keep stalling: still back to the old version after ~10 minutes (at %s s)' % at)
# the self-check leaves no trace: not network proof, not a page load, not counted against the connection limit
src_h = ast.unparse(next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'handle'))
ok("isinstance(w, _Resp)" in src_h and "not me" in src_h, 'handle() treats its own check without side effects')
print('all ok' if not fails else '%d FAILED' % fails)
raise SystemExit(1 if fails else 0)
