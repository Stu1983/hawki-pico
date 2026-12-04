"""tado° heating from tado's cloud: when each room asked for heat, its temperature and target (runs on CPython and
MicroPython).

tado's own servers, with the owner's tado login (approved once through a link: the "device code" login tado asks
apps to use), so it works without Home Assistant. tado X (and the older V3+) keep a day report for every room: when
it called for heat (NONE / LOW / MEDIUM / HIGH), its temperature every 15 minutes and the setting that ran (the
schedule, or a change by hand). Only MEDIUM and HIGH ask the boiler for heat; LOW is a valve just open, the boiler
left off (checked against a boiler's pump: they match hour by hour).

tado allows 100 requests a day without a subscription: one report per room per day, so the Pico fetches yesterday's
each night (18 rooms: 18 requests) and fills in earlier days a few at a time, and never goes past BUDGET in a day.

Files (the home's own days: tado's date, days since 2000-01-01):
  tadoh.bin    <IHH> hour (unix time // 3600), seconds some room asked the boiler for heat (MEDIUM/HIGH), seconds some
               room called at all (LOW too): the whole house, kept for good (70 KB a year)
  tador.bin    <HHHHhh> day, room, minutes asking the boiler for heat, minutes LOW, average temperature and average
               target (x100; -32768 none): each room's day, kept for good (79 KB a year with 18 rooms)
  td_<day>.bin <HBBBBB> room, hour of the day (0-24), minutes asking the boiler, minutes LOW, temperature and target
               (x5, 0.2 C steps; 255 none): each room's hours, the last DAYS days
  tado.json    the home, room names, days done, requests used today (not in backups: room names are personal)
"""
import json, os, struct, time

CLIENT = '1bb50063-6b0c-4d11-bd99-387f4a91cc46'  # (tado's public id for apps using the device code login)
LOGIN, API, HOPS = 'login.tado.com', 'my.tado.com', 'hops.tado.com'
HFILE, RFILE, SFILE = 'tadoh.bin', 'tador.bin', 'tado.json'
HREC, RREC, DREC = '<IHH', '<HHHHhh', '<HBBBBB'
DAYS = 31        # days of each room's hours kept
BUDGET = 60      # requests a day at most (tado's limit is 100: some left for the app's other users of the account)
BACK = 30        # days before the connection filled in, a few each night
NONE16 = -32768
D2000 = 946684800


class Limit(Exception):
    pass


class Expired(Exception):
    pass


# ---------- times ----------
def iso_t(s):
    """'2026-12-03T06:29:56.000Z' -> unix seconds (a whole number: the Pico's floats are 32-bit)"""
    y, mo, d = int(s[0:4]), int(s[5:7]), int(s[8:10])
    y2 = y - (mo <= 2)
    era = y2 // 400
    yoe = y2 - era * 400
    doy = (153 * (mo + (-3 if mo > 2 else 9)) + 2) // 5 + d - 1
    t = (era * 146097 + yoe * 365 + yoe // 4 - yoe // 100 + doy - 719468) * 86400
    t += int(s[11:13]) * 3600 + int(s[14:16]) * 60 + int(s[17:19])
    i = 19
    if i < len(s) and s[i] == '.':
        j = i + 1
        while j < len(s) and '0' <= s[j] <= '9':
            j += 1
        if j > i + 1 and s[i + 1] >= '5':
            t += 1
        i = j
    if i < len(s) and s[i] in '+-':
        off = int(s[i + 1:i + 3]) * 3600 + int(s[i + 4:i + 6]) * 60
        t -= off if s[i] == '+' else -off
    return t


def ymd(day):
    y, m, d = time.gmtime(D2000 + day * 86400)[:3]
    return '%04d-%02d-%02d' % (y, m, d)


# ---------- a day report -> hours ----------
def _clip(iv, a, b):
    """The intervals [(start, end, ...)] cut to a..b (those outside left out)."""
    return [(max(x[0], a), min(x[1], b)) + tuple(x[2:]) for x in iv if min(x[1], b) > max(x[0], a)]


def per_hour(iv, a, b):
    """{hour: seconds} covered by the intervals [(start, end, ...)] between a and b (overlaps counted once)."""
    out = {}
    last = a
    for s, e in sorted((x[0], x[1]) for x in _clip(iv, a, b)):
        s = max(s, last)
        while s < e:
            h = s // 3600
            e2 = min(e, (h + 1) * 3600)
            out[h] = out.get(h, 0) + e2 - s
            s = e2
        last = max(last, e)
    return out


def day_bounds(rep):
    """The home's day the report is for: (start, end) unix seconds (tado sends 15 minutes either side)."""
    a = iso_t(rep['interval']['from']) + 900
    b = iso_t(rep['interval']['to']) - 900
    if not 22 * 3600 <= b - a <= 26 * 3600:
        b = a + int(rep.get('hoursInDay') or 24) * 3600
    return a, b


def parse(rep):
    """One room's day report -> (a, b, calls, lows, hours) where calls/lows are [(start, end)] (asking the boiler;
    LOW) within the day, and hours {hour: [boiler s, low s, temperature or None, target or None, seconds on]};
    None for a report without its calls (unknown)."""
    a, b = day_bounds(rep)
    if not (rep.get('callForHeat') or {}).get('dataIntervals'):
        return None  # (no calls at all is NONE all day: a report without them is unknown, not "no heat")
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
    return a, b, calls, lows, hrs


def summary(hrs):
    """A room's day: (boiler s, low s, average temperature or None, average target or None)."""
    ts = [v[2] for v in hrs.values() if v[2] is not None]  # (temperature: the hours' averages, each hour alike)
    gw = sum(v[4] for v in hrs.values() if v[3] is not None)  # (target: over the time the room was on)
    return (sum(v[0] for v in hrs.values()), sum(v[1] for v in hrs.values()),
            sum(ts) / len(ts) if ts else None, sum(v[3] * v[4] for v in hrs.values() if v[3] is not None) / gw if gw else None)


# ---------- files ----------
def _b5(v):
    return 255 if v is None else max(0, min(254, int(round(v * 5))))


def _h100(v):
    return NONE16 if v is None else max(-32767, min(32767, int(round(v * 100))))


def save_day(day, rooms, house_calls, house_any, a, b, d='.'):
    """rooms: {room id: hrs (from parse)}; house_calls / house_any: every room's intervals together (overlaps once)."""
    j = lambda n: d + '/' + n
    with open(j('td_%d.bin' % day), 'wb') as f:
        for rid in sorted(rooms):
            hrs = rooms[rid]
            h0 = a // 3600
            for h in sorted(hrs):
                v = hrs[h]
                f.write(struct.pack(DREC, rid, h - h0, min(60, (v[0] + 30) // 60), min(60, (v[1] + 30) // 60), _b5(v[2]), _b5(v[3])))
    hc, ha = per_hour(house_calls, a, b), per_hour(house_any, a, b)
    mend(j(HFILE), struct.calcsize(HREC))
    mend(j(RFILE), struct.calcsize(RREC))
    with open(j(HFILE), 'ab') as f:
        for h in range(a // 3600, (b + 3599) // 3600):
            f.write(struct.pack(HREC, h, min(3600, hc.get(h, 0)), min(3600, ha.get(h, 0))))
    with open(j(RFILE), 'ab') as f:
        for rid in sorted(rooms):
            s = summary(rooms[rid])
            f.write(struct.pack(RREC, day, rid, (s[0] + 30) // 60, (s[1] + 30) // 60, _h100(s[2]), _h100(s[3])))  # (minutes: a 25-hour day fits)


def mend(name, size):
    # a record cut short (the power went mid-write): the stray bytes go, or every later record is misaligned
    try:
        n = os.stat(name)[6]
    except OSError:
        return
    if n % size:
        left = n - n % size
        with open(name, 'rb') as f, open(name + '.tmp', 'wb') as g:
            while left > 0:
                b = f.read(min(4096, left))
                if not b:
                    break
                g.write(b)
                left -= len(b)
        os.rename(name + '.tmp', name)


def tidy(today, d='.'):
    """Each room's hours go after DAYS days."""
    for n in os.listdir(d):
        if n.startswith('td_') and n.endswith('.bin'):
            try:
                if int(n[3:-4]) < today - DAYS:
                    os.remove(d + '/' + n)
            except (ValueError, OSError):
                pass


def load_state(d='.'):
    try:
        with open(d + '/' + SFILE) as f:
            s = json.load(f)
        if isinstance(s, dict):
            return s
    except (OSError, ValueError):
        pass
    return {'home': None, 'names': {}, 'done': [], 'used': [0, 0], 'first': None}


def save_state(s, d='.'):
    with open(d + '/' + SFILE + '.tmp', 'w') as f:
        json.dump(s, f)
    os.rename(d + '/' + SFILE + '.tmp', d + '/' + SFILE)


def forget(d='.'):
    for n in os.listdir(d):
        if n in (HFILE, RFILE, SFILE) or n.startswith('td_') and n.endswith('.bin'):
            try:
                os.remove(d + '/' + n)
            except OSError:
                pass


def plan(s, today, room_n):
    """The days to fetch now, newest first: yesterday, then earlier days back to BACK days before the first one,
    as many as today's budget leaves room for (each costs a request per room; one more for the room list)."""
    left = BUDGET - (s['used'][1] if s['used'][0] == today else 0) - 1
    per = max(1, room_n)
    first = s.get('first') or today - 1
    done = set(s.get('done') or ())
    out = []
    for day in range(today - 1, first - BACK - 1, -1):
        if day not in done:
            if left < per:
                break
            out.append(day)
            left -= per
    return out


def spend(s, today, n=1):
    if s['used'][0] != today:
        s['used'] = [today, 0]
    if s['used'][1] + n > BUDGET:
        raise Limit('the day\'s allowance of tado requests is used up (tried again tomorrow)')
    s['used'][1] += n


# ---------- talking to tado ----------
def req(host, method, path, body=None, token=None, deadline=25, cap=90000):
    """One HTTPS request, checked against ca.pem (tado: Amazon's roots). -> (status, body bytes)"""
    import socket, ssl, weather
    t0 = time.time()
    ai = socket.getaddrinfo(host, 443, 0, socket.SOCK_STREAM)[0]
    s = socket.socket(ai[0], socket.SOCK_STREAM, ai[2])
    s.settimeout(15)
    try:
        s.connect(ai[-1])
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.verify_mode = ssl.CERT_REQUIRED
        with open('ca.pem', 'rb') as f:
            ca = f.read()
        try:
            ctx.load_verify_locations(cadata=ca)
        except Exception:
            ctx.load_verify_locations(cadata=ca.decode())
        ca = None
        raw, s = s, ctx.wrap_socket(s, server_hostname=host)
        b = body.encode() if isinstance(body, str) else (body or b'')
        h = '%s %s HTTP/1.0\r\nHost: %s\r\nUser-Agent: hawki-pico\r\nConnection: close\r\n' % (method, path, host)
        if token:
            h += 'Authorization: Bearer %s\r\n' % token
        if method == 'POST':
            h += 'Content-Type: application/x-www-form-urlencoded\r\nContent-Length: %d\r\n' % len(b)
        (s.write if hasattr(s, 'write') else s.sendall)((h + '\r\n').encode() + b)
        rd = s.read if hasattr(s, 'read') else s.recv
        head, parts, n = b'', [], 0  # (the headers kept apart, so the body is joined once: the Pico's memory)
        while True:
            weather._within(s, raw, t0, deadline, host)
            c = rd(1024)
            if not c:
                break
            n += len(c)
            if n > cap:
                raise OSError(host + ' reply too big')
            if parts or head.endswith(b'\r\n\r\n'):
                parts.append(c)
                continue
            head += c
            k = head.find(b'\r\n\r\n')
            if k >= 0:
                parts.append(head[k + 4:])
                head = head[:k + 4]
    finally:
        s.close()
    try:
        st = int(head.split(b' ', 2)[1])
    except (IndexError, ValueError):
        raise OSError('no reply from ' + host)
    out = b''.join(parts)
    parts = None
    return st, out


def _form(d):
    out = []
    for k, v in d.items():
        q = ''
        for ch in str(v):
            q += ch if ch.isalpha() or ch.isdigit() or ch in '-_.~' else '%%%02X' % ord(ch)
        out.append('%s=%s' % (k, q))
    return '&'.join(out)


def start():
    """Begin the login: {'code', 'link', 'device', 'every', 'until'} (the person opens the link and approves)."""
    st, b = req(LOGIN, 'POST', '/oauth2/device_authorize', _form({'client_id': CLIENT, 'scope': 'offline_access'}))
    j = json.loads(b)
    if st != 200 or 'device_code' not in j:
        raise OSError('tado would not start a login (%s)' % (j.get('error') or st))
    return {'code': j['user_code'], 'link': j.get('verification_uri_complete') or 'https://login.tado.com/oauth2/device',
            'device': j['device_code'], 'every': max(5, int(j.get('interval') or 5)),
            'until': int(time.time()) + int(j.get('expires_in') or 300)}


def poll(device):
    """The login approved yet? tokens {'access_token', 'refresh_token', 'expires_in'}, or None while it waits."""
    st, b = req(LOGIN, 'POST', '/oauth2/token', _form({'client_id': CLIENT, 'device_code': device,
                                                       'grant_type': 'urn:ietf:params:oauth:grant-type:device_code'}))
    j = json.loads(b)
    if st == 200 and j.get('refresh_token'):
        return j
    e = str(j.get('error') or '')
    e = e if 0 < len(e) <= 40 and all('a' <= ch <= 'z' or ch == '_' for ch in e) else 'unexpected'  # (a code word, or nothing of it)
    if e in ('authorization_pending', 'slow_down'):
        return None
    raise Expired('the tado login ' + ('ran out of time: connect again' if e == 'expired_token' else 'was not approved (%s)' % (e or st)))


def refresh(rt):
    """New tokens from the refresh token (tado hands out a new refresh token each time: keep it)."""
    st, b = req(LOGIN, 'POST', '/oauth2/token', _form({'client_id': CLIENT, 'grant_type': 'refresh_token', 'refresh_token': rt}))
    j = json.loads(b)
    if st == 200 and j.get('access_token'):
        return j
    if st in (400, 401):
        raise Expired('the tado login has expired: connect again')
    raise OSError('tado login said %s' % st)


def api(host, path, token):
    """GET one of tado's API answers (JSON). Limit when tado says too many; Expired on 401 (the caller renews)."""
    st, b = req(host, 'GET', path, token=token)
    if st == 429:
        raise Limit('tado says too many requests today (tried again tomorrow)')
    if st == 401:
        raise Expired('tado refused the login')
    if st != 200:
        raise OSError('tado said %d' % st)
    return json.loads(b)
