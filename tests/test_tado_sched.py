"""python3 tests/test_tado_sched.py - changing a room's schedule from the app (v1.3.93): tado.sched_day_body (what is
sent, and what is refused before anything is) and heat.tado_sched_set (a request a day, the schedule read back and
kept, the day's allowance, a failure part-way), tado's answers stood in for."""
import ast, asyncio, calendar, json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import tado as TD
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


def refused(day, blocks):
    try:
        TD.sched_day_body(day, blocks)
        return None
    except ValueError as ex:
        return str(ex)


DAY = [['00:00', '06:30', 15], ['06:30', '07:30', 19.5], ['07:30', '24:00', 16]]
b = json.loads(TD.sched_day_body('MONDAY', DAY))
ok(b == {'dayType': 'MONDAY', 'daySchedule': [
    {'dayType': 'MONDAY', 'start': '00:00', 'end': '06:30', 'setting': {'power': 'ON', 'temperature': {'value': 15.0}}},
    {'dayType': 'MONDAY', 'start': '06:30', 'end': '07:30', 'setting': {'power': 'ON', 'temperature': {'value': 19.5}}},
    {'dayType': 'MONDAY', 'start': '07:30', 'end': '24:00', 'setting': {'power': 'ON', 'temperature': {'value': 16.0}}}]},
   "a day as tado X takes it (as its own schedule reads, the weekday in each block)")
for why, day, bl in (('a day tado X has no single request for', 'MONDAY_TO_FRIDAY', DAY),
                     ('a gap', 'MONDAY', [['00:00', '06:00', 15], ['06:30', '24:00', 16]]),
                     ('not from midnight', 'MONDAY', [['00:15', '24:00', 15]]),
                     ('not to 24:00', 'MONDAY', [['00:00', '23:45', 15]]),
                     ('a block backwards', 'MONDAY', [['00:00', '07:00', 15], ['07:00', '07:00', 16], ['07:00', '24:00', 16]]),
                     ('not a quarter hour', 'MONDAY', [['00:00', '06:10', 15], ['06:10', '24:00', 16]]),
                     ('too warm', 'MONDAY', [['00:00', '24:00', 26]]),
                     ('too cold', 'MONDAY', [['00:00', '24:00', 4.5]]),
                     ('not a half degree', 'MONDAY', [['00:00', '24:00', 18.3]]),
                     ('no target', 'MONDAY', [['00:00', '24:00', None]]),
                     ('a bad time', 'MONDAY', [['0:00', '24:00', 15]]),
                     ('past 24:00', 'MONDAY', [['00:00', '24:15', 15]]),
                     ('no blocks', 'MONDAY', []),
                     ('too many blocks', 'MONDAY', [['%02d:00' % h, '%02d:00' % (h + 1), 15] for h in range(23)] + [['23:00', '24:00', 15]])):
    ok(refused(day, bl) is not None, 'refused before sending: %s (%s)' % (why, refused(day, bl)))

# heat.tado_sched_set, its requests stood in for
src = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'heat.py')).read()
keep = [x for x in ast.parse(src).body if isinstance(x, (ast.AsyncFunctionDef, ast.FunctionDef)) and x.name in ('tado_sched_set', 'tado_sched_read', '_sched_keep', '_sched_drop') or isinstance(x, ast.Assign) and getattr(x.targets[0], 'id', '') in ('DAY3', '_sedit') or isinstance(x, ast.ClassDef) and x.name == 'SchedError']
NOW = [calendar.timegm((2026, 12, 5, 12, 0, 0))]
posted, fail_on = [], [None]
HAVE = {'MONDAY': DAY}


def tado_post(host, path, body, s, today):
    TD.spend(s, today)
    TD.save_state(s)
    j = json.loads(body)
    if j['dayType'] == fail_on[0]:
        raise OSError('tado said 422')
    if j['dayType'] == LOST[0]:  # (taken, but the answer lost on the way back)
        HAVE[j['dayType']] = [[x['start'], x['end'], x['setting']['temperature']['value']] for x in j['daySchedule']]
        raise OSError('no reply from hops.tado.com')
    posted.append((path, j['dayType']))
    HAVE[j['dayType']] = [[x['start'], x['end'], x['setting']['temperature']['value']] for x in j['daySchedule']]
    return 204


GET_FAIL = [False]
LOST = [None]


def tado_get(host, path, s, today, sess=None):
    TD.spend(s, today)
    TD.save_state(s)
    if GET_FAIL[0]:
        raise OSError('no reply from hops.tado.com')
    return {'schedule': [{'dayType': d, 'start': a, 'end': e, 'setting': {'power': 'ON', 'temperature': {'value': t}}} for d in TD.WEEK if d in HAVE for a, e, t in HAVE[d]]}


g = {'tado': TD, 'time': type('t', (), {'time': staticmethod(lambda: NOW[0])}), 'weather': __import__('weather'),
     'tado_get': tado_get, 'tado_post': tado_post, 'asyncio': asyncio, 'json': json, 'os': os}
exec(compile(ast.Module(keep, []), 'heat.py', 'exec'), g)
os.chdir(tempfile.mkdtemp())
s = TD.load_state()
s.update(home=77, gen='x', names={'4': 'A room', '9': 'Another'})
TD.save_state(s)
json.dump({'9': [['MONDAY', '00:00', '24:00', 15.0]], '_kinds': {'4': 'valves'}}, open(TD.SCHED, 'w'))
NEW = [['00:00', '06:00', 14], ['06:00', '08:00', 20], ['08:00', '24:00', 16]]
sc = asyncio.run(g['tado_sched_set']('4', ['WEDNESDAY', 'MONDAY', 'MONDAY'], NEW))['schedule']
ok(posted == [('/homes/77/rooms/4/schedule', 'MONDAY'), ('/homes/77/rooms/4/schedule', 'WEDNESDAY')], 'a request a day, in week order, each once (%s)' % posted)
kept = json.load(open(TD.SCHED))
ok(sc == kept['4'] and ['WEDNESDAY', '06:00', '08:00', 20.0] in sc and kept['9'] and kept['_kinds'] == {'4': 'valves'},
   "read back after and kept: the page shows what tado now has; the other rooms and the rooms' kinds left as they were")
used = TD.load_state()['used'][1]
ok(used == 3, 'three requests counted (two writes, one read back): %d' % used)
# refused before any request: a bad block, an unknown room, no day, not tado X
n0 = len(posted)
for why, args, st in (('a gap', ('4', ['MONDAY'], [['00:00', '06:00', 15], ['07:00', '24:00', 15]]), None),
                      ('a room it does not have', ('99', ['MONDAY'], NEW), None),
                      ('no day', ('4', [], NEW), None),
                      ('an older tado', ('4', ['MONDAY'], NEW), {'gen': 'v3'})):
    if st:
        s2 = TD.load_state()
        s2.update(st)
        TD.save_state(s2)
    try:
        asyncio.run(g['tado_sched_set'](*args))
        ok(False, 'refused: ' + why)
    except (ValueError, OSError) as ex:
        ok(len(posted) == n0, 'refused with nothing sent: %s (%s)' % (why, ex))
s2 = TD.load_state()
s2['gen'] = 'x'
TD.save_state(s2)
# the day's allowance: not started unless every request fits
s2['used'] = [(NOW[0] - 946684800) // 86400, TD.budget(s2) - 3]
TD.save_state(s2)
try:
    asyncio.run(g['tado_sched_set']('4', ['MONDAY', 'TUESDAY', 'FRIDAY'], NEW))
    ok(False, 'not enough allowance left: refused')
except OSError as ex:
    ok(len(posted) == n0 and 'allowance' in str(ex), "not enough of the day's allowance left for every day and the read back: nothing sent (%s)" % ex)
s2['used'] = [0, 0]
TD.save_state(s2)
# a failure part-way: the days written first named, the schedule still read back and kept
fail_on[0] = 'THURSDAY'
try:
    asyncio.run(g['tado_sched_set']('4', ['TUESDAY', 'THURSDAY', 'SATURDAY'], NEW))
    ok(False, 'a failure part-way: an error')
except OSError as ex:
    kept = json.load(open(TD.SCHED))
    ok('Tue' in str(ex) and 'Sat' not in str(ex) and ['TUESDAY', '06:00', '08:00', 20.0] in kept['4'] and not [x for x in kept['4'] if x[0] == 'SATURDAY'],
       'a failure part-way: stops there, says which days were written (%s), and what tado has is read back' % ex)
fail_on[0] = None
# the writes taken but the read back failing: no schedule given back (the page then says it couldn't confirm), never the old one
GET_FAIL[0] = True
r = asyncio.run(g['tado_sched_set']('4', ['FRIDAY'], NEW))
GET_FAIL[0] = False
ok(r == {'schedule': None}, 'written but not read back: no schedule given back, so nothing is shown as confirmed (%s)' % r)
ok('4' not in json.load(open(TD.SCHED)), "...and the room's kept copy forgotten (a reload never shows the old one as current)")
# a write tado took whose answer was lost: the read back shows it, and the message says tado has it
LOST[0] = 'SUNDAY'
NEW2 = [['00:00', '07:00', 14], ['07:00', '24:00', 17]]
try:
    asyncio.run(g['tado_sched_set']('4', ['SUNDAY'], NEW2))
    ok(False, 'a lost answer: an error')
except OSError as ex:
    ok('tado has it for: Sun' in str(ex), 'a write whose answer was lost: told from the read back that tado has it (%s)' % ex)
    ok(getattr(ex, 'schedule', None) and ['SUNDAY', '07:00', '24:00', 17.0] in ex.schedule, '...and what tado has now goes with the error (for the page to draw)')
LOST[0] = None
# ...and with the read back failing too: not known, never "nothing was changed"
LOST[0] = 'SATURDAY'
GET_FAIL[0] = True
try:
    asyncio.run(g['tado_sched_set']('4', ['THURSDAY', 'SATURDAY', 'SUNDAY'], NEW2))
    ok(False, 'lost and not read back: an error')
except OSError as ex:
    ok('written: Thu' in str(ex) and 'Sat: not known' in str(ex) and 'nothing was changed' not in str(ex), '...and not read back either: says what was written, that one is not known, the rest not sent (%s)' % ex)
GET_FAIL[0] = False
LOST[0] = None
# a few rooms read again now (the weekly read does them all): a request each, kept, the others untouched
s3 = TD.load_state()
s3['used'] = [0, 0]
TD.save_state(s3)
HAVE.clear()
HAVE['MONDAY'] = [['00:00', '24:00', 12.5]]
got = asyncio.run(g['tado_sched_read'](['9', '9', '99', 4]))
kept = json.load(open(TD.SCHED))
ok(sorted(got) == ['4', '9'] and kept['9'] == [['MONDAY', '00:00', '24:00', 12.5]] and kept['_kinds'] == {'4': 'valves'} and TD.load_state()['used'][1] == 2,
   'rooms read again: only those asked for that exist, each once (2 requests), kept beside the rest')
for why, arg in (('no rooms', []), ('rooms it does not have', ['77'])):
    try:
        asyncio.run(g['tado_sched_read'](arg))
        ok(False, why)
    except ValueError:
        ok(TD.load_state()['used'][1] == 2, 'refused with nothing sent: ' + why)
# v1.3.136: the night's read of every schedule keeps the rooms' kinds without loading the old file whole (on the Pico
# that ran out of memory with the new schedules in hand: heat.py's json.load, 43 KB free)
keep2 = [x for x in ast.parse(src).body if isinstance(x, (ast.AsyncFunctionDef, ast.FunctionDef)) and x.name in ('tado_sched', 'sched_every') or isinstance(x, ast.Assign) and getattr(x.targets[0], 'id', '') == '_sedit']


async def _quiet():
    return None

loads = [0]
g2 = dict(g, web_quiet=_quiet, gc=__import__('gc'), json=type('j', (), {'dump': staticmethod(json.dump), 'dumps': staticmethod(json.dumps), 'load': staticmethod(lambda f: loads.__setitem__(0, loads[0] + 1) or json.load(f))}))
_sl = asyncio.sleep


async def _nosleep(x):
    await _sl(0)

g2['asyncio'] = type('a', (), {'sleep': staticmethod(_nosleep)})
g2['tlsres'] = type('t', (), {'take': staticmethod(lambda: None)})
exec(compile(ast.Module(keep2, []), 'heat.py', 'exec'), g2)
big = dict(('%d' % r, [[d, '00:00', '24:00', 15.0 + r] for d in TD.WEEK]) for r in (4, 9))
big['_kinds'] = {'4': 'valves', '9': 'thermostat'}
json.dump(big, open(TD.SCHED, 'w'))
s4 = TD.load_state()
s4.update(used=[0, 0], sched_at=0)
TD.save_state(s4)
HAVE.clear()
HAVE['TUESDAY'] = [['00:00', '24:00', 11.0]]
asyncio.run(g2['tado_sched'](s4, 20800))
kept = json.load(open(TD.SCHED))
ok(kept['_kinds'] == {'4': 'valves', '9': 'thermostat'} and kept['4'] == kept['9'] == [['TUESDAY', '00:00', '24:00', 11.0]] and TD.load_state()['sched_at'] == 20800,
   "the night's read of every room: the new schedules kept, the rooms' kinds carried over")
ok(loads[0] == 0 and 'json.load(f).get' not in src.split('async def tado_sched(')[1].split('\ndef ')[0], '...without the old file loaded whole (only its kinds are built)')
ok(TD.sched_kinds() == {'4': 'valves', '9': 'thermostat'}, 'sched_kinds: the kinds out of the file')
for name, text, want in (('no kinds in it', '{"4": [["MONDAY", "00:00", "24:00", 15]]}', None), ('kinds empty', '{"_kinds": {}}', None), ('kinds not a list of rooms', '{"_kinds": [1, 2]}', None),
                         ('not JSON', '{"_kinds": {"4": "val', None), ('more after the end', '{"_kinds": {"4": "valves"}}garbage', None), ('a list', '[1, 2]', None), ('kinds first, schedules after', '{"_kinds": {"4": "valves"}, "4": [["MONDAY", "00:00", "24:00", 15]]}', {'4': 'valves'})):
    open('k.json', 'w').write(text)
    ok(TD.sched_kinds('k.json') == want, 'sched_kinds: %s -> %r' % (name, want))
ok(TD.sched_kinds('nothere.json') is None, 'sched_kinds: no file -> None')
os.mkdir('old')
json.dump(big, open('old/' + TD.SCHED, 'w'))
ok(TD.kinds_file('old') and json.load(open('old/' + TD.KFILE)) == big['_kinds'], "kinds_file (an older install's kinds, only in the schedules' file): made from it the same way")
os.mkdir('old2')
json.dump({'4': []}, open('old2/' + TD.SCHED, 'w'))
ok(not TD.kinds_file('old2') and not os.path.exists('old2/' + TD.KFILE), '...and none made where it has none')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
