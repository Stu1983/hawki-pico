"""One web request answered: serve1(), which core.py's handle() calls for each request on a connection. Moved out of
core.py in v1.3.107 (as services.py and heat.py were): every file an update sends must stay under 200 KB, and core.py
was at 174 KB with this its biggest part (36 KB).

core.py calls bind(globals()) once everything this uses exists: the names below are then the very same objects (core.py
sets each once and never replaces it: tests/test_webreq.py checks the list is complete and that none is ever set
again). Runs on MicroPython (the Pico) only.
"""
import asyncio, binascii, gc, json, os, struct, sys, time

NAMES = ('BOOT', 'BadRequest', 'CACHE_V', 'HOSTNAME', 'ICON_PATHS', 'KA_IDLE_MS', 'KA_MOST', 'LOADS', 'MUTATING',
         'SchedError', 'TOKEN', 'VERSION', 'WEB_MANIFEST', '_sha', 'answers', 'ap_hold', 'authed', 'battlog',
         'ble', 'boiler', 'boiler_err', 'boiler_sensors', 'boiler_view', 'boost_groups', 'captive_to', 'cfg', 'clock_info',
         'clock_st', 'conns', 'curve_json', 'discover', 'free_bytes', 'hawki_json', 'hist_busy', 'hist_name', 'hook',
         'installing', 'is_oom', 'jb', 'join', 'join_view', 'joining', 'last_saved', 'leave_note', 'make_room',
         'manifest', 'manifest_fresh', 'may_set_first_pin', 'may_setup', 'merge_hist', 'moff_info', 'moff_seen',
         'moff_try', 'moff_want', 'mono_s', 'mqtt_view', 'net_gen', 'net_kept', 'net_proof', 'net_restart',
         'net_trial', 'netcfg', 'note_seen', 'notify', 'notify_view', 'num', 'ok_hostname', 'on_ap', 'page_s',
         'parse_q', 'ph_off', 'ph_on', 'phased', 'poke_info', 'poke_st', 'price', 'price_view', 'radio_busy',
         'read_body_to', 'restart', 'restore', 'rm', 'save_cfg', 'scan_on', 'seen', 'send', 'send_alert',
         'send_file', 'send_page', 'send_parts', 'send_state', 'send_stream', 'set_boiler', 'set_delivery',
         'set_forecast', 'set_location', 'set_mqtt', 'set_notify', 'set_pin', 'set_price', 'set_share', 'set_tank',
         'start_scan', 'state', 'tado', 'tado_boost', 'tado_call', 'tado_sched_read', 'tado_sched_set', 'tado_st', 'tado_view',
         'takes_gzip', 'try_login', 'unset', 'update_check', 'update_info', 'updater_done', 'wd_hold', 'weather', 'with_room',
         'wlan', 'wx_view')


def bind(g):
    d = globals()
    for k in NAMES:
        d[k] = g[k]


async def serve1(r, w, me, buf, again):
    """One request answered (handle() loops for the next when the connection is kept). again: not the first on this
    connection: nothing more arriving within KA_IDLE_MS ends it quietly."""
    dl = time.ticks_add(time.ticks_ms(), KA_IDLE_MS if again else 15000)  # the whole request line + headers within 15 s (a kept connection: its next request within KA_IDLE_MS)


    skip, got, pos = [None], [0], [0]  # (pos: how far into buf[0] the lines have been taken)

    def ln(hdr=False):
        # The next line already in hand, or None (rl() reads more). Measured on the Pico (2026-12-06): a browser's
        # request, 8 lines, cost 9.5 KB towards the collect-every-8-KB rule, a collection for every request before it
        # was even looked at: a coroutine for each line, the rest of the buffer copied after each, and each line
        # copied again in lower case. Lines are taken by position, and only reading more is a coroutine.
        b = buf[0]
        s = pos[0]
        i = b.find(b'\n', s) + 1
        if not i:
            return None
        pos[0] = i
        if hdr and skip[0] is None and i - s <= 2048 and b[s] > 32 and (b[s] | 32) not in (99, 120, 105, 104, 116, 97):
            return b'-'  # (a header none of those read below begins like: passed over where it lies, not copied out;
            # a browser's User-Agent, Referer and the like: half its request)
        if skip[0] is not None or i - s > 2048:
            hd, skip[0] = skip[0] if skip[0] is not None else b[s:s + 16].lower(), None
            if hd.startswith((b'content-length', b'x-auth', b'if-none-match')):
                raise OSError('header too long')  # (dropping one of these would change what the request does)
            return b'X-Dropped: 1\r\n'  # (a header nobody reads)
        return b[s:i]

    def rest():  # what has been read past the lines taken: left in buf[0] (a body's start, or a next request)
        if pos[0]:
            buf[0], pos[0] = buf[0][pos[0]:], 0

    async def rl():  # our own readline: never buffers more than ~3 KB per line
        while True:
            h = ln()
            if h is not None:
                return h
            rest()
            if len(buf[0]) > 2048:  # an over-long line (a big Cookie: from other sites on the same host name)
                if skip[0] is None:  # is dropped, not the whole request; but never one of the headers read below
                    skip[0] = buf[0][:16].lower()
                buf[0] = b''
            left = time.ticks_diff(dl, time.ticks_ms())
            if left <= 0:
                raise OSError('slow request')
            c = await asyncio.wait_for(r.read(1024), left / 1000)  # (a browser's whole request in one read: each
            if not c:                                               # wait_for costs ~20 ms on the Pico; it was 256)
                h, buf[0] = buf[0], b''
                return h
            got[0] += len(c)
            if got[0] > 16384:  # (the request line and headers, all of them, however they arrive)
                raise OSError('headers too long')
            buf[0] += c
    try:
        peer = w.get_extra_info('peername')[0]
    except Exception:
        peer = ''
    try:
        line = (await rl()).decode()
    except (OSError, asyncio.TimeoutError):
        if again:
            return  # (a kept connection with nothing more asked, or half a request then silence: closed quietly)
        raise
    if again and not line.strip():
        rest()
        return  # (the browser closed it)
    method, path, ver = line.split(' ', 2)
    clen, auth, inm, host, gz, cclose = 0, '', '', '', False, False  # (cclose: anything that says this connection can't be kept)
    for _ in range(100):
        h = ln(True)
        if h is None:
            h = await rl()
        if h in (b'\r\n', b'\n', b''):
            break
        if h[0] > 32 and (h[0] | 32) not in (99, 120, 105, 104, 116, 97):
            continue  # (none of the headers read below begins with it: c, x, i, h, t, a; or white space, looked at)
        hl = h.lower()
        if hl.split(b':', 1)[0].strip() in (b'content-length', b'transfer-encoding'):
            cclose = True  # (a request that says it has a body, however oddly written or repeated: never kept after)
        if hl.startswith(b'content-length:'):
            clen = int(h.split(b':')[1])
            if clen < 0:
                raise ValueError('bad length')
        elif hl.startswith(b'x-auth:'):
            auth = h.split(b':', 1)[1].strip().decode()
        elif hl.startswith(b'if-none-match:'):
            inm = h.split(b':', 1)[1].strip().decode()
        elif hl.startswith(b'host:'):
            host = h.split(b':', 1)[1].strip().decode()
        elif hl.startswith(b'connection:'):
            cclose = cclose or b'close' in hl  # (once said, said: a second Connection header can't take it back)
        elif hl.startswith((b'transfer-encoding:', b'x-dropped:')):  # (x-dropped: rl()'s stand-in for an over-long header, which could have been either of these)
            cclose = True  # (a body in chunks, which this server never reads: what follows is not a request)
        elif hl.startswith(b'accept-encoding:'):
            gz = takes_gzip(hl.split(b':', 1)[1])  # (every browser: the pages go compressed, a third of the size)
    else:  # (no blank line after 100: never take headers for the body)
        rest()
        return await send(w, 431, '"too many headers"')
    rest()
    # kept open for the browser's next request (v1.3.102): only a plain GET over HTTP/1.1 with nothing sent after it,
    # while few connections are open (KA_MOST: the rest stay free for others), and never the Pico's own page check
    w.ka = (method == 'GET' and ver.strip() == 'HTTP/1.1' and not cclose and not clen and not buf[0] and not w.last
            and (getattr(w, 'kept', False) if me else conns[0] <= KA_MOST))  # (the Pico's own kept-connection check: whatever else is open)
    to = None if me else captive_to(method, path, host, peer)
    if to:  # (a phone's "is there internet?" check on the setup network: show it the setup page)
        w.write(('HTTP/1.0 302 Found\r\nLocation: %s\r\nContent-Length: 0\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n'
                 % to).encode())
        return await asyncio.wait_for(w.drain(), 20)
    path, q = parse_q(path)
    cc = CACHE_V if method == 'GET' and q.get('v') and not me else 'no-store'  # (asked for with its stamp: see data_stamps)
    if method != 'GET':
        w.mut = True  # (a change from a page: the stamps are worked out afresh once it is done: handle())
    if peer and not on_ap(peer) and not me:
        net_proof()
    if path in LOADS and not me:
        page_s[0] = mono_s()
    maint = bool(cfg.get('maint')) and q.get('t') == TOKEN
    if method == 'PUT' and path == '/file' and maint:
        # stream uploads straight to flash: big files don't fit in one read
        name = q.get('name', '')
        if not name or '/' in name or clen > free_bytes() - 60000:
            return await send(w, 400, '"bad name or not enough space"')
        try:
            got = await read_body_to(r, name + '.part', clen, buf[0])
            if got != clen:
                return await send(w, 400, '"short upload %d/%d"' % (got, clen))
            os.rename(name + '.part', name)
            if name == 'tado.json' and sys.modules.get('tado'):
                sys.modules['tado'].SGEN[0] += 1  # (put on by hand: what the pages are told of it is worked out again)
            if name.startswith('tq_') and sys.modules.get('tado'):
                sys.modules['tado'].QGEN[0] += 1  # (a 15-minute day file put on by hand: the pages' stamp for them)
            if name.endswith('.html') and not name.endswith(('.gz.html', '.mpy.html')):
                rm(name[:-5] + '.gz.html')  # (a page put on by hand: its compressed copy is the old page's)
            if name.endswith('.py'):  # a module put on by hand: its ready-built copy (app.py's b/) never used
                rm('b/%s.mpy' % name[:-3])  # instead (the next start sees it changed), and for the rest of this
                if '/b' in sys.path:        # run every module still to be imported comes from source (even if
                    sys.path.remove('/b')   # that removal failed)
        finally:
            rm(name + '.part')
        return await send(w, 200, '"wrote %d"' % got)
    if method == 'POST' and path in MUTATING and not authed(auth):
        return await send(w, 401, json.dumps({'auth': 'login' if cfg.get('pin') else 'setup'}))
    if method == 'POST' and path == '/api/hist':
        mac = q.get('mac', '').replace('%3A', ':').replace('%3a', ':').lower()
        if mac not in cfg['tanks'] or clen % 6:
            return await send(w, 400, '"bad history upload"')
        try:
            have = os.stat(hist_name(mac))[6]
        except OSError:
            have = 0
        # upload copy + merged copy (up to have + clen) + headroom for everything else
        if clen > 600000 or 2 * clen + have + 150000 > free_bytes():
            return await send(w, 413, '"history too large for the space left on the Pico"')
        if hist_busy[0]:  # one at a time: they share hist.up and the space check
            return await send(w, 409, '"another history upload is running"')
        hist_busy[0] = True
        try:
            got = await read_body_to(r, 'hist.up', clen, buf[0])
            if got != clen:
                return await send(w, 400, '"short upload"')
            wd_hold[0] += 1
            try:
                n = merge_hist(hist_name(mac), 'hist.up', q.get('replace') == '1')
            finally:
                wd_hold[0] -= 1
            last_saved.pop(mac, None)  # the file changed: read its newest reading again
            return await send(w, 200, json.dumps(n))
        finally:
            hist_busy[0] = False
            rm('hist.up')
            rm(hist_name(mac) + '.new')
    if clen > (16000 if path in ('/api/restore', '/api/delivery') else 8000 if path == '/api/forecast' else 4000):
        return await send(w, 413, '"too large"')
    body = b''
    if clen and method == 'POST':
        body = buf[0][:clen]
        if len(body) < clen:
            body += await asyncio.wait_for(r.readexactly(clen - len(body)), 20)

    if path in ('/', '/index.html'):
        return await send_page(w, 'ui.html', 'text/html; charset=utf-8', inm, gz)
    if path in ICON_PATHS:  # (iPhones ask for /apple-touch-icon.png by themselves, even without the page's link)
        # sent from flash in pieces (icon.png.html: icon.py's PNG, the same bytes, checked by tests/test_icon.py), as the
        # pages are. Until v1.3.244 icon.py was imported for it, and its 5.4 KB of base64 stayed in the heap for good
        # after a phone's first ask (5.5 KB, measured on the Pico); let go after each, it would need 5.4 KB in one
        # piece to load again, which a fragmented heap can't always give (Codex)
        try:
            os.stat('icon.png.html')
        except OSError:  # (this file without its icon, put on by hand: a 404, not a connection dropped unanswered)
            return await send(w, 404, '"no icon"')
        return await send_file(w, 'icon.png.html', 'image/png', 'max-age=604800')
    if path == '/widget.js':  # (the Scriptable widget, with this Pico's own name already in it: Config, On your phone)
        return await send_file(w, 'widget.js.html', 'text/plain; charset=utf-8',  # (streamed, its name put in near the top: core.send_file)
                               sub=(b"'http://hawki-pico.local'", ("'http://%s.local'" % HOSTNAME).encode()))
    if path == '/manifest.webmanifest':  # (Android's "Install app"; iPhones use the page's apple-* tags)
        return await send(w, 200, WEB_MANIFEST, 'application/manifest+json')
    if path == '/api/state':
        return await send_state(w, state(peer))  # (its JSON written into memory kept for it: core.send_state)
    if path == '/api/auth':
        return await send(w, 200, json.dumps({'pin_set': bool(cfg.get('pin')), 'ok': authed(auth)}))
    if path in ('/api/pin/login', '/api/pin/set', '/api/pin/logout') and method == 'POST':
        try:
            b = json.loads(body or '{}')
            if path == '/api/pin/login':
                return await send(w, 200, json.dumps({'session': try_login(b.get('pin'))}))
            if path == '/api/pin/set':
                if cfg.get('pin') and not authed(auth):
                    return await send(w, 401, json.dumps({'auth': 'login'}))
                if not cfg.get('pin') and not may_set_first_pin(peer):
                    return await send(w, 403, json.dumps(
                        'for safety a first PIN can only be set within 30 minutes of the Pico starting, or from '
                        'its setup network. Unplug the Pico, plug it back in, then try again'))
                tok = set_pin(b.get('pin'))
                return await send(w, 200, json.dumps({'session': tok}))
            if authed(auth):
                cfg['sessions'] = [x for x in cfg.get('sessions', []) if x != _sha(auth)]
                save_cfg(cfg)
            return await send(w, 200, '"ok"')
        except Exception as ex:
            return await send(w, 400, json.dumps(str(ex)))
    if path == '/api/maint' and method == 'POST':
        cfg['maint'] = bool(jb(body).get('on'))
        save_cfg(cfg)
        return await send(w, 200, json.dumps(cfg['maint']))
    if path == '/api/net' and method == 'POST':
        try:
            b = json.loads(body or '{}')
            net_gen[0] += 1
            gen = net_gen[0]

            def clear_to_go():  # (asked again after every wait below)
                if net_restart[0] or installing[0]:
                    raise ValueError('the Pico is about to restart: try again in a minute')
                if update_info(True)['pending']:  # restarts now would count against the new version
                    raise ValueError('an update is still settling in: try again in a couple of minutes')
                if gen != net_gen[0]:
                    raise ValueError('another address change was made meanwhile')
            clear_to_go()
            if not b.get('static'):  # automatic again: always works, so no trial
                net_trial[0] = None  # (and nothing on trial can be kept from here on)
                rm(netcfg.TRY)
                cfg.pop('net', None)
                save_cfg(cfg)
                out = {'static': False}
            else:
                if not wlan.isconnected():
                    raise ValueError('join the Wi-Fi first, then fix the address')
                n = netcfg.clean(b)
                if n['ip'] != wlan.ifconfig()[0] and (await answers(n['ip'], 80, 1.5) or await answers(n['ip'], 443, 1.5)):
                    raise ValueError('address: another device is already using ' + n['ip'])
                clear_to_go()
                key = binascii.hexlify(os.urandom(8)).decode()
                net_trial[0] = None  # a trial already running is over: this one replaces it
                netcfg.write_try(n, key)
                out = {'static': True, 'ip': n['ip'], 'net': n, 'k': key, 'secs': netcfg.TRIAL_SECS}
        except Exception as ex:
            return await send(w, 400, json.dumps(str(ex)))
        net_gen[0] += 1  # decided: nothing else may change the address (or start an update) before the restart
        net_restart[0] = True
        try:
            await send(w, 200, json.dumps(out))
            await asyncio.sleep(1)
        finally:
            restart()  # decided: restart even if the browser has gone away
    if path == '/api/net/keep' and method == 'POST':
        # the browser reached the Pico at the address on trial: keep it. (No PIN: the one-time key from the
        # signed-in request that started the trial is the proof, and a new address is a new site to the browser.)
        t = net_trial[0]
        cors = 'application/json\r\nAccess-Control-Allow-Origin: *'  # the page asking is still on the old address
        if (t and q.get('k') == t['k'] and not on_ap(peer) and wlan.isconnected()
                and tuple(wlan.ifconfig()) == netcfg.tup(t)):  # (really running on those settings)
            cfg['net'] = {k: t[k] for k in ('ip', 'mask', 'gw', 'dns')}
            save_cfg(cfg)
            net_trial[0] = None
            net_kept[0] = t['k']
            return await send(w, 200, '"ok"', cors)
        if net_kept[0] and q.get('k') == net_kept[0]:
            return await send(w, 200, '"ok"', cors)  # asked twice: already kept
        return await send(w, 400, '"no address on trial"', cors)
    if path == '/api/hostname' and method == 'POST':
        try:
            cfg['hostname'] = ok_hostname(json.loads(body or '{}').get('hostname'))
        except Exception as ex:
            return await send(w, 400, json.dumps(str(ex)))
        save_cfg(cfg)
        await send(w, 200, '"ok"')
        await asyncio.sleep(1)
        restart()
    if path in ('/api/notify', '/api/notify/test') and method == 'POST':
        try:
            b = json.loads(body or '{}')
            if path == '/api/notify':
                set_notify(b)
                return await send(w, 200, json.dumps(notify_view()))
            if not notify.channels(cfg.get('notify')):
                raise ValueError('set up Pushover or ntfy first')
            res = await send_alert('Oil Monitor test', 'Notifications from %s are working.' % HOSTNAME, force=True)
            return await send(w, 200, json.dumps(res))
        except Exception as ex:
            return await send(w, 400, json.dumps(str(ex)))
    if path == '/api/location' and method == 'POST':
        try:
            set_location(json.loads(body or '{}'))
            return await send(w, 200, json.dumps(wx_view()))
        except Exception as ex:
            return await send(w, 400, json.dumps(str(ex)))
    if path == '/api/year' and method == 'POST':  # oil used in a typical year: where the forecast starts from
        try:
            v = jb(body).get('litres')
            if v in (None, '', 0):
                cfg.pop('year_l', None)
            else:
                cfg['year_l'] = int(num(v, 100, 50000))
            cfg.pop('year_done', None)  # (left by 1.3.2)
            save_cfg(cfg)
            return await send(w, 200, json.dumps({'year_l': cfg.get('year_l')}))
        except BadRequest:
            raise
        except Exception as ex:
            return await send(w, 400, json.dumps(str(ex)))
    if path == '/api/price' and method == 'POST':
        try:
            set_price(json.loads(body or '{}'))
            return await send(w, 200, json.dumps(price_view()))
        except Exception as ex:
            return await send(w, 400, json.dumps(str(ex)))
    if path == '/api/share' and method == 'POST':
        try:
            return await send(w, 200, json.dumps(set_share(json.loads(body or '{}'))))
        except Exception as ex:
            return await send(w, 400, json.dumps(str(ex)))
    if path == '/api/mqtt' and method == 'POST':
        try:
            set_mqtt(json.loads(body or '{}'))
            return await send(w, 200, json.dumps(mqtt_view()))
        except Exception as ex:
            return await send(w, 400, json.dumps(str(ex)))
    if path == '/api/boiler' and method == 'POST':
        bb = jb(body)
        try:
            await set_boiler(bb)
            return await send(w, 200, json.dumps(boiler_view()))
        except Exception as ex:
            return await send(w, 400, json.dumps(boiler_err(ex, bb.get('token'))))
    if path == '/api/boiler/sensors' and method == 'POST':  # the sensors that could be the boiler's: [[entity, name, now]]
        bb = jb(body)
        try:
            return await send(w, 200, json.dumps(await boiler_sensors(bb)))
        except Exception as ex:
            return await send(w, 400, json.dumps(boiler_err(ex, bb.get('token'))))
    if path == '/api/tado/connect' and method == 'POST':  # start tado's login: the page shows the link and code
        try:
            tado_st['pending'] = tado_call(tado.start)
            tado_st['err'] = None
            return await send(w, 200, json.dumps(tado_view()))
        except Exception as ex:
            return await send(w, 400, json.dumps(str(ex) or repr(ex)))
    if path == '/api/tado/schedule' and method == 'POST':  # a room's schedule changed: {room, days, blocks, was} (heat.tado_sched_set)
        bb = jb(body)
        try:
            r = await tado_sched_set(bb.get('room'), bb.get('days'), bb.get('blocks'), bb.get('was'))
            return await send(w, 200, json.dumps({'room': str(bb.get('room')), 'schedule': r['schedule']}))
        except SchedError as ex:  # (part-way: what tado has now goes with the error, or null for "not known")
            return await send(w, 400, json.dumps({'err': str(ex), 'room': str(bb.get('room')), 'schedule': ex.schedule}))
        except Exception as ex:
            return await send(w, 400, json.dumps(str(ex) or repr(ex)))
    if path == '/api/tado/boost':  # boost groups (boost.py): GET the groups; POST {groups, h, v} kept, or {op: go|stop, i, t, m, n, r, h}
        try:
            if method != 'POST':
                return await send(w, 200, json.dumps(boost_groups()))
            bb = jb(body)
            if 'groups' in bb:
                return await send(w, 200, json.dumps(boost_groups(bb['groups'], bb.get('h'), bb.get('v'))))
            return await send(w, 200, json.dumps(await tado_boost(bb.get('op'), bb.get('i'), bb.get('t'), bb.get('m'), bb.get('n'), bb.get('r'), bb.get('h'))))
        except Exception as ex:
            return await send(w, 400, json.dumps(str(ex) or repr(ex)))
    if path == '/api/tado/schedule/read' and method == 'POST':  # the rooms asked for read again now: {rooms: [id]} (heat.tado_sched_read)
        try:
            return await send(w, 200, json.dumps(await tado_sched_read(jb(body).get('rooms'))))
        except Exception as ex:
            return await send(w, 400, json.dumps(str(ex) or repr(ex)))
    if path == '/api/tado' and method == 'POST':
        if jb(body).get('off'):
            cfg.pop('tado', None)  # (what's been fetched stays, for the charts)
            tado_st.update(pending=None, err=None, tok=None)
            save_cfg(cfg)
        return await send(w, 200, json.dumps(tado_view()))
    if path == '/api/tado':  # f=h the house's hours, r each room's days, n room names, d&day= each room's hours that day, i the days kept
        f = q.get('f')
        if f == 'n':
            return await send(w, 200, json.dumps(tado.load_state().get('names') or {}), 'application/json', cc)
        if f == 'now':  # each room now: {at, rooms: {id: [temperature, target, heating %, humidity %]}}
            nw = tado_st.get('now')
            return await send(w, 200, json.dumps({'at': nw[0], 'rooms': nw[1]} if nw else {}))
        if f == 's':  # each room's weekly schedule
            try:
                return await send_file(w, tado.SCHED, 'application/json', cc)
            except OSError:
                return await send(w, 200, '{}')
        if f == 'k':  # each room's kind (small: the Rooms list asks for it, not the schedules' whole file)
            try:
                return await send_file(w, tado.KFILE, 'application/json', cc)
            except OSError:
                return await send(w, 200, '{}')
        if f == 'r' and q.get('from'):  # each room's days from that day on (the page's first load: tado.room_segs)
            try:
                segs = tado.room_segs(int(q['from']))
            except ValueError:
                return await send(w, 400, '"bad day"')
            if segs:  # (else: no file, or one in the older format not yet converted: the whole file, as without 'from')
                return await send_parts(w, tado.RFILE, segs, 'application/octet-stream', cc)
        if f == 'qa':  # every room's 15 minutes over days from..to, a day at a time (tado.q_all)
            try:
                d1 = int(q.get('to') or weather.day_of(time.time()))
                d0 = max(int(q.get('from') or d1 - 7), d1 - tado.DAYS - 1)
            except ValueError:
                return await send(w, 400, '"bad days"')
            # (no length first: 33 files' sizes would cost 33 looks at the flash. In chunks, so one cut off part-way is
            # never kept by the browser as the whole: asked for with its stamp, tado.QGEN, it is kept until a file changes)
            w.write(('HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\nCache-Control: %s\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n' % cc).encode())
            await send_stream(w, tado.q_all(d0, d1), True)
            return
        if f == 'q':  # one room's 15 minutes over days from..to (tado.room_range)
            try:
                d1 = int(q.get('to') or weather.day_of(time.time()))
                d0 = max(int(q.get('from') or d1 - 7), d1 - tado.DAYS - 1)
                return await send(w, 200, tado.room_range(int(q.get('room') or 0), d0, d1), 'application/octet-stream', cc)
            except ValueError:
                return await send(w, 400, '"bad days"')
        try:
            return await send_file(w, {'h': tado.HFILE, 'r': tado.RFILE, 'o': tado.OFILE}[f], 'application/octet-stream', cc)
        except (OSError, KeyError):
            return await send(w, 200, b'', 'application/octet-stream')
    if path == '/api/boiler':  # the boiler's hours (boiler.py): f=h the older ones, estimated from hourly averages
        try:
            return await send_file(w, boiler.HFILE if q.get('f') == 'h' else boiler.FILE, 'application/octet-stream', cc)
        except OSError:
            return await send(w, 200, b'', 'application/octet-stream')
    if path == '/api/battlog':  # each monitor's battery once a day: [[day since 2000, volts, temperature C]]
        bm = q.get('mac', '').replace('%3A', ':').replace('%3a', ':').lower()  # (only a tank's own monitor: the file is named by its last 6 digits)
        return await send(w, 200, json.dumps([[d, round(2 + 1.2 * b / 100, 2), c] for d, b, c in battlog.read(bm)] if bm in cfg['tanks'] else []))
    if path == '/api/prices':
        try:
            return await send_file(w, price.HFILE if q.get('h') == '1' else price.FILE, 'application/octet-stream', cc)
        except OSError:
            return await send(w, 200, b'', 'application/octet-stream')
    if path == '/api/weather':
        try:
            return await send_file(w, {'1': weather.FFILE, 'w': weather.WFILE, 'fw': weather.FWFILE}.get(q.get('f'), weather.FILE), 'application/octet-stream', cc)
        except OSError:
            return await send(w, 200, b'', 'application/octet-stream')
    if path == '/api/primary' and method == 'POST':
        mac = str(jb(body).get('mac', '')).lower()
        if mac not in cfg['tanks'] and not (mac == 'all' and len(cfg['tanks']) > 1):  # 'all' = both tanks together
            return await send(w, 400, '"unknown tank"')
        cfg['primary'] = mac
        save_cfg(cfg)
        return await send(w, 200, '"ok"')
    if path == '/api/tank' and method == 'POST':
        try:
            set_tank(json.loads(body))
        except Exception as ex:
            return await send(w, 400, json.dumps('Could not save: %s' % ex))
        return await send(w, 200, '"ok"')
    if path == '/api/update/check':
        return await send(w, 200, json.dumps(update_check(authed(auth))))
    if path == '/api/update/install' and method == 'POST':
        if installing[0]:
            return await send(w, 409, json.dumps('An update is already being installed'))
        if net_restart[0] or net_trial[0]:  # (its restarts would count against the new version)
            return await send(w, 409, json.dumps('A new address is being tried: update in a few minutes'))
        installing[0] = True
        want = None
        try:
            want = (json.loads(body) if body else {}).get('version')
            import updater
            m = manifest[0] if manifest_fresh() else with_room(updater.check, VERSION)['manifest']
            if want and m['version'] != want:  # (a newer release since the page showed it: never install unseen; an older one:
                installing[0] = False         # GitHub's CDN still giving out its copy from before the release - v1.3.194)
                updater_done()
                try:
                    why = 'GitHub is still giving out version %s: try again in a few minutes' % m['version'] if not updater.wanted(m, want) else None
                except OSError as ex:
                    why = str(ex)
                return await send(w, 409, json.dumps(why[:1].upper() + why[1:]))
            if updater.vtuple(m['version']) <= updater.vtuple(VERSION):
                installing[0] = False
                updater_done()
                return await send(w, 400, json.dumps('Already up to date'))
            make_room()
            wd_hold[0] += 1
            ph_on(12)
            try:
                v = updater.install(m, VERSION)
            finally:
                wd_hold[0] -= 1
                ph_off(12)
        except Exception as ex:
            updater_done()
            gc.collect()
            installing[0] = False  # updater.install() undoes its own half-done swap
            # out of memory even after making room: the heap is in pieces (see note_oom). Restart, and install
            # first thing after the start, before anything else fills it (boot_install). Once only.
            tid = '%d-%d' % (BOOT, mono_s())
            if is_oom(ex) and want and not update_info(True)['pending'] and leave_note('upd.want', {'v': want, 'id': tid}):
                try:
                    await send(w, 202, json.dumps({'restart': True, 'id': tid}))
                except Exception:
                    pass
                await asyncio.sleep(1)
                restart()
            return await send(w, 400, json.dumps('Update failed, nothing was changed: %s' % (str(ex) or repr(ex))))
        try:
            await send(w, 200, json.dumps(v))
        except Exception:
            pass  # the browser went away: restart onto the new version anyway
        await asyncio.sleep(1)
        restart()
    if path == '/api/restart' and method == 'POST':  # (signed in: in MUTATING)
        if installing[0]:
            return await send(w, 409, json.dumps('An update is being installed: wait for it to finish'))
        try:
            await send(w, 200, '"ok"')
        except Exception:
            pass
        await asyncio.sleep(1)
        restart()
    if path == '/api/deliveries':
        try:
            return await send_file(w, 'deliv.json', 'application/json', cc)
        except OSError:
            return await send(w, 200, '{}')
    if path == '/api/forecast' and method == 'POST':  # (no PIN: the dashboard sends it for whoever is viewing;
        try:                                            # checked, and it only ever changes the date shown in HA)
            set_forecast(body)  # (bytes: read by core.fc_parse, the running totals into a float array)
        except Exception as ex:
            return await send(w, 400, json.dumps('bad forecast: %s' % ex))
        return await send(w, 200, '"ok"')
    if path in ('/api/delivery', '/api/restore') and method == 'POST':
        try:
            b = json.loads(body)
            res = set_delivery(b) if path == '/api/delivery' else restore(b)
        except Exception as ex:
            return await send(w, 400, json.dumps('Could not save: %s' % ex))
        return await send(w, 200, json.dumps(res if res is not None else 'ok'))
    if path == '/api/tank/offset' and method == 'POST':  # read the monitor's Magnus offset now (within a minute)
        om = str(jb(body).get('mac', '')).lower()
        if om not in cfg['tanks']:
            return await send(w, 400, '"unknown tank"')
        moff_want.add(om)
        moff_info.pop(om, None)
        return await send(w, 200, '"ok"')
    if path == '/api/tank/delete' and method == 'POST':
        dm = str(jb(body).get('mac', '')).lower()
        gone = cfg['tanks'].pop(dm, None) or {}
        if gone.get('group'):  # a link down to one tank is no link (as set_tank does)
            left = [t for t in cfg['tanks'].values() if t.get('group') == gone['group']]
            if len(left) == 1:
                left[0].pop('group', None)
        (cfg.get('alerted') or {}).pop(dm, None)
        poke_st.pop(dm, None)
        poke_info.pop(dm, None)
        clock_st.pop(dm, None)
        clock_info.pop(dm, None)
        moff_info.pop(dm, None)
        moff_want.discard(dm)
        moff_try.pop(dm, None)
        moff_seen.pop(dm, None)
        if (cfg.get('moff') or {}).pop(dm, None) is not None and not cfg['moff']:
            cfg.pop('moff')
        unset.clear(dm)  # (readings kept aside while the clock was unset: not for a tank that's gone)
        last_saved.pop(dm, None)
        save_cfg(cfg)
        return await send(w, 200, '"ok"')
    if path == '/api/wifi/scan':
        if not may_setup(auth, peer):  # (it blocks for seconds: not for anyone on the Wi-Fi to repeat)
            return await send(w, 401, json.dumps({'auth': 'login'}))
        nets = {}
        ph_on(2)
        try:
            found_nets = wlan.scan()
        finally:
            ph_off(2)
        note_seen(found_nets)
        for n in found_nets:
            s = n[0].decode('utf-8', 'replace')
            if s and (s not in nets or n[3] > nets[s]):
                nets[s] = n[3]
        return await send(w, 200, json.dumps([{'ssid': s, 'rssi': v} for s, v in
                                              sorted(nets.items(), key=lambda x: -x[1])]))
    if path == '/api/wifi/try' and method == 'POST':  # (signed in: in MUTATING)
        b = jb(body)
        ssid, pw = str(b.get('ssid') or ''), str(b.get('pw') or '')
        if not 0 < len(ssid.encode()) <= 32:
            return await send(w, 400, '"Pick a network"')
        if pw and not 8 <= len(pw) <= 63:
            return await send(w, 400, '"A Wi-Fi password is 8 to 63 characters"')
        if joining():
            return await send(w, 409, '"Already trying a network: wait a moment"')
        k = str(b.get('k') or '')[:16]  # (the page's own name for this attempt: how it knows the answer is its own)
        join[0] = {'ssid': ssid, 'pw': pw, 'state': 'trying', 'k': k}
        return await send(w, 200, json.dumps(join_view()))
    if path == '/api/setup/status':  # (the setup page, its phone already back on the home Wi-Fi, asking by name)
        j = join_view()  # only to the page that started it (its attempt key): nothing for anyone else
        j = dict(j, via_ap=on_ap(peer)) if j and j['k'] and q.get('k') == j['k'] else {}
        j['boot'] = BOOT  # (and which start this is, of which Pico: after Finish, the page waits for its next one)
        j['id'] = ':'.join('%02x' % c for c in wlan.config('mac'))
        return await send(w, 200, json.dumps(j), 'application/json\r\nAccess-Control-Allow-Origin: *')
    if path == '/api/setup/done' and method == 'POST':  # the setup network can go now (once joined): restart
        if not (wlan.isconnected() and cfg.get('ssid')):
            return await send(w, 409, '"Not on your Wi-Fi yet"')
        ap_hold[0] = 1  # (wifi_keeper restarts it within seconds, once no update is under way: one place decides)
        return await send(w, 200, '"ok"')
    if path == '/api/wifi' and method == 'POST':
        b = jb(body)
        if not b.get('ssid'):
            return await send(w, 400, '"Pick a network"')
        cfg['ssid'], cfg['pw'] = b['ssid'], b.get('pw', '')
        save_cfg(cfg)
        await send(w, 200, '"ok"')
        await asyncio.sleep(1)
        restart()
    if path == '/api/discover':  # the Sensors nearby list is open: listen actively for a while
        discover(120)
        return await send(w, 200, '"ok"')
    if path == '/hawki':
        return await send(w, 200, hawki_json())
    if path in ('/history', '/heating'):  # (one page: oil by tank, or the house's heating)
        return await send_page(w, 'hist.html', 'text/html; charset=utf-8', inm, gz)
    if path == '/common.js':
        return await send_page(w, 'common.js.html', 'text/javascript; charset=utf-8', inm, gz)
    if path in ('/api/hist', '/api/curve'):
        mac = q.get('mac', '').replace('%3A', ':').replace('%3a', ':').lower()
        if mac not in cfg['tanks']:
            return await send(w, 404, '"unknown tank"')
        if path == '/api/curve':
            t = cfg['tanks'][mac]
            if q.get('tank_l'):  # a trial whole-tank capacity (the history page fits it to receipts)
                try:
                    t = dict(t, tank_l=num(q['tank_l'], 1, 200000))
                except ValueError:
                    return await send(w, 400, '"bad tank_l"')
            return await send(w, 200, curve_json(t), cache=cc)
        if q.get('since'):  # only the readings from then on (the Tanks page's "today's readings")
            try:
                since = int(q['since'])
                n = os.stat(hist_name(mac))[6] // 6
                out = []
                with open(hist_name(mac), 'rb') as f:  # newest at the end: read backwards a block at a time
                    k = n
                    while k > 0:
                        a = max(0, k - 64)
                        f.seek(a * 6)
                        blk = f.read((k - a) * 6)
                        recs = [blk[i:i + 6] for i in range(0, len(blk), 6)]
                        keep = [r for r in recs if struct.unpack('<I', r[:4])[0] >= since]
                        out = keep + out
                        if len(keep) < len(recs) or len(out) > 200:
                            break
                        k = a
                return await send(w, 200, b''.join(out[-200:]), 'application/octet-stream')
            except (OSError, ValueError):
                return await send(w, 200, b'', 'application/octet-stream')
        try:
            return await send_file(w, hist_name(mac), 'application/octet-stream', cc)
        except OSError:
            return await send(w, 200, b'', 'application/octet-stream')
    if path == '/devices':  # (every Bluetooth device nearby, with raw adverts: signed in or maintenance only)
        if not (authed(auth) or cfg.get('maint') and q.get('t') == TOKEN):
            return await send(w, 401, json.dumps({'auth': 'login'}))
        f, a = q.get('name', '').lower(), q.get('addr', '').lower()
        out = {k: v for k, v in seen.items()
               if (not f or f in v['name'].lower()) and (not a or k.startswith(a))}
        return await send(w, 200, json.dumps({'uptime': mono_s(), 'now': time.time(),
                                              'count': len(seen), 'mem': gc.mem_free(), 'devices': out}))
    if maint:
        if path == '/reset':
            seen.clear()
            return await send(w, 200, '"ok"')
        if path == '/reboot':
            await send(w, 200, '"rebooting"')
            await asyncio.sleep(0.5)
            restart()
        if path == '/run':
            if radio_busy[0]:  # (the Pico is talking to a monitor: it would cut in on that)
                return await send(w, 409, '"busy asking a monitor to measure: try again in a minute"')
            g = {'ble': ble, 'seen': seen, 'start_scan': start_scan, 'scan_on': scan_on,
                 'hook': hook, 'asyncio': asyncio}
            try:
                exec(open(q['name']).read(), g)
                wd_hold[0] += 1
                try:
                    res = json.dumps(await g['run'](q))
                finally:
                    wd_hold[0] -= 1
            except Exception as ex:
                res = json.dumps({'error': repr(ex)})
            finally:
                hook[0] = None
                if not scan_on[0]:
                    scan_on[0] = True
                    start_scan()
            return await send(w, 200, res)
    await send(w, 404, '"not found"')
