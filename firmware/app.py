# The front door: main.py imports app (main.py itself never comes over the air), and this loads the app (core.py).
# An update asked for (the note upd.want: the Install button, or an install that ran out of memory and restarted to
# try again) is installed HERE first, before the app is loaded. Loading the app's ~180 KB of source leaves the heap
# in pieces too small for the TLS an install needs: on 2026-11-27, 256 KB free but no block over 12 KB, and v1.3.46
# would not install even straight after a restart. Here only Wi-Fi, the clock and updater.py are in memory.
import gc, json, os, time, machine


# ---- How far each start got, kept on the flash (a power cut wipes the watchdog's registers; this stays). A letter is
# added to TRAIL here ('a': app.py has begun) and again just before the app is loaded ('c'); the app reads the file
# and removes it (core.start_trail). An ordinary start therefore leaves 'ac'. After a Pico that sat dead until its plug
# was pulled (2026-12-05, and twice on 2026-12-06 after ordinary restarts: no light, off the network for hours), the
# first start that works reads what the dead ones left as well: 'ac' alone: nothing here ran at all while it was dead;
# 'aac': one start began and never reached the app; 'aaaa...': it began over and over (the watchdog restarting it).
# ('aiac' is usual too: a start that installed an update and restarted, 'ai', then the new version's 'ac'. And 'acac':
# a start got as far as loading the app and stopped before the app had read the trail.)
TRAIL = 'start.trl'
TRAIL_MAX = 48  # (letters kept: a Pico restarting every 8 s for a day must not write the flash 10,000 times)


def _trail(c):
    try:
        try:
            n = os.stat(TRAIL)[6]
        except OSError:
            n = 0
        if n < TRAIL_MAX:
            with open(TRAIL, 'a') as f:
                f.write(c)
    except Exception as ex:
        print('trail', repr(ex))


_trail('a')

# ---- The start, watched. The app's own watchdog (core.wd_start) only begins once the app is up and serving; a Pico
# that hung before that (2026-12-05: after an ordinary restart it never joined the network, and stayed that way for
# 95 minutes until its plug was pulled) had nothing to restart it. So the chip's watchdog is on from here: it resets
# the Pico 8 s after it was last fed, and a hard timer (an interrupt) feeds it every second for the next WD_START_S,
# by which time the app has taken over (wd_stop). Stuck with interrupts dead: restarted after 8 s; stuck any other
# way: after WD_START_S. An install here has WD_INSTALL_S; an app that stops with an error is fed for good, as its
# own watchdog does it (main.py's rescue server runs on, and restarts by itself after 15 idle minutes).
WD_START_S = 300
WD_INSTALL_S = 2 * 3600  # (as core.WD_HOLD_S: each of an update's files has 2 minutes)
_wd = [None, WD_START_S, None]  # the watchdog; the seconds it is still fed for (-1: for good); the timer
_was = [0, 0]  # the scratch registers as the last start left them (core.wd_read: what it was doing if it froze)


def _wd_feed(_t):  # (an interrupt: ints only, nothing allocated)
    w, n = _wd[0], _wd[1]
    if w is None or n == 0:
        return
    if n > 0:
        _wd[1] = n - 1
    w.feed()


def wd_on():
    """The watchdog on this start? (core.py: a restart by it before the app's own is on is then a freeze too)"""
    return _wd[0] is not None


def wd_was():
    return _was[0], _was[1]


def wd_stop():
    """The app's own watchdog is on and fed (core.wd_start): this one's timer goes. Returns the seconds it had left."""
    left, _wd[1] = _wd[1], 0
    try:
        _wd[2].deinit()
    except Exception:
        pass
    _wd[2] = None
    return left


def _wd_scr():
    import sys
    return (0x400d8000 if 'RP2350' in getattr(sys.implementation, '_machine', '') else 0x40058000) + 0x0c


try:  # (the feeding first: a watchdog with nothing to feed it would restart the Pico every 8 s)
    _wd[2] = machine.Timer(mode=machine.Timer.PERIODIC, period=1000, callback=_wd_feed, hard=True)
    _wd[0] = machine.WDT(timeout=8000)
    _was[0], _was[1] = machine.mem32[_wd_scr()], machine.mem32[_wd_scr() + 4]  # (kept for core.wd_read before...)
    machine.mem32[_wd_scr()] = 0x4BFC8000  # (...this start's own: last step 0xFC = starting up, watched)
    machine.mem32[_wd_scr() + 4] = 0  # (the time of the last start's last beat: not when this one froze)
except Exception as ex:  # (an older MicroPython: as before)
    print('start watchdog', repr(ex))

OOM_WHY = 'not enough memory even before the app started'


def _take(name):
    try:
        with open(name) as f:
            d = json.load(f)
    except Exception:
        d = None
    try:
        os.remove(name)  # (read once: a note that crashes the start must not be acted on at every start)
    except OSError:
        return None  # (one that can't be removed would be acted on at every start: never)
    return d if isinstance(d, dict) else None


def _leave(name, d):
    try:
        with open(name, 'w') as f:
            json.dump(d, f)
    except Exception as ex:
        print('note err', name, ex)


def _oom(ex):
    # out of memory: MemoryError, or mbedtls' OSError ENOMEM (the same test as core.is_oom)
    return isinstance(ex, MemoryError) or isinstance(ex, OSError) and (
        getattr(ex, 'errno', None) == 12 or bool(ex.args and ex.args[0] == 12))


def _planned():
    # the restart that follows is planned, not a freeze (core.py's watchdog record: SCRATCH0, last step 0xFE)
    try:
        import sys
        a = (0x400d8000 if 'RP2350' in getattr(sys.implementation, '_machine', '') else 0x40058000) + 0x0c
        machine.mem32[a] = 0x4BFE0000
    except Exception:
        pass


def _online(cfg, wlan, wait_s=90):
    import network, binascii
    wlan.active(True)
    try:
        wlan.config(pm=0xa11140)  # (power-save off, as the app has it)
    except Exception:
        pass
    n = cfg.get('net')
    if n:  # a fixed address
        import netcfg
        wlan.ifconfig(netcfg.tup(n))
        network.ipconfig(dns=n['dns'])
    b = cfg.get('ap_b')  # the access point it was on last (a mesh: never the first one that answers, if it can help it)
    t0 = time.ticks_ms()
    ok_b = isinstance(b, str) and len(b) == 12 and all(c in '0123456789abcdefABCDEF' for c in b)
    for bssid in ([binascii.unhexlify(b)] if ok_b else []) + [None]:
        try:
            wlan.disconnect()
        except Exception:
            pass
        try:
            if bssid:
                wlan.connect(cfg['ssid'], cfg.get('pw', ''), bssid=bssid)
            else:
                wlan.connect(cfg['ssid'], cfg.get('pw', ''))
        except Exception as ex:  # (that access point refused outright: the next way)
            print('join', ex)
            continue
        while time.ticks_diff(time.ticks_ms(), t0) < wait_s * 1000 * (1 if bssid is None else 0.4):
            if wlan.isconnected():
                break
            time.sleep_ms(250)
        if wlan.isconnected():
            break
    if not wlan.isconnected():
        raise OSError('could not join the Wi-Fi')
    if time.time() < 1700000000:  # (certificates are checked against the date)
        import ntptime
        for host in ('pool.ntp.org', 'time.google.com', 'pool.ntp.org'):
            try:
                ntptime.host = host
                ntptime.settime()
                break
            except Exception as ex:
                print('ntp', host, ex)
        if time.time() < 1700000000:
            raise OSError('could not set the clock')


def install(w):
    """The update asked for in w ({'v', 'id'}). Restarts into it; returns only if it failed (upd.last says why)."""
    import network
    from version import VERSION
    v = w.get('v')
    wlan = network.WLAN(network.STA_IF)
    try:
        with open('config.json') as f:
            cfg = json.load(f)
        if not cfg.get('ssid'):
            raise OSError('no Wi-Fi set up')
        _online(cfg, wlan)
        cfg = None
        gc.collect()
        import updater
        for k in range(updater.STALE_TRIES):  # (an older one: GitHub's copy from before the release, read again - v1.3.194)
            if k:
                time.sleep(updater.STALE_GAP)  # (the watchdog fed meanwhile: WD_INSTALL_S)
                gc.collect()
            m = updater.check(VERSION)['manifest']
            if updater.wanted(m, v):
                break
        else:
            raise OSError(updater.stale_said(m))
        if updater.vtuple(v) <= updater.vtuple(VERSION):
            raise OSError('already up to date')
        updater.tidy()  # (what a failed try left)
        gc.collect()
        updater.install(m, VERSION)
    except Exception as ex:
        print('install', repr(ex))
        why = OOM_WHY if _oom(ex) else (str(ex) or repr(ex))
        _leave('upd.last', {'ok': False, 'from': VERSION, 'to': v, 'id': w.get('id'), 'reason': why[:200], 'stage': 'install'})
        try:
            wlan.disconnect()  # (the app joins in its own way: the nearest access point)
        except Exception:
            pass
        return
    _wd[1] = RADIO_OFF_WD_S  # (fed a few seconds more, not the rest of the install's 2 h: a radio call that never
    # comes back is restarted from soon, on record as a freeze 'starting up')
    try:
        _radio_off(wlan)
    except Exception as ex:  # (out of memory even for that: restarted all the same)
        print('radio off', repr(ex))
    _planned()
    _trail('i')  # (installed: this start ends here on purpose, 'ai', and the next one's 'ac' follows)
    machine.reset()


def _radio_off(wlan):
    """The radio chip switched off before the restart into the new version, as core.radio_off() does before every
    planned restart of the app (machine.reset() restarts the processor, not the radio chip). Until v1.3.196 the
    restart that ends an install left it on, and the first Wi-Fi scan of the new version's first start hung twice
    (v1.3.121 and v1.3.195: watchdog record 'Wi-Fi scan', scratch 0x4B028004; the watchdog restarted it, the install
    took 2.5 min instead of 75 s), while 216 ordinary restarts with the radio switched off had no such hang. The
    Wi-Fi driver shut down, then the chip's power pin (GPIO23, WL_ON) held low a moment. Each step on its own: one
    that fails must not stop the restart."""
    for f in (lambda: wlan.deinit(), lambda: machine.Pin(23, machine.Pin.OUT, value=0)):
        try:
            f()
        except Exception as ex:
            print('radio off', repr(ex))
    try:
        time.sleep_ms(RADIO_OFF_MS)
    except Exception:
        pass


RADIO_OFF_MS = 250  # (core.RADIO_OFF_MS)
RADIO_OFF_WD_S = 10  # (the watchdog fed this long for it: a few calls and the pause take well under 1 s)


B = 'b'  # the ready-built modules, searched before the sources (sys.path)


def _rm(n):
    # True once n is gone (False: still there, e.g. a directory or a flash error)
    try:
        os.remove(n)
    except OSError:
        pass
    try:
        os.stat(n)
        return False
    except OSError as ex:
        return bool(ex.args) and ex.args[0] == 2  # (only "no such file" says it's gone: a flash error says nothing)


def _sha(n):
    import hashlib, binascii
    h, buf = hashlib.sha256(), bytearray(1024)
    try:
        with open(n, 'rb') as f:
            while True:
                k = f.readinto(buf)
                if not k:
                    break
                h.update(buf if k == len(buf) else buf[:k])
    except OSError:
        return None
    return binascii.hexlify(h.digest()).decode()


def _runs_here(n, m):
    # a built file this MicroPython loads: bytecode only (no machine code), its .mpy version, small ints that fit
    try:
        with open(n, 'rb') as f:
            h = f.read(4)
    except OSError:
        return False
    return len(h) == 4 and h[0] == 77 and h[1] == m & 0xff and h[2] == 0 and h[3] <= 31


def built(path):
    """Put b/X.mpy in place for each module whose source here (X.py) is the one its X.mpy.html was built from
    (built.py: the sha-256 of both): one put back by hand, a rollback, an older release's files all run as source. Returns how many
    are used; path (sys.path) gets b first if any are. Once b/X.mpy is in place and checked, the X.mpy.html it came from
    goes: the same bytes twice on a flash with no room to spare (the updater counts b/X.mpy as X.mpy.html, so it isn't
    fetched again while it's unchanged)."""
    import sys
    try:
        from built import SRC
    except Exception:  # (no index: a release from before the built copies, or a hand-made set of files)
        SRC = {}
    m = getattr(sys.implementation, '_mpy', 0)
    try:
        os.mkdir(B)
    except OSError:
        pass
    stuck = False  # a file that should be gone and isn't: b/ never searched (it could hold an old module)
    for n in os.listdir(B):  # (a module that's gone, or a copy cut off part-way)
        if not n.endswith('.mpy') or n[:-4] + '.py' not in SRC:
            stuck = not _rm(B + '/' + n) or stuck
    used = 0
    for n, (sha, bsha) in SRC.items():
        x, b = n[:-3] + '.mpy.html', '%s/%s.mpy' % (B, n[:-3])
        src_ok = m and _sha(n) == sha
        have = src_ok and _runs_here(b, m) and _sha(b) == bsha  # (already in place: its X.mpy.html may be gone)
        ok = have or src_ok and _runs_here(x, m)
        if ok and not have and _sha(x) == bsha:
            with open(x, 'rb') as f, open(b + '.tmp', 'wb') as g:
                buf = bytearray(1024)
                while True:
                    k = f.readinto(buf)
                    if not k:
                        break
                    g.write(buf if k == len(buf) else buf[:k])
            os.rename(b + '.tmp', b)
            have = _sha(b) == bsha  # (flash full part-way: never a damaged copy)
        if not have:
            stuck = not _rm(b) or stuck
            continue
        if _sha(x) == bsha:
            _rm(x)  # (b/X.mpy is the same bytes, checked: the copy that came down goes)
        used += 1
    if stuck:
        if '/' + B in path:
            path.remove('/' + B)
        return 0
    if used and '/' + B not in path:
        path.insert(0, '/' + B)
    return used


def _trial_counted():
    # main.py's rollback.boot_check counts each start of a version not yet confirmed in upd.pending (three, then the old
    # version back) - silently not, with the flash full: a version that hangs before confirming itself then restarted
    # for ever (Codex 2026-12-08). Each start notes the count it saw (upd.tc, with the install's id: never one left from
    # another install); a count that didn't move on at two starts running, or upd.tc not written for a full flash, puts
    # the old version back now. (One start not counted - a moment's error - is not enough; any other error: carry on.)
    try:
        with open('upd.pending') as f:
            p = json.load(f)
    except OSError:
        _rm('upd.tc')  # (nothing on trial)
        return True
    except Exception:
        return True  # (unreadable: main.py's own business)
    if not isinstance(p, dict) or p.get('stage') != 'installed' or not p.get('id'):
        return True  # (no id: installed by an updater from before v1.3.201 - a note can't be told from another install's)
    b = p.get('boots', 0)
    n = p.get('planned', 0)  # (every start counted: core.trial_planned moves a planned restart's start from boots to
    if type(b) is int and type(n) is int and 0 <= n <= 6:  # planned, at most core.TRIAL_PLANNED; anything else: boots alone)
        b += n
    try:
        with open('upd.tc') as f:
            t = json.load(f)
        if not isinstance(t, dict) or t.get('id') != p.get('id') or b < t.get('b', 0):  # (a count gone back: another
            raise ValueError()                                                            # install's, from before ids)
        t['miss'] = t.get('miss', 0) + 1 if b == t.get('b', 0) else 0
        t['b'] = b
    except Exception:  # (none, unreadable, or another install's: this one's first)
        t = {'id': p.get('id'), 'b': b, 'miss': 0}
    why = None
    try:
        with open('upd.tc', 'w') as f:
            json.dump(t, f)
    except OSError as ex:
        if ex.args and ex.args[0] == 28:  # (ENOSPC)
            why = 'the flash is full, so the new version\'s starts could not be counted'
    if why is None and t['miss'] >= 2:
        why = 'the new version\'s starts were not being counted (the update journal stuck at %d)' % b
    if why is None:
        return True
    import rollback
    if rollback.undo(why):
        _rm('upd.tc')
        _planned()
        machine.reset()
    return False

try:
    _trial_counted()
    _w = _take('upd.want')
    if _w:
        _wd[1] = WD_INSTALL_S
        install(_w)
        _wd[1] = WD_START_S
    _w = None
    try:
        import sys
        print('built modules:', built(sys.path))
    except Exception as ex:  # (whatever it is: the sources)
        print('built err', repr(ex))
        try:
            sys.path.remove('/' + B)
        except ValueError:
            pass
    sys.modules.pop('built', None)  # (its index is wanted once, here: 5.5 KB of the heap held for good otherwise, v1.3.92 measured)
    gc.collect()
    _trail('c')
    import core  # noqa: E402,F401  (runs for ever)
except BaseException:
    if _wd[1]:  # (stopped before its own watchdog was on, wherever: main.py's rescue server next, this one fed for it)
        _wd[1] = -1
    raise
