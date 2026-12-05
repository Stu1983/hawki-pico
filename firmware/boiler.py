"""Boiler run time from Home Assistant: how long the burner fired each hour (runs on CPython and MicroPython).

Any power sensor Home Assistant has on the boiler's supply will do (an Emporia Vue clamp, a Shelly on the fused spur,
a smart plug...), or an on/off sensor for the flame. A boiler draws a few watts idle, more with only the pump
running, most with the burner firing (typically a few, about 70 and about 280 W); those levels are learned from the readings
(levels()), so nobody types in a threshold. The page compares the hours with the oil the tank says went, and learns
the burner's litres per firing hour.

Kept in two files, both read by the page (detail wins where an hour is in both):
  boil.bin   <IHHBB> hour (unix time // 3600), firing seconds, pump-only seconds, burner starts, % of the hour covered:
             worked out from every reading (Home Assistant keeps those for 10 days), one record an hour
  boilh.bin  <IH> hour, firing seconds: estimated from the hour's average power (Home Assistant keeps those for
             good), for the hours before the detail starts. Can hold an hour twice: the last one wins.
boil.json: what has been learned and done (levels, the readings' spread, the next hour to read, ...).

Home Assistant is spoken to over plain HTTP on the local network with a long-lived access token: the REST API for
the readings and the sensor list, its websocket API for the hourly averages (the REST API has none).
"""
import json, time, os
try:
    import asyncio
except ImportError:  # (old MicroPython)
    import uasyncio as asyncio

FILE = 'boil2.bin'   # day blocks (dayblk.py): each hour <BBBB> firing s/15, pump-only s/15, burner starts, % covered
HFILE = 'boilh2.bin' # day blocks: each hour <B> firing s/15, estimated from the hour's average power
MAG, EMAG = b'HKB1', b'HKE1'
SIZE, HSIZE = 4, 1
OLD, OLDH = 'boil.bin', 'boilh.bin'  # (before v1.3.59: a full record an hour, <IHHBB> and <IH>: converted once, then gone)
REC, HREC = '<IHHBB', '<IH'
SFILE = 'boil.json'
BIN = 5            # W per step of the readings' spread
TOP = 1200         # spread steps (6 kW); anything above goes in the last
KEEP_DAYS = 10     # how far back Home Assistant keeps every reading (its recorder's default)
CHUNK = 2 * 3600   # seconds of readings asked for at a time (halved again and again if too big for the Pico)
CAP = 32000        # bytes: the most one reply may be (more: asked for in halves)
NUM = ('W', 'kW')


# ---------- times ----------
def _days(y, m, d):
    # days since 1970-01-01 for a calendar date
    y2 = y - (m <= 2)
    era = y2 // 400
    yoe = y2 - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    return era * 146097 + yoe * 365 + yoe // 4 - yoe // 100 + doy - 719468


def iso_t(s):
    """'2026-11-24T05:45:27.028759+00:00' (or ...Z, or no fraction) -> unix seconds, a whole number. Never a float:
    the Pico's floats are 32-bit, which can't hold today's time to better than 128 seconds."""
    t = _days(int(s[0:4]), int(s[5:7]), int(s[8:10])) * 86400 + int(s[11:13]) * 3600 + int(s[14:16]) * 60 + int(s[17:19])
    i = 19
    if i < len(s) and s[i] == '.':
        j = i + 1
        while j < len(s) and '0' <= s[j] <= '9':
            j += 1
        if j > i + 1 and s[i + 1] >= '5':
            t += 1  # (to the nearest second)
        i = j
    if i < len(s) and s[i] in '+-':
        off = int(s[i + 1:i + 3]) * 3600 + int(s[i + 4:i + 6]) * 60
        t -= off if s[i] == '+' else -off
    return t


def t_iso(t):
    y, mo, d, h, mi, s = time.gmtime(int(t))[:6]
    return '%04d-%02d-%02dT%02d:%02d:%02dZ' % (y, mo, d, h, mi, s)


# ---------- what the readings say ----------
def value(state, kind, scale=1):
    """A reading as a number: watts (kind 'w', scale 1000 for kW), or 1/0 for an on/off sensor; None when it isn't one."""
    if kind == 'on':
        return 1.0 if state == 'on' else 0.0 if state == 'off' else None
    try:
        v = float(state) * scale
    except (TypeError, ValueError):
        return None
    return v if v == v and -1e6 < v < 1e6 else None  # (nan, inf)


def spread_add(sp, samples, t0, t1):
    """Add the time spent at each level to the spread {step: seconds} (samples: [(t, watts or None)] by time; each
    reading holds until the next; only the part within t0..t1 counts)."""
    for k in range(len(samples)):
        t, v = samples[k]
        e = samples[k + 1][0] if k + 1 < len(samples) else t1
        a, b = max(t, t0), min(e, t1)
        if v is None or b <= a:
            continue
        s = str(min(TOP, max(0, int(v // BIN))))
        sp[s] = sp.get(s, 0) + (b - a)
    return sp


def levels(sp):
    """[idle, base, fire] W from the spread, or None until there's enough to tell (6 h of readings, 20 minutes of
    firing). base is the level firing is counted from: the pump-only level when there is one (it runs with the
    burner and after it), else idle."""
    pts = sorted((int(k) * BIN + BIN / 2, s) for k, s in sp.items() if s > 0)
    tot = sum(s for _, s in pts)
    if tot < 6 * 3600 or len(pts) < 2:
        return None

    def pct(p):
        acc = 0
        for v, s in pts:
            acc += s
            if acc >= p * tot:
                return v
        return pts[-1][0]
    c = [pts[0][0], 0, pct(0.998)]
    # the middle group starts from the readings between idle and firing (a pump level, or the blur between levels)
    gap = c[2] - c[0]
    mid = [(v, s) for v, s in pts if c[0] + 0.1 * gap < v < c[2] - 0.1 * gap]
    ms, acc, c[1] = sum(s for _, s in mid) / 2, 0, (c[0] + c[2]) / 2
    for v, s in mid:
        acc += s
        if acc >= ms:
            c[1] = v
            break
    for _ in range(40):  # three groups of levels, by the time spent at each (weighted k-means)
        sw, sv = [0.0] * 3, [0.0] * 3
        for v, s in pts:
            j = min(range(3), key=lambda i: abs(v - c[i]))
            sw[j] += s
            sv[j] += s * v
        n = [sv[i] / sw[i] if sw[i] else c[i] for i in range(3)]
        if n == c:
            break
        c = n
    sw = [0.0] * 3
    grp = [{}, {}, {}]
    for v, s in pts:
        j = min(range(3), key=lambda i: abs(v - c[i]))
        sw[j] += s
        grp[j][v] = s
    # each level is where its group's readings pile up (its plateau), not their average: a minute's average that
    # caught the burner starting or stopping lies between two levels and would drag the average towards the other
    for j in range(3):
        g = grp[j]
        if g:
            c[j] = max(g, key=lambda v: g.get(v - BIN, 0) + 2 * g[v] + g.get(v + BIN, 0))
    idle, mid, fire = c
    if fire - idle < 15 or sw[2] < 1200:
        return None
    if fire - mid < 0.3 * (fire - idle):  # the top two are one level, split by the readings' blur: two levels
        fire = (mid * sw[1] + fire * sw[2]) / (sw[1] + sw[2])
        base = idle
    elif mid - idle < 0.15 * (fire - idle) or sw[1] < 1200:
        base = idle  # (no separate pump level)
    else:
        base = mid
    return [round(idle, 1), round(base, 1), round(fire, 1)]


def frac(v, lv):
    """(firing, pump only) shares of the time a reading stands for. A minute's average between two levels is a
    share of each (a burner that fired for half of it: half)."""
    idle, base, fire = lv
    h = min(BIN / 2, (fire - base) / 10)  # (a level is known to its step of the spread: a reading anywhere in that step is at that level)
    f = min(1.0, max(0.0, (v - base - h) / (fire - base - 2 * h)))
    p = 0.0 if base - idle < 10 else max(0.0, min(1.0, max(0.0, (v - idle - h) / (base - idle - 2 * h))) - f)
    return f, p


PAD = 3600   # seconds of readings either side of a piece, for the pump's line (fire_shares; the longest burns measured: 38 min)


def grid(samples, t0, t1):
    """The readings as a value a minute from t0 to t1, each holding until the next (Home Assistant keeps a reading only
    when it changes: a median 92 s apart and hours apart at night on one house, so a reading's neighbours could be
    minutes away; learnt from the raw readings the burner's power came out 201 W, from a value a minute 172, against
    170-178 measured to the second). None before the first reading, or where one was None."""
    out = []
    k = -1
    t = t0 - t0 % 60
    while t < t1:
        while k + 1 < len(samples) and samples[k + 1][0] <= t:
            k += 1
        out.append((t, samples[k][1] if k >= 0 else None))
        t += 60
    return out


def pump_max(lv):
    """The highest a reading may be and still be the pump alone: halfway from the pump's level to firing's."""
    return lv[1] + 0.5 * (lv[2] - lv[1]) if lv[1] > lv[0] else lv[0] + 0.5 * (lv[2] - lv[0])


def _distinct(v):
    # each value's neighbours as readings: on the minute grid a reading stands for about a minute and a half (Home
    # Assistant has one from Emporia every ~92 s), so it often comes twice, and its neighbour must be another reading
    # (measured: a part-firing minute next to its own copy passed as the pump alone, the pump's line rose to it and
    # every firing minute read two-thirds: -55% one evening). A run of up to four equal minutes is one reading (held
    # once a poll is missed: 185 s seen); a longer run is a steady level (a sensor reporting no change for longer),
    # each of its minutes its own neighbour.
    n = len(v)
    pd, nd = [None] * n, [None] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and v[j + 1] == v[i]:
            j += 1
        before = v[i - 1] if i > 0 else None
        after = v[j + 1] if j + 1 < n else None
        for k in range(i, j + 1):
            if j - i + 1 <= 4:
                pd[k], nd[k] = before, after
            else:
                pd[k] = before if k == i else v[k - 1]
                nd[k] = after if k == j else v[k + 1]
        i = j + 1
    return pd, nd


PUMP_NEAR, PUMP_OVER, PUMP_BUCKET = 1800, 30, 600


def _pump_levels(samples, po):
    # the pump's own level near each reading: the middle of the pump-alone readings within PUMP_NEAR seconds, worked
    # out once for each PUMP_BUCKET of time (the Pico: a middle for every minute would be a sort a minute) -> [level or None]
    n = len(samples)
    if not n:
        return []
    pts = [(samples[i][0], samples[i][1]) for i in range(n) if po[i]]
    lev = {}
    a = 0
    out = [None] * n
    for i in range(n):
        b = samples[i][0] // PUMP_BUCKET
        if b not in lev:
            c = b * PUMP_BUCKET + PUMP_BUCKET // 2
            while a < len(pts) and pts[a][0] < c - PUMP_NEAR:
                a += 1
            near = []
            j = a
            while j < len(pts) and pts[j][0] <= c + PUMP_NEAR:
                near.append(pts[j][1])
                j += 1
            near.sort()
            lev[b] = near[len(near) // 2] if near else None
            for k in [k for k in lev if k < b - 1]:
                del lev[k]  # (only the current bucket is needed again)
        out[i] = lev[b]
    return out


def _steady(v, on, pmax, near=15):
    # readings in a steady stretch at most pmax: three or more readings in a row (a run of equal minutes, up to four,
    # being one reading), or five minutes or more of them, each within `near` W of the last. The pump changing speed
    # holds a level like that (25 W to 90 W for ten minutes); a part-firing reading of a short burn stands alone
    n = len(v)
    out = [False] * n
    gs = []  # (first, last, value) of each reading on the grid
    i = 0
    while i < n:
        j = i
        while j + 1 < n and v[j + 1] == v[i]:
            j += 1
        gs.append((i, j, v[i]))
        i = j + 1
    k = 0
    while k < len(gs):
        a, b, x = gs[k]
        if x is None or not on[a] or x > pmax:
            k += 1
            continue
        m = k
        while m + 1 < len(gs) and gs[m + 1][2] is not None and on[gs[m + 1][0]] and gs[m + 1][2] <= pmax and abs(gs[m + 1][2] - gs[m][2]) <= near:
            m += 1
        if m - k + 1 >= 3 or gs[m][1] - gs[k][0] + 1 >= 5:  # (three readings, or five minutes or more: a part-firing reading, even held, is at most four)
            for q in range(gs[k][0], gs[m][1] + 1):
                out[q] = True
        k = m + 1
    return out


def _pump_line(samples, lv, pmax):
    # for each reading, the pump's own level under it: the straight line between the nearest readings either side
    # that are the pump alone, up to PAD seconds away; None for the pump-alone readings themselves and readings with
    # the heating off. Pump alone: at most PUMP_OVER W over the pump's own level near it (and so are its neighbours: a
    # minute a burn started or ended in is neither), that level the middle of the readings at most pump_max near it;
    # a steady stretch (_steady: the pump at another speed) is judged by pump_max alone, as before.
    # v1.3.90: at most pump_max alone let a minute two-thirds firing pass as the pump at night (pump ~25 W, pump_max
    # 182 W): the line rose under the burns and they read short. Against three 1-second exports: -19.1% -> -3.4% one
    # evening, +3.8% -> +0.3% one morning, none at midday as before; over a week Home Assistant's readings (one every
    # ~92 s) gave +0.4% of the count from every Emporia minute (+3.4% before).
    n = len(samples)
    v = [x[1] for x in samples]
    on = [x is not None and x > lv[0] + 8 for x in v]
    pd, nd = _distinct(v)
    po = [on[i] and v[i] <= pmax and (pd[i] is None or pd[i] <= pmax) and (nd[i] is None or nd[i] <= pmax) for i in range(n)]
    lvl = _pump_levels(samples, po)
    sd = _steady(v, on, pmax)
    for i in range(n):
        if on[i] and lvl[i] is not None and not sd[i]:  # (a steady stretch is the pump at another speed: as before)
            m = min(pmax, lvl[i] + PUMP_OVER)
            po[i] = v[i] <= m and (pd[i] is None or pd[i] <= m) and (nd[i] is None or nd[i] <= m)
    prv, nxt = [-1] * n, [-1] * n
    j = -1
    for i in range(n):
        if po[i]:
            j = i
        prv[i] = j
    j = -1
    for i in range(n - 1, -1, -1):
        if po[i]:
            j = i
        nxt[i] = j
    out = [None] * n
    for i in range(n):
        if not on[i] or po[i]:
            continue
        t = samples[i][0]
        a, b = prv[i], nxt[i]
        a = a if a >= 0 and t - samples[a][0] <= PAD else -1
        b = b if b >= 0 and samples[b][0] - t <= PAD else -1
        if a >= 0 and b >= 0 and samples[b][0] > samples[a][0]:
            out[i] = v[a] + (v[b] - v[a]) * (t - samples[a][0]) / (samples[b][0] - samples[a][0])
        elif a >= 0:
            out[i] = v[a]
        elif b >= 0:
            out[i] = v[b]
        elif lvl[i] is not None:
            out[i] = lvl[i]  # (none near by the tighter test, as by a reading held next to a part-firing one: the pump's level near it)
        else:
            out[i] = lv[1] if lv[1] > lv[0] else lv[0]  # (no pump-alone reading near: the usual pump level)
    return out, on, po


def fire_shares(samples, lv, step):
    """Each reading's share of firing, by how far it stands over the pump's own level just then, in steps of the
    burner's own power (step). The pump's draw changes with the heating's speed (20-130 W measured on one house: low
    at night, high in the morning), so firing can't be one fixed level: a reading at 205 W is full firing over a pump
    at 30 W and two-thirds over one at 90. Checked against two 3-hour 1-second exports (v1.3.85): -5% and +1% of the
    true firing time, where the fixed levels read -6% and -38%."""
    base, on, po = _pump_line(samples, lv, pump_max(lv))
    out = []
    for i in range(len(samples)):
        v = samples[i][1]
        out.append(0.0 if base[i] is None else min(1.0, max(0.0, (v - base[i]) / step)))
    return out, on


def step_add(st, samples, lv, t0=None, t1=None):  # (learns from fully-firing minutes: a burn under 3 minutes gives none)
    """Learn the burner's own power from the readings: over each reading fully firing (it and both neighbours over
    pump_max) between t0 and t1 (a piece's own minutes, not the padding shared with the next), how far it stands over
    the pump's line. st: {5 W step: minutes}, a spread whose middle is the power (another load on the circuit through
    some burns can't drag a middle as it would an average), kept small (halved past 3000)."""
    pm = pump_max(lv)
    base, on, po = _pump_line(samples, lv, pm)
    v = [x[1] for x in samples]
    pd, nd = _distinct(v)
    if not isinstance(st, dict):
        st = {}
    for i in range(1, len(samples) - 1):
        t = samples[i][0]
        if (t0 is not None and t < t0) or (t1 is not None and t >= t1):
            continue
        if base[i] is not None and pd[i] is not None and nd[i] is not None and pd[i] > pm and v[i] > pm and nd[i] > pm:
            d = v[i] - base[i]
            if 0.3 * (lv[2] - lv[0]) < d < 1.5 * (lv[2] - lv[0]):  # (a reading far off it is something else)
                k = str(int(d // 5))
                st[k] = st.get(k, 0) + 1
    if sum(st.values()) > 3000:
        st = dict((k, n / 2) for k, n in st.items() if n >= 1)
    return st


def step_of(st, lv):
    """The burner's power: the middle of what step_add learnt once there are 30 fully-firing minutes, else firing's
    level less the pump's."""
    if isinstance(st, dict):
        tot = sum(st.values())
        if tot >= 30:
            acc = 0
            for k in sorted(st, key=int):
                acc += st[k]
                if acc >= tot / 2:
                    return int(k) * 5 + 2.5
    return lv[2] - lv[1] if lv[1] > lv[0] else lv[2] - lv[0]


def hours(samples, lv, h0, h1, on=False, step=None):
    """Hour records for the whole hours h0..h1-1: {hour: [firing s, pump s, starts, covered s]}, and whether the
    burner was firing at the end (carried to the next call, so a start across two calls is counted once). step: the
    burner's power (power sensors): each reading's firing from the pump's line under it (fire_shares); without it
    (an on/off sensor), the fixed levels (frac). samples may run past h0..h1 either side: the line needs them."""
    out = {}
    t0, t1 = h0 * 3600, h1 * 3600
    fs = fire_shares(samples, lv, step) if step else None
    for k in range(len(samples)):
        t, v = samples[k]
        e = samples[k + 1][0] if k + 1 < len(samples) else t1
        a, b = max(t, t0), min(e, t1)
        if b <= a:
            continue
        if v is None:
            on = False
            continue
        if fs:
            f = fs[0][k]
            p = (1.0 - f) if fs[1][k] else 0.0
        else:
            f, p = frac(v, lv)
        now_on = f >= 0.5
        if now_on and not on:
            h = int(a // 3600)
            r = out.setdefault(h, [0.0, 0.0, 0, 0.0])
            r[2] += 1
        on = now_on
        while a < b:
            h = int(a // 3600)
            e2 = min(b, (h + 1) * 3600)
            r = out.setdefault(h, [0.0, 0.0, 0, 0.0])
            r[0] += f * (e2 - a)
            r[1] += p * (e2 - a)
            r[3] += e2 - a
            a = e2
    return out, on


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


# ---------- files ----------
import dayblk


def _q(sec):
    return max(0, min(240, int(round(sec / 15))))  # (seconds to the nearest 15: a byte holds an hour)


def append(recs, name=FILE):
    """recs: {hour: [firing s, pump s, starts, covered s]}; hours with nothing covered are left out."""
    dayblk.append(name, MAG, SIZE, dict((h, bytes([_q(r[0]), _q(r[1]), min(255, r[2]), min(100, int(round(r[3] / 36)))]))
                                        for h, r in recs.items() if r[3] > 0))


def append_est(recs, name=HFILE):
    """recs: [(hour, firing s)]"""
    dayblk.append(name, EMAG, HSIZE, dict((h, bytes([_q(s)])) for h, s in recs))


def read(name=FILE, last=None):
    """{hour: (firing s, pump s, starts, covered %)}, the last figures for an hour winning (last: only about that many
    hours back, so a year's file never has to be held in memory)."""
    since = None
    if last:
        top = -1
        for d, _ in dayblk.blocks(name, MAG, SIZE):  # (the newest day: a running maximum, nothing kept per block)
            if d > top:
                top = d
        since = top - last // 24 - 1 if top >= 0 else None
    return dict((h, (b[0] * 15, b[1] * 15, b[2], b[3])) for h, b in dayblk.read(name, MAG, SIZE, since).items())


def first_day():
    """The first day either hours file has (its blocks' headers only), or None: before it there is no firing to share."""
    ds = []
    for n, m, z in ((FILE, MAG, SIZE), (HFILE, EMAG, HSIZE)):
        ix = dayblk._index(n, m, z)
        if ix and len(ix[0]):
            ds.append(min(ix[0]))
    return min(ds) if ds else None


def read_est(name=HFILE):
    """{hour: firing s} estimated from hourly averages."""
    return dict((h, b[0] * 15) for h, b in dayblk.read(name, EMAG, HSIZE).items())


async def tidy_files(pause=None):
    """Once a day: one block a day in each file (dayblk.compact)."""
    return await dayblk.compact(FILE, MAG, SIZE, pause) + await dayblk.compact(HFILE, EMAG, HSIZE, pause)


async def migrate(pause=None):
    """The old files (a full record an hour) to day blocks, once. Streamed a day's run of hours at a time, and checked
    the same way: the old file read again beside the new one, block for block, so the Pico never holds the history in
    memory; the old file goes only once every block checks out. Every 20 days it lets the rest of the Pico run
    (pause): on v1.3.59 a year of history held it up long enough for the watchdog to restart it. Returns
    {name: (hours, old KB, new KB)}."""
    pause = pause or _nap
    out = {}
    for old, new, rec, mag, size, enc in ((OLD, FILE, REC, MAG, SIZE, lambda r: bytes([_q(r[1]), _q(r[2]), min(255, r[3]), min(100, r[4])])),
                                          (OLDH, HFILE, HREC, EMAG, HSIZE, lambda r: bytes([_q(r[1])]))):
        try:
            n_old = os.stat(old)[6]
        except OSError:
            continue
        key = lambda r: dayblk.day_of_hour(r[0])[0]

        def want():  # (the blocks the old file makes, in order: once to write, once to check)
            for d, rs in dayblk.runs(old, rec, key, lambda r: dayblk.day_of_hour(r[0])[1]):
                yield d, dict((k, enc(r)) for k, r in rs.items())
        tmp = new + '.mig'
        k = 0
        with open(tmp, 'wb') as g:
            g.write(mag)
            for d, hrs in want():
                g.write(dayblk.pack(d, hrs, size))
                k += 1
                if k % 20 == 0:
                    await pause()
        n, ok, it = 0, True, dayblk.blocks(tmp, mag, size)
        for w in want():
            got = next(it, None)
            if got != w:
                ok = False
                break
            n += len(w[1])
            k += 1
            if k % 20 == 0:
                await pause()
        if not ok or next(it, None) is not None:
            os.remove(tmp)
            raise OSError('converting %s did not check out' % old)
        _swap_in(tmp, new, mag)
        os.remove(old)
        out[old] = (n, n_old // 1024, os.stat(new)[6] // 1024)
    return out


def _swap_in(tmp, new, mag):
    # (a new file already started: the converted part first, the new one's blocks after it, winning. Only "no new
    # file yet" is let by: a copy that fails part-way (the flash full) stops it all, the old file kept)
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


def load_state(ent):
    """What's been learned for this sensor (a different sensor starts again: 'other' says the files kept are another
    sensor's, to be let go)."""
    other = False
    for n in (SFILE, SFILE + '.tmp'):  # (.tmp: the power went before it took the old one's place)
        try:
            with open(n) as f:
                s = json.load(f)
        except (OSError, ValueError):
            continue
        if s.get('ent') == ent:
            return s
        other = True
    return {'ent': ent, 'sp': {}, 'lv': None, 'upto': None, 'on': False, 'k': None, 'bf': None, 'tried': 0, 'other': other}


def save_state(s):
    with open(SFILE + '.tmp', 'w') as f:
        json.dump(s, f)
    os.rename(SFILE + '.tmp', SFILE)  # (replaces it in one step, as weather.py's files: never a moment without one)


def forget():
    for n in (FILE, HFILE, SFILE, OLD, OLDH):
        try:
            os.remove(n)
        except OSError:
            pass


# ---------- talking to Home Assistant ----------
class TooBig(Exception):
    pass


def split_url(u):
    """'192.168.1.50', '192.168.1.50:8123' or 'http://...' -> (host, port). https: ValueError (not on this Pico)."""
    u = str(u or '').strip()
    if u.lower().startswith('https://'):
        raise ValueError('use the local http:// address (e.g. http://192.168.1.50:8123): https is not supported')
    if u.lower().startswith('http://'):
        u = u[7:]
    u = u.split('/')[0]
    if not u:
        raise ValueError("enter Home Assistant's address")
    host, _, port = u.partition(':')
    try:
        port = int(port) if port else 8123
    except ValueError:
        raise ValueError('the port must be a number')
    if not 0 < port < 65536 or not host or ' ' in host:
        raise ValueError("that doesn't look like an address")
    return host, port


def clean(b, old=None):
    """{'host','port','token','ent'} from the form, or ValueError. A blank token keeps the saved one (same address only)."""
    host, port = split_url(b.get('url'))
    tok = str(b.get('token') or '').strip()
    if not tok and old and old.get('host') == host and old.get('port') == port:
        tok = old.get('token', '')  # (only to the same address: never handed to another server)
    if not tok:
        raise ValueError('enter a long-lived access token (your Home Assistant profile, Security tab)')
    ent = str(b.get('ent') or '').strip()
    if '.' not in ent or ' ' in ent or len(ent) > 120:
        raise ValueError('pick the sensor on the boiler (e.g. sensor.boiler_power)')
    return {'host': host, 'port': port, 'token': tok[:400], 'ent': ent}


NOT_FOUND = ("could not find Home Assistant at that address: use the address with numbers, e.g. "
             "http://192.168.1.50:8123 (in Home Assistant: Settings, System, Network)")


async def _connect(c, timeout):
    """Open a connection to Home Assistant. The address is looked up first, on its own, so a name that can't be found
    says so in words (MicroPython says only -2)."""
    import socket
    try:
        socket.getaddrinfo(c['host'], c['port'])
    except OSError:
        raise OSError(NOT_FOUND)
    return await asyncio.wait_for(asyncio.open_connection(c['host'], c['port']), timeout)


def why(ex):
    """An error talking to Home Assistant, in words (OSError numbers from the Pico's network stack mostly)."""
    n = ex.args[0] if getattr(ex, 'args', None) else None
    if isinstance(ex, asyncio.TimeoutError):
        return 'no answer from Home Assistant: check its address'
    if n == 111:
        return 'Home Assistant refused the connection: check the port (usually 8123)'
    if n in (113, 118, 119, 103, 104, 110):
        return 'could not reach Home Assistant (%s): is it on, and the address right?' % n
    if isinstance(ex, MemoryError):
        return 'not enough memory just now (tried again later)'
    if isinstance(ex, ValueError) and ('JSON' in str(ex).upper() or 'syntax' in str(ex)):
        return 'Home Assistant sent something unexpected'
    return str(ex) or repr(ex)


def _pct(s):
    out = ''
    for ch in s:
        out += ch if ch.isalpha() or ch.isdigit() or ch in '-_.~' else '%%%02X' % ord(ch)
    return out


async def http(c, method, path, body=None, cap=CAP, timeout=15):
    """One request to Home Assistant: the reply's body (bytes). OSError with a plain reason; TooBig past `cap`."""
    r, w = await _connect(c, timeout)
    try:
        b = json.dumps(body).encode() if body is not None else b''
        w.write(('%s %s HTTP/1.0\r\nHost: %s:%d\r\nAuthorization: Bearer %s\r\nContent-Type: application/json\r\n'
                 'Content-Length: %d\r\nConnection: close\r\n\r\n' % (method, path, c['host'], c['port'], c['token'], len(b))).encode() + b)
        await asyncio.wait_for(w.drain(), timeout)
        parts, n = [], 0
        while True:
            x = await asyncio.wait_for(r.read(2048), timeout)
            if not x:
                break
            n += len(x)
            if n > cap + 2048:
                raise TooBig()
            parts.append(x)
    finally:
        try:
            w.close()
            await w.wait_closed()
        except Exception:
            pass
    raw = b''.join(parts)
    head, _, body = raw.partition(b'\r\n\r\n')
    try:
        st = int(head.split(b' ', 2)[1])
    except (IndexError, ValueError):
        raise OSError('no reply from Home Assistant')
    if st == 401:
        raise OSError('Home Assistant refused the token')
    if st == 404:
        raise OSError('Home Assistant has no ' + path.split('?')[0].split('/')[-1])
    if st != 200:
        raise OSError('Home Assistant said %d' % st)
    return body


async def sensor(c):
    """The sensor's kind ('w' or 'on'), scale and name, from its current state; OSError if it won't do."""
    s = json.loads(await http(c, 'GET', '/api/states/' + c['ent']))
    a = s.get('attributes') or {}
    u = a.get('unit_of_measurement')
    if c['ent'].startswith('binary_sensor.') or s.get('state') in ('on', 'off'):
        kind, scale = 'on', 1
    elif u in NUM:
        kind, scale = 'w', 1000 if u == 'kW' else 1
    else:
        raise OSError('%s is in %s, not watts: pick a power sensor (W or kW) or an on/off one' % (c['ent'], u or 'no unit'))
    return kind, scale, str(a.get('friendly_name') or c['ent'])[:60]


SENSORS_T = ("{% for s in states.sensor %}{% if s.attributes.unit_of_measurement in ['W','kW'] %}"
             "{{ s.entity_id }}\t{{ s.name }}\t{{ s.state }} {{ s.attributes.unit_of_measurement }}\n{% endif %}{% endfor %}"
             "{% for s in states.binary_sensor %}{% if s.attributes.device_class in ['heat','running','power'] or "
             "'boiler' in s.entity_id or 'flame' in s.entity_id or 'burner' in s.entity_id %}"
             "{{ s.entity_id }}\t{{ s.name }}\t{{ s.state }}\n{% endif %}{% endfor %}")


async def sensors(c):
    """[[entity, name, now]] that could be the boiler: power sensors, and on/off ones that look like a flame or boiler."""
    t = (await http(c, 'POST', '/api/template', {'template': SENSORS_T}, cap=30000)).decode()
    out = []
    for ln in t.split('\n'):
        p = ln.split('\t')
        if len(p) == 3 and '.' in p[0]:
            out.append([p[0], p[1][:60], p[2][:20]])
    return out[:300]


async def readings(c, t0, t1, per=None):
    """[(t, value or None)] from t0 to t1, the one in force at t0 first (HA leads with it). Too many for one reply:
    asked for again in halves. per: only the last reading of each per seconds kept, as they come (a power sensor
    counted a value a minute: one that changes every second can't fill the Pico's memory with them)."""
    # (from a second early: Home Assistant leaves out a change exactly at the start, and leads with the reading in
    # force before it)
    path = ('/api/history/period/%s?filter_entity_id=%s&end_time=%s&minimal_response&no_attributes&significant_changes_only=0'
            % (t_iso(t0 - 1), _pct(c['ent']), t_iso(t1)))
    try:
        body = await http(c, 'GET', path, cap=CAP)
    except TooBig:
        if t1 - t0 <= 300:
            raise OSError('the sensor changes too often for the Pico (more than about 1000 times in 5 minutes)')
        m = (t0 + t1) // 2
        a = await readings(c, t0, m, per)
        b = await readings(c, m, t1, per)
        b = [x for x in b if x[0] >= m]
        if a and b and b[0][1] == a[-1][1]:
            b = b[1:]  # (the second half leads with the reading in force at its start: already there)
        return a + b
    j = json.loads(body)
    body = None
    out = []
    for x in (j[0] if j else ()):
        try:
            t = iso_t(x['last_changed'])
        except (KeyError, ValueError, IndexError):
            continue
        v = value(x.get('state'), c.get('kind', 'w'), c.get('scale', 1))
        if t <= t0:
            out = [(t0, v)]  # (the one in force at t0: only the last before it counts)
        elif per and out and out[-1][0] > t0 and int((out[-1][0] - 1) // per) == int((t - 1) // per):
            out[-1] = (t, v)  # (the same stretch, from just after one boundary up to and including the next: the later reading is the one in force at that boundary, as grid() takes it)
        else:
            out.append((t, v))
    return out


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


# ---------- the hourly step ----------
def filling(bf):
    """Hours still to fill in from the averages? (bf: [first hour or None for all there is, up to this hour])"""
    return bool(bf) and bf[1] is not None and (bf[0] is None or bf[1] > bf[0])


async def _nap():
    await asyncio.sleep(0)


async def catch_up(c, s, now, pause=_nap):
    """Read every whole hour since s['upto'] (at most KEEP_DAYS back, all Home Assistant still has) into boil.bin.
    The first time, the readings are gone through twice: once to learn the levels, then to count the hours.
    Returns the number of hours written. s is saved after each piece, so an error loses nothing."""
    now = int(now)
    h1 = (now - 120) // 3600  # (the last hour Home Assistant has all of: 2 minutes' grace)
    td = dayblk.day_of_hour(h1)[0]
    if s.get('cday') != td:  # (once a day: yesterday's hour-at-a-time blocks merged into one)
        await tidy_files(pause)
        s['cday'] = td
        save_state(s)
    lo = h1 - KEEP_DAYS * 24 + 1
    orig = s.get('upto')
    up = lo if orig is None or orig < lo else orig
    if s.get('m') != 5 and s.get('lv') and c.get('kind', 'w') == 'w':
        # v1.3.85-90: firing counted over the pump's own line, not fixed levels (v1.3.87: standby hours estimated as none; v1.3.90: pump alone near its own level): the last KEEP_DAYS counted again, and
        # the older hours estimated again from a new calibration against them (backfill)
        s['m'] = 5
        s['st'] = {}
        up = lo
        s['upto'] = lo  # (saved with the mark: a read that fails, or a restart, carries on with the recount)
        s['k'] = None
        s['bf'] = [None, lo]
        save_state(s)
    if up >= h1:
        return 0
    if c.get('kind') == 'on' and not s.get('lv'):
        s['lv'] = [0.0, 0.0, 1.0]  # an on/off sensor: nothing to learn (on is firing)
    fresh = s.get('lv') is None
    if fresh:
        if now - (s.get('tried') or 0) < 6 * 3600:
            return 0  # (not seen it fire enough yet: looked again every 6 hours, not every hour)
        s['tried'] = now
        s['sp'] = {}
        t = up * 3600
        pw0 = c.get('kind', 'w') == 'w'
        while t < h1 * 3600:
            e = min(h1 * 3600, t + CHUNK)
            if pw0:  # (power: a value a minute, the spread from those, each standing for its minute)
                spread_add(s['sp'], grid(await readings(c, t, e, 60), t, e), t, e)
            else:
                spread_add(s['sp'], await readings(c, t, e), t, e)
            t = e
            await pause()
        s['lv'] = levels(s['sp'])
        if s['lv'] is None:
            save_state(s)
            return 0
        s['m'] = 5  # (counted the v1.3.90 way from the start: nothing to count again)
    n = 0
    t = up * 3600
    pw = c.get('kind', 'w') == 'w'
    while t < h1 * 3600:
        e = min(h1 * 3600, t + CHUNK)
        smp = await readings(c, t - PAD, e + PAD, 60) if pw else await readings(c, t, e)  # (power: either side too, for the pump's line; a value a minute)
        if pw:
            smp = grid(smp, t - PAD, min(e + PAD, now))  # (a value a minute: see grid)
            s['st'] = step_add(s.get('st'), smp, s['lv'], t, e)
        if not fresh:
            spread_add(s['sp'], smp, t, e)  # (power: from the minutes, each standing for its own minute)
        recs, s['on'] = hours(smp, s['lv'], t // 3600, e // 3600, s.get('on', False), step_of(s.get('st'), s['lv']) if pw else None)
        smp = None
        got = [h for h, r in recs.items() if r[3] > 0]
        if got and n == 0 and (orig is None or min(got) > orig):
            # the hours before the first with readings come from the hourly averages: everything (a sensor new to
            # this Pico), or the gap while the Pico was off longer than Home Assistant keeps readings (which may be
            # fewer than 10 days)
            bf = s.get('bf')
            s['bf'] = [bf[0] if filling(bf) else orig, min(got)]
        append(recs)
        n += len(got)
        s['upto'] = e // 3600
        save_state(s)
        t = e
        await pause()
    if n == 0 and (orig is None or orig < lo):
        bf = s.get('bf')  # (Home Assistant had no readings at all: everything since from the averages)
        s['bf'] = [None if orig is None else bf[0] if filling(bf) else orig, h1]
    if sum(s['sp'].values()) > 60 * 86400:  # the levels follow the boiler as it is now (the last two months or so)
        s['sp'] = dict((k, v / 2) for k, v in s['sp'].items() if v >= 2)
    s['lv'] = levels(s['sp']) or s['lv']
    save_state(s)
    return n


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
