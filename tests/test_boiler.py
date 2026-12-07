"""python3 tests/test_boiler.py - boiler run time from Home Assistant (firmware/boiler.py), against a fake Home Assistant
(its REST history, states and template API, and its websocket API's hourly averages)."""
import os, sys, json, asyncio, base64, hashlib, random, tempfile, calendar
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import boiler as B
import boilfill as BF  # (v1.3.189: the back-fill from the hourly averages, loaded only while there are hours to fill)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


# ---------- times, addresses, settings ----------
ok(B.iso_t('2026-11-24T05:45:27.028759+00:00') == calendar.timegm((2026, 11, 24, 5, 45, 27)), 'HA time with a fraction: whole seconds')
ok(B.iso_t('2026-11-24T05:45:27.5+00:00') == calendar.timegm((2026, 11, 24, 5, 45, 28)), '...to the nearest')
ok(all(isinstance(B.iso_t(x), int) for x in ('2026-11-24T05:45:27.028759+00:00', '2026-11-24T05:45:27Z')),
   'never a float (32-bit on the Pico: 128 s steps at these dates)')
ok(B.iso_t('2026-11-24T06:45:27+01:00') == calendar.timegm((2026, 11, 24, 5, 45, 27)), 'HA time with an offset')
ok(B.iso_t('2026-03-01T00:00:00Z') == calendar.timegm((2026, 3, 1, 0, 0, 0)), 'Z time')
ok(B.iso_t(B.t_iso(1796386320)) == 1796386320, 'times round-trip')
ok(B.split_url('192.168.1.50') == ('192.168.1.50', 8123), 'address alone: port 8123')
ok(B.split_url('http://192.168.1.50:80/lovelace') == ('192.168.1.50', 80), 'a pasted http address')
for bad in ('https://x.ui.nabu.casa', '', 'http://', '1.2.3.4:x'):
    try:
        B.split_url(bad)
        ok(False, 'refused: %r' % bad)
    except ValueError:
        ok(True, 'refused: %r' % bad)
old = {'host': 'h', 'port': 8123, 'token': 'SECRET', 'ent': 'sensor.a'}
ok(B.clean({'url': 'h', 'token': '', 'ent': 'sensor.b'}, old)['token'] == 'SECRET', 'a blank token keeps the saved one')
try:
    B.clean({'url': 'evil.example', 'token': '', 'ent': 'sensor.b'}, old)
    ok(False, 'the saved token is never sent to another address')
except ValueError:
    ok(True, 'the saved token is never sent to another address')
try:
    B.clean({'url': 'h', 'token': '', 'ent': 'sensor.b'})
    ok(False, 'no token: refused')
except ValueError:
    ok(True, 'no token: refused')
ok('could not find' not in B.why(OSError(-1)), 'a network fault that is not a look-up is not called one')
ok('refused the connection' in B.why(OSError(111)) and 'no answer' in B.why(asyncio.TimeoutError()), 'refused, or no answer: in words')
ok(B.why(OSError('Home Assistant refused the token')) == 'Home Assistant refused the token', 'our own messages kept')
ok(B.value('12.5', 'w', 1000) == 12500 and B.value('unavailable', 'w') is None and B.value('nan', 'w') is None, 'readings as numbers')
ok(B.value('on', 'on') == 1 and B.value('off', 'on') == 0 and B.value('unknown', 'on') is None, 'on/off readings')


# ---------- a boiler ----------
T0 = calendar.timegm((2026, 10, 1, 0, 0, 0))
DAYS = 30


def boiler(seed=1, idle=6, pump=70, fire=280, days=DAYS, minute_avg=False):
    """[(t, W)] changes only (as HA keeps them), and the true firing seconds per hour."""
    rnd = random.Random(seed)
    ev = [(T0, idle)]
    truth = {}
    for d in range(days):
        t = T0 + d * 86400 + 6 * 3600 + rnd.randint(0, 1800)
        for _ in range(rnd.randint(6, 14)):
            on = rnd.randint(240, 720)
            ev.append((t, fire))
            a = t
            while a < t + on:
                h = a // 3600
                e = min(t + on, (h + 1) * 3600)
                truth[h] = truth.get(h, 0) + e - a
                a = e
            ev.append((t + on, pump))
            ev.append((t + on + rnd.randint(120, 600), idle))
            t += on + rnd.randint(900, 5400)
    if not minute_avg:
        return ev, truth
    # as an Emporia: a reading every minute, each the average of the minute just gone
    out, k, cur = [], 0, idle
    for m in range(days * 1440):
        a, b = T0 + m * 60, T0 + m * 60 + 60
        s, t = 0.0, a
        while k < len(ev) and ev[k][0] < b:
            if ev[k][0] > t:
                s += cur * (ev[k][0] - t)
                t = ev[k][0]
            cur = ev[k][1]
            k += 1
        s += cur * (b - t)
        v = round(s / 60, 2)
        if not out or out[-1][1] != v:
            out.append((b, v))
    return out, truth


ev, truth = boiler()
sp = B.spread_add({}, ev, T0, T0 + DAYS * 86400)
lv = B.levels(sp)
ok(lv is not None and abs(lv[0] - 6) < 5 and abs(lv[1] - 70) < 5 and abs(lv[2] - 280) < 5, 'idle, pump and firing levels learned: %s' % lv)
recs, on = B.hours(ev, lv, T0 // 3600, T0 // 3600 + DAYS * 24)
err = max(abs(recs.get(h, [0])[0] - truth.get(h, 0)) for h in set(truth) | set(recs))
ok(err < 1, 'firing seconds each hour exactly right with instant readings (worst %.1f s)' % err)
ok(sum(r[2] for r in recs.values()) == sum(1 for t, v in ev if v == 280), 'every burner start counted once')

evm, truth_m = boiler(minute_avg=True)
lvm = B.levels(B.spread_add({}, evm, T0, T0 + DAYS * 86400))
recs, _ = B.hours(evm, lvm, T0 // 3600, T0 // 3600 + DAYS * 24)
day = lambda d: sum(d.get(h, 0) if not isinstance(d.get(h), list) else d[h][0] for h in range(T0 // 3600, T0 // 3600 + DAYS * 24))
ok(abs(day(recs) - day(truth_m)) / day(truth_m) < 0.03, 'minute averages (as an Emporia): firing within 3%% overall (%.0f vs %.0f min); levels %s'
   % (day(recs) / 60, day(truth_m) / 60, lvm))

ev2, t2 = boiler(seed=2, pump=6)  # a boiler with no separate pump level
lv2 = B.levels(B.spread_add({}, ev2, T0, T0 + DAYS * 86400))
ok(lv2 is not None and abs(lv2[2] - 280) < 5 and lv2[1] < 15, 'no pump level: firing counted from idle: %s' % lv2)
ok(B.levels(B.spread_add({}, [(T0, 5.0)], T0, T0 + 86400)) is None, 'a boiler never seen firing: no levels yet')
ok(B.levels(B.spread_add({}, [(T0, 5.0), (T0 + 3600, 200.0), (T0 + 3900, 5.0)], T0, T0 + 86400)) is None, 'five minutes of firing: not enough to tell')
onoff = [(T0, 0.0), (T0 + 600, 1.0), (T0 + 1500, 0.0), (T0 + 4000, 1.0), (T0 + 4300, None), (T0 + 5000, 0.0)]
lvo = B.levels(B.spread_add({}, onoff * 1, T0, T0 + 86400 * 2))
r, _ = B.hours(onoff, [0.0, 0.0, 1.0], T0 // 3600, T0 // 3600 + 2)
ok(r[T0 // 3600][0] == 900 and r[T0 // 3600][2] == 1 and r[T0 // 3600 + 1][0] == 300 and r[T0 // 3600 + 1][2] == 1,
   'on/off sensor: firing time and starts')
ok(r[T0 // 3600 + 1][3] == 3600 - 700, 'an hour with "unavailable" readings says how much of it is covered')
r1, on1 = B.hours([(T0, 280.0)], lv, T0 // 3600, T0 // 3600 + 1)
r2, _ = B.hours([(T0 + 3600, 280.0), (T0 + 3700, 70.0)], lv, T0 // 3600 + 1, T0 // 3600 + 2, on1)
ok(r1[T0 // 3600][2] == 1 and r2[T0 // 3600 + 1][2] == 0, 'a burn across two reads is one start')
ok(BF.calibrate([], lv) == [lv[0], round(lv[2] - lv[0], 1)], 'no hours known both ways: idle, and firing minus idle')

# ---------- a fake Home Assistant ----------
TOKEN = 'tok-123'


class FakeHA:
    def __init__(self, ev, now, keep=10, ent='sensor.heating_power_minute_average', unit='W'):
        self.ev, self.now, self.keep, self.ent, self.unit = ev, now, keep, ent, unit
        self.hist_calls = 0

    def mean(self, h):
        a, b = h * 3600, h * 3600 + 3600
        s, cur, t, seen = 0.0, None, a, False
        for (x, v) in self.ev:
            if x <= a:
                cur = v
                continue
            if x >= b:
                break
            if cur is not None:
                s += cur * (x - t)
                seen = True
            t, cur = x, v
        if cur is None:
            return None
        s += cur * (b - t)
        return s / 3600

    async def serve(self, r, w):
        line = await r.readline()
        hdr = {}
        while True:
            l = await r.readline()
            if not l.strip():
                break
            k, _, v = l.decode().partition(':')
            hdr[k.strip().lower()] = v.strip()
        meth, path = line.decode().split(' ')[:2]
        body = await r.readexactly(int(hdr.get('content-length', 0))) if hdr.get('content-length') else b''
        if path == '/api/websocket':
            return await self.ws(r, w, hdr)
        if hdr.get('authorization') != 'Bearer ' + TOKEN:
            return self.reply(w, 401, b'{"message":"no"}')
        if path.startswith('/api/states/'):
            e = path[len('/api/states/'):]
            if e != self.ent:
                return self.reply(w, 404, b'{}')
            return self.reply(w, 200, json.dumps({'entity_id': e, 'state': str(self.ev[-1][1]), 'attributes': {'unit_of_measurement': self.unit, 'friendly_name': 'Heating Power'}}).encode())
        if path == '/api/template':
            return self.reply(w, 200, ('%s\tHeating Power\t6.0 W\nsensor.oven_power\tOven\t0 W\nbinary_sensor.flame\tFlame\toff\n' % self.ent).encode())
        if path.startswith('/api/history/period/'):
            self.hist_calls += 1
            from urllib.parse import unquote, urlsplit, parse_qs
            u = urlsplit(path)
            t0 = B.iso_t(unquote(u.path.split('/')[-1]))
            t1 = B.iso_t(parse_qs(u.query)['end_time'][0])
            first = self.now - self.keep * 86400
            out, cur = [], None
            for (x, v) in self.ev:
                if x < first:
                    continue
                if x < t0:
                    cur = (x, v)
                elif x < t1:
                    out.append({'state': str(v), 'last_changed': B.t_iso(x)[:-1] + '.123456+00:00'})
            if cur:
                out.insert(0, {'entity_id': self.ent, 'state': str(cur[1]), 'last_changed': B.t_iso(cur[0])[:-1] + '+00:00', 'attributes': {}})
            return self.reply(w, 200, json.dumps([out] if out else []).encode())
        return self.reply(w, 404, b'')

    def reply(self, w, st, b):
        w.write(b'HTTP/1.0 %d X\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n' % (st, len(b)) + b)
        w.close()

    async def ws(self, r, w, hdr):
        acc = base64.b64encode(hashlib.sha1((hdr['sec-websocket-key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
        w.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n' % acc).encode())

        def send(o):
            b = json.dumps(o).encode()
            n = len(b)
            hd = bytes([0x81, n]) if n < 126 else bytes([0x81, 126, n >> 8, n & 255]) if n < 65536 else bytes([0x81, 127]) + n.to_bytes(8, 'big')
            w.write(hd + b)

        async def recv():
            h = await r.readexactly(2)
            n = h[1] & 127
            if n == 126:
                n = int.from_bytes(await r.readexactly(2), 'big')
            m = await r.readexactly(4)
            p = await r.readexactly(n)
            return json.loads(bytes(p[i] ^ m[i & 3] for i in range(n)))
        send({'type': 'auth_required'})
        a = await recv()
        if a.get('access_token') != TOKEN:
            send({'type': 'auth_invalid'})
            return w.close()
        send({'type': 'auth_ok'})
        try:
            while True:
                q = await recv()
                if q.get('type') != 'recorder/statistics_during_period' or q.get('units') != {'power': 'W'}:
                    send({'id': q['id'], 'type': 'result', 'success': False, 'error': {'message': 'bad'}})
                    continue
                a, b = B.iso_t(q['start_time']) // 3600, B.iso_t(q['end_time']) // 3600
                hs = [h for h in range(int(a), int(b)) if T0 // 3600 <= h < self.now // 3600]
                if q['period'] == 'month':
                    res = [{'start': hs[0] * 3600000, 'mean': 1.0}] if hs else []
                else:
                    res = [{'start': h * 3600000, 'end': h * 3600000 + 3600000, 'mean': self.mean(h)} for h in hs]
                send({'id': q['id'], 'type': 'result', 'success': True, 'result': {self.ent: res} if res else {}})
        except asyncio.IncompleteReadError:
            pass


async def scenario():
    d = tempfile.mkdtemp()
    os.chdir(d)
    now = T0 + DAYS * 86400 - 1800
    ev, truth = boiler(seed=3, minute_avg=True)
    ha = FakeHA(ev, now)
    srv = await asyncio.start_server(ha.serve, '127.0.0.1', 0)
    port = srv.sockets[0].getsockname()[1]
    c = {'host': '127.0.0.1', 'port': port, 'token': TOKEN, 'ent': ha.ent}
    kind, scale, name = await B.sensor(c)
    ok((kind, scale, name) == ('w', 1, 'Heating Power'), 'the sensor is checked: watts')
    c.update(kind=kind, scale=scale)
    ls = await B.sensors(c)
    ok([x[0] for x in ls] == [ha.ent, 'sensor.oven_power', 'binary_sensor.flame'], 'the sensor list')
    try:
        await B.sensor(dict(c, token='wrong'))
        ok(False, 'a wrong token: refused')
    except OSError as ex:
        ok('token' in str(ex), 'a wrong token: %s' % ex)
    s = B.load_state(c['ent'])
    n = await B.catch_up(c, s, now)
    h1 = int((now - 120) // 3600)
    ok(n >= 9 * 24 and s['upto'] == h1, 'first read: the last 10 days, hour by hour (%d hours)' % n)
    ok(s['bf'] == [None, min(B.read())] and min(B.read()) <= h1 - 9 * 24, 'the hours before the first with readings are left for the hourly averages')
    det = B.read()
    err = [abs(det[h][0] - truth.get(h, 0)) for h in det if det[h][3] == 100]
    ok(len(err) > 200 and sum(err) / len(err) < 30, 'firing each hour close to the truth (mean error %.1f s)' % (sum(err) / max(1, len(err))))
    full = [h for h in det if det[h][3] == 100]
    ok(len(full) >= len(det) - 2, 'whole hours covered (%d of %d)' % (len(full), len(det)))
    bn = await B.backfill(c, s)
    est = B.read_est()
    import struct
    first = min(est)
    ok(first == T0 // 3600 and max(est) == min(det) - 1 and bn == len(est), 'hourly averages fill everything before the detail (%d hours)' % bn)
    ok(s['k'] and 200 < s['k'][1] < 400, 'how average power maps to firing, learned from the hours known both ways: %s' % s['k'])
    dt = lambda src, h0, h1: sum(src.get(h, 0) for h in range(h0, h1))
    worst = max(abs(dt(est, h, h + 24) - dt(truth, h, h + 24)) / 60 for h in range(T0 // 3600, h1 - 11 * 24, 24))
    ok(worst < 12, 'estimated days within 12 minutes of the truth (worst %.1f)' % worst)
    ok(await B.backfill(c, s) == 0, 'filled once only')
    sys.modules.pop('boilfill', None)
    ok(await B.backfill(c, s) == 0 and 'boilfill' not in sys.modules, '...and with nothing to fill, boilfill.py not loaded at all')
    s_bf = dict(s, bf=[s['bf'][0], s['bf'][0] + 3]) if s['bf'][0] is not None else None
    if s_bf:
        await B.backfill(c, s_bf)
        ok('boilfill' not in sys.modules, 'boilfill.py let go after a fill')
    # a state from before v1.3.85 (no 'm'): the last 10 days counted again over the pump's line, the older hours estimated again
    s.pop('m', None)
    calls = ha.hist_calls
    n_re = await B.catch_up(c, s, now)
    ok(n_re >= 9 * 24 and s.get('m') == 5 and s['k'] is None and s['bf'][0] is None and ha.hist_calls > calls, 'a state from before v1.3.85: the last 10 days counted again (%d hours), the calibration and older hours to do again' % n_re)
    ok(await B.backfill(c, s) > 0 and s['k'], '...and the older hours estimated again')
    ok(await B.catch_up(c, s, now) == 0, '...once only')
    # the recount cut short (the first read fails): carried on next time, not lost
    s.pop('m', None)
    real_readings = B.readings

    async def fail_readings(*a):
        raise OSError('no reply')
    B.readings = fail_readings
    try:
        await B.catch_up(c, s, now)
    except OSError:
        pass
    B.readings = real_readings
    s = B.load_state(c['ent'])
    ok(s.get('m') == 5 and await B.catch_up(c, s, now) >= 9 * 24, 'a recount cut short by a failed read: carried on next time (%s)' % s.get('upto'))
    await B.backfill(c, s)
    # an hour later: only the new hour
    calls = ha.hist_calls
    n2 = await B.catch_up(c, s, now + 3600)
    ok(n2 == 1 and ha.hist_calls == calls + 1, 'next hour: one request, one hour')
    ok(await B.catch_up(c, s, now + 3600) == 0, 'nothing new: nothing written')
    # off for three weeks: the gap comes from the averages
    up = s['upto']
    ha.now = now + 21 * 86400
    ha.ev = ev + [(now + 3600 * 2, 6.0)]
    await B.catch_up(c, s, ha.now)
    h2 = int((ha.now - 120) // 3600)
    ok(s['bf'][0] == up and h2 - 10 * 24 < s['bf'][1] <= h2, 'off longer than HA keeps readings: the gap is filled from averages (%s)' % s['bf'])
    # too much for one reply: asked for in pieces
    cap0 = B.CAP
    B.CAP = 600
    ha2 = FakeHA(boiler(seed=4, minute_avg=True)[0], now)
    srv2 = await asyncio.start_server(ha2.serve, '127.0.0.1', 0)
    c2 = dict(c, port=srv2.sockets[0].getsockname()[1])
    whole = None
    try:
        got = await B.readings(c2, T0 + 20 * 86400, T0 + 20 * 86400 + 86400)
        B.CAP = 10 ** 7
        whole = await B.readings(c2, T0 + 20 * 86400, T0 + 20 * 86400 + 86400)
        ok(got == whole and ha2.hist_calls >= 3, 'a reply too big for the Pico is asked for in halves (%d requests, same %d readings)' % (ha2.hist_calls - 1, len(got)))
    finally:
        B.CAP = cap0
    srv.close()
    srv2.close()
    # Home Assistant keeping only 3 days: the averages fill in right up to where the detail starts
    ha3 = FakeHA(ev, now, keep=3)
    srv3 = await asyncio.start_server(ha3.serve, '127.0.0.1', 0)
    for n_ in (B.FILE, B.HFILE, B.SFILE):
        os.path.exists(n_) and os.remove(n_)
    c3 = dict(c, port=srv3.sockets[0].getsockname()[1])
    s3 = B.load_state(c['ent'])
    await B.catch_up(c3, s3, now)
    d3 = B.read()
    ok(s3['bf'][1] == min(d3) and min(d3) > h1 - 4 * 24, 'HA keeps 3 days: the averages go up to the first hour of detail (%d hours before now)' % (h1 - s3['bf'][1]))
    await B.backfill(c3, s3)
    hs3 = list(B.read_est())
    ok(max(hs3) == min(d3) - 1, 'no gap between the estimated hours and the detail')
    srv3.close()
    # a boiler not seen firing: looked at again after 6 hours, not every hour
    ha4 = FakeHA([(T0, 5.0)], now)
    srv4 = await asyncio.start_server(ha4.serve, '127.0.0.1', 0)
    c4 = dict(c, port=srv4.sockets[0].getsockname()[1], ent='sensor.quiet')
    ha4.ent = 'sensor.quiet'
    s4 = B.load_state('sensor.quiet')
    await B.catch_up(c4, s4, now)
    k4 = ha4.hist_calls
    await B.catch_up(c4, s4, now + 3600)
    ok(s4['lv'] is None and ha4.hist_calls == k4, 'never seen firing: not read again an hour later')
    await B.catch_up(c4, s4, now + 7 * 3600)
    ok(ha4.hist_calls > k4, '...but after 6 hours')
    srv4.close()
    # an on/off flame sensor, end to end: hours recorded (nothing to learn)
    ha5 = FakeHA([(T0, 'off')] + [(T0 + d * 86400 + 7 * 3600 + k * 3600, v) for d in range(DAYS) for k in range(3) for v in ('on',)] +
                 [], now, ent='binary_sensor.flame')
    ha5.ev = sorted(ha5.ev + [(T0 + d * 86400 + 7 * 3600 + k * 3600 + 600, 'off') for d in range(DAYS) for k in range(3)])
    srv5 = await asyncio.start_server(ha5.serve, '127.0.0.1', 0)
    for n_ in (B.FILE, B.HFILE, B.SFILE):
        os.path.exists(n_) and os.remove(n_)
    c5 = dict(c, port=srv5.sockets[0].getsockname()[1], ent='binary_sensor.flame', kind='on', scale=1)
    s5 = B.load_state(c5['ent'])
    n5 = await B.catch_up(c5, s5, now)
    d5 = B.read()
    day5 = sum(v[0] for h, v in d5.items() if h // 24 == (now - 86400 * 2) // 86400)
    ok(n5 > 200 and s5['lv'] == [0.0, 0.0, 1.0] and day5 == 1800, 'an on/off sensor: hours recorded, 30 minutes on a day of three 10-minute burns (%s)' % day5)
    srv5.close()
    # a websocket refused part-way: closed, not left open
    closed = []
    srv6 = await asyncio.start_server(FakeHA(ev, now).serve, '127.0.0.1', 0)
    st = BF.Stats(dict(c, token='wrong', port=srv6.sockets[0].getsockname()[1]))
    orig = st.__aexit__

    async def spy(*a):
        closed.append(1)
        return await orig(*a)
    st.__aexit__ = spy
    try:
        async with st:
            pass
        ok(False, 'a refused websocket raises')
    except OSError:
        ok(closed == [1] and st.w.is_closing(), 'a refused websocket login: the connection is closed')
    srv6.close()
    # a change exactly on a request's start (HA leaves it out of both sides): still counted
    ha7 = FakeHA([(T0, 6.0), (T0 + 3600, 280.0), (T0 + 7200, 6.0)], T0 + 3 * 86400)
    srv7 = await asyncio.start_server(ha7.serve, '127.0.0.1', 0)
    c7 = dict(c, port=srv7.sockets[0].getsockname()[1])
    r7 = await B.readings(c7, T0 + 3600, T0 + 7200)
    ok(r7[0] == (T0 + 3600, 280.0), 'a change exactly at the start of a request is not lost: %s' % r7[:2])
    srv7.close()
    # a ping inside a long message doesn't count towards its size
    class R:
        def __init__(self, b):
            self.b = b
        async def readexactly(self, n):
            x, self.b = self.b[:n], self.b[n:]
            return x
    class Wr:
        def write(self, b):
            pass
        async def drain(self):
            pass
    body = json.dumps({'x': 'a' * (B.CAP - 12)}).encode()
    fr = bytes([0x01, 126]) + (len(body) - 1).to_bytes(2, 'big') + body[:-1] + bytes([0x89, 2]) + b'hi' + bytes([0x80, 1]) + body[-1:]
    try:
        got7 = await BF._ws_recv(R(fr), Wr())
        ok(len(got7['x']) == B.CAP - 12, 'a ping inside a message as big as allowed: answered, message read')
    except B.TooBig:
        ok(False, 'a ping inside a message as big as allowed: answered, message read')
    # a name that can't be looked up: said in words
    try:
        await B.sensor(dict(c, host='no-such-home-assistant.invalid'))
        ok(False, 'an address that cannot be looked up: refused')
    except OSError as ex:
        ok(B.why(ex) == B.NOT_FOUND, 'an address that cannot be looked up: said in words, not "-2" (%s)' % B.why(ex)[:40])
    # the old files (a full record an hour, before v1.3.59) converted to day blocks, once, the same figures
    for n_ in (B.FILE, B.HFILE, B.SFILE, B.OLD, B.OLDH):
        os.path.exists(n_) and os.remove(n_)
    import random as _r
    rr = _r.Random(5)
    old_d = {}
    with open(B.OLD, 'wb') as f:
        for h in range(T0 // 3600, T0 // 3600 + 24 * 40):
            if rr.random() < 0.6:
                v = (rr.randint(0, 3600), rr.randint(0, 3600), rr.randint(0, 30), rr.randint(50, 100))
                old_d[h] = v
                f.write(struct.pack('<IHHBB', h, *v))
        f.write(struct.pack('<IHHBB', T0 // 3600 + 5, 600, 0, 1, 100))  # (an hour written twice: the last one wins)
        old_d[T0 // 3600 + 5] = (600, 0, 1, 100)
    old_e = {}
    with open(B.OLDH, 'wb') as f:
        for h in list(range(T0 // 3600 - 24 * 30, T0 // 3600))[::-1]:  # (written newest first, as the backfill does)
            old_e[h] = rr.randint(0, 3600)
            f.write(struct.pack('<IH', h, old_e[h]))
    sz_old = os.path.getsize(B.OLD) + os.path.getsize(B.OLDH)
    naps = []

    async def nap():
        naps.append(1)
    got = await B.migrate(nap)
    ok(len(naps) >= 3, 'converting lets the rest of the Pico run as it goes (%d pauses for 70 days)' % len(naps))
    nd, ne = B.read(), B.read_est()
    ok(not os.path.exists(B.OLD) and not os.path.exists(B.OLDH) and set(nd) == set(old_d) and set(ne) == set(old_e), 'the old files converted: every hour there, the old files gone (%s)' % got)
    ok(all(abs(nd[h][0] - old_d[h][0]) <= 7.5 and abs(nd[h][1] - old_d[h][1]) <= 7.5 and nd[h][2:] == old_d[h][2:] for h in old_d) and all(abs(ne[h] - old_e[h]) <= 7.5 for h in old_e),
       '...the same figures, to the 15 seconds kept')
    ok(os.path.getsize(B.FILE) + os.path.getsize(B.HFILE) < sz_old / 1.8, 'and smaller: %d bytes against %d' % (os.path.getsize(B.FILE) + os.path.getsize(B.HFILE), sz_old))
    ok(await B.migrate() == {}, 'converted once only')
    ok('boilmig' not in sys.modules, 'nothing old there: boilmig.py (the conversion, v1.3.187) not loaded, or let go after')
    # a copy failing part-way (the flash full) while joining a new file already started: stops, the old file kept
    with open(B.OLDH, 'wb') as f:
        f.write(struct.pack('<IH', T0 // 3600 - 5, 900))
    real_open = open
    def full_open(n, m='r', *a, **k):
        f = real_open(n, m, *a, **k)
        if n == B.HFILE + '.mig' and 'a' in m:
            class F:
                def __enter__(s): return s
                def __exit__(s, *e): f.close()
                def write(s, b): raise OSError(28, 'No space left on device')
            return F()
        return f
    B.open = full_open
    try:
        await B.migrate()
        ok(False, 'the flash full while converting: stops')
    except OSError:
        ok(os.path.exists(B.OLDH) and len(B.read_est()) == len(old_e), 'the flash full while converting: stops, the old file kept and the new one untouched')
    finally:
        del B.open
    os.remove(B.OLDH)
    # an hour at a time, then the daily merge
    for k in range(6):
        B.append({T0 // 3600 + 24 * 50 + k: [600 + k, 0, 1, 3600]})
    n1 = os.path.getsize(B.FILE)
    saved = await B.tidy_files()
    d6 = B.read()
    ok(saved > 0 and os.path.getsize(B.FILE) == n1 - saved and all(d6[T0 // 3600 + 24 * 50 + k][0] == 600 + (k + 7) // 15 * 15 for k in range(6)) and (await B.tidy_files()) == 0,
       'a day written an hour at a time is merged into one block once a day (%d bytes saved), nothing lost, then left alone' % saved)
    # a different sensor starts again
    ok(B.load_state('sensor.other')['upto'] is None, 'a different sensor starts afresh')
    # an on/off sensor: no averages, so no backfill
    ok(await B.backfill(dict(c, kind='on'), dict(s, bf=[None, 5])) == 0, 'an on/off sensor has no hourly averages to fill from')


asyncio.run(scenario())
# v1.3.85: firing over the pump's own line, the pump's draw drifting (30 W at night to 110 W in the morning, as on a
# real house), the burner about 175 W over it: counted to within a few percent; and where the levels were learnt with
# the pump fast but the evening's is slow (as on that house), fixed levels miss a fifth or more and the line doesn't
def synth(seed, burns, pump_rng, idle_rng, fire_rng, slow):
    import random
    rnd = random.Random(seed)
    sec, t = [], 1795000000 - 1795000000 % 3600
    pump = sum(pump_rng) / 2
    for burn in range(burns):
        pump = min(pump_rng[1], max(pump_rng[0], pump + rnd.uniform(-25, 25)))
        for k in range(rnd.randint(*idle_rng)):
            sec.append((t, pump, 0)); t += 1
        n = rnd.randint(*fire_rng)
        for k in range(n):
            sec.append((t, pump * (1 - slow * k / n) + 172, 1)); t += 1
    mins = [(sec[i][0] + 60, sum(x[1] for x in sec[i:i + 60]) / 60) for i in range(0, len(sec) - 59, 60)]
    g = B.grid(mins, mins[0][0], mins[-1][0] + 60)
    h0, h1 = g[0][0] // 3600 + 1, g[-1][0] // 3600  # (whole hours inside the readings; a minute's average is reported as it ends)
    truth = sum(1 for x in sec if h0 * 3600 - 60 <= x[0] < h1 * 3600 - 60 and x[2])
    return g, h0, h1, truth
g, h0, h1, tr = synth(4, 40, (30.0, 110.0), (300, 1500), (120, 1800), 0.3)
lvd = [2.0, 70.0, 245.0]
st = B.step_add({}, g, lvd)
ok(abs(B.step_of(st, lvd) - 172) < 12, "the burner's own power learnt from the minutes: %.1f W (true 172)" % B.step_of(st, lvd))
fn = sum(r[0] for r in B.hours(g, lvd, h0, h1, False, B.step_of(st, lvd))[0].values())
ok(abs(fn - tr) / tr < 0.05, 'a drifting pump: firing within 5%% of the truth (%.0f s against %d)' % (fn, tr))
g, h0, h1, tr = synth(9, 14, (25.0, 40.0), (400, 1200), (150, 400), 0.0)
lvm = [2.0, 92.0, 272.0]
fe = sum(r[0] for r in B.hours(g, lvm, h0, h1, False, 172.0)[0].values())
fo = sum(r[0] for r in B.hours(g, lvm, h0, h1)[0].values())
ok(abs(fe - tr) / tr < 0.06 and (fo - tr) / tr < -0.15, 'a slow-pump evening on levels learnt in a fast-pump morning: %+.0f%% over the pump\'s line, %+.0f%% by the fixed levels' % (100 * (fe - tr) / tr, 100 * (fo - tr) / tr))
# another load on the circuit through some burns (100 W more in a third of them): the middle of the spread holds
stc = B.step_add({}, g, lvd)
base_step = B.step_of(stc, lvd)
ok(abs(base_step - 172) < 15, '(the evening alone: %.1f W)' % base_step)
gc2, nhi = [], 0
for t, v in g:
    hi = v is not None and v > 182
    nhi += hi
    gc2.append((t, v + 100 if hi and nhi % 3 == 0 else v))
cst = B.step_of(B.step_add({}, gc2, lvd), lvd)
ok(abs(cst - base_step) < 12, 'another load (100 W) through a third of the firing minutes: the power learnt holds (%.1f W against %.1f)' % (cst, base_step))
# readings thinned as they come (per): a sensor changing every second can't fill the Pico with them
async def thin_case():
    real = B.http

    async def fake_http(c, m, path, body=None, cap=0, timeout=15):
        return json.dumps([[{'last_changed': B.t_iso(1000 + k), 'state': str(k)} for k in range(300)]]).encode()
    B.http = fake_http
    try:
        return await B.readings({'ent': 'sensor.x', 'kind': 'w', 'scale': 1}, 1000, 1300, 60)
    finally:
        B.http = real
r = asyncio.run(thin_case())
ok(len(r) == 7 and r[0] == (1000, 0.0) and r[-1] == (1299, 299.0) and all((r[i][0] - 1) // 60 != (r[i + 1][0] - 1) // 60 for i in range(1, len(r) - 1)),
   'readings thinned to the last of each minute as they come (300 a second: %d kept)' % len(r))
async def thin_boundary():
    real = B.http

    async def fake_http(c, m, path, body=None, cap=0, timeout=15):
        return json.dumps([[{'last_changed': B.t_iso(t), 'state': str(v)} for t, v in ((1020, 5), (1080, 280), (1081, 70), (1140, 9))]]).encode()
    B.http = fake_http
    try:
        return await B.readings({'ent': 'sensor.x', 'kind': 'w', 'scale': 1}, 1000, 1200, 60)
    finally:
        B.http = real
rb = asyncio.run(thin_boundary())
raw = [(1000, None), (1020, 5.0), (1080, 280.0), (1081, 70.0), (1140, 9.0)]
ok(B.grid(rb, 1020, 1200) == B.grid([x for x in raw if x[1] is not None], 1020, 1200), 'a reading on a minute boundary kept for that minute: the thinned readings grid as the raw ones (%s)' % rb)
# Home Assistant's readings ~92 s apart on the minute grid: a reading often comes twice; a part-firing reading next
# to its own copy is not the pump alone (it was, v1.3.85: the line rose to it and the burn read two-thirds)
hs = [(0, 30.0), (92, 32.0), (184, 84.0), (276, 212.0), (368, 210.0), (460, 107.0), (552, 29.0), (644, 31.0)]
gd = B.grid(hs, 0, 736)
fsd, ond = B.fire_shares(gd, [2.0, 92.0, 272.0], 177.0)
full = [round(f, 2) for (t, v), f in zip(gd, fsd) if v in (212.0, 210.0)]
part = [round(f, 2) for (t, v), f in zip(gd, fsd) if v == 84.0]
ok(min(full) > 0.95 and all(0.2 < f < 0.4 for f in part), 'a part-firing reading next to its own copy: not the pump alone; the burn reads whole (%s), the part minute in part (%s)' % (full, part))
# ...but a steady pump reported once and held twenty minutes is a pump level all through (Codex's case)
gs = B.grid([(0, 2.0), (60, 30.0), (1260, 210.0), (1860, 30.0), (3060, 2.0)], 0, 3060)
fss, _ = B.fire_shares(gs, [2.0, 92.0, 272.0], 180.0)
fw = [round(f, 2) for (t, v), f in zip(gs, fss) if v == 210.0]
ok(min(fw) > 0.95, 'a steady pump held twenty minutes either side of a burn: still the pump\'s level, the burn whole (%s)' % fw[:3])
# ...and a part-firing reading held three minutes (a poll missed) is still one reading (Codex's case)
gm = B.grid([(0, 2.0), (180, 30.0), (360, 90.0), (540, 210.0), (1080, 90.0), (1260, 30.0), (1440, 2.0)], 0, 1620)
fsm, _ = B.fire_shares(gm, [2.0, 92.0, 272.0], 180.0)
fwm = [round(f, 2) for (t, v), f in zip(gm, fsm) if v == 210.0]
ok(min(fwm) > 0.95, 'a part-firing reading held three minutes (a poll missed): not the pump\'s level, the burn whole (%s)' % fwm[:3])
# short burns at night, the pump low (25 W): a reading part-firing on its own (140 W, under pump_max) is not the pump
# alone (it was before v1.3.90: those burns read none, and the pump's line rose under the next ones)
lvn = [2.5, 92.5, 272.5]
hn, t = [], 0
while t < 4 * 3600:
    k = t // 92
    hn.append((t, 140.0 if k % 13 == 6 else 25.0 + (k % 3)))  # (a burn about every 20 minutes, each in one reading)
    t += 92
gn = B.grid(hn, 0, 4 * 3600)
rn, _ = B.hours(gn, lvn, 0, 4, step=180.0)
want = sum(60 * (140.0 - 26.0) / 180.0 for (tt, v) in gn if v == 140.0)
got = sum(r[0] for r in rn.values())
ok(abs(got - want) < 0.1 * want, 'short burns at night, the pump at 25 W: counted (%.0f s, about %.0f), not taken for the pump' % (got, want))
# ...but the pump changing speed for a while (25 W, then 90 W for ten minutes) is the pump, not firing (Codex's case)
gp = B.grid([(t, 25.0 if not 3600 <= t < 4200 else 90.0) for t in range(0, 7800, 60)], 0, 7800)
rp, _ = B.hours(gp, [2.0, 92.0, 272.0], 0, 2, step=180.0)
ok(sum(r[0] for r in rp.values()) < 1, 'the pump at 90 W for ten minutes among 25 W: no firing (%.0f s)' % sum(r[0] for r in rp.values()))
hp = [(t, 25.0 + (t // 92) % 2 if not 3600 <= t < 4200 else 90.0 + (t // 92) % 3) for t in range(0, 7800, 92)]
rq, _ = B.hours(B.grid(hp, 0, 7800), [2.0, 92.0, 272.0], 0, 2, step=180.0)
ok(sum(r[0] for r in rq.values()) < 20, '...read every ~92 s, wobbling a watt or two: still none (%.0f s)' % sum(r[0] for r in rq.values()))
gx = B.grid([(t, 25.0 if t < 3600 else 90.0 if t < 3660 else 91.0 if t < 4200 else 25.0) for t in range(0, 7800, 60)], 0, 7800)
rx, _ = B.hours(gx, [2.0, 92.0, 272.0], 0, 2, step=180.0)
ok(sum(r[0] for r in rx.values()) < 1, '...a minute at 90 W then nine at 91 W: still the pump (%.0f s; Codex\'s case)' % sum(r[0] for r in rx.values()))
gy = B.grid([(t, 25.0 if t < 3600 else 90.0 if t < 3840 else 91.0 if t < 4080 else 25.0) for t in range(0, 7800, 60)], 0, 7800)
ry, _ = B.hours(gy, [2.0, 92.0, 272.0], 0, 2, step=180.0)
ok(sum(r[0] for r in ry.values()) < 1, '...four minutes at 90 W then four at 91 W: still the pump (%.0f s; Codex\'s case)' % sum(r[0] for r in ry.values()))
# an hour at the boiler's standby power fired none (the calibration's line starts near 0 W, so standby read as ~33 s)
ok(BF.estimate(2.5, [-0.4, 317.4], 2.5) == 0 and BF.estimate(2.5, [-0.4, 317.4]) == 33 and BF.estimate(3.94, [2.5, 300.0]) > 15,
   'an hour at standby: no firing (it was 33 s); an hour with a short burn still counts it')
kc = BF.calibrate([(2.5, 0)] * 50 + [(2.5 + 300 * f, f * 3600) for f in (0.05, 0.1, 0.2, 0.3, 0.5) for _ in range(6)], [2.5, 90.0, 270.0])
ok(kc == [2.5, 300.0], 'the calibration starts at standby and adds up to the firing: %s' % kc)
# grid: a value a minute, each reading holding until the next
gg = B.grid([(100, 5.0), (250, None), (300, 7.0)], 60, 420)
ok(gg == [(60, None), (120, 5.0), (180, 5.0), (240, 5.0), (300, 7.0), (360, 7.0)], 'grid: a value a minute, held, None before the first reading and where one was None (%s)' % gg)
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
