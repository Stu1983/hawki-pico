"""python3 tests/test_trial_counted.py - app._trial_counted (v1.3.201): main.py's rollback.boot_check counts each start of
a version not yet confirmed in upd.pending, and silently doesn't when the flash is full - so a version that hangs before
confirming itself restarted for ever (Codex 2026-12-08). A start that can't write a small file puts the old version back."""
import ast, os, sys, tempfile, types
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


tree = ast.parse(open(os.path.join(FW, 'app.py')).read())
fn = [x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name == '_trial_counted']
ok(len(fn) == 1, 'app.py has _trial_counted')
src = open(os.path.join(FW, 'app.py')).read()
ok(src.index('    _trial_counted()\n') < src.index("    _w = _take('upd.want')") < src.index('    import core'), 'called first at the start, before an install and before core')


class Reset(Exception):
    pass


def _rm(n):
    try:
        os.remove(n)
    except OSError:
        pass
    return not os.path.exists(n)


def run(boots, tc=None, fail=None, stage='installed', undo_ok=True, pending=True, jid='ab12'):
    # boots: what upd.pending says (rollback.boot_check's count, after this start's); tc: upd.tc as the last start left
    # it (a dict); fail: the errno a write of upd.tc raises
    log = []
    os.chdir(tempfile.mkdtemp())
    if pending:
        open('upd.pending', 'w').write(json.dumps({'stage': stage, 'boots': boots, 'id': jid}))
    if tc is not None:
        open('upd.tc', 'w').write(json.dumps(tc))
    real_open = open

    def fopen(n, mode='r', *a):
        if fail and n == 'upd.tc' and 'w' in mode:
            raise OSError(fail)
        return real_open(n, mode, *a)
    sys.modules['rollback'] = types.SimpleNamespace(undo=lambda why: log.append('undo: ' + why) or undo_ok)
    g = {'os': os, 'open': fopen, 'json': json, '_rm': _rm, '_planned': lambda: log.append('planned'),
         'machine': types.SimpleNamespace(reset=lambda: (_ for _ in ()).throw(Reset()))}
    exec(compile(ast.Module(fn, []), 'app.py', 'exec'), g)
    try:
        r = g['_trial_counted']()
    except Reset:
        r = 'reset'
    tcv = json.load(real_open('upd.tc')) if os.path.exists('upd.tc') else None
    return r, log, tcv


import json
r, log, tcv = run(0, tc={'id': 'ab12', 'b': 3, 'miss': 1}, pending=False)
ok(r is True and not log and tcv is None, 'nothing on trial: its note cleared')
r, log, tcv = run(1)
ok(r is True and not log and tcv == {'id': 'ab12', 'b': 1, 'miss': 0}, "a trial's first start: noted")
r, log, tcv = run(2, tc={'id': 'ab12', 'b': 1, 'miss': 0})
ok(r is True and not log and tcv['miss'] == 0, '...the next, the count moved on: fine')
r, log, tcv = run(1, tc={'id': 'ab12', 'b': 1, 'miss': 0})
ok(r is True and not log and tcv['miss'] == 1, "one start the journal didn't count (a moment's error in boot_check): carries on (it rolled a good version back, Codex)")
r, log, tcv = run(2, tc={'id': 'ab12', 'b': 1, 'miss': 1})
ok(r is True and tcv['miss'] == 0, '...counted again after it: the miss forgotten')
r, log, tcv = run(1, tc={'id': 'ab12', 'b': 1, 'miss': 1})
ok(r == 'reset' and 'not being counted (the update journal stuck at 1)' in log[0] and log[1] == 'planned' and tcv is None,
   "two starts running not counted (its rewrite failing: a full flash): the old version back (it restarted for ever, Codex) (%s)" % log)
r, log, tcv = run(1, tc={'id': 'zz99', 'b': 3, 'miss': 1})
ok(r is True and not log and tcv == {'id': 'ab12', 'b': 1, 'miss': 0}, "a note left by another install (a rollback by main.py, an older version's install): this one's first start (Codex: a healthy version rolled back)")
for tc in ({'id': None, 'b': 3, 'miss': 1}, {'id': None, 'b': 1, 'miss': 1}, None):
    r, log, tcv = run(1, tc=tc, jid=None)
    ok(r is True and not log, "an install from before ids (by v1.3.200's updater): never used as evidence - a note left from another id-less trial can't be told apart (Codex) (%s)" % tc)
r, log, tcv = run(0, fail=28)
ok(r == 'reset' and 'flash is full' in log[0], "upd.tc can't be written for a full flash: the old version back (%s)" % log)
for e in (5, 30, 21):  # EIO, EROFS, EISDIR
    r, log, tcv = run(1, fail=e)
    ok(r is True and not log, 'a write error other than a full flash (%d): carries on' % e)
r, log, tcv = run(1, tc={'id': 'ab12', 'b': 1, 'miss': 1}, undo_ok=False)
ok(r is False and len(log) == 1, "the rollback not finished: no restart (main.py's next start tries again; restarting now would only loop)")
r, log, tcv = run(1, stage='undoing')
ok(r is True and not log, "a rollback under way: main.py's business")
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
