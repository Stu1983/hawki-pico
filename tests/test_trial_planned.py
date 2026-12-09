"""python3 tests/test_trial_planned.py - v1.3.225: a planned restart while a new version is on trial gives back the start it
is about to use (core.trial_planned), so the Restart button pressed a few times in an update's first minutes no longer puts
a good version back (2026-12-09: v1.3.224 rolled back by three test restarts). Run with the real rollback.boot_check
(main.py, never over the air) and app.py's _trial_counted, start after start, as on the Pico."""
import ast, json, os, sys, tempfile, types
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware')
sys.path.insert(0, FW)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


def fns(path, names):
    tree = ast.parse(open(os.path.join(FW, path)).read())
    return [x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name in names
            or isinstance(x, ast.Assign) and any(getattr(t, 'id', '') in names for t in x.targets)]


class Reset(Exception):
    pass


def _rm(n):
    try:
        os.remove(n)
    except OSError:
        pass
    return not os.path.exists(n)


import rollback  # noqa: E402  (the real one: its _journal reads upd.pending in the working directory)

log = []
sys.modules['rollback'] = types.SimpleNamespace(undo=lambda why: log.append(why) or True)
ga = {'os': os, 'open': open, 'json': json, '_rm': _rm, '_planned': lambda: None,
      'machine': types.SimpleNamespace(reset=lambda: (_ for _ in ()).throw(Reset()))}
exec(compile(ast.Module(fns('app.py', ('_trial_counted',)), []), 'app.py', 'exec'), ga)
gc = {'os': os, 'open': open, 'json': json}
exec(compile(ast.Module(fns('core.py', ('trial_planned', 'TRIAL_PLANNED')), []), 'core.py', 'exec'), gc)
src = open(os.path.join(FW, 'core.py')).read()
rs = src[src.index('def restart():'):src.index('def note_clock')]
ok(rs.index('save_pending()') < rs.index('trial_planned()') < rs.index('machine.reset()'), 'every planned restart (core.restart) gives its start back, before resetting')


def trial(steps, boots=0):
    """steps: 'p' a start then a planned restart, 'u' a start then an unplanned one (power, watchdog), 'c' a start that
    confirms itself. The old version's restart that ends the install comes first (planned, boots 0). Returns what
    happened: 'rolled back: why' at the start it happened, else 'confirmed' / 'on trial'."""
    del log[:]
    os.chdir(tempfile.mkdtemp())
    open('upd.pending', 'w').write(json.dumps({'stage': 'installed', 'boots': boots, 'id': 'ab12', 'files': [], 'had': []}))
    gc['trial_planned']()  # (the old version's own restart, installing: not the new one's start)
    for i, s in enumerate(steps):
        why = rollback.boot_check()
        if why:
            return 'rolled back at start %d: %s' % (i + 1, why)
        try:
            ga['_trial_counted']()
        except Reset:
            return 'rolled back at start %d: %s' % (i + 1, log[-1])
        if s == 'c':
            os.remove('upd.pending')
            return 'confirmed'
        if s == 'p':
            gc['trial_planned']()
    return 'on trial'


ok(trial('ppp' + 'c') == 'confirmed', 'three Restarts in the trial, then it confirms itself: kept (rolled back before) (%s)' % trial('pppc'))
ok(trial('pp' * 3 + 'c') == 'confirmed', '...six: kept')
r = trial('p' * 12)
ok(r.startswith('rolled back at start 10') and 'restarted 3 times' in r, 'a version that restarts itself (planned) in a loop: still put back, after TRIAL_PLANNED more starts (%s)' % r)
r = trial('uuuu')
ok(r.startswith('rolled back at start 4') and 'restarted 3 times' in r, 'unplanned restarts (a crash, the watchdog): counted as before, 3 then the old version (%s)' % r)
r = trial('puuuu')
ok(r.startswith('rolled back at start 5'), '...one planned among them: only its own start given back, the 3 unplanned still put it back (%s)' % r)
ok(trial('pupuc') == 'confirmed', 'planned and unplanned mixed, two of each: kept (%s)' % trial('pupuc'))
os.chdir(tempfile.mkdtemp())
open('upd.pending', 'w').write(json.dumps({'stage': 'installed', 'boots': 0, 'id': 'ab12'}))
ok(gc['trial_planned']() is False and json.load(open('upd.pending'))['boots'] == 0, "the install's own restart (boots 0, the old version): nothing given back")
for st in ('swapping', 'undoing'):
    open('upd.pending', 'w').write(json.dumps({'stage': st, 'boots': 2, 'id': 'ab12'}))
    ok(gc['trial_planned']() is False and json.load(open('upd.pending'))['boots'] == 2, 'an install or a rollback cut off part-way (%s): left alone for main.py' % st)
open('upd.pending', 'w').write('{damaged')
ok(gc['trial_planned']() is False and open('upd.pending').read() == '{damaged', 'an unreadable journal: left as it is (main.py rolls back on it)')
os.remove('upd.pending')
ok(gc['trial_planned']() is False and not os.path.exists('upd.pending'), 'nothing on trial: nothing written')
open('upd.pending', 'w').write(json.dumps({'stage': 'installed', 'boots': 2, 'id': 'ab12'}))
open('upd.tc', 'w').write(json.dumps({'id': 'ab12', 'b': 2, 'miss': 0}))
gc['trial_planned']()
ok(json.load(open('upd.tc'))['b'] == 2 and json.load(open('upd.pending')) == {'stage': 'installed', 'boots': 1, 'id': 'ab12', 'planned': 1},
   'one file written, in one rename: boots down one, planned up one (their sum, which app.py watches, unchanged); upd.tc never touched')
ok("'upd.tc'" not in src[src.index('def trial_planned'):src.index('def restart():')], '...not even read (Codex: a read failing there rolled a good version back)')
for bad in (-1000000, 1e30, 6, '2', None):
    os.chdir(tempfile.mkdtemp())
    open('upd.pending', 'w').write(json.dumps({'stage': 'installed', 'boots': 2, 'id': 'ab12', 'planned': bad}))
    ok(gc['trial_planned']() is False and json.load(open('upd.pending'))['boots'] == 2, 'planned %r (not made by this): no start given back' % (bad,))
    open('upd.tc', 'w').write(json.dumps({'id': 'ab12', 'b': 1, 'miss': 0}))
    ga['_trial_counted']()
    tc = json.load(open('upd.tc'))
    ok(tc['b'] == (8 if bad == 6 else 2) and tc['miss'] == 0, '...and app.py counts boots alone with it (%s)' % tc)
# write failures (Codex): the two counts are lowered together or not at all
real_open = open
fail = {'tc': False, 'tmp': False}


def fopen(n, mode='r', *a):
    if 'w' in mode and (fail['tc'] and n == 'upd.tc' or fail['tmp'] and n == 'upd.tmp'):
        raise OSError(28)
    return real_open(n, mode, *a)


gc['open'] = fopen
fail['tc'] = True  # (any write of upd.tc failing at a planned restart: none is made now)
_tp = gc['trial_planned']
r = trial('ppc')
ok(r == 'confirmed', "(was) upd.tc can't be lowered at a planned restart: the journal's start not given back either, so app.py never sees the count stand still and the good version stays (rolled back at start 3 before) (%s)" % r)
fail['tc'] = False
fail['tmp'] = True  # (the journal can't be written at all: boot_check's own increment fails too)
rollback.open = fopen
r = trial('ppppp', boots=1)
ok('not being counted' in r, "the journal can't be written: app.py still sees it stand still and puts the old version back - upd.tc lowered at the restart is put back (Codex: hidden for 20 starts) (%s)" % r)
del rollback.open
fail['tmp'] = False
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
