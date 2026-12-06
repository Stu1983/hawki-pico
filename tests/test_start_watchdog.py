"""python3 tests/test_start_watchdog.py - the chip's watchdog on from the first line of app.py (v1.3.121): a Pico that
hangs while starting is restarted (2026-12-05: one that never came back from an ordinary restart stayed down until
its plug was pulled; the app's own watchdog only begins once the app is serving). app.py as it is, on a fake chip."""
import ast, json, os, sys, tempfile, types
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
SRC = open(os.path.join(FW, 'app.py')).read()
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


class Mem(dict):
    def __getitem__(self, k):
        return self.get(k, 0)


def chip(timer=True, wdt=True, log=None):
    log = [] if log is None else log

    class Timer:
        PERIODIC = 1

        def __init__(self, **k):
            log.append(('timer', k['period'], k['hard']))
            self.cb, self.on = k['callback'], True

        def deinit(self):
            log.append('deinit')
            self.on = False

    class WDT:
        def __init__(self, timeout):
            log.append(('wdt', timeout))
            self.fed = 0

        def feed(self):
            self.fed += 1
    m = types.SimpleNamespace(mem32=Mem(), reset=lambda: None)
    if timer:
        m.Timer = Timer
    if wdt:
        m.WDT = WDT
    return m, log


def start(machine, core=None, note=None, install=None):
    """app.py run from its first line; core: what importing the app does (given app's globals)."""
    os.chdir(tempfile.mkdtemp())
    json.dump({'ssid': 'Home', 'pw': 'pw'}, open('config.json', 'w'))
    if note:
        json.dump(note, open('upd.want', 'w'))
    g = {'__name__': 'app'}

    class Core(types.ModuleType):
        pass

    class Finder:  # (importing core = the app starting: run what the test gave)
        def find_spec(self, name, path=None, target=None):
            if name != 'core':
                return None
            import importlib.machinery

            class L:
                def create_module(self, spec):
                    return None

                def exec_module(self, mod):
                    if core:
                        core(g)
            return importlib.machinery.ModuleSpec('core', L())

    class WLAN:
        def __init__(self, *a):
            pass

        def active(self, *a):
            pass

        def config(self, **k):
            pass

        def connect(self, *a, **k):
            pass

        def disconnect(self):
            pass

        def isconnected(self):
            return True
    fake = {'machine': machine, 'network': types.SimpleNamespace(WLAN=WLAN, STA_IF=0),
            'version': types.SimpleNamespace(VERSION='1.3.120'),
            'updater': types.SimpleNamespace(check=lambda v: {'manifest': {'version': '1.3.121'}}, tidy=lambda: None,
                                             vtuple=lambda v: tuple(int(x) for x in v.split('.')),
                                             install=lambda m, v: install and install(g))}
    saved = {k: sys.modules.get(k) for k in list(fake) + ['core', 'built']}
    sys.modules.update(fake)
    sys.modules.pop('core', None)
    sys.modules.pop('built', None)
    f = Finder()
    sys.meta_path.insert(0, f)
    import time
    t, tm = getattr(time, 'ticks_ms', None), time.time
    time.ticks_ms, time.ticks_diff, time.sleep_ms, time.time = (lambda: 0), (lambda a, b: a - b), (lambda ms: None), (lambda: 1796500000)
    err = None
    try:
        exec(compile(SRC, 'app.py', 'exec'), g)
    except BaseException as ex:
        err = ex
    finally:
        time.time = tm
        sys.meta_path.remove(f)
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    return g, err


def ticks(g, n):
    for _ in range(n):
        g['_wd_feed'](None)
    return g['_wd'][0].fed if g['_wd'][0] else 0


S0 = 0x400d800c if 'RP2350' in getattr(sys.implementation, '_machine', '') else 0x4005800c
# an ordinary start
seen = {}
m, log = chip()
m.mem32[S0], m.mem32[S0 + 4] = 0x4B0A8400, 1796500000  # (what the last start left: it froze in a web page)
g, err = start(m, core=lambda g: seen.update(left=g['_wd'][1], on=g['wd_on'](), scr=m.mem32[S0], was=g['wd_was']()))
ok(err is None and log[:2] == [('timer', 1000, True), ('wdt', 8000)], 'the feeding timer (hard, every second) first, then the watchdog at 8 s: %s' % log[:2])
ok(seen.pop('was') == (0x4B0A8400, 1796500000), 'what the last start left in the registers is kept for core.wd_read before they are written')
ok(seen == {'left': 300, 'on': True, 'scr': 0x4BFC8000}, 'when the app loads: on, fed for 300 s more, "starting up, watched" in the scratch register (%s)' % seen)
ok(m.mem32[S0 + 4] == 0 and S0 + 4 in m.mem32, "the last start's last beat cleared (not when this one froze)")
ok(ticks(g, 299) == 299 and ticks(g, 1) == 300 and ticks(g, 50) == 300 and g['_wd'][1] == 0,
   'an app that never takes over: fed for 300 s, then no more (the chip restarts 8 s later)')
# the app's own watchdog takes over
m, log = chip()
g, err = start(m, core=lambda g: (g['_wd_feed'](None), seen.update(ret=g['wd_stop']())))
ok(seen['ret'] == 299, 'wd_stop says what was left (299 s)')
ok(err is None and 'deinit' in log and g['_wd'][2] is None and ticks(g, 5) == 1, 'taken over (wd_stop): the timer gone, never fed from here again')
g['wd_stop']()
ok(g['_wd'][1] == 0, 'stopped twice: nothing')
# the radio switched on (core.py): no interrupt across it
m, log = chip()
def radio(g):
    n0 = len(log)
    g['wd_quiet'](True)
    seen.update(q_log=log[n0:], q_timer=g['_wd'][2], q_fed=g['_wd'][0].fed)
    g['wd_quiet'](True)
    g['wd_quiet'](False)
    seen.update(b_log=log[n0:], b_timer=g['_wd'][2] is not None, b_fed=g['_wd'][0].fed, left=g['_wd'][1])
    g['wd_quiet'](False)
    seen.update(n_timers=sum(1 for e in log if e[0] == 'timer'))
g, err = start(m, core=radio)
ok(err is None and seen['q_log'] == ['deinit'] and seen['q_timer'] is None and seen['q_fed'] == 1, 'wd_quiet(True): fed once, then the timer stopped: no interrupt while the radio chip is switched on (%s)' % seen['q_log'])
ok(seen['b_timer'] and seen['b_fed'] == 3 and seen['left'] == 300 and seen['b_log'][-1] == ('timer', 1000, True) and seen['n_timers'] == 2, 'wd_quiet(False): fed, the hard timer back, the 300 s untouched; asked twice either way: one timer only')
ok(ticks(g, 2) == seen['b_fed'] + 1 + 2, '...and it feeds again')
m, log = chip()
g, err = start(m, core=lambda g: (g['wd_stop'](), g['wd_quiet'](True), g['wd_quiet'](False)))
ok(err is None and g['_wd'][2] is None and sum(1 for e in log if e[0] == 'timer') == 1 and g['_wd'][0].fed == 0, "after core's own watchdog took over: wd_quiet does nothing (no timer made again, not fed)")
src_core = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware', 'core.py')).read()
i_ = src_core.index('ble = bluetooth.BLE()')
blk = src_core[i_:i_ + 500]
ok(blk.index('FRONT.wd_quiet(True)') < blk.index('ble.active(True)') < blk.index('finally:') < blk.index('FRONT.wd_quiet(False)'), 'core.py: the Bluetooth (the radio chip) switched on between wd_quiet(True) and, whatever happens, wd_quiet(False)')
# an app that stops with an error
m, log = chip()
g, err = start(m, core=lambda g: 1 / 0)
ok(isinstance(err, ZeroDivisionError), "the app's error reaches main.py as before (its crash log, the rollback, the rescue server)")
ok(g['_wd'][1] == -1 and ticks(g, 5000) == 5000, 'and the watchdog is fed for good: the rescue server runs on (it restarts by itself after 15 idle minutes)')


def late(g):
    g['wd_stop']()
    raise ValueError('later')


m, log = chip()
g, err = start(m, core=late)
ok(isinstance(err, ValueError) and g['_wd'][1] == 0 and ticks(g, 9) == 0, "an error after the app's own watchdog took over: that one's to feed, not this")
m, log = chip()
g, err = start(m, core=lambda g: (_ for _ in ()).throw(KeyboardInterrupt()))
ok(isinstance(err, KeyboardInterrupt) and g['_wd'][1] == -1, 'stopped from the USB console (Ctrl-C): fed for good too, not restarted 5 minutes into a session')
# an update installed first: its own, longer allowance, then the start's again
seen = {}
m, log = chip()
g, err = start(m, note={'v': '1.3.121', 'id': 'x'}, install=lambda g: (ticks(g, 400), seen.update(inst=g['_wd'][1])),
               core=lambda g: seen.update(after=g['_wd'][1]))
ok(err is None and seen == {'inst': 7200 - 400, 'after': 300}, 'an install: 2 hours for it (400 s in, still fed), then 300 s for the start: %s' % seen)
m, log = chip()
g, err = start(m, note={'v': '9.9.9', 'id': 'x'}, core=lambda g: seen.update(failed=g['_wd'][1]))
ok(err is None and seen['failed'] == 300, 'an install that failed (another version out): the start goes on, with its 300 s')
# a chip or MicroPython without one or the other
for nm, kw in (('no hard timer', {'timer': False}), ('no watchdog', {'wdt': False})):
    m, log = chip(**kw)
    seen = {}
    g, err = start(m, core=lambda g: seen.update(on=g['wd_on']()))
    ok(err is None and seen == {'on': False} and g['_wd'][0] is None and ticks(g, 3) == 0 and S0 not in m.mem32, nm + ': the app starts as before, nothing watched, nothing claimed')
m, log = chip()
m.mem32 = None  # (the scratch register can't be written)
g, err = start(m, core=None)
ok(err is None and g['wd_on']() and ticks(g, 2) == 2, "the note of it can't be written: watched all the same")
# the interrupt allocates nothing: ints and attribute calls only (no float, string, list or dict built in it)
fn = [n for n in ast.parse(SRC).body if isinstance(n, ast.FunctionDef) and n.name == '_wd_feed'][0]
bad = [type(n).__name__ for n in ast.walk(fn) if isinstance(n, (ast.List, ast.Dict, ast.Tuple, ast.JoinedStr, ast.ListComp, ast.Try, ast.Import))
       or isinstance(n, ast.Constant) and not isinstance(n.value, (int, type(None)))]
ok(bad in ([], ['Tuple', 'Tuple']), 'the feeding interrupt builds nothing (%s)' % bad)
# an error before the app is even looked for (the install's own imports): fed for good as well
m, log = chip()


def boom(g):
    raise RuntimeError('in the install')


g, err = start(m, note={'v': '1.3.121', 'id': 'x'}, install=lambda g: (_ for _ in ()).throw(MemoryError()), core=None)
ok(err is None and g['_wd'][1] == 300, 'an install out of memory: caught, the start goes on (300 s)')
src2 = SRC.replace("    _w = _take('upd.want')", "    _w = _take('upd.want')\n    raise RuntimeError('before the app')", 1)
ok(src2 != SRC, '(the stand-in for an error early in the start is in place)')
keep_src, SRC = SRC, src2
m, log = chip()
g, err = start(m)
SRC = keep_src
ok(isinstance(err, RuntimeError) and g['_wd'][1] == -1 and ticks(g, 999) == 999, 'an error anywhere in the start, before the app is loaded: fed for good (the rescue server), not restarted every 5 minutes')
# core.py's first lines as they are: it takes the name 'app' for itself, so the front door is kept BEFORE that
core = open(os.path.join(FW, 'core.py')).read()
tree = ast.parse(core)
head = [n for n in tree.body if isinstance(n, ast.Assign) and any(getattr(x, 'id', '') == 'FRONT' for x in n.targets)
        or isinstance(n, ast.Assign) and 'sys.modules' in ast.unparse(n.targets[0])
        or isinstance(n, ast.Try) and 'WD_EARLY' in ast.unparse(n)]
ok(len(head) == 3 and 'FRONT' in ast.unparse(head[0]) and "sys.modules['app']" in ast.unparse(head[1]), 'core.py: FRONT kept, then the name taken, then the watchdog asked after')


def core_head(front):
    mods = {'core': 'the core module'}
    if front is not None:
        mods['app'] = front
    gg = {'sys': types.SimpleNamespace(modules=mods), '__name__': 'core'}
    exec(compile(ast.Module(head, []), 'core.py', 'exec'), gg)
    return gg, mods


door = types.SimpleNamespace(wd_on=lambda: True, wd_was=lambda: (0x4BFE0000, 5), wd_stop=lambda: 271)
gg, mods = core_head(door)
ok(mods['app'] == 'the core module' and gg['FRONT'] is door and gg['WD_EARLY'] is True and gg['WD_WAS'] == (0x4BFE0000, 5),
   "loaded by app.py: maintenance scripts get core as 'app', and the watchdog is still asked of the front door itself")
gg, mods = core_head(types.SimpleNamespace())
ok(gg['WD_EARLY'] is False and gg['WD_WAS'] is None, 'an older app.py (no watchdog in it): as before')
gg, mods = core_head(None)
ok(gg['WD_EARLY'] is False and gg['WD_WAS'] is None, 'run without the front door: as before')
ok("sys.modules['app'].wd_" not in core and 'wd_left[0] = FRONT.wd_stop()' in core, "nowhere asked of sys.modules['app'] (that is core itself)")
# core.py's side: it stops this one once its own is fed, and a restart by the watchdog while starting is on record
i = core.index('def wd_start():')
body = core[i:core.index('\n\n\n', i)]
ok(body.index('machine.Timer(') < body.index('machine.WDT(') < body.index('FRONT.wd_stop()'), "core.wd_start: its own timer and watchdog first, then the start's is stopped")
ok(core.index('WD_WAS = FRONT.wd_was()') < core.index('wd_prev = wd_read()') and 's0, s1 = WD_WAS[0]' in core, 'core.wd_read: from what app.py kept')
ok("ph_last = [0xFC if WD_EARLY else 0xFF]" in core and "ph_armed = [0x8000 if WD_EARLY else 0]" in core, 'core: starting up and watched, from its first line, when app.py has it on')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
