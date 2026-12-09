"""python3 tests/test_split.py - the modules split out of core.py (heat.py, services.py, alerting.py): every name they use is
theirs, imported, a builtin, or handed over by bind() from core.py; every name bind() takes exists in core.py, set
once at its top level (bound objects are the same objects only if core.py never replaces them); and core.py binds
each module only after all of those names exist."""
import ast, builtins, os, re, sys
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


core_src = open(os.path.join(FW, 'core.py')).read()
core = ast.parse(core_src)


def top_names(tree):
    d = {}
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            d.setdefault(n.name, []).append(n.lineno)
        elif isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    d.setdefault(t.id, []).append(n.lineno)
                elif isinstance(t, ast.Tuple):
                    for e in t.elts:
                        if isinstance(e, ast.Name):
                            d.setdefault(e.id, []).append(n.lineno)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                d.setdefault((a.asname or a.name).split('.')[0], []).append(n.lineno)
    return d


core_top = top_names(core)
for mod in ('heat', 'services', 'alerting'):  # (alerting.py: the warnings, since v1.3.239)
    src = open(os.path.join(FW, mod + '.py')).read()
    t = ast.parse(src)
    m = re.search(r"def bind\(g\):\n    for k in (\(.*?\)):", src, re.S)
    bound = set(ast.literal_eval(m.group(1)))
    mine = set(top_names(t))
    # placeholders (x = None at the top, filled in by bind): theirs only if bind fills them, by its list or by name
    set_in_bind = set(re.findall(r"globals\(\)\['(\w+)'\] = ", src))
    holders = set()
    for n in t.body:
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and n.value.value is None:
            for x in ast.walk(n):
                if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                    holders.add(x.id)
    unfilled = sorted(holders - bound - set_in_bind)
    ok(not unfilled, '%s.py: every placeholder (x = None) is filled in by bind (%s)' % (mod, unfilled))
    mine -= holders
    local = set()
    for n in (y for f in t.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) for y in ast.walk(f)):  # (names made inside functions: arguments, assignments, loops, imports, handlers, comprehensions)
        if isinstance(n, ast.arg):
            local.add(n.arg)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            local.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            local |= {(a.asname or a.name).split('.')[0] for a in n.names}
        elif isinstance(n, ast.ExceptHandler) and n.name:
            local.add(n.name)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            local.add(n.name)
    used = {n.id for n in ast.walk(t) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    missing = sorted(used - mine - local - bound - set_in_bind - set(dir(builtins)))
    ok(not missing, '%s.py: every name it uses is its own, imported, a builtin or bound (%s)' % (mod, missing))
    absent = sorted(k for k in bound if k not in core_top)
    ok(not absent, '%s.py: every bound name exists at core.py\'s top level (%s)' % (mod, absent))
    again = sorted(k for k in bound if len(core_top.get(k, [])) > 1)
    ok(not again, '%s.py: none of them is set twice in core.py (%s)' % (mod, again))
    at = core_src.index('%s.bind(globals())' % mod)
    line = core_src.count('\n', 0, at) + 1
    late = sorted(k for k in bound if min(core_top.get(k, [10 ** 9])) > line)
    ok(not late, '%s.py: bound only after all of them exist in core.py (line %d; later: %s)' % (mod, line, late))
    imp = re.search(r'from %s import \(?(.*?)\)?\s*(#|\n)' % mod, core_src[at:], re.S)
    names = {x.strip() for x in re.sub(r'#.*', '', imp.group(1)).replace('\n', ' ').split(',') if x.strip()}
    ok(names and names <= mine, '%s.py: what core.py takes back from it exists there' % mod)
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
