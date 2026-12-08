"""python3 tests/test_tado_sched.py - changing a room's schedule from the app (v1.3.93): tado.sched_day_body (what is
sent, and what is refused before anything is) and heat.tado_sched_set (a request a day, the schedule read back and
kept, the day's allowance, a failure part-way), tado's answers stood in for."""
import ast, asyncio, calendar, json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import tado as TD
import schededit as SE  # (v1.3.188: the page's schedule changes moved here, loaded only for those)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


def refused(day, blocks):
    try:
        SE.sched_day_body(day, blocks)
        return None
    except ValueError as ex:
        return str(ex)


DAY = [['00:00', '06:30', 15], ['06:30', '07:30', 19.5], ['07:30', '24:00', 16]]
b = json.loads(SE.sched_day_body('MONDAY', DAY))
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
hsrc0 = src
src += '\n' + open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'schededit.py')).read()  # (both: the wrappers stay in heat)
keep = [x for x in ast.parse(src).body if isinstance(x, (ast.AsyncFunctionDef, ast.FunctionDef)) and x.name in ('tado_sched_set', '_sched_set', '_same_sched', 'tado_turn', 'tado_sched_read', '_sched_read', '_sched_keep', '_sched_drop', 'tado_sched', 'sched_every', 'sched_day_body', '_hm') or isinstance(x, ast.Assign) and getattr(x.targets[0], 'id', '') in ('DAY3', '_sedit') or isinstance(x, ast.ClassDef) and x.name == 'SchedError']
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


QUIET = [0]


async def _q1():
    QUIET[0] += 1


import time as _rt
g = {'tado': TD, 'time': type('t', (), {'time': staticmethod(lambda: NOW[0]), 'ticks_ms': staticmethod(lambda: int(_rt.monotonic() * 1000)),
                                       'ticks_diff': staticmethod(lambda a, b: a - b)}), 'TURN_WAIT_S': 0.3, 'weather': __import__('weather'),
     'tado_get': tado_get, 'tado_post': tado_post, 'asyncio': asyncio, 'json': json, 'os': os,
     'tado_st': {'busy': False}, 'web_quiet': _q1, 'gc': __import__('gc'), 'tlsres': type('t', (), {'take': staticmethod(lambda: None)}), 'sys': sys}
g['_sched_mod'] = lambda: type('M', (), {'_sched_set': staticmethod(g['_sched_set']), '_sched_read': staticmethod(g['_sched_read'])})  # (the module: these very functions, the stand-ins around them)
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
ok(not g['tado_st']['busy'], "tado's busy mark given back after the change")
# v1.3.168: a page's change takes tado's busy mark: waits for the night's work to finish, refused if it doesn't
g['tado_st']['busy'] = True
n0 = len(posted)
try:
    asyncio.run(g['tado_sched_set']('4', ['MONDAY'], NEW))
    ok(False, 'busy throughout: refused')
except OSError as ex:
    ok('try again' in str(ex) and len(posted) == n0 and g['tado_st']['busy'], 'tado busy throughout: refused after the wait, nothing sent, the other holder keeps its mark (%s)' % ex)


async def _free_soon():
    await asyncio.sleep(0.1)
    g['tado_st']['busy'] = False


async def _both():
    t = asyncio.create_task(_free_soon())
    r = await g['tado_sched_set']('4', ['MONDAY'], NEW)
    await t
    return r


r = asyncio.run(_both())
ok(len(posted) == n0 + 1 and r['schedule'] and not g['tado_st']['busy'], 'tado busy for a moment: the change waits for it, then is sent, the mark given back')
fail_on[0] = 'TUESDAY'
try:
    asyncio.run(g['tado_sched_set']('4', ['TUESDAY'], NEW))
except Exception:
    pass
fail_on[0] = None
ok(not g['tado_st']['busy'], "a change that fails: tado's busy mark given back all the same")
# the state loaded only once tado's turn is had: what the night's work counted while the change waited is kept


async def _count_then_free():
    await asyncio.sleep(0.1)
    st = TD.load_state()
    st['used'] = [st['used'][0], st['used'][1] + 50]
    TD.save_state(st)
    g['tado_st']['busy'] = False


async def _both2():
    t = asyncio.create_task(_count_then_free())
    await g['tado_sched_set']('4', ['MONDAY'], NEW)
    await t


u0 = TD.load_state()['used'][1]
g['tado_st']['busy'] = True
asyncio.run(_both2())
ok(TD.load_state()['used'][1] == u0 + 50 + 2, "requests counted by tado's other work during the wait kept (%d -> %d), the change's own two added" % (u0, TD.load_state()['used'][1]))
for nm in ('tado_sched_set', 'tado_sched_read'):
    body = src.split('async def %s(' % nm)[1].split('\nasync def ')[0]
    ok(body.index('await tado_turn()') < (body.index('load_state') if 'load_state' in body else 10 ** 9), nm + ': the turn taken before any state is loaded')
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
ok(got == {'read': ['4', '9'], 'not': []} and QUIET[0] == 0 and not g['tado_st']['busy'] and kept['9'] == [['MONDAY', '00:00', '24:00', 12.5]] and kept['_kinds'] == {'4': 'valves'} and TD.load_state()['used'][1] == 2,
   'rooms read again: only those asked for that exist, each once (2 requests), kept beside the rest')
for why, arg in (('no rooms', []), ('rooms it does not have', ['77'])):
    try:
        asyncio.run(g['tado_sched_read'](arg))
        ok(False, why)
    except ValueError:
        ok(TD.load_state()['used'][1] == 2, 'refused with nothing sent: ' + why)
# v1.3.167: "All" from the page: every room read as the night's read does (one connection, written as each comes,
# never every schedule held for the reply), a room that fails reported, the night's own record kept
names18 = dict(('%d' % r, 'Room') for r in range(1, 19))
s5 = TD.load_state()
s5.update(used=[0, 0], names=names18, sched_left=['3', '17', '40'], sched_err='3 of 18 rooms not read (x)')
TD.save_state(s5)
json.dump({'_kinds': {'1': 'valves'}, '17': [['MONDAY', '00:00', '24:00', 9.0]]}, open(TD.SCHED, 'w'))
HAVE.clear()
HAVE['FRIDAY'] = [['00:00', '24:00', 13.0]]
sessions, _S = [], TD.Session
TD.Session = lambda h: sessions.append(h) or type('S', (), {'close': lambda self: None})()
_tg = g['tado_get']


def tg_fail3(host, path, s, today, sess=None):
    if '/rooms/17/' in path:
        TD.spend(s, today)
        raise OSError('no reply')
    return _tg(host, path, s, today, sess)


g['tado_get'] = tg_fail3
src_read = src.split('async def _sched_read(')[1].split('\nasync def ')[0]
r = asyncio.run(g['tado_sched_read'](sorted(names18, key=int)))
kept = json.load(open(TD.SCHED))
st5 = TD.load_state()
ok(r['read'] == [k for k in sorted(names18, key=int) if k != '17'] and r['not'] and r['not'][0].startswith('17: '),
   'All: 17 of 18 read, the one that failed reported by room (%s)' % r['not'])
ok(len(sessions) == 1 and QUIET[0] == 0, 'one kept-open connection for them all, no waiting for the pages to go quiet (inside the page request)')
ok(kept['5'] == [['FRIDAY', '00:00', '24:00', 13.0]] and kept['17'] == [['MONDAY', '00:00', '24:00', 9.0]] and kept['_kinds'] == {'1': 'valves'},
   "each read room saved; the one that failed keeps the schedule it had; the kinds kept")
ok(st5.get('sched_left') == ['17'] and st5.get('sched_err') == '3 of 18 rooms not read (x)',
   "the night's rooms left for its retry: those saved here taken off, 17 still there, 40 (no such room now) dropped (%s)" % st5.get('sched_left'))
ok('out[r] = sc' not in src_read and 'tado_sched(s, today, rooms, True)' in src_read, 'the reply holds room ids only, never the schedules')
g['tado_get'] = _tg
r = asyncio.run(g['tado_sched_read'](['17']))
st5 = TD.load_state()
ok(r == {'read': ['17'], 'not': []} and 'sched_left' not in st5 and st5.get('sched_err') is None, "the last room left read from the page: the night's error cleared")
g['tado_st']['busy'] = True
try:
    asyncio.run(g['tado_sched_read'](['5']))
    ok(False, 'busy: refused')
except OSError as ex:
    ok('try again' in str(ex) and g['tado_st']['busy'], 'refused while the Pico is talking to tado already (%s), its busy mark left alone' % ex)
g['tado_st']['busy'] = False
g['tado_st']['pending'] = {'device': 'x'}
try:
    asyncio.run(g['tado_sched_read'](['5']))
    ok(False, 'a login under way: refused')
except OSError as ex:
    ok('try again' in str(ex) and not g['tado_st']['busy'], 'refused while a tado login is being made (polled meanwhile)')
g['tado_st']['pending'] = None
GET_FAIL[0] = True
try:
    asyncio.run(g['tado_sched_read'](['5', '6']))
    ok(False, 'none read: an error')
except OSError as ex:
    ok(str(ex).startswith('5: ') and not g['tado_st']['busy'], 'none read: an error naming the first room and why (%s), busy cleared' % ex)
GET_FAIL[0] = False


def tg_edit(host, path, s, today, sess=None):
    if '/rooms/6/' in path:
        g['_sedit'][0] += 1
        g['_sedit']['6'] = g['_sedit'][0]
    return _tg(host, path, s, today, sess)


g['tado_get'] = tg_edit
before = open(TD.SCHED).read()
try:
    asyncio.run(g['tado_sched_read'](['5', '6']))
    ok(False, 'changed meanwhile: an error')
except OSError as ex:
    ok('changed meanwhile' in str(ex) and open(TD.SCHED).read() == before, 'a schedule changed from the page during the read: nothing replaced, said so (%s)' % ex)
g['tado_get'] = _tg
TD.Session = _S
ok(asyncio.run(g['tado_sched'](TD.load_state(), 20800, None, True)) is None, 'from the page with no rooms: nothing (never the whole read, never sched_at moved)')
_ss = TD.save_state


def _bad_save(st):
    raise OSError('flash full')


g['tado'] = type('TDw', (), dict((k, getattr(TD, k)) for k in dir(TD) if not k.startswith('__')))
g['tado'].save_state = staticmethod(_bad_save)
g['tado'].Session = staticmethod(lambda h: type('S', (), {'close': lambda self: None})())
try:
    r = asyncio.run(g['tado_sched_read'](['5']))
    ok(r['read'] == ['5'], 'the state not saved after the schedules were: still told read (%s)' % r)
except OSError as ex:
    ok(False, 'the state not saved after the schedules were: still told read (%s)' % ex)
g['tado'] = TD
hsrc = src.split('async def tado_task(')[1]
night = hsrc[hsrc.index("tado_st['ran'] != today") - 200:hsrc.index("tado_st['ran'] != today")]
ok("not tado_st['busy']" in night, "the night's read never starts while a page read has tado (busy)")
fill = hsrc[hsrc.index("if tado_st['hours_left']"):hsrc.index("fill_hour(now)", hsrc.index("if tado_st['hours_left']"))]
ok("not tado_st['busy']" in fill, "the hours fill looks at busy again just before it starts (tado_now's wait came between)")
nsrc = src.split('async def tado_now(')[1].split('\nasync def ')[0]
ok(nsrc.index("if tado_st['busy']") > nsrc.index('await web_quiet()') and nsrc.index("if tado_st['busy']") < nsrc.index('tado_rooms('),
   "tado_now: busy looked at after its wait for quiet, before its request; its try not counted then")
s5 = TD.load_state()
s5.update(names={'4': 'A room', '9': 'Another'})
TD.save_state(s5)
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
# v1.3.188: the real loading - heat._sched_mod imports schededit.py, binds heat's names into it, and the callers let it
# go after (success or failure); every name the moved code uses is its own, an import, or one of NEEDS, all in heat
import builtins
hp = ast.parse(hsrc0)
htop = {getattr(n, 'name', None) for n in hp.body} | {t.id for n in hp.body if isinstance(n, ast.Assign) for t in ast.walk(n.targets[0]) if isinstance(t, ast.Name)}
ok(all(k in htop for k in SE.NEEDS), "every name schededit takes from heat is one of heat's own (%s)" % [k for k in SE.NEEDS if k not in htop])
sp = ast.parse(open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'schededit.py')).read())
stop = {getattr(n, 'name', None) for n in sp.body} | {t.id for n in sp.body if isinstance(n, ast.Assign) for tt in n.targets for t in ast.walk(tt) if isinstance(t, ast.Name)} | {a.asname or a.name for n in sp.body if isinstance(n, ast.Import) for a in n.names}
unres = set()
for n in sp.body:
    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
        loc = {a.arg for x in ast.walk(n) if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) for a in x.args.args} | {x.id for x in ast.walk(n) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)} | {x.name for x in ast.walk(n) if isinstance(x, ast.ExceptHandler) and x.name}
        unres |= {x.id for x in ast.walk(n) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load) and x.id not in loc | stop and not hasattr(builtins, x.id)}
ok(not unres, 'schededit.py: no name left unbound (%s)' % sorted(unres))
# --- Codex's bug hunt (2026-12-08)
s = TD.load_state(); s.update(home=77, gen='x', names={'4': 'A room', '9': 'Another'}, used=[s['used'][0], 0], quota=[20000, 19000, int(NOW[0])]); TD.save_state(s)
GET_FAIL[0] = False; fail_on[0] = None; LOST[0] = None
mon = [['MONDAY', '00:00', '12:00', 15.0], ['MONDAY', '12:00', '24:00', 15.0]]
json.dump({'4': mon, '_kinds': {'4': 'valves'}}, open(TD.SCHED, 'w'))
HAVE.clear(); HAVE['MONDAY'] = [['00:00', '12:00', 15.0], ['12:00', '24:00', 15.0]]
# 1. two pages: A saves the morning; B, still showing the old Monday, saves the afternoon: refused, A's change kept
posted.clear()
A = [['00:00', '12:00', 21], ['12:00', '24:00', 15]]
asyncio.run(g['tado_sched_set']('4', ['MONDAY'], A, mon))
ok(posted and HAVE['MONDAY'][0][2] == 21, "page A's change (it had the copy kept here): written")
posted.clear()
try:
    asyncio.run(g['tado_sched_set']('4', ['MONDAY'], [['00:00', '12:00', 15], ['12:00', '24:00', 19]], mon))
    ok(False, 'page B (its copy from before A saved): refused')
except ValueError as ex:
    ok(not posted and HAVE['MONDAY'][0][2] == 21 and 'changed' in str(ex), "page B, showing the schedule from before A's save: refused, nothing sent, A's change kept (%s)" % ex)
ok(not g['tado_st']['busy'], "...tado's busy mark given back")
cur = json.load(open(TD.SCHED))['4']
asyncio.run(g['tado_sched_set']('4', ['MONDAY'], [['00:00', '12:00', 21], ['12:00', '24:00', 19]], cur))
ok(HAVE['MONDAY'][1][2] == 19 and HAVE['MONDAY'][0][2] == 21, '...B opened again (the copy as kept now): written, both changes there')
asyncio.run(g['tado_sched_set']('4', ['MONDAY'], [['00:00', '24:00', 18]]))
ok(HAVE['MONDAY'] == [['00:00', '24:00', 18.0]], 'an older page (no copy sent): not checked, as before')
d0 = json.load(open(TD.SCHED)); cur = d0['4']; d0.pop('4'); json.dump(d0, open(TD.SCHED, 'w'))  # (a write not read back: the copy dropped)
posted.clear()
try:
    asyncio.run(g['tado_sched_set']('4', ['MONDAY'], [['00:00', '24:00', 11]], cur))
    ok(False, 'the copy here dropped: a page sending its copy refused')
except ValueError as ex:
    ok(not posted and 'Read from tado' in str(ex), "the room's copy dropped here (what tado has not known): a page's change refused until it's read again (%s)" % ex)
posted.clear()
try:
    asyncio.run(g['tado_sched_set']('4', ['MONDAY'], [['00:00', '24:00', 11]], []))
    ok(False, 'a page with no copy of the room either: refused')
except ValueError as ex:
    ok(not posted and 'Read from tado' in str(ex), '...a page with no copy of it either (was []): refused the same (%s)' % ex)
# 3. a day with an Off block: never written over (the Pico can't write one back); other days fine
json.dump({'4': [['MONDAY', '00:00', '06:00', None], ['MONDAY', '06:00', '24:00', 20.0], ['TUESDAY', '00:00', '24:00', 18.0]], '_kinds': {}}, open(TD.SCHED, 'w'))
posted.clear()
try:
    asyncio.run(g['tado_sched_set']('4', ['MONDAY', 'TUESDAY'], [['00:00', '24:00', 18]]))
    ok(False, 'a day with an Off block: refused')
except ValueError as ex:
    ok(not posted and 'Off' in str(ex) and 'Mon' in str(ex) and 'Tue' not in str(ex), 'a day with an Off block among the days: refused before anything is sent, said which (%s)' % ex)
asyncio.run(g['tado_sched_set']('4', ['TUESDAY'], [['00:00', '24:00', 19]]))
ok(posted == [('/homes/77/rooms/4/schedule', 'TUESDAY')], '...a day without one: written')
# 4. tado itself says few left (the Pico's own count fine): refused before anything is sent, not cut short part-way
json.dump({'4': [['MONDAY', '00:00', '24:00', 18.0]], '_kinds': {}}, open(TD.SCHED, 'w'))
NOW0 = NOW[0]; NOW[0] = int(_rt.time())  # (tado.left goes by the real clock: the page's clock the same for this one)
s = TD.load_state(); s['quota'] = [20000, 6, NOW[0], NOW[0] + 3600]; s['used'][1] = 0; TD.save_state(s)
posted.clear()
try:
    asyncio.run(g['tado_sched_set']('4', list(TD.WEEK), [['00:00', '24:00', 18]]))
    ok(False, 'tado says 6 left: 7 days refused (sent %s, state %s)' % (posted, TD.load_state().get('quota')))
except OSError as ex:
    ok(not posted and 'allowance' in str(ex), "tado says 6 left (3 kept back): 7 days refused before anything is sent (%s)" % ex)
s = TD.load_state(); s['quota'] = [20000, 19000, int(NOW[0])]; TD.save_state(s)
NOW[0] = NOW0

km = [x for x in hp.body if isinstance(x, ast.FunctionDef) and x.name == '_sched_mod']
exec(compile(ast.Module(km, []), 'heat.py', 'exec'), g)
for k in SE.NEEDS:
    g.setdefault(k, None)
sys.modules.pop('schededit', None)
g['tado_st']['busy'] = False
r = asyncio.run(g['tado_sched_read'](['4']))
ok(r['read'] == ['4'] and 'schededit' not in sys.modules and not g['tado_st']['busy'], 'a read through the real loading: done, schededit.py let go after (%s)' % r)
try:
    asyncio.run(g['tado_sched_set']('4', [], NEW))
    ok(False, 'refused: no day')
except ValueError:
    ok('schededit' not in sys.modules and not g['tado_st']['busy'], "a change refused: schededit.py let go all the same, tado's mark given back")
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
