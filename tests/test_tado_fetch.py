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


src = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'core.py')).read()
keep = [x for x in ast.parse(src).body if isinstance(x, ast.AsyncFunctionDef) and x.name == 'tado_fetch']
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


def tado_get(host, path, s, today):
    TD.spend(s, today)
    TD.save_state(s)
    asked.append(path)
    if path == '/api/v2/me':
        return {'homes': [{'id': 77}]}
    if path.endswith('/rooms'):
        return [{'id': 2, 'name': 'A'}, {'id': 9, 'name': 'New'}, {'id': 11, 'name': 'Newer'}]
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


g = {'tado': TD, 'time': type('t', (), {'time': staticmethod(lambda: NOW[0])}), 'weather': __import__('weather'),
     'web_quiet': quiet, 'tado_get': tado_get, 'tado_st': {}, 'gc': __import__('gc'), 'asyncio': asyncio}
exec(compile(ast.Module(keep, []), 'core.py', 'exec'), g)
os.chdir(tempfile.mkdtemp())
TD.BACK = 10
today = (NOW[0] - D2000) // 86400
asyncio.run(g['tado_fetch']())
s = TD.load_state()
ok(s['done'] == list(range(today - TD.BACK, today)), 'night one (2 rooms: 2 requests a day): yesterday and the 9 days before, within the allowance (%d used)' % s['used'][1])
for k in range(5):  # the nights that follow fill in the rest, back to BACK days before the first
    NOW[0] += 86400
    asyncio.run(g['tado_fetch']())
s = TD.load_state()
t2 = (NOW[0] - D2000) // 86400
ok(sorted(s['done']) == list(range(today - TD.BACK, t2)), 'later nights: just yesterday, each day once')
reps = [p for p in asked if 'dayReport' in p]
ok(len(reps) == len(set(reps)), 'no report asked for twice')
r9 = sorted(TD.iso_t(p.split('date=')[1] + 'T00:00:00Z') // 86400 - 10957 for p in reps if '/zones/9/' in p)
ok(r9[0] == ADDED - 1 and len([d for d in r9 if d < ADDED]) == 1, 'the room added part-way: asked once for the day before it existed, never further back')
ok(s['none'].get('9') == ADDED - 1, 'remembered: no reports for it on or before %d' % (ADDED - 1))
r11 = sorted(TD.iso_t(p.split('date=')[1] + 'T00:00:00Z') // 86400 - 10957 for p in reps if '/zones/11/' in p)
ok(len([d for d in r11 if d < ADDED]) == 3 and s['none'].get('11') == ADDED - 1, "a room tado fills with flat 20.00 days before it existed: three of them asked for, then no further back")
ok(not [r for r in [struct.unpack_from(TD.RREC, open(TD.RFILE, 'rb').read(), i) for i in range(0, len(open(TD.RFILE, 'rb').read()), 12)] if r[1] == 11 and r[0] < ADDED],
   '...and none of those stand-in days saved')
rb = open(TD.RFILE, 'rb').read()
rr = [struct.unpack_from(TD.RREC, rb, i) for i in range(0, len(rb), 12)]
old = [r for r in rr if r[0] < ADDED]
ok(old and all(r[1] == 2 for r in old) and all(r[2] == 60 for r in rr), 'the days before them: the other room saved as normal (an hour each)')
hb = open(TD.HFILE, 'rb').read()
ok(len(hb) // 8 == 24 * len(s['done']), 'the house: every hour of every day saved')
used = s['used']
ok(used[1] <= TD.BUDGET, 'never past the day\'s allowance (%d)' % used[1])

print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
