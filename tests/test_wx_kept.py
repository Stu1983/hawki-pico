"""python3 tests/test_wx_kept.py - the weather isn't fetched again straight after every restart (services.py:
wx_kept_load / wx_kept_save, v1.3.112: each fetch is a ~9 s secure connection on the Pico)."""
import ast, json, os, sys, tempfile
src = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'services.py')).read()
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


def fresh():
    g = {'json': json, 'os': os, 'print': lambda *a: None, 'wx_state': {'done': None, 'fat': 0}}
    exec(compile(ast.Module([n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name in ('wx_kept_load', 'wx_kept_save')
                             or isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') == 'WX_KEPT'], []), 'services.py', 'exec'), g)
    return g


os.chdir(tempfile.mkdtemp())
NOW, TODAY = 1796500000, 9835
g = fresh()
g['wx_kept_load'](NOW, TODAY)
ok(g['wx_state'] == {'done': None, 'fat': 0}, 'nothing kept yet: both fetched, as a first start does')
g['wx_state'].update(done=TODAY, fat=NOW - 3600)
g['wx_kept_save']()
g = fresh()
g['wx_kept_load'](NOW, TODAY)
ok(g['wx_state'] == {'done': TODAY, 'fat': NOW - 3600}, "after a restart: today's history counts as done, the forecast as an hour old (neither fetched again)")
g = fresh()
g['wx_kept_load'](NOW + 86400, TODAY + 1)
ok(g['wx_state']['done'] == TODAY and g['wx_state']['fat'] == NOW - 3600, 'a restart the next day: yesterday\'s mark, so today\'s history is fetched; the forecast by its age')
json.dump({'done': TODAY + 5, 'fat': NOW + 99999}, open(g['WX_KEPT'], 'w'))
g = fresh()
g['wx_kept_load'](NOW, TODAY)
ok(g['wx_state'] == {'done': None, 'fat': 0}, 'marks from the future (the clock was wrong when they were kept): not believed')
for bad in ('not json', '[1, 2]', '{"done": "x", "fat": "y"}', '{"done": 3.5}'):
    open(g['WX_KEPT'], 'w').write(bad)
    g = fresh()
    g['wx_kept_load'](NOW, TODAY)
    ok(g['wx_state'] == {'done': None, 'fat': 0}, 'a damaged file (%s): nothing taken, no error' % bad)
g = fresh()
g['wx_state'].update(done=TODAY - 1, fat=NOW - 50)
json.dump({'done': TODAY, 'fat': NOW - 10}, open(g['WX_KEPT'], 'w'))
g['wx_kept_load'](NOW, TODAY)
ok(g['wx_state'] == {'done': TODAY - 1, 'fat': NOW - 50}, "what this run already knows is never replaced")
ok("weather.FWFILE, WX_KEPT):" in src and src.count('wx_kept_save()') == 3, 'a new location forgets the marks; kept after the history is up to date and after each forecast')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
