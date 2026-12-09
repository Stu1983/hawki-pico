"""python3 tests/test_lazy_share.py - v1.3.172: share.py (4.1 KB of the Pico's heap, measured) loaded only while a
backup or a switch-on needs it, and let go after; pokeg (4.1 KB) let go after each Bluetooth session."""
import ast, os, sys
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
sys.path.insert(0, FW)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


src = open(os.path.join(FW, 'services.py')).read()
keep = [x for x in ast.parse(src).body if isinstance(x, (ast.ClassDef, ast.FunctionDef)) and x.name in ('_Share', 'share_done')
        or isinstance(x, ast.Assign) and getattr(x.targets[0], 'id', None) in ('SHARE_HOST', 'SHARE_FILE', 'SHARE_RFILE', 'share')]
g = {}
exec(compile(ast.Module(keep, []), 'services.py', 'exec'), g)
sys.modules.pop('share', None)
sh = g['share']
ok(sh.HOST == 'hawki-share.northcoast.workers.dev' and 'share' not in sys.modules, "the server's name (asked for by every state) without share.py loaded")
import share as real
sys.modules.pop('share', None)
ok(g['SHARE_HOST'] == real.HOST, "services' copy of the server's name is share.py's")
f = sh.new_id
ok('share' in sys.modules and callable(f) and len(f()) > 4, 'anything else: share.py loaded for it')
g['share_done']()
ok('share' not in sys.modules and len(f()) > 4, 'let go after (a function already taken still works)')
ok(sh.FILE == real.FILE and g['SHARE_FILE'] == real.FILE, 'its file name the same as share.py\'s')
sys.modules.pop('share', None)
ok(sh.RFILE == real.RFILE and 'share' not in sys.modules, 'the rooms\' upload file named without share.py loaded (v1.3.240), the same as share.py\'s')
sys.modules.pop('share', None)
_ = sh.FILE
ok('share' not in sys.modules, 'the clean-up naming its file never loads share.py (Codex: a second failing import there skipped share_done)')
ok('with_room(lambda *a: share.delete(*a)' in src and 'with_room(lambda *a: share.upload(*a)' in src, 'share.py loaded inside with_room: short of memory, room is made and it is tried again')
ok('with_room(lambda: share.build)' in src, '...for building the backup too')
g['share_done']()
core = open(os.path.join(FW, 'core.py')).read()
ok('\nimport share\n' not in core, 'core.py no longer loads share.py at the start')
body = src.split('async def _share_step(')[1].split('\nasync def ')[0]
ok(body.rstrip().endswith('share_done()') or 'share_done()' in body.split('finally:')[-1], 'a backup step lets it go when done, whatever happened (finally)')
ok("share_done()" in src.split('def set_share(')[1].split('\ndef ')[0], 'switching on (a new id and key) lets it go after')
gt = core.split('async def gatt_turn(')[1].split('\nasync def ')[0]
ok("sys.modules.pop('pokeg', None)" in gt.split('finally:')[1], "a Bluetooth session's code (pokeg) let go after each session, whatever happened")
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
