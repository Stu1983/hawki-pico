"""python3 tests/test_stamps_ahead.py - v1.3.156: the data stamps worked out ahead (core.stamp_task), so the first state
after a minute without one doesn't pay ~210 ms of file stats; never older than STAMP_S."""
import ast, asyncio, os
SRC = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'core.py')).read()
tree = ast.parse(SRC)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += not c


class Stop(Exception):
    pass


clock, made, naps = [1000], [0], []


async def nap(s):
    naps.append(s)
    clock[0] += s
    if len(naps) > 3:
        raise Stop


def fstamp(n):
    made[0] += 1
    return '%x' % made[0]


g = {'asyncio': type('a', (), {'sleep': staticmethod(nap)}), 'mono_s': lambda: clock[0], 'fstamp': fstamp,
     'cfg': {'tanks': {}}, 'conns': [0], 'hist_name': lambda m: m, 'binascii': __import__('binascii'), 'json': __import__('json'), 'BOOT': 1}
import types
for k, names in (('weather', ('FILE', 'FFILE', 'WFILE', 'FWFILE')), ('boiler', ('FILE', 'HFILE')), ('price', ('FILE', 'HFILE')),
                 ('tado', ('HFILE', 'RFILE', 'OFILE', 'KFILE', 'SCHED', 'SFILE'))):
    g[k] = types.SimpleNamespace(**{n: n for n in names})
g['tado'].QGEN = [0]
exec(compile(ast.Module([n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in ('data_stamps', 'stamp_task')
                         or isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') in ('STAMP_S', '_stamps')], []), 'core.py', 'exec'), g)
try:
    asyncio.run(g['stamp_task']())
except Stop:
    pass
per = made[0] // 3
ok(per > 10 and made[0] == 3 * per and all(s == g['STAMP_S'] - 10 for s in naps), 'worked out afresh every STAMP_S - 10 s (%d stats each)' % per)
ok(g['_stamps'][0] == clock[0] - naps[-1], '...the last at the time it ran')
before = made[0]
clock[0] = g['_stamps'][0] + g['STAMP_S'] - 1
g['data_stamps']()
ok(made[0] == before, 'a state in between: the stamps worked out ahead are used, no file stats')
made[0], naps[:] = 0, []
g['conns'][0] = 1
try:
    asyncio.run(g['stamp_task']())
except Stop:
    pass
ok(made[0] == 0 and naps == [g['STAMP_S'] - 10, 1, 1, 1], 'a connection open (a page being sent): not worked out then (it would hold the page up 210 ms)')
g['conns'][0] = 0
ok("(stamp_task, 'stamps')" in SRC, 'started with the other tasks (kept going by keep)')
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
