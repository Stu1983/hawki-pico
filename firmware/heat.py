"""The house's heating: the boiler run time (boiler.py: Home Assistant) and tado (tado.py) - their background tasks,
settings, views and the help the /api/boiler and /api/tado routes need. Moved out of core.py in v1.3.61: every file
an update sends must stay under 200 KB (updater.parse), and core.py had reached it.

core.py calls bind(globals()) before using anything here: the few things this needs from it (the settings, the
Wi-Fi, the "wait until no page is loading" helper...) are then the very same objects (core.py sets each once, at
start, and never replaces them). Runs on MicroPython (the Pico) only.
"""
import asyncio, gc, json, os, sys, time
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
                  'days': tado.done_n(s), 'used': tado.used(s, today) if time.time() > 1.7e9 else None,  # (clock not set yet: not known)
                  'budget': tado.budget(s),
                  'quota': (s.get('quota') or [None])[0], 'now_every': now_every(s), 'sched_every': sched_every(s),
                  'sched_err': s.get('sched_err'),
                  'filling': on and bool(tado.plan(dict(s, used=[today, 0]), today, len(s.get('names') or {}) or 1)[1:])}
        _tv[0] = key if tado.SGEN[0] == key[0] else None
    v = {'on': on, 'pending': p and {'code': p['code'], 'link': p['link'], 'until': p['until']},
         'err': tado_st['err'], 'where': tado_st.get('where'), 'at': tado_st['at'], 'busy': tado_st['busy']}
    v.update(_tv[1])
    u = v['used']  # (v1.3.191: when the next 'now' reading may come, paced as tado_now paces it - None: none left today)
    left = None if u is None else v['budget'] - u - NOW_KEEP
    v['now_gap'] = None if left is None or left <= 0 else int(max(v['now_every'], (weather.D2000 + (today + 1) * 86400 - time.time()) / left))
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
        tado.QUOTA[1] = tado.QUOTA[2] = None  # (as tado_get does: pre() reads the reply's own into it, quota_keep keeps them)
        make_room()
        ph_on(6)
        try:
            await sess.pre(path, t[0])
        finally:
            ph_off(6)
            x = getattr(sess, 'xh', 0)  # (asked again before the reply that came: counted first, so the count kept with
            if x:                       # what it says is right - else it came off what tado said twice, Codex 2026-12-08)
                s['used'][1] += x
                sess.extra -= x
            quota_keep(s)  # (what its reply said, if one came, kept now with the count it belongs to; then cleared: a later
            tado.QUOTA[1] = None  # request's reply, or none, says the next - never this one again with a later count, which
            _extra(s, sess)  # gave back that request; its refill time stays for a 429's own message. asked more than once:
                             # counted now, whatever
        await asyncio.sleep(NIGHT_GAP)  # becomes of the rest)
        t = tado_st.get('tok')
        if sess.ready is not None and not (t and time.time() + 40 < t[1]):  # (the login about to be renewed: tado_get
            sess.close()  # would shut it for that (its 30 s), the reply with it - done here first (10 s more, so it never
        if sess.ready is None:  # does after) so the plain way's request below is checked like any other, Codex)  # (no reply to hand over - pre() failed, or the connection was shut meanwhile and the reply
            _extra(s, sess)     # with it: the plain way asks again. never past the budget, nor after tado said none are
            try:                # left: a 429 whose body then failed was asked again at once, Codex 2026-12-08)
                tado.may(s, today, 0)
            except tado.Limit:
                tado.unsent(s)  # (its count given back: it isn't sent)
                raise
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


def quota_keep(s):
    # tado's allowance and what's left, from the reply just had: the budget follows the allowance, and spend() looks at
    # what's left (with when tado says its day starts again, only given when it's all but used up). Nothing kept when no
    # reply came (tado_get clears the count first). [allowance, left, when, starts again at or None]
    q = tado.QUOTA
    q0 = q[0] or (s.get('quota') or [None])[0]  # (a reply without the policy header: the allowance known before - its
    if q0 and q[1] is not None:                 # count of what's left was dropped, Codex 2026-12-08)
        now = int(time.time())
        s['quota'] = [q0, q[1], now, now + min(q[2], 86400) if q[2] is not None else None, list(s['used'])]  # (never more
        tado.save_state(s)  # than its own day ahead; the count here when tado said it: the ones since come off it, tado._qheld)


def tado_sent(s, call):
    # call(token): one request to tado, counted already. Given back if it never left (no login renewed, no address,
    # no connection: tado.NotSent) - a failure before sending used up the day's budget for nothing (Codex 2026-12-08)
    try:
        tk = tado_token()
    except Exception:
        tado.unsent(s)
        raise
    try:
        return call(tk)
    except tado.NotSent:
        tado.unsent(s)
        raise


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
    if not spent:  # (this reply's own count only: none kept from an earlier reply if no reply comes. spent: fetched ahead by
        tado.QUOTA[1] = tado.QUOTA[2] = None  # tado_get_q, which cleared it before - pre() has read this reply's already)
    try:
        try:
            r = tado_sent(s, lambda tk: tado_call(fn, host, path, tk))
        except tado.Expired:
            tado_st['tok'] = None  # (renewed once, then asked again)
            if sess:
                sess.close()
            _extra(s, sess)  # (asked again before the refusal came: counted first, so the count kept with it is right, Codex)
            quota_keep(s)  # (what the refusal said of tado's allowance, before the retry is counted against it)
            tado.QUOTA[1] = tado.QUOTA[2] = None
            tado.spend(s, today)
            tado.save_state(s)
            r = tado_sent(s, lambda tk: tado_call(fn, host, path, tk))
    finally:
        _extra(s, sess)  # (asked again after tado closed an idle connection: it may have counted the first too)
        quota_keep(s)  # (in the finally: a 429's own count and refill time are kept too - v1.3.192)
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
        if tado.budget(s) - tado.used(s, today) < per + 20:  # (some kept for the day's 'now' readings)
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
        if tado.budget(s) - tado.used(s, today) < per + 50:  # (some kept for the day's 'now' readings)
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


NOW_KEEP = 5  # requests a day the 'now' readings never take (a page's request, a login renewed)


def now_gap(s, now, today):
    # seconds until the next 'now' reading: now_every, or longer when the requests left today wouldn't last to the day's
    # end (UTC midnight, when the count starts again) at that rate - spread over the rest of the day, never stopping
    # early (v1.3.191: on tado's free 100 a day, the night's day reports and the week's schedules left too few for the
    # rest of that day, and the readings stopped in the evening; on the big allowance, the night's hours fill left ~63
    # for ~72 readings). None: none left to spend.
    left = tado.budget(s) - tado.used(s, today) - NOW_KEEP
    if left <= 0:
        return None
    return max(now_every(s), (weather.D2000 + (today + 1) * 86400 - now) / left)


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
    if not rooms or not user and tado.budget(s) - tado.used(s, today) < len(rooms) + 10:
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


_sedit = {0: 0}  # room -> the count (key 0) when its schedule was last written from the page: tado_sched never puts an
#                 older read over it (a count, not the clock: the clock can be set back by NTP meanwhile)


class SchedError(OSError):
    # a schedule write that failed part-way: .schedule what tado has now (read back), or None (not known: the page drops its copy)
    def __init__(self, msg, schedule=None):
        super().__init__(msg)  # (MicroPython: OSError has no __init__ to call by name; checked on the Pico)
        self.schedule = schedule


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


def _sched_mod():
    # schededit.py (v1.3.188): a schedule's change from the page, and the rooms' schedules read again now. Loaded only
    # for those (tado's busy mark held: never two at once) and let go after (the callers' finally): 3.4 KB of the heap
    # otherwise held for good. The names it needs from here are bound in, the very same objects.
    import schededit
    schededit.bind(globals())
    return schededit


async def tado_sched_set(room, days, blocks, was=None):
    # tado's turn first, then everything (the state loaded after it: one loaded before a wait would be saved back over
    # what the night's work counted meanwhile)
    await tado_turn()
    try:
        return await _sched_mod()._sched_set(room, days, blocks, was)
    finally:
        sys.modules.pop('schededit', None)
        tado_st['busy'] = False


async def tado_sched_read(rooms):
    await tado_turn()  # (first, the state loaded after it: as tado_sched_set)
    try:
        return await _sched_mod()._sched_read(rooms)
    finally:
        sys.modules.pop('schededit', None)
        tado_st['busy'] = False


def _boost_mod():
    # boost.py (v1.3.193): boost groups - kept, boosted, handed back to their schedules. Loaded only for those and let go
    # after (the callers' finally), as schededit; the names it needs from here bound in, the very same objects.
    import boost
    boost.bind(globals())
    return boost


async def tado_boost(op, i, t=None, m=None, n=None, r=None, h=None):
    await tado_turn()  # (tado's turn first, the state loaded after it: as tado_sched_set)
    try:
        return await _boost_mod().run(op, i, t, m, n, r, h)
    finally:
        sys.modules.pop('boost', None)
        tado_st['busy'] = False


def boost_groups(gs=None, h=None, v=None):
    # the boost groups (None), or the page's groups checked and kept (h, v: the home and save count the page saw) ->
    # {'groups', 'h', 'v'} as kept. No request to tado.
    try:
        b = _boost_mod()
        if gs is None:
            h, v, gs = b.state()
        else:
            gs, v = b.save(gs, h, v)
            h = b.state()[0]
        return {'groups': gs, 'h': h, 'v': v}
    finally:
        sys.modules.pop('boost', None)


async def tado_kinds(s, today):
    # what each room is run by (wall thermostat, free-standing sensor, radiator valves), once a week: one request; kept
    # in the schedules' file as '_kinds' for the Rooms page (a room's calls read differently by its kind)
    if today - (s.get('kinds_at') or 0) < 7 or s.get('gen') != 'x':
        return
    if tado.budget(s) - tado.used(s, today) < 10:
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
    now = time.time()
    today = weather.day_of(now)
    every = now_gap(s, now, today)
    if every is None:
        return
    last = max((tado_st.get('now') or (0,))[0], tado_st.get('now_try') or 0)
    if now - last < every:
        return
    tried, tado_st['now_try'] = tado_st.get('now_try'), int(time.time())  # (the attempt counts: one that fails waits a whole
    await web_quiet()                      # period, as one that works; the readings keep the time tado gave them)
    if tado_st['busy']:  # (a page's schedule read began meanwhile: its turn; this one again at the next look)
        tado_st['now_try'] = tried
        return
    rooms = await tado_rooms(s, today)
    now_keep((int(time.time()), tado.now_parse(rooms)))


def night_again(ex, now):
    # the night's run refused for tado's allowance, and tado gave the time its day starts again (RateLimit t=): its day
    # isn't midnight UTC, so waiting for the next night could lose a whole night's reads - run again just after it
    # (v1.3.192). -> that time, or None (another failure, no time given, or one already past)
    if not isinstance(ex, tado.Limit):
        return None
    q = tado.load_state().get('quota') or []
    return q[3] + 60 if len(q) > 3 and q[3] and now < q[3] <= now + 86400 else None  # (never more than tado's day ahead)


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
                    at = night_again(ex, now)
                    if at:
                        tado_st['ran'], tado_st['again'] = today - 1, at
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
