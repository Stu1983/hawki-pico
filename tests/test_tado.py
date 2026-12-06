"""python3 tests/test_tado.py - tado's heating (firmware/tado.py): day reports -> hours, files, the daily allowance,
and the login / API answers (tado's servers stood in for)."""
import os, sys, json, struct, tempfile, calendar, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import tado as T
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


Z = lambda t: '%04d-%02d-%02dT%02d:%02d:%02d.000Z' % __import__('time').gmtime(t)[:6]
DAY0 = calendar.timegm((2026, 12, 3, 0, 0, 0))


def report(calls, temps=None, settings=None, day0=DAY0, hours=24):
    """A day report shaped as tado's: calls [(from, to, 'HIGH'|'MEDIUM'|'LOW')] in seconds after midnight."""
    a, b = day0 - 900, day0 + hours * 3600 + 900
    iv, t = [], a
    for s, e, v in sorted(calls):
        if day0 + s > t:
            iv.append({'from': Z(t), 'to': Z(day0 + s), 'value': 'NONE'})
        iv.append({'from': Z(day0 + s), 'to': Z(day0 + e), 'value': v})
        t = day0 + e
    iv.append({'from': Z(t), 'to': Z(b), 'value': 'NONE'})
    temps = temps if temps is not None else [(k * 900, 18.0 + (k % 2) * 0.02 - 0.01) for k in range(-1, hours * 4 + 1)]  # (a real sensor wobbles)
    settings = settings or [(-900, hours * 3600 + 900, 'ON', 18.0)]
    return {'interval': {'from': Z(a), 'to': Z(b)}, 'hoursInDay': hours, 'zoneType': 'HEATING',
            'callForHeat': {'dataIntervals': iv},
            'measuredData': {'insideTemperature': {'dataPoints': [{'timestamp': Z(day0 + s), 'value': {'celsius': c}} for s, c in temps]}},
            'settings': {'dataIntervals': [{'from': Z(day0 + s), 'to': Z(day0 + e), 'value': {'type': 'HEATING', 'power': p, 'temperature': {'celsius': g}} if p == 'ON' else {'type': 'HEATING', 'power': 'OFF'}} for s, e, p, g in settings]}}


ok(T.iso_t('2026-12-03T06:29:56.000Z') == DAY0 + 6 * 3600 + 29 * 60 + 56 and isinstance(T.iso_t('2026-12-03T06:29:56.600Z'), int), 'tado times: whole seconds')
r = report([(6 * 3600 + 1800, 7 * 3600 + 1800, 'HIGH'), (13 * 3600, 14 * 3600, 'LOW')])
a, b, calls, lows, hrs = T.parse(r)
ok((a, b) == (DAY0, DAY0 + 86400), 'the day is the report\'s, less the 15 minutes either side')
h6 = DAY0 // 3600 + 6
ok(hrs[h6][0] == 1800 and hrs[h6 + 1][0] == 1800 and hrs[h6 + 7][1] == 3600 and hrs[h6 + 7][0] == 0, 'HIGH asks the boiler; LOW is kept apart')
ok(len(hrs) == 24 and abs(hrs[h6][2] - 18.0) < 0.011 and hrs[h6][3] == 18.0, 'every hour, with its temperature and target')
r2 = report([(-600, 1800, 'MEDIUM'), (86000, 86400 + 600, 'HIGH')])
a2, b2, c2, l2, h2 = T.parse(r2)
ok(sum(v[0] for v in h2.values()) == 1800 + 400, 'calls running over the day\'s edges: only the part within the day')
ok(T.per_hour([(0, 7200), (3600, 5400), (100, 200)], 0, 10800) == {0: 3600, 1: 3600}, 'overlapping calls (two rooms at once) count once')
off = report([], settings=[(-900, 12 * 3600, 'ON', 20.0), (12 * 3600, 86400 + 900, 'OFF', 0)])
ao, bo, co, lo, ho = T.parse(off)
ok(ho[DAY0 // 3600 + 3][3] == 20.0 and ho[DAY0 // 3600 + 15][3] is None, 'a room switched off has no target')
gap = report([], temps=[(k * 900, 15.0 + (k % 2)) for k in range(0, 8)])
ag, bg, cg, lg, hg = T.parse(gap)
ok(abs(hg[DAY0 // 3600][2] - 15.5) < 1e-9 and hg[DAY0 // 3600 + 5][2] is None, 'temperature: the hour\'s average; none where there were no readings')
spring = report([], day0=calendar.timegm((2026, 3, 29, 0, 0, 0)), hours=23)
asp, bsp, _, _, hsp = T.parse(spring)
ok(bsp - asp == 23 * 3600 and len(hsp) == 23, 'the day the clocks go forward: 23 hours')

flat = report([], temps=[(k * 900, 20.0) for k in range(-1, 97)])
ok(T.parse(flat) is None, 'a room that did not exist yet (tado\'s flat 20.00 C, no calls): no report, not a cold quiet day')
for tt, what in (([], 'no readings at all'), ([(0, 18.0)], 'one reading'), ([(k * 900, 18.0) for k in range(97)], 'a flat 18.0')):
    ok(T.parse(report([], temps=tt)) is not None, 'a quiet day with %s: kept (a gap in the readings, not a room that did not exist)' % what)
real_quiet = report([], temps=[(k * 900, 17.0 + (k % 3) * 0.01) for k in range(-1, 97)])
ok(T.parse(real_quiet) is not None, 'a real room that never called for heat: kept (its temperature moves)')
nocall = report([]);
del nocall['callForHeat']
ok(T.parse(nocall) is None, 'a report without its calls: unknown (left out), not "no heat"')
w = report([], settings=[(-900, 60, 'ON', 10.0), (60, 3600, 'OFF', 0), (3600, 7200, 'ON', 30.0), (7200, 86400 + 900, 'OFF', 0)])
sw = T.summary(T.parse(w)[4])
ok(abs(sw[3] - (10 * 60 + 30 * 3600) / 3660) < 1e-6, 'the day\'s target: weighted by the time the room was on (%.2f)' % sw[3])
import io
full = report([(6 * 3600, 7 * 3600, 'HIGH'), (13 * 3600, 14 * 3600, 'LOW')], settings=[(-900, 3600, 'ON', 18.5), (3600, 86400 + 900, 'OFF', 0)])
full['weather'] = {'condition': {'dataIntervals': [{'from': Z(DAY0), 'to': Z(DAY0 + 60), 'value': {'state': 'SUN', 'temperature': {'celsius': 3}}}] * 50}}
full['stripes'] = {'dataIntervals': full['settings']['dataIntervals'] * 3}
for p_ in full['measuredData']['insideTemperature']['dataPoints']:
    p_['value']['fahrenheit'] = p_['value']['celsius'] * 1.8 + 32
txt = json.dumps(full, indent=1).encode()
for chunk in (1, 7, 512):
    bio = io.BytesIO(txt)
    pr = T.load_report(lambda n, bio=bio, chunk=chunk: bio.read(min(n, chunk)))
    ok(T.parse(pr) == T.parse(full), 'a report read as it arrives (in pieces of %d bytes): the same hours as decoded whole' % chunk)
ok('weather' not in pr and 'stripes' not in pr and 'fahrenheit' not in json.dumps(pr), '...keeping only what is used (%d of %d bytes)' % (len(json.dumps(pr)), len(txt)))
try:
    T.load_report(io.BytesIO(txt[:len(txt) // 2]).read)
    ok(False, 'a reply cut short: an error, not half a day')
except ValueError:
    ok(True, 'a reply cut short: an error, not half a day')
d = tempfile.mkdtemp()
rooms = {2: hrs, 7: T.parse(report([(6 * 3600, 7 * 3600, 'HIGH'), (20 * 3600, 21 * 3600, 'MEDIUM')]))[4]}
hc = calls + T.parse(report([(6 * 3600, 7 * 3600, 'HIGH'), (20 * 3600, 21 * 3600, 'MEDIUM')]))[2]
T.save_day(9467, rooms, hc, hc + lows, a, b, d)
hh = sorted(T.house(os.path.join(d, T.HFILE)).items())
ok(len(hh) == 24 and sum(x[1][0] for x in hh) == 3600 + 1800 + 3600 and sum(x[1][1] for x in hh) == sum(x[1][0] for x in hh) + 3600,
   'the house: asked the boiler 2.5 h (06:00-07:30 once, though both rooms called), 1 h more counting LOW')
rr = T.room_days(os.path.join(d, T.RFILE))
ok(sorted((k[0], k[1], v[0], v[1]) for k, v in rr.items()) == [(9467, 2, 60, 60), (9467, 7, 120, 0)] and abs(rr[(9467, 2)][2] - 18.0) < 0.13 and rr[(9467, 2)][3] == 18.0,
   'each room\'s day: boiler and LOW minutes, temperature and target (to a quarter degree)')
T.save_day(9468, {3: T.parse(report([(-900, 86400 + 900, 'HIGH')]))[4]}, [], [], DAY0, DAY0 + 86400, d)
ok(T.room_days(os.path.join(d, T.RFILE))[(9468, 3)][0] == 1440, 'a room calling all day: 24 hours, not cut short')
rq = report([(6 * 3600 + 1800, 7 * 3600 + 1800, 'HIGH'), (13 * 3600, 14 * 3600, 'LOW')], settings=[(-900, 6 * 3600, 'ON', 15.0), (6 * 3600, 22 * 3600, 'ON', 19.5), (22 * 3600, 86400 + 900, 'OFF', 0)])
q = T.parse_q(rq)
ok(q[0] == DAY0 and q[1] == 96 and len(q[2]) == 96 and abs(q[2][0] / 4 - 10 - 18.0) < 0.26 and q[3] == [(0, T._q4(15.0)), (24, T._q4(19.5)), (88, 255)] and q[4] == [(0, 0), (26, 3), (30, 0), (52, 1), (56, 0)],
   'a room\'s day in 15 minutes: temperatures, the target as it changed (off at 22:00), calls as they changed')
T.save_q(9467, q[0], [T.room_q(2, q), T.room_q(7, T.parse_q(report([])))], d)
rr2 = T.room_range(2, 9460, 9470, d)
import struct as _s
ok(len(rr2) == 6 + 3 + 96 + 1 + 3 * 2 + 1 + 5 * 2 and _s.unpack_from('<HIHB', rr2, 0) == (9467, DAY0, 2, 96), 'one room\'s 15 minutes read back for the page (%d bytes a day)' % len(rr2))
ok(T.room_range(7, 9467, 9467, d)[6:8] == _s.pack('<H', 7) and T.room_range(9, 9467, 9467, d) == b'', 'the other room found, a room not there: nothing')
ok(T.parse_q(report([], temps=[(k * 900, 20.0) for k in range(-1, 97)])) is None, 'tado\'s stand-in day: no 15 minutes either')
with open(os.path.join(d, T.RFILE), 'ab') as f:
    f.write(b'xyz')  # (a block cut short by a power cut)
with open(os.path.join(d, T.HFILE), 'ab') as f:
    f.write(b'\x01\x02\x03\xff')
T.save_day(9469, {3: T.parse(report([]))[4]}, [], [], DAY0, DAY0 + 86400, d)
r3 = T.room_days(os.path.join(d, T.RFILE))
ok((9469, 3) in r3 and (9467, 2) in r3 and len(T.house(os.path.join(d, T.HFILE))) == 24,  # (the same day's hours each time here)
   'a block cut short is trimmed before the next day is added (both files read rightly after)')
d4 = tempfile.mkdtemp()
open(os.path.join(d4, T.HFILE), 'wb').write(b'HK')  # (the power went while the mark at the start was written)
open(os.path.join(d4, T.RFILE), 'wb').write(b'H')
T.save_day(9470, {3: T.parse(report([(3600, 7200, 'HIGH')]))[4]}, T.parse(report([(3600, 7200, 'HIGH')]))[2], [], DAY0, DAY0 + 86400, d4)
ok(len(T.house(os.path.join(d4, T.HFILE))) == 24 and (9470, 3) in T.room_days(os.path.join(d4, T.RFILE)), 'a mark cut short at the start: the file started again, what follows read rightly')
# the old files (before v1.3.59) converted once, the same figures
d2 = tempfile.mkdtemp()
with open(os.path.join(d2, T.OLDH), 'wb') as f:
    for h in range(DAY0 // 3600 - 48, DAY0 // 3600):
        f.write(struct.pack('<IHH', h, (h % 7) * 400, (h % 5) * 700))
with open(os.path.join(d2, T.OLDR), 'wb') as f:
    for dd in (9460, 9461):
        for rm in (1, 2, 40):
            f.write(struct.pack('<HHHHhh', dd, rm, dd - 9400 + rm, 30, 1712 + rm, -32768 if rm == 40 else 1800))
import asyncio
got = asyncio.run(T.migrate(d2))
hn, rn = T.house(os.path.join(d2, T.HFILE)), T.room_days(os.path.join(d2, T.RFILE))
ok(not os.path.exists(os.path.join(d2, T.OLDH)) and not os.path.exists(os.path.join(d2, T.OLDR)) and len(hn) == 48 and len(rn) == 6, 'the old tado files converted, the old ones gone (%s)' % got)
ok(all(abs(hn[h][0] - (h % 7) * 400) <= 30 and abs(hn[h][1] - (h % 5) * 700) <= 30 for h in hn) and rn[(9461, 40)][3] is None and rn[(9460, 2)][0] == 62 and abs(rn[(9460, 1)][2] - 17.13) < 0.13,
   '...the same figures (to the minute, to a quarter degree; no target stays none)')
ok(asyncio.run(T.migrate(d2)) == {}, 'converted once only')
open(os.path.join(d, 'td_9000.bin'), 'w').close()
open(os.path.join(d, 'tq_9000.bin'), 'w').close()
T.tidy(9470, d)
ok(not os.path.exists(os.path.join(d, 'td_9000.bin')) and not os.path.exists(os.path.join(d, 'tq_9000.bin')) and os.path.exists(os.path.join(d, 'tq_9467.bin')), 'rooms\' 15 minutes older than 31 days go (and the old hourly files)')

s = {'used': [0, 0], 'done': [], 'first': 9500}
ok(T.plan(s, 9500, 18) == [9499, 9498], 'with 18 rooms: yesterday and the day before (2 x 18 + 1, and 15 kept for the day\'s "now" readings, within 60)')
s['done'] = T.runs_of([9499, 9498])
ok(T.plan(s, 9500, 18) == [9497, 9496], 'next: the next days back')
s['done'] = T.runs_of(range(9500 - 31, 9500))
ok(T.plan(s, 9501, 18) == [9500], 'all filled in: only yesterday')
s2 = {'used': [9500, 50], 'done': [], 'first': 9500}
ok(T.plan(s2, 9500, 18) == [], 'requests already used today: nothing more')
try:
    T.spend({'used': [9500, 3], 'quota': [100, 2, (9500 + 10957) * 86400 + 600]}, 9500)
    ok(False, 'tado says next to none left today (other apps on the account): stops')
except T.Limit:
    ok(True, 'tado says next to none left today (other apps on the account): stops')
ok(T.budget({'quota': [20000, 8000, 0]}) == 3000 and T.budget({'quota': [100, 90, 0]}) == 60 and T.budget({}) == 60, 'the budget follows tado\'s allowance (60 on the free 100, more on a bigger one)')
try:
    T.spend({'used': [9500, T.BUDGET]}, 9500)
    ok(False, 'never past the day\'s allowance')
except T.Limit:
    ok(True, 'never past the day\'s allowance')
s3 = {'used': [9499, T.BUDGET]}
T.spend(s3, 9500)
ok(s3['used'] == [9500, 1], 'a new day: the count starts again')

# the login and the API, tado's servers stood in for
answers = []
T.req = lambda host, method, path, body=None, token=None, **k: answers.pop(0)
T.get_json = lambda host, path, token, **k: (lambda r: (r[0], json.loads(r[1]) if r[0] == 200 else None))(answers.pop(0))
answers.append((200, json.dumps({'device_code': 'DEV', 'user_code': 'ABC123', 'verification_uri_complete': 'https://login.tado.com/oauth2/device?user_code=ABC123', 'interval': 5, 'expires_in': 300}).encode()))
st = T.start()
ok(st['code'] == 'ABC123' and st['device'] == 'DEV' and st['every'] == 5 and st['link'].endswith('ABC123'), 'a login started: link and code')
answers.append((400, b'{"error":"authorization_pending"}'))
ok(T.poll('DEV') is None, 'not approved yet: waits')
answers.append((400, b'{"error":"expired_token"}'))
try:
    T.poll('DEV')
    ok(False, 'ran out of time: said')
except T.Expired as ex:
    ok('ran out of time' in str(ex), 'ran out of time: said')
answers.append((200, b'{"access_token":"A","refresh_token":"R2","expires_in":599}'))
ok(T.poll('DEV')['refresh_token'] == 'R2', 'approved: the tokens')
answers.append((400, b'{"error":"invalid_grant"}'))
try:
    T.refresh('R')
    ok(False, 'a refresh token no longer valid: connect again')
except T.Expired:
    ok(True, 'a refresh token no longer valid: connect again')
answers.append((429, b'{}'))
try:
    T.api(T.API, '/x', 'A')
    ok(False, 'tado says too many: stops for the day')
except T.Limit:
    ok(True, 'tado says too many: stops for the day')
answers.append((404, b'{}'))
try:
    T.api(T.API, '/api/v2/homes/1/zones/9/dayReport?date=2026-11-01', 'A')
    ok(False, 'no report for a room that day (added since): said as such')
except T.NoReport:
    ok(True, 'no report for a room that day (added since): said as such')
answers.append((404, b'{}'))
try:
    T.api(T.HOPS, '/homes/1/rooms', 'A')
    ok(False, 'any other 404: an error')
except T.NoReport:
    ok(False, 'any other 404: an error')
except OSError:
    ok(True, 'any other 404: an error')
answers.append((200, b'[{"id": 2, "name": "Room"}]'))
ok(T.api(T.HOPS, '/homes/1/rooms', 'A') == [{'id': 2, 'name': 'Room'}], 'an answer read')
ok(T._form({'a': 'x y&z', 'b': 1}) == 'a=x%20y%26z&b=1', 'form fields escaped')
answers.append((400, b'{"error":"invalid_request for someone@example.com"}'))
try:
    T.poll('DEV')
except T.Expired as ex:
    ok('@' not in str(ex) and 'example' not in str(ex), 'an error from tado shows its code word only: %s' % ex)

# the days read, as runs (v1.3.62): adding in any order, joining runs, an old state file's list
import random
days = random.Random(5).sample(range(9000, 9400), 300)
st = {}
for d in days:
    T.done_add(st, d)
ok(st['done'] == T.runs_of(days) and T.done_n(st) == 300, 'days added in any order: the same runs as made at once (%d runs)' % len(st['done']))
ok(all(T.done_has(st, d) for d in days) and not any(T.done_has(st, d) for d in set(range(8990, 9410)) - set(days)), '...each day found, no other')
d = tempfile.mkdtemp()
with open(d + '/' + T.SFILE, 'w') as f:
    json.dump({'done': [5, 3, 4, 9], 'used': [0, 0]}, f)
ok(T.load_state(d)['done'] == [[3, 5], [9, 9]], "an old state file's list of days: read as runs")
# each room's kind (hops /roomsAndDevices): a wall thermostat before a free-standing sensor before radiator valves
j = {'rooms': [{'roomId': 2, 'devices': [{'type': 'RU04'}, {'type': 'VA04'}]}, {'roomId': 40, 'devices': [{'type': 'SU04'}, {'type': 'VA04'}]},
               {'roomId': 5, 'devices': [{'type': 'VA04'}]}, {'roomId': 7, 'devices': []}, {'bad': 1}], 'otherDevices': [{'type': 'IB02'}]}
ok(T.kinds_parse(j) == {'2': 'wall', '40': 'sensor', '5': 'valves'} and T.kinds_parse(None) == {}, 'each room\'s kind from its devices (wall thermostat, free-standing sensor, radiator valves); a room without devices not guessed')
ok(T.keep_for('/homes/7/roomsAndDevices') == T.DKEEP, 'the rooms-and-devices reply read as it arrives, types only')
# minutes below its target (v1.3.88): each quarter hour on and below its target, in the day's summary and the record
bt = report([], temps=[(k * 900, 17.0 if 24 <= k < 48 else 19.0) for k in range(-1, 97)], settings=[(-900, 86400 + 900, 'ON', 18.0)])
sb = T.summary(T.parse(bt)[4])
ok(sb[4] == 24 * 900, 'six hours at 17 against 18 set: 360 minutes below its target (%d s)' % sb[4])
off2 = report([], temps=[(k * 900, 12.0) for k in range(-1, 97)], settings=[(-900, 86400 + 900, 'OFF', 0)])
ok(T.summary(T.parse(off2)[4])[4] == 0, 'a room switched off is never below its target')
dB = tempfile.mkdtemp()
T.room_day(9600, [(3, 600, 300, 17.0, 18.0, 21600), (4, 0, 0, 19.0, 18.0)], os.path.join(dB, T.RFILE))
rb = T.room_days(os.path.join(dB, T.RFILE))
ok(rb[(9600, 3)][4] == 360 and rb[(9600, 4)][4] is None, 'kept and read back: 360 minutes; a row without them unknown')
# the room days kept before v1.3.88 (HKR1) converted once: the minutes below from a day's 15-minute file, else unknown
dC = tempfile.mkdtemp()
old = bytearray(T.RMAG1)
for day in (9601, 9602):
    old += struct.pack('<HB', day, 2) + struct.pack(T.RITEM1, 3, 60, 30, T._q4(17.0), T._q4(18.0)) + struct.pack(T.RITEM1, 4, 0, 0, T._q4(19.0), T._q4(18.0))
open(os.path.join(dC, T.RFILE), 'wb').write(bytes(old))
temps = bytes([T._q4(17.0)] * 40 + [T._q4(19.0)] * 56)
blk = struct.pack('<HB', 3, 96) + temps + bytes([1, 0, T._q4(18.0)]) + bytes([0])
open(os.path.join(dC, 'tq_9602.bin'), 'wb').write(T.QMAG + struct.pack('<HI', 9602, 0) + blk)
ok(T.q_below(9602, dC) == {3: 600}, "a day's 15-minute file: 40 quarter hours below, 600 minutes (%s)" % T.q_below(9602, dC))
import asyncio as _aio
got = _aio.run(T.migrate(dC))
rc = T.room_days(os.path.join(dC, T.RFILE))
ok(open(os.path.join(dC, T.RFILE), 'rb').read(4) == T.RMAG and rc[(9602, 3)][4] == 600 and rc[(9601, 3)][4] is None and rc[(9602, 4)][4] is None and rc[(9601, 3)][0] == 60,
   'HKR1 converted to HKR2 once: the minutes below from the 15-minute file where there is one, else unknown, the rest as it was (%s)' % got)
ok(_aio.run(T.migrate(dC)) == {}, '...once only')
dF = tempfile.mkdtemp()
open(os.path.join(dF, T.RFILE), 'wb').write(bytes(old))
open(os.path.join(dF, T.OLDR), 'wb').write(struct.pack(T.RREC, 9500, 3, 2, 1, 1700, 1800))
_aio.run(T.migrate(dF)); rF = T.room_days(os.path.join(dF, T.RFILE))
ok((9500, 3) in rF and (9601, 3) in rF and (9602, 4) in rF and rF[(9601, 3)][0] == 60 and rF[(9500, 3)][0] == 2,
   'the oldest room file and an HKR1 one together: every day kept, read rightly (%s)' % sorted(rF))
dE = tempfile.mkdtemp(); fE = os.path.join(dE, T.RFILE); open(fE, 'wb').write(bytes(old))
try:
    T.room_day(9603, [(3, 60, 0, 17.0, 18.0, 600)], fE); okE = False
except OSError:
    okE = True
ok(okE and open(fE, 'rb').read() == bytes(old), 'a file not yet converted: the night\'s room day refused, the file untouched')
# every room's 15 minutes a day at a time (v1.3.91, /api/tado?f=qa): each day's file once, framed with its length
dQ = tempfile.mkdtemp()
def _blk(rid, n, t):
    return struct.pack('<HB', rid, n) + bytes([T._q4(t)] * n) + bytes([1, 0, T._q4(18.0)]) + bytes([1, 0, 0])
for day in (9700, 9702):
    open(os.path.join(dQ, 'tq_%d.bin' % day), 'wb').write(T.QMAG + struct.pack('<HI', day, day * 7) + _blk(3, 96, 17.0) + _blk(5, 96, 19.0))
open(os.path.join(dQ, 'tq_9701.bin'), 'wb').write(b'XXXX' + bytes(20))
parts = list(T.q_all(9699, 9703, dQ))
ok(len(parts) == 2 and all(struct.unpack_from('<H', p, 6)[0] == len(p) - 8 for p in parts) and parts[0][:6] == struct.pack('<HI', 9700, 9700 * 7),
   'every room a day at a time: the two good days, each framed with its own length, a bad file left out')
ok(all(T.room_range(3, 9700, 9700, dQ)[6:] == parts[0][8:8 + len(_blk(3, 96, 17.0))] for _ in [0]), "...each room's block as room_range sends it")
# each room's heating on, hour by hour (v1.3.96): minutes on (asking + LOW) a nibble an hour, 4-minute steps
dH = tempfile.mkdtemp(); fH = os.path.join(dH, T.OFILE)
r1 = report([(3600, 5400, 'HIGH'), (5400, 7200, 'LOW'), (36000, 36000 + 600, 'MEDIUM')])
p1 = T.parse(r1)
T.save_hours(9700, p1[0], (p1[1] - p1[0]) // 3600, {3: p1[4], 12: T.parse(report([]))[4]}, fH)
hr = T.hours_read(fH)
ok(hr[(9700, 3)][1][:3] == [0, 60, 0] and hr[(9700, 3)][1][10] == 12 and sum(hr[(9700, 12)][1]) == 0 and len(hr[(9700, 3)][1]) == 24,
   "each room's minutes on an hour: 60 (half asking, half keeping temperature), 10 minutes as 12 (4-minute steps, rounded), none (%s)" % hr[(9700, 3)][1][:12])
with open(fH, 'ab') as f:
    f.write(b'\x01\x02\x03')  # (the power went mid-write)
T.save_hours(9701, p1[0] + 86400, 23, {3: p1[4]}, fH)
part = report([(3600, 7200, 'HIGH')])
part['callForHeat']['dataIntervals'] = [i for i in part['callForHeat']['dataIntervals'] if T.iso_t(i['to']) > DAY0 + 12 * 3600] or [{'from': part['interval']['from'], 'to': part['interval']['to'], 'value': 'NONE'}]
part['callForHeat']['dataIntervals'][0]['from'] = '%04d-%02d-%02dT12:00:00.000Z' % time.gmtime(DAY0)[:3]
pp = T.parse(part)
fP = os.path.join(dH, 'p.bin')
T.save_hours(9703, pp[0], 24, {5: pp[4]}, fP)
hp = T.hours_read(fP)[(9703, 5)][1]
ok(hp[:12] == [None] * 12 and hp[13] == 0, "a report whose calls start at noon: the hours before not known (not 'off'), those after known (%s)" % hp[10:14])
ok(T.hours_days(fH) == {9700, 9701} and len(T.hours_read(fH)[(9701, 3)][1]) == 23, 'a block cut short trimmed before the next; a 23-hour day kept as 23 hours')
dS = tempfile.mkdtemp()
T.save_day(9702, {3: p1[4]}, p1[2], p1[2] + p1[3], p1[0], p1[1], dS)
ok(T.hours_days(os.path.join(dS, T.OFILE)) == {9702}, "each night's day saved: its rooms' hours too")
# the room days from a day on (v1.3.103: the page's first load asks for the last weeks only)
dG = tempfile.mkdtemp(); fG = os.path.join(dG, T.RFILE)
for day in (9700, 9701, 9705, 9702, 9706):  # (9702 written late, out of order)
    T.room_day(day, [(3, 600, 300, 17.0, 18.0, 60), (4, 0, 0, 19.0, 18.0, 0)], fG)
whole = open(fG, 'rb').read()
def cut(day0):
    return b''.join(whole[o:o + n] for o, n in T.room_segs(day0, fG))
open(fG + '.c', 'wb').write(cut(9702))
got = sorted(set(d for d, _ in T.room_days(fG + '.c')))
ok(got == [9702, 9705, 9706] and cut(0) == whole and T.room_segs(0, fG) == [[0, len(whole)]] and cut(9999) == T.RMAG,
   'the room days from a day on: its mark and just those blocks, wherever they sit (%s); from the start: the whole file as one part' % got)
with open(fG, 'ab') as f:
    f.write(b'\x01\x02\x03\x04\x05')
ok(cut(9706) == cut(9706)[:4] + whole[-(3 + 2 * struct.calcsize(T.RITEM)):], 'a block cut short at the end: left out')
ok(T.room_segs(0, os.path.join(dG, 'none.bin')) == [] and T.room_segs(0, os.path.join(dC, 'tq_9602.bin')) == [], 'no file, or another format: nothing')
# the rooms' kinds on their own
dK = tempfile.mkdtemp()
ok(T.kinds_file(dK) is False, 'no schedules file: no kinds file')
json.dump({'3': [['MONDAY', '00:00', '24:00', 15.0]], '_kinds': {'3': 'wall', '4': 'valves'}}, open(os.path.join(dK, T.SCHED), 'w'))
ok(T.kinds_file(dK) is True and json.load(open(os.path.join(dK, T.KFILE))) == {'3': 'wall', '4': 'valves'}, "the kinds kept on their own, from the schedules' file once")
T.kinds_keep({'3': 'sensor'}, dK)
ok(T.kinds_file(dK) is True and json.load(open(os.path.join(dK, T.KFILE))) == {'3': 'sensor'}, '...then as the weekly read writes them (never overwritten from the old place)')
# the room list read a room at a time (v1.3.111): where each element of the reply's array is, and the same result as
# reading the whole reply
import io as _io, random as _rnd
rr = _rnd.Random(3)


def _room(k):
    return {'id': k, 'name': rr.choice(['Kitchen', 'A "quoted" room', 'Brackets ]}[{ , in a name', 'back\\\\slash\\\\', 'Caf\u00e9 \U0001F600']),
            'sensorDataPoints': {'insideTemperature': {'value': 18.5 + k, 'fahrenheit': 65.3}, 'humidity': {'percentage': 55}},
            'setting': {'power': rr.choice(['ON', 'OFF']), 'temperature': rr.choice([None, {'value': 19.0}])},
            'heatingPower': {'percentage': rr.randint(0, 100)}, 'other': [1, [2, {'x': ']'}], 'y'], 'connection': {'state': 'CONNECTED'}}


badR = 0
for it in range(200):
    rooms = [_room(k) for k in range(rr.randint(0, 20))]
    body = json.dumps(rooms, ensure_ascii=rr.random() < 0.5, separators=rr.choice([(',', ':'), (', ', ': ')]), indent=rr.choice([None, 1])).encode()
    body = rr.choice([b'', b' \n']) + body + rr.choice([b'', b'\n'])
    whole = T.load_report(_io.BytesIO(body).read, b'', T.RKEEP)
    naps = []

    async def nap():
        naps.append(1)
    got = _aio.run(T.rooms_read(body, None, nap))
    if got != whole or len(naps) != len(rooms) or [json.loads(body[a:e]) for a, e in T.json_items(body)] != rooms:
        badR += 1
ok(badR == 0, 'the room list a room at a time: the same as reading the whole reply, a pause after each room, names with quotes, brackets and commas in them (%d wrong of 200)' % badR)
for what, bb in (('not a list', b'{"a": 1}'), ('cut short', b'[{"id": 1}, {"id"'), ('cut in a string', b'[{"name": "abc'), ('nothing', b''), ('two commas', b'[1,,2]'), ('wrong close', b'[1}'),
                 ('a comma then nothing', b'[1,]'), ('more after the list', b'[]junk'), ('two values with a space', b'[1 2]')):
    try:
        list(T.json_items(bb))
        ok(False, 'refused: ' + what)
    except ValueError:
        ok(True, 'a reply that is ' + what + ': refused')
ok(list(T.json_items(b'[]')) == [] and list(T.json_items(b' [ 1 , "a,]" , [2] ] ')) == [(3, 4), (7, 12), (15, 18)], 'an empty list; plain values and strings as elements, each exactly its own bytes')
for bb in (b'[{]]', b'[wat]', b'[{"id":1},]', b'[{"id":1}] x', b'[1 "a"]', b'[{"id":1} {"id":2}]', b'[\x00{"id":1}]', b'["a" [1]]'):
    try:
        _aio.run(T.rooms_read(bb))
        ok(False, 'rooms_read refuses %r' % bb)
    except ValueError:
        ok(True, 'a room list json.loads would refuse (%s): refused' % bb.decode())
# the night's read keeps each room small as it goes (v1.3.122: pack_room, union): what is saved is byte for byte the same
import random
rnd = random.Random(7)


def one_day(nrooms, hours=24, shift=0):
    rooms, hc, ha, ab = {}, [], [], None
    for r in range(1, nrooms + 1):
        calls, t = [], rnd.randrange(0, 3000)
        while t < hours * 3600 - 2000 and rnd.random() < 0.9:
            e = t + rnd.randrange(60, 5000)
            calls.append((t, min(e, hours * 3600), rnd.choice(('HIGH', 'MEDIUM', 'LOW', 'LOW'))))
            t = e + rnd.randrange(0, 4000)
        temps = [(k * 900, 15 + rnd.random() * 8) for k in range(-1, hours * 4 + 1) if rnd.random() < 0.95]
        sets = [(-900, 30000, 'ON', 17.0 + r % 4), (30000, hours * 3600 + 900, rnd.choice(('ON', 'OFF')), 20.5)]
        pr = T.parse(report(calls, temps, sets, day0=DAY0 + (shift * 3600 if r == 2 else 0), hours=hours))
        if pr is None:
            continue
        a, b, c, l, hrs = pr
        rooms[r] = hrs
        hc += c
        ha += c + l
        ab = ab or (a, b)
    return rooms, hc, ha, ab


def files(d):
    return dict((n, open(os.path.join(d, n), 'rb').read()) for n in sorted(os.listdir(d)))


same = True
for trial in range(40):
    hours = (24, 24, 23, 25)[trial % 4]
    rooms, hc, ha, ab = one_day(rnd.randrange(1, 19), hours, shift=(0, 0, 1, -2)[trial % 4] if trial > 20 else 0)
    if not ab:
        continue
    d1, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
    T.save_day(9000 + trial, rooms, hc, ha, ab[0], ab[1], d1)
    packed, uc, ua = {}, [], []
    for r in sorted(rooms):  # (as heat._days: a room at a time)
        packed[r] = T.pack_room(rooms[r])
    uc, ua = T.union(hc), T.union(ha)
    step_c, step_a = [], []
    for k in range(0, len(hc), 5):  # (joined a few at a time, as the rooms come in: the same as all at once)
        step_c = T.union(step_c + hc[k:k + 5])
    for k in range(0, len(ha), 7):
        step_a = T.union(step_a + ha[k:k + 7])
    same = same and step_c == uc and step_a == ua
    T.save_day(9000 + trial, packed, step_c, step_a, ab[0], ab[1], d2)
    f1, f2 = files(d1), files(d2)
    same = same and f1 == f2 and len(f1) >= 3 and all(len(v) > 8 for v in f1.values())
    same = same and bytes(T.hours_block(9000 + trial, ab[0], hours, rooms)) == bytes(T.hours_block(9000 + trial, ab[0], hours, packed))
    same = same and all(T.summary(packed[r]) == T.summary(rooms[r]) for r in rooms)
ok(same, '40 random days (1-18 rooms, 23/24/25 hours, a room whose day starts at another hour): the files saved from rooms kept packed and calls joined as they come are the same bytes as before')
rooms, hc, ha, ab = one_day(18)
d1, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
T.save_hours(77, ab[0], 24, rooms, os.path.join(d1, 'o'))
T.save_hours(77, ab[0], 24, dict((r, T.pack_room(v)) for r, v in rooms.items()), os.path.join(d2, 'o'))
ok(files(d1) == files(d2) and len(files(d1)['o']) > 18 * 18, "the hours' back-fill (save_hours): the same bytes from packed rooms")
ok(T.union([]) == [] and T.union([(5, 9), (1, 3), (3, 4), (8, 12), (20, 20), (30, 25), (40, 50, 'x')]) == [(1, 4), (5, 12), (40, 50)],
   'union: sorted, overlapping and touching ones joined, empty and backward ones dropped, extra fields ignored')
iv = [(rnd.randrange(0, 90000), 0) for _ in range(300)]
iv = [(s, s + rnd.randrange(-50, 4000)) for s, _ in iv]
ok(T.per_hour(T.union(iv), 3000, 80000) == T.per_hour(iv, 3000, 80000) and len(T.union(iv)) < 60, 'per_hour of the joined list is per_hour of them all (300 random intervals -> %d)' % len(T.union(iv)))
pk = T.pack_room(rooms[1])
ok(pk[0] == 'p' and len(pk[5]) == 24 and pk[3] == 24 and T.pack_room({})[3] == 0 and T.summary(T.pack_room({})) == T.summary({}), 'a packed room: a byte an hour; no hours at all packs too')
ok(sys.getsizeof(pk[5]) + 200 < sum(sys.getsizeof(v) for v in rooms[1].values()), 'and is a fraction of the size')
hsrc = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'heat.py')).read()
ok(hsrc.count('tado.pack_room(') == 2 and 'got[int(rid)] = hrs' not in hsrc and 'got[int(rid)] = pr[4]' not in hsrc and 'hc = tado.union(hc + calls)' in hsrc
   and 'ha = tado.union(ha + calls + lows)' in hsrc, "heat.py: the night's read and the back-fill both keep rooms packed, the house's calls joined")
# v1.3.131: iso_t's quick way (the date kept, the time read from its digits): the same answer as the long way for
# anything at all, the same refusal for what the long way refuses
import random as _rnd
_r = _rnd.Random(41)


def _both(s):
    out = []
    for f in (T.iso_t, T._iso_slow):
        try:
            out.append(('v', f(s)))
        except Exception as ex:
            out.append(('x', type(ex).__name__))
    return out


def _stamp():
    return '%04d-%02d-%02dT%02d:%02d:%02d.%03dZ' % (_r.choice((2025, 2026, 2027, 2000, 2100)), _r.randint(1, 12), _r.randint(1, 28), _r.randint(0, 23), _r.randint(0, 59),
                                                    _r.randint(0, 59), _r.choice((0, 0, 0, 1, 499, 500, 999, _r.randint(0, 999))))


same, n_ok = True, 0
days = [_stamp()[:10] for _ in range(6)]
for _ in range(4000):
    s = _r.choice(days) + _stamp()[10:]  # (a few dates, in any order: the kept date changes and comes back)
    a, b = _both(s)
    same = same and a == b and a[0] == 'v' and a[1] == calendar.timegm(time.strptime(s[:19], '%Y-%m-%dT%H:%M:%S')) + (s[20] >= '5')
ok(same, 'iso_t: 4,000 times written the usual way on six dates in any order: as the long way, and as the calendar says')
ODD = '0123456789-+.:TZ zx'
same, n_bad = True, 0
for _ in range(6000):
    s = list(_r.choice(days) + _stamp()[10:])
    k = _r.random()
    if k < 0.5:
        for _ in range(_r.randint(1, 2)):
            s[_r.randrange(len(s))] = _r.choice(ODD)
    elif k < 0.65:
        s = s[:_r.randrange(len(s) + 1)]
    elif k < 0.8:
        s = s[:19] + list(_r.choice(('', 'Z', '.5', '.49Z', '.5000Z', '+01:00', '.000+01:00', '.500-02:30', '.000z', '.0001')))
    else:
        s.insert(_r.randrange(len(s)), _r.choice(ODD))
    s = ''.join(s)
    a, b = _both(s)
    n_bad += a[0] == 'x'
    if a != b:
        same = False
        print('   differs: %r quick %r long %r' % (s, a, b))
ok(same and n_bad > 500, 'iso_t: 6,000 times written oddly (characters changed, cut short, other endings, a character too many): the same answer or the same refusal as the long way (%d refused)' % n_bad)
for bad in (None, 5, b'2026-12-03T06:29:56.000Z', ['2'] * 24):
    a, b = _both(bad)
    ok(a == b or a[0] == b[0] == 'x', 'iso_t: not text (%r): refused either way (%s, %s)' % (type(bad).__name__, a, b))
for odd in ('2026\U0001f60012T03:06:29.56000xZ', '\x00026-12-03T06:29:56.000Z', '?' * 24, '2026-12-03T06:29:5\u0666.000Z', '2026-12-0\u0663T06:29:56.000Z'):
    r1 = [_both(odd), _both(odd)]  # (twice: the second time with whatever the first left kept)
    ok(all(a == b for a, b in r1), 'iso_t: %r, twice: as the long way (Codex: characters that are not ASCII moved the places; the first kept date matched a NUL)' % odd)
ok(len(T._ISO[0]) in (10, 25), 'iso_t: what is kept at first is longer than any time it could be the start of')
T._ISO[0], T._ISO[1] = '?' * 25, 0
ok(T.iso_t('2026-12-03T06:29:56.000Z') == 1796279396 and T._ISO[0] == '2026-12-03' and T.iso_t('2026-12-03T00:00:00.000Z') == T._ISO[1]
   and T.iso_t('2026-12-03T23:59:59.999Z') == T._ISO[1] + 86400, 'iso_t: the date kept is its midnight; the last second of the day rounds into the next')
try:
    T.iso_t('2026-1x-03T06:29:56.000Z')
    ok(False, 'a bad date refused')
except ValueError:
    ok(T._ISO[0] == '2026-12-03', 'iso_t: a date that cannot be read is refused and never kept')
import inspect as _insp
_src = _insp.getsource(T.iso_t)
ok(T.iso_t.__code__.co_nlocals <= 3 and 'int(' not in _src.split('"""')[2].split('t = _iso_slow')[0], 'iso_t: the quick way cuts nothing out of the text and has 3 names at most (a bigger frame goes on the heap, each call)')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
