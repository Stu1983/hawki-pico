"""The app's background services: outside temperatures (Open-Meteo, weather.py), oil prices (price.py), the online
backup for support (share.py) and Home Assistant over MQTT (mqtt.py): their tasks, settings and views. Moved out of
core.py in v1.3.76 (as heat.py was in v1.3.61): every file an update sends must stay under 200 KB, and core.py was at
186 KB.

core.py calls bind(globals()) once everything these use exists, then imports what it needs from here: the few things
this needs from core.py are then the very same objects (core.py sets each once and never replaces it). Runs on
MicroPython (the Pico) only.
"""
import asyncio, gc, json, os, struct, time

VERSION = battlog = binascii = boiler = cfg = curve = free_bytes = hist_name = installing = mono_s = mqtt = num = ph_off = ph_on = phased = price = rm = save_cfg = state = tado = tank_view = wd_hold = weather = web_quiet = with_room = wlan = None  # (from core.py: bind)
share_step = None  # (bind: _share_step, marked as step 8)


def bind(g):
    for k in ('VERSION', 'battlog', 'binascii', 'boiler', 'cfg', 'curve', 'free_bytes', 'hist_name', 'installing', 'mono_s', 'mqtt', 'num', 'ph_off', 'ph_on', 'phased', 'price', 'rm', 'save_cfg', 'state', 'tado', 'tank_view', 'wd_hold', 'weather', 'web_quiet', 'with_room', 'wlan'):
        globals()[k] = g[k]
    globals()['share_step'] = g['phased'](8, True)(_share_step)  # (marked 'online backup' while it runs: a freeze then says so)


# ---------- outside temperature (Open-Meteo), to compare use with the weather ----------
wx_state = {'done': None, 'errs': {}, 'fat': 0, 'norm': None, 'norm_y': None, 'normw': None}  # day the history was last
# brought up to date; the last error of each part; when the forecast was last fetched; the usual degree days
# for each month and the year they were worked out for (norm_y set once all 10 years are in)


wx_back = {}  # part -> [mono_s() of the next try, wait]: a part that fails waits 20 min, doubling to 6 h


def wx_err(part, ex):
    if ex is None:
        wx_state['errs'].pop(part, None)
        wx_back.pop(part, None)
    else:
        wx_state['errs'][part] = str(ex) or repr(ex)
        print('weather', part, ex)
        b = wx_back.get(part) or [0, 600]
        b[1] = min(6 * 3600, b[1] * 2)
        b[0] = mono_s() + b[1]
        wx_back[part] = b


WX_KEPT = 'wxst.json'  # when the weather was last brought up to date, kept through a restart


def wx_kept_load(now, today):
    """What a restart would otherwise forget: the day the history was last brought up to date and when the forecast was
    last fetched, so they aren't fetched again straight after every restart. Each fetch opens a secure connection to
    Open-Meteo, which takes the Pico ~9 s (measured, v1.3.112: three 384-bit signature checks on its certificates), every
    page waiting meanwhile. Only what makes sense is taken: nothing from the future (a clock that was wrong)."""
    try:
        with open(WX_KEPT) as f:
            k = json.load(f)
        d, t = k.get('done'), k.get('fat')
    except (OSError, ValueError, AttributeError):
        return
    if isinstance(d, int) and d <= today and wx_state['done'] is None:
        wx_state['done'] = d
    if isinstance(t, (int, float)) and 0 < t <= now and not wx_state['fat']:
        wx_state['fat'] = t


def wx_kept_save():
    try:
        with open(WX_KEPT + '.tmp', 'w') as f:
            json.dump({'done': wx_state['done'], 'fat': int(wx_state['fat'] or 0)}, f)
        os.rename(WX_KEPT + '.tmp', WX_KEPT)
    except OSError as ex:
        print('weather kept', ex)


def wx_due(part):
    b = wx_back.get(part)
    return b is None or mono_s() >= b[0]


def wx_view():
    w = cfg.get('wx') or {}
    e = wx_state['errs']
    return {'name': w.get('name'), 'lat': w.get('lat'), 'lon': w.get('lon'),
            'err': '; '.join('%s: %s' % (k, e[k]) for k in sorted(e)) or None, 'norm': wx_state['norm'], 'normw': wx_state['normw']}


def set_location(b):
    if b.get('clear'):
        cfg.pop('wx', None)
    else:
        name = ''.join(c for c in str(b.get('name') or '') if ' ' <= c and c != '\x7f')[:60]
        cfg['wx'] = {'lat': num(b.get('lat'), -90, 90), 'lon': num(b.get('lon'), -180, 180), 'name': name}
    for f in (weather.FILE, weather.FFILE, weather.NFILE, weather.WFILE, weather.FWFILE, WX_KEPT):
        rm(f)  # a new place (or none): its history, forecast and usual weather are fetched afresh
    wx_state['done'] = None
    wx_state['errs'] = {}
    wx_back.clear()  # (a new place starts without the old one's waiting after failures)
    wx_state['fat'] = 0
    wx_state['norm'] = None
    wx_state['norm_y'] = None
    wx_state['normw'] = None
    save_cfg(cfg)


def first_heat():
    # the burner's first day (UTC days since 2000), or None: its hours reach back before the tank's first reading (from Home
    # Assistant's history), and their weather lets the page put that time, last spring say, to the weather it really had
    # (v1.3.212). Read afresh each archive pass (once a day once the weather is filled in; the file read through, 0.24 s on
    # Stu's 293 days), as the burner's back-fill keeps reaching further back. A record years old still only pulls the weather
    # back 10 years, as the tanks' readings do. And tado's house hours, which can reach further back again (Stu's from
    # 30 Sep 2025, the burner's from 18 Feb 2026: last winter, for the page to put to its weather; 0.28 s, v1.3.218).
    best = None
    for m in (boiler, tado):
        try:
            d = m.first_day() if m else None
        except Exception as ex:
            print('first_heat', repr(ex))
            d = None
        if d is not None and (best is None or d < best):
            best = d
    return best


def first_reading():
    # the oldest saved reading across the tanks, or the burner's first day if earlier (the weather is filled in back to here)
    best = None
    for mac in cfg['tanks']:
        try:
            with open(hist_name(mac), 'rb') as f:
                b = f.read(6)
            if len(b) == 6:
                t = struct.unpack('<IH', b)[0]
                best = t if best is None or t < best else best
        except OSError:
            pass
    d = first_heat()
    if d is not None:
        t = 946684800 + d * 86400  # (days since 2000-01-01 UTC, as weather.day_of counts them)
        best = t if best is None or t < best else best
    return best


async def weather_task():
    # Three parts, each with its own error so one failing can't hold up the others:
    #  archive: once a day (and soon after a location is set), fill in any missing days back to the first
    #           reading and refresh the last 10 (recent figures settle). ~9 KB a year per request.
    #  forecast: every 6 hours, the next 16 days (they drive the start of the oil forecast).
    #  normals: the usual weather for each month, one full year a request, the last 10 years, once per place.
    for _ in range(18):  # the saved averages count as soon as the clock is set after a restart, not after
        w = cfg.get('wx')  # the first round of fetching
        if w and wx_state['norm'] is None and time.time() > 1.7e9:
            try:
                nm = weather.norm_load(w['lat'], w['lon'])
                wx_state['norm'] = weather.norm_view(nm, time.gmtime()[0])
                wx_state['normw'] = weather.norm_wind(nm, time.gmtime()[0])
                nm = None
            except Exception as ex:
                print('weather normals', ex)
                break
        await asyncio.sleep(5)
    kept = False
    while True:
        w = cfg.get('wx')
        now = time.time()
        today = weather.day_of(now)
        yr = time.gmtime(now)[0]
        ready = w and now > 1.7e9 and wlan.isconnected()
        if not kept and now > 1.7e9:
            kept = True
            wx_kept_load(now, today)  # (once the clock is right: what was fetched before this restart)
        if wx_state['fat'] and wx_state['fat'] > now:
            wx_state['fat'] = 0  # (the clock went back since: a mark from the future would hold the forecast up)
        if wx_state['done'] is not None and wx_state['done'] > today:
            wx_state['done'] = None
        if ready and wx_state['done'] != today and wx_due('archive'):
            have = None
            try:
                have, hw = weather.load(), weather.load_w()
                await web_quiet()  # (first_reading reads the burner's hours file through, 0.24 s on Stu's: not while a page loads, Codex)
                first = first_reading()
                d0 = weather.day_of(first) if first else today - 30
                todo = weather.plan(have, max(d0, today - 3650), today, wind=hw)  # (days from before the wind was kept: again)
                for a, b in todo[:6]:  # at most 6 requests a go; the rest 10 minutes later
                    await web_quiet()
                    if cfg.get('wx') is not w:
                        break  # the location changed (or weather was switched off) while waiting
                    got, gw = with_room(weather.fetch, w['lat'], w['lon'], a, b, 25, True)
                    if cfg.get('wx') is not w:
                        break  # the location changed meanwhile: drop this
                    weather.fill(have, got, a, b)
                    weather.fill(hw, gw, a, b)
                    weather.save(have)  # keep each batch, so an error later loses nothing
                    weather.save_w(hw)
                    await asyncio.sleep(1)
                if cfg.get('wx') is w and len(todo) <= 6:
                    wx_state['done'] = today
                    wx_kept_save()
                wx_err('archive', None)
            except Exception as ex:
                wx_err('archive', ex)
            have = got = hw = gw = None
            gc.collect()
        if ready and cfg.get('wx') is w and time.time() - wx_state['fat'] > 6 * 3600 and wx_due('forecast'):
            try:
                await web_quiet()
                got = with_room(weather.forecast, w['lat'], w['lon']) if cfg.get('wx') is w else None
                if cfg.get('wx') is w and got and got[0]:
                    weather.save(got[0], weather.FFILE)
                    weather.save_w(got[1], weather.FWFILE)  # (replaced whole, as the temperatures: the page takes a day's wind from where it took its temperature)
                    wx_state['fat'] = time.time()
                    wx_kept_save()
                wx_err('forecast', None)
            except Exception as ex:
                wx_err('forecast', ex)
            got = None
            gc.collect()
        if ready and cfg.get('wx') is w and (wx_state['norm_y'] != yr or wx_state['norm'] is None or wx_state['normw'] is None) and wx_due('normals'):
            nm = None
            try:
                nm = weather.norm_load(w['lat'], w['lon'])
                wx_state['norm'] = weather.norm_view(nm, yr)  # what's saved counts now, even if a fetch fails
                wx_state['normw'] = weather.norm_wind(nm, yr)
                for _ in range(2):
                    y = weather.norm_next(nm, yr)
                    if y is None:
                        break
                    await web_quiet()
                    if cfg.get('wx') is not w:
                        break
                    got, gw = with_room(weather.fetch, w['lat'], w['lon'], weather._day('%d-01-01' % y), weather._day('%d-12-31' % y), 25, True)
                    if cfg.get('wx') is not w:
                        break
                    weather.norm_save(weather.norm_add(nm, y, got, yr, gw))
                    gw = None
                    await asyncio.sleep(1)
                if cfg.get('wx') is w:
                    wx_state['norm'] = weather.norm_view(nm, yr)  # re-worked each year, so old years drop out
                    wx_state['normw'] = weather.norm_wind(nm, yr)
                    wx_state['norm_y'] = yr if weather.norm_next(nm, yr) is None else None  # all 10 years in: nothing more until next year
                wx_err('normals', None)
            except Exception as ex:
                wx_err('normals', ex)
            nm = got = None
            gc.collect()
        await asyncio.sleep(600)


# ---------- oil prices (cheapestoil.co.uk, Northern Ireland) ----------
# ---------- share for support (share.py) ----------
# cfg['share'] = {'on', 'id', 'key', 'at' (last upload), 'inv' (the invite code, sent with each upload)};
# cfg['share_del'] = [{'id', 'key', 'host'}]: uploads still to delete (turned off). A new ID each time it's turned on.
# cfg['share_host']: another backup server (someone's own); else share.HOST.
SHARE_HOST = 'hawki-share.northcoast.workers.dev'  # (share.HOST, kept here too: the state asks for it every poll)
SHARE_FILE = 'share.up'  # (share.FILE: the clean-up after a backup never loads share.py just to name it)
SHARE_RFILE = 'shr.up'  # (share.RFILE, the rooms' upload: likewise)


class _Share:
    # share.py loaded only while it's used (a backup, 3 a day; turning it on): 4.1 KB of the heap otherwise (v1.3.172,
    # measured on the Pico), dropped again after (share_done)
    HOST, FILE, RFILE = SHARE_HOST, SHARE_FILE, SHARE_RFILE

    def __getattr__(self, name):
        import share as m
        return getattr(m, name)


share = _Share()


def share_done():
    import sys
    sys.modules.pop('share', None)
    sys.modules.pop('notify', None)  # (share.py borrows notify's TLS context: let go with it, v1.3.173)


share_state = {'err': None, 'derr': None, 'size': None, 'want': False, 'next': 0, 'gap': 1800, 'dnext': 0, 'dgap': 1800, 'busy': False,
               'rerr': None, 'rsize': None, 'rwant': False, 'rnext': 0, 'rgap': 1800}  # (r: the rooms' upload, once a day)


def share_host():
    return cfg.get('share_host') or share.HOST


def ok_host(h):  # a plain host name: letters, digits, dots, dashes
    h = str(h or '').strip().lower()
    if h.startswith('https://'):
        h = h[8:]
    h = h.rstrip('/')
    parts = h.split('.')
    return h if len(h) <= 100 and len(parts) > 1 and all(p and len(p) < 64 and p[0] != '-' and p[-1] != '-' and all(c.isalpha() or c.isdigit() or c == '-' for c in p)
                                                         for p in parts) else None


def share_view():
    sh = cfg.get('share') or {}
    return {'on': bool(sh.get('on')), 'id': sh.get('id') if sh.get('on') else None, 'at': sh.get('at') or None,
            'err': share_state['err'], 'derr': share_state['derr'], 'busy': share_state['busy'] or share_state['want'] and not share_state['err'], 'host': share_host() or None,
            'deleting': bool(share_dels()), 'own_host': bool(cfg.get('share_host')), 'rat': sh.get('rat') or None, 'rerr': share_state['rerr']}


def set_share(b):
    sh = cfg.get('share') or {}
    if 'host' in b and not sh.get('on'):  # (only while off: an ID belongs to its server)
        h = ok_host(b['host']) if b['host'] else ''
        if h is None:
            raise ValueError('that doesn\'t look like a server name')
        if h and h != share.HOST:
            cfg['share_host'] = h
        else:
            cfg.pop('share_host', None)
    elif b.get('on') is True and not sh.get('on'):
        cfg['share'] = {'on': True, 'id': share.new_id(), 'key': share.new_key(), 'at': 0,
                        'inv': ''.join(c for c in str(b.get('invite') or '') if c.isalpha() or c.isdigit())[:64]}  # (as the server compares them)
        share_done()
        share_state['want'] = share_state['rwant'] = True
    elif b.get('on') is False and sh.get('on'):
        cfg['share_del'] = share_dels() + [{'id': sh['id'], 'key': sh['key'], 'host': share_host()}]  # (deleted in the background)
        cfg['share'] = {'on': False}
        share_state['want'] = share_state['rwant'] = False
    elif b.get('now') and sh.get('on'):
        share_state['want'] = share_state['rwant'] = True
    else:
        return share_view()
    share_state['err'] = share_state['rerr'] = None
    share_state['next'] = share_state['dnext'] = share_state['rnext'] = 0  # (the rooms too: "Back up now" after
    share_state['gap'] = share_state['rgap'] = 1800  # a rooms failure tries them now, not hours later, Codex)
    save_cfg(cfg)
    return share_view()


def share_dels():
    d = cfg.get('share_del')
    return [d] if isinstance(d, dict) else list(d or [])


SHARE_EVERY = 8 * 3600  # three backups a day


def share_due(sh, now):
    # every 8 hours, at this Pico's own times (from its key: Picos spread over the day, never two in one period)
    try:
        slot = int(sh['key'][:8], 16) % SHARE_EVERY
    except (KeyError, TypeError, ValueError):
        slot = 0
    at = sh.get('at') or 0
    return int((now - slot) // SHARE_EVERY) > int((at - slot) // SHARE_EVERY) or now - at >= 2 * SHARE_EVERY


def share_files():
    return {'deliv': 'deliv.json', 'hist': {m: hist_name(m) for m in cfg['tanks']},
            'wx': weather.FILE, 'wxf': weather.FFILE, 'wxw': weather.WFILE, 'wxfw': weather.FWFILE, 'prices': price.FILE,
            'boil': boiler.FILE, 'boilh': boiler.HFILE, 'tadoh': tado.HFILE}  # (tado: the house's hours only: room names stay here)


SHARE_ROOMS_H = 6  # the rooms go once a day from this hour (UTC): tado's night read (00:00-06:00) is in by then


def rooms_parts():
    """The rooms' upload (v1.3.240, Stu: the backup's Heating page had no rooms): [(name, bytes or a file)] - each room
    as "Room N", numbered in the order of tado's room ids (Stu: numbers, never the names, some of them children's; the
    rest of tado.json, its login, never goes either), each room now, the kinds, the schedules,
    each room's days, oil by room, then the 15-minute days, newest first (rooms_fit drops from the end). [] without tado."""
    try:
        os.stat(tado.RFILE)
    except OSError:
        return []
    import heat
    try:
        with open(heat.NOWF) as f:
            nw = json.load(f)
        now = json.dumps({'at': nw[0], 'rooms': nw[1]}).encode()
    except Exception:
        now = b'{}'
    ids = sorted(tado.load_state().get('names') or {}, key=lambda r: int(r) if str(r).isdigit() else 1 << 30)
    parts = [('n', json.dumps(dict((r, 'Room %d' % (i + 1)) for i, r in enumerate(ids))).encode()), ('now', now), ('k', tado.KFILE),
             ('s', tado.SCHED), ('r', tado.RFILE), ('o', tado.OFILE)]
    return parts + [('q%d' % d, 'tq_%d.bin' % d) for d in sorted(tado.q_days(0), reverse=True)]


def _fsize(v):
    if isinstance(v, (bytes, bytearray)):
        return len(v)
    try:
        return os.stat(v)[6]
    except OSError:
        return 0


def rooms_fit(parts, room, spare=60000):
    """The parts that fit in `room` bytes of flash, keeping `spare` free: the oldest 15-minute days go first, then oil by
    room; None if even the rest doesn't fit."""
    parts = list(parts)
    tot = 4 + sum(5 + len(n) + _fsize(v) for n, v in parts)
    while tot + spare > room and parts and parts[-1][0][0] == 'q':
        n, v = parts.pop()
        tot -= 5 + len(n) + _fsize(v)
    if tot + spare > room:
        for i, (n, v) in enumerate(parts):
            if n == 'o':
                tot -= 5 + len(n) + _fsize(v)
                parts.pop(i)
                break
    return parts if tot + spare <= room else None


def rooms_due(sh, now):
    # once a day after SHARE_ROOMS_H, or on "Back up now" (and switching on); only once the backup itself is on the server
    if not sh.get('on') or not sh.get('at'):
        return False
    return share_state['rwant'] or (sh.get('rat') or 0) // 86400 < int(now // 86400) and time.gmtime(int(now))[3] >= SHARE_ROOMS_H


def share_rooms(host, sh, now):
    parts = rooms_parts()
    if parts:
        parts = rooms_fit(parts, free_bytes())
        if parts is None:
            raise OSError('not enough room on the Pico to put the rooms together')
        share_state['rsize'] = with_room(lambda: share.build_rooms)(parts)
        with_room(lambda *a: share.upload_rooms(*a), host, sh['id'], sh['key'])
    sh['rat'] = int(now)  # (no tado: nothing to send, asked again tomorrow)
    save_cfg(cfg)
    share_state['rwant'] = False


def share_size_guess():
    n = 0
    f = share_files()
    for p in [f['deliv'], f['wx'], f['wxf'], f['wxw'], f['wxfw'], f['prices'], f['boil'], f['boilh'], f['tadoh']] + list(f['hist'].values()):
        try:
            n += os.stat(p)[6]
        except OSError:
            pass
    return n * 4 // 3 + 40000  # (base 64, plus the settings, curves and state)


def share_build(now):
    curves, bl = {}, {}
    for m, t in cfg['tanks'].items():
        try:
            curves[m] = curve(t)
        except Exception:
            pass
        try:
            bl[m] = [[d, round(2 + 1.2 * b / 100, 2), c] for d, b, c in battlog.read(m)]
        except Exception:
            bl[m] = []
    build = with_room(lambda: share.build)  # (share.py loaded with room made for it if memory is short)
    return build(cfg, state(), share_files(), curves, bl, VERSION, now)


async def _share_step():  # (marked as step 8, 'online backup', by bind(): see there)
    host, now = share_host(), time.time()
    if not host or now < 1.7e9 or not wlan.isconnected() or installing[0]:
        return
    dels = share_dels()
    d = dels[0] if dels and mono_s() >= share_state['dnext'] else None  # (a server that's gone never holds up the backup)
    sh = cfg.get('share') or {}
    up = sh.get('on') and (share_state['want'] or share_due(sh, now)) and mono_s() >= share_state['next']
    ru = not d and not up and rooms_due(sh, now) and mono_s() >= share_state['rnext']  # (the rooms: never before the backup)
    if not d and not up and not ru:
        return
    k = 'd' if d else 'r' if ru else ''  # (each its own error and its own wait)
    await web_quiet()
    if ru and share_state['want'] and mono_s() >= share_state['next']:  # ("Back up now" pressed while the rooms waited: the
        ru, k = False, ''  # backup itself first, as always, Codex)
    share_state['busy'] = True
    wd_hold[0] += 1
    try:
        rm(share.FILE)  # (one left by a restart part-way, never counted against the room this one needs, Codex)
        rm(share.RFILE)
        if d:
            with_room(lambda *a: share.delete(*a), d.get('host') or share.HOST, d['id'], d['key'])  # (share.py loaded inside
            # with_room: short of memory for it, room is made and it's tried again, as for the request itself)
            left = [x for x in share_dels() if x.get('id') != d['id']]
            if left:
                cfg['share_del'] = left
            else:
                cfg.pop('share_del', None)
            save_cfg(cfg)
        elif ru:
            if cfg.get('share') is sh and sh.get('on'):  # (still on after the wait for a quiet moment: turned off
                share_rooms(host, sh, now)  # meanwhile, nothing goes, as for the backup itself, Codex)
        elif cfg.get('share') is sh and sh.get('on'):
            if share_size_guess() + 60000 > free_bytes():
                raise OSError('not enough room on the Pico to put the upload together')
            share_state['size'] = share_build(now)
            with_room(lambda *a: share.upload(*a), host, sh['id'], sh['key'], share.FILE, sh.get('inv'))
            sh['at'] = int(now)
            save_cfg(cfg)
            share_state['want'] = False
        share_state[k + 'err'] = None
        share_state[k + 'gap'] = 1800
    except Exception as ex:
        share_state[k + 'err'] = str(ex) or repr(ex)
        g = k + 'gap'
        share_state[k + 'next'] = mono_s() + share_state[g]  # (30 minutes, doubling to 8 hours)
        share_state[g] = min(8 * 3600, share_state[g] * 2)
    finally:
        wd_hold[0] -= 1
        share_state['busy'] = False
        rm(share.FILE)
        rm(share.RFILE)
        share_done()


async def share_task():
    await asyncio.sleep(180)
    while True:
        await share_step()
        await asyncio.sleep(60)


price_state = {'day': None, 'tried': 0, 'err': None, 'now': None, 'pc': None}  # day last fetched; when last tried;
# last error; the newest saved [day, cheapest, average]


def price_view():
    p = cfg.get('price')
    return {'on': p is not None, 'pc': p and p.get('pc'), 'now': price_state['now'], 'err': price_state['err']}


def set_price(b):
    if b.get('off'):
        cfg.pop('price', None)
    else:
        pc = price.ok_pc(b.get('pc'))
        cfg['price'] = {'pc': pc}
        if pc != price_state['pc']:  # a different area: fetch it (the saved history is kept); the same one
            price_state['day'] = None  # again keeps today's fetch, so saving never breaks the once-a-day limit
            price_state['tried'] = 0
    price_state['err'] = None
    save_cfg(cfg)


# ---------- Home Assistant over MQTT (mqtt.py) ----------
# The Pico logs in to the MQTT broker (in HA: the Mosquitto add-on) and HA finds the tanks by itself.
# cfg['mqtt'] = {host, port, user, pw}; cfg['mqtt_macs'] = the tanks HA was told about, kept even while MQTT is off,
# so a tank removed meanwhile has its sensors taken out of HA when it's back on
mqtt_state = {'connected': False, 'err': None, 'sent_at': None, 'gen': 0}


def mqtt_view():
    c = cfg.get('mqtt')
    return {'on': c is not None, 'host': c and c.get('host'), 'port': c and c.get('port'), 'user': c and c.get('user'),
            'pw_set': bool(c and c.get('pw')), 'connected': mqtt_state['connected'], 'err': mqtt_state['err'],
            'sent_at': mqtt_state['sent_at']}  # (never the password)


def set_mqtt(b):
    old = cfg.get('mqtt')
    if b.get('off'):
        cfg.pop('mqtt', None)
    else:
        cfg['mqtt'] = mqtt.clean(b, old)
    mqtt_state['err'] = None
    mqtt_state['gen'] += 1  # the task reconnects with the new settings
    save_cfg(cfg)


def mqtt_err(ex):
    n = ex.args[0] if getattr(ex, 'args', None) else None
    if isinstance(ex, asyncio.TimeoutError):
        return 'no answer from the broker: check its address'
    if n == 111:
        return 'the broker refused the connection: is the Mosquitto add-on running, and the port right?'
    if n in (113, 118, 119, 103, 104, 110):
        return 'could not reach the broker (%s)' % n
    return str(ex) or repr(ex)


async def mqtt_task():
    await asyncio.sleep(15)
    pico = binascii.hexlify(wlan.config('mac')).decode()
    base = 'hawki/' + pico
    while True:
        c = cfg.get('mqtt')
        if not c or not wlan.isconnected():
            mqtt_state['connected'] = False
            await asyncio.sleep(5)
            continue
        gen, w, wait = mqtt_state['gen'], None, 1
        try:
            ph_on(9)
            try:
                r, w = await asyncio.wait_for(asyncio.open_connection(c['host'], c['port']), 10)
            finally:
                ph_off(9)

            async def put(b):  # (a stalled broker must not hold the task up forever: timeout -> reconnect)
                w.write(b)
                await asyncio.wait_for(w.drain(), 15)

            async def pub(topic, payload):
                await put(mqtt.publish_pkt(topic, payload))
            await put(mqtt.connect_pkt('hawki-' + pico, c.get('user'), c.get('pw'), base + '/status', b'offline'))
            e = mqtt.connack(await asyncio.wait_for(r.readexactly(4), 10))
            if e:
                raise ValueError(e)
            await pub(base + '/status', 'online')
            mqtt_state.update(connected=True, err=None)
            told, last, ping, wifi_at = None, {}, time.ticks_ms(), 0
            while cfg.get('mqtt') is c and mqtt_state['gen'] == gen and wlan.isconnected():
                now = time.time()
                tanks = cfg['tanks']
                key = repr(sorted((m, t.get('name')) for m, t in tanks.items()))
                if key != told:  # tell HA what's there (again after a rename, a new or a removed tank)
                    for m, t in tanks.items():
                        for tp, pl in mqtt.discovery(pico, m, t.get('name', m), VERSION):
                            await pub(tp, pl)
                    for m in cfg.get('mqtt_macs', []):
                        if m not in tanks:
                            for tp, pl in mqtt.removal(m, pico):
                                await pub(tp, pl)
                    if sorted(cfg.get('mqtt_macs', [])) != sorted(tanks):
                        cfg['mqtt_macs'] = list(tanks)
                        save_cfg(cfg)
                    told, last = key, {}
                for m, t in tanks.items():
                    v = tank_view(m, t, now)
                    s = (json.dumps(mqtt.state(v, now)), mqtt.avail(v))
                    if last.get(m) != s:
                        await pub('%s/%s/state' % (base, mqtt.nomac(m)), s[0])
                        await pub('%s/%s/avail' % (base, mqtt.nomac(m)), s[1])
                        last[m] = s
                        mqtt_state['sent_at'] = now
                if now - wifi_at > 600:
                    await pub(base + '/pico', json.dumps({'wifi': wlan.status('rssi')}))
                    wifi_at = now
                if time.ticks_diff(time.ticks_ms(), ping) > 60000:
                    await put(mqtt.PING)
                    if await asyncio.wait_for(r.readexactly(2), 10) != b'\xd0\x00':
                        raise ValueError('the broker stopped answering')
                    ping = time.ticks_ms()
                await asyncio.sleep(10)
            if cfg.get('mqtt') is not c or mqtt_state['gen'] != gen:  # settings changed or turned off: say goodbye
                try:
                    await pub(base + '/status', 'offline')
                    await put(mqtt.DISCONNECT)
                except Exception:
                    pass
        except Exception as ex:
            if mqtt_state['gen'] == gen:
                mqtt_state['err'] = mqtt_err(ex)
                print('mqtt', ex)
            wait = 30
        finally:
            mqtt_state['connected'] = False
            if w:
                try:
                    w.close()
                    await w.wait_closed()
                except Exception:
                    pass
        for _ in range(wait):  # (a settings change cuts the wait short)
            if mqtt_state['gen'] != gen:
                break
            await asyncio.sleep(1)


async def price_task():
    # once a day, after 09:00 UTC (their figures update early morning); a failure is retried after 30 minutes
    await asyncio.sleep(120)
    while True:
        try:
            now = time.time()
            today = weather.day_of(now)
            if price_state['now'] is None:
                d = price.load()
                if d:
                    last = max(d)
                    price_state['now'] = [last] + list(d[last] or (None, None))
                d = None
            if not price_state.get('checked') and now > 1.7e9:  # (with the clock set: 'today' before then is 2021,
                price_state['checked'] = True                    # and a day already fetched would be fetched again)
                if price_state['now'] and price_state['now'][0] == today:
                    price_state['day'] = today  # already fetched today (before a restart)
                    price_state['pc'] = (cfg.get('price') or {}).get('pc')
            p = cfg.get('price')
            gap = price_state.get('gap') or 1800  # (after a failure: 30 min, doubling to 8 h; reset by a success)
            if (p is not None and now > 1.7e9 and wlan.isconnected() and price_state['day'] != today
                    and now - price_state['tried'] > gap and time.gmtime(now)[3] >= 9):
                await web_quiet()
                now = time.time()  # (after the wait: it may be another day, or prices switched off)
                today = weather.day_of(now)
                p = cfg.get('price')
            if (p is not None and now > 1.7e9 and wlan.isconnected() and price_state['day'] != today
                    and now - price_state['tried'] > gap and time.gmtime(now)[3] >= 9):
                price_state['tried'] = now
                try:
                    got = with_room(price.fetch, p['pc'])
                    if cfg.get('price') is p:
                        price.add(today, got)
                        price_state['day'] = today
                        price_state['now'] = [today, got[0], got[1]]
                        price_state['pc'] = p['pc']
                        price_state['err'] = None
                        price_state['gap'] = 1800
                except Exception as ex:
                    price_state['err'] = str(ex) or repr(ex)
                    price_state['gap'] = min(8 * 3600, (price_state.get('gap') or 1800) * 2)
                    print('price err', ex)
                gc.collect()
            # the years of prices before this Pico's own: downloaded from this project's repo (data/priceh.bin, kept up
            # to date there now and then), so a newly set-up Pico's chart goes back years too. Tried every 6 hours
            # until it has a copy, then once a week while that copy still stops short of its own first day
            hw = price_state.get('hwait') or 6 * 3600
            if (p is not None and now > 1.7e9 and wlan.isconnected() and now - price_state.get('htried', 0) > hw
                    and price.hist_wanted()):
                await web_quiet()
                price_state['htried'] = time.time()
                if cfg.get('price') is not None and wlan.isconnected():
                    try:
                        import updater
                        with_room(price.hist_fetch, updater._get, weather.day_of(time.time()))
                        price_state['hwait'] = 7 * 86400  # (a copy that still leaves a gap: wait for the next one)
                    except Exception as ex:
                        print('price history err', ex)
                    import sys
                    updater = None  # (this task never returns: its own name for the module would keep it, and the next
                    sys.modules.pop('updater', None)  # check load a second copy, Codex). Loaded for its fetch only
                    gc.collect()
        except Exception as ex:
            print('price task', ex)
        await asyncio.sleep(600)
