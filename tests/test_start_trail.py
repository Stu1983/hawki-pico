"""python3 tests/test_start_trail.py - how far each start got, kept on the flash: app.py adds a letter as it begins
and another before it loads the app; the app reads the file and removes it (core.start_trail). After a Pico that sat
dead until its plug was pulled, the first start that works says what the dead ones left. Both sides as they are."""
import ast, json, os, sys, tempfile
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
APP = open(os.path.join(FW, 'app.py')).read()
CORE = open(os.path.join(FW, 'core.py')).read()
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


def part(src, fns=(), consts=()):
    return [n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name in fns
            or isinstance(n, ast.Assign) and any(getattr(t, 'id', '') in consts for t in n.targets)]


def app():
    g = {'os': os}
    exec(compile(ast.Module(part(APP, ('_trail',), ('TRAIL', 'TRAIL_MAX')), []), 'app.py', 'exec'), g)
    return g


def core(boot):
    g = {'os': os, 'json': json, 'BOOT': boot}
    exec(compile(ast.Module(part(CORE, ('start_trail',)), []), 'core.py', 'exec'), g)
    return g['start_trail']


def read(n):
    try:
        return open(n).read()
    except OSError:
        return None


def begin(to_core=True):  # one start, as app.py does it
    a = app()
    a['_trail']('a')
    if to_core:
        a['_trail']('c')


os.chdir(tempfile.mkdtemp())
T = app()['TRAIL']
begin()
ok(read(T) == 'ac', "a start: 'a' as app.py begins, 'c' before the app is loaded")
ok(core(7)() == [] and read(T) is None and read('start.odd') is None, 'the app reads it and removes it: the usual trail, nothing kept')
for b in (8, 9, 10):
    begin()
    core(b)()
ok(read(T) is None and read('start.odd') is None, 'start after start: never anything left behind')
begin()  # (boot 11's start... which the app never sees: say the plug was pulled before it got there)
ok(read(T) == 'ac', '(a start whose app never read the trail)')
begin()
r = core(12)()
ok(r == [{'boot': 12, 'trail': 'acac'}] and json.load(open('start.odd')) == r and read(T) is None, "a start that got as far as loading the app and no further, then one that worked: 'acac' kept with the start's number")
begin(False)
begin()
r = core(13)()
ok(r[-1] == {'boot': 13, 'trail': 'aac'} and len(r) == 2, "a start that began and never reached the app (dead until the plug was pulled): 'aac'")
for _ in range(500):
    begin(False)
ok(len(read(T)) == app()['TRAIL_MAX'] and set(read(T)) == {'a'}, 'restarted over and over before the app (the watchdog): the trail stops growing at %d letters' % app()['TRAIL_MAX'])
before = os.stat(T)[8]
begin()
r = core(14)()
ok(r[-1]['trail'] == 'a' * app()['TRAIL_MAX'] and r[-1]['boot'] == 14, '...and the start that works reports it')
for b in range(15, 22):
    begin(False)
    begin()
    r = core(b)()
ok(len(r) == 5 and [x['boot'] for x in r] == [17, 18, 19, 20, 21], 'the last 5 odd starts kept')
begin()
ok(core(22)() == r, 'an ordinary start after them: the list as it was, still told')
ok(core(23)() == r and read(T) is None, 'no trail at all (an app.py from before it): nothing said of this start')
open('start.odd', 'w').write('{not json')
begin(False)
begin()
ok(core(24)() == [{'boot': 24, 'trail': 'aac'}], 'a damaged list: started again')
open('start.odd', 'w').write('{"a": 1}')
begin()
ok(core(25)() == [], '...or one that is not a list')
a = app()
a['_trail']('a')
a['_trail']('i')  # (app.py installed an update and restarted: install())
begin()
ok(core(27)() == [] and read('start.odd') == '{"a": 1}', "an update installed by app.py, then the new version's start ('aiac'): usual, nothing kept (Codex)")
a = app()
a['_trail']('a')
a['_trail']('i')
begin(False)
begin()
ok(core(28)() == [{'boot': 28, 'trail': 'aiaac'}], '...a dead start after an install is still told')
open('start.odd', 'w').write('[' + '0,' * 200000 + '0]')
begin(False)
begin()
ok(core(29)() == [{'boot': 29, 'trail': 'aac'}], 'a huge list in the file: never read whole, started again (Codex)')
os.remove('start.odd')
ok("_trail('i')" in APP[APP.index('def install('):APP.index("\nB = 'b'")] and APP.index("_trail('i')") < APP.index('machine.reset()', APP.index("_trail('i')")), "app.py: 'i' straight before the restart that ends an install")
os.mkdir(T)  # (the trail cannot be written or read)
begin()
ok(core(26)() == [], 'a trail that cannot be written: the start goes on, nothing claimed')
os.rmdir(T)
# the wiring
i, j, k = APP.index("\n_trail('a')\n"), APP.index('machine.WDT('), APP.index("    _trail('c')\n    import core")
ok(i < j < k and APP.index('def _trail') < i, "app.py: 'a' before the watchdog is even made, 'c' straight before the app is loaded")
ok(CORE.index('start_odd = start_trail()') < CORE.index("led = machine.Pin('LED'") and CORE.index("cfg['boots'] = BOOT") < CORE.index('start_odd = start_trail()'),
   'core.py: read beside the start count, before the radio or anything else is touched')
ok("'start_odd': start_odd or None" in CORE, '/api/state says so (start_odd), nothing when every start reached the app')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
