"""A room's schedule changed from the page, and the rooms' schedules read again now (moved out of heat.py and tado.py
in v1.3.188). heat loads this only for those (heat._sched_mod: bind() first) and lets it go after, so the 3.4 KB of
code isn't held for good. Runs on MicroPython (the Pico); sched_day_body runs anywhere (the tests)."""
import asyncio, gc, json, os, time
import tado, weather

NEEDS = ('SchedError', '_sedit', 'quota_keep', 'tado_call', 'tado_get', 'tado_sched', 'tado_sent', 'tado_st', 'tado_token')  # (from heat: bind)
SchedError = _sedit = quota_keep = tado_call = tado_get = tado_sched = tado_sent = tado_st = tado_token = None


def bind(g):
    for k in NEEDS:
        globals()[k] = g[k]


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
    if day not in tado.WEEK:
        raise ValueError('not a day: %r' % (day,))
    if not isinstance(blocks, (list, tuple)) or not 1 <= len(blocks) <= tado.SCHED_BLOCKS:
        raise ValueError('a day has 1 to %d blocks' % tado.SCHED_BLOCKS)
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
        if not tado.SCHED_MIN <= t <= tado.SCHED_MAX or t * 2 != int(t * 2):
            raise ValueError('targets go from %g to %g C in half degrees: %g' % (tado.SCHED_MIN, tado.SCHED_MAX, t))
        out.append({'dayType': day, 'start': b[0], 'end': b[1], 'setting': {'power': 'ON', 'temperature': {'value': t}}})
        at = e
    if at != 1440:
        raise ValueError('the last block ends at 24:00')
    return json.dumps({'dayType': day, 'daySchedule': out})


DAY3 = {'MONDAY': 'Mon', 'TUESDAY': 'Tue', 'WEDNESDAY': 'Wed', 'THURSDAY': 'Thu', 'FRIDAY': 'Fri', 'SATURDAY': 'Sat', 'SUNDAY': 'Sun'}


def _post(host, path, body, s):
    # one POST, what its reply said of tado's allowance kept (heat.quota_keep: a 429's refill time too; v1.3.192)
    tado.QUOTA[1] = tado.QUOTA[2] = None
    try:
        return tado_sent(s, lambda tk: tado_call(tado.req, host, 'POST', path, body, tk, 25, 4000, 'application/json'))
    finally:
        quota_keep(s)


def tado_post(host, path, body, s, today):
    # one JSON POST to tado (a schedule): counted first, as tado_get does; the login renewed once if refused. Never sent
    # again otherwise: a write tado may have taken. -> status (200/204), else Limit / OSError
    tado.spend(s, today)
    tado.save_state(s)
    gc.collect()
    st, b = _post(host, path, body, s)
    if st == 401:
        tado_st['tok'] = None
        tado.spend(s, today)
        tado.save_state(s)
        st, b = _post(host, path, body, s)
    if st == 429:
        raise tado.Limit('tado says too many requests today: try again tomorrow')
    if st not in (200, 204):
        raise OSError('tado said %d%s' % (st, (': ' + b[:120].decode('utf-8', 'replace')) if b else ''))
    return st


def _sched_keep(room, sc):
    # one room's schedule into sched.json (the other rooms and the rooms' kinds as they were: tado.sched_put, a value
    # at a time; never the whole file loaded, which ran out of memory once it held 18 rooms, v1.3.165)
    _sedit[0] += 1
    _sedit[room] = _sedit[0]
    try:
        tado.sched_put(room, sc)
    except tado.BadFile:  # (the file itself broken beyond use: this room starts it again, as before)
        os.remove(tado.SCHED)
        tado.sched_put(room, sc)


def _sched_drop(room):
    _sedit[0] += 1
    _sedit[room] = _sedit[0]
    # one room's kept schedule forgotten: written but not read back, so the copy here may be stale (read again shows it)
    try:
        tado.sched_put(room, None)
    except (OSError, ValueError):
        pass


def _same_sched(a, b):
    # two copies of a room's schedule the same ([[day, start, end, target or None]]: the file's, the page's)
    f = lambda v: [[str(x[0]), str(x[1]), str(x[2]), None if x[3] is None else float(x[3])] for x in v]
    try:
        return f(a) == f(b)
    except (TypeError, ValueError, IndexError, KeyError):
        return False


async def _sched_set(room, days, blocks, was=None):
    """Write one room's schedule for the days given (the same blocks each day), then read the room's schedule back and
    keep it (sched.json), so the page shows what tado now has. Everything is checked before the first request. ->
    {'schedule': the room's schedule as sched_parse gives it, or None if it couldn't be read back (the page then says
    so, never "saved" over an old copy)}. A failure part-way says which days tado has (by the read back, where there is
    one: a write whose answer was lost may have been taken) and which weren't sent. was: the room's schedule as the page
    had it when it opened the editor - one no longer the copy kept here (changed on another page since, or read again
    after a change in the tado app) is refused, never written over that change (Codex, 2026-12-08). A day with an Off
    block is never written over: the Pico can't write one back (its form isn't known)."""
    s = tado.load_state()
    if not s.get('home') or s.get('gen') != 'x':
        raise OSError('schedules can be changed here with tado X only')
    room = str(room)
    if room not in (s.get('names') or {}):
        raise ValueError('no such room')
    days = [d for d in tado.WEEK if d in (days or ())]  # (in week order, each once)
    if not days:
        raise ValueError('choose at least one day')
    bodies = [(d, sched_day_body(d, blocks)) for d in days]
    cur = tado.sched_pick([room]) or {}
    cur = cur.get(room)
    if was is not None and cur is None:  # (dropped here: a write not read back - what tado has isn't known, Codex)
        raise ValueError("the Pico doesn't know what tado has for this room now: use \"Read from tado\" first")
    if was is not None and not _same_sched(cur, was):
        raise ValueError('this schedule has changed since the page read it (on another page, or read again from tado): open it again')
    off = [DAY3[d] for d in days if any(x[0] == d and x[3] is None for x in (cur or ()))]
    if off:
        raise ValueError('%s %s an Off block, which the Pico can\'t write back: change %s in the tado app' % (', '.join(off), 'has' if len(off) == 1 else 'have', 'it' if len(off) == 1 else 'them'))
    want = [[b[0], b[1], float(b[2])] for b in blocks]
    today = weather.day_of(time.time())
    left = tado.left(s, today)  # (the Pico's own count and tado's, with its reserve: Codex)
    need = len(days) + 2  # (each day, the read back, and one more: a login renewed sends a request again)
    if left < need:
        raise OSError("tado's allowance for today is used up (%d left, %d needed): try again tomorrow" % (max(0, left), need))
    path = '/homes/%d/rooms/%s/schedule' % (s['home'], room)
    done, err, at = [], None, None
    for d, body in bodies:
        try:
            tado_post(tado.HOPS, path, body, s, today)
            done.append(d)
        except Exception as ex:
            err, at = ex, d
            break
        await asyncio.sleep(1)
    sc = None
    if err is not None:
        await asyncio.sleep(1)  # (the failed write is a request too: the pages' turn before the read back)
    try:  # (read back whatever happened: what tado has now)
        sc = tado.sched_parse(tado_get(tado.HOPS, path, s, today))
        _sched_keep(room, sc)
    except Exception as ex:
        print('tado schedule read back', repr(ex))
        try:
            _sched_drop(room)  # (the copy kept here may no longer be what tado has: never shown as current after a reload)
        except Exception:
            pass
    if err is None:
        return {'schedule': sc}
    if sc is not None:  # (which days tado has as asked, by what it says now: a lost answer may hide a write it took)
        has = [d for d in days if [[x[1], x[2], x[3]] for x in sc if x[0] == d] == want]
        msg = '%s%s' % (str(err) or repr(err), ' (tado has it for: %s)' % ' '.join(DAY3[d] for d in has) if has else ' (nothing was changed)')
    else:
        w = ' '.join(DAY3[d] for d in done)
        msg = '%s (%s; %s: not known, it may have been taken; the rest not sent)' % (str(err) or repr(err), 'written: ' + w if w else 'none written', DAY3[at])
    raise SchedError(msg, sc)


async def _sched_read(rooms):
    """Read the schedules of the rooms asked for again now (a request each: the weekly read does them all), for a
    schedule changed in the tado app, without waiting a week. Done as the night's read is (tado_sched): one kept-open
    connection, each room written to the file as it comes, never every schedule held at once (v1.3.167: the page's
    "All" kept all 18 in memory for the reply, which ran out from about the 7th room). -> {'read': [rooms saved],
    'not': ['room: why']}; the page fetches the schedules' file again. Checked against the day's allowance first."""
    s = tado.load_state()
    if not s.get('home') or s.get('gen') != 'x':
        raise OSError('schedules can be read here with tado X only')
    names = s.get('names') or {}
    rooms = [str(r) for r in (rooms or ()) if str(r) in names]
    rooms = [r for i, r in enumerate(rooms) if r not in rooms[:i]]
    if not rooms:
        raise ValueError('choose at least one room')
    today = weather.day_of(time.time())
    left = tado.left(s, today)
    if left < len(rooms) + 1:
        raise OSError("tado's allowance for today is used up (%d left, %d needed): try again tomorrow" % (max(0, left), len(rooms) + 1))
    saved, bad, why = await tado_sched(s, today, rooms, True)  # (tado's busy mark held by the caller)
    if not saved:
        raise OSError(why or (bad[0] if bad else 'nothing read'))
    return {'read': saved, 'not': bad}
