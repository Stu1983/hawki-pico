"""python3 tests/test_orderby.py - Home Assistant's "order by" date is the dashboard's (firmware/app.py + common.js).

The forecast runs in the browser (common.js analyse); the dashboard sends it to the Pico as running totals
(fcBody) and the Pico steps from its own latest reading (order_by). Same reading -> same date as the dashboard's
A.fc.ord, and readings that follow the forecast keep the date where it was. Runs the real page code under node.
"""
import ast, json, os, subprocess, time, types

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
src = open(os.path.join(ROOT, 'firmware', 'core.py')).read() + '\n' + open(os.path.join(ROOT, 'firmware', 'alerting.py')).read()  # (the warnings: alerting.py since v1.3.239)
tree = ast.parse(src)
names = ('forecasts', 'fc_saved', 'fc_dirty', 'FC_FILE', 'num', 'set_forecast', 'fc_save', 'fc_parse', '_fc_spare', '_fc_fill', '_set_forecast', 'FC_DAYS', 'order_by', 'REFILL_L', '_level_now', 'MODES', 'mode_of', 'reserve_of', 'active_tanks', 'order_by_iso', '_ob')
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


M = 'c0:04:56:c4:0c:71'
JS = r"""
const fs=require('fs'),vm=require('vm'),ctx={};vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1],'utf8')+';this.analyse=analyse;this.fcBody=fcBody',ctx);
const DAY=86400,H=3600,now=+process.argv[2],perDay=+process.argv[3],start=+process.argv[4],out=[];
const p=[];let L=start;for(let t=now-60*DAY;t<=now;t+=H){L-=perDay/24*(1+0.3*Math.cos(t/DAY));p.push([t,L])}
const A=ctx.analyse(p,{now,reserve:200});const b=Object.assign(ctx.fcBody(A,process.argv[5],200),{v:'9.9.9'});  /* (as the dashboard sends it: with the version it was loaded from) */
console.log(JSON.stringify({body:b,ord:A.fc.ord,cur:A.cur}));
"""
clock = [0]
saved = []
g = {'VERSION': '9.9.9', 'time': types.SimpleNamespace(time=lambda: clock[0], gmtime=time.gmtime), 'json': json, 'array': __import__('array'), 'os': os, 'cfg': {'tanks': {M: {}}},
     'mono_s': lambda: 0}
exec(compile(ast.Module([n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names
                         or isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in names for t in n.targets)], []),
             'app.py', 'exec'), g)
os.chdir(__import__('tempfile').mkdtemp())


def near(a, b):
    # the same moment to within 2 minutes, and the same day in London unless that close to midnight: since v1.3.253 the
    # date is the moment within the day the reserve is reached, so the dashboard's rounding (t0 to the second, totals to
    # 0.001 L = up to 86 s at 0.5 L/day; 4-byte floats on the Pico) shows as seconds (3-7 at 3-15 L/day, ~45 at 0.5, Codex)
    if a is None or b is None or abs(a - b) >= 120:
        return False
    import datetime, zoneinfo
    lon = lambda e: datetime.datetime.fromtimestamp(e, zoneinfo.ZoneInfo('Europe/London'))
    la, lb = lon(a), lon(b)
    return la.date() == lb.date() or min(abs((x - x.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds()) for x in (la, lb)) < 120 or \
        min(86400 - (x - x.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds() for x in (la, lb)) < 120


def js(now, per_day, start, key=M):
    r = subprocess.run(['node', '-e', JS, os.path.join(ROOT, 'firmware', 'common.js.html'), str(now), str(per_day), str(start), key],
                       capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr)
    return json.loads(r.stdout)


try:
    subprocess.run(['node', '-v'], capture_output=True, check=True)
    have_node = True
except Exception:
    have_node = False
    print('skip: node not installed (the same-date checks need the page code)')

if have_node:
    now = 1795400000
    for per_day, start in ((8, 900), (3, 900), (15, 1100), (6, 600), (0.5, 250)):  # (0.5 L/day: summer hot water only, the rounding's worst, Codex)
        d = js(now, per_day, start)
        clock[0] = now
        g['set_forecast'](dict(d['body']))
        f = g['forecasts'][M]
        got = g['order_by'](f, f['cur'], f['t0'], 200)
        ok(got is not None and d['ord'] is not None and near(got, d['ord']), '%g L/day from %d L: the Pico\'s date %s = the dashboard\'s %s' % (
            per_day, start, got and time.strftime('%d %b %Y %H:%M', time.gmtime(got)),
            d['ord'] and time.strftime('%d %b %Y %H:%M', time.gmtime(d['ord']))))
        if d['ord'] and d['ord'] - d['body']['t0'] > 6 * 86400:  # five days on, used as forecast: same date
            cum = d['body']['cum']
            later = g['order_by'](f, f['cur'] - cum[4], f['t0'] + 5 * 86400, 200)
            ok(later is not None and near(later, d['ord']), '   five days on, used as forecast: still %s' % (later and time.strftime('%d %b', time.gmtime(later))))
    d = js(now, 8, 900, 'all')
    g['set_forecast'](dict(d['body'], tanks=[M]))  # (the tanks it was worked out for, as the dashboard sends them)
    f = g['forecasts']['all']
    ok(near(g['order_by'](f, f['cur'], f['t0'], 200), d['ord']), 'the all-tanks forecast too')

# v1.3.253: the moment within the day, in whole seconds from int(at): the Pico's floats are 4-byte (128 s apart at today's
# epoch), so the epoch itself must never go through one (CPython's 8-byte floats here would never show it)
ok('return int(at) + (j - j0) * 86400 + int(' in src, 'order_by keeps the epoch in integers (4-byte floats on the Pico)')
clock[0] = 1795400000
f1 = {'t0': clock[0], 'cur': 350.0, 'cum': [10.0 * (i + 1) for i in range(400)]}
ok(g['order_by'](f1, 355.0, clock[0], 150) == clock[0] + 20 * 86400 + 43200, '355 L at 10 L/day to 150 L: 20.5 days on, the moment it gets there (not the end of day 21)')
ok(g['order_by'](f1, 350.0, clock[0], 150) == clock[0] + 20 * 86400, '...350 L: exactly 20 days on')
# what the Pico accepts
clock[0] = 1795400000
good = {'v': '9.9.9', 'mac': M, 't0': clock[0] - 3600, 'cur': 500, 'reserve': 200, 'cum': [5.0 * (i + 1) for i in range(400)]}
for label, b in (('an unknown tank', dict(good, mac='aa:aa:aa:aa:aa:aa')), ('a time 5 days old', dict(good, t0=clock[0] - 5 * 86400)),
                 ('running totals going down', dict(good, cum=[10, 5])), ('more than 400 days', dict(good, cum=list(range(401)))),
                 ('not numbers', dict(good, cum=['x'])), ('a negative total', dict(good, cum=[-5]))):
    try:
        g['set_forecast'](b)
        ok(False, 'refused: ' + label)
    except (ValueError, KeyError, TypeError):
        ok(True, 'refused: ' + label)
g['forecasts'].clear()  # (the scenarios above ran at later times)
g['set_forecast'](good)
f = g['forecasts'][M]
# v1.3.220: only this version's page. A dashboard left open on a phone since before an update kept posting the old code's
# forecast every 10 minutes, and HA's order date flipped between the two (1,190 changes in a week, up to 4 days apart)
for label, b in (('a page from before v1.3.220 (no version)', {k: v for k, v in good.items() if k != 'v'}),
                 ('a page from another version', dict(good, v='1.3.219', cum=[1.0] * 400))):
    try:
        g['set_forecast'](b)
        ok(False, 'refused: ' + label)
    except ValueError as ex:
        ok('another version' in str(ex) and g['forecasts'][M] is f and f['cum'][0] == 5.0,
           'refused: %s, and this version\'s forecast kept (%s)' % (label, ex))
try:  # v1.3.222: from older readings than the one held (a phone whose history hadn't caught up): never replaces it (Codex)
    g['set_forecast'](dict(good, t0=good['t0'] - 600, cum=[1.0] * 400))
    ok(False, 'refused: a forecast from older readings')
except ValueError as ex:
    ok('older' in str(ex) and g['forecasts'][M] is f, 'refused: a forecast from older readings than the one held, which is kept (%s)' % ex)
g['set_forecast'](dict(good, cum=[5.0 * (i + 1) for i in range(400)]))
f = g['forecasts'][M]
ok(f['t0'] == good['t0'], '...the same readings again: taken (a second phone, or the next refresh)')
for label, tk in (('no tanks list (worked out before v1.3.223)', None), ('worked out for other tanks', [M, 'aa:aa:aa:aa:aa:02'])):
    held = g['forecasts'].get('all')
    try:
        g['set_forecast'](dict(good, mac='all', t0=clock[0], **({} if tk is None else {'tanks': tk})))
        ok(False, 'refused, all tanks: ' + label)
    except ValueError as ex:
        ok('other tanks' in str(ex) and g['forecasts'].get('all') is held, 'refused, all tanks: %s; the one held kept (Codex, v1.3.223)' % label)
g['set_forecast'](dict(good, mac='all', t0=clock[0], tanks=[M.upper()]))
ok(g['forecasts']['all']['tanks'] == [M], '...for the tanks in use now (any case): taken')
g['forecasts'].pop('all', None)
ok(type(f['t0']) is int and 'reserve' not in f, 'kept with an int time; the posted reorder level is never used (the Pico\'s own)')
ok(g['order_by'](f, 150, clock[0], 200) == clock[0], 'already at or below the reorder level: today')
ok(g['order_by'](f, 99999, clock[0], 200) is None, 'not within 400 days: no date')
ok(g['order_by'](f, 500, f['t0'] + 401 * 86400, 200) is None, 'a reading after the 400 days the forecast covers: no date (no error)')
ok(g['order_by'](f, None, clock[0], 200) is None, 'no reading: no date')
# the Pico's own start level once newer readings came in: like the dashboard's (median of 3, none before a delivery)
g['hist_tail'] = lambda mac, n: [(1, 800), (2, 790), (3, 795), (4, 600)][-n:]
g['reading'] = lambda t, mm: (1300 - mm, None)
ok(g['_level_now'](M, {}) == (700, 4), 'a level that rose by a delivery (500 -> 700 L): the newest reading only')
g['hist_tail'] = lambda mac, n: [(1, 800), (2, 790), (3, 799), (4, 801)][-n:]
ok(g['_level_now'](M, {}) == (501, 4), 'otherwise the median of the last 3 (one noisy reading doesn\'t move it)')
# order_by_iso: off tanks get no date; the newest forecast wins; the reorder level is the tank's own
A2 = 'c6:76:1b:dc:39:1c'
g['cfg']['tanks'] = {M: {'reserve_l': 200}, A2: {'reserve_l': 200, 'mode': 'off'}}
g['level_now'] = lambda m, t: {M: (400.0, clock[0] + 7200), A2: (5.0, clock[0] + 7200)}[m]
g['forecasts'].clear()
g['forecasts'][M] = {'t0': clock[0], 'cur': 410, 'cum': [10.0 * (i + 1) for i in range(400)], 'at': 1}
iso = g['order_by_iso'](M, g['cfg']['tanks'][M])
ok(iso and iso.endswith('+00:00'), 'a tank in use with its own forecast: a date (%s)' % iso)
g['forecasts'][A2] = dict(g['forecasts'][M])
ok(g['order_by_iso'](A2, g['cfg']['tanks'][A2]) is None, 'an off tank: no date, even with a forecast kept from before')
g['forecasts']['all'] = {'t0': clock[0], 'cur': 405, 'cum': [1.0 * (i + 1) for i in range(400)], 'at': 2, 'tanks': [M]}
later = g['order_by_iso'](M, g['cfg']['tanks'][M])
ok(later and later > iso, 'a newer all-tanks forecast wins over an older one of its own (%s)' % later)
g['cfg']['tanks'][M]['reserve_l'] = 395
ok(g['order_by_iso'](M, g['cfg']['tanks'][M]) < later, 'the tank\'s own reorder level is used')
g['cfg']['tanks'][M]['reserve_l'] = 200
g['cfg']['tanks'][A2]['mode'] = 'standby'  # Tank 2 back in: the all-tanks forecast was made without it
ok(g['order_by_iso'](M, g['cfg']['tanks'][M]) == iso, 'a tank switched back in: the old all-tanks forecast no longer applies')
# v1.3.139: the answer kept while the forecast, level, reading and reserve are what they were (every state asks): the
# same as worked out afresh, whichever of them changes, in any order
import random
rnd = random.Random(5)
real_ob, calls = g['order_by'], [0]


def counted(*a):
    calls[0] += 1
    return real_ob(*a)


g['order_by'] = counted
lv = {M: (400.0, clock[0] + 7200), A2: (5.0, clock[0] + 7200)}
g['level_now'] = lambda m, t: lv[m]
same, n_kept = True, 0
for _ in range(1500):
    k = rnd.randrange(9)
    if k == 0:
        lv[M] = (rnd.choice((400.0, 380.5, 150.0, 900.0)), lv[M][1])
    elif k == 1:
        lv[M] = (lv[M][0], clock[0] + rnd.choice((7200, 86400 * 3, -5, 86400 * 500)))
    elif k == 2:
        g['cfg']['tanks'][M]['reserve_l'] = rnd.choice((200, 395, 100))
    elif k == 3:
        g['forecasts'][M] = {'t0': clock[0], 'cur': 410, 'cum': [rnd.choice((10.0, 2.0)) * (i + 1) for i in range(400)], 'at': rnd.randint(1, 5)}
    elif k == 4:
        g['forecasts']['all'] = {'t0': clock[0], 'cur': 405, 'cum': [1.0 * (i + 1) for i in range(400)], 'at': rnd.randint(1, 5), 'tanks': rnd.choice(([M], [M, A2]))}
    elif k == 5:
        g['cfg']['tanks'][A2]['mode'] = rnd.choice(('off', 'standby', 'use'))
    elif k == 6:
        g['forecasts'].pop(rnd.choice((M, 'all')), None)
    elif k == 7:
        lv[A2] = (rnd.choice((5.0, 300.0)), clock[0] + 7200)
    for mac in (M, A2):
        n0 = calls[0]
        got = g['order_by_iso'](mac, g['cfg']['tanks'][mac])
        n_kept += calls[0] == n0 and got is not None
        kept = dict(g['_ob'])
        g['_ob'].clear()
        fresh = g['order_by_iso'](mac, g['cfg']['tanks'][mac])
        g['_ob'].clear()
        g['_ob'].update(kept)
        if got != fresh:
            same = False
            print('   differs', mac, got, fresh)
n0 = calls[0]
for _ in range(50):
    g['order_by_iso'](M, g['cfg']['tanks'][M])
ok(same and n_kept > 300 and calls[0] == n0, 'order_by_iso: 1,500 changes of level, reading, reserve, forecasts and modes: always what it is worked out afresh; nothing changed, nothing worked out again (%d answers from the last)' % n_kept)
for i in range(12):
    g['cfg']['tanks']['m%d' % i] = {'reserve_l': 200}
    lv['m%d' % i] = (400.0, clock[0] + 7200)
    g['forecasts']['m%d' % i] = g['forecasts'].get(M) or {'t0': clock[0], 'cur': 410, 'cum': [10.0] * 400, 'at': 1}
    g['order_by_iso']('m%d' % i, g['cfg']['tanks']['m%d' % i])
ok(len(g['_ob']) <= 8, 'order_by_iso: what is kept never grows past 8 tanks (%d)' % len(g['_ob']))
print('all ok' if not fails else '%d FAILED' % fails)
raise SystemExit(1 if fails else 0)
