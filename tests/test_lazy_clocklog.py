"""python3 tests/test_lazy_clocklog.py - v1.3.177: clocklog.py (1.2 KB of the Pico's heap, measured) loaded for each use
(an hourly write per tank, the offsets once after a start) and let go straight after (core._Lazy)."""
import ast, os, sys, tempfile
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
sys.path.insert(0, FW)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


core = open(os.path.join(FW, 'core.py')).read()
g = {'sys': sys}
exec(compile(ast.Module([n for n in ast.parse(core).body if isinstance(n, ast.ClassDef) and n.name == '_Lazy'
                         or isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', None) == 'clocklog'], []), 'core.py', 'exec'), g)
sys.modules.pop('clocklog', None)
cl = g['clocklog']
os.chdir(tempfile.mkdtemp())
M, NOW = 'c0:04:56:c4:0c:71', 1796600000
ok('clocklog' not in sys.modules, 'not loaded at the start')
for i in range(60):  # 60 hourly readings: past CAP, so the trim runs too (a function calling its module's others)
    t = NOW - (59 - i) * 3600
    cl.add(M, t, t + 5, t - 100)
ok('clocklog' not in sys.modules, 'an hourly write loads it and lets it go')
r = cl.read(M)
ok(24 <= len(r) <= 48 and r[-1] == (NOW, NOW + 5, NOW - 100), 'written and trimmed as before: %d records' % len(r))
o = cl.offsets(M, NOW + 10)
ok(o and all(x == 105 for x in o) and 'clocklog' not in sys.modules, 'the offsets after a start: read, then let go (%d)' % len(o))
ok(cl.SIZE == 12, 'its constants through it too')
ok('\nimport clocklog\n' not in core and "clocklog = _Lazy('clocklog')" in core, 'core never loads it at the top')
sc = core.split('def save_clk(')[1].split('\n\n\n')[0]
ok('except MemoryError:' in sc and sc.count('clocklog.add(mac, at, heard, mts)') == 2 and 'gc.collect()' in sc and 'with_room' not in sc, 'short of memory loading it: collected and tried once more (Codex: a record lost at a restart); never with_room (it empties the nearby list)')
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
