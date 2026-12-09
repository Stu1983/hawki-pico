"""python3 tests/test_wifi_round.py - v1.3.179: a keeper's try that has spent 60 s or more inside the radio's calls (the
radio ill: each call slow but back soon enough to keep the watchdogs fed) restarts at once. Only the calls are timed:
other tasks holding the loop up never count. 2026-12-07 boot 506: the second try sat 20 minutes and only the 20-minute
stuck rule restarted it."""
import ast, asyncio, json, os, sys, tempfile, types, binascii
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware', 'core.py')).read()
tree = ast.parse(src)
names = ('wifi_alive', 'wifi_task', 'wifi_at', 'wifi_beat', 'wifi_stall_due', 'WIFI_STALL_S', 'wifi_keeper', 'WIFI_SLOW_MS', 'WIFI_SLOW_RST', 'wifi_slow_n', 'wifi_slow', 'wifi_keeper_run', 'wifi_err', 'wifi_restart_check', 'wifi_broke', 'wifi_stuck_due', 'wifi_stuck_check', 'WIFI_STUCK_S', 'WIFI_FILE', 'WIFI_RST_TRIES', 'WIFI_QUIET_S', 'req_s', 'wifi_dbg', 'wifi_up_once', 'wifi_rst_prev', 'wifi_kept', 'wifi_fail', 'wifi_keep', 'wifi_said', 'hit_tail',
         'wifi_restart_due', 'wifi_try', 'wifi_joined', 'wifi_rst_blocked', 'wifi_rst_n', 'wifi_rst_next', 'note_seen', 'wifi_seen', 'SEEN_S', 'aps_of', 'best_ap', 'STICK_DB', 'pick_ap', 'keep_ap',
         'keeper_hit', 'join_wifi', 'joining', 'join', 'ap_hold', 'ap_channel', 'ap_on', 'boot_grace_over', 'leave_note', 'AP_NAME', 'AP_PASSWORD', 'setup_restart_ok',
         'WIFI_ROUND_S', 'wifi_round', 'wifi_round_due', 'wifi_round_check')
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


class Reset(BaseException):
    pass


async def nocheck():
    return False


HOME = (b'Home', b'\x01\x02\x03\x04\x05\x06', 6, -60, 5, 0)


def drive(scan_s, prev=None, req=None, connect_at=None, most=3600, raise_at=None, blocked=False, held=0, look_s=0, stall_at=None):
    """The keeper, and the main loop's minute check every 60 s of the clock between the keeper's awaits (never inside a
    call: on the Pico a call into the radio holds everything up). held: another task's seconds at every await."""
    os.chdir(tempfile.mkdtemp())
    clock = [0.0]
    nxt = [60.0]
    how = []

    def tick(dt):
        clock[0] += dt
        if clock[0] > most:
            raise Reset('gave up')

    async def nap(s):
        if stall_at is not None and clock[0] >= stall_at and g['wifi_try'][0] >= 2:
            while True:  # (this await never comes back: the rest of the loop goes on turning)
                tick(60)
                nxt[0] += 60
                g['wifi_round_check']()
                g['wifi_stuck_check']()
        tick(s + held)
        while nxt[0] <= clock[0]:  # (the main loop's minute check: only when the keeper lets the loop go)
            nxt[0] += 60
            g['wifi_round_check']()
            g['wifi_stuck_check']()

    class Wlan:
        def active(self, *a): return True
        def config(self, *a, **k): return None
        def scan(self):
            if raise_at is not None and raise_at[0] <= clock[0] < raise_at[1]:
                raise_at[1] = -1
                raise RuntimeError('radio said no')
            tick(scan_s(clock[0]))
            return [HOME]
        def connect(self, *a, **k): pass
        def disconnect(self): pass
        def isconnected(self):
            tick(look_s)
            return connect_at is not None and clock[0] >= connect_at
        def status(self, *a): return -1
        def ifconfig(self, *a): return ('0.0.0.0',) * 4

    class Ap:
        on = False
        def active(self, *a):
            if a: Ap.on = bool(a[0])
            return Ap.on
        def config(self, *a, **k): return None

    def restart():
        how.append('restart')
        raise Reset('restart')

    g = {**__import__('_phstub').STUB, 'binascii': binascii, 'json': json, 'os': os, 'print': lambda *a: None, 'open': open,
         'asyncio': types.SimpleNamespace(sleep=nap), 'network': types.SimpleNamespace(), 'wlan': Wlan(), 'ap': Ap(),
         'led': types.SimpleNamespace(toggle=lambda: None, value=lambda v: None), 'net_apply': lambda: None,
         'cfg': {'ssid': 'Home', 'pw': 'pw', 'tanks': {}}, 'save_cfg': lambda c: None, 'mono_s': lambda: int(clock[0]), 'installing': [blocked],
         'BOOT': 5, 'VERSION': 'x', 'restart': restart, 'hx': lambda b: 'abcd',
         'machine': types.SimpleNamespace(unique_id=lambda: b'1234'),
         'time': types.SimpleNamespace(time=lambda: 1795400000, ticks_ms=lambda: int(clock[0] * 1000) & 0x3fffffff, ticks_diff=lambda a, b: ((a - b + 0x20000000) & 0x3fffffff) - 0x20000000), 'update_info': lambda fresh=False: {'pending': False}}
    exec(compile(ast.Module([n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names
                             or isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in names for t in n.targets)], []), 'core.py', 'exec'), g)
    g['wifi_rst_prev'][0] = prev
    g['net_check'] = nocheck
    g['ntp_sync'] = nocheck
    g['ntp_wait'] = [0, 0]
    g['ntp_due'] = lambda: False
    if req:
        g['req_s'][0] = 0
        g['mono_s'] = lambda: (g['req_s'].__setitem__(0, int(clock[0])) if req(clock[0]) else None) or int(clock[0])
    try:
        asyncio.run(g['wifi_keeper']())
    except Reset as ex:
        rst = json.load(open('wifi.rst')) if os.path.exists('wifi.rst') else None
        wj = json.load(open('wifi.json')) if os.path.exists('wifi.json') else None
        return ex.args[0], clock[0], how, rst, wj, g
    return 'ended', clock[0], how, None, None, g


ill = lambda t: 2 if t < 10 else 600  # (the first scan ordinary, every one after it ten minutes inside the radio)
r = drive(ill)
ok(r[0] == 'restart' and r[4]['why'] == 'slow try' and r[1] <= 660, 'the second try sitting 10 min inside the radio: restarted as soon as the call is back (%d s; was the 20-minute rule), the record says why' % r[1])
ok(r[3] == {'boot': 5, 'tries': 2, 'n': 1}, 'the note spaces it out: %s' % r[3])
r = drive(lambda t: 2 if t < 10 else 40)
ok(r[0] == 'restart' and r[4]['why'] == 'slow try', 'two calls of 40 s in one try (each under the 60 s radio watchdog rule): restarted (%s at %d s)' % (r[0], r[1]))
r = drive(lambda t: 2 if t < 10 else 2, look_s=3)
ok(r[4] and r[4]['why'] == 'slow' and r[0] == 'restart', 'slow looks: wifi_slow\'s rule as before (%s)' % (r[4] and r[4]['why']))
r = drive(lambda t: 2)
ok(r[0] == 'restart' and r[4]['why'] != 'slow try', 'ordinary tries (joins failing): never this rule, the usual one after its tries (%s at %d s, %s)' % (r[0], r[1], r[4]['why']))
r = drive(lambda t: 2, held=3, most=2000)
ok(r[4] is None or r[4]['why'] != 'slow try', 'other tasks holding the loop 3 s at every await (Codex): never counted, never this rule (%s)' % (r[4] and r[4]['why']))
r = drive(lambda t: 2, stall_at=20)
ok(r[0] == 'restart' and r[4]['why'] == 'stalled' and 140 <= r[1] <= 200, 'v1.3.224: the keeper\'s await never coming back on its second try (2026-12-09 boot 679: 19 minutes): the main loop restarts it %d s in (was 20 minutes)' % r[1])
ok(r[3] == {'boot': 5, 'tries': 2, 'n': 1} and r[4]['step'] == 8 and r[4]['still'] >= 120, '...the note spaces it out, the record says where it stopped (step %s, %s s)' % (r[4]['step'], r[4]['still']))
ok(src.count('wifi_at(41)\n                on = wlan.isconnected()\n                wifi_at(42)') == 1, 'v1.3.227: the look marked on both sides (boot 744: stopped at 4 with the main loop turning)')
ok(src.count('wifi_at(8)\n                await asyncio.sleep(0.5)') == 1 and src.count('wifi_at(9)\n            await asyncio.sleep(0.5)') == 1,
   '...each of the keeper\'s half-second sleeps marked just before it: a look that never comes back stays at 4 (boot 726), a sleep at 8/9')
r = drive(lambda t: 2, stall_at=20, connect_at=10, most=900)
ok(r[0] == 'gave up', '...never once it has been on the Wi-Fi this start')
r = drive(lambda t: 2, held=8, most=2000)
ok(r[4] is None or r[4]['why'] != 'stalled', '...nor other tasks holding the loop 8 s at every await: the keeper still moves (%s)' % (r[4] and r[4]['why']))
r = drive(lambda t: 2, connect_at=30, most=900)
ok(r[0] == 'gave up', 'on the Wi-Fi: nothing restarts it')
r = drive(ill, prev={'n': 3}, most=1500)
ok(r[4] is None or r[4]['why'] != 'slow try', 'after WIFI_SLOW_RST starts in a row restarted for the Wi-Fi: left to the slower rules (%s)' % (r[4] and r[4]['why']))
r = drive(ill, req=lambda t: t < 1300, most=1500)
ok(r[4] is None or r[4]['why'] != 'slow try', 'somebody using its pages: not under them (%s)' % (r[4] and r[4]['why']))
r = drive(ill, blocked=True, most=1500)
ok(r[4] is None or r[4]['why'] != 'slow try', 'an install under way: never (%s)' % (r[4] and r[4]['why']))
r = drive(lambda t: 2, raise_at=[5, 10 ** 9], most=200)
ok(r[5]['wifi_round'][0] is None or r[0] != 'restart' or r[4]['why'] != 'slow try', 'a keeper error part-way through a try: the try counts as over')
ok(src.count('wifi_round[0] = 0') == 1 and src.count('wifi_round[0] = None') == 4, 'begun when a try begins; cleared after it (and the setup network\'s scan), when it joins, and when the keeper errs')
kr = src.split('async def wifi_keeper_run(')[1].split('\n\n\n')[0]
ok(kr.index('wifi_round_check()') < kr.rindex('wifi_round[0] = None'), 'the keeper asks the rule itself before clearing (a long call holds the main loop up too: Codex)')
ml = src[src.index('wifi_stuck_check()\n        except'):]
ok('wifi_round_check()' in ml[:400] and 'except Exception' in ml[ml.index('wifi_round_check()'):][:120], 'asked by the main loop every minute, an error in it never stopping the loop')
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
