"""python3 tests/test_lazy_netcfg.py - v1.3.175: netcfg.py (2.0 KB of the Pico's heap, measured) loaded only for the
trial read at the start and an address being set, and let go straight after; its names and tup answered in core."""
import ast, os, sys, json, tempfile
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
sys.path.insert(0, FW)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


core = open(os.path.join(FW, 'core.py')).read()
keep = [x for x in ast.parse(core).body if isinstance(x, ast.ClassDef) and x.name == '_Netcfg'
        or isinstance(x, ast.Assign) and getattr(x.targets[0], 'id', None) == 'netcfg']
g = {'sys': sys}
exec(compile(ast.Module(keep, []), 'core.py', 'exec'), g)
import netcfg as real
sys.modules.pop('netcfg', None)
nc = g['netcfg']
G = dict(ip='192.168.1.83', mask='255.255.255.0', gw='192.168.1.254', dns='1.1.1.1')
ok(nc.TRY == real.TRY and nc.TRIAL_SECS == real.TRIAL_SECS and nc.tup(G) == real.tup(G), 'its names and tup the same as netcfg.py\'s')
ok('netcfg' not in sys.modules, '...answered without loading it (tup: every Wi-Fi join)')
d = tempfile.mkdtemp()
f = os.path.join(d, 'net.try')
nc.write_try(G, 'abcdef0123456789', f)
ok('netcfg' not in sys.modules and os.path.exists(f), 'anything else: loaded for it and let go straight after (write_try)')
t = nc.take_try(f)
ok(t and t['ip'] == G['ip'] and t['k'] == 'abcdef0123456789' and 'netcfg' not in sys.modules, 'take_try works, let go after: %r' % t)
ok(nc.clean(dict(ip='192.168.1.83', gw='192.168.1.254'))['mask'] == '255.255.255.0', 'clean works through it (a function using its module\'s other functions)')
try:
    nc.clean(dict(ip='x'))
    ok(False, 'bad settings refused')
except ValueError:
    ok(True, 'bad settings refused as before')
ok('\nimport netcfg\n' not in core and "netcfg = _Netcfg()\nsys.modules.pop('netcfg', None)" in core, "core never loads it at the top, and lets go app.py's copy (fixed address)")
src = core.split('def _take_try():')[1].split('\nnet_trial')[0]
ok('except MemoryError' in src and 'os.remove(netcfg.TRY)' in src and core.count('net_trial = [_take_try()]') == 1, 'no room to load it at the start: starts on the saved settings, the trial dropped (never a failed start)')
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
