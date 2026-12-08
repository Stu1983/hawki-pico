"""python3 tests/test_tado_fetch.py - the night's tado fetch in core.py (tado_fetch), tado's answers stood in for: a room
added part-way (no reports before it existed), the daily allowance, and nothing fetched twice."""
import ast, asyncio, calendar, json, os, struct, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import tado as TD
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


src = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'heat.py')).read()  # (the tado tasks: moved out of core.py in v1.3.61)
keep = [x for x in ast.parse(src).body if isinstance(x, ast.AsyncFunctionDef) and x.name in ('tado_get_q', 'tado_fetch', '_days', 'tado_q_fill', 'tado_sched', 'tado_kinds', 'tado_hours_fill', 'tado_rooms') or isinstance(x, ast.FunctionDef) and x.name in ('sched_every', 'now_every', 'fill_hour', 'now_keep') or isinstance(x, ast.Assign) and getattr(x.targets[0], 'id', '') in ('NOWF', 'NIGHT_GAP', 'HOURS_FILL_DAYS', 'HOURS_FILL_EVERY', 'HOURS_FILL_UTC', '_sedit')]
Z = lambda t: '%04d-%02d-%02dT%02d:%02d:%02d.000Z' % time.gmtime(t)[:6]
NOW = [calendar.timegm((2026, 12, 5, 3, 0, 0))]
D2000 = 946684800
ADDED = (calendar.timegm((2026, 11, 28, 0, 0, 0)) - D2000) // 86400  # room 9 exists from this day
asked = []


def report(day):
    a = D2000 + day * 86400
    return {'interval': {'from': Z(a - 900), 'to': Z(a + 86400 + 900)}, 'hoursInDay': 24,
            'callForHeat': {'dataIntervals': [{'from': Z(a - 900), 'to': Z(a + 6 * 3600), 'value': 'NONE'},
                                              {'from': Z(a + 6 * 3600), 'to': Z(a + 7 * 3600), 'value': 'HIGH'},
                                              {'from': Z(a + 7 * 3600), 'to': Z(a + 86400 + 900), 'value': 'NONE'}]},
            'measuredData': {'insideTemperature': {'dataPoints': []}}, 'settings': {'dataIntervals': []}}


def tado_get(host, path, s, today, sess=None, raw=False):
    r = _get(host, path, s, today, sess)
    return json.dumps(r).encode() if raw else r  # (raw: the reply's bytes, as tado_rooms asks for the room list)


def _get(host, path, s, today, sess=None):
    TD.spend(s, today)
    TD.save_state(s)
    asked.append(path)
    if path == '/api/v2/me':
        return {'homes': [{'id': 77}]}
    if path.endswith('/rooms'):
        return [{'id': 2, 'name': 'A', 'sensorDataPoints': {'insideTemperature': {'value': 19.5}}, 'setting': {'power': 'ON', 'temperature': {'value': 20}}, 'heatingPower': {'percentage': 30}},
                {'id': 9, 'name': 'New'}, {'id': 11, 'name': 'Newer'}]
    if path.endswith('/roomsAndDevices'):
        return {'rooms': [{'roomId': 2, 'devices': [{'type': 'RU04'}]}, {'roomId': 9, 'devices': [{'type': 'VA04'}]}]}
    if path.endswith('/schedule'):
        return {'schedule': [{'dayType': 'MONDAY_TO_SUNDAY', 'start': '00:00', 'end': '06:30', 'setting': {'power': 'ON', 'temperature': {'value': 15}}},
                             {'dayType': 'MONDAY_TO_SUNDAY', 'start': '06:30', 'end': '24:00', 'setting': {'power': 'OFF'}}]}
    rid = int(path.split('/zones/')[1].split('/')[0])
    day = TD.iso_t(path.split('date=')[1] + 'T00:00:00Z') // 86400 - 10957
    if rid == 9 and day < ADDED:
        raise TD.NoReport('no report (404)')
    if rid == 11 and day < ADDED:  # tado's stand-in for a room not there yet: a flat 20.00 all day, no calls
        r = report(day)
        r['callForHeat']['dataIntervals'] = [{'from': r['interval']['from'], 'to': r['interval']['to'], 'value': 'NONE'}]
        r['measuredData']['insideTemperature']['dataPoints'] = [{'timestamp': Z(D2000 + day * 86400 + k * 900), 'value': {'celsius': 20.0}} for k in range(96)]
        return r
    return report(day)


async def quiet():
    pass


naps = []  # every pause the fetch takes, in seconds (not waited for here)


class _Aio:
    @staticmethod
    async def sleep(t=0):
        naps.append(t)


g = {'tado': TD, 'time': type('t', (), {'time': staticmethod(lambda: NOW[0]), 'gmtime': staticmethod(time.gmtime)}), 'weather': __import__('weather'),
     'web_quiet': quiet, 'tado_get': tado_get, 'tlsres': __import__('tlsres'), 'tado_st': {}, 'gc': __import__('gc'), 'asyncio': _Aio, 'json': json, 'os': os}
exec(compile(ast.Module(keep, []), 'core.py', 'exec'), g)
os.chdir(tempfile.mkdtemp())
TD.BACK = 10
today = (NOW[0] - D2000) // 86400
asyncio.run(g['tado_fetch']())
nreq = len([p for p in asked if 'dayReport' in p or p.endswith('/schedule')])
ok(nreq > 20 and len([t for t in naps if t >= 1]) >= nreq and 0 not in naps,
   'a pause of a second or more after every day report and schedule asked for (%d requests, %d pauses): the pages get their turn' % (nreq, len([t for t in naps if t >= 1])))
s = TD.load_state()
ok(s['done'] == [[today - TD.BACK, today - 1]], 'night one (2 rooms: 2 requests a day): yesterday and the 9 days before, within the allowance (%d used)' % s['used'][1])
for k in range(5):  # the nights that follow fill in the rest, back to BACK days before the first
    NOW[0] += 86400
    asyncio.run(g['tado_fetch']())
s = TD.load_state()
t2 = (NOW[0] - D2000) // 86400
ok(s['done'] == [[today - TD.BACK, t2 - 1]], 'later nights: just yesterday, each day once')
reps = [p for p in asked if 'dayReport' in p]
ok(len(reps) == len(set(reps)), 'no report asked for twice')
r9 = sorted(TD.iso_t(p.split('date=')[1] + 'T00:00:00Z') // 86400 - 10957 for p in reps if '/zones/9/' in p)
ok(r9[0] == ADDED - 1 and len([d for d in r9 if d < ADDED]) == 1, 'the room added part-way: asked once for the day before it existed, never further back')
ok(s['none'].get('9') == ADDED - 1, 'remembered: no reports for it on or before %d' % (ADDED - 1))
r11 = sorted(TD.iso_t(p.split('date=')[1] + 'T00:00:00Z') // 86400 - 10957 for p in reps if '/zones/11/' in p)
ok(len([d for d in r11 if d < ADDED]) == 3 and s['none'].get('11') == ADDED - 1, "a room tado fills with flat 20.00 days before it existed: three of them asked for, then no further back")
rd = TD.room_days()
ok(not [k for k in rd if k[1] == 11 and k[0] < ADDED], '...and none of those stand-in days saved')
rr = [(k[0], k[1], v[0]) for k, v in rd.items()]
old = [r for r in rr if r[0] < ADDED]
ok(old and all(r[1] == 2 for r in old) and all(r[2] == 60 for r in rr), 'the days before them: the other room saved as normal (an hour each)')
ok(len(TD.house()) == 24 * TD.done_n(s), 'the house: every hour of every day saved')
qd = TD.q_days(t2)
ok(all(d in qd for d in range(t2 - 10, t2)), "each day read in the last month: its 15-minute file (%d of them)" % len(qd))
ok(TD.room_range(2, t2 - 5, t2 - 1) and len(TD.room_range(11, ADDED - 2, ADDED - 1)) == 0, "...a room's 15 minutes there; none for a room's stand-in days")
ok(json.load(open(TD.SCHED)).get('_kinds') == {'2': 'wall', '9': 'valves'}, 'each room\'s kind kept beside the schedules (read once a week)')
ok(json.load(open(TD.SCHED))['2'] == [['MONDAY_TO_SUNDAY', '00:00', '06:30', 15.0], ['MONDAY_TO_SUNDAY', '06:30', '24:00', None]], 'each room\'s weekly schedule kept')
ok(g['tado_st']['now'][1]['2'] == [19.5, 20, 30, None, None], 'each room now, from the room list the night\'s run reads anyway (the 5th: no boost, v1.3.193)')
# a day read before (no 15-minute file): read again for that alone, while the budget lasts
os.remove('tq_%d.bin' % (t2 - 3))
n0 = len(asked)
NOW[0] += 3600
asyncio.run(g['tado_q_fill'](TD.load_state(), t2))
ok(os.path.exists('tq_%d.bin' % (t2 - 3)) and 0 < len(asked) - n0 <= 3, 'a day of the last month without its 15 minutes: read again for them alone (%d requests)' % (len(asked) - n0))
# the room list failing: short of memory is not a V3+ home (no fallback, no 'gen' change); tado saying 404 to it is
FAIL_ROOMS = [None]
real_get = tado_get


def flaky_get(host, path, s, today, sess=None, raw=False):
    if path.endswith('/rooms') and FAIL_ROOMS[0]:
        TD.spend(s, today)
        raise FAIL_ROOMS[0]
    if path.endswith('/zones'):
        TD.spend(s, today)
        return [{'id': 2, 'name': 'A', 'type': 'HEATING'}]
    return real_get(host, path, s, today, sess, raw)


g['tado_get'] = flaky_get
FAIL_ROOMS[0] = MemoryError('memory allocation failed')
NOW[0] += 86400
try:
    asyncio.run(g['tado_fetch']())
    ok(False, 'the room list short of memory: the run stops')
except MemoryError:
    ok(TD.load_state().get('gen') == 'x', 'the room list short of memory: the run stops, still a tado X home (no V3+ fallback)')
FAIL_ROOMS[0] = OSError('tado said 404')
asyncio.run(g['tado_fetch']())
ok(TD.load_state().get('gen') == 'v3', 'tado saying 404 to the room list: the older zones instead (V3+)')
g['tado_get'] = real_get
used = s['used']
ok(used[1] <= TD.BUDGET, 'never past the day\'s allowance (%d)' % used[1])

# how often: schedules every night and every room each 15 minutes on a bigger allowance, weekly and hourly on the free one
hsrc = [x for x in ast.parse(src).body if isinstance(x, ast.FunctionDef) and x.name in ('sched_every', 'now_every')]
g2 = {'tado': TD}
exec(compile(ast.Module(hsrc, []), 'heat.py', 'exec'), g2)
free, big = {'quota': [100, 50, 0]}, {'quota': [20000, 19000, 0]}
ok(g2['sched_every'](free) == 7 and g2['now_every'](free) == 3600 and g2['sched_every'](big) == 1 and g2['now_every'](big) == 900,
   "free allowance: schedules weekly, rooms hourly; 20,000 a day (a quarter: 3000 here): schedules nightly, rooms every 15 minutes")
# v1.3.191: the 'now' readings paced to last the day (heat.now_gap): never stopping early when the day's requests run low
hg = [x for x in ast.parse(src).body if isinstance(x, ast.FunctionDef) and x.name in ('sched_every', 'now_every', 'now_gap') or isinstance(x, ast.Assign) and getattr(x.targets[0], 'id', '') == 'NOW_KEEP']
g3 = {'tado': TD, 'weather': __import__('weather')}
exec(compile(ast.Module(hg, []), 'heat.py', 'exec'), g3)
W = __import__('weather')
dd = 9800
mid = W.D2000 + dd * 86400  # (the day's start, UTC)
ok(g3['now_gap'](dict(free, used=[dd, 20]), mid + 3 * 3600, dd) == 3600, 'free allowance, a day with plenty left: hourly as before')
ok(g3['now_gap'](dict(big, used=[dd, 100]), mid + 3 * 3600, dd) == 900, '...the big allowance with plenty left: every 15 minutes as before')
ok(g3['now_gap'](dict(free, used=[dd, TD.BUDGET - 5]), mid + 3600, dd) is None and g3['now_gap'](dict(free, used=[dd, TD.BUDGET]), mid, dd) is None, 'none left beyond the five kept: no reading')
ok(g3['now_gap'](dict(free, used=[dd - 1, TD.BUDGET - 1]), mid + 60, dd) == 3600, "yesterday's count doesn't hold today's readings back")
gap = g3['now_gap'](dict(big, used=[dd, 3000 - 68]), mid + 6 * 3600, dd)
ok(abs(gap - 18 * 3600 / 63) < 1, 'the big allowance after the night fill (68 left at 06:00): every %.0f minutes, so they last to midnight' % (gap / 60))
# a whole free day with the week's schedules (Stu's 18 rooms): the night's 19 + 18 by 02:30, then the readings to midnight
for start_used, what in ((19, 'an ordinary night (19 requests)'), (19 + 18 + 1, 'the week\'s schedules and kinds too (38)'), (TD.BUDGET - 22, 'a night that left only 22 (paced)')):
    st = dict(free, used=[dd, start_used])
    t, last, times = mid + 2.5 * 3600, 0, []
    while t < mid + 86400:
        g_ = g3['now_gap'](st, t, dd)
        if g_ is not None and t - last >= g_:
            st['used'][1] += 1
            last = t
            times.append(t)
        t += 60
    late = max(times) - mid if times else 0
    ok(st['used'][1] <= TD.BUDGET - 5 and late >= 21 * 3600 and all(b - a <= 2 * 3600 for a, b in zip(times, times[1:])),
       'a free day after %s: %d readings, the last at %02d:%02d, never more than 2 h apart, %d of %d used' % (what, len(times), late // 3600, late % 3600 // 60, st['used'][1], TD.BUDGET))
s4 = TD.load_state()
s4.update(quota=[20000, 19000, NOW[0]], sched_at=t2 - 1, used=[t2, 0], gen='x')  # (the 404 step above made it a V3+ home)
TD.save_state(s4)
n0 = len([p for p in asked if p.endswith('/schedule')])
asyncio.run(g['tado_sched'](TD.load_state(), t2))
ok(len([p for p in asked if p.endswith('/schedule')]) > n0, 'a bigger allowance: the schedules read again the next night')
# rooms' hours for days read before v1.3.96: read again on a bigger allowance, back to the burner's first day only
ok(TD.hours_days() >= set(range(t2 - 3, t2)), "the night's days get their rooms' hours as they're read")
import boiler as BO
fd = t2 - 12
BO.append_est([(BO.dayblk.hour_of(fd, 5), 600)])
os.remove(TD.OFILE)
s5 = TD.load_state()
s5.update(quota=[100, 50, NOW[0]], used=[t2, 0], gen='x')
TD.save_state(s5)
asyncio.run(g['tado_hours_fill'](TD.load_state(), t2))
ok(TD.hours_days() == set(), 'the free allowance: older days not read again for their hours')
s5['quota'] = [20000, 19000, NOW[0]]
TD.save_state(s5)
n0 = len(asked)
_sleep = asyncio.sleep
async def _nap(*a):
    pass
asyncio.sleep = _nap  # (the gaps between requests: not waited for here)
hour = time.gmtime(NOW[0])[3]
NOW[0] += (14 - hour) * 3600  # (the afternoon: a day report holds the pages up for ~10 s, so older days wait for the night)
ok(asyncio.run(g['tado_hours_fill'](TD.load_state(), t2)) == 'wait' and len(asked) == n0 and TD.hours_days() == set(), 'in the day: older days not read (nothing asked for)')
NOW[0] -= (14 - hour) * 3600
left = asyncio.run(g['tado_hours_fill'](TD.load_state(), t2))
ok(left == 'more' and len(TD.hours_days()) == g['HOURS_FILL_DAYS'], 'a few days a time (%d), saying more are left' % len(TD.hours_days()))
while asyncio.run(g['tado_hours_fill'](TD.load_state(), t2)) == 'more':
    pass
asyncio.sleep = _sleep
got = TD.hours_days()
ok(got == set(d for d in range(fd, t2) if TD.done_has(TD.load_state(), d)) and len(asked) > n0,
   "a bigger allowance: every day read before, back to the burner's first day (%d days), none before it" % len(got))
n1 = len(asked)
ok(asyncio.run(g['tado_hours_fill'](TD.load_state(), t2)) == 'done' and len(asked) == n1, '...each day once; none left')
# v1.3.132: tado_get_q: the reply fetched ahead (Session.pre) so the pages are answered meanwhile; counted once, first
log = []


class _S:  # a kept-open connection that can fetch ahead
    extra = 0
    ready = None

    async def pre(self, path, tok):
        log.append(('pre', path, tok))
        self.ready = (path, tok, 200, {})  # (fetched ahead: the plain way not needed)


class _TD:
    QUOTA = [None, None, None]  # (v1.3.192: tado_get_q clears this reply's count before it's fetched ahead)

    @staticmethod
    def spend(s, today):
        log.append('spend')

    @staticmethod
    def save_state(s):
        log.append('save')

    @staticmethod
    def may(s, today, n=1):
        log.append(('may', n))

    Limit = TD.Limit
    unsent = staticmethod(lambda s, n=1: log.append('unsent'))


def _tg(host, path, s, today, sess=None, raw=False, spent=False):
    log.append(('get', path, spent))
    if 'gone' in path:
        raise TD.NoReport('no report (404)')
    return {'rep': path}


class _A2:
    @staticmethod
    async def sleep(t=0):
        log.append(('nap', t))


g2 = {'tado': _TD, 'tado_get': _tg, 'tado_st': {'tok': ('TOK', NOW[0] + 300)}, 'time': g['time'], 'asyncio': _A2,
      'ph_on': lambda n: log.append('busy'), 'ph_off': lambda n: log.append('idle'), 'make_room': lambda: log.append('room'),
      'quota_keep': lambda s: log.append('qkeep')}
exec(compile(ast.Module([x for x in ast.parse(src).body if isinstance(x, ast.AsyncFunctionDef) and x.name == 'tado_get_q' or isinstance(x, ast.FunctionDef) and x.name == '_extra'
                         or isinstance(x, ast.Assign) and getattr(x.targets[0], 'id', '') == 'NIGHT_GAP'], []), 'heat.py', 'exec'), g2)
r = asyncio.run(g2['tado_get_q']('h', '/dayReport?x', {}, 5, _S()))
ok(r == {'rep': '/dayReport?x'} and log == ['spend', 'save', 'room', 'busy', ('pre', '/dayReport?x', 'TOK'), 'idle', 'qkeep', ('nap', g2['NIGHT_GAP']), ('get', '/dayReport?x', True), ('nap', g2['NIGHT_GAP'])],
   'tado_get_q: counted and saved first, fetched ahead, what its reply said of the allowance kept, a moment for the pages, worked out (not counted again), a moment more (%s)' % log)
ok(0.05 <= g2['NIGHT_GAP'] <= 0.5, 'the moment is long enough for a page to be answered, short enough not to slow the night (%.2f s)' % g2['NIGHT_GAP'])
del log[:]
g2['tado_st']['tok'] = ('TOK', NOW[0] + 20)
asyncio.run(g2['tado_get_q']('h', '/dayReport?x', {}, 5, _S()))
ok(log == [('get', '/dayReport?x', False), ('nap', g2['NIGHT_GAP'])], 'the login about to be renewed: not fetched ahead (tado_get renews it, counts it, asks)')
del log[:]
g2['tado_st']['tok'] = None
asyncio.run(g2['tado_get_q']('h', '/dayReport?x', {}, 5, _S()))
ok(log == [('get', '/dayReport?x', False), ('nap', g2['NIGHT_GAP'])], 'no login yet: the same')
del log[:]
g2['tado_st']['tok'] = ('TOK', NOW[0] + 300)
asyncio.run(g2['tado_get_q']('h', '/dayReport?x', {}, 5, None))
ok(log == [('get', '/dayReport?x', False), ('nap', g2['NIGHT_GAP'])], 'no connection kept open: tado_get alone')
del log[:]
try:
    asyncio.run(g2['tado_get_q']('h', '/dayReport?gone', {}, 5, _S()))
    ok(False, 'no report: NoReport reaches the caller')
except TD.NoReport:
    ok(log.count('spend') == 1 and log[-1] == ('nap', g2['NIGHT_GAP']), 'no report for that room: NoReport reaches the caller, counted once')
class _S2(_S):  # ...whose fetch ahead failed after sending (asked twice in the end)
    async def pre(self, path, tok):
        self.extra = 1


del log[:]
st2 = {'used': [5, 40]}
s2 = _S2()
try:
    asyncio.run(g2['tado_get_q']('h', '/dayReport?gone', st2, 5, s2))
except TD.NoReport:
    pass
ok(st2['used'] == [5, 41] and s2.extra == 0 and log.count('save') == 2, 'a request sent twice, then no report: the second is counted all the same (Codex: it was lost unless the request succeeded)')
tg_src = src[src.index('def tado_get('):src.index('\n\n\n', src.index('def tado_get('))]
ok('finally:\n        _extra(s, sess)' in tg_src, 'tado_get counts them whether or not the request succeeds')
ok('if not spent:' in src and "tado_get(host, path, s, today, sess, spent=True) if spent else tado_get(host, path, s, today, sess)" in src, 'tado_get does not count again what tado_get_q counted')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
