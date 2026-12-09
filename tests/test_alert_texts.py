"""python3 tests/test_alert_texts.py - what the phone is sent (v1.3.123): each fact on its own short line, and the
line breaks reach both channels (Pushover: form-encoded; ntfy: the body as it is)."""
import ast, os, sys
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
sys.path.insert(0, FW)
import notify
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


src = open(os.path.join(FW, 'core.py')).read() + '\n' + open(os.path.join(FW, 'alerting.py')).read()  # (the warnings: alerting.py since v1.3.239)
tree = ast.parse(src)
WANT = {'drop_check': 1, 'battery_check': 1, 'silent_check': 2, 'reorder_alert': 2}
found = {}
for fn in ast.walk(tree):
    if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        msgs = []
        for n in ast.walk(fn):
            if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod) and isinstance(n.left, ast.Constant) and isinstance(n.left.value, str):
                s = n.left.value
                if ' ' in s.strip() and ('\n' in s or s.endswith('.')) and len(s) > 25:
                    msgs.append(s)
        if msgs and ('send_alert' in ast.unparse(fn) or 'deliver(' in ast.unparse(fn) or fn.name == 'reorder_alert'):  # (v1.3.202: deliver)
            found[fn.name] = msgs
ok(set(found) >= set(k for k in WANT if k != 'drop_check') and sum(len(v) for v in found.values()) >= 6,
   'the alert messages found in core.py: %s' % dict((k, len(v)) for k, v in found.items()))
SAMPLE = {'%d': '1234', '%.0f': '12', '%.2f': '2.78', '%s': 'Tank by the shed'}
for name, msgs in sorted(found.items()):
    for s in msgs:
        t = s
        for k, v in SAMPLE.items():
            t = t.replace(k, v)
        lines = t.split('\n')
        ok(all(0 < len(x) <= 68 for x in lines), '%s: every line 68 characters or fewer (%s)' % (name, [len(x) for x in lines]))
        ok(all(x.endswith('.') and x[0].isupper() or x[0].isdigit() for x in lines), '%s: each line a sentence of its own: %r' % (name, lines))
        ok('  ' not in t and ' \n' not in t and '\n ' not in t, name + ': no stray spaces at the breaks')
ok('may be out of range' in src and 'or its clock stopped' in src, 'a cause not known is not stated as fact; the stopped-clock case is still named')
ok(notify._q('1 L left.\nYour reorder level') == '1%20L%20left.%0AYour%20reorder%20level', 'Pushover: the line break form-encoded (%0A)')
sent = []
notify._post = lambda host, path, body, headers: sent.append((host, body, headers))
res = notify.send({'ntfy_topic': 'abcdefgh12345678', 'po_user': 'u', 'po_token': 't'}, 'Tank: time to order oil', '200 L left.\nYour reorder level is 250 L.')
ok(res == {'pushover': 'ok', 'ntfy': 'ok'} and any(b == '200 L left.\nYour reorder level is 250 L.' for h, b, hd in sent)
   and any('message=200%20L%20left.%0AYour' in b for h, b, hd in sent), 'both channels get the message with its line break: %s' % res)
ok(all('\n' not in str(hd.get('Title', '')) for h, b, hd in sent), 'titles stay one line (a header)')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
