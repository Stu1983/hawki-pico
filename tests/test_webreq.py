"""python3 tests/test_webreq.py - webreq.py's serve1 borrows names from core.py (bind): the list must be complete, each
name must exist in core.py before the bind, and none may ever be set again there (serve1 would keep the old object)."""
import ast, builtins, os, sys
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


wsrc, csrc = open(os.path.join(FW, 'webreq.py')).read(), open(os.path.join(FW, 'core.py')).read()
wt, ct = ast.parse(wsrc), ast.parse(csrc)
g = {}
exec(compile(ast.Module([n for n in wt.body if isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') == 'NAMES'], []), 'webreq.py', 'exec'), g)
NAMES = g['NAMES']
mods = set()
for n in wt.body:
    if isinstance(n, ast.Import):
        mods.update((a.asname or a.name).split('.')[0] for a in n.names)
fn = [n for n in wt.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'serve1'][0]
loaded, assigned = set(), set()
for n in ast.walk(fn):
    if isinstance(n, ast.Name):
        (loaded if isinstance(n.ctx, ast.Load) else assigned).add(n.id)
    elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
        assigned.add(n.name)
    elif isinstance(n, ast.arg):
        assigned.add(n.arg)
    elif isinstance(n, (ast.Import, ast.ImportFrom)):
        assigned.update((a.asname or a.name).split('.')[0] for a in n.names)
    elif isinstance(n, ast.ExceptHandler) and n.name:
        assigned.add(n.name)
    elif isinstance(n, (ast.Global, ast.Nonlocal)):
        ok(False, 'serve1 declares %s global/nonlocal: it cannot set core.py\'s names from here' % n.names)
free = sorted(x for x in loaded if x not in assigned and not hasattr(builtins, x) and x not in mods)
ok(not [x for x in free if x not in NAMES], 'every name serve1 borrows is in NAMES (missing: %s)' % [x for x in free if x not in NAMES])
ok(len(set(NAMES)) == len(NAMES) and not [x for x in NAMES if x not in free and x != 'phased'], 'and nothing else is (%s)' % [x for x in NAMES if x not in free])
# in core.py: where each name is first set at module level (anywhere outside functions), and the bind's line
first, count, rebound = {}, {}, set()


def top(nodes):
    for n in nodes:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first.setdefault(n.name, n.lineno)
            count[n.name] = count.get(n.name, 0) + 1
            continue
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                k = (a.asname or a.name).split('.')[0]
                first.setdefault(k, n.lineno)
            continue
        if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            for x in ast.walk(n):
                if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                    first.setdefault(x.id, n.lineno)
                    count[x.id] = count.get(x.id, 0) + 1
            continue
        for part in ('body', 'orelse', 'finalbody', 'handlers'):
            top(getattr(n, part, []) or [])


top(ct.body)
for n in ast.walk(ct):
    if isinstance(n, ast.Global):
        rebound.update(n.names)
bind = [n.lineno for n in ct.body if isinstance(n, ast.Expr) and 'webreq.bind(globals())' in ast.unparse(n)]
ok(len(bind) == 1, 'core.py binds webreq once')
late = [k for k in NAMES if first.get(k, 10 ** 9) > bind[0]]
ok(not late, 'every borrowed name exists in core.py before the bind (not yet: %s)' % late)
again = [k for k in NAMES if k in rebound or (count.get(k, 0) > 1 and k != 'BOOT')]
ok(not again, 'none is ever set again in core.py (a function\'s `global`, or a second assignment): %s' % again)
ok('serve1 = phased(10, True)(webreq.serve1)' in csrc, "serve1 keeps its 'web request' mark")
# (since v1.3.153 the three big pages ship only as their compressed copies, X.gz.html, made by tools/release.py: the
# plain page is never sent, so it is the copy that must stay under the cap; v1.3.235: hist.html at 190 KB failed here
# though the update sends its 65 KB copy)
GZ_PAGES = ('ui.html', 'hist.html', 'common.js.html')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'tools'))
import release as _rel
ok(tuple(_rel.GZ_PAGES) == GZ_PAGES, 'the pages shipped compressed are the ones tools/release.py compresses')
big = dict((n, os.path.getsize(os.path.join(FW, n))) for n in os.listdir(FW) if n.endswith(('.py', '.html', '.pem')) and n not in GZ_PAGES and n not in [g[:-5] + '.gz.html' for g in GZ_PAGES])  # (.pem: the CA files ship too, Codex)
big.update((n[:-5] + '.gz.html', len(_rel.gz_bytes(open(os.path.join(FW, n), 'rb').read()))) for n in GZ_PAGES)
ok(max(big.values()) < 190000, 'every file an update sends is well under the 200 KB cap (largest: %s %d)' % max(big.items(), key=lambda x: x[1]))
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
