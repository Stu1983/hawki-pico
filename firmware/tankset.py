"""A tank's settings saved, and settings + deliveries restored from a backup (moved out of core.py in v1.3.190).
core loads this for set_tank / restore only (core._tankset: bind() first) and lets it go after: 2.7 KB of code not
held on the heap for good. Runs on MicroPython (the Pico); the tests run it on CPython."""
import json, os, time

NEEDS = ('MEASURED_KEYS', 'MODES', 'SHAPES', 'STAGE', 'above', 'cfg', 'clean_delivery', 'hawki', 'link', 'litres_many', 'load_deliv', 'load_json', 'num', 'restore_groups', 'rm', 'save_cfg', 'save_deliv', 'whole')  # (from core: bound in at each use, before anything here runs)


def bind(g):
    for k in NEEDS:
        globals()[k] = g[k]


def isolated_since(new, old):
    # When the valve was closed (epoch), so only readings after it are held: marking a tank isolated today must
    # not rewrite the use it had before. The form sends true; a backup sends the time. True = since ever (older
    # settings, or the clock not set yet).
    now = time.time()
    clock = now >= 1700000000  # (not set yet just after boot: then it can't say a time is in the future)
    for v in (new, old):
        if type(v) is int and 1500000000 <= v and (not clock or v <= now + 86400):
            return v
    return int(now) if clock else True


def check_shape(t):
    # Each setting is checked on its own range, but some combinations break the model so the litres go DOWN as the
    # oil rises (window widths typed in mm, a capacity far below the box's size): refuse those
    shapes = [t]
    if t.get('tank_l') not in (None, ''):  # and the whole tank, floor to monitor (the part below the outlet too)
        shapes.append(whole(t))
    for s in shapes:
        H, low = int(float(s['height_cm']) * 10), None
        for x in litres_many(s, range(0, H + 1, 5)):  # distance from the monitor: 0 = full, so litres only go down
            if x is None:
                continue
            if low is not None and x > low + 0.5:  # (against the lowest so far: small steps up add up)
                if t.get('window_model') == 'measured':
                    raise ValueError('with these window sizes the oil would go down as it rises: check they are in cm')
                raise ValueError('with this capacity the oil would go down as it rises: check the capacity and the sizes')
            low = x if low is None else min(low, x)


def set_tank(b, restore=False):
    mac = str(b.get('mac', '')).lower()
    if len(mac) != 17 or not restore and mac not in hawki and mac not in cfg['tanks']:
        raise ValueError('unknown sensor')
    shape = b.get('shape', 'cuboid')
    if shape not in SHAPES:
        raise ValueError('bad shape')
    t = {'name': (str(b.get('name') or '').strip() or mac)[:24], 'shape': shape,
         'height_cm': num(b['height_cm'], 10, 500),
         'windows': int(num(b.get('windows', 0), 0, 2))}
    for k in ('reserve_l', 'unusable_l'):
        if b.get(k) not in (None, ''):
            t[k] = num(b[k], 0, 100000)
    # In use (no 'mode'): counted, warns. Standby (valve shut, oil waiting): its oil counts in the total, its readings
    # from 'isolated' (when it stopped being in use) never count as use, no reorder warning of its own. Off (empty, or
    # just not wanted): left out of totals, forecasts and warnings; its readings are still saved. (Older settings:
    # 'isolated' without a mode = standby.)
    old = cfg['tanks'].get(mac) or {}
    mode = b.get('mode') or (('off' if old.get('mode') == 'off' else 'standby') if b.get('isolated') else 'use')
    if mode not in MODES:  # (a form without modes ticks Isolated for an off tank too: it stays off)
        raise ValueError('bad mode')
    if mode != 'use':
        t['mode'] = mode
        t['isolated'] = isolated_since(b.get('isolated'), old.get('isolated'))
    if b.get('outlet_cm') not in (None, ''):  # ground to the top of the outlet (any shape)
        t['outlet_cm'] = num(b['outlet_cm'], 0, 1000)
    if shape == 'cuboid':
        t['length_cm'] = num(b['length_cm'], 1, 2000)
        t['width_cm'] = num(b['width_cm'], 1, 2000)
        if b.get('window_model') == 'measured':
            t['window_model'] = 'measured'
            for k in MEASURED_KEYS:
                if b.get(k) not in (None, ''):
                    t[k] = num(b[k], 0, 1000)
            ribs = b.get('ribs_cm') or []
            if isinstance(ribs, str):
                ribs = [x for x in ribs.replace(';', ',').split(',') if x.strip()]
            t['ribs_cm'] = [num(x, 0, 1000) for x in ribs][:6]
            if t['windows'] and not ('win_bottom_cm' in t and 'win_top_cm' in t and 'win_outer_w_cm' in t):
                raise ValueError('measured windows need bottom, top and outer width')
            if not restore and t['windows'] and t.get('win_flat_cm', 0) > t['width_cm']:
                raise ValueError('the flat middle of the windows can\'t be longer than the tank is wide')
    if b.get('tank_l') not in (None, ''):
        # the whole tank (spec sheet): the usable part above the outlet is worked out from the shape
        t['tank_l'] = num(b['tank_l'], 1, 200000)
        t['capacity_l'] = round(above(t), 1)
        if t['capacity_l'] < 1:
            raise ValueError('the capacity is too small for that outlet height')
    else:
        t['capacity_l'] = num(b['capacity_l'], 1, 100000)
    if not restore:  # (a backup is taken as it was saved: refusing it would refuse the whole import)
        check_shape(t)
    link(cfg['tanks'], mac, t, b, restore)
    if not restore:
        save_cfg(cfg)


def restore_deliveries(dl, known):
    # {mac: [records]} from a backup, every record checked before anything is saved
    out = {}
    for mac, lst in (dl or {}).items():
        mac = str(mac).lower()
        if mac not in known:
            raise ValueError('deliveries for a tank that is not set up: %s' % mac)
        if not isinstance(lst, list):
            raise ValueError('bad deliveries for %s' % mac)
        out[mac] = [clean_delivery(x) for x in lst]
    return out


def restore(b):
    # Settings + deliveries from a backup, all or nothing. A tank's 200 receipts don't fit one request, so the
    # page first sends deliveries in batches ('part': 'first' starts, 'more' adds) which only go into STAGE (each
    # checked as it comes); then the settings with 'staged': true, and only then is anything replaced: settings
    # and every staged tank's deliveries together, after all of it has been checked. A failed batch changes nothing.
    d = load_deliv()  # (a read error stops here, before anything changed)
    imp = str(b.get('import') or '')[:40]  # which import the batches belong to (two at once must not mix)
    if b.get('part') in ('first', 'more'):
        st = {'id': imp, 'd': {}} if b['part'] == 'first' else load_json(STAGE, STAGE + '.bad')
        if st.get('id') != imp:
            raise ValueError('another import is running: try again in a minute')
        n = 0
        for mac, lst in (b.get('deliveries') or {}).items():
            if not isinstance(lst, list):
                raise ValueError('bad deliveries for %s' % mac)
            st['d'].setdefault(str(mac).lower(), []).extend(clean_delivery(x) for x in lst)
            n += len(lst)
        with open(STAGE + '.tmp', 'w') as f:
            json.dump(st, f)
        os.rename(STAGE + '.tmp', STAGE)
        return n
    tanks = restore_groups(cfg['tanks'], {str(k).lower(): v for k, v in (b.get('tanks') or {}).items()})
    dl = {str(k).lower(): v for k, v in (b.get('deliveries') or {}).items()}
    if b.get('staged'):
        st = load_json(STAGE, STAGE + '.bad')
        if st.get('id') != imp:
            raise ValueError('another import is running: try again in a minute')
        dl.update(st.get('d') or {})
    new = restore_deliveries(dl, set(cfg['tanks']) | set(tanks))
    was = json.dumps(cfg['tanks'])
    try:
        for mac, t in tanks.items():
            set_tank(dict(t, mac=mac), restore=True)
    except Exception:  # a bad tank in the backup leaves the settings as they were
        cfg['tanks'] = json.loads(was)
        raise
    save_cfg(cfg)
    for mac, lst in new.items():
        d[mac] = sorted({x['t']: x for x in lst}.values(), key=lambda x: x['t'])[-200:]  # (one per time: the last)
    save_deliv(d)
    rm(STAGE)
    return len(tanks)
