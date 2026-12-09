"""python3 tests/test_fc_parse.py - v1.3.161: the dashboard's forecast POST read without json making a list of 400 boxed
floats (it failed for lack of memory at night: "allocating 2048 bytes"). core.fc_parse reads the running totals into
a float array; set_forecast takes the bytes; fc_save writes fc.json as json.dump did, and load_forecasts reads it back."""
import array, ast, json, os, tempfile, time, types

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
src = open(os.path.join(ROOT, 'firmware', 'core.py')).read()
tree = ast.parse(src)
names = ('forecasts', 'fc_saved', 'fc_dirty', 'save_pending', 'FC_FILE', 'num', 'fc_parse', 'set_forecast', '_fc_spare', '_fc_fill', '_set_forecast', 'FC_DAYS', 'fc_save', 'load_forecasts', 'MODES', 'mode_of',
         'active_tanks', 'order_by')
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


M = 'c0:04:56:c4:0c:71'
now = 1796604645
mono = [0]
V = '9.9.9'  # (the Pico's version in these tests: the dashboard's forecast carries the version it was loaded from)
g = {'phased': lambda k, is_async=False: (lambda fn: fn), 'VERSION': V, 'time': types.SimpleNamespace(time=lambda: now), 'json': json, 'os': os, 'array': array, 'cfg': {'tanks': {M: {}}},
     'mono_s': lambda: mono[0], 'load_json': lambda n, bad: json.load(open(n))}
exec(compile(ast.Module([n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names
                         or isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in names for t in n.targets)], []),
             'core.py', 'exec'), g)
os.chdir(tempfile.mkdtemp())
f32 = lambda x: array.array('f', [x])[0]

cum = [round(4.8 + 2.9 * i + 0.003 * i * i, 2) for i in range(400)]
body = json.dumps({'v': V, 'mac': M, 't0': now - 3600, 'cur': 351.49, 'reserve': 150, 'cum': cum}, separators=(',', ':')).encode()
b = g['fc_parse'](body)
ok(isinstance(b['cum'], array.array) and b['cum'].typecode == 'f' and len(b['cum']) == 400, 'the totals come back as a float array of 400')
ok(all(b['cum'][i] == f32(cum[i]) for i in range(400)), 'each total the same number (as a 4-byte float, as the Pico keeps it)')
ok(b['mac'] == M and b['t0'] == now - 3600 and b['cur'] == 351.49 and b['reserve'] == 150, 'the other fields read by json as before')
spaced = json.dumps({'v': V, 'mac': M, 't0': now, 'cur': 1, 'cum': [1, 2.5, 3e2]}).encode()  # (json.dumps' own spaces)
ok(list(g['fc_parse'](spaced)['cum']) == [1.0, 2.5, 300.0], 'spaces after the colon and commas, whole numbers and 3e2 read')
ok(g['fc_parse'](b'{"mac":"all","t0":1}') == {'mac': 'all', 't0': 1}, 'no totals at all: plain json (set_forecast refuses it)')
nb = b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"cum":[1,2],"x":{"cum":[7]}}' % (M.encode(), now)
ok(list(g['fc_parse'](nb)['cum']) == [1.0, 2.0], 'its own totals taken when another field after them has a "cum" too')
ok(list(g['fc_parse'](b'{"note":"cum","mac":"%s","t0":%d,"cur":1,"cum":[1,2]}' % (M.encode(), now))['cum']) == [1, 2], '"cum" as some other text too: read whole by json, still taken')
g['_fc_spare'][0] = None

for why, bb in (('401 totals', json.dumps({'v': V, 'mac': M, 't0': now, 'cur': 1, 'cum': list(range(401))}).encode()),
                ('none', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"cum":[]}' % (M.encode(), now)),
                ('not a number', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"cum":["x"]}' % (M.encode(), now)),
                ('a null', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"cum":[1,null]}' % (M.encode(), now)),
                ('negative', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"cum":[-5]}' % (M.encode(), now)),
                ('an empty place', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"cum":[1,,2]}' % (M.encode(), now)),
                ('no closing bracket', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"cum":[1,2' % (M.encode(), now)),
                ('no colon', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"cum" [1]}' % (M.encode(), now)),
                ('going down', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"cum":[10,5]}' % (M.encode(), now)),
                ('a "cum" inside another field first', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"x":{"cum":[1,2]},"cum":[[9]]}' % (M.encode(), now)),
                ('a "cum" only inside another field', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"x":{"cum":[1,2]}}' % (M.encode(), now)),
                ('a "cum" inside another field and its own null', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"x":{"cum":[1,2]},"cum":null}' % (M.encode(), now)),
                ('its own written with an escape', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"x":{"cum":[1,2]},"\\u0063um":null}' % (M.encode(), now)),
                ('a byte JSON has no place for by its colon', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"cum"\x0b:[1,2]}' % (M.encode(), now)),
                ('broken json around it', b'{"v":"9.9.9","mac":"%s","t0":%d,"cur":1,"cum":[1],}' % (M.encode(), now))):
    try:
        g['set_forecast'](bb)
        ok(False, 'refused: ' + why)
    except Exception:
        ok(True, 'refused: ' + why)
ok(not g['forecasts'], 'nothing kept from any refused one')

ok(len(list(range(400))) == 400 and g['set_forecast'](json.dumps({'v': V, 'mac': M, 't0': now, 'cur': 1, 'cum': list(range(400))}).encode()) is None, 'exactly 400 taken')
g['forecasts'].clear()  # (the one above is for now; this one from an hour before: taken only with nothing newer held, v1.3.222)
g['set_forecast'](body)  # (bytes: as webreq now passes it)
f = g['forecasts'][M]
ok(isinstance(f['cum'], array.array) and f['cur'] == 351.49 and f['at'] == now, 'set_forecast keeps the array')
mono[0] = 4000
g['set_forecast'](dict(json.loads(body)))  # (a dict with a list, as before: still taken, made an array; saved, an hour on)
ok(isinstance(g['forecasts'][M]['cum'], array.array), 'a list (the old way) is made an array too')
saved = json.load(open('fc.json'))
ok(set(saved) == {M} and saved[M]['t0'] == now - 3600 and saved[M]['cur'] == 351.49 and saved[M]['at'] == now
   and len(saved[M]['cum']) == 400 and all(f32(saved[M]['cum'][i]) == f32(cum[i]) for i in range(400)), 'fc.json is plain json with the same fields and totals')
g['forecasts'][M]['cum'] = array.array('f', [123456.78125, 1000000])
g['fc_save']()
ok([f32(x) for x in json.load(open('fc.json'))[M]['cum']] == [123456.78125, 1000000.0], 'written as json.dump writes a number (here exactly; on the Pico as its json did)')
g['set_forecast'](dict(json.loads(body)))
g['fc_save']()
g['forecasts'].clear()
g['load_forecasts']()
lf = g['forecasts'][M]
ok(isinstance(lf['cum'], array.array) and all(lf['cum'][i] == f32(cum[i]) for i in range(400)), 'read back at a start as the same float array')
ok(isinstance(g['_fc_spare'][0], array.array) and len(g['_fc_spare'][0]) == 400, 'and one spare array of 400 made at the start, for the first forecast after it')
js = open(os.path.join(ROOT, 'firmware', 'common.js.html')).read()
ok('for(let d=0;d<400;d++)' in js[js.index('function fcBody'):][:300], 'the dashboard sends 400 totals (FC_DAYS)')
g['forecasts']['all'] = {'t0': now, 'cur': 5, 'cum': array.array('f', [1, 2]), 'at': now, 'tanks': [M]}
g['fc_save']()
ok(json.load(open('fc.json'))['all'] == {'t0': now, 'cur': 5, 'at': now, 'tanks': [M], 'cum': [1, 2]}, "the all-tanks one with its tanks list saved too")
ok(g['order_by'](lf, 351.49, now - 3600, 150) == g['order_by'](dict(lf, cum=[f32(x) for x in cum]), 351.49, now - 3600, 150), 'order_by gives the same date from the array')
# the array reused: the replaced forecast's is filled by the next one, never a new one once one has gone
g['forecasts'].clear(); g['_fc_spare'][0] = None
g['set_forecast'](body)
first = g['forecasts'][M]['cum']
g['set_forecast'](body)
second = g['forecasts'][M]['cum']
ok(second is not first and g['_fc_spare'][0] is first, 'the replaced forecast\'s array is kept spare')
g['set_forecast'](body)
ok(g['forecasts'][M]['cum'] is first and g['_fc_spare'][0] is second, 'and the next forecast is read into it (no new array)')
ok(all(g['forecasts'][M]['cum'][i] == f32(cum[i]) for i in range(400)), 'with every total right')
sp = g['_fc_spare'][0]
for why, bb in (('mid-way', body.replace(b',9.', b',"x",', 1) if b',9.' in body else body.replace(b',', b',,', 1)),
                ('unknown tank', body.replace(M.encode(), b'aa:bb:cc:dd:ee:ff')),
                ('going down', json.dumps({'v': V, 'mac': M, 't0': now, 'cur': 1, 'cum': [5] * 399 + [1]}).encode())):
    try:
        g['set_forecast'](bb)
        ok(False, 'refused: ' + why)
    except Exception:
        ok(g['_fc_spare'][0] is sp and g['forecasts'][M]['cum'] is first, 'refused %s: the spare given back, the kept one untouched' % why)
g['forecasts']['all'] = {'t0': now, 'cur': 5, 'cum': first, 'at': now, 'tanks': [M]}  # (one array in two: never made spare)
g['set_forecast'](body)
ok(g['_fc_spare'][0] is not first, 'an array another forecast still uses is never made spare')
g['forecasts'].clear()
wr = open(os.path.join(ROOT, 'firmware', 'webreq.py')).read()
ok('set_forecast(body)' in wr and 'set_forecast(json.loads(body))' not in wr, 'webreq passes the bytes, not json.loads of them')
# v1.3.222: a start's first forecast written at once; a later one before any planned restart (save_pending), so the
# next start brings back the newest, not one from up to an hour before (HA's order date jumped 30 Dec -> 2 Jan after
# each restart on 2026-12-08/09: the forecast it brought back was a stale page's, saved at 22:59)
g.update(save_clk=lambda: None, pending=[], pending_unset=[], fc_saved=[-86400], fc_dirty=[False])
exec(compile(ast.Module([n for n in tree.body if isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in ('fc_saved', 'fc_dirty') for t in n.targets)], []), 'core.py', 'exec'), g)
ok(g['fc_saved'] == [-86400] and g['fc_dirty'] == [False], 'core starts with no save counted against the first hour')
g['forecasts'][M] = {'t0': now - 7200, 'cur': 310.0, 'cum': array.array('f', [1.0] * 400), 'at': now - 7200}  # (brought back at the start: not a new tank)
mono[0] = 5
def post(cur):
    g['set_forecast'](json.dumps({'v': V, 'mac': M, 't0': now - 60, 'cur': cur, 'cum': [float(i + 1) for i in range(400)]}).encode())
post(300.5)
ok(json.load(open('fc.json'))[M]['cur'] == 300.5 and not g['fc_dirty'][0], "a start's first forecast is written at once, though the tank had one already")
mono[0] = 605
post(290.25)
ok(json.load(open('fc.json'))[M]['cur'] == 300.5 and g['fc_dirty'][0], '...one 10 minutes later is kept, not written yet (at most hourly)')
g['save_pending']()
ok(json.load(open('fc.json'))[M]['cur'] == 290.25 and not g['fc_dirty'][0], '...and written before a planned restart (save_pending)')
g['forecasts'].clear()
g['load_forecasts']()
ok(g['forecasts'][M]['cur'] == 290.25, 'the next start brings back the newest forecast (%s)' % g['forecasts'][M]['cur'])
g['save_pending']()
ok(not g['fc_dirty'][0], 'nothing new: save_pending writes nothing more')
real_save = g['fc_save']
g['fc_save'] = lambda: (_ for _ in ()).throw(OSError(28))
g['fc_saved'][0] = -86400
try:
    post(280.0)
except OSError:
    pass
g['fc_save'] = real_save
ok(g['forecasts'][M]['cur'] == 280.0 and g['fc_dirty'][0], 'a save that fails (flash full): kept as not yet written (Codex)')
g['save_pending']()
ok(json.load(open('fc.json'))[M]['cur'] == 280.0 and not g['fc_dirty'][0], '...and written before the next planned restart')
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
