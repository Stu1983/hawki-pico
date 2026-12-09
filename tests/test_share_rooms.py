"""python3 tests/test_share_rooms.py - v1.3.240: the rooms in the online backup (Stu: the backup's Heating page had no
rooms). services.py picks the parts (each room as Room N (never its name, nor tado's login)), fits them to the flash
(oldest 15-minute days first, then oil by room), sends them once a day after tado's night read; share.py writes the
container; the share worker (cloud/share-worker/src/share.js) reads it and answers the Rooms page's f=q and f=qa
byte for byte as tado.py's room_range and q_all do on the Pico."""
import ast, json, os, random, subprocess, sys, tempfile, time, types
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
WK = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'cloud', 'share-worker', 'src', 'share.js')
sys.path.insert(0, FW)
import tado
import share
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


tmp = tempfile.mkdtemp()
os.chdir(tmp)
rnd = random.Random(7)
DAY = 9474  # (days since 2000: early December 2025)
rooms = [3, 7, 12]
for d in range(DAY - 5, DAY + 1):
    blocks = []
    for r in rooms:
        n = rnd.randint(80, 96)
        temps = bytes(rnd.randint(100, 120) for _ in range(n))
        tg = [(rnd.randint(0, 95), rnd.randint(0, 200)) for _ in range(rnd.randint(0, 6))]
        cl = [(rnd.randint(0, 95), rnd.randint(0, 3)) for _ in range(rnd.randint(0, 9))]
        blocks.append(tado.room_q(r, (0, n, temps, tg, cl)))
    tado.save_q(d, 946684800 + d * 86400, blocks)
open(tado.RFILE, 'wb').write(os.urandom(3000))
open(tado.OFILE, 'wb').write(os.urandom(5000))
open(tado.KFILE, 'w').write(json.dumps({'3': 'valve', '7': 'wall'}))
open(tado.SCHED, 'w').write(json.dumps({'3': [[0, 360, 420, 20.5]]}))
SECRET = 'refresh-TOKEN-must-never-leave'
open(tado.SFILE, 'w').write(json.dumps({'names': {'12': 'Zoe', '3': "Anna's room", '7': 'Kitchen <b>'}, 'tok': SECRET, 'refresh': SECRET}))
heat = types.ModuleType('heat')
heat.NOWF = 'tadonow.json'
sys.modules['heat'] = heat
open(heat.NOWF, 'w').write(json.dumps([1765000000, {'3': [19.5, 20, 30, 55]}]))

src = open(os.path.join(FW, 'services.py')).read()
FN = ('rooms_parts', '_fsize', 'rooms_fit', 'rooms_due', 'share_rooms')
keep = [n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name in FN
        or isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') in ('SHARE_ROOMS_H', 'share_state')]
saved, sent = [], []
g = {'os': os, 'json': json, 'time': time, 'tado': tado, 'cfg': {}, 'save_cfg': lambda c: saved.append(1),
     'with_room': lambda f, *a: f(*a) if a else f(), 'free_bytes': lambda: 10 ** 7,
     'share': types.SimpleNamespace(build_rooms=share.build_rooms, upload_rooms=lambda *a: sent.append(a), RFILE=share.RFILE)}
exec(compile(ast.Module(keep, []), 'services.py', 'exec'), g)

P = g['rooms_parts']()
names = [n for n, v in P]
ok(names[:6] == ['n', 'now', 'k', 's', 'r', 'o'] and names[6:] == ['q%d' % d for d in range(DAY, DAY - 6, -1)],
   'the parts: names, now, kinds, schedules, days, oil by room, then the 15-minute days newest first (%s)' % names)
ok(json.loads(P[0][1]) == {'3': 'Room 1', '7': 'Room 2', '12': 'Room 3'}, 'the rooms numbered in the order of their ids (12 after 7, not as text), never named (Stu): %s' % P[0][1])
ok(json.loads(P[1][1]) == {'at': 1765000000, 'rooms': {'3': [19.5, 20, 30, 55]}}, 'each room now, as /api/tado?f=now answers it')

size = share.build_rooms(P)
blob = open(share.RFILE, 'rb').read()
ok(size == len(blob) and blob[:4] == share.RMAG, 'the container written: %d bytes' % size)
ok(SECRET.encode() not in blob and b'refresh' not in blob and b'"tok"' not in blob, "tado's login never in it")
ok(not any(x in blob for x in (b'Anna', b'Kitchen', b'Zoe')), 'no room name anywhere in it')

# the flash: oldest days first, then oil by room, then none
tot = 4 + sum(5 + len(n) + g['_fsize'](v) for n, v in P)
q1 = os.stat('tq_%d.bin' % DAY)[6]
f = g['rooms_fit'](P, tot + 60000)
ok(f is not None and len(f) == len(P), 'room enough: all of it')
f = g['rooms_fit'](P, tot + 60000 - 1)
ok(f is not None and [n for n, v in f] == names[:-1], 'a byte short: the oldest day left out (%s)' % [n for n, v in f][-2:])
f = g['rooms_fit'](P, tot - 5 * q1 + 60000 - 1)
ok(f is not None and [n for n, v in f][-1] == 'q%d' % DAY and 'o' in [n for n, v in f] and len(f) == 7 or
   f is not None and 'o' not in [n for n, v in f], 'shorter: the older days go first')
f = g['rooms_fit'](P, 60000 + 100)
ok(f is None, 'no room even for the names and days: None (the backup itself is never held up)')
f = g['rooms_fit'](P, tot - 6 * q1 - 5000 - 5 - 1 + 60000 + 5)
ok(f is not None and 'o' not in [n for n, v in f] and not any(n[0] == 'q' for n, v in f), 'all the days gone and still short: oil by room goes too')

# when it's due
due, st = g['rooms_due'], g['share_state']
T6 = 946684800 + DAY * 86400 + 6 * 3600
ok(not due({'on': True, 'at': 0}, T6), 'not before the backup itself is on the server (the server takes rooms only for a known ID)')
ok(not due({'on': True, 'at': 5, 'rat': 0}, T6 - 60), 'not before 06:00 UTC (tado\'s night read)')
ok(due({'on': True, 'at': 5, 'rat': 0}, T6), 'from 06:00 UTC')
ok(not due({'on': True, 'at': 5, 'rat': T6 - 3600 * 5}, T6 + 600), 'once a day: not again the same day')
ok(due({'on': True, 'at': 5, 'rat': T6 - 86400}, T6 + 600), 'the next day: again')
st['rwant'] = True
ok(due({'on': True, 'at': 5, 'rat': T6}, T6 + 600) and not due({'on': False, 'at': 5}, T6), '"Back up now": now (only while on)')

sh = {'on': True, 'id': 'HK-7QM2-XFD9', 'key': 'a' * 32, 'at': 5}
g['share_rooms']('host', sh, T6)
ok(sent == [('host', 'HK-7QM2-XFD9', 'a' * 32)] and sh['rat'] == T6 and saved and not st['rwant'], 'sent; its time kept and saved; "now" done')
os.remove(tado.RFILE)
sent.clear()
g['share_rooms']('host', sh, T6 + 86400)
ok(not sent and sh['rat'] == T6 + 86400, 'no tado: nothing sent, asked again tomorrow')
open(tado.RFILE, 'wb').write(os.urandom(3000))

# the worker reads it and answers f=q / f=qa as the Pico does
share.build_rooms(P)
exp = {'qa': {}, 'q': {}}
for d0, d1 in ((DAY - 7, DAY), (DAY - 2, DAY - 1), (DAY - 40, DAY + 3)):
    exp['qa']['%d-%d' % (d0, d1)] = b''.join(tado.q_all(max(d0, d1 - tado.DAYS - 1), d1)).hex()
    for r in rooms + [99]:
        exp['q']['%d-%d-%d' % (r, d0, d1)] = tado.room_range(r, max(d0, d1 - tado.DAYS - 1), d1).hex()
open('exp.json', 'w').write(json.dumps(exp))
js = r"""
import {roomsParse, roomsApi} from '%s';
import fs from 'fs';
const buf = fs.readFileSync('%s'), exp = JSON.parse(fs.readFileSync('exp.json', 'utf8')), at = %d;
const R = roomsParse(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.length)), out = {qa: {}, q: {}, parts: R && Object.keys(R)};
const hex = async r => r ? Buffer.from(await r.arrayBuffer()).toString('hex') : null;
for (const k in exp.qa) { const [d0, d1] = k.split('-'); out.qa[k] = await hex(roomsApi(R, new URLSearchParams({f: 'qa', from: d0, to: d1}), at)); }
for (const k in exp.q) { const [r, d0, d1] = k.split('-'); out.q[k] = await hex(roomsApi(R, new URLSearchParams({f: 'q', room: r, from: d0, to: d1}), at)); }
out.dflt = await hex(roomsApi(R, new URLSearchParams({f: 'qa'}), at));
out.n = await (await roomsApi(R, new URLSearchParams({f: 'n'}), at)).json();
out.now = await (await roomsApi(R, new URLSearchParams({f: 'now'}), at)).json();
out.r = await hex(roomsApi(R, new URLSearchParams({f: 'r', from: '5'}), at));
out.bad = roomsParse(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.length - 1));
out.junk = roomsParse(new TextEncoder().encode('HKR1\x03abc\x01\x00\x00\x00x').buffer);
console.log(JSON.stringify(out));
""" % (WK, os.path.join(tmp, share.RFILE), T6)
open('t.mjs', 'w').write(js)
r = subprocess.run(['node', 't.mjs'], capture_output=True, text=True)
o = json.loads(r.stdout or '{}') if r.returncode == 0 else {}
ok(r.returncode == 0, 'the worker read it (%s)' % r.stderr[-300:])
ok(o.get('parts') == names, "the worker's parts are the Pico's")
ok(o.get('qa') == exp['qa'], 'f=qa: byte for byte as tado.q_all (three ranges, one past the kept days)')
ok(o.get('q') == exp['q'], 'f=q: byte for byte as tado.room_range (each room and one never seen, three ranges)')
ok(o.get('dflt') == b''.join(tado.q_all(DAY - 7, DAY)).hex(), 'f=qa with no days: the last 7 to the upload\'s day, as the Pico')
ok(o.get('n') == {'3': 'Room 1', '7': 'Room 2', '12': 'Room 3'}, 'the view hands the page the numbers (%s)' % o.get('n'))
ok(o.get('now') == {'at': 1765000000, 'rooms': {'3': [19.5, 20, 30, 55]}}, 'each room now')
ok(o.get('r') == open(tado.RFILE, 'rb').read().hex(), 'f=r (with from): the whole file, as the Pico answers when it has no segments')
ok(o.get('bad') is None and o.get('junk') is None, 'a cut-short or unknown part: refused')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
