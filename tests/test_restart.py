"""python3 tests/test_restart.py - a planned restart first saves the readings still queued (firmware/app.py).

The recorder writes queued readings every 10 s; a restart in between (a Wi-Fi or address change, an update) lost
them, and after the restart the same reading is only a baseline: that hour went missing from the history.
"""
import ast, os, struct, sys, tempfile, types

FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
sys.path.insert(0, FW)
import unset

src = open(os.path.join(FW, 'core.py')).read()
tree = ast.parse(src)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


class Reset(BaseException):
    pass


M = 'c0:04:56:c4:0c:71'
os.chdir(tempfile.mkdtemp())
saved_fc = []
g = {**__import__('_phstub').STUB, 'os': os, 'struct': struct, 'unset': unset, 'BOOT': 3, 'mono_s': lambda: 5000,
     'time': types.SimpleNamespace(ticks_ms=lambda: 2000, ticks_diff=lambda a, b: a - b),
     'cfg': {'tanks': {M: {}}}, 'fc_dirty': [True], 'fc_save': lambda: saved_fc.append(1), 'pending': [(M, 1795400000, 701)], 'pending_unset': [(M, 1000, 0, 702)], 'pending_clk': [(M, 1795400000, 1795400010, 1795399990)],
     'clocklog': __import__('clocklog'),
     'machine': types.SimpleNamespace(reset=lambda: (_ for _ in ()).throw(Reset())), 'print': lambda *a: None}
exec(compile(ast.Module([n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ('hist_name', 'save_clk', 'save_pending', 'restart', 'radio_off')
                         or isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') == 'RADIO_OFF_MS'], []),
             'app.py', 'exec'), g)
did = []


class Pin:
    OUT = 1

    def __init__(self, n, mode, value=None):
        did.append(('pin', n, mode, value))


g['ble'] = types.SimpleNamespace(gap_scan=lambda a: did.append(('scan', a)), active=lambda a: did.append(('ble', a)))
g['wlan'] = types.SimpleNamespace(deinit=lambda: did.append('deinit'))
g['machine'].Pin = Pin
g['time'].sleep_ms = lambda ms: did.append(('wait', ms))
_r = g['machine'].reset
g['machine'].reset = lambda: (did.append('reset'), _r())
_on, _off, _pl = g['ph_on'], g['ph_off'], g['ph_planned']
g['ph_on'] = lambda k: (did.append(('on', k)), _on(k))
g['ph_off'] = lambda k: (did.append(('off', k)), _off(k))
g['ph_planned'] = lambda *a: (did.append('planned'), _pl(*a))
trials = []
g['trial_planned'] = lambda: trials.append(1)  # (v1.3.225: test_trial_planned.py)
try:
    g['restart']()
except Reset:
    pass
b = open(g['hist_name'](M), 'rb').read()
ok(struct.unpack('<IH', b) == (1795400000, 701) and not g['pending'], 'a reading queued just before the restart is saved first')
ok(saved_fc == [1] and g['fc_dirty'] == [False], '...and the newest forecast, not yet written, too (v1.3.222)')
g['fc_dirty'][0] = True
g['fc_save'] = lambda: (_ for _ in ()).throw(OSError(28))
g['pending'].append((M, 1795403600, 699))
g['save_pending']()
ok(not g['pending'] and g['fc_dirty'] == [True], '...a forecast that cannot be written (flash full) never stops the readings being written')
ok(g['clocklog'].read(M) == [(1795400000, 1795400010, 1795399990)] and not g['pending_clk'], '...with its two clocks (clocklog)')
ok(unset.records(M) == [(4999, 0, 702, 3)] and not g['pending_unset'], '...and one heard while the clock was unset is kept aside')
ok(did == [('on', 0), ('scan', None), ('ble', False), 'deinit', ('pin', 23, 1, 0), ('off', 0), ('wait', 250), 'planned', 'reset'],
   "the radio chip is switched off before the restart: the scan stopped, Bluetooth off, the Wi-Fi driver shut down, its power pin low, a quarter second, then the restart (marked planned last: stuck in the radio before it is a freeze on record) %s" % did)


def boom(*a, **k):
    raise OSError(5)


for name, patch in (('Bluetooth not answering', lambda: g['ble'].__setattr__('active', boom)), ('no deinit in this MicroPython', lambda: delattr(g['wlan'], 'deinit')),
                    ('the pin refused', lambda: g['machine'].__setattr__('Pin', boom)), ('the scan stop failing', lambda: g['ble'].__setattr__('gap_scan', boom)),
                    ('no sleep_ms', lambda: delattr(g['time'], 'sleep_ms'))):
    patch()
    del did[:]
    try:
        g['restart']()
        ok(False, 'restart with %s' % name)
    except Reset:
        ok(did[-2:] == ['planned', 'reset'] and ('off', 0) in did, 'with %s as well: the restart still happens, the radio step marked done' % name)
g['radio_off'] = lambda: (_ for _ in ()).throw(MemoryError())
del did[:]
try:
    g['restart']()
    ok(False, 'restart with no memory for the radio step')
except Reset:
    ok(did == ['planned', 'reset'], 'no memory even to begin switching the radio off (Codex): the restart all the same')
# every machine.reset() in app.py goes through restart(), except restart() itself and the watchdog's
calls = []
for fn in ast.walk(tree):
    if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        for n in ast.walk(fn):
            if isinstance(n, ast.Call) and ast.unparse(n.func) == 'machine.reset':
                calls.append(fn.name)
ok(sorted(set(calls)) == ['restart', 'wd_check'], 'every planned restart saves first (direct resets only in: %s)' % sorted(set(calls)))
ok(len(trials) >= 1, 'each planned restart gives back its start in an update\'s trial (trial_planned, v1.3.225)')
print('all ok' if not fails else '%d FAILED' % fails)
raise SystemExit(1 if fails else 0)
