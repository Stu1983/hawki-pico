"""Daily min/max outside temperature from Open-Meteo (free, no account), for the tank's location.

Open-Meteo's archive API covers 1940 to today, so the history can be filled in back to the first
reading. Stored in wx.bin as 6-byte records <uint16 day (days since 2000-01-01), int16 min x10,
int16 max x10>, one per day (~2 KB a year). Days are the location's own calendar days
(timezone=auto), the same days the history page groups your use into. Runs on CPython and MicroPython.
The day's mean wind (10 m, km/h) is kept beside it, 4-byte records <uint16 day, uint16 km/h x10>: recorded days in
wxw.bin, the forecast's in wxfw.bin (replaced whole each time, as wxf.bin): their own files, so wx.bin's format (and
every copy of it already shared) stays.
"""
import json, os, socket, ssl, struct, time
import tlsres

HOST = 'archive-api.open-meteo.com'
FHOST = 'api.open-meteo.com'  # the forecast (next 16 days, plus the last week the archive hasn't caught up on)
FILE = 'wx.bin'
FFILE = 'wxf.bin'  # the forecast, same format as wx.bin
WFILE = 'wxw.bin'  # the day's mean wind, recorded
FWFILE = 'wxfw.bin'  # ... and the forecast's
WNONE = 0xFFFF
NFILE = 'wxn.json'  # the usual weather for each month: average degree days over the last NYEARS full years
NYEARS = 10
BASE = 13.5  # degree days below this daily mean (C): heating needed. 15.5 is the usual base, less the mild days
             # when heating stays off (the same as the built-in UK shape in common.js)
NONE = -32768  # stored for a day Open-Meteo had no figure for, so it isn't asked for again and again
D2000 = 946684800  # 2000-01-01 00:00 UTC


def day_of(t):
    return int((t - D2000) // 86400)


def ymd(day):
    y, m, d = time.gmtime(D2000 + day * 86400)[:3]
    return '%04d-%02d-%02d' % (y, m, d)


def _day(s):
    y, m, d = int(s[0:4]), int(s[5:7]), int(s[8:10])
    # days since 2000-01-01 for a calendar date (civil-from-days inverse, no mktime needed)
    y2 = y - (m <= 2)
    era = y2 // 400
    yoe = y2 - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468 - 10957


def load(name=FILE):
    """{day: (min, max)} in degrees C."""
    out = {}
    try:
        with open(name, 'rb') as f:
            b = f.read()
    except OSError:
        return out
    for i in range(0, len(b) - 5, 6):
        d, lo, hi = struct.unpack_from('<Hhh', b, i)
        out[d] = None if lo == NONE else (lo / 10, hi / 10)  # None: asked, but Open-Meteo has no figure
    return out


def save(days, name=FILE):
    with open(name + '.tmp', 'wb') as f:
        for d in sorted(days):
            v = days[d]
            lo, hi = (NONE, NONE) if v is None else (int(round(v[0] * 10)), int(round(v[1] * 10)))
            f.write(struct.pack('<Hhh', d, lo, hi))
    import os
    os.rename(name + '.tmp', name)


def load_w(name=WFILE):
    """{day: km/h} (None: asked, but Open-Meteo has no figure)."""
    out = {}
    try:
        with open(name, 'rb') as f:
            b = f.read()
    except OSError:
        return out
    for i in range(0, len(b) - 3, 4):
        d, v = struct.unpack_from('<HH', b, i)
        out[d] = None if v == WNONE else v / 10
    return out


def save_w(days, name=WFILE):
    with open(name + '.tmp', 'wb') as f:
        for d in sorted(days):
            v = days[d]
            f.write(struct.pack('<HH', d, WNONE if v is None else min(WNONE - 1, int(round(v * 10)))))
    import os
    os.rename(name + '.tmp', name)


WKEEP = (('daily', 'time'), ('daily', 'temperature_2m_min'), ('daily', 'temperature_2m_max'), ('daily', 'wind_speed_10m_mean'))


def _daily(body):
    # the reply's 'daily' part: from a reply read as it arrived (get_json: a dict), or JSON text
    return (body if isinstance(body, dict) else json.loads(body))['daily']


def parse_w(body):
    """Open-Meteo JSON -> {day: mean wind km/h}; days without one are left out."""
    j = _daily(body)
    out = {}
    for s, v in zip(j['time'], j.get('wind_speed_10m_mean') or []):
        if v is not None and 0 <= v < 400:
            out[_day(s)] = v
    return out


def parse(body):
    """Open-Meteo JSON -> {day: (min, max)}; days with a missing figure are left out."""
    j = _daily(body)
    out = {}
    for s, lo, hi in zip(j['time'], j['temperature_2m_min'], j['temperature_2m_max']):
        if lo is not None and hi is not None and -60 < lo < 60 and -60 < hi < 60:
            out[_day(s)] = (lo, hi)
    return out


def url(lat, lon, d0, d1, wind=False):
    return ('/v1/archive?latitude=%.4f&longitude=%.4f&start_date=%s&end_date=%s'
            '&daily=temperature_2m_max,temperature_2m_min%s&timezone=auto' % (lat, lon, ymd(d0), ymd(d1), ',wind_speed_10m_mean' if wind else ''))


def fetch(lat, lon, d0, d1, deadline=25, wind=False):
    """Recorded days d0..d1 (archive): {day: (min, max)}, or with wind ({day: (min, max)}, {day: km/h})."""
    body = get_json(HOST, url(lat, lon, d0, d1, wind), deadline, WKEEP)
    return (parse(body), parse_w(body)) if wind else parse(body)


def forecast(lat, lon, deadline=25):
    """The next 16 days, and the last 7 (which the archive only has a few days later): (temperatures, winds)."""
    body = get_json(FHOST, '/v1/forecast?latitude=%.4f&longitude=%.4f&daily=temperature_2m_max,temperature_2m_min,wind_speed_10m_mean'
                      '&timezone=auto&past_days=7&forecast_days=16' % (lat, lon), deadline, WKEEP)
    return parse(body), parse_w(body)


def _within(s, raw, t0, deadline, what, cap=15):
    # a deadline for the whole fetch, not per read: each read may only wait for the time left (a server trickling
    # a byte now and then, or gone silent, held the Pico for 15 s per read)
    left = deadline - (time.time() - t0)
    if left <= 0:
        raise OSError(what + ' took too long')
    for o in (s, raw):  # (the TLS socket if it takes a timeout, else the one under it)
        try:
            o.settimeout(max(1, min(cap, left)))  # (and never longer than one read used to wait)
            return
        except Exception:
            pass


CA_WX = 'ca_wx.pem'  # Open-Meteo's own, short list (v1.3.114). Measured on the Pico: a secure connection to Open-Meteo
# took 7.6-8.9 s against ca.pem (its chain: three 384-bit signatures up to ISRG Root X2), every page waiting meanwhile,
# and 3.8 s against this file, which trusts the certificates in between: Let's Encrypt's YE1-YE3 (one of them signs
# Open-Meteo's own certificate: one signature to check, not three). Since v1.3.182 those three alone: ISRG's Root YE,
# X2 and X1 were kept in it too, for any other chain, but X1 and X2 are in ca.pem as well, and the context kept for
# this list held 11.8 KB of the heap for good with them, 6.3 without (measured on the Pico). A chain this list doesn't
# hold (Let's Encrypt signing from another intermediate one day) is refused in the handshake, before anything is sent,
# and checked against ca.pem instead (_open): slower until the list is brought up to date, never failing. All ISRG's,
# all already trusted through X2: no new authority.


def _ca(host=''):
    # which list a host is checked against: Open-Meteo's own short one if it is on the flash, else ca.pem
    if host == 'open-meteo.com' or host.endswith('.open-meteo.com'):  # (the domain and its own hosts: never a look-alike)
        try:
            os.stat(CA_WX)
            return CA_WX
        except OSError:
            pass  # (not there: an install without it: ca.pem, as before)
    return 'ca.pem'


def _ctx(host=''):
    name = _ca(host)
    if name == CA_WX:
        return tlsres.ctx(CA_WX, lambda: _make_ctx(CA_WX))  # (made once and kept: tlsres.ctx)
    return tlsres.ctx('ca.pem', _make_ctx)


def _need(host):
    # the room the handshake needs (tlsres.ROOM): none made for Open-Meteo's short list (ECDSA: little to work out);
    # for anything checked against ca.pem (long RSA chains) the full room
    return 0 if _ca(host) == CA_WX else tlsres.ROOM


def _make_ctx(name='ca.pem'):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.verify_mode = ssl.CERT_REQUIRED
    with open(name, 'rb') as f:
        ca = f.read()
    try:
        ctx.load_verify_locations(cadata=ca)
    except Exception:
        ctx.load_verify_locations(cadata=ca.decode())
    return ctx


def _lists(host):
    # the CA lists a host's certificate is checked against, in turn: Open-Meteo's short one, then ca.pem; any other
    # host (or an install without the short list) ca.pem alone
    return (CA_WX, 'ca.pem') if _ca(host) == CA_WX else ('ca.pem',)


def _open(host, req, t0, deadline):
    """A connection to host with req sent over it, its certificate checked against _lists(host) in turn: the next list
    only when one refuses the chain in the handshake (tlsres.refused: nothing sent yet) and there is time left.
    -> (the plain socket, the TLS one)"""
    ai = socket.getaddrinfo(host, 443, 0, socket.SOCK_STREAM)[0]
    names = _lists(host)
    for k in range(len(names)):
        name = names[k]
        left = deadline - (time.time() - t0)
        if k and left <= 0:
            raise OSError(host + ' took too long')
        s = raw = socket.socket(ai[0], socket.SOCK_STREAM, ai[2])
        try:
            s.settimeout(15 if not k else max(1, min(15, left)))  # (another list: only the time that is left)
            s.connect(ai[-1])
            if k:  # (and again for its handshake, after what the connecting took)
                left = deadline - (time.time() - t0)
                if left <= 0:
                    raise OSError(host + ' took too long')
                s.settimeout(max(1, min(15, left)))
            ctx = tlsres.ctx(CA_WX, lambda: _make_ctx(CA_WX)) if name == CA_WX else tlsres.ctx('ca.pem', _make_ctx)
            s = tlsres.wrap(ctx, s, host, 0 if name == CA_WX else tlsres.ROOM)  # (the memory held for TLS used if it runs short)
            (s.write if hasattr(s, 'write') else s.sendall)(req)  # (the handshake happens here, first)
            return raw, s
        except Exception as ex:
            s.close()
            if k + 1 < len(names) and tlsres.refused(ex):
                continue
            raise


def get(host, path, deadline=25):
    """HTTPS GET, checked against _lists(host) (Open-Meteo is Let's Encrypt -> ISRG). Returns the body."""
    t0 = time.time()
    raw, s = _open(host, ('GET %s HTTP/1.0\r\nHost: %s\r\nUser-Agent: hawki-pico\r\nConnection: close\r\n\r\n' % (path, host)).encode(), t0, deadline)
    try:
        parts, n, pc = [], 0, tlsres.Pieces(s)
        while True:
            _within(s, raw, t0, deadline, host)
            c = pc.read()  # (smaller pieces when the memory is broken up: tlsres.Pieces)
            if not c:
                break
            n += len(c)
            if n > 60000:
                raise OSError(host + ' reply too big')
            parts.append(c)
    finally:
        s.close()
    raw = b''.join(parts)
    head, _, body = raw.partition(b'\r\n\r\n')
    try:
        status = int(head.split(b' ', 2)[1])
    except (IndexError, ValueError):
        raise OSError('no reply from ' + host)
    if status != 200:
        raise OSError('%s said %d' % (host, status))
    return body


def get_json(host, path, deadline=25, keep=None, cap=60000):
    """HTTPS GET of JSON, read as it arrives (jsonstream): only what `keep` names is built, the reply never joined
    into one block nor decoded whole (a year of weather is ~15 KB: joined, then its body copied, it needed twice that in
    one piece; v1.3.71). Checked against ca.pem. -> the decoded value."""
    import jsonstream
    t0 = time.time()
    raw, s = _open(host, ('GET %s HTTP/1.0\r\nHost: %s\r\nUser-Agent: hawki-pico\r\nConnection: close\r\n\r\n' % (path, host)).encode(), t0, deadline)
    try:
        rd0 = s.read if hasattr(s, 'read') else s.recv
        got = [0]

        def rd(n):
            _within(s, raw, t0, deadline, host)
            b = rd0(n)
            got[0] += len(b)
            if got[0] > cap:
                raise OSError(host + ' reply too big')
            return b
        head, whole = tlsres.read_head(rd)  # (a byte at a time: not a byte of the body read here; no limit of its
        if not whole:                       # own: the reply's cap counts the headers too)
            raise OSError('no reply from ' + host)
        try:
            status = int(head.split(b' ', 2)[1])
        except (IndexError, ValueError):
            raise OSError('no reply from ' + host)
        if status != 200:
            try:
                while rd(512):  # (to the end, so the server closes first: the Pico's few connection slots aren't held)
                    pass
            except OSError:
                pass
            raise OSError('%s said %d' % (host, status))
        return jsonstream.load(rd, b'', keep, (), True)  # (to the end: so the server closes first, and junk after is an error)
    finally:
        s.close()


def fill(have, got, d0, d1):
    """Merge a reply for days d0..d1; days it had no figure for are marked missing (None), except
    the last 10 days, which are asked for again (recent figures arrive late)."""
    for d in range(d0, d1 + 1):
        if d in got:
            have[d] = got[d]
        elif d not in have:
            have[d] = None
    return have


def plan(have, first_day, today, chunk=180, wind=None):
    """Which (start, end) day ranges to fetch: everything from first_day missing (from have, or from wind when
    given: days kept from before the wind was), plus the last 10 days again (recent figures settle), at most
    `chunk` days per request, NEWEST first (so old gaps can never hold up recent days)."""
    want = []
    d = first_day
    miss = lambda d: d not in have or wind is not None and d not in wind
    while d <= today:
        if miss(d) or d >= today - 10:
            e = d
            while e + 1 <= today and e + 1 - d < chunk and (miss(e + 1) or e + 1 >= today - 10):
                e += 1
            want.append((d, e))
            d = e + 1
        else:
            d += 1
    return want[::-1]


# ---------- the usual weather for each month (for forecasting beyond the 16-day forecast) ----------
def dd(v):
    """Degree days for one day's (min, max)."""
    return max(0.0, BASE - (v[0] + v[1]) / 2)


def norm_load(lat, lon, name=NFILE):
    """{'at': [lat, lon], 'y': {'2025': [[12 sums of daily degree days], [12 day counts], [12 sums of daily mean wind],
    [12 wind day counts]], ...}} (a year saved before the wind was kept has only the first two: fetched again)"""
    try:
        with open(name) as f:
            n = json.load(f)
        if n.get('at') == [lat, lon] and isinstance(n.get('y'), dict):
            return n
    except (OSError, ValueError):
        pass
    return {'at': [lat, lon], 'y': {}}


def _window(this_year):
    return range(this_year - 1, this_year - 1 - NYEARS, -1)  # the last NYEARS full years, newest first


def norm_add(n, year, got, this_year, wind=None):
    """Add one full year's recorded days (and their wind); years that have dropped out of the window are let go."""
    s, c, ws, wc = [0.0] * 12, [0] * 12, [0.0] * 12, [0] * 12
    for d, v in got.items():
        m = time.gmtime(D2000 + d * 86400)[1] - 1
        s[m] += dd(v)
        c[m] += 1
    for d, v in (wind or {}).items():
        m = time.gmtime(D2000 + d * 86400)[1] - 1
        ws[m] += v
        wc[m] += 1
    n['y'][str(year)] = [s, c, [round(x, 1) for x in ws], wc]
    keep = set(str(y) for y in _window(this_year))
    for k in list(n['y']):
        if k not in keep:
            del n['y'][k]
    return n


def norm_save(n, name=NFILE):
    with open(name + '.tmp', 'w') as f:
        json.dump(n, f)
    import os
    os.rename(name + '.tmp', name)


def norm_next(n, this_year):
    """The next full year to fetch (newest first), or None when all NYEARS are in."""
    for y in _window(this_year):
        if len(n['y'].get(str(y)) or ()) < 4:  # (missing, or from before the wind was kept)
            return y
    return None


def norm_view(n, this_year):
    """Average degree days a day for each month over the years in the window, once 3+ are in (else None)."""
    ys = [n['y'][str(y)] for y in _window(this_year) if str(y) in n['y']]
    if len(ys) < 3:
        return None
    out = []
    for m in range(12):
        c = sum(y[1][m] for y in ys)
        if c < 28 * 3:
            return None
        out.append(round(sum(y[0][m] for y in ys) / c, 2))
    return out


def norm_wind(n, this_year):
    """The usual mean wind (km/h) for each month over the years in the window that have it, once 3+ do (else None)."""
    ys = [n['y'][str(y)] for y in _window(this_year) if len(n['y'].get(str(y)) or ()) >= 4]
    if len(ys) < 3:
        return None
    out = []
    for m in range(12):
        c = sum(y[3][m] for y in ys)
        if c < 28 * 3:
            return None
        out.append(round(sum(y[2][m] for y in ys) / c, 1))
    return out
