"""python3 tests/test_wifi_keeper.py - the whole Wi-Fi keeper loop (core.py wifi_keeper) run with joins that never work:
a start that never gets onto the Wi-Fi restarts, whatever its scans hear (v1.3.141's rule, tested only in pieces, never
came about on the Pico), later each time, and not under somebody using its pages."""
import ast, asyncio, json, os, sys, tempfile, types, binascii
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware', 'core.py')).read()
tree = ast.parse(src)
names = ('wifi_alive', 'wifi_task', 'wifi_at', 'wifi_beat', 'wifi_stall_due', 'WIFI_STALL_S', 'wifi_keeper', 'WIFI_SLOW_MS', 'WIFI_SLOW_RST', 'wifi_slow_n', 'wifi_slow', 'wifi_keeper_run', 'wifi_err', 'wifi_restart_check', 'wifi_broke', 'wifi_stuck_due', 'wifi_stuck_check', 'WIFI_STUCK_S', 'WIFI_FILE', 'WIFI_RST_TRIES', 'WIFI_QUIET_S', 'req_s', 'wifi_dbg', 'wifi_up_once', 'wifi_rst_prev', 'wifi_kept', 'wifi_fail', 'wifi_keep', 'wifi_said', 'hit_tail',
         'wifi_restart_due', 'wifi_try', 'wifi_joined', 'wifi_rst_blocked', 'wifi_rst_n', 'wifi_rst_next', 'note_seen', 'wifi_seen', 'SEEN_S', 'aps_of', 'best_ap', 'STICK_DB', 'pick_ap', 'keep_ap',
         'keeper_hit', 'join_wifi', 'joining', 'join', 'ap_hold', 'ap_channel', 'ap_on', 'boot_grace_over', 'leave_note', 'AP_NAME', 'AP_PASSWORD', 'setup_restart_ok', 'wifi_round', 'wifi_round_check', 'wifi_round_due', 'WIFI_ROUND_S')


async def nocheck():
    return False


class Reset(BaseException):
    pass


def drive(scan, prev=None, most=800, req=None, connect_at=None, broken=None, led_broken=None, blocked=False, slow=None, held=None, late=False):
    os.chdir(tempfile.mkdtemp())
    clock = [0]
    log = []

    async def nap(s):
        clock[0] += s + (held(clock[0]) if held else 0)  # (held: another task keeping the loop to itself)
        if clock[0] > most * 25:
            raise Reset('gave up')

    class Wlan:
        def active(self, *a):
            if broken and broken(clock[0]):
                raise OSError(5)
            return True
        def config(self, *a, **k): return None
        def scan(self): clock[0] += 2; return scan(clock[0], AP.on)
        def connect(self, *a, **k): log.append('connect')
        def disconnect(self): pass
        def isconnected(self):
            if late and clock[0] > 20 and g['wifi_dbg']:
                return True  # (the join comes just as the try is given up)
            return connect_at is not None and clock[0] >= connect_at and clock[0] < connect_at + 60
        def status(self, *a): return 1
        def ifconfig(self, *a): return ('0.0.0.0',) * 4

    class Ap:
        on = False
        def active(self, *a):
            if a: Ap.on = bool(a[0])
            return Ap.on
        def config(self, *a, **k): return None
    AP = Ap

    def restart():
        raise Reset('restart')
    g = {**__import__('_phstub').STUB, 'binascii': binascii, 'json': json, 'os': os, 'print': lambda *a: None, 'open': open,
         'asyncio': types.SimpleNamespace(sleep=nap), 'network': types.SimpleNamespace(), 'wlan': Wlan(), 'ap': Ap(),
         'led': types.SimpleNamespace(toggle=lambda: (_ for _ in ()).throw(OSError(110)) if led_broken and led_broken(clock[0]) else clock.__setitem__(0, clock[0] + (slow(clock[0]) if slow else 0)), value=lambda v: None), 'net_apply': lambda: None,
         'cfg': {'ssid': 'Home', 'pw': 'pw', 'tanks': {}}, 'save_cfg': lambda c: None, 'mono_s': lambda: clock[0], 'installing': [False],
         'BOOT': 5, 'VERSION': 'x', 'restart': restart, 'hx': lambda b: 'abcd', 'machine': types.SimpleNamespace(unique_id=lambda: b'1234'),
         'time': types.SimpleNamespace(time=lambda: 1795400000, ticks_ms=lambda: int(clock[0] * 1000) & 0x3fffffff, ticks_diff=lambda a, b: ((a - b + 0x20000000) & 0x3fffffff) - 0x20000000), 'update_info': lambda fresh=False: {'pending': False}}
    exec(compile(ast.Module([n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names
                             or isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in names for t in n.targets)], []), 'core.py', 'exec'), g)
    g['wifi_rst_prev'][0] = prev
    if blocked:
        g['installing'][0] = True
    g['net_check'] = nocheck
    g['ntp_sync'] = nocheck
    g['ntp_wait'] = [0, 0]
    g['ntp_due'] = lambda: False
    if req:
        g['mono_s'] = lambda: (g['req_s'].__setitem__(0, clock[0]) if req(clock[0]) else None) or clock[0]
    try:
        asyncio.run(g['wifi_keeper']())
    except Reset as ex:
        return ex.args[0], clock[0], g['wifi_try'][0], os.listdir('.'), (json.load(open('wifi.rst')) if os.path.exists('wifi.rst') else None), list(g['wifi_dbg'])[-3:], (json.load(open('wifi.json')) if os.path.exists('wifi.json') else None), g
    except Exception as ex:
        return 'RAISED %r' % ex, clock[0], g['wifi_try'][0]


HOME = (b'Home', b'\x01\x02\x03\x04\x05\x06', 6, -60, 5, 0)
OTHER = (b'Next', b'\x09\x02\x03\x04\x05\x06', 1, -80, 5, 0)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


N = (9, 27, 81, 400)
for name, scan in (('this network heard at every scan', lambda t, ap: [HOME, OTHER]), ('this network never heard, another is', lambda t, ap: [OTHER]),
                   ('this network heard only until the setup network comes up', lambda t, ap: [OTHER] if ap else [HOME, OTHER]), ('nothing heard at all', lambda t, ap: [])):
    r = drive(scan)
    ok(r[0] == 'restart' and r[2] == N[0] and 150 <= r[1] <= 260 and r[4] == {'boot': 5, 'tries': N[0], 'n': 1} and 'wifi.json' in r[3],
       'joins never work, %s: restarts after %d tries (%d s), the note and the record left %s' % (name, N[0], r[1], r[:3]))
for n in (1, 2, 3, 9):
    r = drive(lambda t, ap: [OTHER], prev={'n': n})
    want = N[min(n, 3)]
    ok(r[0] == 'restart' and r[2] == want and r[4]['n'] == n + 1, '...the start after %d such restart(s): only after %d tries (%d min), the count carried on %s' % (n, want, r[1] // 60, r[:3]))
r = drive(lambda t, ap: [HOME], prev={'boot': 4, 'tries': 9})
ok(r[0] == 'restart' and r[2] == N[1], "...after v1.3.141's note (no count): as after one")
r = drive(lambda t, ap: [HOME], req=lambda t: t < 600)
ok(r[0] == 'restart' and 880 <= r[1] <= 960, 'somebody using its pages for the first 10 minutes: no restart under them, then 5 quiet minutes on (%d s)' % r[1])
r = drive(lambda t, ap: [HOME], req=lambda t: True, most=200)
ok(r[0] == 'gave up', '...and never while they go on using them')
r = drive(lambda t, ap: [HOME], connect_at=100)
ok(r[0] == 'restart' and r[2] == N[3] and 2.2 * 3600 <= r[1] <= 2.7 * 3600 and r[4]['n'] == 3, 'on the Wi-Fi for a minute, then never again: %d tries (%.1f h, longer than the 2 h a stuck advert is saved after), then a restart whose note asks the longest wait of the next start too %s' % (r[2], r[1] / 3600, r[4]))
r = drive(lambda t, ap: [HOME], connect_at=100, prev={'n': 1})
ok(r[0] == 'restart' and r[2] == N[3], '...the same wait whatever the start before did')
r = drive(lambda t, ap: [], prev={'n': 3})
ok(r[0] == 'restart' and r[2] == N[3] and r[1] >= 2.2 * 3600, 'the router off for a day: a restart every %.1f h, never sooner' % (r[1] / 3600))
# the radio chip not answering (2026-12-06: the app loaded after a restart, then 30 minutes with no Wi-Fi and no light,
# nothing counted, nothing restarted): the keeper stopping on an error is counted and restarts like any failed join
r = drive(lambda t, ap: [HOME], broken=lambda t: True)
ok(r[0] == 'restart' and r[1] <= 60 and r[2] == 9 and r[4] == {'boot': 5, 'tries': 9, 'n': 1} and r[6]['why'] == 'broke' and r[6]['err'] == 'OSError(5)' and r[6]['errs'] == 3,
   'the radio refusing to be switched on, every time: restarts after 3 goes (%d s), the error on record (%s x%s)' % (r[1], r[6] and r[6]['err'], r[6] and r[6]['errs']))
r = drive(lambda t, ap: [HOME], broken=lambda t: True, prev={'n': 1})
ok(r[0] == 'restart' and r[2] == 27 and 80 <= r[1] <= 200 and r[4]['n'] == 2, '...the start after such a restart: after 9 goes (%d s); then 27, then 134: spaced out like any other' % r[1])
r = drive(lambda t, ap: [HOME], broken=lambda t: True, prev={'n': 3})
ok(r[0] == 'restart' and r[2] >= 400 and 1200 <= r[1] <= 1500, '...a radio dead for good: every %d min in the end' % (r[1] // 60))
r = drive(lambda t, ap: [HOME], led_broken=lambda t: True)
ok(r[0] == 'restart' and r[6]['err'] == 'OSError(110)' and r[1] <= 120, 'the LED (on the radio chip) raising in the middle of a try: counted and restarted the same (%d s, %d tries)' % (r[1], r[2]))
r = drive(lambda t, ap: [HOME], broken=lambda t: t < 5, connect_at=40, most=30)
ok(r[0] == 'gave up' and r[7]['wifi_err'][1] == 1 and r[7]['wifi_up_once'][0] and 'wifi.rst' not in r[3], 'one error, then the radio answers and it joins: the keeper carries on, no restart')
r = drive(lambda t, ap: [HOME], broken=lambda t: True, req=lambda t: t < 600)
ok(r[0] == 'restart' and 880 <= r[1] <= 960, '...never under somebody using its pages: 5 quiet minutes first (%d s)' % r[1])
r = drive(lambda t, ap: [HOME], broken=lambda t: True, blocked=True, most=100)
ok(r[0] == 'gave up' and r[7]['wifi_err'][1] > 50, '...nor during an install: the keeper goes on trying every 10 s')
ok('the Wi-Fi keeper stopped' in r[7]['wifi_said']() and 'OSError(5)' in r[7]['wifi_said'](), "...and the update check's reason says so: %s" % r[7]['wifi_said']())
os.chdir(tempfile.mkdtemp())
os.mkdir('wifi.rst')  # (the note cannot be written)
g9 = dict(drive(lambda t, ap: [HOME], most=1)[7])
os.chdir(os.path.dirname(os.path.abspath('wifi.rst')))
writes = []
g9['wifi_restart_check'].__globals__.update(wifi_try=[900], wifi_up_once=[False], wifi_keep=lambda why=None: writes.append(why), leave_note=lambda *a: False, restart=lambda: writes.append('RESTART'), req_s=[None])
for _ in range(50):
    g9['wifi_restart_check']('broke')
ok(writes == [], 'the note that spaces the restarts cannot be written: no restart, and the record is not written at every try either (Codex)')
ks = src[src.index('async def wifi_keeper():'):src.index('async def wifi_keeper_run():')]
ok(ks.count("try:  # (a print that fails here") == 1 and 'wifi_broke(ex)' in ks[ks.index("except Exception as ex:"):ks.index('except BaseException')], 'the keeper: a print failing in its handler still reaches wifi_broke (Codex: it ended the task for good)')
wk = src[src.index('def wifi_keep('):src.index('def wifi_said')]
ok("try:  # (its print failing too must not stop the restart" in wk, '...and wifi_keep\'s, inside every Wi-Fi restart (Codex: zero restarts)')
kp = src[src.index('async def keep(fn, name):'):src.index('async def keep(fn, name):') + 900]
ok("try:  # (never the reason a task is gone for good)" in kp, '...and the task restarter\'s own print the same')
kb = ks[ks.index('except BaseException'):ks.index('await asyncio.sleep(10)')] if 'except BaseException' in ks else ''
ok('except Exception as ex:' in ks and 'wifi_broke(ex)' in ks and 'await asyncio.sleep(10)' in ks and ks.index('except Exception') < ks.index('except BaseException')
   and kb.rstrip().endswith('raise') and kb.count('wifi_err[0] =') == 1, 'the keeper: every error caught here (not left to the task restarter and its growing waits)')

# a radio that answers, but takes many seconds over every call (2026-12-06, on record: 2 tries in 20 minutes, no error)
r = drive(lambda t, ap: [HOME], slow=lambda t: 30)
ok(r[0] == 'restart' and r[2] == 1 and 20 < r[1] <= 100 and r[4] == {'boot': 5, 'tries': 1, 'n': 1} and r[6]['why'] == 'slow' and r[6]['slow'] == 1,
   'every look at the radio taking 30 s: the first try given up and the Pico restarted (%d s, %d try), the record says slow' % (r[1], r[2]))
r = drive(lambda t, ap: [HOME], slow=lambda t: 30, prev={'n': 2})
ok(r[0] == 'restart' and r[4]['n'] == 3 and r[1] <= 100, '...again at the start after two such restarts')
r = drive(lambda t, ap: [HOME], slow=lambda t: 30, prev={'n': 3}, most=2000)
ok(r[0] == 'restart' and r[6]['why'] == 'restart' and r[2] >= 400, '...after three in a row no more for slowness: the spaced-out rule only (%d tries, %d min)' % (r[2], r[1] // 60))
r = drive(lambda t, ap: [HOME], slow=lambda t: 30, blocked=True, most=40)
ok(r[0] == 'gave up', '...never during an install or an unconfirmed update\'s later starts')
r = drive(lambda t, ap: [HOME], slow=lambda t: 30, req=lambda t: t < 600)
ok(r[0] == 'restart' and 880 <= r[1] <= 1000 and r[6]['why'] == 'slow', '...nor under somebody using its pages (Codex): 5 quiet minutes first (%d s)' % r[1])
r = drive(lambda t, ap: [HOME], slow=lambda t: 30 if 200 < t < 400 else 0, connect_at=100)
ok(r[0] == 'restart' and r[6]['why'] == 'slow' and r[6]['slow'] == 2 and 200 < r[1] < 420, 'a Pico that was on the Wi-Fi, lost it, and whose radio then goes slow: the second slow try in a row restarts it (%d s)' % r[1])
r = drive(lambda t, ap: [HOME], slow=lambda t: 30 if 200 < t < 250 else 0, connect_at=100, most=60)
ok(r[0] == 'gave up' and r[7]['wifi_slow_n'][0] == 0, '...one slow try and then ordinary ones: no restart, the count cleared')
r = drive(lambda t, ap: [HOME], slow=lambda t: 0.5)
ok(r[0] == 'restart' and r[6]['why'] == 'restart' and r[2] == 9, 'a radio merely sluggish (half a second a look, 10 s a try): not slow by this rule; the ordinary 9 tries (%d s)' % r[1])
r = drive(lambda t, ap: [HOME], held=lambda t: 59 if t < 300 else 0)
ok(r[0] == 'restart' and r[6]['why'] == 'restart' and r[6]['slow'] == 0, 'another task holding the loop for a minute at a time while the radio answers at once (Codex): not the radio, no restart for slowness (%s)' % (r[6]['why'],))
r = drive(lambda t, ap: [HOME], slow=lambda t: 30, late=True, most=3)
ok(r[0] == 'gave up' and r[7]['wifi_up_once'][0] and 'wifi.rst' not in r[3], 'a slow try, and the join there after all when looked at once more (Codex): no restart, joined')


# whatever the reason: 20 minutes up, never on the Wi-Fi, hardly a try counted -> the keeper is not running
g = drive(lambda t, ap: [HOME], most=1)[7]
due = g['wifi_stuck_due']
S = g['WIFI_STUCK_S']
ok(S == 1200 and due(S, False, 0, 'Home', None) and due(S + 5000, False, 9, 'Home', 400), 'stuck: %d s up, never joined, under 10 tries' % S)
ok(not due(S - 1, False, 0, 'Home', None), '...not before')
ok(not due(S, True, 0, 'Home', None), '...not once it has been on the Wi-Fi this start (a lost connection: the keeper\'s own rule)')
ok(not due(S, False, 10, 'Home', None) and not due(S * 5, False, 57, 'Home', None), '...not a keeper that is trying (3 tries a minute: its own rule restarts it)')
ok(not due(S, False, 0, '', None) and not due(S, False, 0, None, None), '...not a Pico with no Wi-Fi set up (the setup network is all it has)')
ok(not due(S, False, 0, 'Home', 10) and not due(S, False, 0, 'Home', 299) and due(S, False, 0, 'Home', 300), '...not within 5 minutes of somebody using its pages')


class Stop(BaseException):
    pass


def stuck_check(up, tries=0, blocked=False, joining=False, note_ok=True, still=0, prev=None):
    os.chdir(tempfile.mkdtemp())
    g2 = dict(g)
    exec(compile(ast.Module([n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in ('wifi_stuck_check', 'wifi_stuck_due', 'wifi_stall_due', 'wifi_keep', 'wifi_rst_n', 'wifi_rst_next', 'wifi_alive')], []), 'core.py', 'exec'), g2)
    g2.update(mono_s=lambda: up, wifi_try=[tries], wifi_up_once=[False], req_s=[None], wifi_rst_prev=[prev], wifi_beat=[up - still, 3], wifi_dbg=[], wifi_err=[None, 0],
              wifi_rst_blocked=lambda: blocked, joining=lambda: joining, restart=lambda: (_ for _ in ()).throw(Stop()),
              leave_note=(g['leave_note'] if note_ok else lambda *a: False))
    try:
        g2['wifi_stuck_check']()
    except Stop:
        return 'restart', json.load(open('wifi.rst')), json.load(open('wifi.json'))['why']
    return None, os.listdir('.')


# v1.3.224: the keeper not moving for WIFI_STALL_S (2026-12-09 boot 679: try 2 counted, then 19 minutes of nothing)
r = stuck_check(200, tries=2, still=130)
ok(r == ('restart', {'boot': 5, 'tries': 2, 'n': 1}, 'stalled'), 'the keeper still for 130 s, never on the Wi-Fi: restarted, the note left, the record says why %s' % (r,))
wj = json.load(open('wifi.json'))
ok(wj.get('alive') is None, '...whether the keeper\'s task is alive: not known here (no task) (%s)' % wj.get('alive'))
ok(wj.get('step') == 3 and wj.get('still') == 130, '...the step it stopped at and for how long on record (%s, %s)' % (wj.get('step'), wj.get('still')))
ok(stuck_check(200, tries=2, still=100)[0] is None, '...not after 100 s (every step of a try moves it within seconds)')
ok(stuck_check(200, still=130, blocked=True)[0] is None and stuck_check(200, still=130, joining=True)[0] is None
   and stuck_check(200, still=130, prev={'n': 3})[0] is None, '...not during an install, the setup screen joining, nor after WIFI_SLOW_RST restarts in a row (the 20-minute rule after that)')
r = stuck_check(1300, still=1300, prev={'n': 3})
ok(r[0] == 'restart' and r[2] == 'stuck', '...and that 20-minute rule still there behind it (%s)' % (r,))
r = stuck_check(1300)
ok(r == ('restart', {'boot': 5, 'tries': 0, 'n': 1}, 'stuck'), 'the main loop\'s check, 21 minutes up with nothing tried: the record kept, the note left, a restart %s' % (r,))
ok(stuck_check(600)[0] is None and stuck_check(1300, tries=40)[0] is None, '...not at 10 minutes, not with a keeper that is trying')
ok(stuck_check(1300, blocked=True)[0] is None and stuck_check(1300, joining=True)[0] is None, '...not during an install or an unconfirmed update\'s later starts, nor while the setup screen is joining')
ok(stuck_check(1300, note_ok=False)[0] is None, '...and no note, no restart')
ml = src[src.index('async def main():'):src.index('if wd_prev:')]
ok('wifi_stuck_check()' in ml and ml.index('wifi_stuck_check()') > ml.index('beat[0] = (beat[0] + 1)') and 'except Exception' in ml[ml.index('wifi_stuck_check()'):], 'asked by the main loop every minute, an error in it never stopping the loop')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware'))
import listen
ok(N[3] * 20 > listen.STUCK + 600, 'the longest wait is longer than listen.STUCK (%d s): the save-anyway rule for an advert that never changes still gets its turn between restarts' % listen.STUCK)
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
