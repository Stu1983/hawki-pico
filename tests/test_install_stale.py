"""python3 tests/test_install_stale.py - the install asked for, after its restart (app.install, v1.3.194): GitHub's CDN
can still give out main's manifest from before the release for up to 5 minutes (2026-12-07: the page saw 1.3.193, the
install after the restart read 1.3.192 and gave up). An older one is read again, 30 s apart, for that long; the one
asked for is installed; a newer one is never installed (nobody saw it); still older after 5 minutes: said why."""
import ast, json, os, sys, tempfile, types
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
sys.path.insert(0, FW)
import updater as U
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


os.chdir(tempfile.mkdtemp())
json.dump({'ssid': 'x', 'pw': 'y'}, open('config.json', 'w'))
src = open(os.path.join(FW, 'app.py')).read()
fn = [n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == 'install']
sleeps, left, installed, resets = [], [], [], []
served = []


def check(cur):
    v = served.pop(0) if len(served) > 1 else served[0]
    return {'manifest': {'version': v, 'files': {}, 'ref': 'v' + v}}


fake_up = types.SimpleNamespace(check=check, vtuple=U.vtuple, wanted=U.wanted, stale_said=U.stale_said, STALE_TRIES=U.STALE_TRIES,
                                STALE_GAP=U.STALE_GAP, tidy=lambda: None, install=lambda m, cur: installed.append(m['version']))
sys.modules['updater'] = fake_up
sys.modules['network'] = types.SimpleNamespace(STA_IF=0, WLAN=lambda i: types.SimpleNamespace(disconnect=lambda: None))
sys.modules['version'] = types.SimpleNamespace(VERSION='1.3.192')
g = {'json': json, 'gc': types.SimpleNamespace(collect=lambda: None), 'time': types.SimpleNamespace(sleep=sleeps.append),
     'machine': types.SimpleNamespace(reset=lambda: resets.append(1)), '_online': lambda cfg, wlan: None, '_oom': lambda ex: False,
     'OOM_WHY': 'oom', '_leave': lambda k, v: left.append((k, v)), '_planned': lambda: None, '_radio_off': lambda w: None, '_wd': [None, 7200, None], 'RADIO_OFF_WD_S': 10, '_trail': lambda c: None}
exec(compile(ast.Module(fn, []), 'app.py', 'exec'), g)


def run(seq):
    sleeps.clear(); left.clear(); installed.clear(); resets.clear()
    served[:] = seq
    g['install']({'v': '1.3.193', 'id': '1-2'})


run(['1.3.193'])
ok(installed == ['1.3.193'] and resets and not sleeps, 'the release asked for: installed at once, then restarted')
run(['1.3.192', '1.3.192', '1.3.193'])
ok(installed == ['1.3.193'] and resets and sleeps == [30, 30], "GitHub's old copy twice, then the release: read again 30 s apart, installed (%s)" % sleeps)
run(['1.3.194'])
ok(not installed and not resets and not sleeps and 'out now' in left[-1][1]['reason'], 'a newer one out: never installed, said so (%s)' % left[-1][1]['reason'])
run(['1.3.192'])
ok(not installed and not resets and len(sleeps) == U.STALE_TRIES - 1 and sum(sleeps) == 300 and 'still giving out version 1.3.192' in left[-1][1]['reason'],
   "still the old copy after 5 minutes: given up, said why (%d reads, %d s; %s)" % (len(sleeps) + 1, sum(sleeps), left[-1][1]['reason']))
ok(left[-1][1]['to'] == '1.3.193' and left[-1][1]['id'] == '1-2' and left[-1][1]['ok'] is False, '...for the page: which release, which ask')
run(['1.3.192', '1.3.194'])
ok(not installed and 'out now' in left[-1][1]['reason'], 'old copy, then a newer one still: not installed')
ok(U.wanted({'version': '1.3.193'}, '1.3.193') is True and U.wanted({'version': '1.3.9'}, '1.3.10') is False, 'versions compared as numbers (1.3.9 older than 1.3.10)')
csrc = open(os.path.join(FW, 'core.py')).read().split('async def boot_install(')[1].split('\nasync def ')[0]
ok('updater.wanted(m, v)' in csrc and 'await asyncio.sleep(updater.STALE_GAP)' in csrc, "core's boot_install the same (it doesn't block: asyncio.sleep)")
sys.exit(1 if fails else 0)
