"""python3 tests/test_tlsfail_head.py - v1.3.159: tlsfail.txt (the heap map when a TLS set-up ran out of memory even
with the reserve let go) starts with when, how long up, and for which server."""
import os, sys, tempfile, types, time
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
sys.path.insert(0, FW)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += not c


time.ticks_ms = lambda: 3_600_500
sys.modules['micropython'] = types.SimpleNamespace(mem_info=lambda v=0: print('GC: total: 1, used: 1, free: 0'))
os.dupterm = lambda s, i=0: None
import tlsres
d = tempfile.mkdtemp()
os.chdir(d)
tlsres._dump('api.github.com', 42000, 'blocks let go')
head = open('tlsfail.txt').read().split('\n')[0]
ok(head.startswith('at ') and ' up 3600 s host api.github.com room 42000 after blocks let go; kept open 0; {' in head and "'freed'" in head and abs(int(head.split()[1]) - time.time()) < 5, 'headed by the time, the time up and the server: ' + head)
os.remove('tlsfail.txt')
tlsres._dump('other.host', 0)
ok(not os.path.exists('tlsfail.txt'), 'once per start only')
src = open(os.path.join(FW, 'tlsres.py')).read()
ok("_dump(host, room, 'blocks let go')" in src and "_dump(host, room, 'kept connection shut')" in src and '_dump()' not in src, 'both places that give up pass the server and their step on')
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
