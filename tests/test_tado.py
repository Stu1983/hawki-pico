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
ok(T.plan(s, 9500, 18) == [9499, 9498, 9497], 'with 18 rooms: yesterday and the two days before (3 x 18 + 1, and 20 kept for the day\'s "now" readings, within 80)')
s['done'] = T.runs_of([9499, 9498, 9497])
ok(T.plan(s, 9500, 18) == [9496, 9495, 9494], 'next: the next days back')
s['done'] = T.runs_of(range(9500 - 31, 9500))
ok(T.plan(s, 9501, 18) == [9500], 'all filled in: only yesterday')
s2 = {'used': [9500, 50], 'done': [], 'first': 9500}
ok(T.plan(s2, 9500, 18) == [], 'requests already used today: nothing more')
try:
    T.spend({'used': [9500, 3], 'quota': [100, 2, (9500 + 10957) * 86400 + 600]}, 9500)
    ok(False, 'tado says next to none left today (other apps on the account): stops')
except T.Limit:
    ok(True, 'tado says next to none left today (other apps on the account): stops')
ok(T.budget({'quota': [20000, 8000, 0]}) == 3000 and T.budget({'quota': [100, 90, 0]}) == 80 and T.budget({}) == 80, 'the budget follows tado\'s allowance (80 on the free 100, more on a bigger one)')
try:
    T.spend({'used': [9500, T.BUDGET]}, 9500)
    ok(False, 'never past the day\'s allowance')
except T.Limit:
    ok(True, 'never past the day\'s allowance')
s3 = {'used': [9499, T.BUDGET]}
T.spend(s3, 9500)
ok(s3['used'] == [9500, 1], 'a new day: the count starts again')
# v1.3.192: tado's own refill time (RateLimit t=, given when all but used up): tado's day isn't midnight UTC
T.QUOTA[:] = [None, None, None]
T.quota(b'HTTP/1.1 200 OK\r\nRateLimit-Policy: "perday";q=100;w=86400\r\nRateLimit: "perday";r=0;t=5400\r\n\r\n')
ok(T.QUOTA == [100, 0, 5400], "tado's headers read: allowance, left, seconds till it starts again (%s)" % T.QUOTA)
T.quota(b'HTTP/1.1 200 OK\r\nRateLimit-Policy: "perday";q=100;w=86400\r\nRateLimit: "perday";r=57\r\n\r\n')
ok(T.QUOTA == [100, 57, None], '...a reply without t: none kept from the one before (%s)' % T.QUOTA)
now_ = int(time.time())
today_ = now_ // 86400 - 10957
try:
    T.spend({'used': [today_ + 1, 0], 'quota': [100, 0, now_ - 600, now_ + 3600]}, today_ + 1)
    ok(False, "tado's day not over yet (its refill time ahead), though the Pico's day has turned: stops")
except T.Limit as ex:
    ok('in about 60 minutes' in str(ex), "tado's day not over yet (its refill time ahead), though the Pico's day has turned: stops (%s)" % ex)
s6 = {'used': [today_, 5], 'quota': [100, 0, now_ - 7200, now_ - 60]}
T.spend(s6, today_)
ok(s6['used'][1] == 6, "tado's refill time passed: carries on, though the same UTC day and 0 left as last heard")
try:
    T.spend({'used': [today_, 5], 'quota': [100, 2, now_]}, today_)  # (now_: never yesterday's, just after midnight)
    ok(False, 'an older record (no refill time): as before, the same UTC day stops it')
except T.Limit as ex:
    ok("when tado's day starts again" in str(ex), 'an older record (no refill time): as before, the same UTC day stops it (%s)' % ex)
ok(T.again(time.time() + 3 * 3600 + 100) == 'in about 3 hours' and T.again(time.time() + 300) == 'in about 5 minutes' and T.again(None) == "when tado's day starts again",
   'said in words: minutes, hours, or when its day starts again')
T.QUOTA[:] = [100, 0, 1800]
try:
    T.check(429, b'', '/homes/1/rooms')
    ok(False, 'a 429 raises Limit')
except T.Limit as ex:
    ok('in about 30 minutes' in str(ex), "a 429 says when tado lets it carry on, from tado's own t (%s)" % ex)
T.QUOTA[:] = [None, None, None]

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
import tadomig as TM  # (v1.3.187: the conversions in their own module, loaded only when an old file is there)
ok(TM.q_below(9602, dC) == {3: 600}, "a day's 15-minute file: 40 quarter hours below, 600 minutes (%s)" % TM.q_below(9602, dC))
sys.modules.pop('tadomig', None)
import asyncio as _aio
got = _aio.run(T.migrate(dC))
rc = T.room_days(os.path.join(dC, T.RFILE))
ok(open(os.path.join(dC, T.RFILE), 'rb').read(4) == T.RMAG and rc[(9602, 3)][4] == 600 and rc[(9601, 3)][4] is None and rc[(9602, 4)][4] is None and rc[(9601, 3)][0] == 60,
   'HKR1 converted to HKR2 once: the minutes below from the 15-minute file where there is one, else unknown, the rest as it was (%s)' % got)
ok(_aio.run(T.migrate(dC)) == {}, '...once only')
ok('tadomig' not in sys.modules, 'the conversion module let go after converting')
sys.modules.pop('tadomig', None)
dN = tempfile.mkdtemp()
ok(_aio.run(T.migrate(dN)) == {} and 'tadomig' not in sys.modules, 'nothing old there: tadomig.py never loaded')
open(os.path.join(dN, T.RFILE), 'wb').write(T.RMAG + b'')
ok(_aio.run(T.migrate(dN)) == {} and 'tadomig' not in sys.modules, '...nor for a room file already in the new format')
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
# the pages' stamp for them (QGEN): on at every change to a day file, never otherwise
g0 = T.QGEN[0]
list(T.q_all(9699, 9703, dQ)); T.room_range(3, 9700, 9702, dQ); T.q_days(9703, dQ)
g1 = T.QGEN[0]
T.save_q(9703, 9703 * 7, [_blk(3, 96, 17.5)], dQ)
g2 = T.QGEN[0]
T.save_q(9703, 9703 * 7, [_blk(3, 96, 17.5)], dQ)
g3 = T.QGEN[0]
T.tidy(9703, dQ)  # (nothing old enough to go)
g4 = T.QGEN[0]
T.tidy(9700 + T.DAYS + 1, dQ)  # (9700 goes)
g5 = T.QGEN[0]
ok(g1 == g0 and g2 > g1 and g3 > g2 and g4 == g3 and g5 > g4 and not os.path.exists(os.path.join(dQ, 'tq_9700.bin')),
   'QGEN: reading changes nothing; a day written (again too) moves it on; tidying moves it on only when a day goes (%s)' % [g0, g1, g2, g3, g4, g5])


class _NoWrite:
    def __call__(self, p, m='r'):
        raise OSError(28)


_op = T.open if hasattr(T, 'open') else None
T.open = _NoWrite()
try:
    T.save_q(9704, 1, [], dQ)
    ok(False, 'a write that fails is raised')
except OSError:
    ok(T.QGEN[0] > g5, '...a write that fails part-way has moved it on already (the file may have changed)')
if _op is None:
    del T.open
else:
    T.open = _op
g6 = T.QGEN[0]
T.forget(dQ)
ok(T.QGEN[0] > g6 and not [n for n in os.listdir(dQ) if n.startswith('tq_')], '...and forgetting tado moves it on (the files gone)')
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
_src = _insp.getsource(T._tod)
ok(T._tod.__code__.co_nlocals <= 3 and T.iso_t.__code__.co_nlocals <= 3 and T.iso_r.__code__.co_nlocals <= 3 and 'int(' not in _src and '_iso_slow' not in _src,
   'iso_t: the quick way cuts nothing out of the text and has 3 names at most (a bigger frame goes on the heap, each call)')
# v1.3.137: iso_r(s, base) is iso_t(s) - base for anything at all, whatever order dates and bases come in
same, n_x = True, 0
bases = [1796256000, 1796256000 + 3600, 0, 1700000000, 1796342400 - 1800]
for _ in range(8000):
    k = _r.random()
    s_ = _r.choice(days) + _stamp()[10:]
    if k < 0.25:
        s_ = list(s_)
        s_[_r.randrange(len(s_))] = _r.choice(ODD)
        s_ = ''.join(s_)
    elif k < 0.3:
        s_ = _r.choice((None, 5, s_[:19], s_[:10], b'x'))
    base = _r.choice(bases)
    if _r.random() < 0.1:
        base = int(str(base))  # (an equal number that is another object)
    try:
        want = ('v', T._iso_slow(s_) - base)
    except Exception as ex:
        want = ('x', type(ex).__name__)
    try:
        got = ('v', T.iso_r(s_, base))
    except Exception as ex:
        got = ('x', type(ex).__name__)
    n_x += want[0] == 'x'
    if _r.random() < 0.2:
        try:
            T.iso_t(_r.choice(days) + _stamp()[10:])  # (iso_t between: the date kept may change under it)
        except Exception:
            pass
    if got != want:
        same = False
        print('   differs:', repr(s_), base, got, want)
T.iso_t('2026-12-02T00:00:00.000Z')
T.iso_r('2026-12-02T00:00:05.000Z', 1796169600)
T.iso_t('2026-12-03T00:00:00.000Z')
for nb in (None, (), 'x'):
    try:
        T.iso_r('2026-12-03T00:00:01.000Z', nb)
        ok(False, 'iso_r: a base that is no number (%r) refused' % (nb,))
    except TypeError:
        ok(True, 'iso_r: a base that is no number (%r) refused, as iso_t(s) - base is (Codex: None matched the emptied slot)' % (nb,))
ok(same and n_x > 300, 'iso_r: 8,000 times, dates and bases in any order, odd ones among them: iso_t(s) - base, or the same refusal (%d refused)' % n_x)
# v1.3.137: parse and parse_q in small numbers, one pass (parse_both): the same answers as the way they were worked out
# before (kept here as it was in v1.3.136), for reports of every shape and for broken ones the same refusal
_OLD = r'''
def old_parse(rep):
    """One room's day report -> (a, b, calls, lows, hours) where calls/lows are [(start, end)] (asking the boiler;
    LOW) within the day, and hours {hour: [boiler s, low s, temperature or None, target or None, seconds on]};
    None for a report without its calls (unknown)."""
    a, b = day_bounds(rep)
    if not (rep.get('callForHeat') or {}).get('dataIntervals'):
        return None  # (no calls at all is NONE all day: a report without them is unknown, not "no heat")
    if filler(rep):
        return None  # (see filler: the caller decides from several such days whether the room existed)
    calls, lows = [], []
    for i in ((rep.get('callForHeat') or {}).get('dataIntervals') or ()):
        v = i.get('value')
        if v in ('MEDIUM', 'HIGH', 'LOW'):
            (lows if v == 'LOW' else calls).append((iso_t(i['from']), iso_t(i['to'])))
    calls, lows = _clip(calls, a, b), _clip(lows, a, b)
    hrs = {}
    for h in range(a // 3600, (b + 3599) // 3600):
        hrs[h] = [0, 0, None, None, 0]  # (the last: seconds the room was on, the target's weight)
    for h, s in per_hour(calls, a, b).items():
        hrs[h][0] = s
    for h, s in per_hour(lows, a, b).items():
        hrs[h][1] = s
    tsum = {}
    for p in ((((rep.get('measuredData') or {}).get('insideTemperature') or {}).get('dataPoints')) or ()):
        try:
            t, c = iso_t(p['timestamp']), float(p['value']['celsius'])
        except (KeyError, TypeError, ValueError):
            continue
        if a <= t < b and -30 < c < 60:
            q = tsum.setdefault(t // 3600, [0.0, 0])
            q[0] += c
            q[1] += 1
    for h, (s, n) in tsum.items():
        if h in hrs:
            hrs[h][2] = s / n
    tw = {}  # target: time-weighted over the hour, while the room is on
    for i in ((rep.get('settings') or {}).get('dataIntervals') or ()):
        v = i.get('value') or {}
        try:
            tg = float(v['temperature']['celsius']) if v.get('power') == 'ON' else None
        except (KeyError, TypeError, ValueError):
            tg = None
        if tg is None:
            continue
        for h, s in per_hour([(iso_t(i['from']), iso_t(i['to']))], a, b).items():
            q = tw.setdefault(h, [0.0, 0])
            q[0] += tg * s
            q[1] += s
    for h, (s, n) in tw.items():
        if h in hrs and n:
            hrs[h][3] = s / n
            hrs[h][4] = n
    for h in hrs:
        hrs[h].append(0)  # (seconds below its target)
        hrs[h].append(0)  # (seconds its calls cover, NONE included: an hour not covered isn't known to be off)
    cov = []
    for i in ((rep.get('callForHeat') or {}).get('dataIntervals') or ()):
        try:
            cov.append((iso_t(i['from']), iso_t(i['to'])))
        except (KeyError, TypeError, ValueError):
            continue
    for h, sec in per_hour(_clip(cov, a, b), a, b).items():
        if h in hrs:
            hrs[h][6] = sec
    q = old_parse_q(rep)
    if q:  # each quarter hour the room was on and its temperature below its target (both to a quarter degree)
        qa, qn, temps, tg, _ = q
        tgt, ti = 255, 0
        for k in range(qn):
            while ti < len(tg) and tg[ti][0] <= k:
                tgt = tg[ti][1]
                ti += 1
            if temps[k] != 255 and tgt != 255 and temps[k] < tgt:
                h = (qa + k * 900) // 3600
                if h in hrs:
                    hrs[h][5] += 900
    return a, b, calls, lows, hrs


def old_parse_q(rep):
    """One room's report in 15 minutes: (a, slots, temps (bytes, C+10 x4, 255 none), target changes [(slot, code)],
    call changes [(slot, 0 none/1 low/2 medium/3 high)]); None as parse() would (no calls, or tado's stand-in)."""
    if not (rep.get('callForHeat') or {}).get('dataIntervals') or filler(rep):
        return None
    a, b = day_bounds(rep)
    n = min(100, (b - a + 899) // 900)
    sm, cn = [0.0] * n, [0] * n
    for p in ((((rep.get('measuredData') or {}).get('insideTemperature') or {}).get('dataPoints')) or ()):
        try:
            t, c = iso_t(p['timestamp']), float(p['value']['celsius'])
        except (KeyError, TypeError, ValueError):
            continue
        k = (t - a) // 900
        if 0 <= k < n and -30 < c < 60:
            sm[k] += c
            cn[k] += 1
    temps = bytes(_q4(sm[k] / cn[k]) if cn[k] else 255 for k in range(n))

    def changes(iv, code):
        out = []
        for i in iv:
            try:
                k = max(0, (iso_t(i['from']) - a + 450) // 900)
            except (KeyError, ValueError, IndexError):
                continue
            v = code(i.get('value'))
            if k < n and (not out or out[-1][1] != v):
                if out and out[-1][0] == k:
                    out[-1] = (k, v)  # (a change within the same quarter hour: the later one)
                    if len(out) > 1 and out[-2][1] == v:
                        out.pop()  # (...which is what it was before it: no change at all)
                else:
                    out.append((k, v))
        return out
    def tgt(v):
        v = v or {}
        try:
            return _q4(float(v['temperature']['celsius'])) if v.get('power') == 'ON' else 255
        except (KeyError, TypeError, ValueError):
            return 255
    tg = changes((rep.get('settings') or {}).get('dataIntervals') or (), tgt)
    cl = changes((rep.get('callForHeat') or {}).get('dataIntervals') or (), lambda v: LEV.get(v, 0))
    return a, n, temps, tg, cl
'''
_og = dict(T.__dict__)
exec(_OLD, _og)
import random as _rq
_R = _rq.Random(7)


def _iso(t):
    return time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(t)) + '.%03dZ' % _R.choice((0, 0, 0, 499, 500, 999))


def _rep(bad=0.0):
    d0 = calendar.timegm((2026, _R.choice((3, 10, 12)), _R.randint(1, 28), 0, 0, 0)) + _R.choice((0, 0, 3600, -3600, 1800, 12600))
    hours = _R.choice((24, 24, 24, 23, 25))
    a, b = d0 - 900, d0 + hours * 3600 + 900
    rep = {'interval': {'from': _iso(a), 'to': _iso(b)}, 'hoursInDay': hours}
    if _R.random() < 0.05:
        rep['interval']['to'] = _iso(b + _R.choice((7200, -9000, 86400)))  # (bounds that make no sense: hoursInDay used)
    cuts = sorted(set([a, b] + [_R.randint(a - 3000, b + 3000) for _ in range(_R.choice((0, 1, 5, 16, 40)))]))
    cf = []
    for s, e in zip(cuts, cuts[1:]):
        if _R.random() < 0.9:
            cf.append({'from': _iso(s + _R.choice((0, 0, -500, 700))), 'to': _iso(e), 'value': _R.choice(('NONE', 'NONE', 'LOW', 'MEDIUM', 'HIGH', None, 'ODD'))})
    if _R.random() < 0.2:
        _R.shuffle(cf)
    rep['callForHeat'] = {'dataIntervals': cf}
    flat = _R.random() < 0.06
    pts = []
    for k in range(_R.choice((0, 3, 97, 99, 99, 150))):
        t = a + k * 900 + _R.choice((0, 0, 0, 13, 450, 899, -86400))
        pts.append({'timestamp': _iso(t), 'value': {'celsius': 20.0 if flat else round(_R.uniform(-35, 65) if _R.random() < 0.05 else _R.uniform(8, 24), 2)}})
    rep['measuredData'] = {'insideTemperature': {'dataPoints': pts}}
    cuts = sorted(set([a, b] + [_R.randint(a, b) for _ in range(_R.choice((0, 2, 7, 20)))]))
    st = []
    for s, e in zip(cuts, cuts[1:]):
        st.append({'from': _iso(s), 'to': _iso(e + _R.choice((0, 0, 900))), 'value': _R.choice(({'power': 'OFF'}, {'power': 'ON', 'temperature': {'celsius': _R.choice((5.0, 15.0, 18.5, 21.25, 25.0))}},
                                                                                             {'power': 'ON', 'temperature': None}, None, {'power': 'ON', 'temperature': {'celsius': 'x'}}))})
    rep['settings'] = {'dataIntervals': st}
    if _R.random() < bad:  # (broken somewhere)
        k = _R.randrange(9)
        if k == 0 and cf:
            _R.choice(cf).pop(_R.choice(('from', 'to', 'value')))
        elif k == 1 and cf:
            _R.choice(cf)[_R.choice(('from', 'to'))] = _R.choice((None, 5, '2026-12-03', 'nonsense', '2026-13-45T99:99:99.000Z', '2026-12-03T06:29:56+01:00'))
        elif k == 2 and pts:
            _R.choice(pts)[_R.choice(('timestamp', 'value'))] = _R.choice((None, 'x', {}, 5))
        elif k == 3 and st:
            _R.choice(st)[_R.choice(('from', 'to'))] = _R.choice((None, 5, 'nonsense'))
        elif k == 4 and st:
            _R.choice(st).pop(_R.choice(('from', 'to', 'value')))
        elif k == 5:
            rep.pop(_R.choice(('interval', 'hoursInDay', 'callForHeat', 'measuredData', 'settings')))
        elif k == 6:
            rep[_R.choice(('callForHeat', 'measuredData', 'settings'))] = _R.choice((None, {}, {'dataIntervals': None}))
        elif k == 7:
            rep['hoursInDay'] = _R.choice((0, -3, 'x', None, 30))
            rep['interval']['to'] = rep['interval']['from']
        elif k == 8 and cf:
            cf[_R.randrange(len(cf))] = _R.choice((None, [], 'x'))
    return rep


def _run(f, rep):
    try:
        return ('v', f(rep))
    except Exception as ex:
        return ('x', type(ex).__name__)


def _same(x, y):  # (equal, and of the same kinds: a 0 is not a 0.0 in what is kept)
    if type(x) is not type(y):
        return False
    if isinstance(x, (list, tuple)):
        return len(x) == len(y) and all(_same(p, q) for p, q in zip(x, y))
    if isinstance(x, dict):
        return list(x) == list(y) and all(_same(x[k], y[k]) for k in x)
    return x == y or x != x and y != y


for label, bad, count in (('well formed', 0.0, 1500), ('broken somewhere', 1.0, 2500)):
    same, n_none, n_x, n_v = True, 0, 0, 0
    for _ in range(count):
        rep = _rep(bad)
        o, n, oq, nq = _run(_og['old_parse'], rep), _run(T.parse, rep), _run(_og['old_parse_q'], rep), _run(T.parse_q, rep)
        both = _run(T.parse_both, rep)
        good = _same(o, n) and _same(oq, nq) and (both == ('x', o[1]) if o[0] == 'x' else both[0] == 'v' and _same(both[1][0], o[1]) and (o[1] is None and both[1][1] is None or oq[0] == 'v' and _same(both[1][1], oq[1])))
        if not good and same:
            print('   differs:', o if o[0] == 'x' else '', n if n[0] == 'x' else '', oq if oq[0] == 'x' else '', nq if nq[0] == 'x' else '', both if both[0] == 'x' else '')
        same = same and good
        n_none += o == ('v', None)
        n_x += o[0] == 'x'
        n_v += o[0] == 'v' and o[1] is not None
    ok(same and n_v > count // 8, 'parse, parse_q, parse_both: %d reports %s: as before, value for value and kind for kind (%d worked out, %d unknown, %d refused)' % (count, label, n_v, n_none, n_x))
rep = _rep()
while T.parse(rep) is None:
    rep = _rep()
ok(T.parse_both(rep, False)[1] is None and _same(T.parse_both(rep, False)[0], T.parse(rep)), 'parse_both(rep, False): the hours alone')
big = [0]
_it = T.iso_t


def _count(s):
    big[0] += 1
    return _it(s)


T.iso_t = _count
T.parse_both(rep)
n_times = 2 + 2 * len(rep['callForHeat']['dataIntervals']) + len(rep['measuredData']['insideTemperature']['dataPoints']) + 3 * len(rep['settings']['dataIntervals']) + len(rep['callForHeat']['dataIntervals'])
n_new, big[0] = big[0], 0
_og['iso_t'] = _count
_og['old_parse'](rep)
_og['old_parse_q'](rep)
_og['iso_t'] = T.iso_t = _it
n_pts = len(rep['measuredData']['insideTemperature']['dataPoints'])
ok(n_new <= big[0] - n_pts and n_new < big[0] * 0.7, 'parse_both reads each reading\'s time once for both answers (%d times read; %d the two separate ways)' % (n_new, big[0]))
src_h = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'heat.py')).read()
ok('tado.parse_both(rep, day >= today - tado.DAYS)' in src_h and 'tado.parse_q(rep) if rep' not in src_h, "heat.py: the night's read works a recent day's report out once, not twice")
# v1.3.138: a day report's times read as numbers as the reply comes in (stamp, jsonstream's conv): never built as text
same, n_none, n_num = True, 0, 0
for _ in range(12000):
    k = _r.random()
    s_ = '%04d-%02d-%02dT%02d:%02d:%02d.%03dZ' % (_r.choice((2026, 2026, 2026, 2019, 2020, 2033, 2034, 2035, 1999, 2100)), _r.randint(0, 14), _r.randint(0, 33), _r.randint(0, 99) if k > 0.9 else _r.randint(0, 23),
                                                  _r.randint(0, 59), _r.randint(0, 59), _r.choice((0, 499, 500, 999, _r.randint(0, 999))))
    if k < 0.3:
        s_ = _r.choice(days) + s_[10:]
    if 0.3 < k < 0.5:
        s_ = list(s_)
        s_[_r.randrange(24)] = _r.choice(ODD + '"\\\x00\x7f\xe9')
        s_ = ''.join(s_)
    raw = s_.encode('latin-1')
    pad = bytes(_r.randrange(256) for _ in range(_r.randint(0, 5)))
    got = T.stamp(pad + raw + b'"', len(pad))
    plain = len(raw) == 24 and all((48 <= raw[q] <= 57) if q not in (4, 7, 10, 13, 16, 19, 23) else raw[q] == b'2026-12-03T06:29:56.000Z'[q] for q in range(24))
    if got is None:
        n_none += 1
        good = not plain or not 631152000 <= T._iso_slow(s_[:10] + 'T00:00:00') - T.D2000 < 1073741824 - 500000
    else:
        n_num += 1
        good = plain and type(got) is int and got == T._iso_slow(s_) - T.D2000 and T.iso_t(got) == T._iso_slow(s_) and T.iso_r(got, 1796256000) == T._iso_slow(s_) - 1796256000
    if not good:
        same = False
        print('   stamp differs:', repr(s_), got)
ok(same and n_num > 3000 and n_none > 2000, 'stamp: 12,000 times where they lie in a reply (odd dates, hours past 23, characters changed): the number iso_t gives of the text, less the year 2000, or None for the text to be read the old way (%d numbers, %d None)' % (n_num, n_none))
ok(T.stamp(b'xx2026-12-03T06:29:56.500Z"', 2) == 1796279397 - T.D2000 and T.iso_t(1796279397 - T.D2000) == 1796279397, 'stamp: 06:29:56.500 on 3 December 2026 -> 849594597, which iso_t takes as that time')
for bad in (5, 0, 631151999, 1073741824, 1796279397, 1796279397000, -849594597, True, 849594597.0):
    r1, r2 = _both(bad), None
    try:
        T.iso_r(bad, 1796256000)
        r2 = 'v'
    except Exception as ex:
        r2 = type(ex).__name__
    ok(r1[0][0] == 'x' and r1[0] == r1[1] and r2 == r1[0][1], 'a number that is no time read by stamp (%r): refused by iso_t and iso_r as before (%s)' % (bad, r2))


def _chunks(b):
    def rd(n, st=[0]):
        k = _r.choice((1, 7, 64, 512, 512, 1024))
        out = b[st[0]:st[0] + k]
        st[0] += len(out)
        return out
    return rd


def _times(v, out):
    if isinstance(v, dict):
        for k, x in v.items():
            if k in ('from', 'to', 'timestamp') and not isinstance(x, (dict, list)):
                out.append(x)
            _times(x, out)
    elif isinstance(v, list):
        for x in v:
            _times(x, out)
    return out


for label, bad, count in (('well formed', 0.0, 600), ('broken somewhere', 1.0, 900)):
    same, n_int, n_all = True, 0, 0
    for _ in range(count):
        rep = _rep(bad)
        text = json.dumps(rep, separators=_R.choice(((',', ':'), (', ', ': ')))).encode()
        try:
            want = ('v', T.load_report(_chunks(text), b'', tuple(list(T.KEEP))))  # (an equal list that is not KEEP itself: the texts kept)
        except Exception as ex:
            want = ('x', type(ex).__name__)
        try:
            got = ('v', T.load_report(_chunks(text)))
        except Exception as ex:
            got = ('x', type(ex).__name__)
        if want[0] == 'x' or got[0] == 'x':
            good = want == got
        else:
            tw, tg = _times(want[1], []), _times(got[1], [])
            good0 = not any(type(x) is int and 631152000 <= x < 1073741824 for x in tw)  # (the texts kept: no number that could be a time)
            n_all += len(tg)
            n_int += sum(type(x) is int for x in tg)
            good = good0 and len(tw) == len(tg) and all(x == y or type(y) is int and type(x) is str and len(x) == 24 and T._iso_slow(x) - T.D2000 == y for x, y in zip(tw, tg))
            a_, b_ = _run(T.parse_both, want[1]), _run(T.parse_both, got[1])
            good = good and (_same(a_, b_) if a_[0] == 'v' else a_ == b_) and _same(_run(T.parse_q, want[1]), _run(T.parse_q, got[1])) and _run(T.filler, want[1]) == _run(T.filler, got[1])
        if not good and same:
            print('   differs', want if want[0] == 'x' else '', got if got[0] == 'x' else '')
            if want[0] == 'v' and got[0] == 'v':
                print('   times', [(x, y) for x, y in zip(tw, tg) if not (x == y or type(y) is int and type(x) is str and len(x) == 24 and T._iso_slow(x) - T.D2000 == y)][:3], len(tw), len(tg))
                print('   both', a_[0], b_[0], a_ if a_[0] == 'x' else '', b_ if b_[0] == 'x' else '', _run(T.parse_q, want[1])[0], _run(T.parse_q, got[1])[0], _run(T.filler, want[1]) == _run(T.filler, got[1]))
        same = same and good
    ok(same and n_int > n_all * 0.5, 'a day report read with its times as numbers (%d of %d, the reply arriving in pieces of any size), %d %s: parse_both, parse_q and filler give what they give of the texts' % (n_int, n_all, count, label))
ok(T.load_report(_chunks(b'{"name": "x", "from": "2026-12-03T06:29:56.000Z"}'), b'', T.RKEEP + (('from',),)) == {'name': 'x', 'from': '2026-12-03T06:29:56.000Z'}, 'any other reply (the room list): its texts left as they are')
import inspect as _i2
ok('TIMES if keep_for(path) is KEEP else None' in _i2.getsource(T.Session.pre) and T.stamp.__code__.co_nlocals <= 3, "the night's fetch-ahead reads them the same way; stamp has 3 names at most (its frame stays off the heap)")
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
