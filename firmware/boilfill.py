"""Home Assistant's hourly averages for the hours before the boiler's detail (moved out of boiler.py in v1.3.189):
the websocket (Stats), the calibration from the hours known both ways, and the back-fill. boiler.backfill loads this
only while there are hours to fill, and lets it go after."""
import asyncio, json, os
from boiler import CAP, FILE, KEEP_DAYS, TooBig, _connect, _days, _nap, append_est, filling, iso_t, read, save_state, t_iso


# the websocket API: Home Assistant's hourly averages (kept for good, unlike the readings)
async def _ws_send(w, text):
    b = text.encode()
    m = os.urandom(4)
    n = len(b)
    hdr = bytes([0x81, 0x80 | n]) if n < 126 else bytes([0x81, 0xFE, n >> 8, n & 255])
    w.write(hdr + m + bytes(b[i] ^ m[i & 3] for i in range(n)))
    await w.drain()


async def _ws_recv(r, w, cap=CAP, timeout=30):
    msg = b''
    while True:
        h = await asyncio.wait_for(r.readexactly(2), timeout)
        op, n = h[0] & 15, h[1] & 127
        if n == 126:
            x = await asyncio.wait_for(r.readexactly(2), timeout)
            n = x[0] << 8 | x[1]
        elif n == 127:
            x = await asyncio.wait_for(r.readexactly(8), timeout)
            n = 0
            for v in x:
                n = n << 8 | v
        if h[1] & 128:
            mk = await asyncio.wait_for(r.readexactly(4), timeout)
        else:
            mk = None
        if op in (0, 1, 2) and len(msg) + n > cap or n > cap:
            raise TooBig()
        p = await asyncio.wait_for(r.readexactly(n), timeout) if n else b''
        if mk:
            p = bytes(p[i] ^ mk[i & 3] for i in range(n))
        if op == 8:
            raise OSError('Home Assistant closed the connection')
        if op == 9:  # ping: pong (masked, as everything a client sends)
            m = os.urandom(4)
            w.write(bytes([0x8A, 0x80 | len(p)]) + m + bytes(p[i] ^ m[i & 3] for i in range(len(p))))
            await w.drain()
            continue
        if op in (0, 1, 2):
            msg += p
            if h[0] & 128:
                return json.loads(msg)


class Stats:
    """async with Stats(c) as s: await s.hourly(t0, t1) -> [(hour, mean W)]"""
    def __init__(self, c):
        self.c, self.r, self.w, self.n = c, None, None, 0

    async def __aenter__(self):
        c = self.c
        self.r, self.w = await _connect(c, 15)
        try:
            return await self._open(c)
        except BaseException:
            await self.__aexit__()  # (a refusal or timeout part-way: the connection is closed, not left to the heap)
            raise

    async def _open(self, c):
        import binascii
        key = binascii.b2a_base64(os.urandom(16)).strip().decode()
        self.w.write(('GET /api/websocket HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                      'Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n' % (c['host'], c['port'], key)).encode())
        await self.w.drain()
        st = await asyncio.wait_for(self.r.readline(), 15)
        if b' 101' not in st:
            raise OSError('Home Assistant would not open its websocket (%s)' % st[:40])
        while (await asyncio.wait_for(self.r.readline(), 15)).strip():
            pass
        await _ws_recv(self.r, self.w)  # auth_required
        await _ws_send(self.w, json.dumps({'type': 'auth', 'access_token': c['token']}))
        a = await _ws_recv(self.r, self.w)
        if a.get('type') != 'auth_ok':
            raise OSError('Home Assistant refused the token')
        return self

    async def __aexit__(self, *a):
        try:
            self.w.close()
            await self.w.wait_closed()
        except Exception:
            pass

    async def ask(self, msg):
        self.n += 1
        msg['id'] = self.n
        await _ws_send(self.w, json.dumps(msg))
        while True:
            a = await _ws_recv(self.r, self.w)
            if a.get('id') == self.n:
                if not a.get('success'):
                    raise OSError('Home Assistant: %s' % ((a.get('error') or {}).get('message') or 'error'))
                return a.get('result')

    async def hourly(self, t0, t1, period='hour'):
        res = await self.ask({'type': 'recorder/statistics_during_period', 'start_time': t_iso(t0), 'end_time': t_iso(t1),
                              'statistic_ids': [self.c['ent']], 'period': period, 'types': ['mean'], 'units': {'power': 'W'}})
        out = []
        for x in (res or {}).get(self.c['ent']) or ():
            s = x.get('start')
            t = int(s) // 1000 if isinstance(s, (int, float)) else iso_t(s)  # (milliseconds: whole numbers throughout)
            out.append((t // 3600, x.get('mean')))
        return out


def estimate(mean, k, idle=None):
    """Firing seconds in an hour from its average power alone (an hour before the detail starts). k: [from W, W per hour
    of firing]: from the boiler's standby power (calibrate), so an hour at standby fired none. idle: the standby power,
    for a k from before v1.3.87 whose line started below it (near 0 W: standby alone read as ~33 s an hour, 6-7 h a
    month that never were)."""
    if mean is None:
        return None
    a = k[0] if idle is None else max(k[0], idle)
    return int(round(3600 * min(1.0, max(0.0, (mean - a) / k[1]))))


def calibrate(pairs, lv):
    """[from W, W per hour of firing]: how an hour's average power maps to its firing, from hours known both ways
    [(mean W, firing s)]. The line starts at the boiler's standby power (an hour at standby fired none) and its slope
    makes the hours that fired or ran the pump add up to their firing: the total of their power over standby over the
    total of their firing (a least-squares line ran its intercept below standby, so every idle hour read ~33 s, and
    weighted the busiest hours, +2.6% in all; this matches the hours' total by its making). Without 24 hours that fired:
    standby and the gap from standby to firing."""
    a = lv[0]
    xs = [(m, f / 3600) for m, f in pairs if f > 0 or m > a + 10]
    if sum(1 for _, y in xs if y > 0.02) >= 24:
        sy = sum(y for _, y in xs)
        sx = sum(x - a for x, _ in xs)
        if sy > 0 and sx > 0:
            k = sx / sy
            if 0.3 * (lv[2] - lv[0]) < k < 3 * (lv[2] - lv[0]):
                return [round(a, 1), round(k, 1)]
    return [round(a, 1), round(lv[2] - lv[0], 1)]


async def backfill(c, s, pause=_nap):
    """The hours before the detail, estimated from Home Assistant's hourly averages, newest first, a week a request.
    Power sensors only (an on/off one has no averages). Returns the number of hours written."""
    bf = s.get('bf')
    if c.get('kind', 'w') != 'w' or not s.get('lv') or not filling(bf):
        return 0
    n = 0
    async with Stats(c) as S:
        if not s.get('k'):
            det = read(FILE, KEEP_DAYS * 24 * 2)
            hs = sorted(det)
            hs = [h for h in hs if h > hs[-1] - KEEP_DAYS * 24] if hs else hs  # (the last 10 days by the clock: one small request)
            pairs = []
            if hs:
                for h, m in await S.hourly(hs[0] * 3600, (hs[-1] + 1) * 3600):
                    d = det.get(h)
                    if m is not None and d and d[3] >= 95:
                        pairs.append((m, d[0]))
            det = None
            s['k'] = calibrate(pairs, s['lv'])
            save_state(s)
        lo, hi = bf
        if lo is None:
            got = await S.hourly(_days(2010, 1, 1) * 86400, hi * 3600, 'month')
            lo = min([h for h, m in got] or [hi])
            s['bf'] = [lo, hi]
            save_state(s)
        while hi > lo:
            a = max(lo, hi - 7 * 24)
            got = await S.hourly(a * 3600, hi * 3600)
            est = [(h, estimate(m, s['k'], s['lv'][0])) for h, m in got if m is not None and a <= h < hi]
            append_est(est)
            n += len(est)
            hi = a
            s['bf'] = [lo, hi]
            save_state(s)
            await pause()
    return n
