"""The house's heating: the boiler run time (boiler.py: Home Assistant) and tado (tado.py) - their background tasks,
settings, views and the help the /api/boiler and /api/tado routes need. Moved out of core.py in v1.3.61: every file
an update sends must stay under 200 KB (updater.parse), and core.py had reached it.

core.py calls bind(globals()) before using anything here: the few things this needs from it (the settings, the
Wi-Fi, the "wait until no page is loading" helper...) are then the very same objects (core.py sets each once, at
start, and never replaces them). Runs on MicroPython (the Pico) only.
"""
import asyncio, gc, json, os, time
import boiler, tado, tlsres, weather

cfg = save_cfg = wlan = web_quiet = make_room = is_oom = ph_on = ph_off = None  # (from core.py: bind)


def bind(g):
    for k in ('cfg', 'save_cfg', 'wlan', 'web_quiet', 'make_room', 'is_oom', 'ph_on', 'ph_off'):
        globals()[k] = g[k]


# ---------- boiler run time from Home Assistant (boiler.py) ----------
# cfg['boiler'] = {host, port, token, ent, kind ('w' watts or 'on' on/off), scale (1000 for kW), name}. Every hour the
# Pico reads the hour's readings from Home Assistant (plain HTTP on the local network) and keeps how long the burner
# fired; the first time, the last 10 days, and the hours before from Home Assistant's hourly averages.
boiler_st = {'err': None, 'at': None, 'gen': 0, 'next': 0, 'busy': False, 's': None}


def boiler_view():
    c = cfg.get('boiler')
    s = boiler_st['s'] or {}
    bf = s.get('bf')
    return {'on': c is not None, 'url': c and 'http://%s:%d' % (c['host'], c['port']), 'ent': c and c['ent'],
            'name': c and c.get('name'), 'kind': c and c.get('kind'), 'token_set': bool(c and c.get('token')),
            'err': boiler_st['err'], 'at': boiler_st['at'], 'busy': boiler_st['busy'], 'lv': s.get('lv'),
            'upto': s.get('upto'), 'filling': boiler.filling(bf),
            'mq': (cfg.get('mqtt') or {}).get('host')}  # (never the token; mq: Home Assistant's address, as a suggestion)


def boiler_err(ex, typed=None):
    m = boiler.why(ex)
    for tok in ((cfg.get('boiler') or {}).get('token'), str(typed or '').strip()):  # (the saved one, and one just typed)
        if tok and len(tok) > 3:
            m = m.replace(tok, '(token)')  # (never the token, even if a reply quoted it)
    return m


async def set_boiler(b):
    if b.get('off'):
        cfg.pop('boiler', None)  # (the hours kept so far stay, for the charts)
    else:
        c = boiler.clean(b, cfg.get('boiler'))
        c['kind'], c['scale'], c['name'] = await boiler.sensor(c)  # (the address, token and sensor all checked first)
        cfg['boiler'] = c
    boiler_st.update(err=None, s=None, next=0)
    boiler_st['gen'] += 1  # (the task stops what it was doing and starts with the new settings)
    save_cfg(cfg)


async def boiler_sensors(b):
    host, port = boiler.split_url(b.get('url'))
    old = cfg.get('boiler') or {}
    tok = str(b.get('token') or '').strip() or (old.get('token') if (old.get('host'), old.get('port')) == (host, port) else None)
    if not tok:
        raise ValueError('enter the access token first')
    return await boiler.sensors({'host': host, 'port': port, 'token': tok})


async def boiler_task():
    await asyncio.sleep(45)
    try:  # (at start, whatever the settings: the page reads only the new files)
        got = await boiler.migrate(lambda: asyncio.sleep(0))
        if got:
            print('boiler files converted', got)
    except Exception as ex:
        print('boiler convert', repr(ex))  # (the old files stay; tried again at the next start)
    while True:
        c, gen = cfg.get('boiler'), boiler_st['gen']
        if c and wlan.isconnected() and time.time() > 1.7e9 and time.time() >= boiler_st['next']:
            async def pause():
                if boiler_st['gen'] != gen or cfg.get('boiler') is not c:
                    raise OSError('settings changed')
                gc.collect()
                await asyncio.sleep(0)
            boiler_st['busy'] = True
            ph_on(14)
            try:
                s = boiler.load_state(c['ent'])
                if s.pop('other', False):
                    boiler.forget()  # another sensor's hours go (a lost state file never wipes them: they stay)
                boiler_st['s'] = s
                now = time.time()
                await boiler.catch_up(c, s, now, pause)
                await boiler.backfill(c, s, pause)
                boiler_st.update(err=None, at=time.time())
                boiler_st['next'] = (int(now // 3600) + 1) * 3600 + 180  # (3 minutes past the next hour)
            except Exception as ex:
                if boiler_st['gen'] == gen:
                    boiler_st['err'] = boiler_err(ex)
                    boiler_st['next'] = time.time() + 600
                print('boiler', boiler_err(ex))
            finally:
                boiler_st['busy'] = False
                ph_off(14)
                gc.collect()
        for _ in range(60):  # (a settings change cuts the wait short)
            if boiler_st['gen'] != gen:
                break
            await asyncio.sleep(1)


# ---------- tado's heating from tado's cloud (tado.py) ----------
# cfg['tado'] = {'rt': the refresh token (tado hands out a new one each use: saved straight away)}. Logged in once
# through a link and code the page shows (tado's device code login); each night yesterday's report for every room,
# and earlier days a few at a time, within tado's daily allowance.
tado_st = {'pending': None, 'err': None, 'at': None, 'tok': None, 'busy': False, 'ran': None, 'now': None}
NOWF = 'tadonow.json'  # each room now, as tado last said, kept across restarts: (at, {room: [temp, target, %, humidity]})
NOW_KEEP_S = 6 * 3600  # (older than this after a restart: not shown as "now")


def now_keep(nw):
    tado_st['now'] = nw
    try:
        with open(NOWF + '.tmp', 'w') as f:
            json.dump(nw, f)
        os.rename(NOWF + '.tmp', NOWF)
    except Exception as ex:
        print('tado now keep', repr(ex))


def now_load():
    try:
        with open(NOWF) as f:
            if os.stat(NOWF)[6] > 8192:
                return
            at, rooms = json.load(f)
        if isinstance(at, int) and isinstance(rooms, dict) and 0 <= time.time() - at < NOW_KEEP_S and all(k.isdigit() for k in rooms):  # (room ids only)
            tado_st['now'] = (at, rooms)
    except Exception:
        pass


_tv = [None, None]  # tado_view's part that comes from tado.json: what it was worked out for, and the figures


def tado_view():
    c = cfg.get('tado') or {}
    p = tado_st['pending']
    today = weather.day_of(time.time())
    on = bool(c.get('rt'))
    key = (tado.SGEN[0], today, on)
    if _tv[0] != key:  # (the file read only when it has changed, the day has, or tado was connected or let go)
        s = tado.load_state()
        _tv[1] = {'rooms': len(s.get('names') or {}),
                  'days': tado.done_n(s), 'used': s['used'][1] if s['used'][0] == today else 0 if time.time() > 1.7e9 else None,  # (clock not set yet: not known)
                  'budget': tado.budget(s),
                  'quota': (s.get('quota') or [None])[0], 'now_every': now_every(s), 'sched_every': sched_every(s),
                  'sched_err': s.get('sched_err'),
                  'filling': on and bool(tado.plan(dict(s, used=[today, 0]), today, len(s.get('names') or {}) or 1)[1:])}
        _tv[0] = key if tado.SGEN[0] == key[0] else None
    v = {'on': on, 'pending': p and {'code': p['code'], 'link': p['link'], 'until': p['until']},
         'err': tado_st['err'], 'where': tado_st.get('where'), 'at': tado_st['at'], 'busy': tado_st['busy']}
    v.update(_tv[1])
    return v


def where(ex):
    # the last few lines of an error's traceback (file and line: nothing private), for the status: a failure on the
    # Pico says where it happened without anyone at a console
    try:
        import io, sys
        b = io.StringIO()
        sys.print_exception(ex, b)
        ls = [l.strip() for l in b.getvalue().split('\n') if l.strip().startswith('File')]
        return ' < '.join(l.replace('File ', '').replace('"', '').replace(', line ', ':').split(', in ')[0] for l in ls[-4:][::-1])
    except Exception:
        return None


def tado_call(fn, *a):
    # never with_room's retry: a request tado has already answered (a login renewed, a request counted) must never be
    # sent again because the reply then didn't fit in memory (the old refresh token would be gone with it)
    make_room()
    ph_on(6)
    try:
        return fn(*a)
    finally:
        ph_off(6)
        tlsres.take()  # (done, or failed: the block held for TLS back; not while the night's kept-open connection is)


def tado_token():
    """An access token, renewed from the refresh token when it's old (the new refresh token saved at once)."""
    t = tado_st['tok']
    if t and time.time() < t[1]:
        return t[0]
    j = tado_call(tado.refresh, cfg['tado']['rt'])
    cfg['tado'] = dict(cfg['tado'], rt=j['refresh_token'])
    save_cfg(cfg)
    tado_st['tok'] = (j['access_token'], time.time() + int(j.get('expires_in') or 600) - 60)
    return tado_st['tok'][0]


async def tado_get_q(host, path, s, today, sess=None):
    """tado_get for the night's day reports, the pages kept answered: the reply fetched ahead over the kept-open
    connection with the other tasks running (tado.Session.pre: v1.3.132), then worked out by tado_get as ever, then a
    moment for a page that is waiting before the caller works on the report. Without a connection kept, or with the
    login about to be renewed (tado_get's own business), it is tado_get alone."""
    spent = False
    t = tado_st.get('tok')
    if sess is not None and hasattr(sess, 'pre') and t and time.time() + 30 < t[1]:
        tado.spend(s, today)
        tado.save_state(s)  # (counted before it's sent, as tado_get does)
        spent = True
        make_room()
        ph_on(6)
        try:
            await sess.pre(path, t[0])
        finally:
            ph_off(6)
            _extra(s, sess)  # (asked more than once: counted now, whatever becomes of the rest)
        await asyncio.sleep(NIGHT_GAP)
    try:
        return tado_get(host, path, s, today, sess, spent=True) if spent else tado_get(host, path, s, today, sess)
    finally:
        await asyncio.sleep(NIGHT_GAP)


def _extra(s, sess):
    # requests the kept-open connection sent beyond the one counted (asked again after tado closed it while idle, or
    # after a reply fetched ahead could not be used): tado counted them, so they are counted here, at once and whether
    # or not the request then succeeds (v1.3.132: before, only after a success)
    if sess and sess.extra:
        s['used'][1] += sess.extra
        sess.extra = 0
        tado.save_state(s)


NIGHT_GAP = 0.12  # seconds given to the pages between the steps of one day report (fetched / read / worked out)


def tado_get(host, path, s, today, sess=None, raw=False, spent=False):
    # sess: a kept-open connection (tado.Session) for the night's day reports: one handshake for them all
    if not spent:  # (tado_get_q has counted it already, before it sent it)
        tado.spend(s, today)
        tado.save_state(s)  # (counted before it's sent: a restart part-way never forgets requests made)
    fn = (lambda h, p, t: tado.sget(sess, p, t)) if sess else tado.raw if raw else tado.api  # (raw: the reply's bytes, read after: tado_rooms)
    gc.collect()
    tado_st['mem'] = (gc.mem_free(), path.split('?')[0][-24:])  # (memory before each request: a failure's status says it)
    t = tado_st['tok']
    if sess and not (t and time.time() + 30 < t[1]):  # (30 s spare: tado_token's own look at the clock comes after)
        sess.close()  # (a login renewed needs its own secure connection: never two open at once; reopened after)
    try:
        try:
            r = tado_call(fn, host, path, tado_token())
        except tado.Expired:
            tado_st['tok'] = None  # (renewed once, then asked again)
            if sess:
                sess.close()
            tado.spend(s, today)
            tado.save_state(s)
            r = tado_call(fn, host, path, tado_token())
    finally:
        _extra(s, sess)  # (asked again after tado closed an idle connection: it may have counted the first too)
    if tado.QUOTA[0]:  # (tado's allowance, from the reply: the budget follows it, and its "left today" is kept for spend())
        s['quota'] = [tado.QUOTA[0], tado.QUOTA[1], int(time.time())]
        tado.save_state(s)
    return r


async def tado_rooms(s, today):
    # tado X's room list (every room now, and their names): the reply fetched as it is (9 KB), then read a room at a
    # time with the rest of the Pico running between (tado.rooms_read): reading it as it arrived held every page for ~6 s
    b = tado_get(tado.HOPS, '/homes/%d/rooms' % s['home'], s, today, raw=True)
    try:
        return await tado.rooms_read(b)
    except ValueError as ex:
        raise OSError('tado sent a room list that could not be read (%s)' % ex)
    finally:
        b = None
        gc.collect()


async def tado_fetch():
    try:
        got = await tado.migrate()  # (once: the files from before v1.3.59 to the new formats)
        if got:
            print('tado files converted', got)
    except Exception as ex:
        print('tado convert', repr(ex))  # (the old files stay; tried again next time)
    try:
        await tado.tidy_files()  # (the house's hours: a block a day; first, so a fetch that fails never holds it up)
    except Exception as ex:
        print('tado tidy', repr(ex))
    now = time.time()
    today = weather.day_of(now)
    s = tado.load_state()
    if not s.get('home') or s.get('fresh'):  # (a new login: which home, again; another home starts afresh)
        await web_quiet()
        hid = tado_get(tado.API, '/api/v2/me', s, today)['homes'][0]['id']
        if s.get('home') and s['home'] != hid:
            used = s['used']
            tado.forget()
            s = tado.load_state()
            s['used'] = used
            tado.save_state(s)  # (the day's count kept on file at once: a restart now can't start it again)
        s['home'] = hid
        s['fresh'] = False
        tado.save_state(s)
    if s.get('first') is None:
        s['first'] = today
    await web_quiet()
    try:
        rooms = await tado_rooms(s, today)  # tado X
        s['names'] = dict((str(r['id']), str(r.get('name') or r['id'])[:40]) for r in rooms)
        now_keep((int(time.time()), tado.now_parse(rooms)))  # (each room now: the same answer)
        s['gen'] = 'x'
    except OSError as ex:
        if not str(ex).startswith('tado said 4'):  # (short of memory, a dropped connection: not a V3+ home. Only tado
            raise                                  # saying no to the hops room list means the older zones instead)
        zs = tado_get(tado.API, '/api/v2/homes/%d/zones' % s['home'], s, today)  # (V3+: zones)
        s['gen'] = 'v3'  # (no hops room list there: no 'now' readings, no hops schedules)
        s['names'] = dict((str(z['id']), str(z.get('name') or z['id'])[:40]) for z in zs if z.get('type') == 'HEATING')
    rooms = None
    for k in ('none', 'fill'):  # (rooms removed since: what's kept about them goes)
        if isinstance(s.get(k), dict):
            s[k] = dict((r, v) for r, v in s[k].items() if r in s['names'])
    tado.save_state(s)
    sess = tado.Session(tado.API)  # (one secure connection kept open for every day report tonight: v1.3.62)
    try:
        await _days(s, today, sess)
        await tado_q_fill(s, today, sess)
        await tado_hours_fill(s, today, sess)  # (a few days each run: the rest every 20 minutes from tado_task)
    finally:
        sess.close()
        tlsres.take()
    await tado_sched(s, today)
    await tado_kinds(s, today)
    tado.tidy(today)


async def _days(s, today, sess=None):
    for day in tado.plan(s, today, len(s['names'])):
        got, hc, ha, ab, qb = {}, [], [], None, []
        nb = s.setdefault('none', {})  # room -> the newest day it had no report (added since): never asked for before it
        for rid in sorted(s['names'], key=int):
            if nb.get(rid, -1) >= day:
                continue
            await web_quiet()
            try:
                rep = await tado_get_q(tado.API, '/api/v2/homes/%d/zones/%s/dayReport?date=%s' % (s['home'], rid, tado.ymd(day)), s, today, sess)
            except tado.NoReport:
                rep = None
            fill = bool(rep) and bool((rep.get('callForHeat') or {}).get('dataIntervals')) and tado.filler(rep)
            pr, pq = tado.parse_both(rep, day >= today - tado.DAYS) if rep else (None, None)  # (one pass for both)
            if pq:
                qb.append(tado.room_q(int(rid), pq))
            rep = None
            if pr is None:  # that room left out of this day (the rest saved)
                if fill:  # tado's stand-in for a room that didn't exist yet: three days in a row and it's taken as
                    fd = s.setdefault('fill', {})  # not existing before them (one such day alone: just that day)
                    fd[rid] = sorted(set(fd.get(rid, [])) | {day})[-10:]
                    if day + 1 in fd[rid] and day + 2 in fd[rid]:
                        nb[rid] = max(nb.get(rid, -1), day + 2)
                else:  # no report at all, or one without its calls: not there that day, nor before it
                    nb[rid] = max(nb.get(rid, -1), day)
                tado.save_state(s)
                await asyncio.sleep(1 if sess else 2)  # (a request all the same)
                continue
            a, b, calls, lows, hrs = pr
            got[int(rid)] = tado.pack_room(hrs)  # (kept small: every room's hours whole, and every call of every room,
            hc = tado.union(hc + calls)          # left 29 KB free by the last of 18 rooms and the read ran out of
            ha = tado.union(ha + calls + lows)   # memory, 2026-12-06; what is saved is the same)
            ab = (a, b)
            pr = calls = lows = hrs = pq = None
            gc.collect()
            await asyncio.sleep(1 if sess else 2)  # (a second between requests: each holds everything up while it runs, and
            # with no gap the pages never got a turn: a request needs several, within 15 s. v1.3.96's fill, ~2000 in a row,
            # left the Pico not answering for over an hour; a year's history on a new allowance would do the same)
        if ab:
            tado.save_day(day, got, hc, ha, ab[0], ab[1])
            if qb:
                tado.save_q(day, ab[0], qb)
        qb = None
        tado.done_add(s, day)  # (all of them: tado.plan looks back to the first day)
        tado.save_state(s)


async def tado_q_fill(s, today, sess=None):
    # the last month's days without their 15-minute file (days read before v1.3.61, or before a bigger allowance):
    # read again for that alone, newest first, while today's budget lasts (a free allowance: a few a night)
    have = tado.q_days(today)
    per = len(s['names']) or 1
    for day in range(today - 1, today - tado.DAYS - 1, -1):
        if day in have or not tado.done_has(s, day):
            continue
        if tado.budget(s) - (s['used'][1] if s['used'][0] == today else 0) < per + 20:  # (some kept for the day's 'now' readings)
            return
        qb, a = [], None
        nb = s.get('none') or {}
        for rid in sorted(s['names'], key=int):
            if nb.get(rid, -1) >= day:
                continue
            await web_quiet()
            try:
                rep = await tado_get_q(tado.API, '/api/v2/homes/%d/zones/%s/dayReport?date=%s' % (s['home'], rid, tado.ymd(day)), s, today, sess)
            except tado.NoReport:
                await asyncio.sleep(1 if sess else 2)
                continue
            pq = tado.parse_q(rep)
            rep = None
            if pq:
                a = pq[0]
                qb.append(tado.room_q(int(rid), pq))
            gc.collect()
            await asyncio.sleep(1 if sess else 2)  # (the pages answered between requests: v1.3.97)
        if qb:
            tado.save_q(day, a, qb)
        else:
            tado.save_q(day, tado.D2000 + day * 86400, [])  # (nothing to keep that day: not asked again)


HOURS_FILL_UTC = (0, 6)  # only in these hours (UTC): measured on the Pico (v1.3.98), a day report takes ~10 s to read
# and holds everything up meanwhile, so through a fill the pages answer in 1-5 s and now and then not within 9: at
# night nobody is looking (a night does ~100 days)


def fill_hour(now):
    return HOURS_FILL_UTC[0] <= time.gmtime(int(now))[3] < HOURS_FILL_UTC[1]


HOURS_FILL_DAYS = 10  # days at most each time (a request a room each): the rest the next time
HOURS_FILL_EVERY = 1200  # seconds between times, from tado_task, while any are left


async def tado_hours_fill(s, today, sess=None, most=HOURS_FILL_DAYS):
    # each room's hours (tado.OFILE, for "Oil by room" over any range) for days read before v1.3.96: their day reports
    # read again for that alone, newest first, back to the burner's first day (no oil to share before it). On a bigger
    # allowance only (a request a room a day: ~18 a day here); on the free one new days still get theirs each night.
    # Gently (v1.3.97): v1.3.96 read every day left in one go, ~2000 requests back to back with only an instant between
    # them, and the Pico's pages stopped answering for the whole of it; now a few days a time, a second between requests
    # and five between days. -> 'more' (days left for next time), 'wait' (not now: the day's budget, a small allowance,
    # no burner hours yet, not the night) or 'done' (none left)
    if tado.budget(s) < 1000 or not fill_hour(time.time()):
        return 'wait'
    import boiler
    first = boiler.first_day()
    if first is None:
        return 'wait'
    have = tado.hours_days()
    per = len(s['names']) or 1
    nb = s.get('none') or {}
    n = 0
    for day in range(today - 1, max(first, today - 400) - 1, -1):
        if day in have or not tado.done_has(s, day):
            continue
        if n >= most:
            return 'more'
        if not fill_hour(time.time()):
            return 'wait'  # (the night over: the rest tomorrow night)
        if tado.budget(s) - (s['used'][1] if s['used'][0] == today else 0) < per + 50:  # (some kept for the day's 'now' readings)
            return 'wait'
        n += 1
        got, ab = {}, None
        for rid in sorted(s['names'], key=int):
            if nb.get(rid, -1) >= day:
                continue
            await web_quiet()
            try:
                rep = await tado_get_q(tado.API, '/api/v2/homes/%d/zones/%s/dayReport?date=%s' % (s['home'], rid, tado.ymd(day)), s, today, sess)
            except tado.NoReport:
                await asyncio.sleep(1 if sess else 2)  # (a request all the same: the same gap after it)
                continue
            pr = tado.parse(rep)
            rep = None
            if pr:
                got[int(rid)] = tado.pack_room(pr[4])  # (kept small while the other rooms are read, as _days)
                ab = (pr[0], pr[1])
            pr = None
            gc.collect()
            await asyncio.sleep(1 if sess else 2)  # (the pages answered between requests)
        if ab:
            tado.save_hours(day, ab[0], (ab[1] - ab[0]) // 3600, got)
        else:
            tado.save_hours(day, tado.D2000 + day * 86400, 24, {})  # (no room had one: not asked again)
        got = None
        await asyncio.sleep(5)
    return 'done'


def sched_every(s):
    # days between reads of every room's schedule: each night on a bigger allowance (a schedule changed in the tado app
    # shows here the next morning, for a request a room), once a week on the free 100 a day
    return 1 if tado.budget(s) >= 1000 else 7


def now_every(s):
    # seconds between reads of every room now (one request for them all): 15 minutes on a bigger allowance, else an hour
    return 900 if tado.budget(s) >= 500 else 3600


SCHED_RETRY_S, SCHED_TRIES = 1200, 6  # (rooms whose schedule wasn't read: tried again every 20 minutes, 6 times a day)


async def tado_sched(s, today, only=None, user=False):
    # each room's schedule, every sched_every days (a request a room), over one kept-open connection (v1.3.162: a new
    # secure connection a room, at 2 am with the Pico's memory in pieces, failed after 4 rooms of 18, and the file was
    # written with those 4 alone: 14 rooms lost their schedules till the next night). A room not read keeps the one
    # it had; with a room not read, the file isn't touched if its old one can't be read.
    # only: just these rooms, again (the ones not read last time: tado_sched_retry), sched_at left as it is.
    # user: asked for from the page (tado_sched_read, inside its request): no waiting for the pages to go quiet, the
    # allowance checked by the caller, and the night's own record (sched_err, the rooms left for its retry) only cleared
    # of the rooms read here. -> (rooms saved, ['room: why' not read], why nothing was saved or None); None if not run.
    if s.get('gen') != 'x' or only is None and (user or today - (s.get('sched_at') or 0) < sched_every(s)):
        return  # (from the page: always a list of rooms)
    rooms = sorted((r for r in (only if only is not None else s['names']) if r in s['names']), key=int)
    if not rooms or not user and tado.budget(s) - (s['used'][1] if s['used'][0] == today else 0) < len(rooms) + 10:
        return
    got, bad, left, t0, why = [], [], [], _sedit[0], None
    tmp = tado.SCHED + '.new'  # (each room written here as it comes, never all of them held at once: v1.3.164, 18
    f = sess = None             # parsed schedules in memory ran it out from about the 7th room, at any hour)
    ok = False
    try:
        f = open(tmp, 'w')
        f.write('{')
        sess = tado.Session(tado.HOPS)
        for rid in rooms:
            if not user:
                await web_quiet()
            try:
                sc = tado.sched_parse(tado_get(tado.HOPS, '/homes/%d/rooms/%s/schedule' % (s['home'], rid), s, today, sess))
            except tado.Limit:
                raise
            except Exception as ex:
                print('tado schedule', rid, repr(ex))
                bad.append('%s: %s' % (rid, (str(ex) or repr(ex))[:60]))
                left.append(rid)
                sc = None
            if sc is not None:  # (a write that fails is not a room not read: it ends the whole read, below)
                f.write((',' if got else '') + json.dumps(rid) + ':')
                json.dump(sc, f)
                sc = None
                got.append(rid)
            gc.collect()
            await asyncio.sleep(1)  # (the pages answered between requests: 18 in a row held them up for half a minute)
        if not user:
            s['sched_err'] = ('%d of %d rooms not read (%s)' % (len(bad), len(rooms), bad[0])) if bad else None
        ok = bool(got) and not any(_sedit.get(r, 0) > t0 for r in got)  # (one changed from the page meanwhile: dropped)
        if ok:  # (the rooms not read, and the kinds, copied from the old file in one pass as their text stands: v1.3.169;
            try:  # a look-up a room scanned the 24 KB file each time, ~1 s apiece on the Pico: 25 s for one room read)
                src = open(tado.SCHED, 'rb')
            except OSError as ex:
                src = None
                if not (ex.args and ex.args[0] == 2) and not all(x in got for x in s['names']):
                    ok = False  # (the old file unreadable and a room not read: nothing written)
                    why = 'the schedules kept here could not be read'
            if src is not None:
                n = 0
                with src:
                    it = tado._top_items(src)
                    while True:
                        try:  # (only the old file's reading may fail here: a write to the new one goes to the
                            k, raw = next(it)  # outer except, never a half-written file put in place)
                        except StopIteration:
                            break
                        except (OSError, ValueError):
                            if not all(x in got for x in s['names']):
                                ok = False  # (the old file broken part-way and a room not read: nothing written)
                                why = 'the schedules kept here could not be read'
                            break
                        if k in got or not (k in s['names'] or k == '_kinds'):
                            continue  # (read now, or a room no longer there)
                        if k == '_kinds' and not (raw[:1] == b'{' and raw.strip() != b'{}'):
                            continue
                        f.write(',' + json.dumps(k) + ':')
                        f.write(raw.decode())
                        raw = None
                        n += 1
                        if n % 4 == 0:
                            await asyncio.sleep(0.01)  # (the pages get their turn as the old file is read)
        if ok and any(v > t0 for k, v in _sedit.items() if k != 0):
            ok = False  # (a room changed from the page at any point of the read: the page's version stays)
            why = 'a schedule was changed meanwhile'
        if got and not ok and why is None:
            why = 'a schedule was changed meanwhile'  # (the room-by-room check above)
        if ok:
            f.write('}')
            f.close()
            os.rename(tmp, tado.SCHED)
    except tado.Limit:
        raise
    except Exception as ex:  # (writing the new file, or reading the old one, failed: nothing replaced)
        print('tado schedules not saved', repr(ex))
        why = 'not saved: %s' % ((str(ex) or repr(ex))[:60])
        if not user:
            s['sched_err'] = why
        ok, left = False, rooms
    finally:
        for c in (f, sess):
            try:
                if c:
                    c.close()
            except Exception:
                pass
        tlsres.take()
        try:
            os.remove(tmp)  # (not renamed in: never left on the flash)
        except OSError:
            pass
    if not ok and got:
        left = rooms  # (read but not saved: all of them again later)
    saved = got if ok else []
    if user:  # (the page's read: the night's record keeps its own rooms left, less any saved here)
        left = [r for r in (s.get('sched_left') or ()) if r not in saved and r in s['names']]  # (and any room gone)
        if not left and saved:
            s['sched_err'] = None
    if left:
        s['sched_left'] = left  # (tried again later: tado_sched_retry)
    else:
        s.pop('sched_left', None)
    if only is None:
        s['sched_at'] = today  # (tried this week, whatever came of it: never a request a room every night)
    try:
        tado.save_state(s)
    except Exception as ex:
        if not user:
            raise
        print('tado state not saved', repr(ex))  # (the schedules are saved: the page is told so, not "not read")
    return saved, bad, why


async def tado_sched_retry(today):
    # the rooms whose schedule the night's read missed (out of memory, a dropped connection): again every 20 minutes
    # from tado_task, SCHED_TRIES times a day at most (v1.3.163: at 04:39 on 2026-12-07, 12 of 18 still failed for
    # memory with tado's fill on; later, with memory free, they come)
    now = time.time()
    if now - (tado_st.get('sretry_at') or 0) < SCHED_RETRY_S:
        return
    tado_st['sretry_at'] = now
    s = tado.load_state()
    if not s.get('sched_left'):
        return
    n = s.get('sched_tries') or [today, 0]
    if n[0] != today:
        n = [today, 0]
    if n[1] >= SCHED_TRIES:
        return
    s['sched_tries'] = [today, n[1] + 1]
    tado.save_state(s)
    await tado_sched(s, today, s['sched_left'])


def tado_post(host, path, body, s, today):
    # one JSON POST to tado (a schedule): counted first, as tado_get does; the login renewed once if refused. Never sent
    # again otherwise: a write tado may have taken. -> status (200/204), else Limit / OSError
    tado.spend(s, today)
    tado.save_state(s)
    gc.collect()
    st, b = tado_call(tado.req, host, 'POST', path, body, tado_token(), 25, 4000, 'application/json')
    if st == 401:
        tado_st['tok'] = None
        tado.spend(s, today)
        tado.save_state(s)
        st, b = tado_call(tado.req, host, 'POST', path, body, tado_token(), 25, 4000, 'application/json')
    if st == 429:
        raise tado.Limit('tado says too many requests today: try again tomorrow')
    if st not in (200, 204):
        raise OSError('tado said %d%s' % (st, (': ' + b[:120].decode('utf-8', 'replace')) if b else ''))
    return st


_sedit = {0: 0}  # room -> the count (key 0) when its schedule was last written from the page: tado_sched never puts an
#                 older read over it (a count, not the clock: the clock can be set back by NTP meanwhile)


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


class SchedError(OSError):
    # a schedule write that failed part-way: .schedule what tado has now (read back), or None (not known: the page drops its copy)
    def __init__(self, msg, schedule=None):
        super().__init__(msg)  # (MicroPython: OSError has no __init__ to call by name; checked on the Pico)
        self.schedule = schedule


def _sched_drop(room):
    _sedit[0] += 1
    _sedit[room] = _sedit[0]
    # one room's kept schedule forgotten: written but not read back, so the copy here may be stale (read again shows it)
    try:
        tado.sched_put(room, None)
    except (OSError, ValueError):
        pass


DAY3 = {'MONDAY': 'Mon', 'TUESDAY': 'Tue', 'WEDNESDAY': 'Wed', 'THURSDAY': 'Thu', 'FRIDAY': 'Fri', 'SATURDAY': 'Sat', 'SUNDAY': 'Sun'}


TURN_WAIT_S = 20


async def tado_turn():
    # tado's busy mark for a page's request (a schedule changed, rooms read again): never two of tado's secure
    # connections at once (the night's read, the hours fill, the retry hold it; pending: a login being polled). Waits
    # up to TURN_WAIT_S for it, then refuses; taken with no await between the look and the taking. Released by the
    # caller (tado_st['busy'] = False in its finally).
    t0 = time.ticks_ms()
    while tado_st['busy'] or tado_st.get('pending'):
        if time.ticks_diff(time.ticks_ms(), t0) >= TURN_WAIT_S * 1000:
            raise OSError('the Pico is talking to tado just now: try again in a minute')
        await asyncio.sleep(0.5)
    tado_st['busy'] = True


async def tado_sched_set(room, days, blocks):
    # tado's turn first, then everything (the state loaded after it: one loaded before a wait would be saved back over
    # what the night's work counted meanwhile)
    await tado_turn()
    try:
        return await _sched_set(room, days, blocks)
    finally:
        tado_st['busy'] = False


async def _sched_set(room, days, blocks):
    """Write one room's schedule for the days given (the same blocks each day), then read the room's schedule back and
    keep it (sched.json), so the page shows what tado now has. Everything is checked before the first request. ->
    {'schedule': the room's schedule as sched_parse gives it, or None if it couldn't be read back (the page then says
    so, never "saved" over an old copy)}. A failure part-way says which days tado has (by the read back, where there is
    one: a write whose answer was lost may have been taken) and which weren't sent."""
    s = tado.load_state()
    if not s.get('home') or s.get('gen') != 'x':
        raise OSError('schedules can be changed here with tado X only')
    room = str(room)
    if room not in (s.get('names') or {}):
        raise ValueError('no such room')
    days = [d for d in tado.WEEK if d in (days or ())]  # (in week order, each once)
    if not days:
        raise ValueError('choose at least one day')
    bodies = [(d, tado.sched_day_body(d, blocks)) for d in days]
    want = [[b[0], b[1], float(b[2])] for b in blocks]
    today = weather.day_of(time.time())
    left = tado.budget(s) - (s['used'][1] if s['used'][0] == today else 0)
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


async def tado_sched_read(rooms):
    await tado_turn()  # (first, the state loaded after it: as tado_sched_set)
    try:
        return await _sched_read(rooms)
    finally:
        tado_st['busy'] = False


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
    left = tado.budget(s) - (s['used'][1] if s['used'][0] == today else 0)
    if left < len(rooms) + 1:
        raise OSError("tado's allowance for today is used up (%d left, %d needed): try again tomorrow" % (max(0, left), len(rooms) + 1))
    saved, bad, why = await tado_sched(s, today, rooms, True)  # (tado's busy mark held by the caller)
    if not saved:
        raise OSError(why or (bad[0] if bad else 'nothing read'))
    return {'read': saved, 'not': bad}


async def tado_kinds(s, today):
    # what each room is run by (wall thermostat, free-standing sensor, radiator valves), once a week: one request; kept
    # in the schedules' file as '_kinds' for the Rooms page (a room's calls read differently by its kind)
    if today - (s.get('kinds_at') or 0) < 7 or s.get('gen') != 'x':
        return
    if tado.budget(s) - (s['used'][1] if s['used'][0] == today else 0) < 10:
        return
    s['kinds_at'] = today  # (tried this week, whatever comes of it)
    tado.save_state(s)
    await web_quiet()
    try:
        k = tado.kinds_parse(tado_get(tado.HOPS, '/homes/%d/roomsAndDevices' % s['home'], s, today))
    except tado.Limit:
        raise
    except Exception as ex:
        print('tado kinds', repr(ex))
        return
    if not k:
        return
    try:
        tado.sched_put('_kinds', k)  # (into the schedules' file, the rooms copied over as they are: never wiped)
    except (OSError, ValueError) as ex:
        print('tado kinds not kept in the schedules', repr(ex))
    tado.kinds_keep(k)  # (on its own too: the Rooms list asks for just this)


async def tado_now():
    # each room now (one request for them all): hourly on tado's free allowance, every 15 minutes on a bigger one
    s = tado.load_state()
    if not s.get('home') or s.get('gen') != 'x':
        return
    today = weather.day_of(time.time())
    every = now_every(s)
    last = max((tado_st.get('now') or (0,))[0], tado_st.get('now_try') or 0)
    if time.time() - last < every:
        return
    if tado.budget(s) - (s['used'][1] if s['used'][0] == today else 0) < 5:
        return
    tried, tado_st['now_try'] = tado_st.get('now_try'), int(time.time())  # (the attempt counts: one that fails waits a whole
    await web_quiet()                      # period, as one that works; the readings keep the time tado gave them)
    if tado_st['busy']:  # (a page's schedule read began meanwhile: its turn; this one again at the next look)
        tado_st['now_try'] = tried
        return
    rooms = await tado_rooms(s, today)
    now_keep((int(time.time()), tado.now_parse(rooms)))


async def tado_task():
    t_end, tried = time.ticks_add(time.ticks_ms(), 60000), False
    while time.ticks_diff(t_end, time.ticks_ms()) > 0:  # (a minute before the first fetch; meanwhile each room as tado
        if not tried and time.time() > 1.7e9:           # said before the restart, read back once, as soon as the clock
            tried = True                                # is set: its age can't be told before; on the Pico the clock
            now_load()                                  # came ~20 s in, 2026-12-06)
        await asyncio.sleep(1)
    try:
        tado.kinds_file()  # (once: the rooms' kinds on their own, from where an older version kept them)
        gc.collect()
    except Exception as ex:
        print('tado kinds file', repr(ex))
    try:
        got = await tado.migrate()  # (at start too: the page reads the new files, so they're made straight away, not at 2 am)
        if got:
            print('tado files converted', got)
    except Exception as ex:
        print('tado convert', repr(ex))
    while True:
        try:
            p = tado_st['pending']
            if p and wlan.isconnected():
                if time.time() > p['until']:
                    tado_st.update(pending=None, err='the tado login ran out of time: connect again')
                elif time.time() >= p.get('next', 0):
                    p['next'] = time.time() + p['every']
                    try:
                        j = tado_call(tado.poll, p['device'])
                    except tado.Expired as ex:
                        tado_st.update(pending=None, err=str(ex))
                        j = None
                    if j:
                        cfg['tado'] = {'rt': j['refresh_token']}
                        save_cfg(cfg)
                        s = tado.load_state()
                        s['fresh'] = True  # (kept on file: a restart before the first read still looks the home up again)
                        tado.save_state(s)
                        tado_st.update(pending=None, err=None, ran=None,
                                       tok=(j['access_token'], time.time() + int(j.get('expires_in') or 600) - 60))
            c = cfg.get('tado') or {}
            now = time.time()
            today = weather.day_of(now)
            if c.get('rt') and not tado_st['pending'] and not tado_st['busy'] and wlan.isconnected() and now > 1.7e9 and tado_st['ran'] is not None:
                try:
                    await tado_now()
                except Exception as ex:  # (never logged out over a 'now' reading: the night's run says if the login's gone)
                    print('tado now', repr(ex))
                if tado_st.get('hours_day') != today:
                    tado_st['hours_day'], tado_st['hours_left'] = today, True  # (a new day: a new budget, look again)
                if tado_st['hours_left'] and not tado_st['busy'] and fill_hour(now) and now - (tado_st.get('hours_at') or 0) >= HOURS_FILL_EVERY:  # (busy again: a page's read may have
                    # started while tado_now waited for the pages to go quiet; never two of tado's at once, never its busy mark cleared under it)
                    tado_st['hours_at'] = now  # (each room's hours for older days, a few at a time while any are left)
                    hs = tado.load_state()
                    if hs.get('home') and hs.get('gen') and tado.budget(hs) >= 1000:  # (V3+ homes too: the same day reports)
                        tado_st['busy'] = True
                        sess = None
                        try:
                            sess = tado.Session(tado.API)
                            tado_st['hours_left'] = await tado_hours_fill(hs, today, sess) != 'done'  # ('wait': looked at again in 20 minutes, no requests made)
                        except tado.Limit:
                            tado_st['hours_left'] = False  # (the day's allowance gone: tomorrow, by the daily reset)
                        except Exception as ex:
                            print('tado hours', repr(ex))
                        finally:
                            if sess:
                                sess.close()
                            tlsres.take()
                            tado_st['busy'] = False
            if c.get('rt') and not tado_st['pending'] and not tado_st['busy'] and wlan.isconnected() and now > 1.7e9 and tado_st['ran'] == today:
                tado_st['busy'] = True
                try:
                    await tado_sched_retry(today)
                except Exception as ex:
                    print('tado schedule again', repr(ex))
                finally:
                    tado_st['busy'] = False
            if (c.get('rt') and not tado_st['pending'] and not tado_st['busy'] and wlan.isconnected() and now > 1.7e9 and tado_st['ran'] != today
                    and (time.gmtime(now)[3] >= 2 or tado_st['ran'] is None or tado_st.get('again'))
                    and now >= (tado_st.get('again') or 0)):
                tado_st['ran'] = today  # (once a day, from 2 am; and straight after connecting)
                tado_st['again'] = None  # (a retry due: taken now, whatever the hour)
                tado_st['busy'] = True  # (its fetches are marked 'internet fetch': with_room)
                try:
                    await tado_fetch()
                    tado_st.update(err=None, at=time.time(), where=None)
                except tado.Expired as ex:
                    cfg['tado'] = {}
                    save_cfg(cfg)
                    tado_st['err'] = str(ex)
                except Exception as ex:
                    tries = tado_st.get('tries') or [today, 0]
                    tries = [today, tries[1] + 1 if tries[0] == today else 1]
                    tado_st['tries'] = tries
                    soon = not isinstance(ex, tado.Limit) and tries[1] < 6  # (short of memory, a dropped connection: again in
                    if soon:                                                 # 15 minutes, carrying on where it stopped)
                        tado_st['ran'] = today - 1
                        tado_st['again'] = now + 900
                    later = ' in 15 minutes' if soon else ' tonight, from 2 am'
                    tado_st['err'] = ('the monitor ran short of memory reading tado: it tries again' + later
                                      if is_oom(ex) else str(ex) if isinstance(ex, tado.Limit)
                                      else (str(ex) or repr(ex)) + ' (it tries again' + later + ')')
                    print('tado', repr(ex))
                    m = tado_st.get('mem') or (None, None)
                    tado_st['where'] = '%s (%s free before %s)' % (where(ex), m[0], m[1])
                finally:
                    tado_st['busy'] = False
                    gc.collect()
        except Exception as ex:
            print('tado task', repr(ex))
        if not tado_st['busy']:
            tlsres.take()  # (once a minute: the block held for TLS back, once a hole for it has come free)
        await asyncio.sleep(2 if tado_st['pending'] else 60)
