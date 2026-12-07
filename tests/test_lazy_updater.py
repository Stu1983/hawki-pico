"""python3 tests/test_lazy_updater.py - v1.3.186: updater.py (8.5 KB of the Pico's heap, measured 2026-12-07) loaded
only for an update check, an install, an update's confirmation or the price history's download, and let go after
each (core.updater_done): it was imported by the first check, or by the guard after every update, and kept for good."""
import ast, os, sys, types
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


core = open(os.path.join(FW, 'core.py')).read()
web = open(os.path.join(FW, 'webreq.py')).read()
svc = open(os.path.join(FW, 'services.py')).read()


def fn(src, name):
    for x in ast.walk(ast.parse(src)):
        if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)) and x.name == name:
            return x
    return None


# update_check, run with a stand-in updater: let go after a good check and after a failed one, the manifest kept
keep = [fn(core, 'update_check'), fn(core, 'updater_done')]
g = {'sys': sys, 'gc': types.SimpleNamespace(collect=lambda: None), 'VERSION': '1.0.0', 'UPD_CACHE_S': 600,
     'upd_cache': [None, None], 'manifest': [None], 'mono_s': iter(range(0, 10 ** 6, 100)).__next__,
     'with_room': lambda f, *a: f(*a)}
exec(compile(ast.Module(keep, []), 'core.py', 'exec'), g)
fake = types.ModuleType('updater')
fake.check = lambda v: {'current': v, 'latest': '1.0.1', 'manifest': {'version': '1.0.1'}}
sys.modules['updater'] = fake
r = g['update_check'](True)
ok(r.get('latest') == '1.0.1' and g['manifest'][0] == {'version': '1.0.1'} and 'updater' not in sys.modules,
   'a check: its answer and manifest kept, updater.py let go')


def bad(v):
    raise OSError('no network')


fake.check = bad
sys.modules['updater'] = fake
r = g['update_check'](True)
ok('error' in r and g['manifest'][0] is None and 'updater' not in sys.modules, 'a failed check: let go too')

# every other way in lets it go
ug = ast.get_source_segment(core, fn(core, 'update_guard'))
ok(ug.count('updater_done()') == 3 and ug.index('with_room(_commit)') < ug.rindex('updater_done()'),
   "the guard after an update: let go after tidying (nothing pending) and after confirming")
ok('rollback.undo' in ug.split('updater_done()')[-1], '...a version put back restarts anyway (rollback.undo)')
ok('continue' in ug.split('commit err')[1].split('updater_done()\n                if not')[0],
   "short of memory to load it for the confirmation: tried again on the next pass, the guard never ends unconfirmed")
loop = ug.split('while mono_s() - t0 < 600')[0].split('updater_done()\n        return')[-1]
ok('import updater' not in loop and 'with_room(_commit)' in ug and 'import updater' in ast.get_source_segment(core, fn(core, '_commit')),
   'the guard loads it only to confirm, not for its 10 minutes of waiting (a check meanwhile would load a second copy, Codex)')
bi = ast.get_source_segment(core, fn(core, 'boot_install'))
ok(bi is not None and 'updater_done()' in bi.split('except Exception')[-1], 'an install tried after a restart that failed: let go')
ok(web.count('updater_done()') == 3 and "'updater_done'" in web.split('NAMES = (')[1].split(')')[0],
   'the Install button: let go when the version moved on, when already up to date, and when it failed (webreq.NAMES has it)')
ph = svc.split("with_room(price.hist_fetch, updater._get")[1].split('gc.collect()')[0]
ok("sys.modules.pop('updater', None)" in ph, "the price history's download (updater._get): let go after, failed or not")
ok('updater = None' in ph and ph.index('updater = None') < ph.index("sys.modules.pop('updater'"),
   "...and the never-ending price task's own name for it dropped too, so it is really freed (Codex)")
for name, src in (('core.py', core), ('webreq.py', web), ('services.py', svc)):
    top = [x for x in ast.parse(src).body if isinstance(x, ast.Import) and any(a.name == 'updater' for a in x.names)]
    ok(not top, name + ' never loads updater.py at the start')
print(('%d FAILED' % fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
