"""python3 tests/test_lazy_unset.py - v1.3.176: unset.py (1.1 KB of the Pico's heap, measured) loaded only while there are
readings kept aside; core's _Unset knows from memory which tanks might have some."""
import ast, os, sys, tempfile
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
sys.path.insert(0, FW)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


core = open(os.path.join(FW, 'core.py')).read()
g = {'os': os, 'sys': sys}
exec(compile(ast.Module([n for n in ast.parse(core).body if isinstance(n, ast.ClassDef) and n.name == '_Unset'], []), 'core.py', 'exec'), g)
import unset as real
sys.modules.pop('unset', None)
A, B = 'c0:04:56:c4:0c:71', 'c6:76:1b:dc:39:1c'
os.chdir(tempfile.mkdtemp())
open(real.name(B), 'wb').write(b'\0' * 12)
open('u_x.txt', 'w').write('x')
U = g['_Unset']()
ok(U.name(A) == real.name(A) and U.name(B) == real.name(B), 'file names the same as unset.py\'s')
ok(U.have == {real.name(B)} and U.maybe(B) and not U.maybe(A), 'at the start: the u_*.bin files there (nothing else)')
ok('unset' not in sys.modules, '...known without loading unset.py')
U.add(A, 100, 0, 700, 3)
ok(U.maybe(A) and len(U.records(A)) == 1 and 'unset' not in sys.modules, 'a reading kept aside: known, readable, unset.py let go after')
U.clear(A)
ok(not U.maybe(A) and not os.path.exists(real.name(A)), 'cleared: gone from the file and from memory')
U.have.add(real.name(A))
ok(U.records(A) == [] and not U.maybe(A), 'a name too many heals itself: no readings found drops it (no loading every 10 s)')
os.remove(real.name(B))
ok(U.records(B) == [] and not U.maybe(B), '...and a file removed behind its back too')
ok(real.maybe(A) is False and (U.add(A, 1, 0, 1, 1) or True) and real.maybe(A) is True, 'unset.maybe (the tests\' real module) looks at the file')
import errno
U.have.add(real.name(B))
open(real.name(B), 'wb').write(b'\0' * 24)
ro = g['os']
g['os'] = type('o', (), {'stat': staticmethod(lambda n: (_ for _ in ()).throw(OSError(errno.EIO))), 'listdir': ro.listdir})
real_rec = real.records
real.records = lambda mac: []
import builtins
sys.modules['unset'] = real
_imp = builtins.__import__
builtins.__import__ = lambda n, *a, **k: real if n == 'unset' else _imp(n, *a, **k)
ok(U.records(B) == [] and U.maybe(B), 'a read that failed (Codex): kept, tried again next time')
builtins.__import__ = _imp
real.records = real_rec
g['os'] = ro
sys.modules.pop('unset', None)
ok(len(U.records(B)) == 2, '...and read once it works')
os.chdir(tempfile.mkdtemp())
g['os'] = type('o', (), {'listdir': staticmethod(lambda: (_ for _ in ()).throw(OSError(5)))})
U2 = g['_Unset']()
ok(U2.have is None and U2.maybe(A), 'the folder unreadable at the start: always looks (never loses readings)')
g['os'] = os
ok(not U2.maybe(A) and U2.have == set(), '...and lists it again next time, so it stops looking once it can (Codex)')
step = core.split('def unset_step(')[1].split('\n\n\n')[0]
ok('if not unset.maybe(mac):' in step and step.index('unset.maybe(mac)') < step.index('unset.records(mac)'), 'the recorder\'s 10 s step asks maybe() before reading')
ok('\nimport unset\n' not in core and '\nunset = _Unset()\n' in core, 'core never loads unset.py at the top')
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
