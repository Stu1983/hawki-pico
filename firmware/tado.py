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
  tadoh2.bin   day blocks (dayblk.py): each hour, minutes some room asked the boiler for heat (MEDIUM/HIGH) and
               minutes some room called at all (LOW too): the whole house, kept for good (about 19 KB a year)
  tador2.bin   a block a day: each room's minutes asking, minutes LOW, average temperature and target (about 54 KB a
               year with 18 rooms)
  td_<day>.bin <HBBBBB> room, hour of the day (0-24), minutes asking the boiler, minutes LOW, temperature and target
               (x5, 0.2 C steps; 255 none): each room's hours, the last DAYS days
  tado.json    the home, room names, days done, requests used today (not in backups: room names are personal)
"""
import json, os, struct, time
try:
    import asyncio
except ImportError:
    import uasyncio as asyncio

CLIENT = '1bb50063-6b0c-4d11-bd99-387f4a91cc46'  # (tado's public id for apps using the device code login)
LOGIN, API, HOPS = 'login.tado.com', 'my.tado.com', 'hops.tado.com'
HFILE, RFILE, SFILE = 'tadoh2.bin', 'tador2.bin', 'tado.json'
HMAG, RMAG = b'HKT1', b'HKR2'
HSIZE, RITEM = 2, '<HHHBBH'  # house hours (dayblk.py): each hour <BB> minutes asking the boiler, minutes any call;
                             # room days: blocks <H day><B rooms> then each room <HHHBBH> room, minutes asking, minutes LOW,
                             # temperature and target (C + 10, x4: quarter degrees; 255 none), minutes below its target
                             # (65535 unknown)
OFILE, OMAG = 'tadoo.bin', b'HKO1'  # each room's heating on, hour by hour (v1.3.96, the page's "Oil by room" over any
                                    # range): blocks <H day><I start><B hours><B rooms> then each room <H room>, <I the
                                    # hours its calls cover in full, a bit each> and a nibble an hour (low first), its
                                    # minutes on (asking the boiler + keeping temperature)/4
RMAG1, RITEM1 = b'HKR1', '<HHHBB'  # (v1.3.59-87: without the minutes below target; converted once, see migrate)
UNK16 = 65535
OLDH, OLDR = 'tadoh.bin', 'tador.bin'  # (before v1.3.59: <IHH> hour, seconds, seconds and <HHHHhh>: converted once)
HREC, RREC, DREC = '<IHH', '<HHHHhh', '<HBBBBB'
DAYS = 31        # days of each room's 15 minutes kept
BUDGET = 60      # requests a day at most on tado's free allowance (100: some left for the account's other users)
BACK = 30        # days before the connection filled in, a few each night (a year with a bigger allowance)
QUOTA = [None, None]  # tado's allowance and what's left today, from its replies' RateLimit headers (budget())
QMAG = b'HKQ1'   # tq_<day>.bin: each room's day in 15 minutes (room_q / room_range)
SCHED = 'sched.json'
NONE16 = -32768


class Limit(Exception):
    pass


class Expired(Exception):
    pass


class NoReport(OSError):
    pass  # (no report for that room that day: a room added since, say)


# ---------- times ----------
D2000 = 946684800
_NOB = object()  # (in _ISO[2]: no base kept; equal to nothing iso_r could be given)
_ISO = ['?' * 25, 0, _NOB, 0, _NOB, 0]  # the last date met ('2026-12-03') and its midnight's unix seconds: iso_t (at first: what no
# 24-character time can begin with)


def iso_t(s):
    """'2026-12-03T06:29:56.000Z' -> unix seconds (a whole number: the Pico's floats are 32-bit).

    Measured on the Pico (2026-12-06): a day report has ~200 of these, and read the long way (_iso_slow: eight pieces
    of the text cut out, a dozen names) each took 4 ms: 0.87 s of a report's 1.28 s, the Pico answering nobody. A
    report's times are nearly all on one date and all written the same way, so: the date worked out once and kept, the
    time read from its digits. Anything written another way goes the long way, exactly as before.
    (s[i] on text is slow here: MicroPython looks each single character up among every name the program has, ~100 us
    a time, measured: nine of them made a first quick way no quicker than the long one. Bytes give numbers at once.)"""
    if type(s) is int and 631152000 <= s < 1073741824:
        return s + D2000  # (read as a number already, as the reply came in: stamp())
    t = _tod(s)
    if t >= 0:
        return _ISO[1] + t  # (the midnight added last: one long number made, not one for every sum)
    t = _iso_slow(s)
    if type(s) is str and len(s) == 24:  # (written the usual way but on another date: that date kept for the next)
        _ISO[0], _ISO[1] = s[:10], _iso_slow(s[:10] + 'T00:00:00')
        _ISO[2] = _NOB  # (iso_r's kept difference was for the date before)
    return t


def _tod(s):
    """The seconds into its day of a time written the usual way on the date kept (rounded as iso_t rounds); -1 for
    anything else."""
    if type(s) is str and len(s) == 24 and s.startswith(_ISO[0]) and s.endswith('Z'):
        b = s.encode()  # (as bytes: taking one character out of text costs ~100 us each on the Pico, see iso_t)
        # plain ASCII (as many bytes as characters: else the places below are not the characters'), T : : . and nine
        # digits (no loop, two names: a frame small enough for MicroPython to keep on the stack)
        if (len(b) == 24 and b[10] == 84 and b[13] == 58 and b[16] == 58 and b[19] == 46 and 48 <= b[11] <= 57 and 48 <= b[12] <= 57
                and 48 <= b[14] <= 57 and 48 <= b[15] <= 57 and 48 <= b[17] <= 57 and 48 <= b[18] <= 57
                and 48 <= b[20] <= 57 and 48 <= b[21] <= 57 and 48 <= b[22] <= 57):
            # (1933008: the six digits' '0's taken off)
            return (b[11] * 10 + b[12]) * 3600 + (b[14] * 10 + b[15]) * 60 + b[17] * 10 + b[18] - 1933008 + (b[20] >= 53)
    return -1


def iso_r(s, base):
    """iso_t(s) - base, with no long number made on the way for a time on the date kept: the date's midnight less
    `base` is worked out once and kept (measured on the Pico: iso_t(s) - base made 104 bytes of them a time, ~200 times
    a report, which is a collection and a half, ~70 ms)."""
    if type(s) is int and 631152000 <= s < 1073741824:  # (read as a number already: stamp())
        if _ISO[4] != base:
            _ISO[5] = D2000 - base
            _ISO[4] = base
        return _ISO[5] + s
    t = _tod(s)
    if t >= 0:
        if _ISO[2] != base:
            _ISO[3] = _ISO[1] - base
            _ISO[2] = base
        return _ISO[3] + t
    return iso_t(s) - base

_ST = [b'?' * 11, 0]  # stamp(): the last date met (b'2026-12-03') and its midnight in seconds since 2000


def stamp(b, i):
    """A time as tado writes them, b[i:i + 24] = b'2026-12-03T06:29:56.000Z' (bytes, read where they lie in a reply),
    -> seconds since 2000 as a whole number, rounded as iso_t rounds; None for anything not written exactly so, or
    outside 2020..2034 (the caller then keeps the text, read the old way).

    For jsonstream's conv (TIMES): a day report has ~225 times, and kept as text each cost 48 bytes to build and hold
    and 48 more to read (iso_t: on the Pico text has to be copied to bytes to get at its digits): 21 KB a report, two
    or three collections at ~45 ms. Read here they make nothing: seconds since 2000 fit the Pico's small numbers
    (below 2^30) until January 2034; iso_t and iso_r take such a number as the time it is."""
    if (b.find(_ST[0], i, i + 10) == i and b[i + 10] == 84 and b[i + 13] == 58 and b[i + 16] == 58 and b[i + 19] == 46 and b[i + 23] == 90
            and 48 <= b[i + 11] <= 57 and 48 <= b[i + 12] <= 57 and 48 <= b[i + 14] <= 57 and 48 <= b[i + 15] <= 57 and 48 <= b[i + 17] <= 57
            and 48 <= b[i + 18] <= 57 and 48 <= b[i + 20] <= 57 and 48 <= b[i + 21] <= 57 and 48 <= b[i + 22] <= 57):
        # (1933008: the six digits' '0's taken off)
        return _ST[1] + (b[i + 11] * 10 + b[i + 12]) * 3600 + (b[i + 14] * 10 + b[i + 15]) * 60 + b[i + 17] * 10 + b[i + 18] - 1933008 + (b[i + 20] >= 53)
    return _stamp_day(b, i)


def _stamp_day(b, i):
    # another date than the one kept: checked, its midnight worked out in small numbers (as _iso_slow does it) and
    # kept, then read as stamp() reads
    if b.find(_ST[0], i, i + 10) == i:
        return None  # (the date is the one kept: it is the rest that is not written as a time is)
    d = bytes(b[i:i + 10])
    if (len(d) != 10 or d[4] != 45 or d[7] != 45 or min(d[0:4]) < 48 or max(d[0:4]) > 57 or min(d[5:7]) < 48 or max(d[5:7]) > 57
            or min(d[8:10]) < 48 or max(d[8:10]) > 57):
        return None
    y, mo = int(d[0:4]), int(d[5:7])
    y -= mo <= 2
    era = y // 400
    y -= era * 400
    y = (era * 146097 + y * 365 + y // 4 - y // 100 + (153 * (mo + (-3 if mo > 2 else 9)) + 2) // 5 + int(d[8:10]) - 1 - 719468 - 10957) * 86400
    if not 631152000 <= y < 1073741824 - 500000:  # (2020 .. 2034, with room for any two digits of hours)
        return None
    _ST[0], _ST[1] = d, y
    return stamp(b, i)  # (the date is the one kept now: read, or None from the lines above)


TIMES = (('from', 'to', 'timestamp'), stamp)  # (jsonstream's conv for a day report: its times read as numbers)


def _iso_slow(s):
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


def filler(rep):
    """A report for a day the room didn't exist yet: tado sends one anyway, the temperature a flat 20.00 C all day
    and no call for heat. A real sensor never reads the same to a hundredth of a degree for 24 hours."""
    if any(i.get('value') in ('LOW', 'MEDIUM', 'HIGH') for i in rep['callForHeat']['dataIntervals']):
        return False
    ts, n = set(), 0
    for p in ((((rep.get('measuredData') or {}).get('insideTemperature') or {}).get('dataPoints')) or ()):
        try:
            ts.add(float(p['value']['celsius']))
            n += 1
        except (KeyError, TypeError, ValueError):
            pass
    return n >= 80 and ts == {20.0}  # (tado's own signature, nearly every quarter hour of the day: missing readings are a gap)


def parse(rep):
    """One room's day report -> (a, b, calls, lows, hours) where calls/lows are [(start, end)] (asking the boiler;
    LOW) within the day, and hours {hour: [boiler s, low s, temperature or None, target or None, seconds on]};
    None for a report without its calls (unknown)."""
    return parse_both(rep)[0]


def parse_both(rep, quarters=True):
    """(parse(rep), parse_q(rep)) from one pass over the report (quarters False: parse_q's only if parse needs it).

    Measured on the Pico (2026-12-06, a report of 99 readings, 17 calls, 8 settings): parse 660 ms and parse_q 201 ms
    more for a recent day, the Pico answering nobody. Unix seconds are past its small numbers (2^30), so every sum,
    comparison's operand and hour worked out from one made a new long number, thousands a report. Here each time is
    turned into seconds from the hour the day starts in (`base`) as it is read, and all the sums are in those."""
    a, b = day_bounds(rep)
    cf = (rep.get('callForHeat') or {}).get('dataIntervals')
    if not cf:
        return None, None  # (no calls at all is NONE all day: a report without them is unknown, not "no heat")
    if filler(rep):
        return None, None  # (see filler: the caller decides from several such days whether the room existed)
    base = a // 3600 * 3600
    ra, rb = a - base, b - base
    n = (rb + 3599) // 3600
    calls, lows, cov = [], [], []
    for i in cf:
        v = i.get('value')
        if v in ('MEDIUM', 'HIGH', 'LOW'):
            s, e = iso_r(i['from'], base), iso_r(i['to'], base)
        else:
            try:
                s, e = iso_r(i['from'], base), iso_r(i['to'], base)
            except (KeyError, TypeError, ValueError):
                continue
        if s < ra:
            s = ra
        if e > rb:
            e = rb
        if e > s:
            cov.append((s, e))
            if v == 'LOW':
                lows.append((s, e))
            elif v in ('MEDIUM', 'HIGH'):
                calls.append((s, e))
    hc, hl, hv = _hours(calls, n, ra), _hours(lows, n, ra), _hours(cov, n, ra)
    nq = min(100, (rb - ra + 899) // 900)
    ts, tn, sm, cn = _sums(rep, base, ra, rb, n, nq)
    ws, wn = [0.0] * n, [0] * n  # target: time-weighted over the hour, while the room is on
    for i in ((rep.get('settings') or {}).get('dataIntervals') or ()):
        v = i.get('value') or {}
        try:
            tg = float(v['temperature']['celsius']) if v.get('power') == 'ON' else None
        except (KeyError, TypeError, ValueError):
            tg = None
        if tg is None:
            continue
        s, e = iso_r(i['from'], base), iso_r(i['to'], base)
        if s < ra:
            s = ra
        if e > rb:
            e = rb
        while s < e:
            h = s // 3600
            e2 = (h + 1) * 3600
            if e2 > e:
                e2 = e
            ws[h] += tg * (e2 - s)
            wn[h] += e2 - s
            s = e2
    q = _quarters(rep, a, base, nq, sm, cn)
    below = [0] * n
    # each quarter hour the room was on and its temperature below its target (both to a quarter degree)
    temps, tg = q[2], q[3]
    tgt, ti = 255, 0
    for k in range(q[1]):
        while ti < len(tg) and tg[ti][0] <= k:
            tgt = tg[ti][1]
            ti += 1
        if temps[k] != 255 and tgt != 255 and temps[k] < tgt:
            h = (ra + k * 900) // 3600
            if h < n:
                below[h] += 900
    hrs, h0 = {}, base // 3600
    for h in range(n):
        # (boiler s, low s, temperature, target, seconds on = the target's weight, seconds below its target, seconds
        # its calls cover, NONE included: an hour not covered isn't known to be off)
        hrs[h0 + h] = [hc[h], hl[h], ts[h] / tn[h] if tn[h] else None, ws[h] / wn[h] if wn[h] else None, wn[h], below[h], hv[h]]
    return (a, b, [(base + s, base + e) for s, e in calls], [(base + s, base + e) for s, e in lows], hrs), q if quarters else None


def _sums(rep, base, ra, rb, nh, nq):
    """The report's temperature readings added up, in one pass: (sum, count) for each of nh hours from `base` (those
    within the day, ra..rb seconds from it) and for each of nq quarter hours from the day's start; readings that can't
    be read left out. -> (hour sums, hour counts, quarter sums, quarter counts)"""
    ts, tn, sm, cn = [0.0] * nh, [0] * nh, [0.0] * nq, [0] * nq
    for p in ((((rep.get('measuredData') or {}).get('insideTemperature') or {}).get('dataPoints')) or ()):
        try:
            t, c = iso_r(p['timestamp'], base), float(p['value']['celsius'])
        except (KeyError, TypeError, ValueError):
            continue
        if -30 < c < 60:
            k = (t - ra) // 900
            if 0 <= k < nq:
                sm[k] += c
                cn[k] += 1
            if nh and ra <= t < rb:
                t //= 3600
                ts[t] += c
                tn[t] += 1
    return ts, tn, sm, cn

def _hours(iv, n, last):
    """Seconds of each of n hours covered by the intervals [(start, end)] (seconds from the first hour's start, already
    within the day; overlaps counted once), from `last` on: per_hour() in small numbers."""
    out = [0] * n
    for s, e in sorted(iv):
        if s < last:
            s = last
        while s < e:
            h = s // 3600
            e2 = (h + 1) * 3600
            if e2 > e:
                e2 = e
            out[h] += e2 - s
            s = e2
        if e > last:
            last = e
    return out

def union(iv):
    """The intervals [(start, end, ...)] as one sorted list of (start, end) with those that overlap or touch joined:
    per_hour() of it is per_hour() of them all. The night's read keeps the house's calls this way as it goes from
    room to room (v1.3.122: every room's own list kept whole, with every room's hours, left 29 KB free by the last
    of 18 rooms, and the read ran out of memory)."""
    out = []
    for s, e in sorted((x[0], x[1]) for x in iv):
        if e <= s:
            continue
        if out and s <= out[-1][1]:
            if e > out[-1][1]:
                out[-1] = (out[-1][0], e)
        else:
            out.append((s, e))
    return out


def pack_room(hrs):
    """A room's hours from parse(), made small to keep while the other rooms are read: all that save_day() and
    save_hours() use of them: ('p', summary(hrs), its first hour, how many, the hours its calls cover (a bit each),
    a byte an hour: the 4-minute steps asking + LOW, 0-15). Measured on the Pico: 2 KB a room as parse() gives them
    (37 KB for 18 rooms), ~150 bytes this way."""
    if not hrs:
        return ('p', summary(hrs), 0, 0, 0, b'')
    h0 = min(hrs)
    n = max(hrs) - h0 + 1
    known, nib = 0, bytearray(n)
    for k in range(n):
        v = hrs.get(h0 + k)
        if v:
            nib[k] = min(15, (int(v[0] + v[1]) + 120) // 240)
            if len(v) < 7 or v[6] >= 3540:
                known |= 1 << k
    return ('p', summary(hrs), h0, n, known, bytes(nib))


def summary(hrs):
    """A room's day: (boiler s, low s, average temperature or None, average target or None, s below its target)."""
    if isinstance(hrs, tuple):  # (pack_room: worked out when it was packed)
        return hrs[1]
    ts = [v[2] for v in hrs.values() if v[2] is not None]  # (temperature: the hours' averages, each hour alike)
    gw = sum(v[4] for v in hrs.values() if v[3] is not None)  # (target: over the time the room was on)
    return (sum(v[0] for v in hrs.values()), sum(v[1] for v in hrs.values()),
            sum(ts) / len(ts) if ts else None, sum(v[3] * v[4] for v in hrs.values() if v[3] is not None) / gw if gw else None,
            sum(v[5] for v in hrs.values() if len(v) > 5))


# ---------- files ----------
def _b5(v):
    return 255 if v is None else max(0, min(254, int(round(v * 5))))


def _h100(v):
    return NONE16 if v is None else max(-32767, min(32767, int(round(v * 100))))


LEV = {'NONE': 0, 'LOW': 1, 'MEDIUM': 2, 'HIGH': 3}


def parse_q(rep):
    """One room's report in 15 minutes: (a, slots, temps (bytes, C+10 x4, 255 none), target changes [(slot, code)],
    call changes [(slot, 0 none/1 low/2 medium/3 high)]); None as parse() would (no calls, or tado's stand-in)."""
    if not (rep.get('callForHeat') or {}).get('dataIntervals') or filler(rep):
        return None
    a, b = day_bounds(rep)
    base = a // 3600 * 3600
    n = min(100, (b - a + 899) // 900)
    q = _sums(rep, base, a - base, b - base, 0, n)
    return _quarters(rep, a, base, n, q[2], q[3])


def _quarters(rep, a, base, n, sm, cn):
    """parse_q's answer, the quarter hours' sums and counts given (_sums)."""
    ra = a - base
    temps = bytes(_q4(sm[k] / cn[k]) if cn[k] else 255 for k in range(n))

    def changes(iv, code):
        out = []
        for i in iv:
            try:
                k = max(0, (iso_r(i['from'], base) - ra + 450) // 900)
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


def room_q(rid, q):
    """One room's 15-minute day as bytes: <H room><B n> temps, <B k> k x <BB> target changes, <B k> k x <BB> calls."""
    a, n, temps, tg, cl = q
    b = bytearray(struct.pack('<HB', rid, n)) + temps
    for ch in (tg, cl):
        ch = ch[:255]
        b.append(len(ch))
        for k, v in ch:
            b.extend(bytes([k, v]))
    return bytes(b)


QGEN = [0]  # goes up whenever a 15-minute day file is written or removed (save_q, tidy, forget; a file put on by hand:
#             webreq): the pages' stamp for /api/tado?f=qa (core.data_stamps 'tq'), so a browser keeps a month of
#             every room (67 KB, 1.6 s from the Pico) until one changes: they are written at night only


def save_q(day, a, blocks, d='.'):
    """tq_<day>.bin: QMAG <H day><I start> then each room's room_q bytes (written whole, then renamed in)."""
    p = d + '/tq_%d.bin' % day
    QGEN[0] += 1  # (first: a write cut short may have left something changed all the same)
    with open(p + '.tmp', 'wb') as f:
        f.write(QMAG + struct.pack('<HI', day, a))
        for b in blocks:
            f.write(b)
    os.rename(p + '.tmp', p)
    QGEN[0] += 1


def room_range(rid, d0, d1, d='.'):
    """One room's 15 minutes over days d0..d1 for the page: for each day with it, <H day><I start> + its room_q bytes."""
    out = bytearray()
    for day in range(d0, d1 + 1):
        try:
            f = open(d + '/tq_%d.bin' % day, 'rb')
        except OSError:
            continue
        with f:
            h = f.read(10)
            if len(h) < 10 or h[:4] != QMAG:
                continue
            body = f.read()
        i = 0
        while i + 3 <= len(body):
            r, n = struct.unpack_from('<HB', body, i)
            j = i + 3 + n
            for _ in range(2):
                if j >= len(body):
                    break
                j += 1 + 2 * body[j]
            if r == rid:
                out.extend(h[4:10])
                out.extend(body[i:j])
                break
            i = j
    return bytes(out)


def q_all(d0, d1, d='.'):
    """Every room's 15 minutes over days d0..d1, a day at a time (the page's room comparisons: one request, each day's
    file opened once, where a room at a time opens every file for each room): for each day with its file,
    <H day><I start><H length> then the file's room blocks as they are (each as room_range sends one room's)."""
    for day in range(d0, d1 + 1):
        try:
            f = open(d + '/tq_%d.bin' % day, 'rb')
        except OSError:
            continue
        with f:
            h = f.read(10)
            if len(h) < 10 or h[:4] != QMAG:
                continue
            body = f.read()
        if len(body) > 65535:
            continue
        yield h[4:10] + struct.pack('<H', len(body)) + body


def q_days(today, d='.'):
    """The days of the last DAYS that have their 15-minute file."""
    have = set()
    for n in os.listdir(d):
        if n.startswith('tq_') and n.endswith('.bin'):
            try:
                have.add(int(n[3:-4]))
            except ValueError:
                pass
    return have


def sched_parse(j):
    """A room's schedule (hops /rooms/<id>/schedule) -> [[day type, start, end, target or None (off)]]."""
    out = []
    for b in (j or {}).get('schedule') or ():
        st = b.get('setting') or {}
        try:
            t = float(st['temperature']['value']) if st.get('power') == 'ON' else None
        except (KeyError, TypeError, ValueError):
            t = None
        out.append([str(b.get('dayType') or '')[:20], str(b.get('start') or '')[:5], str(b.get('end') or '')[:5], t])
    return out[:120]


WEEK = ('MONDAY', 'TUESDAY', 'WEDNESDAY', 'THURSDAY', 'FRIDAY', 'SATURDAY', 'SUNDAY')
SCHED_MIN, SCHED_MAX, SCHED_BLOCKS = 5.0, 25.0, 12  # (a target's range, tado's; blocks a day at most)


def _hm(t):
    # 'HH:MM' (quarter hours, '24:00' the day's end) -> minutes, else ValueError
    if not isinstance(t, str) or len(t) != 5 or t[2] != ':' or not (t[:2] + t[3:]).isdigit():
        raise ValueError('a time is HH:MM: %r' % (t,))
    m = int(t[:2]) * 60 + int(t[3:])
    if m > 1440 or int(t[3:]) > 59 or m % 15:
        raise ValueError('times go in quarter hours: %s' % t)
    return m


def sched_day_body(day, blocks):
    """One weekday's schedule as tado X takes it (POST hops /homes/<home>/rooms/<room>/schedule, one weekday a request:
    checked on a real home 2026-12-05, an unchanged day written back answered 204 and read back the same).
    blocks: [[start 'HH:MM', end 'HH:MM', target C]] covering the whole day in order, 00:00 to 24:00 with no gap, each
    at least a quarter hour, targets 5-25 C in half degrees. Everything is checked before anything is sent: ValueError
    says what's wrong. (No 'off' blocks: none seen in a schedule yet, so their form isn't known.)"""
    if day not in WEEK:
        raise ValueError('not a day: %r' % (day,))
    if not isinstance(blocks, (list, tuple)) or not 1 <= len(blocks) <= SCHED_BLOCKS:
        raise ValueError('a day has 1 to %d blocks' % SCHED_BLOCKS)
    out, at = [], 0
    for b in blocks:
        if not isinstance(b, (list, tuple)) or len(b) != 3:
            raise ValueError('a block is [start, end, target]')
        a, e = _hm(b[0]), _hm(b[1])
        if a != at:
            raise ValueError('the blocks must run on from each other, from 00:00 (%s)' % b[0])
        if e <= a:
            raise ValueError('a block ends after it starts (%s to %s)' % (b[0], b[1]))
        try:
            t = float(b[2])
        except (TypeError, ValueError):
            raise ValueError('a target is a temperature: %r' % (b[2],))
        if not SCHED_MIN <= t <= SCHED_MAX or t * 2 != int(t * 2):
            raise ValueError('targets go from %g to %g C in half degrees: %g' % (SCHED_MIN, SCHED_MAX, t))
        out.append({'dayType': day, 'start': b[0], 'end': b[1], 'setting': {'power': 'ON', 'temperature': {'value': t}}})
        at = e
    if at != 1440:
        raise ValueError('the last block ends at 24:00')
    return json.dumps({'dayType': day, 'daySchedule': out})


def now_parse(rooms):
    """hops /rooms (one request, every room) -> {room: [temperature, target or None, heating %, humidity %]}."""
    out = {}
    for r in rooms or ():
        try:
            sd = r.get('sensorDataPoints') or {}
            st = r.get('setting') or {}
            out[str(r['id'])] = [(sd.get('insideTemperature') or {}).get('value'), (st.get('temperature') or {}).get('value') if st.get('power') == 'ON' else None,
                                 (r.get('heatingPower') or {}).get('percentage'), (sd.get('humidity') or {}).get('percentage')]
        except (KeyError, TypeError, AttributeError):
            continue
    return out


def save_day(day, rooms, house_calls, house_any, a, b, d='.'):
    """rooms: {room id: hrs (from parse)}; house_calls / house_any: every room's intervals together (overlaps once)."""
    j = lambda n: d + '/' + n
    hc, ha = per_hour(house_calls, a, b), per_hour(house_any, a, b)
    import dayblk
    dayblk.append(j(HFILE), HMAG, HSIZE, dict((h, bytes([_m(hc.get(h, 0)), _m(ha.get(h, 0))])) for h in range(a // 3600, (b + 3599) // 3600)))
    room_day(day, [(rid,) + summary(rooms[rid]) for rid in sorted(rooms)], j(RFILE))
    save_hours(day, a, (b - a) // 3600, rooms, j(OFILE))


def hours_block(day, a, n, rooms):
    """One day's block of each room's minutes on an hour (rooms: {room: hrs from parse}; a: the day's start, n: its
    hours, 23-25): a nibble an hour, (asking + LOW seconds) in 4-minute steps, 0-15."""
    rows = [r for r in sorted(rooms) if 0 <= int(r) < 65536]
    b = bytearray(struct.pack('<HIBB', day, a, n, len(rows)))
    h0 = a // 3600
    for r in rows:
        hrs = rooms[r]
        nib, known = [], 0
        if isinstance(hrs, tuple):  # (pack_room: the same, worked out when it was packed; its own first hour may differ)
            rh, rn, rk, rb = hrs[2], hrs[3], hrs[4], hrs[5]
            for k in range(n):
                j = h0 + k - rh
                ok = 0 <= j < rn
                nib.append(rb[j] if ok else 0)
                if ok and rk >> j & 1:
                    known |= 1 << k
        else:
            for k in range(n):
                v = hrs.get(h0 + k)
                nib.append(min(15, (int(v[0] + v[1]) + 120) // 240) if v else 0)
                if v and (len(v) < 7 or v[6] >= 3540):  # (its calls cover the hour: a report starting part-way leaves the hours before not known)
                    known |= 1 << k
        b.extend(struct.pack('<HI', int(r), known))
        b.extend(bytes(nib[i] | ((nib[i + 1] << 4) if i + 1 < n else 0) for i in range(0, n, 2)))
    return b


def _oblen(h):
    # a block's body from its header (8 bytes): each room 2 + 4 (the hours known) + its nibbles
    return h[7] * (6 + (h[6] + 1) // 2)


def save_hours(day, a, n, rooms, name=None):
    """One day's rooms' hours appended (a block cut short at the end trimmed first, as for the other day files)."""
    import dayblk
    name = name or OFILE
    dayblk.whole(name, len(OMAG), (8, _oblen))
    try:
        sz = os.stat(name)[6]
    except OSError:
        sz = 0
    with open(name, 'ab') as f:
        if sz == 0:
            f.write(OMAG)
        f.write(hours_block(day, a, n, rooms))


def hours_days(name=None):
    """The days the hours file has (headers only: the bodies skipped), as a set."""
    out = set()
    try:
        f = open(name or OFILE, 'rb')
    except OSError:
        return out
    with f:
        if f.read(4) != OMAG:
            return out
        while True:
            h = f.read(8)
            if len(h) < 8:
                break
            k = _oblen(h)
            if len(f.read(k)) < k:
                break
            out.add(h[0] | h[1] << 8)
    return out


def hours_read(name=None):
    """{(day, room): (start, [minutes on an hour, None where not known])}, a day's last block winning (tests; the
    page reads the file)."""
    out = {}
    try:
        f = open(name or OFILE, 'rb')
    except OSError:
        return out
    with f:
        if f.read(4) != OMAG:
            return out
        while True:
            h = f.read(8)
            if len(h) < 8:
                break
            day, a, n, m = struct.unpack('<HIBB', h)
            body = f.read(_oblen(h))
            if len(body) < _oblen(h):
                break
            i, w = 0, (n + 1) // 2
            for _ in range(m):
                r, kn = struct.unpack_from('<HI', body, i)
                nb = body[i + 6:i + 6 + w]
                out[(day, r)] = (a, [((nb[k // 2] >> (4 * (k % 2))) & 15) * 4 if kn >> k & 1 else None for k in range(n)])
                i += 6 + w
    return out


def _m(sec):
    return max(0, min(60, (sec + 30) // 60))


def _q4(v):
    return 255 if v is None else max(0, min(254, int(round((v + 10) * 4))))


def _below_m(r):
    # a row's minutes below its target (65535: unknown, a row without them)
    return UNK16 if len(r) < 6 or r[5] is None else min(UNK16 - 1, (int(r[5]) + 30) // 60)


def room_block(day, rows):
    """rows: [(room, seconds asking, seconds LOW, temperature or None, target or None[, seconds below target])] -> one
    block's bytes."""
    rows = [r for r in rows if 0 <= int(r[0]) < 65536]
    b = bytearray(struct.pack('<HB', day, len(rows)))
    for r in rows:
        b.extend(struct.pack(RITEM, int(r[0]), min(65535, (r[1] + 30) // 60), min(65535, (r[2] + 30) // 60), _q4(r[3]), _q4(r[4]), _below_m(r)))
    return b


def room_day(day, rows, name=RFILE):
    """One room-day block appended (a block cut short at the end trimmed first)."""
    b = room_block(day, rows)
    try:
        with open(name, 'rb') as f:
            mg = f.read(4)
    except OSError:
        mg = b''
    if mg == RMAG1:  # (a file not yet converted (migrate failed: the flash full): never trimmed or added to at the new size)
        raise OSError('%s is not converted yet' % name)
    import dayblk
    dayblk.whole(name, len(RMAG), (3, lambda h: h[2] * struct.calcsize(RITEM)))  # (a block cut short at the end: trimmed first)
    try:
        n = os.stat(name)[6]
    except OSError:
        n = 0
    with open(name, 'ab') as f:
        if n == 0:
            f.write(RMAG)
        f.write(b)


def room_days(name=RFILE):
    """{(day, room): (minutes asking, minutes LOW, temperature or None, target or None, minutes below target or None)},
    the last block winning."""
    out = {}
    try:
        f = open(name, 'rb')
    except OSError:
        return out
    k = struct.calcsize(RITEM)
    with f:
        if f.read(4) != RMAG:
            return out
        while True:
            h = f.read(3)
            if len(h) < 3:
                break
            day, n = struct.unpack('<HB', h)
            body = f.read(n * k)
            if len(body) < n * k:
                break
            for i in range(n):
                rm, a, lw, t, g, bl = struct.unpack_from(RITEM, body, i * k)
                out[(day, rm)] = (a, lw, None if t == 255 else t / 4 - 10, None if g == 255 else g / 4 - 10, None if bl == UNK16 else bl)
    return out


KFILE = 'tadok.json'  # each room's kind on its own (also '_kinds' in the schedules' file): small, for the Rooms list


def room_segs(day0, name=RFILE):
    """The parts of the room-days file holding its mark and every block of day0 or later: [(offset, length)], runs of
    blocks next to each other as one (the page's first load wants the last few weeks, not every day there is: 72 KB
    took 2.4 s to send). Headers only are read. [] if the file isn't there or isn't this format."""
    k = struct.calcsize(RITEM)
    try:
        f = open(name, 'rb')
    except OSError:
        return []
    out = []
    with f:
        if f.read(4) != RMAG:
            return []
        out.append([0, 4])
        at = 4
        size = os.stat(name)[6]
        while True:
            f.seek(at)
            h = f.read(3)
            if len(h) < 3:
                break
            n = 3 + h[2] * k
            if at + n > size:
                break  # (a block cut short at the end)
            if (h[0] | h[1] << 8) >= day0:
                if out[-1][0] + out[-1][1] == at:
                    out[-1][1] += n
                else:
                    out.append([at, n])
            at += n
    return out


def kinds_keep(k, d='.'):
    """Each room's kind kept on its own too (KFILE)."""
    with open(d + '/' + KFILE + '.tmp', 'w') as f:
        json.dump(k, f)
    os.rename(d + '/' + KFILE + '.tmp', d + '/' + KFILE)


def sched_kinds(name=None):
    """The rooms' kinds ('_kinds') out of the schedules' file, the schedules themselves passed over as they are read
    (jsonstream): loading the whole file to pick this out ran the Pico out of memory while the night's new schedules
    were in hand (heat.tado_sched, 2026-12-06: MemoryError with 43 KB free). -> dict, or None (no file, no kinds)."""
    import jsonstream
    try:
        with open(name or SCHED, 'rb') as f:
            v = jsonstream.load(f.read, b'', (('_kinds',),), (), True)  # (whole: anything after it refused, as json.load)
    except (OSError, ValueError):
        return None
    k = v.get('_kinds') if isinstance(v, dict) else None
    return k if isinstance(k, dict) and k else None


def sched_pick(keys, name=None):
    """Only these keys (room ids, '_kinds') out of the schedules' file, the rest passed over as read (jsonstream, as
    sched_kinds). -> dict of those found; {} with no file; None if it is there but can't be read (or isn't a dict).
    MemoryError is left to the caller."""
    import jsonstream
    try:
        f = open(name or SCHED, 'rb')
    except OSError as ex:
        return {} if ex.args and ex.args[0] == 2 else None  # (ENOENT: none yet, nothing to keep; anything else: unread)
    try:
        with f:
            v = jsonstream.load(f.read, b'', tuple((str(k),) for k in keys), (), True)
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) else None


class BadFile(ValueError):
    pass  # (the schedules' file there but not one whole JSON object: sched_put)


def sched_put(key, val, name=None):
    """One key of the schedules' file (a room's schedule, or '_kinds') set to val, or taken out (val None), every other
    key copied over as its text stands, a value at a time: never the whole file built in memory (v1.3.165: json.load of
    the 25 KB file failed on the Pico with 38 KB free, so a schedule changed from the page, a room read again, or the
    weekly kinds could not be saved). The file is replaced only once the new one is whole. No file: one made with val.
    -> True if the file changed. OSError (there but unreadable), BadFile (not one whole JSON object): nothing changed."""
    name = name or SCHED
    key = str(key)
    vb = None if val is None else json.dumps(val).encode()  # (first: a value that can't be written changes nothing)
    try:
        src = open(name, 'rb')
    except OSError as ex:
        if not (ex.args and ex.args[0] == 2):
            raise
        src = None
    if src is None and val is None:
        return False
    tmp = name + '.tmp'
    found, n = False, 0
    try:
        with open(tmp, 'wb') as out:
            out.write(b'{')
            if src is not None:
                with src:
                    for k, raw in _top_items(src):
                        if k == key:
                            found = True
                            continue
                        out.write((b',' if n else b'') + json.dumps(k).encode() + b':' + raw)
                        n += 1
                        raw = None
            if vb is not None:
                out.write((b',' if n else b'') + json.dumps(key).encode() + b':' + vb)
            out.write(b'}')
        if val is None and not found:
            os.remove(tmp)
            return False
        os.rename(tmp, name)
        return True
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _top_items(f):
    """(key, the value's JSON text as bytes) for each key of the top-level object in file f, read 512 bytes at a time;
    ValueError for anything that isn't one whole JSON object."""
    buf, i = f.read(512), 0

    def more():
        return f.read(512)

    def nb():  # (the next byte that isn't white space, or -1 at the end)
        nonlocal buf, i
        while True:
            while i < len(buf):
                c = buf[i]
                i += 1
                if c not in (32, 9, 10, 13):
                    return c
            buf, i = more(), 0
            if not buf:
                return -1

    if nb() != 123:  # '{'
        raise BadFile('not a JSON object')
    c = nb()
    if c == 125:  # '}': empty
        if nb() != -1:
            raise BadFile('more after the object')
        return
    while True:
        if c != 34:
            raise BadFile('bad key')
        kb = bytearray()  # the key's text (escapes kept, then decoded by json)
        esc = False
        while True:
            if i >= len(buf):
                buf, i = more(), 0
                if not buf:
                    raise BadFile('cut short')
            c = buf[i]
            i += 1
            if esc:
                esc = False
            elif c == 92:
                esc = True
            elif c == 34:
                break
            kb.append(c)
        try:
            k = json.loads(b'"' + bytes(kb) + b'"')
        except ValueError:
            raise BadFile('a broken key')
        if nb() != 58:  # ':'
            raise BadFile('no colon')
        c = nb()
        if c == -1:
            raise BadFile('cut short')
        v = bytearray([c])
        depth = 1 if c in (91, 123) else 0
        ins, esc, end = c == 34, False, False
        st = [c] if depth else []  # (the open brackets: each must close with its own kind. A list: MicroPython's
        #                             bytearray has no pop(), v1.3.165 failed on the Pico with it)
        if depth == 0 and not ins:  # (a plain value: number, true, false, null; short)
            while True:
                if i >= len(buf):
                    buf, i = more(), 0
                    if not buf:
                        break
                c = buf[i]
                if c in (44, 125, 32, 9, 10, 13):
                    break
                v.append(c)
                i += 1
            end = True
        while not end:  # (a piece at a time, a byte at a time through it; the piece copied whole once its end is known)
            if i >= len(buf):
                buf, i = more(), 0
                if not buf:
                    raise BadFile('cut short')
            p0 = i
            for c in memoryview(buf)[i:]:
                i += 1
                if ins:
                    if esc:
                        esc = False
                    elif c == 92:
                        esc = True
                    elif c == 34:
                        ins = False
                        if depth == 0:
                            end = True
                            break
                elif c == 34:
                    ins = True
                elif c == 91 or c == 123:
                    depth += 1
                    st.append(c)
                elif c == 93 or c == 125:
                    if st.pop() != c - 2:  # ('[' 91 / ']' 93, '{' 123 / '}' 125)
                        raise BadFile('brackets that do not match')
                    depth -= 1
                    if depth == 0:
                        end = True
                        break
            v.extend(buf[p0:i])
        raw = bytes(v)
        v = None
        try:
            json.loads(raw)  # (each value checked whole as it goes: one room's at a time, never the file's)
        except ValueError:
            raise BadFile('a broken value under %r' % k)
        yield k, raw
        c = nb()
        if c == 125:
            if nb() != -1:
                raise BadFile('more after the object')
            return
        if c != 44:
            raise BadFile('bad separator')
        c = nb()


def kinds_file(d='.'):
    """KFILE made from the schedules' file once, where an older version left the kinds only there. -> True if it is there."""
    try:
        os.stat(d + '/' + KFILE)
        return True
    except OSError:
        pass
    k = sched_kinds(d + '/' + SCHED)
    if k is None:
        return False
    kinds_keep(k, d)
    return True


def house(name=HFILE):
    """{hour: (seconds asking, seconds any call)} (to the minute)."""
    import dayblk
    return dict((h, (b[0] * 60, b[1] * 60)) for h, b in dayblk.read(name, HMAG, HSIZE).items())


async def migrate(d='.', pause=None):
    """The old files (before v1.3.59) to the new ones, once: streamed a day at a time, and checked the same way (the
    old file read again beside the new, block for block: never the history in memory); the old file goes only once
    every block checks out. Every 20 days it lets the rest of the Pico run (pause: v1.3.59 held it up long enough
    for the watchdog to restart it). Returns {old name: (records, old KB, new KB)}."""
    import dayblk
    if pause is None:
        async def pause():
            await asyncio.sleep(0)
    j = lambda n: d + '/' + n
    out = {}
    r = await _to_r2(d, pause)  # (first: the oldest room file below is joined to this one at its new size)
    if r:
        out[RFILE] = r
    try:
        n_old = os.stat(j(OLDH))[6]
    except OSError:
        n_old = None
    if n_old is not None:
        def want():
            for dd, rs in dayblk.runs(j(OLDH), HREC, lambda r: dayblk.day_of_hour(r[0])[0], lambda r: dayblk.day_of_hour(r[0])[1]):
                yield dd, dict((k, bytes([_m(r[1]), _m(r[2])])) for k, r in rs.items())
        tmp = j(HFILE) + '.mig'
        k = 0
        with open(tmp, 'wb') as g:
            g.write(HMAG)
            for dd, hrs in want():
                g.write(dayblk.pack(dd, hrs, HSIZE))
                k += 1
                if k % 20 == 0:
                    await pause()
        n, it = await _check(want(), dayblk.blocks(tmp, HMAG, HSIZE), lambda w: len(w[1]), pause)
        if n is None:
            os.remove(tmp)
            raise OSError('converting %s did not check out' % OLDH)
        _swap_in(tmp, j(HFILE), HMAG)
        os.remove(j(OLDH))
        out[OLDH] = (n, n_old // 1024, os.stat(j(HFILE))[6] // 1024)
    try:
        n_old = os.stat(j(OLDR))[6]
    except OSError:
        n_old = None
    if n_old is not None:
        tmp = j(RFILE) + '.mig'
        try:
            os.remove(tmp)
        except OSError:
            pass

        def rows():
            for dd, rs in dayblk.runs(j(OLDR), RREC, lambda r: r[0], lambda r: r[1]):
                yield dd, [(r[1], r[2] * 60, r[3] * 60, None if r[4] == NONE16 else r[4] / 100, None if r[5] == NONE16 else r[5] / 100) for r in rs.values()]
        k = 0
        with open(tmp, 'wb') as g:  # (written straight through: no tail check per block on the way)
            g.write(RMAG)
            for dd, rw in rows():
                g.write(room_block(dd, rw))
                k += 1
                if k % 20 == 0:
                    await pause()

        def want():
            for dd, rw in rows():
                yield [(dd, r[0], (r[1] + 30) // 60, (r[2] + 30) // 60, _q4(r[3]), _q4(r[4]), UNK16) for r in rw if 0 <= int(r[0]) < 65536]
        n, it = await _check(want(), _room_blocks(tmp), len, pause)
        if n is None:
            os.remove(tmp)
            raise OSError('converting %s did not check out' % OLDR)
        _swap_in(tmp, j(RFILE), RMAG)
        os.remove(j(OLDR))
        out[OLDR] = (n, n_old // 1024, os.stat(j(RFILE))[6] // 1024)
    return out


def q_below(day, d='.'):
    """{room: minutes below its target} for a day from its 15-minute file (tq_<day>.bin), or {} without one: each quarter
    hour the room was on and its temperature below its target, as parse() counts them."""
    try:
        f = open(d + '/tq_%d.bin' % day, 'rb')
    except OSError:
        return {}
    out = {}
    with f:
        h = f.read(10)
        if len(h) < 10 or h[:4] != QMAG:
            return {}
        body = f.read()
    i = 0
    while i + 3 <= len(body):
        rm, n = struct.unpack_from('<HB', body, i)
        i += 3
        temps = body[i:i + n]
        i += n
        if i >= len(body):
            break
        k = body[i]
        tg = [(body[i + 1 + 2 * x], body[i + 2 + 2 * x]) for x in range(k)]
        i += 1 + 2 * k
        if i >= len(body):
            break
        i += 1 + 2 * body[i]
        tgt, ti, m = 255, 0, 0
        for s in range(len(temps)):
            while ti < len(tg) and tg[ti][0] <= s:
                tgt = tg[ti][1]
                ti += 1
            if temps[s] != 255 and tgt != 255 and temps[s] < tgt:
                m += 15
        out[rm] = m
    return out


def _r1_blocks(name):
    # the room days as kept before v1.3.88 (HKR1): [(day, room, minutes asking, minutes LOW, temp code, target code)]
    k = struct.calcsize(RITEM1)
    try:
        f = open(name, 'rb')
    except OSError:
        return
    with f:
        if f.read(4) != RMAG1:
            return
        while True:
            h = f.read(3)
            if len(h) < 3:
                return
            day, n = struct.unpack('<HB', h)
            body = f.read(n * k)
            if len(body) < n * k:
                return
            yield [(day,) + struct.unpack_from(RITEM1, body, i * k) for i in range(n)]


async def _to_r2(d, pause):
    """The room days from before v1.3.88 (HKR1) to HKR2, once: each day's minutes below target from its 15-minute file
    where there is one (the last month), else unknown. Streamed block by block, then checked block by block against the
    old file before it goes. -> (rows, old KB, new KB) or None (nothing to do)."""
    j = lambda n: d + '/' + n
    try:
        with open(j(RFILE), 'rb') as f:
            if f.read(4) != RMAG1:
                return None
        n_old = os.stat(j(RFILE))[6]
    except OSError:
        return None
    tmp = j(RFILE) + '.mig'

    def want():
        for blk in _r1_blocks(j(RFILE)):
            qb = q_below(blk[0][0], d) if blk else {}
            yield [r + ((qb[r[1]] if r[1] in qb else UNK16),) for r in blk]
    k = 0
    with open(tmp, 'wb') as g:
        g.write(RMAG)
        for blk in want():
            b = bytearray(struct.pack('<HB', blk[0][0] if blk else 0, len(blk)))
            for r in blk:
                b.extend(struct.pack(RITEM, *r[1:]))
            g.write(b)
            k += 1
            if k % 20 == 0:
                await pause()
    n, it = await _check(want(), _room_blocks(tmp), len, pause)
    if n is None:
        os.remove(tmp)
        raise OSError('converting the room days did not check out')
    os.rename(tmp, j(RFILE))  # (the same file, converted: replaced whole, not joined as _swap_in joins a new file to an older one)
    return (n, n_old // 1024, os.stat(j(RFILE))[6] // 1024)


async def _check(want, got, count, pause):
    """Two block streams side by side: the number of records if they match exactly, else None."""
    n = k = 0
    for w in want:
        if next(got, None) != w:
            return None, got
        n += count(w)
        k += 1
        if k % 20 == 0:
            await pause()
    return (n, got) if next(got, None) is None else (None, got)


def _room_blocks(name):
    """Each room-day block raw: [(day, room, minutes asking, minutes LOW, temp code, target code)]."""
    k = struct.calcsize(RITEM)
    try:
        f = open(name, 'rb')
    except OSError:
        return
    with f:
        if f.read(4) != RMAG:
            return
        while True:
            h = f.read(3)
            if len(h) < 3:
                return
            day, n = struct.unpack('<HB', h)
            body = f.read(n * k)
            if len(body) < n * k:
                return
            yield [(day,) + struct.unpack_from(RITEM, body, i * k) for i in range(n)]


def _swap_in(tmp, new, mag):
    # (a new file already started: the converted part first, the new after it, so the new figures win. Only "no new
    # file yet" is let by: a copy failing part-way (the flash full) stops it all, the old file kept)
    try:
        os.stat(new)
    except OSError:
        os.rename(tmp, new)
        return
    with open(tmp, 'ab') as g, open(new, 'rb') as f:
        f.read(len(mag))
        while True:
            b = f.read(1024)
            if not b:
                break
            g.write(b)
    os.rename(tmp, new)


async def tidy_files(d='.'):
    """Once a day: the house's hours merged into one block a day (dayblk.compact)."""
    import dayblk
    return await dayblk.compact(d + '/' + HFILE, HMAG, HSIZE)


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
    """Each room's 15-minute days go after DAYS days (and the hourly files from before v1.3.61 go)."""
    for n in os.listdir(d):
        if n.startswith('td_') and n.endswith('.bin'):
            try:
                os.remove(d + '/' + n)
            except OSError:
                pass
        elif n.startswith('tq_') and n.endswith('.bin'):
            try:
                if int(n[3:-4]) < today - DAYS:
                    QGEN[0] += 1
                    os.remove(d + '/' + n)
            except (ValueError, OSError):
                pass


def runs_of(days):
    """Days as runs [[first, last], ...] in order: the days read kept small (a year of them is a few numbers, not
    hundreds: the state is written after every request, and a long list in it broke the Pico's memory up, v1.3.62)."""
    out = []
    for d in sorted(set(days)):
        if out and d == out[-1][1] + 1:
            out[-1][1] = d
        else:
            out.append([d, d])
    return out


def done_has(s, day):
    for a, b in s.get('done') or ():
        if a <= day <= b:
            return True
    return False


def done_add(s, day):
    r = s.get('done') or []
    for i, (a, b) in enumerate(r):
        if a <= day <= b:
            return
        if day == b + 1:
            r[i][1] = day
            if i + 1 < len(r) and r[i + 1][0] == day + 1:  # (joins the next run)
                r[i][1] = r[i + 1][1]
                r.pop(i + 1)
            break
        if day == a - 1:
            r[i][0] = day
            break
        if day < a:
            r.insert(i, [day, day])
            break
    else:
        r.append([day, day])
    s['done'] = r


def done_n(s):
    return sum(b - a + 1 for a, b in s.get('done') or ())


def load_state(d='.'):
    try:
        with open(d + '/' + SFILE) as f:
            s = json.load(f)
        if isinstance(s, dict):
            dn = s.get('done') or []
            if dn and not isinstance(dn[0], list):  # (before v1.3.62: each day on its own)
                s['done'] = runs_of(dn)
            return s
    except (OSError, ValueError):
        pass
    return {'home': None, 'names': {}, 'done': [], 'used': [0, 0], 'first': None}


SGEN = [0]  # goes up whenever the state on file changes (save_state, forget): what was worked out from it is kept
# until then (heat.tado_view: the dashboard asks every 10 s, and reading tado.json for each answer took 37 ms and
# enough memory to set a collection off, measured on the Pico 2026-12-06)


def save_state(s, d='.'):
    SGEN[0] += 1  # (first: a write cut short may have changed the file all the same)
    with open(d + '/' + SFILE + '.tmp', 'w') as f:
        json.dump(s, f)
    os.rename(d + '/' + SFILE + '.tmp', d + '/' + SFILE)
    SGEN[0] += 1


def forget(d='.'):
    SGEN[0] += 1
    QGEN[0] += 1
    for n in os.listdir(d):
        if n in (HFILE, RFILE, SFILE, OLDH, OLDR, SCHED, OFILE, KFILE) or (n.startswith('td_') or n.startswith('tq_')) and n.endswith('.bin'):
            try:
                os.remove(d + '/' + n)
            except OSError:
                pass


def budget(s):
    """Requests a day this Pico may make: BUDGET on tado's free allowance (100), a quarter of a bigger one (tado
    says which in its replies: RateLimit-Policy q=...), never past what tado says is left."""
    q = (s.get('quota') or [None])[0]
    return BUDGET if not q or q <= 100 else min(3000, q // 4)


def plan(s, today, room_n):
    """The days to fetch now, newest first: yesterday, then earlier days back to BACK days before the first one
    (a year with a bigger allowance), as many as today's budget leaves room for (each costs a request per room; one
    more for the room list)."""
    left = budget(s) - (s['used'][1] if s['used'][0] == today else 0) - 1 - min(24, budget(s) // 4)  # (some kept for the day's 'now' readings)
    per = max(1, room_n)
    first = s.get('first') or today - 1
    back = 365 if budget(s) >= 1000 else BACK
    out = []
    for day in range(today - 1, first - back - 1, -1):  # (rooms with no report that far back cost nothing: see core)
        if not done_has(s, day):
            if left < per:
                break
            out.append(day)
            left -= per
    return out


def spend(s, today, n=1):
    if s['used'][0] != today:
        s['used'] = [today, 0]
    if s['used'][1] + n > budget(s):
        raise Limit('today\'s allowance of tado requests is used up: it carries on tonight, from 2 am')
    q = s.get('quota') or []
    if len(q) > 2 and q[1] is not None and q[1] <= 3 and (q[2] // 86400 - 10957) == today:  # (tado says next to none left today:
        raise Limit('tado says today\'s requests are all but used up: it carries on tonight, from 2 am')  # other apps on the account too)
    s['used'][1] += n


def quota(head):
    """tado's RateLimit headers -> QUOTA [allowance, left today] (each reply says them)."""
    for ln in head.split(b'\r\n'):
        l = ln.lower()
        if l.startswith(b'ratelimit-policy:') and b'q=' in l:
            try:
                QUOTA[0] = int(l.split(b'q=')[1].split(b';')[0])
            except ValueError:
                pass
        elif l.startswith(b'ratelimit:') and b'r=' in l:
            try:
                QUOTA[1] = int(l.split(b'r=')[1].split(b';')[0])
            except ValueError:
                pass


# ---------- talking to tado ----------
CA = 'ca_tado.pem'  # (tado's servers: Amazon Root CA 1 and 3 only: less to parse, smaller blocks of memory needed)
# and, since v1.3.180, Amazon ECDSA 256 M01: the intermediate login.tado.com's certificate is signed by. mbedtls stops at
# the first certificate it trusts, so with M01 trusted the login's chain costs one ECDSA check instead of two: measured
# on the Pico (a fresh context each time, the two lists taken in turn, same chain), its handshake 5.08 -> 3.93 s, held
# up the whole time (the login is renewed for every read of the rooms, so every 15 minutes). +1.6 KB in the kept
# context (all four of Amazon's ECDSA M01-M04 would be +6.5 KB). A login certificate from another intermediate still
# checks out against Root CA 3, as before, only not faster. What it changes (Codex, reproduced with mbedtls 3.6.6): a
# leaf signed by M01 is taken without the server's copy of M01 being checked against the root (no certificate can be
# made without M01's own key; revocation was never checked here: no CRLs). M01 runs out 2030-08-23: take it out by then
# (an expired trusted M01 is picked before a renewed one the server sends, and fails).


def _make_ctx():
    import ssl
    with open(CA, 'rb') as f:
        ca = f.read()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.verify_mode = ssl.CERT_REQUIRED
    try:
        ctx.load_verify_locations(cadata=ca)
    except Exception:  # (CPython wants text)
        ctx.load_verify_locations(cadata=ca.decode())
    return ctx


def tls_ctx():
    """tado's TLS context (its two roots), made once and kept (tlsres.ctx)."""
    import tlsres
    return tlsres.ctx(CA, _make_ctx)


def _tls(s, host):
    """The secure connection, checked against tado's roots. Out of memory (the Pico's heap broken up): collected and
    tried again, up to 3 times - safe, as nothing has been sent yet, so no request is made (or counted) twice."""
    import gc, tlsres
    ctx = tls_ctx()
    for k in range(3):
        try:
            return tlsres.wrap(ctx, s, host)  # (the memory held for TLS used if it runs short)
        except (OSError, MemoryError) as ex:
            if k == 2 or not (isinstance(ex, MemoryError) or (ex.args and ex.args[0] == 12)):
                raise
            gc.collect()


def req(host, method, path, body=None, token=None, deadline=25, cap=90000, ctype='application/x-www-form-urlencoded'):
    """One HTTPS request, checked against tado's roots (ca_tado.pem). -> (status, body bytes)"""
    import socket, weather
    t0 = time.time()
    ai = socket.getaddrinfo(host, 443, 0, socket.SOCK_STREAM)[0]
    s = socket.socket(ai[0], socket.SOCK_STREAM, ai[2])
    s.settimeout(15)
    try:
        s.connect(ai[-1])
        raw, s = s, _tls(s, host)
        b = body.encode() if isinstance(body, str) else (body or b'')
        h = '%s %s HTTP/1.0\r\nHost: %s\r\nUser-Agent: hawki-pico\r\nConnection: close\r\n' % (method, path, host)
        if token:
            h += 'Authorization: Bearer %s\r\n' % token
        if method == 'POST':
            h += 'Content-Type: %s\r\nContent-Length: %d\r\n' % (ctype, len(b))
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
    quota(head)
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


# ---------- reading a day report as it arrives, keeping only what's used ----------
# A day report is 24 KB of JSON: decoded whole, it's thousands of small objects (weather, a second copy of the
# settings, every temperature in Fahrenheit too) that leave the Pico's memory full of holes, and after ten rooms
# there's no block left big enough for the next secure connection. This reads it straight from the connection and
# builds only the parts parse() uses; the rest is skipped as it goes by, nothing made of it.
KEEP = (('interval',), ('hoursInDay',), ('callForHeat', 'dataIntervals'), ('settings', 'dataIntervals'),
        ('measuredData', 'insideTemperature', 'dataPoints'))


RKEEP = (('id',), ('name',), ('sensorDataPoints', 'insideTemperature', 'value'), ('sensorDataPoints', 'humidity', 'percentage'),
         ('setting', 'power'), ('setting', 'temperature', 'value'), ('heatingPower', 'percentage'))  # (hops /rooms: what
# now_parse and the room names use, of a 9 KB reply for 18 rooms read every 15 minutes: never joined whole nor decoded)


DKEEP = (('rooms', 'roomId'), ('rooms', 'devices', 'type'))  # (hops /roomsAndDevices: each room's devices' types only)
KINDS = {'RU04': 'wall', 'SU04': 'sensor'}  # (tado X: RU04 a wall thermostat, SU04 a free-standing sensor; VA04 a radiator valve)


def kinds_parse(j):
    """hops /roomsAndDevices -> {room: 'wall' | 'sensor' | 'valves'}: what the room is run by (a wall thermostat before a
    free-standing sensor before its radiator valves). A wall thermostat asks the boiler straight away where radiator valves
    mostly only open first (measured on a house: 45% of calls asked the boiler against 12%)."""
    out = {}
    for r in (j or {}).get('rooms') or ():
        try:
            ts = [d.get('type') for d in r.get('devices') or ()]
            k = 'wall' if 'RU04' in ts else 'sensor' if 'SU04' in ts else 'valves' if 'VA04' in ts else None
            if k:  # (no devices, or none of these: not said rather than guessed)
                out[str(r['roomId'])] = k
        except (KeyError, TypeError, AttributeError):
            continue
    return out


def keep_for(path):
    """What to keep of a reply, by its path: a day report's KEEP, the hops room list's RKEEP, else None (all of it)."""
    p = path.split('?')[0]
    q = p.split('/')
    if p.endswith('/dayReport'):
        return KEEP
    if len(q) == 4 and q[1] == 'homes' and q[2].isdigit() and q[3] == 'roomsAndDevices':
        return DKEEP
    return RKEEP if len(q) == 4 and q[1] == 'homes' and q[2].isdigit() and q[3] == 'rooms' else None


def load_report(rd, first=b'', keep=KEEP):
    """A reply from a read function (rd(n) -> bytes, b'' at the end), only the parts `keep` names (a day report's
    KEEP: what parse() uses), never a temperature in Fahrenheit (jsonstream.py)."""
    import jsonstream
    return jsonstream.load(rd, first, keep, ('fahrenheit',), False, None, TIMES if keep is KEEP else None)


def raw(host, path, token):
    """GET one of tado's answers as its bytes, undecoded (the room list: read a room at a time after, rooms_read).
    Checked as api() checks."""
    st, b = req(host, 'GET', path, token=token)
    return check(st, b if st == 200 else None, path)


def json_items(b):
    """Where each element of the JSON array `b` holds starts and ends: yields (start, end), found as it goes (the caller
    can let the rest of the Pico run between elements). Strings are stepped over whole (a bracket or comma inside one is
    text). ValueError if b isn't an array or stops early."""
    n = len(b)
    i = 0
    while i < n and b[i] in (32, 9, 10, 13):
        i += 1
    if i >= n or b[i] != 91:
        raise ValueError('not a list')
    i += 1
    depth, start, end, more = 0, None, None, False  # (end: after the element's last character; more: a comma just passed)
    while i < n:
        c = b[i]
        if depth == 0:
            if c in (32, 9, 10, 13):
                if start is not None and end is None:
                    end = i  # (a value's end: the space after it isn't part of it)
                i += 1
                continue
            if c < 32:
                raise ValueError('bad JSON')  # (a control character between values)
            if end is not None and c != 44 and c != 93:
                raise ValueError('bad JSON')  # (a second value after one, with only space between)
        if c == 34:  # a string: on to its closing quote (one after an odd number of backslashes isn't it)
            if depth == 0 and start is None:
                start = i
            j = i + 1
            while True:
                j = b.find(b'"', j)
                if j < 0:
                    raise ValueError('the reply ended early')
                k = j - 1
                while b[k] == 92:
                    k -= 1
                if (j - 1 - k) % 2 == 0:
                    break
                j += 1
            i = j + 1
            continue
        if c == 123 or c == 91:
            if depth == 0 and start is None:
                start = i
            depth += 1
        elif c == 125 or c == 93:
            if depth == 0:
                if c != 93 or (start is None and more):  # (a } closing the list, or a comma with nothing after it)
                    raise ValueError('bad JSON')
                if start is not None:
                    yield start, i if end is None else end
                i += 1
                while i < n:  # (after the list: nothing but white space)
                    if b[i] not in (32, 9, 10, 13):
                        raise ValueError('bad JSON: more after the list')
                    i += 1
                return
            depth -= 1
        elif c == 44 and depth == 0:
            if start is None:
                raise ValueError('bad JSON')
            yield start, i if end is None else end
            start, end, more = None, None, True
        elif depth == 0 and start is None:
            start = i
        i += 1
    raise ValueError('the reply ended early')


async def rooms_read(b, keep=None, pause=None):
    """The hops room list from its bytes, a room at a time, the rest of the Pico let run between rooms (pause):
    the same list load_report() gives of the whole reply. Read in one go it held everything up for 2.7 s (measured on the
    Pico, v1.3.109; 3.7 s before), every 15 minutes on a bigger allowance: now ~150 ms at a time."""
    import jsonstream
    if pause is None:
        async def pause():
            await asyncio.sleep(0)
    keep = RKEEP if keep is None else keep
    out = []
    mv = memoryview(b)
    for a, e in json_items(b):
        out.append(jsonstream.load(lambda n: b'', bytes(mv[a:e]), keep, ('fahrenheit',), True))
        await pause()
    return out


def _drain(rd, t0, deadline):
    # read to the end, so tado closes the connection first: whoever closes first holds the connection's slot for a
    # minute or so afterwards (TCP's time-wait), and the Pico has only a few: ten reports in a row closed by the Pico
    # used them all up and the next connection failed "out of memory" (OSError 12)
    while time.time() - t0 < deadline:
        if not rd(512):
            return


def get_json(host, path, token, deadline=60):
    """GET a day report (or the hops room list: keep_for), read straight from the connection keeping only what parse() uses: never held whole (24 KB),
    nor decoded into the thousands of small objects that left a Pico's memory full of holes. -> (status, report or None)"""
    import socket
    ai = socket.getaddrinfo(host, 443, 0, socket.SOCK_STREAM)[0]
    s = socket.socket(ai[0], socket.SOCK_STREAM, ai[2])
    s.settimeout(15)
    try:
        s.connect(ai[-1])
        s = _tls(s, host)
        (s.write if hasattr(s, 'write') else s.sendall)(('GET %s HTTP/1.0\r\nHost: %s\r\nUser-Agent: hawki-pico\r\n'
                                                         'Authorization: Bearer %s\r\nConnection: close\r\n\r\n' % (path, host, token)).encode())
        rd = s.read if hasattr(s, 'read') else s.recv
        t0 = time.time()
        head, whole = __import__('tlsres').read_head(rd, 4000, lambda: time.time() - t0 <= deadline)  # (a byte at a
        if not whole:                                                 # time: not a byte of the body read here)
            raise OSError('no reply from ' + host)
        try:
            st = int(head.split(b' ', 2)[1])
        except (IndexError, ValueError):
            raise OSError('no reply from ' + host)
        quota(head)
        if st != 200:
            _drain(rd, t0, deadline)
            return st, None
        def rd2(n):  # (the whole transfer within the deadline: a server trickling bytes can't hold the Pico)
            if time.time() - t0 > deadline:
                raise OSError(host + ' took too long')
            return rd(n)
        out = load_report(rd2, b'', keep_for(path) or KEEP)  # (only what's used: see load_report)
        _drain(rd2, t0, deadline)
        return st, out
    finally:
        s.close()


class _Chunked:
    # a reply body framed in chunks (HTTP/1.1 Transfer-Encoding: chunked), read as one stream: b'' at its end
    def __init__(self, rd, t0, deadline, host):
        self.rd, self.left, self.done, self.t0, self.dl, self.host = rd, 0, False, t0, deadline, host

    def _r(self, n):
        if time.time() - self.t0 > self.dl:
            raise OSError(self.host + ' took too long')
        b = self.rd(n)
        if not b:
            raise OSError(self.host + ' closed the connection part-way')
        return b

    def _line(self):
        b = b''
        while not b.endswith(b'\r\n'):
            b += self._r(1)
            if len(b) > 200:
                raise OSError('bad reply from ' + self.host)
        return b[:-2]

    def read(self, n):
        if self.done:
            return b''
        if self.left == 0:
            self.left = int(self._line().split(b';')[0], 16)
            if self.left == 0:
                while self._line():  # (trailers, then the blank line)
                    pass
                self.done = True
                return b''
        b = self._r(min(n, self.left))
        self.left -= len(b)
        if self.left == 0:
            self._r(2)  # (the chunk's own end of line)
        return b


class _Sized:
    def __init__(self, rd, n, t0, deadline, host, to_end=False):
        self.rd, self.left, self.t0, self.dl, self.host, self.end = rd, n, t0, deadline, host, to_end

    def read(self, n):
        if self.left <= 0:
            return b''
        if time.time() - self.t0 > self.dl:
            raise OSError(self.host + ' took too long')
        b = self.rd(min(n, self.left))
        if not b:
            if self.end:  # (a body without a length: its end)
                self.left = 0
                return b''
            raise OSError(self.host + ' closed the connection part-way')
        self.left -= len(b)
        return b


class Session:
    """One secure connection kept open for many requests (HTTP/1.1 keep-alive): a night's day reports over a single
    handshake. Each handshake needs about 16 KB of memory in one piece, which a Pico that has been running a while may
    not have: a new one per report failed after a few (v1.3.61). Reopened by itself if tado closed it meanwhile."""
    def __init__(self, host):
        self.host, self.s, self.extra = host, None, 0  # (extra: requests sent again, for the caller to count)
        self.ready = None  # (a reply fetched ahead by pre(): (path, token, status, the report or decoded JSON, or None))

    def close(self):
        if self.s:
            try:
                self.s.close()
            except Exception:
                pass
            __import__('tlsres').closed(self)
        self.s = None
        if self.ready:  # (a reply fetched ahead and never used: gone with the connection, but tado counted it)
            self.ready = None
            self.extra += 1

    def _open(self):
        import socket
        ai = socket.getaddrinfo(self.host, 443, 0, socket.SOCK_STREAM)[0]
        s = socket.socket(ai[0], socket.SOCK_STREAM, ai[2])
        s.settimeout(15)
        try:
            s.connect(ai[-1])
            self.s = _tls(s, self.host)
            self.s.brief = True  # (kept open across the night's other work: the collect rule off for its handshake only)
        except Exception:
            s.close()
            raise
        __import__('tlsres').opened(self)  # (open: the block held for TLS stays let go till it's closed)

    def _send(self, path, token):
        s = self.s
        (s.write if hasattr(s, 'write') else s.sendall)(('GET %s HTTP/1.1\r\nHost: %s\r\nUser-Agent: hawki-pico\r\n'
            'Authorization: Bearer %s\r\nConnection: keep-alive\r\n\r\n' % (path, self.host, token)).encode())
        return s.read if hasattr(s, 'read') else s.recv

    def _frame(self, head, rd, t0, deadline):
        """A reply's headers -> (status, the headers in lower case, its body as one stream: .read(n), b'' at its end)."""
        try:
            st = int(head.split(b' ', 2)[1])
        except (IndexError, ValueError):
            self.close()
            raise OSError('no reply from ' + self.host)
        quota(head)
        hl = head.lower()
        if b'transfer-encoding: chunked' in hl:
            return st, hl, _Chunked(rd, t0, deadline, self.host)
        n = None
        for ln in hl.split(b'\r\n'):
            if ln.startswith(b'content-length:'):
                n = int(ln.split(b':')[1])
        if n is None:  # (no length: the body runs to the connection's end, and the connection goes with it)
            hl += b'\r\nconnection: close'
            n = 1 << 30
        return st, hl, _Sized(rd, n, t0, deadline, self.host, n == 1 << 30)

    async def pre(self, path, token, deadline=60):
        """The same request as get(path, token), made ahead with the other tasks running meanwhile: sent, waited for
        without blocking (_readable), its body read and decoded a piece (512 bytes) at a time with the pages given
        their turn between pieces (jsonstream.steps: v1.3.133; v1.3.132 kept the pieces and get() decoded them in one
        go, 0.7 s with nobody answered and 22 KB held meanwhile), and left in self.ready for that get() to hand over. Measured on the Pico (2026-12-06): get()
        alone held everything up for 1.6 s a day report (waiting for tado, reading, working out, all in one), and with
        the rest of a report's work the night read blocked 3.3 s of every 4.3. Anything going wrong here is not an
        error: the connection is dropped and get() does it all the plain way (asked twice: counted in extra)."""
        import asyncio
        self.ready = None
        sent = False
        try:
            for k in (0, 1):
                if self.s is None:
                    self._open()
                sent = True  # (from here on tado may have had it, and counted it)
                rd = self._send(path, token)
                t0 = time.time()
                s0 = self.s
                await _readable(s0, t0, deadline, lambda: self.s is s0)
                if self.s is not s0:  # (shut meanwhile to make room for another connection: tlsres._room)
                    raise OSError('closed')
                head, whole = __import__('tlsres').read_head(rd, 4000, lambda: time.time() - t0 <= deadline)
                if whole:
                    break
                if head or k:
                    raise OSError('no reply from ' + self.host)
                self.close()  # (tado closed it while it was idle: opened again, asked again)
                self.extra += 1
            st, hl, body = self._frame(head, rd, t0, deadline)
            head = out = None
            if st == 200 and keep_for(path):
                import jsonstream
                for out in jsonstream.steps(body.read, b'', keep_for(path), ('fahrenheit',), False, None, TIMES if keep_for(path) is KEEP else None):  # (as load_report)
                    if out is None:
                        await asyncio.sleep(0)
                out = out[0]
            elif st == 200:
                out = []
                while True:
                    c = body.read(512)
                    if not c:
                        break
                    out.append(c)
                    await asyncio.sleep(0)
                out = json.loads(b''.join(out))
            while body.read(512):  # (the rest of this reply: the next one starts straight after)
                pass
            if b'connection: close' in hl:
                self.close()
            self.ready = (path, token, st, out)  # (after: close() drops a reply kept from before it)
        except BaseException as ex:  # (the task cancelled part-way too: never a half-read reply left on the connection)
            out = None
            self.close()
            if sent:
                self.extra += 1
            if not isinstance(ex, Exception):
                raise

    def get(self, path, token, deadline=60):
        """GET a day report (or any JSON answer): (status, report or decoded JSON, or None)."""
        r, self.ready = self.ready, None
        if r:
            if r[0] == path and r[1] == token:  # (fetched ahead by pre(), and decoded there)
                return r[2], r[3]
            self.extra += 1  # (fetched ahead, then something else asked for: tado counted it all the same)
            r = None
        for k in (0, 1):
            if self.s is None:
                self._open()
            try:
                rd = self._send(path, token)
                t0 = time.time()
                head, whole = __import__('tlsres').read_head(rd, 4000, lambda: time.time() - t0 <= deadline)
                if not whole:
                    if not head and k == 0:
                        raise EOFError()  # (tado closed it while it was idle: opened again, asked again)
                    raise OSError('no reply from ' + self.host)
                break
            except EOFError:
                self.close()
                self.extra += 1
                continue
            except Exception:
                self.close()
                raise
        st, hl, body = self._frame(head, rd, t0, deadline)
        try:
            out = None
            if st == 200:
                if keep_for(path):
                    out = load_report(body.read, b'', keep_for(path))
                else:  # (read as it comes, never joined: a schedule's 5 KB in one piece was refused at night, v1.3.162)
                    out = __import__('jsonstream').load(body.read, b'', None, (), True)
            while body.read(512):  # (the rest of this reply: the next one starts straight after)
                pass
        except Exception:
            self.close()
            raise
        if b'connection: close' in hl:
            self.close()
        return st, out


async def _readable(s, t0, deadline, alive=None):
    """Wait until the reply on s has begun to arrive (or `deadline` seconds have gone), the other tasks running
    meanwhile: the plain socket under the secure one asked every 20 ms whether there is anything to read. Where that
    can't be asked (tests' stand-ins), nothing is waited for: the read that follows waits the old way."""
    try:
        import asyncio, select
        p = select.poll()
        p.register(s.raw, select.POLLIN)
    except Exception:
        return
    while (alive is None or alive()) and not p.poll(0) and time.time() - t0 <= deadline:
        await asyncio.sleep(0.02)


def check(st, b, path):
    """A reply's status as callers want it: Limit (too many), Expired (login refused), NoReport (no day report for
    that room), OSError (anything else not 200); else the answer."""
    if st == 429:
        raise Limit('tado says too many requests today: it carries on tonight, from 2 am')
    if st == 401:
        raise Expired('tado refused the login')
    if '/dayReport' in path and st in (400, 403, 404, 410, 422):
        raise NoReport('no report (%d)' % st)
    if st != 200:
        raise OSError('tado said %d' % st)
    return b


def sget(sess, path, token):
    """GET over a kept-open Session, checked as api() checks."""
    st, b = sess.get(path, token)
    return check(st, b, path)


def api(host, path, token):
    """GET one of tado's API answers (JSON). Limit when tado says too many; Expired on 401 (the caller renews)."""
    if keep_for(path):  # (a day report, the room list: read as they arrive, only what's used)
        st, b = get_json(host, path, token)
    else:  # (the small answers: the home, the zones, a schedule)
        st, b = req(host, 'GET', path, token=token)
        b = json.loads(b) if st == 200 else None
    return check(st, b, path)
