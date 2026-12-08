"""Boost groups (v1.3.193): rooms put together under a name ("the bedrooms"), boosted together - each room's
temperature held for a time (tado X manual control with a timer), the rest of the house left on its schedule - and
handed back to their schedules together. The temperature and time last used for a group are kept as its next start.
heat loads this only for those (heat._boost_mod: bind() first) and lets it go after: never held for good. Requests
go a second apart, one a room (and one for the rooms read again after), each counted against the day's allowance
before it's sent, as every other request.

tado X, tried on the house (2026-12-07): POST hops /homes/<home>/rooms/<room>/manualControl
{"setting": {"power": "ON", "temperature": {"value": 21.0}}, "termination": {"type": "TIMER", "durationInSeconds": 3600}}
-> 204; the room then says manualControlTermination {type TIMER, remainingTimeInSeconds, projectedExpiry}; DELETE the
same path -> 204, back on its schedule."""
import asyncio, gc, json, os, time
import tado, weather

NEEDS = ('now_keep', 'quota_keep', 'tado_call', 'tado_rooms', 'tado_st', 'tado_token')  # (from heat: bind)
now_keep = quota_keep = tado_call = tado_rooms = tado_st = tado_token = None

FILE = 'boost.json'  # {'h': tado home, 'v': saves so far, 'g': [{'n': name, 'r': [room id, ...], 't': °C last used or None, 'm': minutes or None}]}
MAX_GROUPS = 8
MAX_ROOMS = 30
NAME_LEN = 24
T_MIN, T_MAX = 5.0, 25.0  # (tado X's heating range)
M_MIN, M_MAX = 15, 720  # (tado's timer: up to 12 hours)
GAP = 1.1  # seconds between requests to tado


def bind(g):
    for k in NEEDS:
        globals()[k] = g[k]


def _file():
    try:
        with open(FILE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _clean(g):
    # the groups kept on flash, each checked as a save checks it (rooms not against tado's names: one tado no longer
    # has stays until the group is changed); a damaged one left out rather than breaking the rest (Codex, 2026-12-08)
    keep = []
    for x in (g if isinstance(g, list) else ())[:MAX_GROUPS]:
        try:
            check(keep + [x], None)
            keep.append(x)
        except ValueError:
            print('boost group left out', repr(x)[:60])
    return check(keep, None)


def state():
    """-> (the tado home connected now, how many times its groups were saved, its groups). The page sends the first
    two back with every change: one shown for another home, or before another page's change, is refused (Codex)."""
    h = tado.load_state().get('home')
    d = _file()
    v = d.get('v')
    v = v if isinstance(v, int) and not isinstance(v, bool) else 0  # (never starts again, whichever home: a page from
    # before a switch to another home and back can't find its old count again, Codex)
    if d.get('h') != h:  # (another home's groups, a new login: never used on this one's rooms)
        return h, v, []
    return h, v, _clean(d.get('g'))


def load():
    return state()[2]


def _save(gs, h, v):
    with open(FILE + '.tmp', 'w') as f:
        json.dump({'h': h, 'v': v + 1, 'g': gs}, f)
    os.rename(FILE + '.tmp', FILE)
    return v + 1


def _same(h, v, h0, v0):
    # what the page saw against what's kept now (None: not said - an older page)
    if h is not None and h != h0:
        raise ValueError('tado is connected to another home now: open the page again')
    if v is not None and v != v0:
        raise ValueError('the groups have changed (on another page?): open them again')


def left(s, today):
    """Requests that can still go today: the Pico's own budget, and what tado last said it has left (its reserve of 3
    kept, as spend() keeps it) while that still holds - so a group too big for either is refused before anything's sent."""
    n = tado.budget(s) - (s['used'][1] if s['used'][0] == today else 0)
    q = s.get('quota') or []
    if len(q) > 2 and q[1] is not None:
        until = q[3] if len(q) > 3 else None
        if until and time.time() < until or not until and q[2] // 86400 - 10957 == today:  # (as spend(): still tado's day)
            n = min(n, q[1] - 3)
    return n


def temp(t):
    # °C as tado takes it: a number in its range, to the half degree; else ValueError
    if isinstance(t, bool) or not isinstance(t, (int, float)) or not T_MIN <= t <= T_MAX:
        raise ValueError('the temperature goes from %d to %d °C' % (T_MIN, T_MAX))
    return round(t * 2) / 2


def mins(m):
    if isinstance(m, bool) or not isinstance(m, int) or not M_MIN <= m <= M_MAX:
        raise ValueError('the time goes from %d minutes to %d hours' % (M_MIN, M_MAX // 60))
    return m


def check(gs, names):
    """The groups as the page sends them -> the groups kept: names trimmed, rooms only ones tado has (names: {id: name}),
    each once; a group's last temperature and time kept only when they're good. ValueError with what's wrong."""
    if not isinstance(gs, list) or len(gs) > MAX_GROUPS:
        raise ValueError('up to %d groups' % MAX_GROUPS)
    out, seen = [], set()
    for g in gs:
        if not isinstance(g, dict):
            raise ValueError('a group is a name and its rooms')
        n = g.get('n')
        n = n.strip() if isinstance(n, str) else ''
        if not n or len(n) > NAME_LEN:
            raise ValueError('a group needs a name of up to %d letters' % NAME_LEN)
        if n.lower() in seen:
            raise ValueError('two groups called "%s"' % n)
        seen.add(n.lower())
        r = g.get('r')
        if not isinstance(r, list) or not r or len(r) > MAX_ROOMS:
            raise ValueError('"%s" needs at least one room' % n)
        rs = []
        for x in r:
            x = str(x)
            if names is not None and x not in names:  # (None: not checked - what's on flash, read back)
                raise ValueError('"%s" has a room tado doesn\'t know' % n)
            if x not in rs:
                rs.append(x)
        k = {'n': n, 'r': rs, 't': None, 'm': None}
        try:
            k['t'] = temp(g.get('t'))
            k['m'] = mins(g.get('m'))
        except ValueError:
            k['t'] = k['m'] = None  # (both or neither: a start that's half there isn't one)
        out.append(k)
    return out


def save(gs, h=None, v=None):
    """The page's groups checked and kept -> (groups, v). Rooms only ones tado has, except one a group already had
    (tado took it away since): kept as it was, so it doesn't block every other change (Codex)."""
    h0, v0, old = state()
    _same(h, v, h0, v0)
    names = tado.load_state().get('names') or {}  # (none at all: only rooms a group already had, Codex)
    if isinstance(gs, list):
        had = {g['n'].lower(): g['r'] for g in old}
        for g in gs:  # (each group against tado's rooms and the ones it had itself, by its name)
            n = g.get('n') if isinstance(g, dict) else None
            mine = dict(names)
            for x in had.get(n.strip().lower(), ()) if isinstance(n, str) else ():
                mine.setdefault(x, '')
            check([g], mine)
    gs = check(gs, None)
    return gs, _save(gs, h0, v0)


def _send(method, path, body, s, today):
    # one write to tado (POST a room's boost, DELETE it): counted first, what the reply said of the allowance kept, the
    # login renewed once if refused. -> status
    for k in (0, 1):
        tado.spend(s, today)
        tado.save_state(s)
        gc.collect()
        tado.QUOTA[1] = tado.QUOTA[2] = None
        try:
            st, b = tado_call(tado.req, tado.HOPS, method, path, body, tado_token(), 25, 2000, 'application/json')
        finally:
            quota_keep(s)
        if st == 401 and not k:
            tado_st['tok'] = None
            continue
        return st


def _group(gs, i, n=None, r=None):
    if (isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(gs) or n is not None and gs[i]['n'] != n
            or r is not None and [str(x) for x in r] != gs[i]['r']):  # (n, r: the name and rooms the page showed)
        raise ValueError('that group has changed (on another page?): open it again')
    return gs[i]


def _patch(ok, op, t, until):
    # rooms done but not read back (the read failed, or the allowance ran out for it): what was done put in the rooms'
    # last reading, so the page shows the boost (and its Stop) or its end at once all the same (Codex)
    nw = tado_st.get('now')
    if not nw:
        return
    rooms = nw[1]
    for r in ok:
        x = rooms.get(r)
        if isinstance(x, list) and len(x) > 4:
            x[4] = until if op == 'go' else None
            if op == 'go':
                x[1] = t
    now_keep(nw)


async def run(op, i, t=None, m=None, n=None, r=None, h=None):
    """Boost group i (op 'go': t °C for m minutes) or hand it back to its schedules (op 'stop'), a room at a time.
    -> {'ok': [room], 'bad': {room: why}, 'until': when the boost ends or None, 'groups': the groups as kept now, 'h',
    'v' (state())}. h: the home the page was showing (another home's group is never boosted on this one). Before anything
    is sent: ValueError (no such group, a temperature or time out of range), tado.Limit (not enough of the day's
    allowance left for every room). A room tado refuses is said and the rest carry on; out of allowance part-way, the
    rest are said as not done."""
    if r is not None and not isinstance(r, list):
        raise ValueError('that group has changed (on another page?): open it again')
    h0, v0, gs = state()
    _same(h, None, h0, v0)
    g = _group(gs, i, n, r)
    if op == 'go':
        t, m = temp(t), mins(m)
    elif op != 'stop':
        raise ValueError('boost or stop')
    s = tado.load_state()
    if not s.get('home') or s.get('gen') != 'x':
        raise ValueError('boosting needs tado X connected')
    today = weather.day_of(time.time())
    n = left(s, today)
    if n < len(g['r']) + 1:
        raise tado.Limit('not enough of today\'s tado requests left for %d rooms (%d left)' % (len(g['r']), max(0, n)))
    if op == 'go':
        g['t'], g['m'] = t, m  # (kept as the group's next start, whatever tado then says)
        _save(gs, h0, v0)
        body = json.dumps({'setting': {'power': 'ON', 'temperature': {'value': t}}, 'termination': {'type': 'TIMER', 'durationInSeconds': m * 60}})
    else:
        body = None
    ok, bad = [], {}
    for n, r in enumerate(g['r']):
        if n:
            await asyncio.sleep(GAP)
        try:
            st = _send('POST' if op == 'go' else 'DELETE', '/homes/%d/rooms/%s/manualControl' % (s['home'], r), body, s, today)
            if st in (200, 201, 204) or op == 'stop' and st == 404:  # (404 on a stop: nothing to stop)
                ok.append(r)
            else:
                bad[r] = 'tado said %d' % st
        except tado.Limit as ex:
            for x in g['r'][n:]:
                bad[x] = str(ex)
            break
        except Exception as ex:
            bad[r] = str(ex) or repr(ex)
    until = int(time.time()) + m * 60 if op == 'go' and ok else None
    try:  # (every room read again: the page shows the boost, or its end, straight away)
        await asyncio.sleep(GAP)
        rooms = await tado_rooms(s, today)
        now_keep((int(time.time()), tado.now_parse(rooms)))
    except Exception as ex:
        print('boost rooms', repr(ex))
        _patch(ok, op, t, until)
    h0, v0, gs = state()  # (as kept now: another page may have changed them while this went on, Codex)
    return {'ok': ok, 'bad': bad, 'until': until, 'groups': gs, 'h': h0, 'v': v0}
