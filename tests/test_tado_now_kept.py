"""python3 tests/test_tado_now_kept.py - each room's reading now (heat.py now_keep/now_load): kept on flash when tado
gives it, read back after a restart so the Rooms page has it while the first fetch waits (it showed "-" for a minute
or more after every restart, 2026-12-06); never shown when over NOW_KEEP_S old, nor from a damaged or huge file."""
import ast, json, os, sys, tempfile, time
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
src = open(os.path.join(FW, 'heat.py')).read()
keep = [x for x in ast.parse(src).body if isinstance(x, ast.FunctionDef) and x.name in ('now_keep', 'now_load')
        or isinstance(x, ast.Assign) and getattr(x.targets[0], 'id', '') in ('NOWF', 'NOW_KEEP_S', 'tado_st')]
ok(len(keep) == 5, 'heat.py has tado_st, NOWF, NOW_KEEP_S, now_keep, now_load')
clock = [1796570000]
g = {'json': json, 'os': os, 'time': type('t', (), {'time': staticmethod(lambda: clock[0])})}
exec(compile(ast.Module(body=keep, type_ignores=[]), 'heat.py', 'exec'), g)
os.chdir(tempfile.mkdtemp())
ROOMS = {'2': [17.3, 15, 1, 55], '7': [15.4, 15, 0, 60]}
g['now_keep']((clock[0], ROOMS))
ok(g['tado_st']['now'] == (clock[0], ROOMS) and os.path.exists('tadonow.json') and not os.path.exists('tadonow.json.tmp'), 'kept: in memory and on flash (written whole, then renamed)')
g['tado_st']['now'] = None  # (a restart)
clock[0] += 3600
g['now_load']()
ok(g['tado_st']['now'] == (clock[0] - 3600, ROOMS), 'an hour later after a restart: read back, with the time tado gave it')
g['tado_st']['now'] = None
clock[0] += 6 * 3600
g['now_load']()
ok(g['tado_st']['now'] is None, 'seven hours old: not shown as "now"')
g['now_keep']((clock[0], ROOMS))
g['tado_st']['now'] = None
clock[0] = 946684800 + 3600  # (the clock not set yet at a start)
g['now_load']()
ok(g['tado_st']['now'] is None, 'the clock not set yet: nothing (heat.py tries again a minute later)')
clock[0] = 1796570000 + 7 * 3600 + 60
g['now_load']()
ok(g['tado_st']['now'] is not None, '...and a minute later, the clock set: read back')
for bad, why in ((b'{"at": 1', 'cut short'), (b'[1796595000, [1, 2]]', 'rooms not a dict'), (b'["x", {}]', 'time not a number'),
                 (b'[1796595000, {"2": [' + b'1,' * 6000 + b'1]}]', 'over 8 KB'), (b'[1796595000, {"Bedroom": [19, 20, 0, 50]}]', 'keyed by a name, not a room id (Codex)')):
    with open('tadonow.json', 'wb') as f:
        f.write(bad)
    g['tado_st']['now'] = None
    try:
        g['now_load']()
        ok(g['tado_st']['now'] is None, 'a file %s: nothing shown, no error' % why)
    except Exception as ex:
        ok(False, 'a file %s: %r' % (why, ex))
os.remove('tadonow.json')
g['now_load']()
ok(g['tado_st']['now'] is None, 'no file: nothing')
os.mkdir('tadonow.json.tmp')  # (the write fails)
g['now_keep']((clock[0], ROOMS))
ok(g['tado_st']['now'] == (clock[0], ROOMS), 'flash write failing: still kept in memory, no error')
os.rmdir('tadonow.json.tmp')
ok(src.count('now_keep((int(time.time()), tado.now_parse(rooms)))') == 2 and "tado_st['now'] = (int(time.time())" not in src, 'both places that read the rooms now keep it')
i = src.index('async def tado_task():')
blk = src[i:i + 600]
ok('time.ticks_add(time.ticks_ms(), 60000)' in blk and blk.index("if not tried and time.time() > 1.7e9:") < blk.index('tried = True') < blk.index('now_load()') < blk.index('await asyncio.sleep(1)') and 'asyncio.sleep(60)' not in blk,
   'read back within a second of the clock being set, during the minute tado_task waits (it came only after the minute: seen on the Pico)')
H = open(os.path.join(FW, 'hist.html')).read()
ok("tiles2('r1S',[...(nw&&nw[0]!=null?[['Now'" in H and "]]:[]),['Asking the boiler'" in H, "the room's page: no Now tile at all when there is no reading (Stu)")
ok("(RN.at?'\\nas tado said at '" in H, '...and the tile always says when tado said it (one read back after a restart may be hours old: Codex)')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
