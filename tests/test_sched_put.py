"""python3 tests/test_sched_put.py - v1.3.165: tado.sched_put changes one key of the schedules' file without building the
whole file (json.load of it ran the Pico out of memory), every other key's text copied over as it stands."""
import json, os, random, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import tado as TD
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


os.chdir(tempfile.mkdtemp())
F = 'sched.json'
ROOMS = dict((str(r), [[d, '%02d:00' % h, '%02d:00' % (h + 1), 15.0 + r / 2] for d in TD.WEEK for h in range(6)]) for r in (1, 2, 3, 12, 30, 49))
ROOMS['_kinds'] = {'1': 'VA04', '12': 'RU04'}


def write(o, **kw):
    with open(F, 'w') as f:
        json.dump(o, f, **kw)


def read():
    with open(F) as f:
        return json.load(f)


write(ROOMS)
NEW = [['MONDAY', '00:00', '24:00', 21.0]]
ok(TD.sched_put('12', NEW, F) is True and read() == dict(ROOMS, **{'12': NEW}), 'a room replaced, every other room and the kinds as they were')
ok(TD.sched_put('77', NEW, F) and read()['77'] == NEW and len(read()) == len(ROOMS) + 1, 'a new room added')
ok(TD.sched_put('77', None, F) and '77' not in read() and len(read()) == len(ROOMS), 'a room taken out')
before = open(F).read()
ok(TD.sched_put('88', None, F) is False and open(F).read() == before, 'taking out a room not there: nothing changed')
ok(TD.sched_put('_kinds', {'1': 'X'}, F) and read()['_kinds'] == {'1': 'X'} and read()['30'] == ROOMS['30'], 'the kinds replaced, the rooms kept')
os.remove(F)
ok(TD.sched_put('5', NEW, F) and read() == {'5': NEW}, 'no file: one made with that room')
os.remove(F)
ok(TD.sched_put('5', None, F) is False and not os.path.exists(F), 'no file, nothing to take out: none made')

ODD = {'a"b': ['x]y', '{', '}', '\\', '"', 'é 😀'], 'n': None, 't': True, 'f': False, 'num': -1.5e-3, 'z': 0, 'deep': [[[{'k': [1, {'q': '],'}]}]]],
       'é': 'é', 'empty': {}, 'el': [], 's': ''}
for name, kw in (('compact', {'separators': (',', ':')}), ('spaced', {}), ('pretty', {'indent': 3}), ('ascii off', {'ensure_ascii': False})):
    write(ODD, **kw)
    TD.sched_put('new', [1], F)
    ok(read() == dict(ODD, new=[1]), 'written %s, strings with quotes/brackets/escapes, nesting, plain values: copied exactly' % name)
for name, text in (('cut short', '{"1": [["MONDAY", "00:00"'), ('not an object', '[1, 2]'), ('more after it', '{"1": 2} x'),
                   ('no colon', '{"1" 2}'), ('bad separator', '{"1": 2 "3": 4}'), ('empty file', ''), ('a key not a string', '{1: 2}'),
                   ('a broken short value', '{"1": tru}'), ('brackets that do not match', '{"1":{1],"2":[2]}'), ('a broken key', '{"\\q": 1}'), ('a broken long value', '{"1": [' + '1, ' * 40 + ' tru], "2": [2]}')):
    open(F, 'w').write(text)
    try:
        TD.sched_put('9', NEW, F)
        ok(False, 'refused: ' + name)
    except ValueError:
        ok(open(F).read() == text and not os.path.exists(F + '.tmp'), 'refused, file untouched, nothing left over: ' + name)
write({})
ok(TD.sched_put('1', NEW, F) and read() == {'1': NEW}, 'an empty object: the room added')

rnd = random.Random(7)


def val(d=0):
    k = rnd.randrange(7 if d < 4 else 4)
    if k == 0:
        return rnd.choice([None, True, False])
    if k == 1:
        return rnd.choice([0, -3, 2.5, 1e20, 123456789])
    if k in (2, 3):
        return ''.join(rnd.choice('ab"\\[]{},: é\n\t') for _ in range(rnd.randrange(12)))
    if k in (4, 5):
        return [val(d + 1) for _ in range(rnd.randrange(5))]
    return dict((str(rnd.randrange(99)) + rnd.choice(['', '"', ']']), val(d + 1)) for _ in range(rnd.randrange(4)))


bad = 0
for n in range(300):
    o = dict(('k%d%s' % (i, rnd.choice(['', '"', '\\'])), val()) for i in range(rnd.randrange(1, 40)))
    write(o, indent=rnd.choice([None, 1]), ensure_ascii=rnd.choice([True, False]))
    key = rnd.choice(list(o) + ['zz'])
    nv = val() if rnd.random() < 0.7 else None
    TD.sched_put(key, nv, F)
    want = dict(o)
    if nv is None:
        want.pop(key, None)
    else:
        want[key] = nv
    bad += read() != want
ok(bad == 0, '300 random objects (up to 40 keys, nested, odd strings, read across 512-byte pieces): every one right (%d wrong)' % bad)
write({'1': [1], '2': [2]})
circ = []
circ.append(circ)
try:
    TD.sched_put('1', circ, F)
    ok(False, 'a value that cannot be written refused')
except (ValueError, RuntimeError, RecursionError) as ex:
    ok(read() == {'1': [1], '2': [2]} and not isinstance(ex, TD.BadFile), 'a value that cannot be written: refused first, the file untouched, not called a bad file')
ts = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'tado.py')).read()
body = ts.split('def sched_put(')[1].split('def kinds_file(')[0]
ok('st = [c] if depth else []' in body and 'bytearray([c]) if depth' not in body, "no bytearray.pop (MicroPython's bytearray has none): the bracket stack is a list")
hs = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'heat.py')).read()
se = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'schededit.py')).read()  # (v1.3.188: the page's edits)
ok('json.load(f)' not in se.split('def _sched_keep')[1].split('\nasync def _sched_set')[0] and "tado.sched_put('_kinds', k)" in hs,
   'heat.py: page edits, drops and the kinds use sched_put, never json.load of the whole file')
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
