"""python3 tests/test_tlsres.py - the block held for TLS (tlsres.py), and that every place opening a TLS connection lets
it go just before (a new one that doesn't would get no hole on a Pico with its memory in pieces)."""
import os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import tlsres
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


ok(tlsres.take() and tlsres.held() and [len(b) for b in tlsres._blk] == [16736, 4448], 'taken: the two record buffers\' sizes, incoming first')
ok(tlsres.take() and tlsres.stats['taken'] == 1, 'taken again while held: nothing new')
tlsres.free()
ok(not tlsres.held() and tlsres.stats['freed'] == 1, 'let go')
tlsres.free()
ok(tlsres.stats['freed'] == 1, 'let go again: nothing to let go')
ok(tlsres.take() and tlsres.stats['taken'] == 2, 'taken back')
tlsres.free()
tlsres.opened()
ok(not tlsres.take() and not tlsres.held(), 'not taken back while a kept-open connection is open (its replies need the room)')
tlsres.closed()
ok(tlsres.take() and tlsres.held(), '...taken back once it is closed')
import json, subprocess, tempfile
d = tempfile.mkdtemp()
with open(os.path.join(d, 'tlsres.json'), 'w') as f:
    json.dump({'sizes': [21584]}, f)
out = subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, %r); import tlsres; print(tlsres.SIZES)' % os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')], cwd=d, capture_output=True, text=True).stdout.strip()
ok(out == '(21584,)', 'tlsres.json: other sizes to try, read at the start (%s)' % out)
with open(os.path.join(d, 'tlsres.json'), 'w') as f:
    f.write('{"sizes": ["x"]}')
out = subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, %r); import tlsres; print(tlsres.SIZES)' % os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')], cwd=d, capture_output=True, text=True).stdout.strip()
ok(out == '(16736, 4448)', '...a bad one ignored: the measured sizes')
fw = os.path.join(os.path.dirname(__file__), '..', 'firmware')
for n in sorted(os.listdir(fw)):
    if not n.endswith('.py'):
        continue
    src = open(os.path.join(fw, n)).read()
    for m in re.finditer(r'wrap_socket\(', src):
        before = src[max(0, m.start() - 400):m.start()]
        ok('tlsres.free()' in before.split('\n', 1)[-1] or 'tlsres.free()' in '\n'.join(before.split('\n')[-3:]),
           '%s line %d: the block let go just before its TLS connection' % (n, src.count('\n', 0, m.start()) + 1))
core = open(os.path.join(fw, 'core.py')).read()
ok(re.search(r'^import tlsres; tlsres\.take\(\)', core, re.M) and core.index('tlsres.take(') < core.index('import notify'),
   'core.py takes it first thing, before the rest is loaded')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
