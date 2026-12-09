"""python3 tests/test_watchdog.py - the hardware watchdog and the record of what was under way when it fired
(firmware/app.py ph_*, wd_read, wd_feed, freeze_note), against a fake chip."""
import ast, json, os, sys, tempfile
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


class Mem(dict):
    def __getitem__(self, k):
        return self.get(k, 0)


class Machine:
    WDT_RESET, PWRON_RESET = 3, 1

    def __init__(self, cause=1):
        self.mem32, self.cause = Mem(), cause

    def reset_cause(self):
        return self.cause


class WDT:
    def __init__(self):
        self.fed = 0

    def feed(self):
        self.fed += 1


src = open(os.path.join(FW, 'core.py')).read() + '\n' + open(os.path.join(FW, 'alerting.py')).read()  # (the warnings: alerting.py since v1.3.239)
src += '\n' + open(os.path.join(FW, 'webreq.py')).read()  # (and the request handler: webreq.py since v1.3.107)
names = ('ph_write', 'ph_on', 'ph_off', 'ph_planned', 'wd_read', 'wd_feed', 'freezes', 'freeze_note', 'freeze_n', 'freeze_save', 'freeze_date')
consts = ('PH', 'WD_SCR', 'ph_n', 'wq', 'ph_last', 'ph_armed', 'WD_HOLD_S', 'WD_MINUTES', 'wd_hw', 'wd_free', 'wh', 'FREEZE_FILE', 'WD_RADIO', 'WD_RADIO_S')
keep = [n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name in names
        or isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in consts for t in n.targets)]
os.chdir(tempfile.mkdtemp())


def load(machine, impl='Raspberry Pi Pico 2 W with RP2350', early=False):
    g = {'machine': machine, 'json': json, 'os': os, 'time': type('T', (), {'time': staticmethod(__import__('time').time), 'ticks_ms': staticmethod(lambda: 30500)}), 'wd_prev': None, 'freeze_last': [None], 'mono_s': lambda: 30, 'sys': type('s', (), {'implementation': type('i', (), {'_machine': impl})}),
         'beat': [0], 'wd_hold': [0], 'WD_EARLY': bool(early), 'WD_WAS': early if isinstance(early, tuple) else None}  # (early: app.py has the chip's watchdog on from its first line)
    exec(compile(ast.Module(keep, []), 'app.py', 'exec'), g)
    return g


m = Machine()
g = load(m)
g['ph_armed'][0] = 0x8000  # (as wd_start does)
S0 = g['WD_SCR']
ok(S0 == 0x400d800c and load(Machine(), 'Raspberry Pi Pico W with RP2040')['WD_SCR'] == 0x4005800c, 'scratch registers: RP2350 and RP2040')
ok(g['wd_read']() is None, 'a power-on start: no freeze')
g['ph_on'](10)
g['ph_on'](1)
g['ph_on'](10)
g['ph_off'](10)
ok(m.mem32[S0] == 0x4B000000 | 10 << 16 | 0x8000 | (1 << 1) | (1 << 10), 'steps under way kept as bits (two web pages, one done), the last one begun: %x' % m.mem32[S0])
m.mem32[S0 + 4] = 1795757000
m.cause = Machine.WDT_RESET
g2 = load(m)
f = g2['wd_read']()
ok(f == {'at': 1795757000, 'last': 'web page', 'busy': ['Bluetooth connection', 'web page'], 'soft': False},
   'after the watchdog fired: when, and what was under way: %s' % f)
g['ph_off'](1)
g['ph_off'](10)
g['ph_planned']()
ok(load(m)['wd_read']() is None, 'a planned restart (restart(), or the app stopped for the rescue server): no freeze')
g['ph_planned'](0xFD)
f = load(m)['wd_read']()
ok(f and f['soft'] and f['busy'] == [], "the main loop's own 10-minute check: a freeze too, said to be the software")
m.mem32[S0] = 0x12345678
ok(load(m)['wd_read']() is None, 'registers never written by the app (another firmware, the boot ROM): no freeze')
g0 = load(m)
g0['ph_on'](0)
ok(load(m)['wd_read']() is None, 'a restart before the watchdog was on (a crash while starting, then the rescue server): no freeze')
m.mem32[S0], m.mem32[S0 + 4] = 0x4B000000 | 0xFF << 16 | 0x8000, 0
f = load(m)['wd_read']()
ok(f == {'at': None, 'last': None, 'busy': [], 'soft': False}, 'a freeze before the clock was set: time unknown')

# the feeding: every second from a hard timer, while the main loop beats
g = load(Machine())
w = WDT()
g['wd_feed'](None)
ok(w.fed == 0, 'no watchdog started: nothing to feed')
g['wd_hw'][0] = w
for s in range(1200):
    if s % 30 == 0:
        g['beat'][0] += 1
    g['wd_feed'](None)
ok(w.fed == 1200, 'the main loop beating: fed every second (%d)' % w.fed)
for s in range(700):
    g['wd_feed'](None)
ok(w.fed == 1200 + 570, 'stuck (the last beat 29 s before): fed until 10 minutes after it, then not (the chip resets 8 s later): %d' % (w.fed - 1200))
g['beat'][0] += 1
g['wd_feed'](None)
ok(w.fed == 1200 + 571, 'beating again: fed again')
g['wd_hold'][0] = 1
n0 = w.fed
for s in range(2000):
    g['wd_feed'](None)
ok(w.fed - n0 == 2000, 'a long job on purpose: fed on (2000 s)')
for s in range(6000):
    g['wd_feed'](None)
ok(w.fed - n0 == 7199, 'but up to 2 hours, not for ever (a hold never let go): %d' % (w.fed - n0))
g['wd_free'][0] = True
n0 = w.fed
for s in range(100):
    g['wd_feed'](None)
ok(w.fed - n0 == 100, 'the app stopped (main.py runs the rescue server): fed for good')

# a freeze while starting (v1.3.121: app.py has the watchdog on before the app is loaded, keeps what the last start left
# in the registers (wd_was) and writes 0x4BFC8000 for this one)
def after(was, now=0x4BFC8000):
    m = Machine(cause=Machine.WDT_RESET)
    m.mem32[S0], m.mem32[S0 + 4] = now, 0
    return load(m, early=was)['wd_read']()


r = after((0x4BFC8000, 0))
ok(r == {'at': None, 'last': 'starting up', 'busy': [], 'soft': False}, 'the last start was restarted by the watchdog before the app was loaded: on record as starting up (%s)' % r)
ok(after((0x4BFE0000, 1796500000)) is None, "a planned restart is no freeze, though this start's own note (starting up, watched) is in the register by now")
r = after((0x4B000000 | 10 << 16 | 0x8000 | 1 << 10, 1796500000))
ok(r == {'at': 1796500000, 'last': 'web page', 'busy': ['web page'], 'soft': False}, "a freeze while running: what the LAST start left, not this start's note (%s)" % r)
ok(after((0, 0)) is None, 'after a power cut (the registers empty): no freeze')
g = load(Machine(), early=(0, 0))
g['ph_write']()
ok(g['machine'].mem32[S0] == 0x4BFC8000, "the app's first note of its own, watched from the start: still starting up, still watched")
g['ph_on'](3)
r = after((g['machine'].mem32[S0], 0))
ok(r and r['last'] == 'Wi-Fi join' and r['busy'] == ['Wi-Fi join'], "a freeze in a step begun before the app's own watchdog was on: on record with the step (%s)" % r)
g = load(Machine())
g['ph_write']()
g['ph_on'](3)
m2 = Machine(cause=Machine.WDT_RESET)
m2.mem32[S0] = g['machine'].mem32[S0]
ok(load(m2)['wd_read']() is None and g['ph_last'] == [3], 'not watched from the start (an older app.py): as before, no freeze claimed')

# a call into the radio that never comes back: the feeding stops after WD_RADIO_S, whatever the beat or a hold says
def radio(k, hold=0, beating=True, secs=200, off_at=None):
    g = load(Machine())
    w = g['wd_hw'][0] = WDT()
    g['wd_hold'][0] = hold
    g['ph_on'](k)
    for s in range(secs):
        if beating and s % 30 == 0:
            g['beat'][0] += 1
        if s == off_at:
            g['ph_off'](k)
        g['wd_feed'](None)
    return w.fed, g


R = load(Machine())['WD_RADIO_S']
ok(load(Machine())['WD_RADIO'] == (0, 2, 3) and [load(Machine())['PH'][k] for k in (0, 2, 3)] == ['Bluetooth scan', 'Wi-Fi scan', 'Wi-Fi join'] and 20 <= R <= 120,
   'the radio calls watched: the Bluetooth scan, a Wi-Fi scan, a Wi-Fi join; %d s each at most (a Wi-Fi scan gives up after 10)' % R)
for k in (0, 2, 3):
    ok(radio(k)[0] == R - 1, '%s never coming back: fed for %d s, then no more (the chip restarts 8 s on)' % (load(Machine())['PH'][k], R - 1))
ok(radio(2, hold=1)[0] == R - 1, '...a long job holding the watchdog (an install, a maintenance script) changes nothing: the call is stuck all the same')
ok(radio(2, beating=False)[0] == R - 1, '...nor does it wait for the main loop\'s 10 minutes')
for k in (1, 4, 5, 6, 10, 12):
    ok(radio(k, secs=400)[0] == 400, '%s under way for 400 s with the loop beating: fed throughout (not a single call into the radio)' % load(Machine())['PH'][k])
fed, g = radio(2, secs=300, off_at=R - 2)
ok(fed == 300 and g['wq'][0] == 0, 'a scan that comes back just in time: fed on, and the count starts again')
g = load(Machine())
w = g['wd_hw'][0] = WDT()
for s in range(3000):  # scan 12 s, join call 1 s, 20 s between (the keeper's round while the Wi-Fi is away), for 50 minutes
    r = s % 33
    if r == 0:
        g['beat'][0] += 1
        g['ph_on'](2)
    if r == 12:
        g['ph_off'](2)
        g['ph_on'](3)
    if r == 13:
        g['ph_off'](3)
    g['wd_feed'](None)
ok(w.fed == 3000, 'the keeper trying to join for 50 minutes (a 12 s scan, the join call, every 33 s): never starved')
g = load(Machine())
w = g['wd_hw'][0] = WDT()
for s in range(600):  # (Codex: scans asked for one after another, each back between two ticks of the timer, which
    g['ph_on'](2)     # therefore never sees the radio idle)
    g['beat'][0] += s % 15 == 0
    g['wd_feed'](None)
    g['wd_feed'](None)
    g['ph_off'](2)
ok(w.fed == 1200 and g['wq'][0] == 0, 'scan after scan for 20 minutes, each one back within 2 s and the next begun at once: never starved')
g = load(Machine())
w = g['wd_hw'][0] = WDT()
g['ph_on'](0)
g['ph_on'](2)
for s in range(R - 5):
    g['wd_feed'](None)
g['ph_off'](0)
for s in range(20):
    g['wd_feed'](None)
ok(w.fed == R - 1, 'two radio calls under way, one done: the other still counts from where it was')
g = load(Machine())
w = g['wd_hw'][0] = WDT()
g['wd_free'][0] = True
g['ph_on'](2)
for s in range(300):
    g['wd_feed'](None)
ok(w.fed == 300, 'the app stopped (the rescue server running): fed for good, as before')
m3 = Machine()
g = load(m3)
g['ph_armed'][0] = 0x8000
g['ph_on'](2)
m3.cause = Machine.WDT_RESET
f = load(m3)['wd_read']()
ok(f and f['last'] == 'Wi-Fi scan' and f['busy'] == ['Wi-Fi scan'] and not f['soft'], 'and the next start has it on record as a freeze in the Wi-Fi scan (%s)' % f)
import re as _re
_fd = src[src.index('def wd_feed('):src.index('def wd_start(')]
ok('ph_n[0] or ph_n[2] or ph_n[3]' in _fd and not _re.search(r"\bfor\b|\bin WD_RADIO|\[.*for|\(.*,.*\)\s*$", _fd), 'wd_feed (an interrupt): the three steps written out, no loop, nothing built')
for call, k in (('nets = wlan.scan()', 2), ('wlan.connect(ssid, pw', 3), ('ble.gap_scan(', 0)):
    for h in _re.finditer(_re.escape(call), src):
        seg = src[h.start() - 260:h.start()]
        ok('ph_on(%d)' % k in seg and 'await' not in seg[seg.rindex('ph_on(%d)' % k):], 'every %s is marked step %d, with nothing awaited between' % (call, k))

# the record
g = load(Machine())
ok(g['freezes']() == [], 'nothing on record yet')
for i in range(12):
    g['freeze_note']({'at': i})
ok([x['at'] for x in g['freezes']()] == list(range(2, 12)), 'the last 10 kept')
ok(g['freeze_n'](g['freezes']()) == 12, 'and all 12 counted, not stopped at 10 (9 Dec: nine freezes hidden behind a 10)')
json.dump([{'at': None, 'busy': ['Wi-Fi scan']}] * 10, open('freeze.json', 'w'))  # (a record from before the count)
ok(g['freeze_n'](g['freezes']()) == 10, 'an older record: its length')
p = {'at': None, 'busy': ['Wi-Fi scan'], 'last': 'Wi-Fi scan', 'soft': False}
g['freeze_note'](p)
ok(p['n'] == 11 and g['freeze_n'](g['freezes']()) == 11 and len(g['freezes']()) == 10, 'its next freeze: 11, the count in the same write as the entry')
g['wd_prev'] = p
import time as _t
g['freeze_date']()
v = g['freezes']()
ok(abs(v[-1].get('rs', 0) - (_t.time() - 30)) < 3 and g['freeze_last'][0] is not None and g['freeze_last'][0]['rs'] == v[-1]['rs'], 'dated once the clock is set: when this start began (now less its time up)')
r0 = v[-1]['rs']; g['mono_s'] = lambda: 99; g['freeze_date']()
ok(g['freezes']()[-1]['rs'] == r0, 'once only')
p2 = dict(p, n=g['freezes']()[-1]['n']); p2.pop('rs', None); g['wd_prev'] = p2; os.mkdir('freeze.json.new')  # (the new file can't be written)
g['freeze_date'](); ok('rs' not in p2 and g['freezes']()[-1]['rs'] == r0 and g['freeze_n'](g['freezes']()) == 11, 'a write that fails: the record and count as they were, and tried again later (Codex)')
os.rmdir('freeze.json.new'); g['freeze_date'](); ok('rs' in p2, '...and saved the next time')
q = {'at': 1795757000, 'n': 12}; g['wd_prev'] = q; g['freeze_date'](); ok('rs' not in q, 'a freeze with its own time: left as it is')
json.dump([{'n': 'x'}, {'n': 1}], open('freeze.json', 'w')); ok(g['freeze_n'](g['freezes']()) == 2, 'a count that cannot be right (below the entries kept): the entries')

# the wiring
i = src.index('wd_prev = wd_read()')
ok(i < src.index('def with_room') and src.index('ph_write()  # (from here on') > i, 'read before anything writes the registers')
ok(src.index('freeze_date()', src.index('async def ntp_sync')) < src.index('net_proof()', src.index('async def ntp_sync')), 'dated as soon as a time server has set the clock')
ok("radio_off()\n    except Exception as ex:" in src and "print('radio off', repr(ex))\n    ph_planned()\n    machine.reset()" in src, 'restart() marks itself planned')
j = src.index('asyncio.run(main())')
ok('finally:' in src[j - 20:j + 200] and "wd_free[0] = True" in src[j:j + 200] and 'ph_planned()' in src[j:j + 300],
   'the app stopping frees the watchdog for the rescue server, and is no freeze')
ok('hard=True' in src and 'period=1000, callback=wd_feed' in src and 'WD_HW_MS = 8000' in src, 'a hard timer every second, 8 s watchdog')
for k, f in (('gap_scan(0', 0), ('updater.install(m, VERSION)', 12), ("res = send(cfg.get('notify')", 7)):
    hits = [m.start() for m in __import__('re').finditer(__import__('re').escape(k), src)]
    a = hits[-1] if k.startswith('updater.install') else hits[0]  # (the page's Install: in the request handler, webreq.py, read after core.py)
    ok('ph_on(%d)' % f in src[a - 200:a], 'step marked before %s' % k)
sys.exit(1 if fails else 0)
