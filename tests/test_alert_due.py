"""python3 tests/test_alert_due.py - v1.3.202: a warning not delivered is kept and tried again (core.deliver, resend_due),
the alerts loop counts and re-arms offline, silence is timed by the monotonic clock, and a sudden drop is checked
before its reading is saved (Codex bug hunt 2026-12-08: each case lost a warning before)."""
import ast, asyncio, os, sys, time, types
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
src = open(os.path.join(FW, 'core.py')).read() + '\n' + open(os.path.join(FW, 'alerting.py')).read()  # (the warnings: alerting.py since v1.3.239)
tree = ast.parse(src)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


FN = ('deliver', 'resend_due', 'is_due', 'redo_stale', 'mode_of', 'reserve_of', 'batt_of', 'starting', 'quiet_since_start',
      'alerts', 'low_confirmed', 'reorder_alert', 'armed_any', 'undue', 'flush_due', 'save_alerts')
VARS = ('DUE_MAX_S', 'due_unsaved', 'REDO_SETTING', 'BATT_LOW', 'quiet_clock', 'low_seen', 'MODES')
keep = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in FN
        or isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in VARS for t in n.targets)]
sent, saves = [], []
REPLY = {}


async def send_alert(title, msg, urgent=False, mark=None, only=None):
    sent.append((title, only, urgent))
    chans = only or ['pushover', 'ntfy']
    return {c: REPLY.get(c, 'ok') for c in chans}


T = {'aa': {'name': 'Tank 1', 'mode': 'use', 'reserve_l': 200}}
g = {'time': time, 'cfg': {'tanks': T, 'notify': {'po_user': 'u', 'po_token': 't', 'ntfy_topic': 'x'}},
     'save_cfg': lambda c: saves.append(1), 'send_alert': send_alert,
     'notify': types.SimpleNamespace(channels=lambda n: ['pushover', 'ntfy'] if n else []),
     'listener': types.SimpleNamespace(s={}), 'hawki': {}, 'reading': lambda t, mm: (mm,), 'REARM_L': 100, 'alert_redo': [None], 'rm': lambda n: None, 'print': lambda *a: PR.append(a)}
PR = []
exec(compile(ast.Module(keep, []), 'core.py', 'exec'), g)
cfg = g['cfg']
run = asyncio.run

# 1. one channel of two fails: the warning counts as sent (its check won't send it to both again), the other is due
a = cfg.setdefault('alerted', {}).setdefault('aa', {})
REPLY.update(ntfy='no reply from ntfy.sh')
run(g['deliver']('aa', 'reorder', 'Tank 1: time to order oil', '150 L left.', a=a))
ok(a.get('reorder') and a['due']['reorder']['only'] == ['ntfy'], "Pushover had it, ntfy didn't: sent, ntfy still due (it was dropped for good, Codex) (%s)" % a.get('due'))
g['hawki']['aa'] = {'level': 150}
REPLY.clear()
sent.clear()
run(g['resend_due'](cfg['notify']))
ok(sent == [('Tank 1: time to order oil', ['ntfy'], False)] and 'due' not in a, '...tried again: to ntfy only, then nothing left due (%s)' % sent)

# 2. a sudden drop whose sends all fail: kept, delivered later (its readings long out of the window by then)
REPLY.update(pushover='no reply', ntfy='no reply')
run(g['deliver']('aa', 'drop', 'Tank 1: oil dropping fast', '300 L gone in 2 hours.', urgent=True, a=a))
ok(not a.get('drop') and a['due']['drop']['only'] == ['pushover', 'ntfy'] and a['due']['drop']['u'], 'a sudden drop, every send failed: due to both, still urgent')
n_saves = len(saves)
run(g['resend_due'](cfg['notify']))
ok(len(saves) == n_saves and a['due']['drop']['only'] == ['pushover', 'ntfy'], '...failing again: kept as it was, the settings not written again for nothing')
REPLY.clear()
run(g['resend_due'](cfg['notify']))
ok(a.get('drop') and 'due' not in a, '...the internet back: delivered, marked sent (it was lost once the readings left the 6.5-hour window)')

# 3. no longer worth sending: the tank filled up; a day old; the tank turned off
REPLY.update(pushover='no reply', ntfy='no reply')
a.pop('reorder', None)
run(g['deliver']('aa', 'reorder', 'Tank 1: time to order oil', '150 L left.', a=a))
g['hawki']['aa'] = {'level': 900}
REPLY.clear(); sent.clear()
run(g['resend_due'](cfg['notify']))
ok(not sent and 'due' not in a, 'due, then the tank filled up: dropped, not sent')
REPLY.update(pushover='no reply', ntfy='no reply')
run(g['deliver']('aa', 'battery', 'Tank 1: monitor battery low', 'Battery at 2.70 V.', a=a))
a['due']['battery']['t'] -= 25 * 3600
REPLY.clear(); sent.clear()
run(g['resend_due'](cfg['notify']))
ok(not sent and 'due' not in a, 'due for over a day: dropped')
REPLY.update(pushover='no reply', ntfy='no reply')
run(g['deliver']('aa', 'battery', 'Tank 1: monitor battery low', 'Battery at 2.70 V.', a=a))
T['aa']['mode'] = 'off'
REPLY.clear(); sent.clear()
run(g['resend_due'](cfg['notify']))
ok(not sent and 'due' not in a, 'due, then the tank turned off: dropped')
T['aa']['mode'] = 'use'
a['due'] = {'drop': 'junk'}
run(g['resend_due'](cfg['notify']))
ok('due' not in a, 'a due entry that is not one (hand-edited settings): dropped, no error')

# 3b. a silence warning due for the channel that missed it: a measurement from BEFORE it doesn't drop it; one after does
REPLY.update(ntfy='no reply')
a = cfg['alerted']['aa'] = {}
g['listener'].s['aa'] = {'prog': time.time() - 8 * 3600, 'raw': 'stuck'}
run(g['deliver']('aa', 'silent', 'Tank 1: no readings', 'No new reading for 7 hours.', raw='stuck', a=a))
REPLY.clear(); sent.clear()
run(g['resend_due'](cfg['notify']))
ok(sent == [('Tank 1: no readings', ['ntfy'], False)] and 'due' not in a, "silent, ntfy missed it, the monitor's last measurement 8 h before: sent to ntfy (it was dropped as 'readings again', Codex)")
REPLY.update(ntfy='no reply')
a.pop('silent', None)
run(g['deliver']('aa', 'silent', 'Tank 1: no readings', 'No new reading for 7 hours.', raw='stuck', a=a))
g['listener'].s['aa'] = {'prog': time.time() + 60, 'raw': 'stuck'}
REPLY.clear(); sent.clear()
run(g['resend_due'](cfg['notify']))
ok(not sent and 'due' not in a, '...a measurement after the warning: dropped (readings again)')
g['listener'].s.clear()
# 3c. armed again while a warning is still due (a new battery offline): the old warning is over, never sent later
keep4 = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in ('undue', 'armed_any', 'battery_check') or isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in ('BATT_REARM', 'batt_seen') for t in n.targets)]
exec(compile(ast.Module(keep4, []), 'core.py', 'exec'), g)
a = cfg['alerted']['aa'] = {'battery': 1, 'due': {'battery': {'t': int(time.time()), 'title': 'b', 'msg': 'x', 'u': False, 'only': ['ntfy'], 'raw': None}}}
for i in range(3):
    run(g['battery_check'](cfg['notify'], 'aa', T['aa'], {'battery': 90, 'raw': 'n%d' % i}, a, False))
ok('battery' not in a and 'due' not in a, "a new battery seen offline (three readings at 90%): armed again and no longer due (the old warning went on reconnect, Codex)")
# 3c'. a warning cancelled (a new battery) whose save fails: written later, not left due on the flash
a = cfg['alerted']['aa'] = {'battery': 1, 'due': {'battery': {'t': int(time.time()), 'title': 'b', 'msg': 'x', 'u': False, 'only': ['ntfy'], 'raw': None}}}
g['save_cfg'] = lambda c: (_ for _ in ()).throw(OSError(28))
for i in range(3):
    try:
        run(g['battery_check'](cfg['notify'], 'aa', T['aa'], {'battery': 90, 'raw': 'q%d' % i}, a, False))
    except OSError:
        pass
g['save_cfg'] = lambda c: saves.append(1)
n0 = len(saves)
g['flush_due']()
ok('due' not in a and len(saves) == n0 + 1 and not g['due_unsaved'][0], 'cancelled by a new battery, its save failing: written by the next check (it came back after a restart, Codex)')
# 3d. a replay only (cut off before it was sent or kept): a new battery offline ends it too
g['alert_redo'][0] = {'t': time.time(), 'title': 'b', 'msg': 'x', 'mark': {'mac': 'aa', 'k': 'battery'}}
a = cfg['alerted']['aa'] = {}
g['batt_seen'].clear() if hasattr(g.get('batt_seen'), 'clear') else None
for i in range(3):
    run(g['battery_check'](cfg['notify'], 'aa', T['aa'], {'battery': 90, 'raw': 'm%d' % i}, a, False))
ok(g['alert_redo'][0] is None, 'a replay-only low-battery warning, then a new battery seen offline: the replay ends (it went later on one low reading, Codex)')
# 3e. two warnings delivered at once, both failing: both kept due; the same warning held as already being sent: no state
g['alert_redo'][0] = None
a = cfg['alerted']['aa'] = {}
REPLY.update(pushover='no reply', ntfy='no reply')
real_sa = g['send_alert']
async def slow_sa(title, msg, urgent=False, mark=None, only=None):
    await asyncio.sleep(0.01)
    return await real_sa(title, msg, urgent, mark, only)
g['send_alert'] = slow_sa
async def both():
    await asyncio.gather(g['deliver']('aa', 'drop', 'd', 'x', True, a=a), g['deliver']('aa', 'battery', 'b', 'x', a=a))
run(both())
ok(set(a.get('due') or {}) == {'drop', 'battery'}, 'a drop and a battery warning at once, both failing: both kept due (one was lost, Codex) (%s)' % list(a.get('due') or {}))
async def held(*x, **y):
    return {'held': 'already being sent'}
g['send_alert'] = held
a = cfg['alerted']['aa'] = {}
run(g['deliver']('aa', 'drop', 'd', 'x', True, a=a))
ok(a == {}, 'already being sent elsewhere: nothing kept due here (it went again after the other one delivered it, Codex)')
g['send_alert'] = real_sa
REPLY.clear()
# 4. silence timed by the monotonic clock: a long gap between checks is not a clock jump; a jump is
q = g['quiet_clock']
q['start'] = q['prev'] = None
s0 = g['quiet_since_start'](1.8e9, 1000)
ok(g['quiet_since_start'](1.8e9 + 3 * 3600, 1000 + 3 * 3600) == s0, 'three hours between checks (the Wi-Fi was down), the clocks moving together: still counting from the start (it started again, Codex)')
ok(g['quiet_since_start'](1.8e9 + 9 * 3600, 1000 + 3 * 3600 + 300) == 1.8e9 + 9 * 3600, 'the clock jumped (6 h in 5 min by the monotonic clock): counted from now')
ok(g['quiet_since_start'](1.8e9 + 9 * 3600 + 300, 1000 + 3 * 3600 + 600) == 1.8e9 + 9 * 3600, '...and kept from then')


# 5. the alerts loop offline: a refill re-arms the reorder warning, a low one counts; nothing sent
class Stop(Exception):
    pass


naps = []


async def nap(s):
    naps.append(s)
    if len(naps) > 1:
        raise Stop()
seen = []


async def sc(n, mac, t, e, now, start, a, rx=None, can=True):
    seen.append(('silent', can))


async def bc(n, mac, t, d, a, can=True):
    seen.append(('battery', can))


async def rco():
    seen.append('redo')
g.update(asyncio=types.SimpleNamespace(sleep=nap), wlan=types.SimpleNamespace(isconnected=lambda: False), mono_s=lambda: 5000,
         silent_check=sc, battery_check=bc, resend_cut_off=rco)
a = cfg['alerted']['aa'] = {'reorder': 1}
g['hawki']['aa'] = {'level': 900, 'rx': time.time(), 'raw': 'p1'}
sent.clear()
try:
    run(g['alerts']())
except Stop:
    pass
ok('reorder' not in a and not sent and ('silent', False) in seen and ('battery', False) in seen and 'redo' not in seen,
   'offline, the tank refilled: the reorder warning armed again, the checks counted (can=False), nothing sent (it all waited for Wi-Fi, Codex)')
naps.clear(); seen.clear()
g['wlan'] = types.SimpleNamespace(isconnected=lambda: True)
g['hawki']['aa'] = {'level': 150, 'rx': time.time(), 'raw': 'p2'}
g['low_seen'].clear()
g['low_seen']['aa'] = ['p1', 1, time.time() - 3600]
try:
    run(g['alerts']())
except Stop:
    pass
ok(sent and sent[-1][0] == 'Tank 1: time to order oil' and a.get('reorder') and 'redo' in seen, '...back online, low again: the warning goes (%s %s)' % (sent, PR[-2:]))

# 5b. a memory restart's replay of a warning also kept as due: the channels it reached are no longer due
keep2 = [n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'resend_cut_off']
exec(compile(ast.Module(keep2, []), 'core.py', 'exec'), g)
a = cfg['alerted']['aa'] = {'due': {'battery': {'t': int(time.time()), 'title': 'Tank 1: monitor battery low', 'msg': 'x', 'u': False, 'only': ['pushover', 'ntfy'], 'raw': None}}}
g['alert_redo'] = [{'t': time.time(), 'title': 'Tank 1: monitor battery low', 'msg': 'x', 'mark': {'mac': 'aa', 'k': 'battery'}}]
g['rm'] = lambda n: None
g['hawki']['aa'] = {'battery': 50}
REPLY.update(ntfy='no reply'); sent.clear()
run(g['resend_cut_off']())
ok(a['due']['battery']['only'] == ['ntfy'], "the replay reached Pushover: only ntfy still due (both were: sent to Pushover twice, Codex) (%s)" % a.get('due'))
REPLY.clear()
g['alert_redo'] = [{'t': time.time(), 'title': 'Tank 1: monitor battery low', 'msg': 'x', 'mark': {'mac': 'aa', 'k': 'battery'}}]
a.pop('battery', None)
run(g['resend_cut_off']())
ok('due' not in a, '...a replay that reached both: nothing left due')
# 6. the sudden-drop check: after the reading is saved (a memory restart in it never loses the reading), and when it
# can't be saved (a full flash), every waiting reading's at once, once each
rec = src[src.index('async def recorder():'):]
rec = rec[:rec.index('\nasync def ', 10)]
ok(rec.index("open(hist_name(mac), 'ab')") < rec.index('await drop_once(mac, t, lvl)') and rec.index("print('hist err', ex)") < rec.index('await drops_unsaved()') < rec.index('break  # keep it'),
   'recorder: checked after the save; a save that fails checks the waiting readings before it gives up for now')
keep3 = [n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name in ('drop_once', 'drops_unsaved') or isinstance(n, ast.Assign) and any(getattr(t, 'id', '') == 'drop_done' for t in n.targets)]
checked = []
async def dc(mac, t, lvl):
    checked.append((mac, t))
g.update(drop_check=dc, pending=[('aa', 1800000000, 500), ('bb', 1800000010, 700), ('aa', 1800003600, 300), ('aa', 100, 1)])
T['bb'] = {'name': 'Tank 2', 'mode': 'use'}
exec(compile(ast.Module(keep3, []), 'core.py', 'exec'), g)
run(g['drops_unsaved']()); run(g['drops_unsaved']())
ok(checked == [('aa', 1800000000), ('bb', 1800000010), ('aa', 1800003600)], "a full flash, tank 1's reading first in the queue: every waiting reading checked, tank 2's too, once each, the clock-unset one not (%s)" % checked)
run(g['drop_once']('aa', 1800003600, 300))
ok(len(checked) == 3, '...saved later: not checked again')
run(g['drop_once']('aa', 1799996400, 310)); run(g['drop_once']('aa', 1800000005, 320))
ok(checked[-2:] == [('aa', 1799996400), ('aa', 1800000005)], 'the clock put back, readings with earlier times: still checked (none were after a newest-time rule, Codex)')
checked.clear(); g['drop_done'].clear()
g['pending'] = [('aa', 1800100000 + 3600 * i, 500) for i in range(12)]
run(g['drops_unsaved']()); run(g['drops_unsaved']())
ok(len(checked) == 12, 'twelve readings waiting (a full flash for half a day): each checked once over two passes, not again (an eight-entry memory checked them all every pass, Codex) (%d)' % len(checked))
# 6a. a warning armed again also ends its replay after a memory restart
g['alert_redo'][0] = {'t': time.time(), 'title': 'b', 'msg': 'x', 'mark': {'mac': 'aa', 'k': 'battery'}}
a = {'battery': 1}
g['undue'](a, 'battery', 'aa')
ok(g['alert_redo'][0] is None, "a new battery: the low-battery warning's replay dropped too (it went to both channels later, Codex)")
g['alert_redo'][0] = {'t': time.time(), 'title': 'b', 'msg': 'x', 'mark': {'mac': 'bb', 'k': 'battery'}}
g['undue'](a, 'battery', 'aa')
ok(g['alert_redo'][0] is not None, "...another tank's replay left alone")
# 6c. a replay cut off before deliver kept it, reaching one channel of two: the other becomes due
a = cfg['alerted']['aa'] = {}
g['alert_redo'] = [{'t': time.time(), 'title': 'Tank 1: monitor battery low', 'msg': 'x', 'mark': {'mac': 'aa', 'k': 'battery'}}]
g['hawki']['aa'] = {'battery': 50}
REPLY.update(ntfy='no reply'); sent.clear()
run(g['resend_cut_off']())
ok(a.get('battery') and a['due']['battery']['only'] == ['ntfy'] and g['alert_redo'][0] is None, "a replay with nothing due yet, ntfy failing: Pushover marked, ntfy due (it was lost, Codex) (%s)" % a)
REPLY.clear()
# 6d. the save of a due warning fails (a full flash): the replay file stays; the next try saves even with nothing new
a = cfg['alerted']['aa'] = {}
g['alert_redo'] = [{'t': time.time(), 'title': 'Tank 1: monitor battery low', 'msg': 'x', 'mark': {'mac': 'aa', 'k': 'battery'}}]
g['hawki']['aa'] = {'battery': 50}
def full(c):
    raise OSError(28)
g['save_cfg'] = full
REPLY.update(pushover='no reply', ntfy='no reply')
try:
    run(g['resend_cut_off']())
except OSError:
    pass
ok(g['alert_redo'][0] is not None and g['due_unsaved'][0], 'every send failed, then the settings would not save: the replay kept (it went, the warning only in memory, Codex)')
g['save_cfg'] = lambda c: saves.append(1)
n0 = len(saves)
run(g['resend_cut_off']())
ok(len(saves) == n0 + 1 and not g['due_unsaved'][0] and g['alert_redo'][0] is None and (a.get('due') or {}).get('battery'), '...the flash has room again, nothing new: saved now, then the replay file goes')
# ...and a delivery whose 'sent' wouldn't save: the replay isn't dropped as sent; the alerts loop writes it unprompted
a = cfg['alerted']['aa'] = {}
REPLY.clear()
g['alert_redo'] = [{'t': time.time() - 5, 'title': 'Tank 1: monitor battery low', 'msg': 'x', 'mark': {'mac': 'aa', 'k': 'battery'}}]
g['save_cfg'] = full
try:
    run(g['deliver']('aa', 'battery', 'Tank 1: monitor battery low', 'x', a=a))
except OSError:
    pass
run(g['resend_cut_off']())
ok(a.get('battery') and g['due_unsaved'][0] and g['alert_redo'][0] is not None, "delivered, the save failing: the replay not dropped as 'already sent' (only in memory: sent twice after a restart, Codex)")
g['save_cfg'] = lambda c: saves.append(1)
n0 = len(saves)
g['flush_due']()
ok(len(saves) == n0 + 1 and not g['due_unsaved'][0], '...the flash has room again: written by the next check, nothing to deliver needed')
run(g['resend_cut_off']())
ok(g['alert_redo'][0] is None, '...then the replay dropped as sent')
# 6b. the replay after a memory restart: only to the channels still due
a = cfg['alerted']['aa'] = {'due': {'battery': {'t': int(time.time()), 'title': 'Tank 1: monitor battery low', 'msg': 'x', 'u': False, 'only': ['ntfy'], 'raw': None}}, 'battery': int(time.time()) - 60}
g['alert_redo'] = [{'t': time.time(), 'title': 'Tank 1: monitor battery low', 'msg': 'x', 'mark': {'mac': 'aa', 'k': 'battery'}}]
REPLY.clear(); sent.clear()
run(g['resend_cut_off']())
ok(sent == [('Tank 1: monitor battery low', ['ntfy'], False)] and 'due' not in a, "Pushover had it, then a memory restart while ntfy was retried: the replay goes to ntfy only (Pushover had it twice, Codex) (%s)" % sent)
# 7. notify._post: a slow address lookup is not followed by a connection and a POST after the deadline
sys.path.insert(0, FW)
import notify as NF
clock = [1000.0]
wrote = []
class FS:
    def settimeout(self, t): pass
    def connect(self, a): wrote.append('connect')
    def close(self): pass
def gai(*a):
    clock[0] += 25  # (25 s to look the name up)
    return [(2, 1, 0, '', ('1.2.3.4', 443))]
NF.socket = types.SimpleNamespace(getaddrinfo=gai, socket=lambda *a: FS(), SOCK_STREAM=1)
NF.time = types.SimpleNamespace(time=lambda: clock[0])
try:
    NF._post('ntfy.sh', '/x', 'hi', {}, deadline=20)
    ok(False, 'past the deadline: refused')
except OSError as ex:
    ok(not wrote and 'took too long' in str(ex), 'the name took 25 s to look up (deadline 20): not connected, nothing posted (%s)' % ex)
clock[0] = 1000.0
tos = []
class FS2(FS):
    def settimeout(self, t): tos.append(t)
    def connect(self, a): clock[0] += 14  # (14 s to connect)
NF.socket = types.SimpleNamespace(getaddrinfo=lambda *a: [(2, 1, 0, '', ('1.2.3.4', 443))], socket=lambda *a: FS2(), SOCK_STREAM=1)
NF.tlsres = types.SimpleNamespace(ROOM=0, wrap=lambda *a: (_ for _ in ()).throw(OSError('handshake')))
NF._ctx = lambda: None
try:
    NF._post('ntfy.sh', '/x', 'hi', {}, deadline=20)
except OSError:
    pass
ok(tos and tos[-1] <= 6, 'connected after 14 s (deadline 20): the handshake gets the 6 s left, not 15 (%s)' % tos)
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
