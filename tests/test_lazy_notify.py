"""python3 tests/test_lazy_notify.py - v1.3.173: notify.py (3.4 KB of the Pico's heap, measured) loaded only to send an
alert or check its settings; which channels are set up (every state, every reading) answered without it."""
import ast, os, sys
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
sys.path.insert(0, FW)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


core = open(os.path.join(FW, 'core.py')).read() + '\n' + open(os.path.join(FW, 'alerting.py')).read()  # (the warnings: alerting.py since v1.3.239)
keep = [x for x in ast.parse(core).body if isinstance(x, (ast.ClassDef, ast.FunctionDef)) and x.name in ('_Notify', 'notify_done')
        or isinstance(x, ast.Assign) and getattr(x.targets[0], 'id', None) == 'notify']
g = {'sys': sys}
exec(compile(ast.Module(keep, []), 'core.py', 'exec'), g)
sys.modules.pop('notify', None)
nt = g['notify']
cases = [None, {}, {'po_user': 'u'}, {'po_user': 'u', 'po_token': 't'}, {'ntfy_topic': 'x'}, {'po_user': 'u', 'po_token': 't', 'ntfy_topic': 'x'}, {'po_token': 't', 'ntfy_topic': ''}]
got = [nt.channels(c) for c in cases]
ok('notify' not in sys.modules, 'which channels are set up: answered without notify.py loaded')
import notify as real
ok(got == [real.channels(c) for c in cases], "the same answers as notify.channels for every combination (%s)" % got)
sys.modules.pop('notify', None)
ok(nt.oom is not None and 'notify' in sys.modules, 'anything else: notify.py loaded for it')
g['notify_done']()
ok('notify' not in sys.modules, 'notify_done lets it go')
sa = core.split('async def send_alert(')[1].split('\nasync def ')[0]
ok('notify_done()' in sa.split('finally:')[1], 'an alert lets it go when done, sent or not (finally), after its out-of-memory mark is read')
sn = core.split('def set_notify(')[1].split('\ndef ')[0]
ok('notify_done()' in sn.split('finally:')[1], 'saving the alert settings lets it go after, refused settings too (finally)')
sa2 = core.split('async def _send_alert(')[1].split('\nrecent = ')[0]
ok('except MemoryError' in sa2 and 'oom_hit = notify.oom[0]' in sa2 and 'if oom_hit:' in sa2, 'no room even to load notify.py: treated as a channel out of memory (the restart and replay still come)')
st = core[core.index('for _mk in (lambda: notify._ctx()'):][:600]
ok('notify_done()' in st and '\nimport notify\n' not in core, "at the start: its TLS context made (kept by tlsres), notify.py let go; no top-level import")
sv = open(os.path.join(FW, 'services.py')).read()
ok("sys.modules.pop('notify', None)" in sv.split('def share_done(')[1].split('\n\n')[0], 'a backup (share.py borrows its TLS context) lets it go too')
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
