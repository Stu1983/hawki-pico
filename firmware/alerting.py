"""The warnings: reorder level, a sudden drop (leak or theft), a low battery, a monitor gone quiet; how each is sent
(Pushover, ntfy), kept when a send fails and tried again, and re-armed. Moved out of core.py in v1.3.239 (as
services.py, heat.py and webreq.py were): every file an update sends must stay under 200 KB, and core.py was at
186 KB.

core.py calls bind(globals()) once everything this uses exists, then imports what it needs from here: the names bind() takes
are then the very same objects (core.py sets each once and never replaces it: tests/test_split.py checks). Runs on
MicroPython (the Pico) only.
"""
import asyncio, json, os, struct, time


# (no placeholders here: the tests pick core.py's top-level names out of core.py + alerting.py, and a 'cfg = None'
# after core.py's would win)


def bind(g):
    for k in ('MODES', 'above', 'cfg', 'drops', 'hawki', 'hist_name', 'listener', 'make_room', 'mono_s', 'note_oom', 'notify', 'notify_done', 'num', 'ph_off', 'ph_on', 'reading', 'rm', 'save_cfg', 'send', 'tlsres', 'wlan'):
        globals()[k] = g[k]


# ---------- notifications ----------
# cfg['notify'] = {po_user, po_token, ntfy_topic, ntfy_host, reorder (bool)}; secrets never leave the Pico.
# cfg['alerted'][mac] = {'reorder': epoch}: what has been sent, so a restart doesn't repeat it.
REARM_L = 100  # an alert re-arms once the tank is this far back above its level (i.e. after a delivery)


def notify_view():
    n = cfg.get('notify') or {}
    t = n.get('ntfy_topic') or ''
    return {'channels': notify.channels(n), 'po_user': bool(n.get('po_user')), 'po_token': bool(n.get('po_token')),
            'ntfy_topic': (t[:3] + '…') if t else '', 'ntfy_host': n.get('ntfy_host') or 'ntfy.sh',
            'reorder': n.get('reorder', True), 'drops': n.get('drops', True), 'battery': n.get('battery', True), 'silent': n.get('silent', True),
            'burner_lph': n.get('burner_lph', 6)}


def set_notify(b):
    try:
        _set_notify(b)
    finally:
        notify_done()  # (its checks done, the settings refused too: let go)


def _set_notify(b):
    n = dict(cfg.get('notify') or {})
    if 'po_user' in b:
        n['po_user'] = notify.ok_key(b['po_user'], 'Pushover user key')
    if 'po_token' in b:
        n['po_token'] = notify.ok_key(b['po_token'], 'Pushover app token')
    if 'ntfy_topic' in b:
        n['ntfy_topic'] = notify.ok_topic(b['ntfy_topic'])
    if 'ntfy_host' in b:
        n['ntfy_host'] = notify.ok_host(b['ntfy_host'])
    for k in ('reorder', 'drops', 'battery', 'silent'):
        if k in b:
            n[k] = bool(b[k])
    if b.get('burner_lph') not in (None, ''):
        n['burner_lph'] = num(b['burner_lph'], 1, 30)
    cfg['notify'] = {k: v for k, v in n.items() if v not in ('', None)}
    save_cfg(cfg)


alert_back = [0, 0]  # after a send where every channel failed: mono_s() of the next try, and the wait


sending = []  # (mac, k) of warnings being sent right now


async def send_alert(title, msg, urgent=False, force=False, mark=None, only=None):
    # mark: {'mac', 'k': the alerted key its caller sets once sent}: for an alert a memory restart cuts off, and so
    # the same warning is never sent twice at once (its own check and the replay after a restart, both waiting here)
    key = (mark.get('mac'), mark.get('k')) if mark else None
    if key in sending:
        return {'held': 'already being sent'}
    if key:
        sending.append(key)
    try:
        return await _send_alert(title, msg, urgent, force, mark, only)
    finally:
        notify_done()  # (sent or not, its out-of-memory mark read: notify.py let go)
        if key in sending:
            sending.remove(key)


async def _send_alert(title, msg, urgent, force, mark, only=None):
    # a failed send is tried again by the caller every 5 minutes; while the internet is down each try blocks the
    # Pico on DNS and TLS for nothing, so after a failure wait 5 minutes, doubling to 30 (the test button: always)
    if not (force or urgent) and mono_s() < alert_back[0]:  # (urgent: a sudden drop is only checked on new readings, so never held)
        return {'held': 'waiting after a failed send'}
    await asyncio.sleep(0)
    make_room()
    try:
        send = notify.send  # (notify.py loaded now, v1.3.173)
    except MemoryError:
        send = None
    if send is None:  # (no room even to load it: as a channel that ran out of memory, so a restart and the replay
        res, oom_hit = {'notify': 'out of memory loading the alert code'}, True  # after it still come)
    else:
        ph_on(7)
        try:
            res = send(cfg.get('notify'), title, msg, urgent, only) if only else send(cfg.get('notify'), title, msg, urgent)  # blocks ~1-2 s per channel (TLS)
        finally:
            ph_off(7)
            tlsres.take()  # (the block held for TLS, back after the alert's connections)
        oom_hit = notify.oom[0]
    print('notify', title, res)
    if 'ok' in res.values():
        alert_back[0] = alert_back[1] = 0
        note_oom(False)
    elif res:
        alert_back[1] = min(1800, max(300, alert_back[1] * 2))
        alert_back[0] = mono_s() + alert_back[1]
        if oom_hit:
            note_oom(True, None if force else {'title': title, 'msg': msg, 'urgent': urgent, 'mark': mark})
    return res


DUE_MAX_S = 24 * 3600  # an alert not delivered is tried again for a day at most


due_unsaved = [False]  # a change to the warnings (sent, due, armed again) not yet written to config.json (its save failed)


def save_alerts():
    # every change to the warnings' state: one whose save fails is written by flush_due() as soon as it can be (a
    # cancelled warning came back after a restart, Codex)
    due_unsaved[0] = True
    save_cfg(cfg)
    due_unsaved[0] = False


async def deliver(mac, k, title, msg, urgent=False, raw=None, a=None):
    # One of a monitor's warnings (k: drop, battery, silent, reorder) to the phone(s). Whatever it didn't reach - every
    # channel, or one of two - is kept (cfg alerted[mac]['due'][k]) and tried again by alerts() every few minutes until
    # it's delivered or no longer true (Codex 2026-12-08: a sudden drop whose sends failed was never sent once its
    # readings left the window; one channel's success left the other person without it for good; a battery warning's
    # retry waited for a new measurement). alerted[mac][k]: when it reached a channel (its own check sends it no more).
    if a is None:  # (a: the monitor's alerted record, as its caller has it)
        a = cfg.setdefault('alerted', {}).setdefault(mac, {})
    due = a.get('due') or {}
    d = due.get(k)
    only = d.get('only') if d else None
    res = await send_alert(title, msg, urgent, mark={'mac': mac, 'k': k, 'raw': raw}, only=only)
    if 'held' in res:  # (being sent already - a replay, or its own check: that one keeps its state; two kept it, Codex)
        return res
    due = a.get('due') or {}  # (as it is now: another warning's deliver may have changed it while this one was sent -
    d = due.get(k)            # one of the two was lost, Codex)
    want = only or notify.channels(cfg.get('notify'))
    got = [c for c in want if res.get(c) == 'ok']
    left = [c for c in want if c not in got]
    now = int(time.time())
    if got:
        a[k] = now
        if k == 'silent' and raw is not None:
            a['silent_raw'] = raw
    nd = {'t': d.get('t', now) if d else now, 'title': title, 'msg': msg, 'u': bool(urgent), 'only': left, 'raw': raw} if left else None
    if nd != d:
        if nd:
            due[k] = nd
            a['due'] = due
        else:
            due.pop(k, None)
            if not due:
                a.pop('due', None)
    if nd != d or got or due_unsaved[0]:  # (a save that failed - a full flash - is tried again even when nothing
        save_alerts()                     # changed: the replay file went on the strength of it, Codex)
    return res


def flush_due():
    # a warnings-due change whose save failed (a full flash): written as soon as it can be, delivered or not (Codex)
    if due_unsaved[0]:
        try:
            save_cfg(cfg)
            due_unsaved[0] = False
        except Exception as ex:
            print('alerts save err', ex)


async def resend_due(n):
    # alerts() with a channel to send to: each warning not yet delivered, again (send_alert's wait after a failure
    # still applies), dropped once it's a day old or no longer true (redo_stale's tests)
    now = time.time()
    for mac, a in list((cfg.get('alerted') or {}).items()):
        due = a.get('due') if isinstance(a, dict) else None
        for k, d in list((due or {}).items()):
            why = None if isinstance(d, dict) and d.get('title') else 'unreadable'
            why = why or redo_stale({'t': d.get('t'), 'mark': {'mac': mac, 'k': k, 'raw': d.get('raw')}}, n, now, DUE_MAX_S, False)
            if why:
                print('alert not sent:', k, mac, why)
                due.pop(k, None)
                if not due:
                    a.pop('due', None)
                save_alerts()
                continue
            await deliver(mac, k, str(d['title']), str(d.get('msg', '')), bool(d.get('u')), d.get('raw'), a)


def is_due(a, k):
    return k in (a.get('due') or {})


def armed_any(a, k, mac):
    # the warning sent, still due, or waiting to be sent again after a memory restart: something to end when it's over
    r = alert_redo[0]
    m = (r.get('mark') or {}) if isinstance(r, dict) else {}
    return a.get(k) or is_due(a, k) or m.get('mac') == mac and m.get('k') == k


def undue(a, k, mac=None):
    # a warning armed again (over: a new battery, a refill, readings again): no longer due either - nor to be sent again
    # after a memory restart (its replay went to every channel once it wasn't due, Codex)
    due = a.get('due') or {}
    due.pop(k, None)
    if not due:
        a.pop('due', None)
    r = alert_redo[0]
    m = (r.get('mark') or {}) if isinstance(r, dict) else {}
    if mac is not None and m.get('mac') == mac and m.get('k') == k:
        alert_redo[0] = None
        rm('alert.redo')


recent = {}  # mac -> [(epoch, mm)] of the last few hours, for the sudden-drop check (distances, so a tank edit re-maps them)


def seed_recent(mac):
    # after a restart: the last few saved readings, so a drop isn't missed across a reboot
    try:
        n = os.stat(hist_name(mac))[6] // 6
        with open(hist_name(mac), 'rb') as f:
            f.seek(max(0, n - 8) * 6)
            raw = f.read()
        recent[mac] = [(ts, mm) for ts, mm in (struct.unpack('<IH', raw[i:i + 6]) for i in range(0, len(raw) - 5, 6))
                       if mm != 16383 and ts > time.time() - drops.WINDOW]
    except Exception:
        recent[mac] = []


async def drop_check(mac, t, lvl):
    # a new reading: oil going faster than the burner could burn it -> urgent alert (at most every 12 h)
    tank = cfg['tanks'].get(mac)
    if tank is None or mode_of(tank) == 'off':  # (off: not watched)
        return
    if mac not in recent:
        seed_recent(mac)
    r = recent[mac]
    if not r or r[-1][0] != t:  # (just after a restart the seed already holds this reading)
        r.append((t, lvl))
    r[:] = [x for x in r if t - x[0] <= drops.WINDOW][-10:]
    n = cfg.get('notify') or {}
    if not (n.get('drops', True) and notify.channels(n)):
        return
    try:  # the tank's litres in a 5 mm step, on average: on a big tank one ordinary step is more than 15 L
        slack = max(drops.SLACK, 2.5 * above(tank) / (float(tank['height_cm']) * 10) * 5)
    except Exception:
        slack = drops.SLACK
    hit = drops.check([(ts, reading(tank, mm)[0]) for ts, mm in r], float(n.get('burner_lph', 6)), slack)  # current shape
    a = cfg.setdefault('alerted', {}).setdefault(mac, {})
    if hit and time.time() - a.get('drop', 0) > 12 * 3600 and not is_due(a, 'drop'):  # (due: alerts() is trying it again)
        await deliver(mac, 'drop', '%s: oil dropping fast' % tank.get('name', mac),
                      '%d L gone in %.0f hours.\nMore than the burner can use (%s L/h).\nCheck for a leak or theft.'
                      % (hit[0], max(1, hit[1]), n.get('burner_lph', 6)), urgent=True, a=a)


BATT_LOW = 65     # % (of the monitor's 2.00-3.20 V range: 2.78 V): tell the phone once at or below this. The Magnus
                  # app says BAD, replace soon, at 62%
BATT_REARM = 75   # %: a new battery (back at or above this) arms it again
batt_seen = {}    # mac -> [last payload counted, lows in a row, highs in a row]


def batt_of(d):
    # the battery field, or None for the placeholder a monitor sends just after a battery change (its clock at 0,
    # battery 1%; seen 2026-11-20, still so after it began measuring again). Only that pair: a real battery is kept
    return None if starting(d) else d.get('battery')


def starting(d):
    return d.get('timestamp') == 0 and (d.get('battery') or 0) <= 1


async def battery_check(n, mac, t, d, a, can=True):
    # Counts MEASUREMENTS (the monitor repeats each hourly one in between), so it takes three hourly
    # readings in a row to alert (one cold reading doesn't), and three good ones to re-arm. can: a channel to send to
    # (the counting goes on without one, or offline)
    b = batt_of(d)
    if b is None:
        return
    st = batt_seen.setdefault(mac, [None, 0, 0])
    if d.get('raw') is None or d.get('raw') != st[0]:  # (the same measurement again counts once - and only the counting:
        st[0] = d.get('raw')                            # a send that failed is tried again without a new one, Codex)
        st[1] = st[1] + 1 if b <= BATT_LOW else 0
        st[2] = st[2] + 1 if b >= BATT_REARM else 0
        if armed_any(a, 'battery', mac) and st[2] >= 3:
            a.pop('battery', None)  # new battery
            undue(a, 'battery', mac)  # (a warning still due for a channel: over, never sent later for the next one, Codex)
            save_alerts()
    if can and n.get('battery', True) and not a.get('battery') and not is_due(a, 'battery') and st[1] >= 3:
        await deliver(mac, 'battery', '%s: monitor battery low' % t.get('name', mac),
                      'Battery at %.2f V (a new one: about 3.0 V).\nReplace it soon, or readings stop.' % (2 + 1.2 * b / 100), a=a)


SILENT_H = 6  # hours with no new measurement before saying so
quiet_clock = {'start': None, 'prev': None}  # when the clock-based count began; the previous check's time


def quiet_since_start(now, mono=None):
    # The moment silence is counted from at the earliest: the first check with a set clock, and again after
    # the clock jumps (an NTP correction), so neither a restart nor a correction looks like hours of silence.
    # mono (mono_s()): a jump is the clock moving other than the time that passed - never a long gap between checks
    # (alerts() checked it only with Wi-Fi up: each time it came back started the count again, Codex 2026-12-08)
    q = quiet_clock
    if mono is None:
        if q['start'] is None or q['prev'] is None or not 0 <= now - q['prev'] <= 900:  # checks come every 5 min
            q['start'] = now
        q['prev'] = now
        return q['start']
    p = q['prev']
    if q['start'] is None or not isinstance(p, tuple) or abs((now - p[0]) - (mono - p[1])) > 300:
        q['start'] = now
    q['prev'] = (now, mono)
    return q['start']


async def silent_check(n, mac, t, e, now, start, a, rx=None, can=True):
    # e: the listener's record for this monitor (None if not heard since boot). A new measurement every hour
    # is normal; none for SILENT_H hours means a flat battery, a fault, or out of range. Once, until it's back.
    # rx: when it was last heard. Still heard (its last reading repeated, or its own clock not moving on): it has
    # stopped measuring, said so, not "out of range".
    if now < 1.7e9:
        return  # clock not set yet
    # a genuinely new measurement (not just heard again after a restart, nor a payload with its own clock stood still)
    chg = None if e is None else e['prog'] if 'prog' in e else e.get('chg')
    if armed_any(a, 'silent', mac) and chg is not None and now - chg < SILENT_H * 3600 and e.get('raw') != a.get('silent_raw'):
        a.pop('silent', None)  # a different, recent reading from the one we were stuck on: arm it again
        a.pop('silent_raw', None)
        undue(a, 'silent', mac)
        save_alerts()
    last = None if e is None else (chg or e.get('first'))
    since = max(last or 0, start)
    if can and n.get('silent', True) and not a.get('silent') and not is_due(a, 'silent') and now - since > SILENT_H * 3600:
        h = (now - since) // 3600
        if e is not None and rx is not None and 0 <= now - rx <= 1800:
            msg = ('%s: monitor stopped measuring' % t.get('name', mac),
                   'Still heard, but nothing new for %d hours (or its clock stopped).\nTake its batteries out for a minute: '
                   'that usually restarts it.\nThe Pico sets its clock afterwards.' % h)
        else:
            msg = ('%s: no readings' % t.get('name', mac),
                   'No new reading for %d hours.\nIts battery may be flat, or it may be out of range.' % h)
        await deliver(mac, 'silent', msg[0], msg[1], raw=None if e is None else e.get('raw'), a=a)


low_seen = {}  # mac -> [payload of the last reading counted, low readings in a row, when it first read low]


def low_confirmed(mac, raw, low, now):
    # two hourly readings in a row at or below the reorder level before warning (like the battery and drop checks:
    # one bad reading mustn't send "time to order oil"); the same reading repeats every 4 s and counts once. Or low
    # for 70 minutes on end (a sensor whose payload stopped changing). Not low now: starts again (a changed reorder
    # level or tank shape counts at once).
    e = low_seen.setdefault(mac, [None, 0, None])
    if not low:
        e[0], e[1], e[2] = raw, 0, None
        return False
    if raw != e[0]:
        e[0], e[1] = raw, e[1] + 1
    if e[2] is None:
        e[2] = now
    return e[1] >= 2 or now - e[2] >= 70 * 60


def mode_of(t):
    m = t.get('mode')
    return m if m in MODES else 'standby' if t.get('isolated') else 'use'


def reserve_of(t):
    return float(t['reserve_l']) if t.get('reserve_l') is not None else 200.0


def reorder_alert(mac, t, lit):
    # (title, message) for an in-use tank at its reorder level: switch to a standby tank that still has oil above
    # its own reorder level (the fullest), or order oil when there is none
    name, reserve, spare = t.get('name', mac), reserve_of(t), None
    for m2, t2 in cfg['tanks'].items():
        if m2 == mac or mode_of(t2) != 'standby':
            continue
        d2 = hawki.get(m2) or {}
        if d2.get('level') in (None, 16383) or 'bad_level' in d2 or time.time() - d2.get('rx', 0) > 3 * 3600:
            continue  # (no fresh, good reading: can't say it has oil)
        l2 = reading(t2, d2['level'])[0]
        if l2 is not None and l2 > reserve_of(t2) and (spare is None or l2 > spare[1]):
            spare = (t2.get('name', m2), l2)
    if spare:
        return ('%s is low - switch to %s' % (name, spare[0]),
                '%d L left in %s.\n%s has %d L ready.' % (lit, name, spare[0], spare[1]))
    return ('%s: time to order oil' % name, '%d L left.\nYour reorder level is %d L.' % (lit, reserve))


def read_note(name):
    try:
        with open(name) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except Exception:
        return None


# an alert a memory restart cut off (note_oom). Its file stays until it is sent or no longer true, so another
# restart before then doesn't lose it.
alert_redo = [read_note('alert.redo')]
REDO_SETTING = {'drop': 'drops', 'battery': 'battery', 'silent': 'silent', 'reorder': 'reorder'}


def redo_stale(r, n, now, max_age=6 * 3600, sent=True):
    # still worth sending? Not if old, its tank has gone or been turned off, its warning was turned off, its own
    # check has sent it meanwhile, or what it warns about is over (a new measurement; the tank filled up)
    m = r.get('mark') or {}
    k, mac = m.get('k'), m.get('mac')
    if now - (r.get('t') or 0) > max_age:
        return 'old'
    if not m:
        return None
    t = cfg['tanks'].get(mac)
    if t is None or mode_of(t) == 'off':
        return 'tank gone or off'
    if not n.get(REDO_SETTING.get(k, k), True):
        return 'warning turned off'
    a = (cfg.get('alerted') or {}).get(mac) or {}
    if sent and a.get(k) and a[k] >= (r.get('t') or 0):  # (sent=False: deliver's own, where one channel had it)
        return 'already sent'
    e = listener.s.get(mac) or {}
    chg = e['prog'] if 'prog' in e else e.get('chg')
    if k == 'silent' and (chg is not None and (sent or chg > (r.get('t') or 0)) or e.get('raw') is not None and e['raw'] != m.get('raw')):
        return 'readings again'  # (a new measurement since this start - for deliver's own, since the warning: one from
        # before it, the monitor then going quiet, dropped the warning for the channel that missed it, Codex - or the
        # one heard now isn't the stuck one)
    if k == 'reorder' and mode_of(t) != 'use':
        return 'not in use'  # (standby: no warning of its own)
    d = hawki.get(mac) or {}
    if k == 'battery' and batt_of(d) is not None and batt_of(d) > BATT_LOW:
        return 'battery fine now'
    if k == 'reorder' and d.get('level') not in (None, 16383):
        lit = reading(t, d['level'])[0]
        if lit is not None and lit > reserve_of(t):
            return 'filled up'
    return None


async def resend_cut_off():
    # ...once the clock is set, then marked sent the way its own check would mark it (so that check doesn't send
    # it again when its counts catch up)
    r = alert_redo[0]
    if not r or time.time() < 1700000000:
        return
    why = redo_stale(r, cfg.get('notify') or {}, time.time())
    if why and due_unsaved[0]:  # (its 'sent' maybe only in memory, the save failed: a restart would send it again, Codex)
        return
    if why:
        print('cut-off alert dropped:', why)
        alert_redo[0] = None
        rm('alert.redo')
        return
    m = r.get('mark') or {}
    k = m.get('k') if m.get('k') in REDO_SETTING else None
    if k and m.get('mac'):  # (one of a monitor's warnings: as its own check sends it - only to the channels still due, if
        # it is; those it doesn't reach become due, also when it wasn't yet: cut off before deliver kept it, Codex)
        a = cfg.setdefault('alerted', {}).setdefault(m['mac'], {})
        res = await deliver(m['mac'], k, str(r.get('title', '')), str(r.get('msg', '')), bool(r.get('urgent')), m.get('raw'), a)
        if ('ok' in res.values() or is_due(a, k)) and not due_unsaved[0]:  # (delivered, or kept as due - and saved:
            # deliver's retries have it from here)
            alert_redo[0] = None
            rm('alert.redo')
        return
    res = await send_alert(str(r.get('title', '')), str(r.get('msg', '')), bool(r.get('urgent')), mark=m or None)
    if 'ok' in res.values():
        alert_redo[0] = None
        rm('alert.redo')


async def alerts():
    # Every few minutes: tell the phone(s) once when a tank reaches its reorder level, a monitor's battery is low,
    # or a monitor has gone quiet.
    await asyncio.sleep(120)
    while True:
        try:
            # the readings are counted, the warnings armed again and the silence timed at every check; only the sending
            # waits for Wi-Fi and a channel (all of it waited: a refill seen offline left the reorder warning sent, and
            # a monitor silent for a day while the Wi-Fi came and went every few hours never said so, Codex 2026-12-08)
            n = cfg.get('notify') or {}
            can = bool(notify.channels(n)) and wlan.isconnected()
            start = quiet_since_start(time.time(), mono_s())
            flush_due()
            if can:
                await resend_cut_off()
                await resend_due(n)
            al = cfg.setdefault('alerted', {})
            for mac, t in list(cfg['tanks'].items()):
                if mode_of(t) == 'off':
                    continue  # off: no warnings at all, not even about its monitor
                d = hawki.get(mac) or {}
                a = al.setdefault(mac, {})
                fresh = time.time() - d.get('rx', 0) <= 3 * 3600  # (judged before any slow send below)
                try:
                    await silent_check(n, mac, t, listener.s.get(mac), time.time(), start, a, d.get('rx'), can)
                except Exception as ex:
                    print('silent alert err', ex)
                if not fresh:
                    continue  # not heard lately: nothing current to go on
                try:  # (its own try: it must never stop the reorder check)
                    await battery_check(n, mac, t, d, a, can)
                except Exception as ex:
                    print('battery alert err', ex)
                lvl = d.get('level')
                if lvl in (None, 16383) or 'bad_level' in d:
                    continue  # no reading, or the latest was a misread (the level shown is an older one)
                lit = reading(t, lvl)[0]
                if lit is None:
                    continue
                reserve = reserve_of(t)
                low2 = low_confirmed(mac, d.get('raw'), lit <= reserve, time.time())
                if armed_any(a, 'reorder', mac) and lit >= reserve + REARM_L:
                    a.pop('reorder', None)  # topped up (in any mode): arm it again
                    undue(a, 'reorder', mac)
                    save_alerts()
                elif can and mode_of(t) == 'use' and n.get('reorder', True) and not a.get('reorder') and not is_due(a, 'reorder') and lit <= reserve and low2:  # (standby: no warning of its own)
                    await deliver(mac, 'reorder', *reorder_alert(mac, t, lit), a=a)
        except Exception as ex:
            print('alerts err', ex)
        await asyncio.sleep(300)
