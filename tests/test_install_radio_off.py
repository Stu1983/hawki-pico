"""python3 tests/test_install_radio_off.py - the restart that ends an install switches the radio chip off first
(app._radio_off, v1.3.196), as core.radio_off() does before every planned restart of the app: the first Wi-Fi scan of
the new version's first start hung twice (v1.3.121, v1.3.195) after an install restart that left it on."""
import ast, json, os, sys, tempfile, types
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
sys.path.insert(0, FW)
import updater as U
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


os.chdir(tempfile.mkdtemp())
json.dump({'ssid': 'x', 'pw': 'y'}, open('config.json', 'w'))
src = open(os.path.join(FW, 'app.py')).read()
tree = ast.parse(src)
want = ('install', '_radio_off')
body = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name in want)
        or (isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in ('RADIO_OFF_MS', 'RADIO_OFF_WD_S') for t in n.targets))]
ev = []  # everything that happened, in order
served = ['1.3.196']
bad = set()  # steps made to fail


def step(name, ret=None):
    def f(*a, **k):
        ev.append(name)
        if name in bad:
            raise OSError(name + ' failed')
        return ret
    return f


class WLAN:
    def __init__(self, i):
        pass
    disconnect = staticmethod(step('disconnect'))
    deinit = staticmethod(step('deinit'))


def pin(n, mode=None, value=None):
    ev.append('pin%d=%s' % (n, value))
    if 'pin' in bad:
        raise OSError('pin failed')


def install_fake(m, cur):
    ev.append('installed')
    if 'install' in bad:
        raise OSError('no room')


sys.modules['updater'] = types.SimpleNamespace(check=lambda cur: {'manifest': {'version': served[0], 'files': {}, 'ref': 'v' + served[0]}},
                                               vtuple=U.vtuple, wanted=U.wanted, stale_said=U.stale_said, STALE_TRIES=U.STALE_TRIES,
                                               STALE_GAP=U.STALE_GAP, tidy=lambda: None, install=install_fake)
sys.modules['network'] = types.SimpleNamespace(STA_IF=0, WLAN=WLAN)
sys.modules['version'] = types.SimpleNamespace(VERSION='1.3.195')
g = {'json': json, 'gc': types.SimpleNamespace(collect=lambda: None),
     'time': types.SimpleNamespace(sleep=lambda s: ev.append('sleep%s' % s), sleep_ms=lambda ms: ev.append('sleep_ms%d' % ms)),
     'machine': types.SimpleNamespace(reset=step('reset'), Pin=types.SimpleNamespace(OUT=1, __call__=None)),
     '_online': lambda cfg, wlan: ev.append('online'), '_oom': lambda ex: False, 'OOM_WHY': 'oom',
     '_leave': lambda k, v: ev.append('leave'), '_wd': [None, 7200, None], '_planned': step('planned'), '_trail': step('trail')}
g['machine'].Pin = type('Pin', (), {'OUT': 1, '__new__': lambda cls, n, mode=None, value=None: pin(n, mode, value)})
exec(compile(ast.Module(body, []), 'app.py', 'exec'), g)


def run(fail=()):
    ev.clear(); bad.clear(); bad.update(fail)
    g['install']({'v': '1.3.196', 'id': '1-2'})
    return list(ev)


e = run()
ok(e[-6:] == ['deinit', 'pin23=0', 'sleep_ms250', 'planned', 'trail', 'reset'],
   'installed: Wi-Fi driver shut down, the radio\'s power pin low, 250 ms, then the planned restart (%s)' % e[e.index('installed'):])
ok(g['RADIO_OFF_MS'] == 250, 'the same pause as core.RADIO_OFF_MS (250)')
ok(g['_wd'][1] == g['RADIO_OFF_WD_S'] == 10, 'the watchdog fed 10 s more for it, not the rest of the install\'s 2 h (a hang: restarted soon, on record)')
g['_radio_off'], keep = (lambda w: (_ for _ in ()).throw(MemoryError())), g['_radio_off']
e = run()
ok(e[-3:] == ['planned', 'trail', 'reset'], 'out of memory even for switching it off: restarted all the same')
g['_radio_off'] = keep
g['_wd'][1] = 7200
e = run({'install'})
ok(g['_wd'][1] == 7200, 'a failed install leaves the watchdog as it was')
e = run({'deinit'})
ok(e[-5:] == ['pin23=0', 'sleep_ms250', 'planned', 'trail', 'reset'], 'the driver refusing to shut down: power pin low and restarted all the same')
e = run({'pin'})
ok(e[-4:] == ['sleep_ms250', 'planned', 'trail', 'reset'] and 'deinit' in e, 'the pin refusing: restarted all the same')
e = run({'deinit', 'pin'})
ok(e[-1] == 'reset', 'both refusing: still restarted')
e = run({'install'})
ok('reset' not in e and 'deinit' not in e and 'pin23=0' not in e and 'leave' in e,
   'an install that failed: no restart and the radio left on (the app starts next and uses it): %s' % e[e.index('installed'):])
csrc = open(os.path.join(FW, 'core.py')).read()
ok('RADIO_OFF_MS = 250' in csrc and 'machine.Pin(23, machine.Pin.OUT, value=0)' in csrc, "core's radio_off uses the same pin and pause")
sys.exit(1 if fails else 0)
