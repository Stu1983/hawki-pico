"""python3 tests/test_gz_pages.py - the big pages sent ready-compressed (v1.3.101): core.py's gz_of / send_page /
send_file as they are, and tools/release.py's build of the copies."""
import ast, asyncio, gzip, os, shutil, sys, tempfile
ROOT = os.path.join(os.path.dirname(__file__), '..')
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import release as R
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


src = open(os.path.join(ROOT, 'firmware', 'core.py')).read()
src += '\n' + open(os.path.join(ROOT, 'firmware', 'webreq.py')).read()  # (and the request handler: webreq.py since v1.3.107)
keep = [x for x in ast.parse(src).body if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)) and x.name in ('gz_of', 'drop_pages', 'send_page', 'send_file', 'takes_gzip', '_conn', '_rd', 'drained')]
g = {'os': os, 'asyncio': asyncio, 'VERSION': '9.9.9', 'SEND_CHUNK': 4096, 'gc': __import__('gc'), 'PAGES': ('ui.html', 'hist.html', 'common.js.html')}
exec(compile(ast.Module(keep, []), 'core.py', 'exec'), g)


class W:
    def __init__(self):
        self.b = b''

    def write(self, x):
        self.b += x

    async def drain(self):
        pass

    def parts(self):
        h, _, body = self.b.partition(b'\r\n\r\n')
        return h.decode(), body


def get(name, inm='', gz=False):
    w = W()
    asyncio.run(g['send_page'](w, name, 'text/html; charset=utf-8', inm, gz))
    return w.parts()


d = tempfile.mkdtemp()
os.chdir(d)
page = ('<!doctype html><title>t</title>' + 'some page text, again and again. ' * 4000).encode()
open('ui.html', 'wb').write(page)
h, body = get('ui.html', gz=True)
ok('Content-Encoding' not in h and body == page, 'no compressed copy (a page put on by hand): the page as it is')
open('ui.gz.html', 'wb').write(R.gz_bytes(page))
h, body = get('ui.html', gz=True)
ok('Content-Encoding: gzip' in h and 'Vary: Accept-Encoding' in h and gzip.decompress(body) == page and len(body) < len(page) // 3
   and 'Content-Length: %d' % len(body) in h, 'a browser that takes gzip: the compressed copy, a third of the size or less (%d of %d)' % (len(body), len(page)))
tz = [x for x in h.split('\r\n') if x.startswith('ETag')][0].split(': ')[1]
h2, body2 = get('ui.html')
ok('Content-Encoding: gzip' in h2 and body2 == body, 'v1.3.153: one that did not say it takes gzip gets the copy too (every browser does; the plain page is not kept)')
h3, body3 = get('ui.html', inm=tz, gz=True)
ok(h3.startswith('HTTP/1.0 304') and body3 == b'', 'asked again with its tag: a 304, nothing sent')
open('ui.html', 'wb').write(page[:1000])
h, body = get('ui.html', gz=True)
ok('Content-Encoding: gzip' in h and gzip.decompress(body) == page, "an older release's plain page left beside the copy (releases ship only the copy since v1.3.153): the copy goes, never the old page")
open('ui.html', 'wb').write(page)
open('upd.pending', 'w').write('{}')
g['update_info'] = lambda fresh=False: {'pending': os.path.exists('upd.pending')}
ok("rm(name[:-5] + '.gz.html')" in src and src.index("rm(name[:-5] + '.gz.html')") < src.index("if name.endswith('.py'):  # a module put on by hand"),
   'a page put on by maintenance: its compressed copy removed')
tg = g['takes_gzip']
ok(tg(b' gzip, deflate, br') and tg(b'br;q=1.0, gzip;q=0.8, *;q=0.1') and tg(b'x-gzip') and not tg(b'gzip;q=0, identity') and not tg(b'gzip;q=0.0')
   and not tg(b'identity') and not tg(b'') and not tg(b'gzip;q=x') and not tg(b'br, deflate'), 'Accept-Encoding: gzip when named and not refused (q=0)')
ok(src.count(", inm, gz)") == 3, 'the dashboard, the history/heating page and common.js all take it')
# the release's copies: built from the pages as they are, the same bytes every time, in the manifest's file names
fw = os.path.join(d, 'fw')
os.mkdir(fw)
for n in R.GZ_PAGES:
    shutil.copy(os.path.join(ROOT, 'firmware', n), fw)
ok(R.gz_stale(fw) == list(R.GZ_PAGES), 'no copies yet: all stale')
R.build_gz(fw)
a = dict((n, open(os.path.join(fw, n[:-5] + '.gz.html'), 'rb').read()) for n in R.GZ_PAGES)
R.build_gz(fw)
ok(R.gz_stale(fw) == [] and all(open(os.path.join(fw, n[:-5] + '.gz.html'), 'rb').read() == a[n] for n in R.GZ_PAGES)
   and all(gzip.decompress(a[n]) == open(os.path.join(fw, n), 'rb').read() for n in R.GZ_PAGES), 'built: each unpacks to its page, the same bytes each build')
with open(os.path.join(fw, 'ui.html'), 'ab') as f:
    f.write(b' ')
ok(R.gz_stale(fw) == ['ui.html'], 'a page edited after: the release stops (its copy is stale)')
ok(all(n[:-5] + '.gz.html' not in ('ui.html', 'hist.html', 'common.js.html') and (n[:-5] + '.gz.html').endswith('.html') for n in R.GZ_PAGES), 'names every updater takes (.html)')
ok("n in KEEP or n in GZ_PAGES or" in open(os.path.join(ROOT, 'tools', 'release.py')).read(), 'the release signs only the copies of the big pages, never the pages themselves (v1.3.153)')
ok("drop_pages()\n                _ff[0] = None" in src[src.index('async def update_guard'):], 'update_guard: the free flash counted afresh once an update is confirmed (its backups gone: the state showed 892 KB with 1060 free)')
rs = open(os.path.join(ROOT, 'tools', 'release.py')).read()
ok("n not in KEEP and n not in GZ_PAGES and" in rs and "(its copy is not of it)" in rs, 'release.py --check: a tag that signs only the copies passes, and each copy must be of its page at the tag (Codex)')
shutil.rmtree(d)
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
