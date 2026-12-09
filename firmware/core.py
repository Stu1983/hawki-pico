# HAWKi tank monitor - Pico 2 W firmware (MicroPython)
# Listens passively for Magnus HAWKi oil-tank monitors, decodes their adverts, works out
# litres from each tank's details, and serves a web page + JSON.
#
# config.json (created on first save):
#   {"ssid": "...", "pw": "...", "token": "<ota token>",
#    "tanks": {"<mac>": {"name", "shape", "height_cm", "length_cm", "width_cm", "capacity_l", "windows"}}}
#
# Web/JSON:
#   GET  /                    web page (ui.html)
#   GET  /api/state           tanks + nearby unadded sensors + wifi status
#   GET  /api/battlog?mac=    each monitor's battery once a day (battlog.py): [[day since 2000, volts, temp C]]
#   /api/boiler[?f=h], /api/tado?f=  boiler hours, tado heating (boiler.py, tado.py)
#   POST /api/tank            add/update a tank (JSON body)       POST /api/tank/delete {"mac"}
#   GET  /api/wifi/scan       nearby networks                     POST /api/wifi {"ssid","pw"} -> restart
#   GET  /hawki               decoded readings (+ litres/percent for configured tanks)
#   GET  /history             history + forecast page (hist.html)
#   GET  /api/hist?mac=       that tank's hourly history: 6-byte records <uint32 epoch, uint16 mm>
#   GET  /api/curve?mac=      litres at every 10 mm of distance (the page maps history with it,
#                             so a changed tank shape re-draws the whole history)
#   POST /api/hist?mac=       merge uploaded history records into the tank's file (restore; &replace=1: same times replaced)
#   GET  /api/deliveries      {mac: [{t, litres, supplier, total, ppl, note}]}  (deliv.json)
#   POST /api/delivery        add/edit {mac, t, old_t?, litres?, supplier?, total?, ppl?, note?}
#                             or {mac, old_t, delete: true}
#   POST /api/restore         {tanks: {mac: cfg}, deliveries: {mac: [...]}} from a backup file
#   GET  /api/update/check    newest release on GitHub vs this version (updater.py)
#   POST /api/update/install  download + verify + install it, then restart (rolls back if it won't run)
# Changes (every POST) need a session from the admin PIN:  GET /api/auth, POST /api/pin/login {pin},
#   POST /api/pin/set {pin} (first setup, or signed in), POST /api/pin/logout. Header: X-Auth.
#   Forgot the PIN: hold the Pico's BOOTSEL button for 5 seconds while it's running (also returns a fixed
#   address to automatic).
# Maintenance (token, and only if switched on in Software settings - off by default):
#   PUT /file?name=x&t=TOK, GET /reboot?t=TOK, GET /run?name=x.py&t=TOK
# Debug: GET /devices[?name=&addr=] (signed in, or maintenance on + &t=TOK), GET /reset
#
# No Wi-Fi configured, or it can't connect for 60 s: the Pico also opens a setup network
# "HAWKi-Setup-XXXX" (password: oiltanks); browse to http://192.168.4.1/
import array, bluetooth, binascii, json, time, network, machine, asyncio, gc, os, struct, sys
FRONT = sys.modules.get('app')  # (app.py itself, the front door, before the name is given to this module: its watchdog)
sys.modules['app'] = sys.modules.get(__name__) or sys.modules.get('app')  # (loaded by app.py, the front door: maintenance
# scripts that look for the app as sys.modules['app'] get this module, as before the split)
import tlsres; tlsres.take()  # (memory for TLS held from the very start, while it is still whole: tlsres.py)
GC_EVERY = 8192  # (collect after every 8 KB allocated, not only when memory runs out: see gc_every())


def gc_every():
    # MicroPython collects only when an allocation fails, unless told otherwise: the heap then fills right up with
    # garbage among the live objects before anything is freed, each new long-lived object lands higher and higher
    # (the low holes still hold garbage), and the free space at the top ends up dotted with small objects every KB or
    # two. Collecting every GC_EVERY bytes keeps new objects in the low holes and the top in one piece (v1.3.75,
    # measured on the Pico: see the commit).
    try:
        gc.threshold(GC_EVERY)
    except Exception:
        pass


gc_every()
from hawki_decode import decode, mfr_from_adv
from tankcalc import reading, litres_many, link, restore_groups, SHAPES, below, above, tank_equiv, total, whole
import histstore
from version import VERSION
from listen import Listener
import weather


class _Notify:
    # notify.py loaded only to send an alert or check its settings (rare): 3.4 KB of the heap otherwise (v1.3.173,
    # measured on the Pico). Which channels are set up is asked on every state and reading: answered here (as
    # notify.channels; the tests hold them the same). Let go after each use (notify_done).
    @staticmethod
    def channels(n):
        n = n or {}
        out = []
        if n.get('po_user') and n.get('po_token'):
            out.append('pushover')
        if n.get('ntfy_topic'):
            out.append('ntfy')
        return out

    def __getattr__(self, name):
        import notify as m
        return getattr(m, name)


notify = _Notify()


def notify_done():
    sys.modules.pop('notify', None)


import price
import battlog


class _Lazy:
    # a module loaded for each use and let go straight after (a function taken keeps what it needs), for code used
    # seldom: clocklog.py (each saved reading's two clocks: an hourly write per tank, and the offsets read once after a
    # start): 1.2 KB of the heap held otherwise (v1.3.177, measured on the Pico)
    def __init__(self, name):
        self._n = name

    def __getattr__(self, a):
        m = __import__(self._n)
        sys.modules.pop(self._n, None)
        return getattr(m, a)


clocklog = _Lazy('clocklog')
import poke


class _Netcfg:
    # netcfg.py (fixed-address settings: checking, the one-boot trial) loaded only for what is rare: the trial read
    # at the start, an address being set. 2.0 KB of the heap otherwise (v1.3.175, measured on the Pico). Each use
    # loads it and lets it go straight after (a function taken keeps what it needs). Its names and tup (every Wi-Fi
    # join) are answered here; the tests hold them the same as netcfg's.
    TRY, TRIAL_SECS = 'net.try', 180

    @staticmethod
    def tup(n):
        return (n['ip'], n['mask'], n['gw'], n['dns'])

    def __getattr__(self, name):
        import netcfg as m
        sys.modules.pop('netcfg', None)
        return getattr(m, name)


netcfg = _Netcfg()
sys.modules.pop('netcfg', None)  # (app.py, the front door, loads it for a fixed address before joining)


class _Unset:
    # unset.py (readings kept aside while the clock is unset) loaded only while there are some: the recorder asks
    # every 10 s, and they exist only after a start with the internet down. 1.1 KB of the heap otherwise (v1.3.176,
    # measured on the Pico). Which tanks might have some: the u_*.bin files seen at the start, kept up to date here
    # (a name too many heals itself: records() finding none drops it). Each use loads the module and lets it go.
    def __init__(self):
        self.have = None
        self.look()

    def look(self):
        try:
            self.have = {n for n in os.listdir() if n.startswith('u_') and n.endswith('.bin')}
        except OSError:
            self.have = None  # (not known: always look, and list the folder again next time)

    @staticmethod
    def name(mac):  # (as unset.name: the tests hold them the same)
        return 'u_' + mac.replace(':', '')[-6:] + '.bin'

    def maybe(self, mac):
        if self.have is None:
            self.look()
        return self.have is None or self.name(mac) in self.have

    def add(self, mac, *a, **k):
        if self.have is not None:
            self.have.add(self.name(mac))  # (first: one that fails part-way is still looked at)
        return self.__getattr__('add')(mac, *a, **k)

    def records(self, mac):
        r = self.__getattr__('records')(mac)
        if not r and self.have is not None:
            try:
                gone = os.stat(self.name(mac))[6] < 12  # (less than one record)
            except OSError as ex:
                gone = ex.args[0] == 2  # (no such file; a read that failed is tried again next time)
            if gone:
                self.have.discard(self.name(mac))
        return r

    def clear(self, mac):
        self.__getattr__('clear')(mac)
        if self.have is not None:
            self.have.discard(self.name(mac))

    def __getattr__(self, name):
        import unset as m
        sys.modules.pop('unset', None)
        return getattr(m, name)


unset = _Unset()
import mqtt
import drops
import boiler
import tado
for _mk in (lambda: notify._ctx(), tado.tls_ctx, lambda: weather._ctx('api.open-meteo.com')):  # (the TLS contexts made now, while memory is whole, and kept: no CA file read
    try:                                 # or parsed per connection after; one that fails is made at its first use)
        _mk()
    except Exception:
        print('tls context not made at start')
_mk = None
notify_done()  # (its context is kept by tlsres: notify.py itself let go till an alert)

# HAWKi service UUID 00001923-1322-ffdd-3533-886fdadce133, as it appears in the advert (LE)
HAWKI_UUID = bytes(reversed(binascii.unhexlify('000019231322ffdd3533886fdadce133')))
AP_PASSWORD = 'oiltanks'
MEASURED_KEYS = ('outlet_cm', 'win_bottom_cm', 'win_top_cm', 'win_outer_w_cm', 'win_inner_w_cm',
                 'win_inner_h_cm', 'rib_h_cm', 'rib_depth_cm')
CFG_KEYS = ('shape', 'height_cm', 'length_cm', 'width_cm', 'capacity_l', 'tank_l', 'windows', 'window_model',
            'ribs_cm', 'reserve_l', 'unusable_l', 'group', 'isolated', 'mode') + MEASURED_KEYS


def load_json(name, bad):
    # A settings file as a dict. Only a MISSING file means none yet ({}). A read error is tried again and, if it
    # won't go away, raised (the file is left alone: saving over it would lose everything in it). Damaged
    # contents are kept as `bad`, then it starts afresh.
    for attempt in range(3):
        try:
            with open(name) as f:
                c = json.load(f)  # (streamed: no file-sized string in memory)
        except ValueError:
            c = None
        except (OSError, MemoryError) as ex:
            if isinstance(ex, OSError) and ex.args and ex.args[0] == 2:  # ENOENT
                return {}
            gc.collect()
            if attempt == 2:
                raise
            continue
        if isinstance(c, dict):
            return c
        print(name, 'is damaged: kept as', bad)
        try:
            os.remove(bad)
        except OSError:
            pass
        os.rename(name, bad)
        return {}


def load_cfg():
    # (a lasting read error stops the app here; main.py then starts the rescue server, config.json untouched)
    c = load_json('config.json', 'config.bad')
    c.setdefault('tanks', {})
    if not c.get('token'):
        c['token'] = binascii.hexlify(os.urandom(8)).decode()
        save_cfg(c)
    return c


cfg_gen = [0]  # counts settings saves (e.g. a changed shape or mode works the switch hint out again)


def save_cfg(c):
    cfg_gen[0] += 1
    with open('config.tmp', 'w') as f:
        json.dump(c, f)
    os.rename('config.tmp', 'config.json')


cfg = load_cfg()
TOKEN = cfg['token']
try:
    BOOT = (int(cfg.get('boots') or 0) + 1) & 0xffff  # which start this is (readings kept while the clock is unset)
except (TypeError, ValueError):
    BOOT = 1
cfg['boots'] = BOOT
save_cfg(cfg)


def start_trail(name='start.trl', usual=('ac', 'aiac'), keep='start.odd'):
    """What app.py's trail says of the starts since the app last got this far (app.py, TRAIL), read once and removed.
    Anything but the usual 'ac' (or 'aiac': an update installed by app.py, then this start) is kept in the file keep with this start's number (the last 5), for looking at
    afterwards: /api/state 'start_odd'. Returns that list (empty: every start so far reached the app)."""
    try:
        with open(name) as f:
            t = f.read(64)
    except OSError:
        t = None  # (no trail: an app.py from before it, or the file could not be read)
    try:
        os.remove(name)
    except OSError:
        pass
    try:
        with open(keep) as f:
            odd = f.read(601)
        odd = json.loads(odd) if len(odd) <= 600 else []  # (5 entries are ~300 bytes: never a big file read whole)
        if not isinstance(odd, list):
            odd = []
    except Exception:
        odd = []
    if t is not None and t not in usual:
        odd = (odd + [{'boot': BOOT, 'trail': t}])[-5:]
        try:
            with open(keep, 'w') as f:
                json.dump(odd, f)
        except OSError as ex:
            print('start trail', ex)
    return odd


start_odd = start_trail()
led = machine.Pin('LED', machine.Pin.OUT)

# ---- what was under way, for after a freeze. The chip's watchdog scratch registers keep their value through a
# watchdog restart (not a power cut): SCRATCH0 = 0x4B << 24 | the last step begun << 16 | bit 15: the watchdog was on
# (wd_start; a restart before that, after a crash while starting, is no freeze) | the steps under way (a bit each),
# SCRATCH1 = the time of the main loop's last beat. Read once at the start, before anything writes them.
# (SCRATCH2-7: the boot ROM's and the SDK's own.) Last step 0xFE: a planned restart; 0xFD: the main loop's own check.
PH = ('Bluetooth scan', 'Bluetooth connection', 'Wi-Fi scan', 'Wi-Fi join', 'network check', 'clock sync',
      'internet fetch', 'alert', 'online backup', 'MQTT', 'web page', 'saving readings', 'update', 'tidying history',
      'boiler (Home Assistant)')
WD_SCR = (0x400d8000 if 'RP2350' in getattr(sys.implementation, '_machine', '') else 0x40058000) + 0x0c
ph_n = [0] * len(PH)
wq = [0]  # the seconds a single call into the radio has been under way (wd_feed counts them: WD_RADIO, below)
try:  # (app.py, the front door, has the chip's watchdog on from the first line since v1.3.121)
    WD_EARLY = bool(FRONT.wd_on())
    WD_WAS = FRONT.wd_was() if WD_EARLY else None  # (the registers as the last start left them: app.py
    # has written this start's own over them already)
except Exception:
    WD_EARLY, WD_WAS = False, None
ph_last = [0xFC if WD_EARLY else 0xFF]  # (0xFC: starting up, until the first step is begun)
ph_armed = [0x8000 if WD_EARLY else 0]  # 0x8000 once the watchdog is on


def ph_write():
    m = 0
    for i in range(len(PH)):
        if ph_n[i]:
            m |= 1 << i
    try:
        machine.mem32[WD_SCR] = 0x4B000000 | (ph_last[0] & 0xFF) << 16 | ph_armed[0] | m
    except Exception:
        pass


def ph_on(k):
    ph_n[k] += 1
    ph_last[0] = k
    ph_write()


def ph_off(k):
    ph_n[k] = max(0, ph_n[k] - 1)
    if not (ph_n[0] or ph_n[2] or ph_n[3]):
        wq[0] = 0  # (the radio call came back: the next one is counted from nought, however soon it follows)
    ph_write()


def ph_planned(code=0xFE):
    ph_last[0] = code
    ph_write()


def phased(k, is_async=False):
    # a function marked as step k while it runs (is_async: a coroutine, marked until it has finished)
    def deco(fn):
        if is_async:
            async def run(*a):
                ph_on(k)
                try:
                    return await fn(*a)
                finally:
                    ph_off(k)
        else:
            def run(*a):
                ph_on(k)
                try:
                    return fn(*a)
                finally:
                    ph_off(k)
        return run
    return deco


def wd_read():
    # the freeze the watchdog restarted from, if that's how this start came about: {'at', 'last', 'busy', 'soft'} or None
    try:
        s0, s1 = machine.mem32[WD_SCR] & 0xFFFFFFFF, machine.mem32[WD_SCR + 4] & 0xFFFFFFFF
        if WD_WAS:
            s0, s1 = WD_WAS[0] & 0xFFFFFFFF, WD_WAS[1] & 0xFFFFFFFF
        if s0 >> 24 != 0x4B or machine.reset_cause() != machine.WDT_RESET:
            return None  # (a power cut or the reset button: the registers start again)
        last = (s0 >> 16) & 0xFF
        if last == 0xFE or not (s0 & 0x8000 or last == 0xFD):
            return None  # (planned; or before the watchdog was on, which isn't a freeze it caught)
        return {'at': s1 if s1 > 1700000000 else None, 'last': PH[last] if last < len(PH) else 'starting up' if last == 0xFC else None,
                'busy': [PH[i] for i in range(len(PH)) if s0 >> i & 1 and i < 15], 'soft': last == 0xFD}
    except Exception as ex:
        print('wd read', ex)
        return None


wd_prev = wd_read()
ph_write()  # (from here on, this start's own)
hawki = {}   # mac -> latest decoded reading
seen = {}    # mac -> BLE devices heard lately (debug + names); pruned, see prune_seen()
SEEN_MAX = 60
SEEN_AGE = 600  # forget other devices (phones change address every ~15 min) after 10 minutes
HAWKI_MAX = 8    # HAWKis that aren't set up as tanks (the Sensors nearby list): at most this many...
HAWKI_AGE = 900  # ...each forgotten 15 minutes after it was last heard (set-up tanks never are)


def prune_seen(all_others=False):
    # Long-lived little objects scattered through the heap chop it up, and a secure (TLS) connection
    # needs one big unbroken block of ~40 KB: keep this list short.
    now = time.time()
    for k in list(hawki):  # HAWKis that aren't tanks (a sensor nearby, or someone sending its id): not heard lately
        d = hawki.get(k)
        if d is not None and k not in cfg['tanks'] and now - d.get('rx', 0) > HAWKI_AGE:
            hawki.pop(k, None)
    old = now - SEEN_AGE
    for k in list(seen):  # a snapshot: the BLE callback can add devices between our steps
        e = seen.get(k)
        if e is not None and k not in cfg['tanks'] and (all_others or e.get('last', 0) < old):
            if k not in hawki:  # (re-checked last: the callback may have just identified it)
                seen.pop(k, None)


_mf = [None, 0]  # the free memory last counted, and mono_s() then


def mem_view():
    # (counting the free memory walks the whole heap: 7 ms on the Pico, measured, at every state every page asks for
    # every few seconds; nothing on the pages shows it: it is for looking at the Pico from outside. Counted again
    # after MEM_KEEP_S)
    t = mono_s()
    if _mf[0] is None or not 0 <= t - _mf[1] < MEM_KEEP_S:
        _mf[0], _mf[1] = gc.mem_free(), t
    if _ff[0] is None or not 0 <= t - _ff[1] < FLASH_KEEP_S:
        try:
            st = os.statvfs('/')
            _ff[0] = st[0] * st[3] // 1024
        except OSError:
            _ff[0] = -1
        _ff[1] = t
    return {'free': _mf[0], 'tls': tlsres.view(), 'flash': _ff[0]}


MEM_KEEP_S = 3
FLASH_KEEP_S = 300  # (v1.3.153: free flash in KB, to see from outside before an update is refused for want of it, as
_ff = [None, 0]     # v1.3.152 was: an update needs room for each changed file twice. statvfs takes 26 ms on the Pico,
                    # measured: counted every 5 minutes, not at every state)


def make_room():
    # before a TLS connection: drop the debug list and collect, so the biggest free block is as big as it gets
    try:
        prune_seen(True)
    except Exception:  # even out of memory: carry on with the action
        pass
    gc.collect()


def is_oom(ex):
    # out of memory: MemoryError, or mbedtls' OSError ENOMEM (TLS needs one big unbroken block)
    # (OSError only: on MicroPython every exception made with a number has .errno, ValueError(12) too)
    return isinstance(ex, MemoryError) or isinstance(ex, OSError) and (
        getattr(ex, 'errno', None) == 12 or bool(ex.args and ex.args[0] == 12))


# MicroPython never moves memory, so after days up the free memory is in pieces too small for TLS: only a restart
# joins them up again. A fetch or alert that still runs out after making room twice in a row (with nothing working
# in between) restarts the Pico, once it has been up an hour (a fresh start that runs out isn't fragmentation, and
# restarting again wouldn't help). The alert that failed is sent after the restart (resend_cut_off).
# After a memory restart the next needs 6 hours up: memory that is really short (not in pieces) can't make the
# Pico restart every hour for ever.
OOM_UP_S = 3600
OOM_AGAIN_S = 6 * 3600
oom_run = [0]


def note_oom(hit, redo=None):
    # redo: the alert that failed, kept for after the restart (its check's counts start again at a restart: the
    # quiet clock alone would hold a "no readings" alert for 6 more hours)
    if not hit:
        oom_run[0] = 0
        return
    oom_run[0] += 1
    if oom_run[0] >= 2 and mono_s() >= (OOM_AGAIN_S if boot_why == 'memory' else OOM_UP_S) and not installing[0]:
        print('out of memory twice: restarting to free it up')
        leave_note('boot.why', {'why': 'memory'})
        if redo:
            leave_note('alert.redo', dict(redo, t=int(time.time())))
        restart()


def leave_note(name, d):
    # a small note for the next start (read once by take_note)
    try:
        with open(name, 'w') as f:
            json.dump(d, f)
        return True
    except Exception as ex:
        print('note err', name, ex)
        return False


def take_note(name):
    try:
        with open(name) as f:
            d = json.load(f)
    except Exception:
        d = None
    rm(name)  # (read once: a note that crashes the start must not be acted on at every start)
    return d if isinstance(d, dict) else None


@phased(6)
def with_room(fn, *a):
    # one retry when the heap was too chopped up for TLS
    make_room()
    try:
        r = fn(*a)
    except Exception as ex:
        if not is_oom(ex):
            raise
        make_room()
        try:
            r = fn(*a)
        except Exception as ex2:
            if is_oom(ex2):
                note_oom(True)
            raise
    finally:
        tlsres.take()  # (the connection is done: the block held again, if its hole is still whole)
    note_oom(False)
    return r
boot = time.time()
# Seconds since boot that never wrap. ticks_ms wraps every 12.4 days and ticks_diff of two values more than
# 6.2 days apart comes out negative, so no elapsed time may keep a ticks value for long: this adds up the short
# steps between calls instead (the Wi-Fi keeper and the scan scheduler call it every few seconds). Whole seconds
# stay a small int for 34 years (milliseconds would need a long int, so memory, after 12 days).
_mono = [0, 0, time.ticks_ms()]  # whole seconds, leftover ms, ticks at the last call


def mono_s():
    t = time.ticks_ms()
    ms = _mono[1] + time.ticks_diff(t, _mono[2])
    _mono[2] = t
    if ms > 0:  # (never backwards, even after a stall long enough to wrap)
        _mono[0] += ms // 1000
        _mono[1] = ms % 1000
    return _mono[0]


def boot_grace_over():
    return mono_s() > 60

# A fetch over HTTPS (weather, prices) holds up everything else for 1-3 s while it runs, so a page opened
# then sat waiting (10+ s after a restart, with several in a row). Background fetches wait until nobody has
# opened a page for a minute (polls of /api/state don't count: a late refresh isn't noticed).
ICON_PATHS = ('/apple-touch-icon.png', '/apple-touch-icon-precomposed.png', '/icon.png', '/favicon.ico')
WEB_MANIFEST = json.dumps({'name': 'Oil Tanks', 'short_name': 'Oil Tanks', 'start_url': '/', 'display': 'standalone',
                           'background_color': '#f4f5f7', 'theme_color': '#2f6fdb',
                           'icons': [{'src': '/icon.png', 'sizes': '180x180', 'type': 'image/png'}]})
LOADS = ('/', '/index.html', '/history', '/heating', '/common.js', '/api/hist', '/api/curve', '/api/deliveries', '/api/weather', '/api/prices', '/api/boiler', '/api/tado')
page_s = [None]  # mono_s() of the last page / chart data served


async def web_quiet(most=600):
    # wait (at most `most` seconds) until no page has loaded for 60 s
    t0 = time.ticks_ms()
    while page_s[0] is not None and time.ticks_diff(time.ticks_ms(), t0) < most * 1000:
        age = mono_s() - page_s[0]
        if not 0 <= age < 60:  # quiet
            page_s[0] = None
            break
        await asyncio.sleep(2)


def hx(b):
    return binascii.hexlify(bytes(b)).decode()


def name_of(adv):
    i = 0
    while i + 1 < len(adv):
        l = adv[i]
        if l == 0:
            break
        if adv[i + 1] in (8, 9):
            return bytes(adv[i + 2:i + 1 + l]).decode('utf-8', 'replace')
        i += 1 + l
    return ''


def hawki_room():
    # make room for another HAWKi that isn't set up as a tank: when there are HAWKI_MAX already, the one heard
    # longest ago goes (a real sensor adverts every 4 s, so someone sending its id from many addresses can't
    # keep a new one out). Set-up tanks never count or go.
    n, old = len(hawki), None
    for t in cfg['tanks']:
        if t in hawki:
            n -= 1
    if n < HAWKI_MAX:
        return
    for k, d in hawki.items():
        if k not in cfg['tanks'] and (old is None or d.get('rx', 0) < hawki[old].get('rx', 0)):
            old = k
    if old is not None:
        hawki.pop(old, None)
        seen.pop(old, None)


def irq(ev, data):
    if ev == 5:  # _IRQ_SCAN_RESULT
        at, addr, adv_type, rssi, adv = data
        k = binascii.hexlify(bytes(addr), ':').decode()
        e = seen.get(k)
        if e is None:
            if (len(seen) >= SEEN_MAX and k not in cfg['tanks'] and k not in hawki
                    and not (adv_type == 0 and HAWKI_UUID in bytes(adv) and mfr_from_adv(adv))):
                return  # memory guard (a new HAWKi still gets in: hawki_room() below keeps that list short)
            e = seen[k] = {'at': at, 'n': 0, 'max': rssi, 'name': '', 'adv': {}}
        e['n'] += 1
        e['rssi'] = rssi
        if rssi > e['max']:
            e['max'] = rssi
        e['last'] = time.time()
        n = name_of(adv)
        if n:
            e['name'] = n[:40]
            if k in hawki:
                hawki[k]['name'] = e['name']
        if adv_type == 0 and HAWKI_UUID in bytes(adv):
            m = mfr_from_adv(adv)
            if m and k not in hawki and k not in cfg['tanks']:
                hawki_room()
            if m:
                d = decode(m)
                d['raw'] = hx(m)
                d['rssi'] = rssi
                d['rx'] = time.time()
                d['name'] = e['name']
                lv = d.get('level')
                mo = (cfg.get('moff') or {}).get(k)
                if mo and mo.get('cm') and lv is not None and MIN_MM <= lv < 16382:  # the Magnus app's offset (in the monitor):
                    lv = d['level'] = lv + 10 * mo['cm']  # back to the real distance (poke.read_offset); a blind-zone misread stays one
                prev = hawki.get(k) or {}
                if lv is None or lv == 16383 or lv < MIN_MM or odd_empty(lv, prev, d['raw'], cfg['tanks'].get(k), time.time()):  # no level, or inside the radar's blind zone: a misread
                    d['bad_level'] = lv            # (seen: 0 mm on a cold morning), never real. Keep showing the last good level
                    d['level'] = prev['level'] if prev.get('level') is not None else 16383   # (and its time); don't save it
                    d['good_at'] = prev.get('good_at')
                    if d['good_at'] and d['good_at'] > time.time():
                        d['good_at'] = None  # the clock was put back: that time can't be trusted
                else:  # a good reading: when it first arrived (a repeat of the same measurement keeps that time)
                    now_s = int(time.time())
                    d['good_at'] = None if now_s < 1700000000 else prev.get('good_at') if prev.get('raw') == d['raw'] and prev.get('good_at') and prev['good_at'] <= now_s else now_s  # clock not set: unknown
                hawki[k] = d
                if k in cfg['tanks'] and 'bad_level' not in d:
                    if time.time() < 1700000000:
                        if k in unset_raw and unset_raw[k] != d['raw'] and len(pending_unset) < 50:
                            pending_unset.append((k, time.ticks_ms(), d.get('timestamp') or 0, d['level']))  # (unset.py)
                        unset_raw[k] = d['raw']  # (the first one after a start may be one already saved: only a baseline)
                    elif k not in anchor:  # the first NEW measurement once the clock is set: it places earlier starts'
                        base = unset_raw.get(k) or anchor_base.setdefault(k, d['raw'])  # readings (never a repeat of
                        if d['raw'] != base:                                              # one from before the sync)
                            anchor[k] = (int(time.time()), d.get('timestamp') or 0)
                if k in cfg['tanks']:  # new hourly measurement? (its payload changes) -> queue it for saving
                    now_i = int(time.time())
                    if k not in clk_seeded and ntp_ok[0]:  # (the monitor's clock offset from before a restart)
                        try:
                            listener.seed(k, clocklog.offsets(k, now_i))
                            clk_seeded.add(k)
                        except Exception as ex:
                            print('clk seed err', ex)
                    r = listener.heard(k, d['raw'], 16383 if 'bad_level' in d else d.get('level'), now_i,
                                         d.get('timestamp') == 0, d.get('timestamp'))  # (16383: not saved; clock at 0: payloads repeat)
                    if r and r[1] not in (None, 16383):
                        pending.append((k, r[0], r[1]))
                        pending_clk.append((k, r[0], now_i, d.get('timestamp') or 0))
                        if len(pending_clk) > 100:  # (bounded, as pending: the oldest go first)
                            pending_clk.pop(0)
                        if (listener.s.get(k) or {}).get('rep') == r[0] and r[0] > (d.get('good_at') or 0):
                            d['good_at'] = r[0]  # (a repeat taken as a new measurement: HA's 'Last reading' too)
        h = hx(adv)
        lst = e['adv'].setdefault(str(adv_type), [])
        if h not in lst:
            lst.append(h)
            if len(lst) > 2:
                lst.pop(0)
    elif ev == 6:  # _IRQ_SCAN_DONE (stopped or mode change): carry on in the wanted mode, if any
        scan_running[0] = False
        start_scan()
    elif hook[0]:
        hook[0](ev, data)


scan_on = [True]   # False while /run experiments do GATT work
scan_mode = [None]  # None (radio left to Wi-Fi), 'passive' (tank readings), 'active' (also asks for names)
scan_running = [False]
hook = [None]  # experiments (/run) receive every non-scan BLE event here
listener = Listener()
pending = []  # (mac, time, level) new measurements, saved by recorder()
pending_clk = []  # (mac, time saved in the history, heard, the advert's own time) for clocklog.py
clk_seeded = set()  # macs whose listener offset has been seeded from clocklog since this start
pending_unset = []  # (mac, ticks_ms, sensor time, level) heard while the clock isn't set (unset.py)
unset_raw = {}      # mac -> payload last heard while the clock isn't set
clock_set_at = [None]  # epoch when the clock came back this start (the end of the gap)
gap_from = {}  # mac -> its last reading saved before the clock was lost (the start of the gap), fixed when it came back
clock_mono = [None]  # mono_s() at that moment: this start's readings are placed by that one mapping
anchor = {}       # mac -> (epoch, sensor time) of its first new measurement once the clock was set
anchor_base = {}  # mac -> payload when the clock was set, if none was heard before (an anchor must differ from it)
MIN_MM = 30  # closer than this to the sensor can't be a real reading (radar blind zone)
EMPTY_NEAR_MM = 150  # the monitor's own 'nearly empty' code counts at once only within this of the outlet
EMPTY_WAIT = 3 * 3600  # ...else only if the last good reading is older than this, or the code comes again


def odd_empty(lv, prev, raw, tank, now):
    # The monitor's 'nearly empty' code (16382) straight after a good reading well above the outlet is a misread, not the
    # tank emptying in an hour (seen 22 Nov 2026 on a friend's monitor at 26%: one such code between two good readings,
    # saved as 0 L). Set aside ONCE: believed when the last good level was near the outlet, when it was over 3 hours ago
    # (a leak or theft, or out of range meanwhile), when the code comes again in a new measurement, or when there is
    # nothing to judge it by. (prev: this monitor's last advert as kept; its level is the last GOOD one.)
    p = prev.get('level') if prev else None
    if lv != 16382 or p is None or p in (16382, 16383) or not tank:
        return False
    if prev.get('bad_level') == 16382 and prev.get('raw') != raw:
        return False  # a second measurement saying so
    g = prev.get('good_at')
    if not g or now - g > EMPTY_WAIT:
        return False
    try:
        h = float(tank.get('height_cm')) * 10  # sensor to outlet
    except (TypeError, ValueError):
        return False
    return h - p > EMPTY_NEAR_MM
discover_until = [None]  # ticks_ms: listen actively (names, new sensors) until then; None when off

ble = bluetooth.BLE()
ble.active(True)
ble.irq(irq)


def start_scan():
    if scan_mode[0] and scan_on[0] and not scan_running[0]:
        scan_running[0] = True
        ph_on(0)
        try:
            ble.gap_scan(0, 60000, 30000, scan_mode[0] == 'active')  # until stopped, 50% duty
        except Exception as ex:
            scan_running[0] = False  # the scheduler tries again in 2 s
            print('scan start err', ex)
        ph_off(0)


def stop_scan():
    ph_on(0)
    try:
        ble.gap_scan(None)  # SCAN_DONE then restarts it in the wanted mode (or leaves it off)
    except Exception as ex:
        print('scan stop err', ex)  # still running: the scheduler tries again in 2 s
    ph_off(0)


def want_scan(mode):
    if mode != scan_mode[0]:
        scan_mode[0] = mode
        if scan_running[0]:
            return stop_scan()
    if mode is None:
        if scan_running[0]:
            stop_scan()  # a stop that failed (or SCAN_DONE not in yet): ask again
    else:
        start_scan()  # (re)start if it stopped


def discover(secs):
    discover_until[0] = time.ticks_add(time.ticks_ms(), secs * 1000)


pruned = [0]


async def scan_scheduler():
    # Listen only when it's useful: while a tank's hourly reading is due (until it arrives), and
    # actively while looking for sensors (first minutes after boot, or the Sensors nearby list is open).
    discover(180)
    while True:
        try:
            mono_s()  # (keeps the never-wrapping clock counting even when nothing else asks it)
            tanks = list(cfg['tanks'])
            if discover_until[0] is not None and time.ticks_diff(discover_until[0], time.ticks_ms()) <= 0:
                discover_until[0] = None  # expired: clear it, so the tick counter wrapping can't revive it
            if not tanks or discover_until[0] is not None:
                mode = 'active'
            elif listener.due(tanks, int(time.time())):
                mode = 'passive'
            else:
                mode = None
            want_scan(mode)
            if time.ticks_diff(time.ticks_ms(), pruned[0]) > 60000:
                pruned[0] = time.ticks_ms()
                prune_seen()
        except Exception as ex:
            print('scan err', ex)
        await asyncio.sleep(2)

def ok_hostname(h):
    h = str(h or '').strip().lower()
    if not (1 <= len(h) <= 32 and h[0] != '-' and h[-1] != '-' and all(c.isdigit() or 'a' <= c <= 'z' or c == '-' for c in h)):
        raise ValueError('use 1 to 32 letters, digits or hyphens (not at the start or end)')
    return h


HOSTNAME = cfg.get('hostname') or 'hawki-pico'
try:
    network.hostname(HOSTNAME)  # what the router lists; http://<name>.local/ where mDNS works
except Exception:
    pass
wlan = network.WLAN(network.STA_IF)
ap = network.WLAN(network.AP_IF)

# ---------- fixed (static) address ----------
# cfg['net'] = {ip, mask, gw, dns} once proven; a new one is tried for one boot only (netcfg.py).
# Applied with wlan.ifconfig((..)) before joining: tested on the Pico 2 W to survive Wi-Fi drops and rejoins.
# (wifi_keeper is the ONLY thing that calls wlan.connect: a second connect on top of it knocked the Pico offline.)
def _take_try():
    try:
        return netcfg.take_try()
    except MemoryError:  # (no room even to load netcfg.py: start on the saved settings; the trial is dropped)
        try:
            os.remove(netcfg.TRY)
        except OSError:
            pass
        return None


net_trial = [_take_try()]         # settings on trial this boot (with their key 'k'), else None
net_ok_s = [None]                 # mono_s() of the last proof the network works: a request served over Wi-Fi (not
                                  # the setup network), the clock set from the internet, or the router answering
net_kept = [None]                 # key of the trial kept on this boot (so asking twice still says yes)
net_gen = [0]                     # counts address changes asked for: one that was overtaken while it waited gives way
net_restart = [False]             # an address change is decided and the restart is on its way: nothing else may start


def net_now():
    return net_trial[0] or cfg.get('net')


def net_apply():
    n = net_now()
    if n:
        try:
            if tuple(wlan.ifconfig()) != netcfg.tup(n):
                wlan.ifconfig(netcfg.tup(n))
            # MicroPython 1.29: ifconfig((..)) reports the DNS server but leaves the resolver unable to use it
            # (every name lookup then fails after 6 s, which also stalls this web server). Setting it again this
            # way makes it work; measured on the Pico 2 W.
            network.ipconfig(dns=n['dns'])
        except Exception as ex:
            print('net apply err', ex)


def net_view():
    n = net_now()
    ic = wlan.ifconfig() if wlan.isconnected() else None
    return {'static': bool(n), 'trial': bool(net_trial[0]), 'online': time.time() > 1700000000,  # (the clock is set from the internet)
            'ip': ic and ic[0], 'mask': ic and ic[1], 'gw': ic and ic[2], 'dns': ic and ic[3]}


async def answers(ip, port, secs=2):
    # Does a device answer at ip:port? Accepting OR refusing the connection both mean something is there; only
    # silence means no. Never blocks the other tasks. (Best effort: a device that ignores the port looks absent.)
    # A non-blocking connect, asked again every 100 ms. Measured on the Pico 2 W (MicroPython 1.29): first
    # EINPROGRESS (115); then EALREADY (114) for as long as nothing answers, EISCONN (106) once accepted, and
    # EBADF (9) once refused (the refusal tears the socket down).
    import socket
    s = None
    try:
        s = socket.socket()  # (inside the try: out of sockets is "no answer", never a dead Wi-Fi keeper)
        s.setblocking(False)
        try:
            s.connect((ip, port))
            return True
        except OSError as ex:
            if not ex.args or ex.args[0] != 115:
                return False  # no route to it at all
        t0 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t0) < secs * 1000:
            await asyncio.sleep_ms(100)
            try:
                s.connect((ip, port))
                return True
            except OSError as ex:
                e = ex.args[0] if ex.args else 0
                if e != 114:
                    return e in (106, 9)
        return False
    except Exception:
        return False
    finally:
        if s is not None:
            s.close()


def net_proof():
    net_ok_s[0] = mono_s()


NET_QUIET_S = 15 * 60
net_asked = [0]  # mono_s() when the router was last asked (MicroPython functions can't carry attributes)


def net_quiet_s():
    # how long since anything showed the network works (from boot, if nothing has yet)
    return mono_s() - (net_ok_s[0] if net_ok_s[0] is not None else 0)


@phased(4, True)
async def net_check():
    # A saved fixed address that reaches nothing (a new router, a changed network): joined, but for 15 minutes
    # no browser has got through, and the router doesn't answer. Then the setup network comes up, so the address
    # can be put right from a phone. Returns True while cut off. Asks the router at most every 5 minutes.
    if not cfg.get('net') or net_trial[0]:
        return False
    if net_quiet_s() > 5 * 60 and mono_s() - net_asked[0] > 5 * 60:
        net_asked[0] = mono_s()
        for port in (53, 80, 443):
            if await answers(cfg['net']['gw'], port):
                net_proof()
                break
    return net_quiet_s() > NET_QUIET_S


async def net_trial_guard():
    # a trial nobody confirmed: restart, which comes back with the settings from before (the trial file is gone)
    if not net_trial[0]:
        return
    await asyncio.sleep(netcfg.TRIAL_SECS)
    if net_trial[0]:
        print('fixed address not confirmed: going back')
        await asyncio.sleep(1)
        restart()
AP_NAME = 'HAWKi-Setup-' + hx(machine.unique_id())[-4:].upper()


# Each NTP try looks up a host name, which blocks everything else (for seconds when DNS is down). So while the
# clock can't be set, tries back off (10 s, 1 min, 5 min, then every 15 min) and skip while a page is loading;
# a success or a fresh Wi-Fi join starts again from 10 s.
NTP_BACKOFF = (10, 60, 300, 900)
ntp_wait = [0, 0]  # mono_s() of the next try, step in NTP_BACKOFF


def web_busy():
    return page_s[0] is not None and 0 <= mono_s() - page_s[0] < 60


def ntp_due():
    late = mono_s() - ntp_wait[0]
    return late >= 0 and (not web_busy() or late >= 300)  # (a page open for good can't put it off for ever)


ntp_ok = [False]  # the clock has been set from a time server since this start (not just a plausible RTC)


@phased(5, True)
async def ntp_sync():
    import ntptime
    for host in ('pool.ntp.org', 'time.google.com'):
        try:
            ntptime.host = host
            ntptime.settime()
            ntp_ok[0] = True
            net_proof()
            ntp_wait[1] = 0
            return True
        except Exception as ex:
            print('ntp err', host, ex)
        await asyncio.sleep(0)
    ntp_wait[0] = mono_s() + NTP_BACKOFF[ntp_wait[1]]
    ntp_wait[1] = min(ntp_wait[1] + 1, len(NTP_BACKOFF) - 1)
    return False


def ap_channel(nets, saved):
    # The Pico has one radio: once it joins the home Wi-Fi, the setup network moves to that channel, and phones on it
    # are dropped (an iPhone then goes back to its home Wi-Fi, mid-setup). So start it there: the saved network's
    # channel, else the strongest one heard (nearly always the router beside it). nets: wlan.scan() rows.
    best = None
    for n in nets:
        ch, rssi = n[2], n[3]
        if not 1 <= ch <= 13:
            continue
        key = (bool(saved) and n[0] == saved, rssi)
        if best is None or key > best[0]:
            best = (key, ch)
    return best[1] if best else None


def ap_on():
    if not ap.active():
        ch = None
        if not wlan.isconnected():  # (joined: it runs on the home channel anyway)
            ph_on(2)
            try:
                nets = wlan.scan()
                note_seen(nets)
                ch = ap_channel(nets, (cfg.get('ssid') or '').encode())
            except Exception as ex:
                print('ap scan', ex)
            ph_off(2)
        if ch:
            ap.config(channel=ch)
        ap.config(essid=AP_NAME, password=AP_PASSWORD)
        ap.active(True)
        print('setup AP', AP_NAME)


# ---------- captive portal (setup network only) ----------
# A phone joining HAWKi-Setup asks the Pico (its DNS server, from the AP's DHCP) for names like
# captive.apple.com; every name gets the Pico's own address, the phone's "is there internet?" check lands on
# handle(), which sends it to the setup page, and the phone pops that page up on its own (like hotel Wi-Fi).
def dns_answer(q, ip):
    # q: one DNS query packet; ip: 4 bytes. The answer (every A name -> ip; other types: no records), or None.
    if len(q) < 17 or q[2] & 0xf8 or q[4:6] != b'\x00\x01':  # (a reply, not a standard query, or not 1 question)
        return None
    i = 12
    while q[i]:  # the name: length-prefixed labels up to a 0
        if q[i] > 63:
            return None  # (a compression pointer: never in a question)
        i += q[i] + 1
        if i + 5 > len(q) or i > 12 + 254:  # (cut off, or a name over 255 bytes)
            return None
    end = i + 5
    a = q[i + 1:i + 3] == b'\x00\x01' and q[i + 3:end] == b'\x00\x01'  # (type A, class IN)
    head = q[:2] + bytes((0x80 | q[2] & 0x01, 0x80)) + b'\x00\x01' + (b'\x00\x01' if a else b'\x00\x00') + b'\x00\x00\x00\x00'
    return head + q[12:end] + (b'\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x0a\x00\x04' + ip if a else b'')


async def dns_task():
    import socket
    s = None
    try:
        while True:
            if not ap.active():
                if s:
                    s.close()
                    s = None
                await asyncio.sleep(2)
                continue
            if s is None:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(('0.0.0.0', 53))
                s.setblocking(False)
                print('setup DNS on')
            for _ in range(8):  # (a phone asks a handful of names at once)
                try:
                    q, peer = s.recvfrom(512)
                except OSError as ex:
                    if ex.errno in (11, 110):  # (nothing waiting)
                        break
                    raise  # (anything else: keep() starts it again with a fresh socket)
                ip = ap.ifconfig()[0]
                if not on_ap(peer[0]):
                    continue  # (only phones on the setup network, never the home one)
                a = dns_answer(q, bytes(int(x) for x in ip.split('.')))
                if a:
                    try:
                        s.sendto(a, peer)
                    except OSError:
                        pass
            await asyncio.sleep(0.1)
    finally:
        if s:
            s.close()


def captive_to(method, path, host, peer):
    # where a page asked for on the setup network from some other site (a phone's internet check) is sent; else None.
    # Only page loads (GET/HEAD, never /api/): the setup page's own requests always run, by whatever name.
    if method not in ('GET', 'HEAD') or path.startswith('/api/') or not host or not on_ap(peer):
        return None
    me = ap.ifconfig()[0]
    h = host.split(':')[0].lower()
    if h in (me, wlan.ifconfig()[0], HOSTNAME.lower(), HOSTNAME.lower() + '.local'):
        return None
    return 'http://%s/' % me


# The setup screen's "connect to this Wi-Fi": tried while the setup network stays up, so a wrong password is
# said there and then, and on success the phone is shown the Pico's new address (no restart, no guessing).
join = [None]  # {'ssid', 'pw', 'state': 'trying'|'ok'|'password'|'missing'|'failed', 'ip'}; joined by wifi_keeper
ap_hold = [0]  # mono_s(): after joining from the setup network, it stays up until then for the phone to see it


def join_view():
    j = join[0]
    return j and {'ssid': j['ssid'], 'state': j['state'], 'ip': j.get('ip'), 'k': j.get('k')}


wifi_seen = {}  # ssid (bytes) -> {bssid: (rssi, channel, mono_s() last heard)}: each access point heard lately
SEEN_S = 600     # (a scan with the setup network up can miss the nearest one: what was heard 10 minutes back still counts)


def note_seen(nets):
    now = mono_s()
    for n in nets:
        if 1 <= n[2] <= 13:
            wifi_seen.setdefault(n[0], {})[n[1]] = (n[3], n[2], now)
    for ssid in list(wifi_seen):
        aps = wifi_seen[ssid]
        for b in [b for b, v in aps.items() if now - v[2] > SEEN_S]:
            del aps[b]
        if not aps:
            del wifi_seen[ssid]


def aps_of(ssid):
    # the network's access points heard lately, strongest first, as (rssi, channel, bssid). Joining a far one (or a
    # join that changes point) left phones on the Wi-Fi unable to reach it for minutes on a mesh system.
    return sorted(((v[0], v[1], b) for b, v in (wifi_seen.get(ssid) or {}).items() if mono_s() - v[2] <= SEEN_S),
                  key=lambda a: -a[0])


def best_ap(ssid):
    a = aps_of(ssid)
    return a[0] if a else None


STICK_DB = 10  # the access point it was on is kept unless another is this much stronger


def pick_ap(ssid):
    # The one it was on last time (cfg 'ap_b'), unless it has gone or another is STICK_DB stronger: signals on a mesh
    # sit within a few dB and change from scan to scan, and changing point leaves phones unable to reach it for minutes.
    aps = aps_of(ssid)
    want = cfg.get('ap_b')
    for a in aps:
        if want and binascii.hexlify(a[2]).decode() == want and a[0] >= aps[0][0] - STICK_DB:
            return a
    return aps[0] if aps else None


def keep_ap(hit):
    # remember the access point a join worked on (None: joined anyhow, which one unknown)
    b = binascii.hexlify(hit[2]).decode() if hit else None
    if cfg.get('ap_b') != b:
        if b:
            cfg['ap_b'] = b
        else:
            cfg.pop('ap_b', None)
        save_cfg(cfg)


def join_wifi(ssid, pw, hit, on_channel=False):
    # Join the access point picked (hit: from wifi_seen), else whichever answers. on_channel: tell the chip its
    # channel too, so it doesn't look on every channel first (that takes the setup network off the air, and an
    # iPhone's sign-in window gives up) - ONLY for the setup join: a join told its channel leaves big transfers
    # crawling or stalled (a 100 KB page took 20 s+, measured; the same join without it: half a second).
    # Finish's restart then rejoins without it.
    ph_on(3)
    try:
        if hit and on_channel:
            wlan.connect(ssid, pw, bssid=hit[2], channel=hit[1])
        elif hit:
            wlan.connect(ssid, pw, bssid=hit[2])
        else:
            wlan.connect(ssid, pw)
    finally:
        ph_off(3)


async def try_join(j):
    keeper_hit[1] = False  # (the keeper's own join is dropped here: never recorded over this one)
    # Joined on the channel it was heard on: a join that looks on every channel takes the setup network off the
    # air while it does, and an iPhone's sign-in window stops talking to it after that. Not found there: anywhere.
    st, i = 'failed', 0
    for hit in aps_of(j['ssid'].encode())[:2] + [None]:  # (the nearest two, then any: one that has gone isn't the end)
        hit_used = hit
        st, i, ch = 'failed', 0, hit and hit[1]
        try:
            wlan.disconnect()  # (always: also drops a connect of the keeper's own still under way)
            ap_on()  # (the phone waiting for the answer is on it)
            net_apply()
            join_wifi(j['ssid'], j['pw'], hit, on_channel=True)
            for i in range(24 if hit else 60):  # (12 s at a known access point, ~3 s is usual; 30 s at any: 54 s at most,
                await asyncio.sleep(0.5)          # inside the page's 75)
                led.toggle()
                if wlan.isconnected():
                    st = 'ok'
                    break
                s = wlan.status()
                if s == getattr(network, 'STAT_WRONG_PASSWORD', -3):
                    st = 'password'
                    break
                if s == getattr(network, 'STAT_NO_AP_FOUND', -2) and i >= (10 if hit else 20):
                    st = 'missing'
                    break
                if s == getattr(network, 'STAT_CONNECT_FAIL', -1) and i >= 10:
                    break
        except Exception as ex:
            print('join err', ex)
        if st in ('ok', 'password'):
            break
        if hit:
            wifi_seen.get(j['ssid'].encode(), {}).pop(hit[2], None)  # (that one didn't work: not first choice again)
    print('join', j['ssid'], st, i)
    if st == 'ok':
        wifi_joined()  # (it has been on the Wi-Fi this start, whatever becomes of the connection next)
        cfg['ssid'], cfg['pw'] = j['ssid'], j['pw']
        keep_ap(hit_used)  # (saves; the restart after Finish goes back to this same access point)
        save_cfg(cfg)
        j['ip'] = wlan.ifconfig()[0]
        ap_hold[0] = mono_s() + 600
        first_pin_until[0] = max(first_pin_until[0], mono_s() + FIRST_PIN_SECS)
        ntp_wait[0] = ntp_wait[1] = 0
    else:
        try:
            wlan.disconnect()
        except Exception:
            pass
    j['state'] = st
    j.pop('pw', None)
    if st == 'ok':
        await ntp_sync()


def joining():
    return bool(join[0]) and join[0]['state'] == 'trying'


def setup_restart_ok():
    # the restart that ends a setup waits for an update being installed, or one not yet confirmed (a restart then
    # would count against the new version, and could put the old one back)
    return not installing[0] and not update_info(True)['pending']


keeper_hit = [None, False]  # the access point wifi_keeper's last join went to (None: any), and whether that join
                            # is still to be seen through (then the first sight of it joined records the point)
wifi_try = [0]  # failed joins in a row by wifi_keeper (every third goes to whichever access point answers)


# ---- a start that never gets onto the Wi-Fi. Seen on the Pico (2026-12-06, the first start of v1.3.140, one start in
# about ten that day): ten minutes of joins every ~20 s, none working, the watchdog content (the loop was running),
# until the update check put the old version back and restarted: which joined at once. So: each failed try is noted
# (WIFI_FILE, to read afterwards), the update check's reason says what the last one saw, and a start that has never
# been on the Wi-Fi restarts after WIFI_RST_TRIES tries: the more tries, the more such restarts have come one after
# another (the note 'wifi.rst' each leaves is read at the next start), so a router that is off costs a restart
# every 2.4 hours in the end. Whatever the scans heard: v1.3.141 restarted only when this network was heard (or nothing
# was), which a scan with the setup network up can miss. Never while somebody is
# using the setup network (a request in the last WIFI_QUIET_S), setting it up. A Pico that was on the Wi-Fi and lost
# it for 2.4 hours of tries restarts the same way (till now it only went on trying).
WIFI_FILE = 'wifi.json'
WIFI_RST_TRIES = (9, 27, 81, 400)  # (~3, 10, 30 minutes, then every 2.4 hours: a try is a 2 s scan, up to 10 s waiting,
#                                    then 10 s before the next), by how many restarts for this came just before. The
#                                    last is longer than listen.STUCK (2 h): a monitor whose advert never changes is
#                                    saved by that rule, which starts again at every restart
WIFI_QUIET_S = 300  # (long enough to type a Wi-Fi password in)
req_s = [None]  # mono_s() of the last request answered (handle)
wifi_dbg = []  # this spell's failed tries, the last 12: (mono_s, networks heard (-1: the scan failed), ours among them,
#                the signal of the one tried or None, wlan.status() after the wait, its address's last 6 or None:
#                v1.3.228; wifi_broke's rows have the first five)
wifi_up_once = [False]
wifi_kept = [0]  # the count of tries WIFI_FILE was last written at (0: not this spell)
wifi_rst_prev = [None]  # the note the last start left if it restarted for this (read where the start's notes are: boot_why)


def wifi_fail(heard, ours, hit):
    try:
        st = wlan.status()
    except Exception:
        st = None
    try:  # (which access point the try went to, its address's last 6: 2026-12-09, each failed first try had gone to
        ap = binascii.hexlify(hit[2]).decode()[-6:] if hit else None  # the strongest point, 10 dB over the one kept)
    except Exception:
        ap = None
    wifi_dbg.append((mono_s(), heard, ours, hit[0] if hit else None, st, ap))
    if len(wifi_dbg) > 12:
        del wifi_dbg[0]
    if wifi_try[0] in (4, 12) and wifi_kept[0] != wifi_try[0]:  # (twice a spell at most: the flash isn't written at
        wifi_kept[0] = wifi_try[0]                               # every try of a long outage, nor again if the count
        wifi_keep()                                              # stands still: a radio call failing before it is counted)


def wifi_joined():
    # on the Wi-Fi: the count of failed tries starts again and the spell is forgotten (a long one kept to read first)
    if wifi_try[0] >= 4:
        wifi_keep('joined')
    wifi_try[0] = wifi_kept[0] = 0
    wifi_slow_n[0] = 0
    wifi_up_once[0] = True
    del wifi_dbg[:]


def wifi_rst_blocked():
    # no restart for the Wi-Fi with an install under way, nor with an update not yet confirmed that is past its first
    # start: it is allowed three (rollback.boot_check), and this restart must never be the one that puts a good version
    # back (the update check does that itself, after its 10 minutes)
    if installing[0]:
        return True
    try:
        f = open('upd.pending')
    except OSError as ex:
        return not (ex.args and ex.args[0] == 2)  # (2: there is none, no update waiting; any other error: can't tell)
    try:
        with f:
            p = json.load(f)
        return not (p.get('stage') == 'installed' and p.get('boots') in (0, 1))  # (anything else: the update check's
    except Exception:                                                            # or rollback.py's to deal with)
        return True


def wifi_keep(why=None):
    try:
        with open(WIFI_FILE, 'w') as f:
            json.dump({'boot': BOOT, 'v': VERSION, 'tries': wifi_try[0], 'up_once': wifi_up_once[0], 'why': why, 'n': wifi_rst_n(), 'err': wifi_err[0], 'errs': wifi_err[1], 'slow': wifi_slow_n[0], 'step': wifi_beat[1], 'still': mono_s() - wifi_beat[0], 'alive': wifi_alive(), 'log': wifi_dbg}, f)
    except Exception as ex:
        try:  # (its print failing too must not stop the restart that called it: Codex, v1.3.227)
            print('wifi note', ex)
        except Exception:
            pass


def wifi_said():
    # the last failed try in words, for the update check's reason
    if wifi_err[0]:
        return ' (the Wi-Fi keeper stopped %d times; the last: %s)' % (wifi_err[1], wifi_err[0])
    if not wifi_dbg:
        return ''
    e = wifi_dbg[-1]
    return ' (%d tries; the last: %s, %s of them this network, status %s)' % (
        wifi_try[0], 'the scan failed' if e[1] < 0 else '%d networks heard' % e[1], e[2], e[4])


def wifi_rst_n():
    # how many starts in a row, up to this one, were restarts for the Wi-Fi
    p = wifi_rst_prev[0]
    if not p:
        return 0
    n = p.get('n', 1)  # (v1.3.141's note had no count)
    return n if type(n) is int and 0 < n < 1000 else 1


def wifi_rst_next(n, up_once):
    # the count the restart's note carries: one more; after a lost connection (the longest wait) the longest again
    return min(max(n + 1, len(WIFI_RST_TRIES) - 1 if up_once else 0), 99)


def wifi_restart_due(tries, up_once, n, idle):
    """A start that has never been on the Wi-Fi restarts after WIFI_RST_TRIES[n] failed tries (n: the restarts for this
    that came just before, wifi_rst_n), one that has been on it after the last (longest) of them, if nobody has used
    its pages for WIFI_QUIET_S (idle: seconds since the last request, None: none yet). (Also never with an install or an unconfirmed update's later starts: wifi_rst_blocked.)"""
    if idle is not None and 0 <= idle < WIFI_QUIET_S:
        return False
    if up_once:  # (it was on the Wi-Fi and lost it: joins have always come back by themselves, so only after the longest
        return tries >= WIFI_RST_TRIES[-1]  # wait; a radio that is stuck is then freed like any other)
    return tries >= WIFI_RST_TRIES[min(max(n, 0), len(WIFI_RST_TRIES) - 1)]


WIFI_STUCK_S = 1200
WIFI_SLOW_MS = 20000  # (in one try, the 20 looks at the radio, whether it is on and the light, take a few ms together)
WIFI_SLOW_RST = 3  # (restarts in a row for it at most: after that the slower rules, WIFI_RST_TRIES and WIFI_STUCK_S)
wifi_slow_n = [0]  # tries in a row that took over WIFI_SLOW_S
WIFI_STALL_S = 120  # (the keeper not moving at all this long, never on the Wi-Fi this start: wifi_stall_due)
wifi_task = [None]  # (its asyncio task: whether it is still alive goes in a restart's record, wifi_keep)
wifi_beat = [0, 0]  # mono_s() the keeper last moved, and the step it was at then (wifi_at; kept with a restart's record)
WIFI_ROUND_S = 60  # (seconds inside the radio's calls in one try: scan ~2 s, the rest a few ms)
wifi_round = [None]  # ms spent inside the radio's calls in the try under way (no awaits in them: another task holding
                     # the loop up is never counted); None between tries


def wifi_alive():
    # the keeper's task still there (None: not known)
    try:
        return not wifi_task[0].done()
    except Exception:
        return None


def wifi_at(step):
    # (the keeper moving: 1 a try begun, 2 its scan, 3 its join, 4 each look (isconnected), 8 the half second after it,
    # 5 the try over, 6 the wait between tries, 9 its half seconds, 7 on the Wi-Fi. 2026-12-09 boot 726: stopped at 4 for
    # 151 s: the look itself or the sleep after it never came back - 8 tells them apart. Boot 744 (v1.3.226): 4 again, with the main loop turning, which no call that
    # blocks can give: 41/42 either side of isconnected say which side it is on)
    wifi_beat[0] = mono_s()
    wifi_beat[1] = step


def wifi_stall_due(still, up_once, has_ssid, idle):
    """The keeper not moving for WIFI_STALL_S on a start never yet on the Wi-Fi. 2026-12-09 boot 679 (v1.3.223, a test
    restart): the first join ended status -1, the second try was counted and then nothing for 19 minutes, the main loop
    turning, no radio call long (no watchdog, no 'slow try'): only the 20-minute stuck rule restarted it, as on 12-07
    (boot 506). Every step of a try moves it within seconds (scan and join are held to WIFI_ROUND_S), so two minutes
    still is a keeper that has stopped: restarted then, the step it stopped at on record."""
    return bool(has_ssid) and not up_once and still >= WIFI_STALL_S and not (idle is not None and 0 <= idle < WIFI_QUIET_S)


def wifi_round_due(ms, idle):
    """A keeper's try that has spent WIFI_ROUND_S or more inside the radio's calls. 2026-12-07 boot 506 (v1.3.178, test
    restart 47 of 50): the first scan heard the network, the first join ended status -1, then the second try sat for 20
    minutes in the radio (each call back soon enough to keep every watchdog fed) and never reached the looks that
    wifi_slow times; only the 20-minute stuck rule restarted it. Asked by the main loop each minute (what the try's calls
    have taken so far) and by the keeper at the end of each try (a long call blocks the main loop too)."""
    return ms is not None and ms >= WIFI_ROUND_S * 1000 and not (idle is not None and 0 <= idle < WIFI_QUIET_S)


def wifi_round_check():
    # (the main loop each minute, and the keeper after each try): a restart, the radio_off() in it included: on an ill
    # radio that hangs and the watchdog resets it a minute later, which came up well both times it happened (12-06, 12-07)
    if (wifi_round_due(wifi_round[0], None if req_s[0] is None else mono_s() - req_s[0])
            and wifi_rst_n() < WIFI_SLOW_RST and not wifi_rst_blocked() and not joining()):
        if leave_note('wifi.rst', {'boot': BOOT, 'tries': wifi_try[0], 'n': wifi_rst_n() + 1}):
            wifi_keep('slow try')
            restart()


def wifi_slow():
    """A failed try whose looks at the radio took over WIFI_SLOW_MS between them (only the calls themselves are timed:
    another task holding the loop up is not the radio): the radio chip is answering, but each call into it takes many seconds
    (2026-12-06, on record: after a restart the first scan heard the network, the first join failed, and then two
    tries took 20 minutes; no error, the loop still turning, the light dark). Nothing gets better from waiting: a
    restart at once if this start has never been on the Wi-Fi (the second such try in a row if it has), unless
    WIFI_SLOW_RST starts in a row were already restarts for the Wi-Fi, an install or unconfirmed update is under way, or somebody has used its pages in the last WIFI_QUIET_S."""
    wifi_slow_n[0] += 1
    idle = None if req_s[0] is None else mono_s() - req_s[0]
    if idle is not None and 0 <= idle < WIFI_QUIET_S:
        return  # (somebody is using its pages, the setup network's: a radio that serves them is not that ill)
    if (not wifi_up_once[0] or wifi_slow_n[0] >= 2) and wifi_rst_n() < WIFI_SLOW_RST and not wifi_rst_blocked():
        if leave_note('wifi.rst', {'boot': BOOT, 'tries': wifi_try[0], 'n': wifi_rst_n() + 1}):
            wifi_keep('slow')
            restart()
wifi_err = [None, 0]  # the keeper's own last error, and how many it has had this start


def wifi_restart_check(why='restart'):
    # the restart for the Wi-Fi, when it is due and allowed: the record kept, the note left (no note, no restart: the
    # note is what spaces them out)
    if wifi_restart_due(wifi_try[0], wifi_up_once[0], wifi_rst_n(),
                        None if req_s[0] is None else mono_s() - req_s[0]) and not wifi_rst_blocked():
        if leave_note('wifi.rst', {'boot': BOOT, 'tries': wifi_try[0], 'n': wifi_rst_next(wifi_rst_n(), wifi_up_once[0])}):
            wifi_keep(why)  # (after the note: a note that cannot be written must not have the record written at every try)
            restart()


def wifi_broke(ex):
    """The keeper itself stopped on an error: the radio chip not answering (2026-12-06: after a restart the app ran for
    30 minutes with no Wi-Fi and no light, nothing counted, nothing restarted). Kept (the record says which error),
    counted as three failed tries, and the restart rule asked like after any failed try."""
    wifi_err[0] = (repr(ex) or '?')[:80]
    wifi_err[1] += 1
    wifi_try[0] += 3
    wifi_dbg.append((mono_s(), -1, 0, None, None))
    if len(wifi_dbg) > 12:
        del wifi_dbg[0]
    if wifi_err[1] in (1, 4):  # (twice a start at most, as wifi_fail: the flash isn't written at every one)
        wifi_keep('broke')
    wifi_restart_check('broke')


def wifi_stuck_due(up, up_once, tries, has_ssid, idle):
    """Whatever the reason: WIFI_STUCK_S after the start, never on the Wi-Fi yet and hardly a try counted (a keeper that
    tries counts three a minute, and its own rule restarts it): the keeper is not running at all."""
    return (bool(has_ssid) and not up_once and up >= WIFI_STUCK_S and tries < 10
            and not (idle is not None and 0 <= idle < WIFI_QUIET_S))


def wifi_stuck_check():
    # (the main loop asks this every minute)
    if (wifi_stall_due(mono_s() - wifi_beat[0], wifi_up_once[0], cfg.get('ssid'), None if req_s[0] is None else mono_s() - req_s[0])
            and wifi_rst_n() < WIFI_SLOW_RST and not wifi_rst_blocked() and not joining()):
        if leave_note('wifi.rst', {'boot': BOOT, 'tries': wifi_try[0], 'n': wifi_rst_n() + 1}):
            wifi_keep('stalled')
            restart()
    if wifi_stuck_due(mono_s(), wifi_up_once[0], wifi_try[0], cfg.get('ssid'),
                      None if req_s[0] is None else mono_s() - req_s[0]) and not wifi_rst_blocked() and not joining():
        if leave_note('wifi.rst', {'boot': BOOT, 'tries': wifi_try[0], 'n': wifi_rst_next(wifi_rst_n(), False)}):
            wifi_keep('stuck')
            restart()


async def wifi_keeper():
    # (an error anywhere in the keeper: noted, counted, and the keeper begun again 10 s on; never left stopped)
    while True:
        try:
            await wifi_keeper_run()
        except Exception as ex:
            try:  # (a print that fails here would have ended the keeper for good, skipping wifi_broke: Codex, v1.3.227)
                print('wifi keeper', repr(ex))
            except Exception:
                pass
            wifi_round[0] = None  # (that try is over: wifi_broke counts it)
            wifi_broke(ex)
        except BaseException as ex:  # (not an Exception: keep() can't start it again - on record for the stall rule's
            try:  # restart, wifi_keep, which says how it ended; the text failing, no memory: still the same one raised)
                wifi_err[0] = ('ended: ' + repr(ex))[:80]
            except Exception:
                pass
            raise
        await asyncio.sleep(10)


async def wifi_keeper_run():
    wlan.active(True)
    wlan.config(pm=0xa11140)  # power-save off: steadier for BLE coexistence + HTTP
    net_apply()
    while True:
        wifi_at(1)
        if joining():
            await try_join(join[0])
        if cfg.get('ssid') and not wlan.isconnected():
            heard, ours = -1, 0
            ms = 0  # (the time the looks at the radio themselves take, this try)
            wifi_round[0] = 0  # (a try under way: the time inside the radio's calls counted, wifi_round_check)
            t_c = time.ticks_ms()
            try:
                wlan.disconnect()  # (a connect still under way from the last try: never a second on top)
                net_apply()
                wifi_at(2)
                ph_on(2)
                try:
                    nets = wlan.scan()  # (~2 s: which of its access points is nearest, before every join)
                    note_seen(nets)
                    heard, sb = len(nets), cfg['ssid'].encode()
                    for n in nets:
                        ours += n[0] == sb
                    nets = None
                except Exception as ex:
                    print('scan err', ex)
                ph_off(2)
                wifi_try[0] += 1
                wifi_at(3)
                if wifi_try[0] % 3 == 0:  # (every third try: any access point, in case the nearest one is the trouble)
                    keeper_hit[:] = [None, True]
                    join_wifi(cfg['ssid'], cfg.get('pw', ''), None)
                else:
                    keeper_hit[:] = [pick_ap(cfg['ssid'].encode()), True]
                    join_wifi(cfg['ssid'], cfg.get('pw', ''), keeper_hit[0])
            except Exception as ex:
                print('wifi err', ex)
            wifi_round[0] += time.ticks_diff(time.ticks_ms(), t_c)  # (disconnect, scan, join: no await among them)
            for _ in range(20):
                wifi_at(4)
                if joining():
                    break  # (the setup screen's network goes first; try_join drops this attempt)
                t_r = time.ticks_ms()
                wifi_at(41)
                on = wlan.isconnected()
                wifi_at(42)
                d_r = time.ticks_diff(time.ticks_ms(), t_r)
                ms += d_r
                if wifi_round[0] is not None:
                    wifi_round[0] += d_r
                if on:
                    wifi_round[0] = None  # (on the Wi-Fi: the try is over, whatever the clock's fetch takes)
                    print('wifi ok', wlan.ifconfig())
                    wifi_joined()  # (the count is of failed tries in a row; and it has been on the Wi-Fi this start)
                    ntp_wait[0] = ntp_wait[1] = 0  # (a fresh join: try straight away)
                    await ntp_sync()
                    break
                if ms > WIFI_SLOW_MS:
                    break  # (each call into the radio taking seconds: no point in the rest of them)
                t_r = time.ticks_ms()
                led.toggle()
                d_r = time.ticks_diff(time.ticks_ms(), t_r)
                ms += d_r
                if wifi_round[0] is not None:
                    wifi_round[0] += d_r
                wifi_at(8)
                await asyncio.sleep(0.5)
            wifi_at(5)
            if not wlan.isconnected() and not joining():
                wifi_fail(heard, ours, keeper_hit[0])
                if ms <= WIFI_SLOW_MS:
                    wifi_slow_n[0] = 0
                elif not wlan.isconnected():  # (looked at once more: a join that came at the last moment is no restart)
                    wifi_slow()
                wifi_restart_check()
        if join[0] and join[0]['state'] == 'ok' and (not wlan.isconnected() or mono_s() >= ap_hold[0]):
            join[0] = None  # (that setup is over: never shown again as "connected" later)
        if wlan.isconnected():
            wifi_at(7)
            wifi_round[0] = None
            led.value(1)
            wifi_joined()  # (however late the join came: it worked)
            if keeper_hit[1]:
                keeper_hit[1] = False
                keep_ap(keeper_hit[0])
            if await net_check():
                ap_on()
            elif ap.active() and mono_s() >= ap_hold[0] and not joining():
                if ap_hold[0]:
                    if not setup_restart_ok():
                        await asyncio.sleep(10)
                        continue  # (the setup network stays until it can)
                    restart()  # (after joining from the setup screen: start afresh on the home Wi-Fi, the way it always
                    # starts; switching the setup network off under the new connection once left it joined but dead)
                ap.active(False)
            if time.time() < 1700000000 and ntp_due():
                await ntp_sync()  # clock still unset; retry (backing off)
        else:
            led.value(0)
            if not cfg.get('ssid') or boot_grace_over():
                t_c = time.ticks_ms()
                ap_on()  # (it scans too, for a channel: counted with the try)
                if wifi_round[0] is not None:
                    wifi_round[0] += time.ticks_diff(time.ticks_ms(), t_c)
            if wifi_round[0] is not None:
                wifi_round_check()  # (here too: the main loop can't look while a call holds everything up)
            wifi_round[0] = None  # (the try and what follows it done: the wait before the next is no try)
        for _ in range(20):
            wifi_at(6)
            if joining():
                break
            wifi_at(9)
            await asyncio.sleep(0.5)


# ---------- history ----------
# Each new hourly measurement (listen.py) is appended to h_<last 6 hex of mac>.bin as
# <uint32 epoch (when it appeared), uint16 mm>: 52 KB a year
# per tank. Distances, not litres, so changing a tank's shape re-maps the whole history.
# Daily at 03:00 UTC, readings older than KEEP_HOURLY_DAYS shrink to one per day (that day's
# median; histstore.py), so history stays ~110 KB per tank for good.
KEEP_HOURLY_DAYS = 730


def hist_name(mac):
    return 'h_' + mac.replace(':', '')[-6:] + '.bin'


# One-off (v1.3.27): before v1.3.26 Earlier readings took litres typed in as usable oil. The only reading ever typed in
# was a new tank's fill (all the oil in it) for 2026-10-29 08:00 UTC, stored as 582 mm: put it where that much oil
# in all, less the part below the outlet, would read. Matches nothing else (the exact second and distance), runs once.
FIX_T, FIX_MM = 1793260800, 582


def fix_typed_fill():
    if cfg.get('fix1029'):
        return
    retry = False
    for mac, t in cfg['tanks'].items():
        hit = False
        try:
            name = hist_name(mac)
            with open(name, 'rb') as f:  # sorted by time: find it by halves
                lo, hi = 0, os.stat(name)[6] // 6
                while lo < hi:
                    md = (lo + hi) // 2
                    f.seek(md * 6)
                    if struct.unpack('<I', f.read(4))[0] < FIX_T:
                        lo = md + 1
                    else:
                        hi = md
                f.seek(lo * 6)
                r = f.read(6)
            if len(r) < 6 or struct.unpack('<IH', r) != (FIX_T, FIX_MM):
                continue
            hit = True
            un = unusable(t)
            if not un:  # (the part below the outlet not known yet: again once it is)
                retry = True
                continue
            H = int(float(t['height_cm']) * 10)
            ls = litres_many(t, range(H + 1))
            want = ls[FIX_MM] - un[0]
            mm = H if want <= 0 else min(range(H + 1), key=lambda i: abs((ls[i] or 0) - want))  # (none left: the outlet)
            with open('fix.up', 'wb') as o:
                o.write(struct.pack('<IH', FIX_T, mm))
            merge_hist(name, 'fix.up', True)
            last_saved.pop(mac, None)
            print('fix 29 Oct', mac, FIX_MM, '->', mm)
        except Exception as ex:
            print('fix 29 Oct', mac, repr(ex))
            # found but not rewritten (no room for the copy, say), or the file there but unreadable: again next start
            retry = retry or hit or not (isinstance(ex, OSError) and ex.args and ex.args[0] == 2)
        finally:
            rm('fix.up')
    if retry:
        return
    cfg['fix1029'] = True
    save_cfg(cfg)


async def compact_all(now):
    for mac in list(cfg['tanks']):  # ~2 s per 2-year file; let BLE/HTTP run in between
        try:
            ph_on(13)
            try:
                print('compact', mac, histstore.compact(hist_name(mac), now - KEEP_HOURLY_DAYS * 86400))
            finally:
                ph_off(13)
        except Exception as ex:
            print('compact err', mac, ex)
        await asyncio.sleep(0)


drop_done = {}  # mac -> the times of the last readings the sudden-drop check has had (as many as can wait to be saved)


async def drop_once(mac, t, lvl):
    # the sudden-drop check, once a reading: after it's saved (a memory restart in the check never loses the reading),
    # or - when it can't be (drops_unsaved) - without waiting for that
    seen = drop_done.setdefault(mac, [])  # (the last few times checked: two waiting aren't each checked again in turn, and a
    if t in seen:                          # clock put back - its readings' times going back - still has new ones checked, Codex)
        return
    seen.append(t)
    del seen[:-104]  # (as many as can wait to be saved - pending holds 100 - so a long queue isn't checked again, Codex)
    try:
        await drop_check(mac, t, lvl)
    except Exception as ex:
        print('drop check err', ex)


async def drops_unsaved():
    # the history file won't take a reading (the flash full): each reading waiting to be saved has its sudden-drop check
    # now, every tank's (one tank's stuck file kept every reading behind it waiting, Codex 2026-12-08)
    for m2, t2, l2 in list(pending):
        if t2 >= 1700000000 and m2 in cfg['tanks']:
            await drop_once(m2, t2, l2)


async def recorder():
    # Save each new measurement with the time it appeared (one per sensor per hour).
    done_day = None
    while True:
        await asyncio.sleep(10)
        now = time.time()
        while len(pending) > 100:  # bound: a stuck flash can't eat the memory
            pending.pop(0)
        try:
            note_clock(now)  # (before any reading heard since the clock came back is saved: the gap is fixed first)
        except Exception as ex:
            print('unset err', ex)
        while pending:
            mac, t, lvl = pending[0]
            if t >= 1700000000 and mac in cfg['tanks']:  # clock set, tank still configured
                try:
                    with open(hist_name(mac), 'ab') as f:
                        f.write(struct.pack('<IH', t, lvl))
                    if mac not in last_saved or last_saved[mac] is None or t >= last_saved[mac][0]:
                        last_saved[mac] = (t, lvl)
                except Exception as ex:
                    print('hist err', ex)
                    await drops_unsaved()  # (not saved - a full flash: their sudden-drop check all the same, Codex)
                    break  # keep it; try again next time
                pending.pop(0)
                try:  # the monitor's battery, once a day, for the long run (battlog.py)
                    d = hawki.get(mac) or {}
                    battlog.add(mac, weather.day_of(t), batt_of(d), d.get('temperature'))
                except Exception as ex:
                    print('battlog err', ex)
                await drop_once(mac, t, lvl)
                continue
            pending.pop(0)
        save_clk()
        try:
            unset_step(now)
        except Exception as ex:
            print('unset err', ex)
        if now >= 1700000000 and (now // 3600) % 24 >= 3 and done_day != now // 86400:
            done_day = now // 86400
            await compact_all(now)


def save_clk():
    # each saved reading's two clocks (clocklog.py)
    while pending_clk:
        mac, at, heard, mts = pending_clk[0]
        if mac in cfg['tanks']:
            try:
                try:
                    clocklog.add(mac, at, heard, mts)
                except MemoryError:  # (clocklog.py is loaded for each use, v1.3.177: short of memory, collect and once more)
                    gc.collect()
                    clocklog.add(mac, at, heard, mts)
            except Exception as ex:
                print('clocklog err', ex)
                break  # keep it; try again next time
        pending_clk.pop(0)


@phased(11)
def save_pending():
    # write queued readings now, a planned restart is coming (the recorder only gets to them every 10 s, and after
    # the restart the same reading is only a baseline: that hour would be missing)
    save_clk()
    try:  # (the newest forecast, not the one written up to an hour ago: HA's date stays where it was. Any error here,
        if fc_dirty[0]:  # the readings below are written all the same: Codex)
            fc_save()
            fc_dirty[0] = False
    except Exception as ex:
        print('fc save err', ex)
    while pending:
        mac, t, lvl = pending.pop(0)
        if t >= 1700000000 and mac in cfg['tanks']:
            try:
                with open(hist_name(mac), 'ab') as f:
                    f.write(struct.pack('<IH', t, lvl))
            except Exception as ex:
                print('hist err', ex)
    while pending_unset:
        mac, tk, sts, mm = pending_unset.pop(0)
        try:
            unset.add(mac, mono_s() - time.ticks_diff(time.ticks_ms(), tk) // 1000, sts, mm, BOOT)
        except Exception as ex:
            print('unset err', ex)


def radio_off():
    """The radio chip switched off before a planned restart. machine.reset() restarts the processor, not the radio chip
    (Wi-Fi, Bluetooth and the LED are on it): on 2026-12-05/06 three ordinary restarts of the running app left a Pico
    that loaded the app and then sat with no Wi-Fi and no light until its plug was pulled (the restart that ends an
    install, app.py's, came back then, but its next start hung in the first Wi-Fi scan twice: app._radio_off() does the
    same since v1.3.196). So: the scan stopped, Bluetooth off, the
    Wi-Fi driver shut down (which takes the chip's power away), then its power pin held low for a moment: what pulling
    the plug does for it. Each step on its own: one that fails or is missing must not stop the restart."""
    ph_on(0)  # (calls into the radio: one that never comes back is restarted from after WD_RADIO_S, and on record)
    for f in (lambda: ble.gap_scan(None), lambda: ble.active(False), lambda: wlan.deinit(),
              lambda: machine.Pin(23, machine.Pin.OUT, value=0)):  # (GPIO23: the radio chip's power, WL_ON)
        try:
            f()
        except Exception as ex:
            print('radio off', repr(ex))
    ph_off(0)
    try:
        time.sleep_ms(RADIO_OFF_MS)
    except Exception:
        pass


RADIO_OFF_MS = 250


TRIAL_PLANNED = 6  # (planned restarts given back in one update's trial: a version that restarts itself in a loop still goes)


def trial_planned():
    """A planned restart while a new version is on trial gives back the start it is about to use. main.py's
    rollback.boot_check counts every start until the version confirms itself (3, then the old version back), so the
    Restart button pressed a few times in an update's first minutes put a good version back (2026-12-09: v1.3.224,
    three test restarts). Only once the new version has started (boots >= 1: not the old one's restart that ends the
    install), at most TRIAL_PLANNED times, then they count again. main.py and rollback.py never go over the air: done here."""
    try:
        with open('upd.pending') as f:
            p = json.load(f)
        b, n = p.get('boots', 0), p.get('planned', 0)
        if p.get('stage') != 'installed' or type(b) is not int or type(n) is not int or b < 1 or not 0 <= n < TRIAL_PLANNED:
            return False
        p['boots'], p['planned'] = b - 1, n + 1  # (boots + planned unchanged: the count app.py's _trial_counted
        with open('upd.tmp', 'w') as f:  # watches still moves on by one at every start, and nothing else is written)
            json.dump(p, f)
        os.rename('upd.tmp', 'upd.pending')
        return True
    except Exception:  # (none, unreadable, flash full: the restart all the same, counted as before)
        return False


def restart():
    # every planned restart (not the watchdog's: the loop is stuck then)
    try:
        save_pending()
    except Exception as ex:
        print('save err', ex)
    trial_planned()
    try:
        radio_off()
    except Exception as ex:  # (out of memory, say, which is one of the reasons to restart: the restart all the same)
        print('radio off', repr(ex))
    ph_planned()
    machine.reset()


def note_clock(now):
    # the moment the clock is first set this start: the end of the gap, and its start for each tank (the last
    # reading saved before it was lost), fixed before anything else is saved or placed
    if now < 1700000000 or clock_set_at[0] is not None:
        return
    clock_set_at[0], clock_mono[0] = int(now), mono_s()
    for mac in cfg['tanks']:
        gap_from[mac] = max([t for t, mm in hist_tail(mac, 60) if t < clock_set_at[0]] or [0])


def unset_step(now):
    # readings heard while the clock wasn't set: keep them aside; once it is, place them in the gap (unset.py)
    while pending_unset:
        mac, tk, sts, mm = pending_unset.pop(0)
        unset.add(mac, mono_s() - time.ticks_diff(time.ticks_ms(), tk) // 1000, sts, mm, BOOT)
    if now < 1700000000 or clock_set_at[0] is None:
        return
    for mac in list(cfg['tanks']):
        if not unset.maybe(mac):  # (none kept aside: nothing loaded, nothing read)
            continue
        recs = unset.records(mac)
        if not recs or hist_busy[0]:
            continue
        a = anchor.get(mac)
        if unset.needs_anchor(recs, BOOT) and a is None and now - clock_set_at[0] < 2 * 3600:
            continue  # (wait up to 2 hours for a new measurement to tell the sensor's clock from real time)
        placed = unset.place(recs, BOOT, clock_set_at[0], clock_mono[0], a, gap_from.get(mac, 0), clock_set_at[0])
        if placed:
            with open('u.up', 'wb') as f:
                for t, mm in placed:
                    f.write(struct.pack('<IH', t, mm))
            unset.clear(mac)  # (first: a power cut after this can lose them, but never add them twice)
            hist_busy[0] = True
            try:
                merge_hist(hist_name(mac), 'u.up')
            except ValueError as ex:  # (refused: dropped, rather than tried again every 10 s)
                print('unset merge refused', ex)
            finally:
                hist_busy[0] = False
                rm('u.up')
            last_saved.pop(mac, None)
        print('unset: %s placed %d of %d' % (mac, len(placed), len(recs)))
        unset.clear(mac)


_curve_c = []  # [(the tank's settings as JSON, its curve as JSON)]: the last few asked for (the history page tries tank_l's)
CURVE_KEEP = 3


def curve_json(t):
    # litres at every 10 mm of the tank's height, as JSON: ~440 ms of work on the Pico (measured, v1.3.170), every
    # page load with its stamp changed, and every tank_l the history page tries. It depends only on the tank's settings:
    # kept per settings (their JSON the key: any change, a trial tank_l too, is a new key), the last CURVE_KEEP, as text
    # (~0.9 KB each; the floats themselves would be ~2 KB, each one an object on the Pico).
    k = json.dumps(t)
    for i, (kk, v) in enumerate(_curve_c):
        if kk == k:
            if i:
                _curve_c.insert(0, _curve_c.pop(i))
            return v
    v = json.dumps(_curve(t))
    _curve_c.insert(0, (k, v))
    del _curve_c[CURVE_KEEP:]
    return v


def curve(t):
    return json.loads(curve_json(t))  # (a new dict each time: a caller may change it)


def _curve(t):
    H = float(t['height_cm']) * 10
    n = int(H // 10)
    out = [round(v, 1) for v in litres_many(t, [min(H, i * 10) for i in range(n + 1)])]
    if n * 10 < H:
        out.append(0.0)
    return {'step': 10, 'h': H, 'l': out}


# ---------- admin PIN + sessions ----------
# The PIN is stored salted + hashed; sessions are random tokens kept (hashed) in config.json so a
# restart doesn't sign everyone out. Wrong PINs lock sign-in for 30 s after 5 tries, doubling to 1 h.
lock = {'fails': 0, 'until': 0, 'wait': 30}


def _sha(s):
    import hashlib
    return binascii.hexlify(hashlib.sha256(s.encode()).digest()).decode()


def pin_ok(pin):
    return bool(cfg.get('pin')) and _sha(cfg.get('pin_salt', '') + str(pin)) == cfg['pin']


def new_session():
    tok = binascii.hexlify(os.urandom(16)).decode()
    cfg['sessions'] = (cfg.get('sessions') or [])[-7:] + [_sha(tok)]
    save_cfg(cfg)
    return tok


def authed(tok):
    return bool(tok) and bool(cfg.get('pin')) and _sha(tok) in (cfg.get('sessions') or [])


def set_pin(pin):
    pin = str(pin or '')
    if not 4 <= len(pin) <= 12:
        raise ValueError('use 4 to 12 characters')
    cfg['pin_salt'] = binascii.hexlify(os.urandom(8)).decode()
    cfg['pin'] = _sha(cfg['pin_salt'] + pin)
    cfg['sessions'] = []  # everyone else has to sign in with the new PIN
    return new_session()


FIRST_PIN_SECS = 1800


first_pin_until = [FIRST_PIN_SECS]  # mono_s(): a first PIN may be set until then (30 min after start or a BOOTSEL reset)


def on_ap(peer):
    # the request came in over the setup network (not the home Wi-Fi)
    return ap.active() and peer.startswith(ap.ifconfig()[0].rsplit('.', 1)[0] + '.')


def may_set_first_pin(peer):
    # Without a PIN, whoever sets one first owns the Pico. So a FIRST PIN can only be set from the
    # setup network (while it's actually up), or within 30 minutes of the Pico starting.
    return on_ap(peer) or mono_s() < first_pin_until[0]


def try_login(pin):
    now = time.time()
    if now < lock['until']:
        raise ValueError('too many wrong PINs: try again in %d seconds' % (lock['until'] - now))
    if pin_ok(pin):
        lock.update(fails=0, wait=30)
        return new_session()
    lock['fails'] += 1
    if lock['fails'] >= 5:
        lock['until'] = now + lock['wait']
        lock['wait'] = min(3600, lock['wait'] * 2)
        lock['fails'] = 0
    raise ValueError('wrong PIN')


def pin_reset():
    # forget the PIN and every session, and let a new PIN be set for the next 30 minutes (on automatic
    # addressing there's no restart, so the window from start-up would long have closed)
    for k in ('pin', 'pin_salt', 'sessions'):
        cfg.pop(k, None)
    first_pin_until[0] = mono_s() + FIRST_PIN_SECS
    lock.update(fails=0, wait=30, until=0)  # (wrong tries with the old PIN mustn't lock out the new one)
    save_cfg(cfg)


async def bootsel_reset():
    # Physical PIN reset: hold BOOTSEL for 5 s (needs someone at the Pico).
    try:
        import rp2
        rp2.bootsel_button()
    except Exception:
        return
    held = 0
    while True:
        await asyncio.sleep(0.5)
        held = held + 1 if rp2.bootsel_button() else 0
        if held == 10:
            was_fixed = bool(cfg.get('net')) or bool(net_trial[0])
            net_trial[0] = None  # (before anything waits: nothing on trial can be kept from here on)
            net_gen[0] += 1
            rm(netcfg.TRY)
            cfg.pop('net', None)
            pin_reset()
            print('PIN cleared by BOOTSEL')
            for _ in range(10):
                led.toggle()
                await asyncio.sleep(0.1)
            if was_fixed:  # and back to an automatic address (needs a restart)
                restart()


def free_bytes():
    st = os.statvfs('/')
    return st[0] * st[3]


async def read_body_to(r, name, clen, pre=b'', secs=120):
    pre = pre[:clen]
    got, dl = len(pre), time.ticks_add(time.ticks_ms(), secs * 1000)
    with open(name, 'wb') as fh:
        fh.write(pre)
        while got < clen:
            left = time.ticks_diff(dl, time.ticks_ms())
            if left <= 0:
                raise OSError('upload too slow')
            chunk = await asyncio.wait_for(r.read(min(1024, clen - got)), left / 1000)
            if not chunk:
                break
            fh.write(chunk)
            got += len(chunk)
    return got


def rm(name):
    try:
        os.remove(name)
    except OSError:
        pass


MUTATING = ('/api/tank', '/api/tank/delete', '/api/tank/offset', '/api/wifi', '/api/delivery', '/api/restore', '/api/hist',
            '/api/update/install', '/api/restart', '/api/maint', '/api/primary', '/api/hostname', '/api/notify', '/api/notify/test', '/api/location', '/api/price', '/api/year', '/api/net', '/api/mqtt', '/api/boiler', '/api/boiler/sensors', '/api/tado', '/api/tado/connect', '/api/tado/schedule', '/api/tado/schedule/read', '/api/tado/boost',
            '/api/wifi/try', '/api/setup/done', '/api/share')


# ---------- views ----------

last_saved = {}  # mac -> (epoch, mm): the newest reading in its history file (read once, then kept up to date)


def saved_last(mac):
    if mac not in last_saved:
        last_saved[mac] = None
        try:
            n = os.stat(hist_name(mac))[6] // 6
            if n:
                with open(hist_name(mac), 'rb') as f:
                    f.seek((n - 1) * 6)
                    last_saved[mac] = struct.unpack('<IH', f.read(6))
        except Exception:
            pass
    return last_saved[mac]


def hist_tail(mac, n):
    # the newest n saved readings [(t, mm), ...]
    try:
        k = os.stat(hist_name(mac))[6] // 6
        with open(hist_name(mac), 'rb') as f:
            f.seek(max(0, k - n) * 6)
            raw = f.read()
        return [struct.unpack('<IH', raw[i:i + 6]) for i in range(0, len(raw) - 5, 6)]
    except Exception:
        return []


def fell_in_a_day(mac, t, now, since=0):
    # litres the tank went down over about the last day, counting only readings from `since` (when it went on
    # standby); median of 5 readings at each end (5 mm steps jitter, and one misread mustn't tip it). None without
    # a reading in the last 3 hours and 5 from 20+ hours before it
    recs = [r for r in hist_tail(mac, 60) if r[0] >= since]
    if len(recs) < 10 or now - recs[-1][0] > 3 * 3600:
        return None
    old = [r for r in recs if r[0] <= recs[-1][0] - 20 * 3600][-5:]
    if len(old) < 5:
        return None
    med = lambda rs: sorted(r[1] for r in rs)[2]
    a, b = reading(t, med(old))[0], reading(t, med(recs[-5:]))[0]
    return None if a is None or b is None else a - b


SWITCH_FELL_L = 8.0   # a standby tank down this much in a day...
SWITCH_STEADY_L = 3.0  # ...while the tank in use moved less than this (either way): the valves were probably switched
_hint = [None, None]  # (what it was worked out from, the hint)


def switch_hint(now):
    # "Looks like you've switched to Tank 2": only ever shown as a hint; the modes are the user's to change
    use = [m for m, t in cfg['tanks'].items() if mode_of(t) == 'use']
    sb = [m for m, t in cfg['tanks'].items() if mode_of(t) == 'standby']
    if len(use) != 1 or not sb:
        return None
    key = (now // 600, cfg_gen[0]) + tuple(saved_last(m) for m in use + sb)
    if _hint[0] != key:  # (every 10 minutes at most: a few hundred bytes read per tank)
        h = None
        try:  # (never let a hint break /api/state)
            u = fell_in_a_day(use[0], cfg['tanks'][use[0]], now)
            if u is not None and abs(u) < SWITCH_STEADY_L:
                fell = []
                for m in sb:
                    iso = cfg['tanks'][m].get('isolated')
                    f = fell_in_a_day(m, cfg['tanks'][m], now, iso if type(iso) is int else 0)
                    if f is not None and f >= SWITCH_FELL_L:
                        fell.append((m, f))
                if len(fell) == 1:  # (two standby tanks going down: can't tell which)
                    h = {'from': use[0], 'to': fell[0][0], 'fell': round(fell[0][1])}
        except Exception as ex:
            print('switch hint err', ex)
        _hint[0], _hint[1] = key, h
    return _hint[1]


# ---------- the order date, for Home Assistant ----------
# The forecast (seasons, weather, your own years) runs in the browser: too heavy for the Pico. Whenever the
# dashboard works it out it sends it here: from t0 (its last reading) the litres it expects to have been used by
# the end of each day after, for 400 days (running totals, so rounding never adds up). The Pico then steps from its
# own latest reading the same way the dashboard does (a day at a time until the reorder level), so with the same
# reading it gives the same date, and it keeps up as new readings come in between visits.
FC_FILE = 'fc.json'
forecasts = {}  # 'all' or a tank's mac -> {'t0', 'cur' (the dashboard's start level), 'cum': [...], 'at'}
_fc_spare = [None]  # a float array no forecast uses any more, for fc_parse to fill (v1.3.161)
FC_DAYS = 400  # (the running totals the dashboard sends: common.js fcBody)
fc_saved = [-86400]  # mono_s() of the last save (at most hourly: the dashboard sends every 10 minutes while open). Not 0:
# mono_s() counts from the start, so nothing was saved in a start's first hour, and a restart in it brought back an older
# forecast (2026-12-09: HA's order date 30 Dec -> 2 Jan after each restart, the one saved at 22:59 from a stale page)
fc_dirty = [False]  # a forecast taken but not written yet: written by save_pending() before any planned restart


def load_forecasts():
    try:
        f = load_json(FC_FILE, FC_FILE + '.bad')
        for k, v in f.items():
            if isinstance(v, dict) and isinstance(v.get('cum'), list):
                v['cum'] = array.array('f', v['cum'])  # (kept as 4-byte numbers: fc_parse)
                forecasts[k] = v
    except Exception as ex:
        print('forecast load err', ex)
    try:  # (one spare made now, while memory is whole: measured on the Pico, at night even 1.6 KB in one piece was
        _fc_spare[0] = array.array('f', bytearray(4 * FC_DAYS))  # refused; the dashboard always sends FC_DAYS)
    except MemoryError:
        pass


def fc_parse(body):
    """The dashboard's forecast POST (JSON) -> its dict, the running totals ('cum', up to 400 numbers) read straight
    into a float array (by json, 64 at a time) and everything else by json. v1.3.161: json.loads made them a list of
    400 boxed floats (6.4 KB in 16-byte pieces, and a 2 KB list), and at night, with tado's fill running, every
    dashboard's POST failed with "memory allocation failed, allocating 2048 bytes" (measured 2026-12-07 01:40); kept
    as such they were 6.4 KB of the heap for each forecast all day. Now 1.6 KB a forecast, the same numbers (the Pico's
    floats are 4-byte), read into the array of the forecast it replaced: no new block for it once one has gone."""
    s = body.find(b'"cum"')
    if s < 0 or body.find(b'"cum"', s + 5) >= 0 or b'\\' in body:
        return json.loads(body)  # (none, "cum" more than once, or any escape (a key could be "\u0063um"): read whole,
                                 # as before, so never the wrong one; the dashboard's own never has any of them)
    a = body.find(b'[', s)
    e = body.find(b']', a + 1) if a >= 0 else -1
    if e < 0 or body[s + 5:a].strip(b' \t\n\r') != b':':  # (JSON's own spaces only)
        raise ValueError('bad forecast')
    n, i = 0, a + 1
    while True:  # (the numbers counted first: the array made once, at its size)
        n += 1
        i = body.find(b',', i, e)
        if i < 0:
            break
        i += 1
        if n >= 400:
            raise ValueError('bad forecast')  # (a comma after the 400th: more than 400; '[]' fails at num(''))
    cum = _fc_spare[0]  # (the array a forecast before this one had, filled again: no 1.6 KB needed in one piece. At night,
    _fc_spare[0] = None  # with tado's fill on, even that was refused, measured on the Pico: it was made at a start)
    if cum is None or len(cum) != n:
        cum = array.array('f', bytearray(4 * n))  # (n zero floats: from raw bytes)
    try:
        _fc_fill(body, cum, a, e, n)
        b = json.loads(body[:s] + b'"cum":null' + body[e + 1:])
        if b.get('cum', 0) is not None:  # (the "cum" found was inside something else: not the forecast's own)
            raise ValueError('bad forecast')
    except Exception:
        _fc_spare[0] = cum  # (given back: not kept anywhere)
        raise
    b['cum'] = cum
    return b


def _fc_fill(body, cum, a, e, n):
    i, k = a + 1, 0
    while k < n:  # (by json, 64 at a time: a small list each, ~60 ms in all where float() one at a time took 225)
        j, m = i, 0
        while m < 64 and k + m < n:
            m += 1
            j = body.find(b',', j, e) + 1 if k + m < n else e + 1
        part = json.loads(b'[' + body[i:j - 1] + b']')
        if len(part) != m:
            raise ValueError('bad forecast')
        for x in part:
            cum[k] = num(x, 0, 1000000)
            k += 1
        part = None
        i = j


def set_forecast(b):
    if isinstance(b, (bytes, bytearray)):
        b = fc_parse(b)
    try:
        _set_forecast(b)
    except Exception:
        c = b.get('cum') if isinstance(b, dict) else None
        if isinstance(c, array.array) and not any(f['cum'] is c for f in forecasts.values()):
            _fc_spare[0] = c  # (refused: its array kept for the next)
        raise


def _set_forecast(b):
    key = str(b.get('mac', '')).lower()
    if key != 'all' and key not in cfg['tanks']:
        raise ValueError('unknown tank')
    if b.get('v') != VERSION:  # (only this version's page: one left open since before an update sent the old code's
        raise ValueError('a page from another version')  # forecast, and HA's order date flipped between the two)
    now = time.time()
    t0 = int(b['t0'])  # (an int: single-precision floats would round it to 128 s)
    if now < 1700000000 or not now - 3 * 86400 <= t0 <= now + 3600:
        raise ValueError('bad time')
    cum = b.get('cum')
    if isinstance(cum, list) and 1 <= len(cum) <= 400:
        c = array.array('f', bytearray(4 * len(cum)))
        for k in range(len(cum)):
            c[k] = num(cum[k], 0, 1000000)
        cum = c
    elif not isinstance(cum, array.array) or not 1 <= len(cum) <= 400:
        raise ValueError('bad forecast')
    for k in range(1, len(cum)):
        if cum[k] < cum[k - 1]:
            raise ValueError('bad forecast')
    new = key not in forecasts
    # (the reorder level is never taken from the request: the Pico's own settings, so a made-up forecast from
    # someone on the Wi-Fi can't set it)
    cur = num(b['cur'], 0, 1000000)
    old = forecasts.get(key)
    if key == 'all' and sorted(str(m).lower() for m in (b.get('tanks') or ())) != active_tanks():
        raise ValueError('made for other tanks')  # (worked out before a tank was switched on or off: its totals are those
        # tanks', though it would be stamped with today's - Codex, v1.3.223)
    if old and t0 < old['t0']:  # (from older readings than the one held - a phone whose history hadn't caught up, a post
        raise ValueError('older than the forecast held')  # held up - never replaces it: Codex, v1.3.222)
    forecasts[key] = {'t0': t0, 'cur': cur, 'cum': cum, 'at': int(now)}
    if old and isinstance(old.get('cum'), array.array) and not any(f['cum'] is old['cum'] for f in forecasts.values()):
        _fc_spare[0] = old['cum']  # (the one it replaced: the next forecast is read into it)
    if key == 'all':  # (which tanks it covers: switch one off or delete it, and it no longer applies)
        forecasts[key]['tanks'] = active_tanks()
    fc_dirty[0] = True  # (until written: a save that fails leaves it for save_pending, Codex)
    if new or mono_s() - fc_saved[0] > 3600:
        fc_save()
        fc_saved[0] = mono_s()
        fc_dirty[0] = False


def fc_save():
    """fc.json as json.dump wrote it, the running totals written out of their float array 50 at a time."""
    with open(FC_FILE + '.tmp', 'w') as f:
        f.write('{')
        for n, k in enumerate(forecasts):
            v = forecasts[k]
            f.write((',' if n else '') + json.dumps(k) + ':{')
            for kk in v:
                if kk != 'cum':
                    f.write(json.dumps(kk) + ':' + json.dumps(v[kk]) + ',')
            f.write('"cum":[')
            c = v['cum']
            for i in range(0, len(c), 50):
                f.write((',' if i else '') + ','.join(repr(x) for x in c[i:i + 50]))  # (as json.dump wrote each)
            f.write(']}')
        f.write('}')
    os.rename(FC_FILE + '.tmp', FC_FILE)


def order_by(f, litres, at, reserve):
    # epoch of the day the oil reaches `reserve`, stepping like the dashboard from `litres` read at `at`; None
    # without a reading, or not within the 400 days the forecast covers
    if litres is None or at is None:
        return None
    cum, t0 = f['cum'], f['t0']
    if litres <= reserve:
        return int(at)
    j0 = max(0, int((at - t0) // 86400))  # (whole days since the dashboard's reading)
    if j0 >= len(cum):
        return None
    base = cum[j0 - 1] if j0 else 0.0
    for j in range(j0, len(cum)):
        if litres - (cum[j] - base) <= reserve:
            return int(at) + (j - j0 + 1) * 86400
    return None


REFILL_L = 15.0  # (as common.js: a rise bigger than this is a delivery)


_lvl = {}  # mac -> (what it was worked out from, result): read again only after a new reading or a settings save


def level_now(mac, t):
    # the start level the dashboard would use: median of the last 3 saved readings, none from before a delivery
    # (with fewer than 3 since one, the newest); and the newest reading's time
    key = (saved_last(mac), cfg_gen[0])
    c = _lvl.get(mac)
    if c is None or c[0] != key:
        c = _lvl[mac] = (key, _level_now(mac, t))
    return c[1]


def _level_now(mac, t):
    ls = [(ts, reading(t, mm)[0]) for ts, mm in hist_tail(mac, 4)]
    ls = [x for x in ls if x[1] is not None]
    if not ls:
        return None, None
    for i in range(len(ls) - 1, 0, -1):
        b = ls[i - 1][1]
        if ls[i][1] - b > REFILL_L and (ls[i][1] - b > 30 or (len(ls) - i >= 3 and all(x[1] - b > REFILL_L for x in ls[i:]))):
            ls = ls[i:]  # (under 30 L, a jerry can say: only once 2 more readings confirm it, as common.js)
            break
    v = [x[1] for x in ls]
    return (v[-1] if len(v) < 3 else sorted(v[-3:])[1]), ls[-1][0]


def active_tanks():
    return sorted(m for m, t2 in cfg['tanks'].items() if mode_of(t2) != 'off')


def order_by_iso(mac, t, v=None):
    # the order date for a tank's Home Assistant sensor: the newest of its own forecast and (a tank in use) the
    # all-tanks one; none for an off tank
    if mode_of(t) == 'off':
        return None
    own, al = forecasts.get(mac), forecasts.get('all') if mode_of(t) == 'use' else None
    if al and al.get('tanks') != active_tanks():
        al = None  # (made for another set of tanks: the dashboard sends a new one next time it's open)
    f, key = (al, 'all') if al and (not own or al['at'] > own['at']) else (own, mac)
    if not f:
        return None
    macs = [mac] if key == mac else [m for m, t2 in cfg['tanks'].items() if mode_of(t2) != 'off']
    lit, last = 0.0, 0
    for m in macs:
        c, ts = level_now(m, cfg['tanks'][m])
        if c is None:
            return None
        lit, last = lit + c, max(last, ts)
    if last <= f['t0']:  # nothing newer than the reading the dashboard used: its own start level, exactly
        lit, last = f['cur'], f['t0']
    reserve = reserve_of(t) if key == mac else max(reserve_of(cfg['tanks'][m]) for m in macs)
    m = _ob.get(mac)  # (the same forecast, level, reading and reserve as last time: the same answer. Every state asks,
    if m is not None and m[0] is f and m[1] == lit and m[2] == last and m[3] == reserve:  # and stepping through the
        return m[4]  # forecast's days made 1.4 KB a tank each time, measured on the Pico)
    e = order_by(f, lit, last, reserve)
    if e is not None:
        y, mo, d, h, mi, s = time.gmtime(e)[:6]
        e = '%04d-%02d-%02dT%02d:%02d:%02d+00:00' % (y, mo, d, h, mi, s)
    if len(_ob) >= 8 and mac not in _ob:
        _ob.clear()
    _ob[mac] = (f, lit, last, reserve, e)
    return e


_ob = {}  # mac -> (forecast, litres, reading's time, reserve, order_by_iso's answer for them)


_tm = {}  # mac -> ((level, settings saved count), results): /api/state and MQTT (every 10 s) ask far more often


def tank_maths(mac, t, lvl):
    # litres, %, all the oil, the standard model's figures and the unusable part for this level: they only change
    # with the level or the settings (every settings change goes through save_cfg, which counts cfg_gen)
    key = (lvl, cfg_gen[0])
    c = _tm.get(mac)
    if c is not None and c[0] == key:
        return c[1]
    lit, pct = reading(t, lvl) if lvl is not None else (None, None)
    std = tot = tot_std = None  # Magnus-style standard model, for comparison; and all the oil (floor up)
    try:
        if lvl is not None:
            tot = total(t, lvl)
            if t.get('window_model') == 'measured':
                std = reading(dict(t, window_model='standard'), lvl)[0]
                tot_std = total(dict(t, window_model='standard'), lvl)
    except Exception:  # odd stored values must never break /api/state
        pass
    r = (lit, pct, tot, std, tot_std, unusable(t))
    _tm[mac] = (key, r)
    return r


def tank_view(mac, t, now):
    d = hawki.get(mac) or {}
    lvl = d.get('level')
    if lvl in (None, 16383):  # nothing heard yet since a restart, or only a misread: the last saved reading,
        s = saved_last(mac)   # with its own time (so it's never passed off as fresh, and alerts don't use it)
        if s and 1700000000 < now and s[0] <= now + 60:  # (not one dated ahead of a clock that was put back)
            d = dict(d, good_at=s[0], bad_level=d.get('bad_level')) if 'bad_level' in d else dict(d, good_at=s[0], saved=True)
            lvl = s[1]
    lit, pct, tot, std, tot_std, un = tank_maths(mac, t, lvl)
    r1 = lambda v: None if v is None else round(v, 1)
    try:
        ob = order_by_iso(mac, t)
    except Exception:  # (never let it break /api/state)
        ob = None
    return {'mac': mac, 'name': t.get('name', mac), 'level': lvl, 'litres': lit, 'percent': pct, 'order_by': ob,
            # misread: the rejected reading (-1: no level at all), or None
            'misread': (-1 if d['bad_level'] is None else d['bad_level']) if 'bad_level' in d else None, 'good_at': d.get('good_at'), 'saved': bool(d.get('saved')), 'litres_standard': std, 'total': r1(tot), 'total_standard': r1(tot_std), 'unusable': list(un) if un else un, 'listen': listener.info(mac),
            'battery': batt_of(d), 'starting': starting(d) or poke.stuck(d), 'poked': poke_info.get(mac), 'clock_set': clock_info.get(mac), 'rssi': d.get('rssi'),
            'moff': moff_view(mac), 'moff_err': (moff_info.get(mac) or {}).get('err'), 'moff_busy': mac in moff_want,
            'age': (now - d['good_at'] if d.get('good_at') else None) if 'bad_level' in d or d.get('saved') else (now - d['rx']) if d.get('rx') else None,  # after a misread: the shown level's own age
            'cfg': cfg_view(t)}


_equiv = {}


def cfg_view(t):
    c = {k: t.get(k) for k in CFG_KEYS}
    if c.get('tank_l') is None:  # older settings: suggest the equivalent whole-tank capacity to the form
        try:
            key = repr(sorted(t.items()))  # (worked out once per setting, not on every /api/state)
            if key not in _equiv:
                if len(_equiv) > 8:
                    _equiv.clear()
                v = tank_equiv(t)
                _equiv[key] = None if v is None else round(v, 1)
            c['tank_l_equiv'] = _equiv[key]
        except Exception:  # never let a suggestion break /api/state
            pass  # a separate key, so a backup never converts settings by itself
    return c


def unusable(t):
    """Oil below the top of the outlet, which the boiler can't draw: [litres, 'set'|'estimate'] or None."""
    try:  # the whole-tank model knows it (and takes precedence over an old hand-entered figure)
        if t.get('tank_l') is not None:
            return [round(below(t)), 'estimate']
    except Exception:
        pass
    if t.get('unusable_l') is not None:
        return [t['unusable_l'], 'set']
    try:  # a cuboid with a measured outlet height: footprint x outlet height
        if t.get('shape') == 'cuboid' and t.get('outlet_cm'):
            return [round(float(t['length_cm']) * float(t['width_cm']) * float(t['outlet_cm']) / 1000), 'estimate']
    except Exception:  # odd stored values must never break /api/state
        pass
    return None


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


UPD_CACHE_S = 600
upd_cache = [None, None]  # the last check's answer (good or not) and mono_s() when


def update_check(fresh):
    # Checking means a blocking HTTPS fetch (seconds, ~40 KB): answered from the last 10 minutes unless the signed-in
    # owner asks (fresh), and even then not more than every 10 s; a failure is remembered too
    age = None if upd_cache[1] is None else mono_s() - upd_cache[1]
    if age is not None and (age < 10 or not fresh and age < UPD_CACHE_S):
        return dict(upd_cache[0], age=age)  # (the page says how long ago it was checked)
    try:
        import updater
        res = with_room(updater.check, VERSION)
        manifest[0] = res.pop('manifest')
    except Exception as ex:
        manifest[0] = None
        res = {'current': VERSION, 'error': str(ex) or repr(ex)}
    updater_done()
    gc.collect()
    upd_cache[0], upd_cache[1] = res, mono_s()
    return dict(res, age=0)


def manifest_fresh():
    # Install uses the release the last check found, if that check is under 10 minutes old; else it checks again
    return manifest[0] is not None and upd_cache[1] is not None and mono_s() - upd_cache[1] < UPD_CACHE_S


def may_setup(auth, peer):
    # slow or revealing requests: signed in, or setting up (no PIN yet, or over the setup network)
    return authed(auth) or not cfg.get('pin') or on_ap(peer)


boot_why = (take_note('boot.why') or {}).get('why')  # 'memory': this start was the Pico freeing up memory
wifi_rst_prev[0] = take_note('wifi.rst')


_upd = [None, None, None]  # update_info's two looks at the flash (15 ms, measured), kept UPD_KEEP_S: when, last, pending
UPD_KEEP_S = 5


def update_info(fresh=False):
    # fresh: looked up now (a decision rests on it); the pages' copy may be UPD_KEEP_S old (asked every 10 s by each)
    now = mono_s()
    if fresh or _upd[0] is None or not 0 <= now - _upd[0] < UPD_KEEP_S:
        try:
            with open('upd.last') as f:
                last = json.load(f)
        except (OSError, ValueError):
            last = None
        try:
            os.stat('upd.pending')
            pending = True
        except OSError:
            pending = False
        _upd[0], _upd[1], _upd[2] = now, last, pending
    return {'version': VERSION, 'last': _upd[1], 'pending': _upd[2], 'why': boot_why, 'boot': BOOT}


class _Req:  # a request handed straight to handle(), no network (the update self-check)
    def __init__(self, data, times=1):
        self.d, self.one, self.left = data, data, times - 1

    async def read(self, n):
        if not self.d and self.left > 0:  # (the next request only once the one before is read: a kept connection)
            self.d, self.left = self.one, self.left - 1
        b, self.d = self.d[:n], self.d[n:]
        return b


class _Resp:  # ...and its answer: the headers kept, the rest only counted
    def __init__(self):
        self.head, self.n = b'', 0

    def get_extra_info(self, k):
        return ('127.0.0.1', 0)

    def write(self, b):
        self.n += len(b)
        if len(self.head) < 400:
            self.head += bytes(b[:400])

    def complete(self):
        # a 200 whose body is all there (Content-Length): a page cut off part-way doesn't count
        i = self.head.find(b'\r\n\r\n')
        if not self.head.startswith(b'HTTP/1.0 200') or i < 0:
            return False
        for ln in self.head[:i].split(b'\r\n'):
            if ln.lower().startswith(b'content-length:'):
                return self.n - i - 4 == int(ln.split(b':')[1].decode().strip()) > 100
        return False

    async def drain(self):
        pass

    def close(self):
        pass

    async def wait_closed(self):
        pass


class _Resp2(_Resp):  # the self-check's kept connection: each answer's first line
    kept = True

    def __init__(self):
        _Resp.__init__(self)
        self.lines = []

    def write(self, b):
        if bytes(b[:7]) == b'HTTP/1.':
            self.lines.append(bytes(b[:12]))
        _Resp.write(self, b)


async def web_ok(secs=30):
    # Does the web side of this version work? The state API and the main page, through the real handle()
    # (the Pico can't connect to itself over the network: tested on the Pico 2 W, both its own address and
    # 127.0.0.1 fail). Measured there: both answer 200 in under 0.2 s.
    for path in ('/api/state', '/'):
        w = _Resp()
        await asyncio.wait_for(handle(_Req(('GET %s HTTP/1.0\r\n\r\n' % path).encode()), w), max(1, secs))
        if not w.complete():
            return False
    # ...and two requests down one kept connection, as browsers send them since v1.3.102: both answered (a version
    # whose kept connections fail would answer nobody, and could never be updated from its page)
    w = _Resp2()
    await asyncio.wait_for(handle(_Req(b'GET /api/state HTTP/1.1\r\n\r\n', 2), w), max(1, secs))
    return w.lines == [b'HTTP/1.1 200', b'HTTP/1.1 200']


def _commit():
    import updater
    return updater.commit()


async def update_guard():
    # Confirm a fresh update once it has run for 2 minutes with Wi-Fi up (or no Wi-Fi set up yet) AND its web
    # pages work: a version that imports and joins the Wi-Fi but whose page is broken could never be updated again
    # from that page. Otherwise, after 10 minutes, put the old version back.
    if not update_info(True)['pending']:
        drop_pages()
        try:  # a power cut during a download leaves its .new files (only load the updater if there are any)
            if any(n.endswith('.new') or n == 'upd.tmp' for n in os.listdir()):
                import updater
                updater.tidy()
        except Exception as ex:
            print('tidy err', ex)
        updater_done()
        return
    why, t0 = 'no Wi-Fi after the update', mono_s()  # (updater.py loaded only to confirm, not held through the 10
    # minutes: a check meanwhile would let go of the copy in cache and load a second one, Codex)
    while mono_s() - t0 < 600:  # (10 minutes by the clock: slow checks can't stretch it)
        await asyncio.sleep(10)
        if mono_s() - t0 >= 120 and (wlan.isconnected() or not cfg.get('ssid')):
            try:
                good = await web_ok(min(30, 600 - (mono_s() - t0)))
            except Exception as ex:
                print('web check err', repr(ex))
                good = False
            if good:
                try:
                    r = with_room(_commit)
                    print('update confirmed', r)
                except Exception as ex:  # (loaded now, not at the start: short of memory even after making room,
                    print('commit err', repr(ex))  # it is tried again in 10 s, never left unconfirmed for good)
                    updater_done()
                    gc.collect()
                    continue
                updater_done()
                if isinstance(r, dict) and r.get('undo'):  # (the install isn't whole: a rollback was cut off part-way)
                    why = r['undo']
                    break
                if update_info(True)['pending']:  # (not confirmed - upd.pending couldn't be removed: tried again in 10 s,
                    why = 'the update could not be confirmed (its journal could not be removed)'  # never left pending for
                    continue                                                                       # good, Codex)
                drop_pages()
                _ff[0] = None  # (the free flash counted again: the old version's backups just went, 168 KB for v1.3.154)
                return
            why = 'the web page of the new version is not working'
    import rollback
    if why.startswith('no Wi-Fi'):
        why += wifi_said()  # (what the last try saw: this has happened to a version with nothing wrong with it)
    if rollback.undo(why):  # (not finished: the journal stays and the next boot tries again;
        restart()     # restarting now would only loop)


manifest = [None]


def updater_done():
    """updater.py let go once a check, an install that failed or an update's confirmation is over: loaded only for
    those (8.5 KB of the heap held for good otherwise, measured on the Pico 2026-12-07: imported by the first check
    or the guard after every update, and kept). The next use loads it again; the manifest a check found is kept on
    its own (manifest[0])."""
    sys.modules.pop('updater', None)


_nk = {}  # name -> its key: worked out once a name (a tuple a character, 1.8 KB and 8 ms for two tanks at every state)


def name_key(name):
    """Natural sort: 'Tank 2' before 'Tank 10', case ignored."""
    out = _nk.get(name) if type(name) is str else None
    if out is None:
        out = _name_key(name)
        if type(name) is str:
            if len(_nk) >= 16:
                _nk.clear()
            _nk[name] = out
    return out


def _name_key(name):
    out, num = [], ''
    for c in str(name).lower() + ' ':
        if c.isdigit():
            num += c
            continue
        if num:
            out.append((0, int(num), ''))
            num = ''
        out.append((1, 0, c))
    return out


CACHE_V = 'private, max-age=604800, immutable'  # a data answer asked for with its stamp (&v=): kept by the browser


STAMP_S = 60
_stamps = [0, None]  # mono_s() they were worked out, and the stamps


def fstamp(name):
    # a file's stamp: changes whenever the file does (its size and modified time), '0' if it isn't there
    try:
        st = os.stat(name)
        return '%x' % ((st[6] * 1000003 + st[8]) & 0xffffffff)
    except OSError:
        return '0'


def data_stamps():
    """A stamp for each data answer the pages fetch (v1.3.106), sent with every state: the page adds it to the request
    (&v=...) and the browser keeps the answer until the stamp changes, so going back to a page pulls nothing again that
    hasn't changed (most changes hourly or daily); a changed file is a new address, never a stale copy."""
    if _stamps[1] is not None and 0 <= mono_s() - _stamps[0] < STAMP_S:
        return _stamps[1]  # (worked out at most every STAMP_S: 15 file stats take ~100 ms on the Pico, measured, and a
        # state is asked for every few seconds; a change made from a page clears it at once: serve1)
    h, c = {}, {}
    for m, t in cfg['tanks'].items():
        h[m] = fstamp(hist_name(m))
        c[m] = '%x' % (binascii.crc32(json.dumps(t).encode()) & 0xffffffff)  # (its curve: from the tank's own settings)
    _stamps[0] = mono_s()
    _stamps[1] = {'h': h, 'c': c, 'w': fstamp(weather.FILE), 'w1': fstamp(weather.FFILE), 'ww': fstamp(weather.WFILE), 'wfw': fstamp(weather.FWFILE),
            'b': fstamp(boiler.FILE), 'bh': fstamp(boiler.HFILE), 'th': fstamp(tado.HFILE), 'tr': fstamp(tado.RFILE), 'to': fstamp(tado.OFILE),
            'tk': fstamp(tado.KFILE), 'ts': fstamp(tado.SCHED), 'tq': '%x.%x' % (BOOT, tado.QGEN[0]), 'p': fstamp(price.FILE), 'ph': fstamp(price.HFILE),
            'd': fstamp('deliv.json'), 'tn': fstamp(tado.SFILE)}  # (v1.3.152: deliveries and room names kept too; the
    # names live in tado's state file, which changes more often than they do: a fresh copy then, never a stale one)
    return _stamps[1]


async def stamp_task():
    # v1.3.156: the stamps worked out ahead, every STAMP_S - 10 s: working them out takes ~210 ms on the Pico (22 file
    # stats, measured), which the first state after a minute without one paid: a page opened after a while away waited
    # for it (a state in 300 ms instead of 60). They are never older than STAMP_S, as before. Only with no connection
    # open: the 210 ms would hold up a page being sent (Codex); if one stays open, a state works them out as before
    while True:
        await asyncio.sleep(STAMP_S - 10)
        for _ in range(8):
            if not conns[0]:
                _stamps[1] = None
                data_stamps()
                break
            await asyncio.sleep(1)


_mac = []  # this Pico's own address as text, worked out once (1.4 KB and 7 ms each time, measured, at every state)


def mac_text():
    if _mac:
        return _mac[0]
    m = wlan.config('mac')
    s = ':'.join('%02x' % c for c in m)
    if any(m):  # (all zeros: asked before the radio had it: not kept)
        _mac.append(s)
    return s


def state(peer=''):
    now = time.time()
    tanks = sorted((tank_view(m, t, now) for m, t in cfg['tanks'].items()), key=lambda v: name_key(v['name']))
    found = []
    for m, d in hawki.items():
        if m in cfg['tanks'] or now - d['rx'] > 900:
            continue
        found.append({'mac': m, 'name': d.get('name', ''), 'rssi': d.get('rssi'),
                      'age': now - d['rx'], 'level': d.get('level')})
    found.sort(key=lambda f: -(f['rssi'] or -999))
    return {'tanks': tanks, 'found': found, 'switch': switch_hint(now), 'freeze': freeze_last[0], 'freezes': freeze_count[0], 'start_odd': start_odd or None,
            'ssid': cfg.get('ssid') if wlan.isconnected() else None,
            'ip': wlan.ifconfig()[0] if wlan.isconnected() else None,
            'wifi_rssi': wlan.status('rssi') if wlan.isconnected() else None,
            'ap': AP_NAME if ap.active() else None, 'update': update_info(),
            'pin_set': bool(cfg.get('pin')), 'maint': bool(cfg.get('maint')), 'mem': mem_view(),
            'primary': cfg.get('primary') if cfg.get('primary') in cfg['tanks'] or cfg.get('primary') == 'all' and len(tanks) > 1
                       else (tanks[0]['mac'] if tanks else None),
            'hostname': HOSTNAME, 'net': net_view(), 'scan': scan_mode[0], 'notify': notify_view(), 'wx': wx_view(), 'price': price_view(), 'year_l': cfg.get('year_l'), 'mqtt': mqtt_view(), 'boiler': boiler_view(), 'tado': tado_view(), 'share': share_view(), 'mac': mac_text(),
            'via_ap': on_ap(peer), 'wifi_saved': cfg.get('ssid') or None, 'join': join_view(), 'st': data_stamps()}


def num(v, lo, hi):
    v = float(v)
    if not (lo <= v <= hi):
        raise ValueError('out of range')
    return v


MODES = ('use', 'standby', 'off')


def set_tank(b, restore=False):
    # (tankset.py, v1.3.190: a tank's settings saved, and a backup's restored, are rare: the code is loaded for them
    # and let go after, not held on the heap for good)
    try:
        return _tankset().set_tank(b, restore)
    finally:
        sys.modules.pop('tankset', None)


# ---------- deliveries (supplier + price per fill) ----------

def load_deliv():
    return load_json('deliv.json', 'deliv.bad')  # (a read error raises: the caller's save must not go ahead)


def save_deliv(d):
    with open('deliv.tmp', 'w') as f:
        json.dump(d, f)
    os.rename('deliv.tmp', 'deliv.json')


def opt(b, k, lo, hi):
    v = b.get(k)
    return None if v in (None, '') else num(v, lo, hi)


def clean_delivery(b):
    t = int(b['t'])  # keep it an int: the Pico's floats are single precision (would round to 128 s)
    if not 1500000000 <= t <= (time.time() + 2 * 86400 if time.time() > 1700000000 else 4000000000):
        raise ValueError('bad date')
    return {'t': t, 'litres': opt(b, 'litres', 0, 100000), 'total': opt(b, 'total', 0, 1000000),
            'ppl': opt(b, 'ppl', 0, 100000), 'supplier': str(b.get('supplier') or '').strip()[:40],
            'note': str(b.get('note') or '').strip()[:80]}


def set_delivery(b):
    mac = str(b.get('mac', '')).lower()
    if mac not in cfg['tanks']:
        raise ValueError('unknown tank')
    d = load_deliv()
    old = b.get('old_t')
    old = int(old) if old not in (None, '') else None
    lst = [x for x in d.get(mac, []) if x['t'] != old]
    if not b.get('delete'):
        rec = clean_delivery(b)
        lst = [x for x in lst if x['t'] != rec['t']] + [rec]
    lst.sort(key=lambda x: x['t'])
    d[mac] = lst[-200:]
    save_deliv(d)


STAGE = 'deliv.stage'  # a backup's deliveries, sent in batches, held here until the import's final request


def restore(b):
    try:  # (the loading inside: a failed bind lets it go too)
        return _tankset().restore(b)
    finally:
        sys.modules.pop('tankset', None)


def _tankset():
    # the names it needs from here bound in: the very same objects, at each use (so never a stale one)
    import tankset
    tankset.bind(globals())
    return tankset


def merge_hist(name, tmp, replace=False):
    # both files are sorted by time: two-pointer merge, low memory; existing records win on ties, unless replace
    # (Earlier readings: the same time typed again corrects a reading typed in before)
    def nxt(f):
        if f is None:
            return None
        r = f.read(6)
        return struct.unpack('<IH', r) if len(r) == 6 else None
    try:
        a = open(name, 'rb')
    except OSError:
        a = None
    n, last, prev_b = 0, -1, 0
    hi = time.time() + 2 * 86400 if time.time() > 1700000000 else 4000000000
    try:
        with open(tmp, 'rb') as b, open(name + '.new', 'wb') as o:
            ra, rb = nxt(a), nxt(b)
            while ra or rb:
                if replace and ra is not None and rb is not None and ra[0] == rb[0]:
                    ra = nxt(a)  # the upload's reading takes this one's place
                    continue
                if rb is None or (ra is not None and ra[0] <= rb[0]):
                    r, ra = ra, nxt(a)
                else:
                    r, rb = rb, nxt(b)
                    if not (1500000000 <= r[0] <= hi and r[0] >= prev_b):  # (the upload: sorted, sane times)
                        raise ValueError('the uploaded history is out of order or has a bad time')
                    prev_b = r[0]
                if r[0] != last and r[1] not in (16383, 0xffff):  # skip 'unknown level' readings
                    o.write(struct.pack('<IH', r[0], r[1]))
                    last, n = r[0], n + 1
    except Exception:
        try:
            os.remove(name + '.new')
        except OSError:
            pass
        raise
    finally:
        if a:
            a.close()
    os.rename(name + '.new', name)
    os.remove(tmp)
    return n


def hawki_json():
    now = time.time()
    tanks = {m: tank_view(m, t, now) for m, t in cfg['tanks'].items()}
    return json.dumps({'now': now, 'sensors': hawki, 'tanks': tanks})


# ---------- http ----------

def parse_q(path):
    q = {}
    if '?' in path:
        path, qs = path.split('?', 1)
        for kv in qs.split('&'):
            if '=' in kv:
                k, v = kv.split('=', 1)
                q[k] = v
    return path, q


async def drained(w):
    """await w.drain(), given 20 s (a client that stops reading can't hold a slot for ever). When the connection took
    everything as it was written (MicroPython's Stream.write sends at once if it can: nothing left in out_buf, the
    usual case for an answer of a few KB) there is nothing to wait for, so no timeout either: a wait_for makes a task
    (600 bytes and 1.3 ms, measured on the Pico) for nothing. The others still get their turn."""
    if getattr(w, 'out_buf', True):
        await asyncio.wait_for(w.drain(), 20)
    else:
        await asyncio.sleep_ms(0)


_sb = [None, None]  # send_state's kept memory: where the JSON is written, and a piece of it on its way out


def state_buf():
    """send_state's memory, taken once, at the start while memory is whole: 6 KB for the JSON (it grows by itself
    if a state is ever longer) and 1 KB for the piece being sent."""
    if _sb[0] is None:
        try:
            import io
            b = io.BytesIO(6144)
            _sb[1] = bytearray(1024)
            _sb[0] = b
        except Exception:
            _sb[0] = _sb[1] = None


async def send_state(w, obj):
    """send(w, 200, json.dumps(obj)) without the text: written into memory kept for it, sent from there. A state
    is asked for every few seconds by every open page, and its 4.8 KB of text was over a third of what an answer left
    to collect (12.4 KB an answer, measured on the Pico: three collections for every two answers, ~45 ms each)."""
    b, ch = _sb
    if b is None or ch is None:
        return await send(w, 200, json.dumps(obj))
    b.seek(0)
    json.dump(obj, b)
    n = b.tell()
    b.seek(0)
    hv, hc = _conn(w)
    w.write(('%s 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\nCache-Control: no-store\r\n%s\r\n' % (hv, n, hc)).encode())
    mv = memoryview(ch)
    while n > 0:  # (nothing awaited from the dump to the last piece: no other answer can be written over this one;
        k = b.readinto(ch)  # each piece is taken by the connection, or copied by it, before the next is read)
        if k > n:
            k = n  # (what lies past the end is an older, longer answer's)
        if not k:
            break
        w.write(mv[:k])
        n -= k
    await drained(w)  # a client that stops reading can't hold a slot forever


state_buf()


async def send(w, code, body, ctype='application/json', cache='no-store'):
    b = body.encode() if isinstance(body, str) else body
    hv, hc = _conn(w)
    w.write(('%s %d OK\r\nContent-Type: %s\r\nContent-Length: %d\r\nCache-Control: %s\r\n%s\r\n'
             % (hv, code, ctype, len(b), cache, hc)).encode())
    w.write(b)
    await drained(w)  # a client that stops reading can't hold a slot forever


SEND_CHUNK = 4096  # bytes of a file handed to the connection at a time. Each goes through wait_for (a browser that
# stops reading can't hold a connection for ever), which costs ~20 ms a time on the Pico: at 1024 that capped every
# file at ~50 KB/s where the link does ~150 (measured, v1.3.104: a server with no wait_for sent the same file 3x faster,
# whatever its chunk size)


async def send_stream(w, parts, chunked=False):
    """Parts written as they come, handed to the connection SEND_CHUNK or so at a time (each hand-over costs ~20 ms:
    a day at a time was 33 of them for a month of rooms). chunked: each part framed with its length and a last empty
    one (HTTP/1.1 Transfer-Encoding: chunked, said in the caller's headers), so an answer cut off part-way is known
    to be cut off (a browser then keeps none of it; without a length it would take what came as the whole)."""
    n = 0
    for part in parts:
        if chunked:
            if not part:
                continue  # (an empty part would read as the end)
            w.write(('%x\r\n' % len(part)).encode())
        w.write(part)
        if chunked:
            w.write(b'\r\n')
        n += len(part)
        if n >= SEND_CHUNK:
            n = 0
            await drained(w)
    if chunked:
        w.write(b'0\r\n\r\n')
    await drained(w)  # (the last of it, or just the headers the caller wrote if there was nothing)


def _rd(f, left):
    # the next piece of a file being sent: SEND_CHUNK, or 1 KB at a time if the heap has no room in one piece for that
    try:
        return f.read(min(SEND_CHUNK, left))
    except MemoryError:
        gc.collect()
        return f.read(min(1024, left))


async def send_parts(w, name, segs, ctype, cache='no-store'):
    """Parts of a file as one answer: segs [(offset, length)] (tado.room_segs), exactly their total."""
    total = 0
    for _, n in segs:
        total += n
    hv, hc = _conn(w)
    w.write(('%s 200 OK\r\nContent-Type: %s\r\nContent-Length: %d\r\nCache-Control: %s\r\n%s\r\n' % (hv, ctype, total, cache, hc)).encode())
    try:
        with open(name, 'rb') as f:
            for off, left in segs:
                f.seek(off)
                while left > 0:
                    chunk = _rd(f, left)
                    if not chunk:
                        w.ka = False  # (the file changed under it: short of the length said, so closed)
                        return
                    left -= len(chunk)
                    w.write(chunk)
                    await drained(w)
    except Exception:
        w.ka = False
        raise


async def send_file(w, name, ctype, cache='no-store', etag=None, more=''):
    size = os.stat(name)[6]
    hv, hc = _conn(w)
    w.write(('%s 200 OK\r\nContent-Type: %s\r\nContent-Length: %d\r\nCache-Control: %s\r\n%s%s%s\r\n'
             % (hv, ctype, size, cache, 'ETag: %s\r\n' % etag if etag else '', more, hc)).encode())
    left = size  # (exactly the length said, whatever the file does meanwhile: a history file gains readings as it is
    try:         # sent, and on a kept connection anything past the length would be read as the next answer's start)
        with open(name, 'rb') as f:
            while left > 0:
                chunk = _rd(f, left)
                if not chunk:
                    break
                left -= len(chunk)
                w.write(chunk)
                await drained(w)
    except Exception:
        w.ka = False  # (cut off after its headers: whatever is sent next, this connection is never kept)
        raise
    if left:
        w.ka = False  # (the file shrank meanwhile: short of the length said, so closed)


def takes_gzip(v):
    # an Accept-Encoding value (lower case, bytes): gzip named and not refused (gzip;q=0)
    for tok in v.split(b','):
        p = tok.split(b';')
        if p[0].strip() in (b'gzip', b'x-gzip'):
            for q in p[1:]:
                q = q.strip()
                if q.startswith(b'q='):
                    try:
                        return float(q[2:]) > 0
                    except ValueError:
                        return False
            return True
    return False


def gz_of(name):
    """The ready-compressed copy of a page (X.gz.html beside X.html, made by tools/release.py: the Pico can't compress),
    if there is one that is gzip. Since v1.3.153 releases ship only these copies, and the copy is what every browser
    gets: a plain page left beside it is an older release's (a rollback's to use) and goes once no update is waiting
    (drop_pages). A page put on by hand loses its copy (PUT /file), so it is sent as it is."""
    g = name[:-5] + '.gz.html'
    try:
        n = os.stat(g)[6]
        if n < 18:
            return None
        with open(g, 'rb') as f:
            return g if f.read(2) == b'\x1f\x8b' else None
    except OSError:
        return None


PAGES = ('ui.html', 'hist.html', 'common.js.html')


def drop_pages():
    """v1.3.153: a page with its compressed copy is kept only as that copy: 393 KB of flash back. An update needs room
    for each changed file twice, and v1.3.152 (the dashboard, its script and core changed) was refused with 655 KB
    free. Only with no update waiting to be confirmed: a rollback may put back a version that needs the pages."""
    for n in PAGES:
        try:
            if gz_of(n) and os.stat(n):
                os.remove(n)
        except OSError:
            pass


async def send_page(w, name, ctype, inm='', gz=False):
    # the pages and common.js only change with an update: the browser keeps its copy and asks each time
    # (no-cache + ETag), and gets a tiny 304 instead of up to 87 KB over weak Wi-Fi when nothing changed.
    # The ready-compressed copy goes (v1.3.101: the dashboard and its script 233 KB -> 82 KB, measured on the Pico:
    # 3.6 s of a first load's 7 down to about 1.3); since v1.3.153 to everyone (gz: whether the request said it takes
    # gzip: every browser does), as the plain pages aren't kept
    g = gz_of(name)
    st = os.stat(g or name)  # (version, size and modified time: a file put on by maintenance, or swapped in by an update
    tag = '"%s-%d-%d%s"' % (VERSION, st[6], st[8], 'z' if g else '')  # before the restart, gets a new tag; littlefs keeps mtimes, checked on the Pico)
    vary = 'Vary: Accept-Encoding\r\n'
    if inm and (tag in inm or inm.strip() == '*'):  # (a W/ weak tag or a list of them match too)
        hv, hc = _conn(w)
        w.write(('%s 304 Not Modified\r\nETag: %s\r\nCache-Control: no-cache\r\n%s%s\r\n' % (hv, tag, vary, hc)).encode())
        await drained(w)
        return
    await send_file(w, g or name, ctype, 'no-cache', tag, vary + ('Content-Encoding: gzip\r\n' if g else ''))


class BadRequest(Exception):
    pass


def jb(body):
    # a request's JSON object, or a 400 (not a dropped connection) when it isn't one
    try:
        b = json.loads(body or '{}')
    except ValueError:
        raise BadRequest('not JSON')
    if not isinstance(b, dict):
        raise BadRequest('not a JSON object')
    return b


conns = [0]
installing = [False]
hist_busy = [False]


KA_IDLE_MS = 3000  # a kept connection waits this long for its next request
KA_MOST = 4        # connections open at once at most for any to be kept (6 are served at all)
KA_REQS = 60       # requests at most down one connection


def _conn(w):  # (called once the answer's length is known, just before its headers go)
    # the response's first line and Connection header: kept open only when handle() said so (w.ka) for this request.
    # Why keep any (v1.3.102, measured on the Pico): MicroPython's lwIP sockets refuse data that arrives before the
    # program has accepted the connection, and lwIP hands it over again only on its 250 ms timer; a browser sends its
    # request straight after connecting, so every NEW connection waited ~220 ms before its request was even seen. A
    # page's 12-16 requests each paid it; down a kept connection only the first does.
    if getattr(w, 'ka', False):
        w.done = True
        return 'HTTP/1.1', 'Connection: keep-alive\r\nKeep-Alive: timeout=2\r\n'
    return 'HTTP/1.0', 'Connection: close\r\n'


async def handle(r, w):
    conns[0] += 1
    me = isinstance(w, _Resp)  # the Pico checking its own pages after an update (web_ok): no side effects
    if not me:
        req_s[0] = mono_s()
    try:
        if conns[0] > 6 and not me:  # don't let a pile of idle connections starve the Pico
            return
        buf = [b'']
        for n in range(KA_REQS):
            w.ka = w.done = False
            w.last = n == KA_REQS - 1  # (the last one down this connection says so: answered with Connection: close)
            w.mut = False
            try:  # (v1.3.120 answered each request with the collect-every-8-KB rule off: quicker, but within minutes the
                # biggest free piece of memory was 12-22 KB, not 62 KB, and the blocks held for TLS were needed: taken out)
                await serve1(r, w, me, buf, n > 0)
            finally:
                if not me:
                    req_s[0] = mono_s()  # (each request down a kept connection, not only its first)
                if w.mut:
                    _stamps[1] = None  # (after the change, however it ended: a state asked for while it ran may have
                    # kept stamps from before it)
            if not (w.ka and w.done) or buf[0]:  # (answered whole by send/send_file/send_page, and asked to stay)
                break
            gc.collect()
    except BadRequest as ex:
        try:
            await send(w, 400, json.dumps('Could not save: %s' % ex))
        except Exception:
            pass
    except Exception as ex:
        print('http err', ex)
    finally:
        conns[0] -= 1
        try:
            w.close()
            await w.wait_closed()
        except Exception:
            pass
        gc.collect()


# ---------- the house's heating: the boiler (boiler.py) and tado (tado.py), in heat.py ----------
import heat
heat.bind(globals())
from heat import boiler_err, boiler_sensors, boiler_task, boiler_view, boost_groups, set_boiler, SchedError, tado_boost, tado_call, tado_sched_read, tado_sched_set, tado_st, tado_task, tado_view  # noqa: E402


radio_busy = [False]  # a monitor connected over Bluetooth (poke_task): /run waits
poke_st = {}    # mac -> how long its monitor has been stuck starting up, and the asks so far (poke.due)
poke_info = {}  # mac -> {'at': when we last asked it to measure (epoch), 'got': its answers, or 'err'}
clock_st = {}   # mac -> how long its monitor's clock has looked unset, and the sets so far (poke.clock_due)
clock_info = {}  # mac -> {'at': when we last set its clock (epoch), 'got': (read before, read after), or 'err'}
moff_info = {}   # mac -> {'at': when its Magnus offset was last read (epoch), 'got': (cm, start, internal), or 'err'}
moff_want = set()  # macs whose offset the page asked to read now
moff_try = {}    # mac -> mono_s() of the last try
moff_seen = {}   # mac -> epoch it was last read (cfg's 'at' is when it last changed)
MOFF_EVERY_S = 86400
MOFF_AGAIN_S = 3600


async def gatt_turn(mac, info, job):
    # one Bluetooth connection to a monitor, scanning paused meanwhile; the outcome in info[mac]
    radio_busy[0] = True  # (a /run experiment waits for it)
    ph_on(1)
    try:
        scan_on[0] = False
        stop_scan()
        await asyncio.sleep_ms(300)
        info[mac] = {'at': int(time.time()), 'got': await job()}
    except Exception as ex:
        info[mac] = {'at': int(time.time()), 'err': str(ex) or repr(ex)}
    finally:  # (whatever happens, cancelled too: the hook off, the scan back on)
        sys.modules.pop('pokeg', None)  # (its Bluetooth sessions, loaded for this one: 4.1 KB of the heap let go, v1.3.172)
        ph_off(1)
        hook[0] = None
        radio_busy[0] = False
        scan_on[0] = True
        start_scan()


async def poke_task():
    # A tank's monitor stuck starting up (just after a battery change, or new): ask it to measure now, as the Magnus
    # app does (poke.py). One a minute at most; scanning paused while connected.
    await asyncio.sleep(120)
    while True:
        await asyncio.sleep(60)
        if hook[0] or not scan_on[0] or installing[0]:
            continue  # (a /run experiment, or an update, has the radio)
        for mac in list(cfg['tanks']):
            d, e = hawki.get(mac), seen.get(mac)
            if not d or not e:
                continue
            # its clock unset (after a battery change: the advert's time 0 or junk): set it, as the Magnus app does
            # when installing. The monitor then measures straight after and every hour from then on.
            cst = clock_st.setdefault(mac, {})
            if poke.clock_due(d, cst, time.time() if ntp_ok[0] else 0, mono_s()):  # (only on the time server's time)
                cst['last'] = mono_s()
                cst['n'] = cst.get('n', 0) + 1
                await gatt_turn(mac, clock_info, lambda: poke.set_clock(ble, e['at'], mac, set_hook, asyncio, time.time))
                print('clock', mac, clock_info[mac])
                break
            st = poke_st.setdefault(mac, {})
            li = listener.info(mac)
            # (since its last new measurement; none since this start: since it was first heard, so one already stuck
            # when the Pico started still counts)
            since = li and (li.get('changed_at') or li.get('heard_from'))
            age = time.time() - since if since and time.time() > 1700000000 else None
            if not poke.due(d, st, mono_s(), age):
                continue
            st['last'] = mono_s()
            st['n'] = st.get('n', 0) + 1
            await gatt_turn(mac, poke_info, lambda: poke.measure(ble, e['at'], mac, set_hook, asyncio))
            print('poke', mac, poke_info[mac])
            break
        else:  # nothing more pressing: a monitor's Magnus offset, once a day, or now when asked (Read it again)
            for mac in list(cfg['tanks']):
                e = seen.get(mac)
                if not e and mac in moff_want:  # (asked for, but not heard since the Pico started: say so)
                    moff_want.discard(mac)
                    moff_info[mac] = {'at': int(time.time()), 'err': 'not heard since the Pico started'}
                if not e or not moff_due(mac, mono_s()):
                    continue
                moff_try[mac] = mono_s()
                await gatt_turn(mac, moff_info, lambda: poke.read_offset(ble, e['at'], mac, set_hook, asyncio))
                moff_want.discard(mac)
                got = moff_info[mac].get('got')
                print('moff', mac, moff_info[mac])
                if got and mac in cfg['tanks']:  # (reach: the furthest real distance it reports, cm from the monitor)
                    moff_set(mac, got[0], int(time.time()) if ntp_ok[0] else None,
                             got[3] - got[2] if len(got) > 4 and got[3] is not None else None, got[4] if len(got) > 4 else None)
                break


def moff_due(mac, mono):
    # asked for (the page's Read it again), never read on this start, or a day since; a failed read again after an hour
    t = moff_try.get(mac)
    if mac in moff_want or t is None:
        return True
    return mono - t >= (MOFF_AGAIN_S if 'err' in (moff_info.get(mac) or {}) else MOFF_EVERY_S)


def moff_view(mac):
    o = (cfg.get('moff') or {}).get(mac)
    return None if o is None else {'cm': o.get('cm'), 'read': moff_seen.get(mac) or o.get('at'), 'reach': o.get('reach'),
                                   'near': o.get('near')}


def moff_set(mac, cm, at, reach=None, near=None):
    # the offset read from the monitor, kept in the settings (written only when it changes: the time it was read is
    # kept in memory between changes, so the flash isn't written daily). With it, how far the monitor's range set by
    # the Magnus app reaches and its nearest distance (cm from the monitor; the page warns when they cut the tank).
    m = cfg.setdefault('moff', {})
    o = m.get(mac) or {}
    if o.get('cm') != cm:
        d = hawki.get(mac)  # the last distance heard carried the old correction: the new one (odd_empty and the rest
        if d and 'bad_level' not in d and MIN_MM <= (d.get('level') or 0) < 16382:  # compare with it next)
            d['level'] += 10 * (cm - (o.get('cm') or 0))
    n = {'cm': cm, 'at': at if o.get('cm') != cm else o.get('at')}
    for k, v in (('reach', reach), ('near', near)):  # (not read this time: the last known kept)
        v = o.get(k) if v is None else v
        if v is not None:
            n[k] = v
    if n != o:
        m[mac] = n
        save_cfg(cfg)
    moff_seen[mac] = at


def set_hook(f):
    hook[0] = f


async def keep(fn, name):
    # A task that stops on an error is started again (otherwise it is gone until a restart: a dead Wi-Fi keeper
    # means no reconnect and no setup network). Waits 10 s, doubling to 10 min while it keeps failing quickly.
    wait = 10
    while True:
        t0 = mono_s()
        try:
            await fn()
            return  # finished on its own (the one-off tasks)
        except Exception as ex:
            try:  # (never the reason a task is gone for good)
                print('task', name, 'stopped:', repr(ex))
            except Exception:
                pass
        wait = 10 if mono_s() - t0 > 600 else min(wait * 2, 600)
        await asyncio.sleep(wait)


# Soft watchdog: the main loop beats every 30 s; if it hasn't for WD_MINUTES (the event loop stuck, or blocked
# far longer than any fetch or update takes), restart. (The hardware watchdog can't wait more than 8 s, and one
# HTTPS fetch blocks longer than that.) The timer callback only compares two small ints.
WD_MINUTES = 10
beat = [0]
wd = [0, 0]  # beat last seen, minutes it hasn't changed
wd_hold = [0]  # long jobs on purpose (an update over weak Wi-Fi, a maintenance script, a big history upload)
# ---------- the background services: weather, oil prices, the online backup, MQTT, in services.py ----------
import services  # noqa: E402
services.bind(globals())
from services import (mqtt_task, mqtt_view, price_task, price_view, set_location, set_mqtt, set_price, set_share,  # noqa: E402
                      share_task, share_view, weather_task, wx_view)
import webreq  # noqa: E402
webreq.bind(globals())  # (one request answered: serve1, in webreq.py)
serve1 = phased(10, True)(webreq.serve1)  # (marked 'web request' while it runs: a freeze then says so)


def wd_check(_t=None):
    if beat[0] != wd[0] or wd_hold[0]:
        wd[0], wd[1] = beat[0], 0
        return
    wd[1] += 1
    if wd[1] >= WD_MINUTES:
        try:  # (the radio chip off first, as every planned restart has it: one left on can hang the next start's
            if not wd_free[0]:  # first Wi-Fi scan - app._radio_off, v1.3.196. A call into it that never comes back:
                radio_off()  # WD_RADIO_S, then the chip's watchdog, on record. Not once the app has stopped:
        except Exception as ex:  # the chip's watchdog is fed for good then, so a hang there would be for good, Codex)
            print('radio off', repr(ex))
        ph_planned(0xFD)
        machine.reset()


# Hardware watchdog (2026-11-27: the whole chip froze, Wi-Fi and Bluetooth too, LED on, for 2 hours: the soft check
# above runs as a scheduled callback, which never comes while the interpreter is stuck inside the radio driver).
# The chip resets itself 8 s after it was last fed. A hard timer (an interrupt: it runs even then) feeds it every
# second, as long as the main loop has beaten within WD_MINUTES (WD_HOLD_S during a long job on purpose: a hold that
# was never let go can't keep a stuck Pico up for ever). If the interrupts are what's stuck, nothing feeds it: reset.
# Once the app has stopped (main.py runs the rescue server after a crash), it is fed for good, as before.
WD_HW_MS = 8000
WD_HOLD_S = 2 * 3600  # (longer than any update can take: each of its files has 2 minutes)
# A call into the radio that does not come back (2026-12-06: frozen in a Wi-Fi scan, 10 minutes off the air before the
# restart; a Bluetooth scan the same on 2026-12-03). The steps in WD_RADIO are single calls into the driver, a few
# seconds at most each (a Wi-Fi scan gives up by itself after 10): with any of them under way for WD_RADIO_S on end
# the feeding stops, whatever the main loop's beat or a long job's hold says (nothing else runs during such a call).
WD_RADIO = (0, 2, 3)  # (PH: starting or stopping the Bluetooth scan, a Wi-Fi scan, the call that begins a Wi-Fi join)
WD_RADIO_S = 60
wd_hw = [None]
wd_left = [None]  # the seconds the start's watchdog (app.py) still had when this one took over: how near a start came
wd_free = [False]
wh = [0, 0]  # beat last seen, seconds it hasn't changed (ints only: no allocation in an interrupt)


def wd_feed(_t):
    w = wd_hw[0]
    if w is None:
        return
    if not wd_free[0]:
        if ph_n[0] or ph_n[2] or ph_n[3]:  # (WD_RADIO, written out: nothing allocated in an interrupt)
            wq[0] += 1
            if wq[0] >= WD_RADIO_S:
                return
        else:
            wq[0] = 0
        if beat[0] != wh[0]:
            wh[0] = beat[0]
            wh[1] = 0
        else:
            wh[1] += 1
        if wh[1] >= (WD_HOLD_S if wd_hold[0] else WD_MINUTES * 60):
            return
    w.feed()


def wd_start():
    try:  # (the feeding first: a watchdog started with nothing to feed it would restart the Pico every 8 s)
        wd_hw.append(machine.Timer(mode=machine.Timer.PERIODIC, period=1000, callback=wd_feed, hard=True))
        wd_hw[0] = machine.WDT(timeout=WD_HW_MS)
        ph_armed[0] = 0x8000
        ph_write()
        try:
            wd_left[0] = FRONT.wd_stop()  # (the start's own feeding, app.py: this one has it from here)
        except Exception:
            pass
    except Exception as ex:  # (an older MicroPython: the soft check alone)
        print('hardware watchdog', repr(ex))


FREEZE_FILE = 'freeze.json'
freeze_last = [None]  # the latest freeze the watchdog restarted from (for the Config page), and how many are kept
freeze_count = [0]


def freezes():
    try:
        with open(FREEZE_FILE) as f:
            v = json.load(f)
        return v if isinstance(v, list) else []
    except (OSError, ValueError):
        return []


def freeze_note(p):
    # the freeze this start came from, kept with the last 9 before it (the Config page shows the latest)
    v = freezes()[-9:] + [p]
    try:
        with open(FREEZE_FILE, 'w') as f:
            json.dump(v, f)
    except OSError as ex:
        print('freeze note', ex)


async def boot_install(w):
    # an install that ran out of memory, tried again first thing after the restart it asked for: the heap is still
    # in one piece, as only the Wi-Fi is running yet. The outcome goes in upd.last for the page (with w['id']).
    v = w.get('v')
    t0 = mono_s()
    installing[0] = True
    try:
        while not (wlan.isconnected() and time.time() >= 1700000000) and mono_s() - t0 < 180:
            await asyncio.sleep(1)  # (Wi-Fi, then the clock from NTP: certificates are checked against the date)
        import updater
        for k in range(updater.STALE_TRIES):  # (an older one: GitHub's copy from before the release, read again - v1.3.194)
            if k:
                await asyncio.sleep(updater.STALE_GAP)
            m = with_room(updater.check, VERSION)['manifest']
            if updater.wanted(m, v):
                break
        else:
            raise OSError(updater.stale_said(m))
        if updater.vtuple(v) <= updater.vtuple(VERSION):
            raise OSError('already up to date')
        updater.tidy()  # (what the failed try left)
        make_room()
        updater.install(m, VERSION)
    except Exception as ex:
        print('boot install', repr(ex))
        installing[0] = False
        why = str(ex) or repr(ex)
        if is_oom(ex):
            why = 'not enough memory even after restarting'
        leave_note('upd.last', {'ok': False, 'from': VERSION, 'to': v, 'id': w.get('id'), 'reason': why[:200], 'stage': 'install'})
        updater_done()
        gc.collect()
        return False
    restart()


async def main():
    load_forecasts()
    try:
        fix_typed_fill()
    except Exception as ex:
        print('fix', repr(ex))
    want = None  # (an update asked for is installed by app.py, the front door, before this module is even loaded)
    tasks = ((recorder, 'recorder'), (scan_scheduler, 'scan'), (alerts, 'alerts'),
                     (weather_task, 'weather'), (price_task, 'price'), (mqtt_task, 'mqtt'), (boiler_task, 'boiler'), (tado_task, 'tado'),
                     (net_trial_guard, 'net trial'), (update_guard, 'update guard'), (bootsel_reset, 'bootsel'), (dns_task, 'setup dns'),
                     (poke_task, 'measure now'), (share_task, 'share'), (stamp_task, 'stamps'))
    wifi_task[0] = asyncio.create_task(keep(wifi_keeper, 'wifi'))
    if want:
        try:
            await boot_install(want)
        except Exception as ex:  # (never without the other tasks)
            installing[0] = False
            print('boot install', repr(ex))
    for fn, name in tasks:
        asyncio.create_task(keep(fn, name))
    await asyncio.start_server(handle, '0.0.0.0', 80)
    wd_timer = machine.Timer(mode=machine.Timer.PERIODIC, period=60000, callback=wd_check)  # noqa: F841 (kept)
    wd_start()
    while True:
        for _ in range(2):
            await asyncio.sleep(30)
            beat[0] = (beat[0] + 1) & 0xffff
            try:
                machine.mem32[WD_SCR + 4] = int(time.time()) & 0x7FFFFFFF  # (the time of this beat: when a freeze began)
            except Exception:
                pass
        gc.collect()
        try:
            wifi_stuck_check()
        except Exception as ex:
            print('wifi stuck check', repr(ex))
        try:
            wifi_round_check()
        except Exception as ex:
            print('wifi round check', repr(ex))


if wd_prev:
    print('restarted by the watchdog', wd_prev)
    freeze_note(wd_prev)
_fz = freezes()
freeze_last[0], freeze_count[0] = (_fz[-1] if _fz else None), len(_fz)
_fz = None
try:
    asyncio.run(main())
finally:
    wd_free[0] = True  # (stopped: main.py's rescue server runs on, the watchdog fed for it)
    ph_planned()  # (and whatever restart follows, from main.py or the rescue server, is no freeze)
