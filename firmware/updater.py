"""Updates from GitHub (runs on MicroPython; also on CPython for the tests).

A release is one tagged commit (vX.Y.Z) holding firmware/* and manifest.json:
  {"signed": {"body": "<JSON text>", "sig": "<hex RSA signature of body>"}, ...}
body = {"version", "ref" (the tag), "notes", "files": {name: [sha256, size]}}.
The Pico reads manifest.json from main, CHECKS THE SIGNATURE against the public key below
(the private key never leaves the maintainer's machine), then downloads each listed file from
the tag over HTTPS (certificate checked against ca.pem) and checks its SHA-256 against the
signed body. So neither a hijacked GitHub account nor a tampered download can produce an
update a Pico will install. Top-level version/files fields are for 1.0.x Picos only and are
never trusted here.

Install is journalled: upd.pending (stage "swapping") is written BEFORE any file is replaced,
so a power cut part-way is undone at the next boot (main.py -> rollback.undo). Only the person
at the web page (with the PIN) can start an install; nothing updates by itself.
"""
import gc, json, os, socket, ssl, time
try:
    import tlsres
except ImportError:  # (the updater must work whatever else is on the flash: a missing helper never stops an install)
    class tlsres:
        free = staticmethod(gc.collect)
        ROOM = 0
        wrap = staticmethod(lambda ctx, s, h, room=0: ctx.wrap_socket(s, server_hostname=h))  # (handshake straight away, as before)
        ctx = staticmethod(lambda name, make: make())
try:
    import hashlib
except ImportError:
    import uhashlib as hashlib

REPO = 'Stu1983/hawki-pico'
HOST = 'raw.githubusercontent.com'
BRANCH = 'main'
# Release signing key (RSA-2048, e=65537, PKCS#1 v1.5 + SHA-256): public modulus.
PUB_N = int(
    '961278eef48b634563dcd464b5b42a88af95fbee268d95a86c8deba0935e2206'
    '05289ca6e1555d5d69a23d265591c1f0b131e700b1f75d73aa86f6ba8c7b84f1'
    '0c4ba2eca7c68ce03f8959ea6f7397c62d977ef6919019ca895a37952ed30d23'
    'fb15856b3053427533ad003c20086ce5981a28c2f46cb2bb54e67655e318d8c4'
    '5640fb0498d6b95cefa961af01c878d4ecca1c0b367eb199846fbfe43631ed64'
    '278d9342e9146007382f09c4e10332efde2ac034134abf9e6aad065345923801'
    '285ca8ef369a0e02846430c084c8acf4dac8885e347003a43fc0ca8dd44bd94a'
    '7e74a9d6d1d368fdd038e3b44ef29e499b542982417d76d6ebc7dc7a175e5301', 16)
PUB_E = 65537
# Files an update may never write: the boot path (boot.py runs before main.py!), recovery code
# and the user's data.
NEVER = ('boot.py', 'main.py', 'rescue.py', 'rollback.py', 'config.json', 'deliv.json')
_DI = bytes.fromhex('3031300d060960864801650304020105000420')  # DigestInfo prefix for SHA-256


def _hex(b):
    return ''.join('%02x' % x for x in b)


def verify(body, sig_hex):
    """True if sig_hex is the release key's signature over body (bytes)."""
    return verify_digest(hashlib.sha256(body).digest(), sig_hex)


def verify_digest(h, sig_hex):
    """True if sig_hex is the release key's signature over the bytes whose SHA-256 is h."""
    try:
        sig = bytes.fromhex(sig_hex)
    except (ValueError, TypeError):
        return False
    k = 256
    if len(sig) != k:
        return False
    s = int.from_bytes(sig, 'big')
    if s >= PUB_N:
        return False
    em = pow(s, PUB_E, PUB_N)
    want = b'\x00\x01' + b'\xff' * (k - 3 - len(_DI) - 32) + b'\x00' + _DI + h
    return em == int.from_bytes(want, 'big')


_CTX = [None, False]  # during an install (keep=True): one TLS context, ca.pem parsed once, for all its downloads


def _ctx():
    if _CTX[0] is not None:
        return _CTX[0]
    ctx = tlsres.ctx('ca.pem', _make_ctx)  # (made once and kept, shared with the app's other connections)
    if _CTX[1]:
        _CTX[0] = ctx
    return ctx


def _make_ctx():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.verify_mode = ssl.CERT_REQUIRED
    with open('ca.pem', 'rb') as f:
        ca = f.read()
    try:
        ctx.load_verify_locations(cadata=ca)  # MicroPython: PEM bytes
    except Exception:
        ctx.load_verify_locations(cadata=ca.decode())  # CPython wants PEM as str
    return ctx


def _oom(ex):
    return isinstance(ex, MemoryError) or isinstance(ex, OSError) and (getattr(ex, 'errno', None) == 12 or bool(ex.args and ex.args[0] == 12))


def _get(path, sink=None, limit=200000, load=None):
    """HTTPS GET https://HOST/path. Returns the body, or feeds it to sink(chunk) and returns its size.
    TLS needs one big unbroken block of memory: collect first, and try once more if it still ran out."""
    for attempt in (0, 1):
        gc.collect()
        try:
            return _get1(path, sink, limit, load=load) if load else _get1(path, sink, limit)
        except Exception as ex:
            if attempt or sink or not _oom(ex):  # (a file being written is retried by install(), from scratch)
                raise


def _within(s, raw, t0, deadline, what, cap=20):
    # a deadline for the whole fetch, not per read: each read may only wait for the time left (a server trickling
    # a byte now and then, or gone silent, held the Pico for 15 s per read)
    left = deadline - (time.time() - t0)
    if left <= 0:
        raise OSError(what + ' took too long')
    for o in (s, raw):  # (the TLS socket if it takes a timeout, else the one under it)
        try:
            o.settimeout(max(1, min(cap, left)))  # (and never longer than one read used to wait)
            return
        except Exception:
            pass


def _get1(path, sink, limit, deadline=120, load=None):
    # load: read the body as it arrives (load(rd) -> the value), never joined: the manifest (see check)
    t0 = time.time()
    ai = socket.getaddrinfo(HOST, 443, 0, socket.SOCK_STREAM)[0]
    s = socket.socket(ai[0], socket.SOCK_STREAM, ai[2])
    s.settimeout(20)
    try:
        s.connect(ai[-1])
        ctx = _ctx()
        raw, s = s, tlsres.wrap(ctx, s, HOST, tlsres.ROOM)  # (the memory held for TLS used if it runs short)
        req = 'GET %s HTTP/1.0\r\nHost: %s\r\nUser-Agent: hawki-pico\r\nConnection: close\r\n\r\n' % (path, HOST)
        (s.write if hasattr(s, 'write') else s.sendall)(req.encode())
        rd = s.read if hasattr(s, 'read') else s.recv
        buf = b''
        while b'\r\n\r\n' not in buf:
            _within(s, raw, t0, deadline, 'GitHub')
            c = rd(512)
            if not c:
                raise OSError('no reply')
            buf += c
            if len(buf) > 8192:
                raise OSError('bad reply')
        head, body = buf.split(b'\r\n\r\n', 1)
        status = int(head.split(b' ', 2)[1])
        if status != 200:
            raise OSError('GitHub said %d for %s' % (status, path))
        if load:
            got = [len(body)]

            def rd(n, first=[body]):
                if first[0]:  # (what came with the headers, first)
                    b, first[0] = first[0], b''
                    return b
                _within(s, raw, t0, deadline, 'GitHub')
                b = (s.read if hasattr(s, 'read') else s.recv)(n)
                got[0] += len(b)
                if got[0] > limit:
                    raise OSError('file too big')
                return b
            if got[0] > limit:
                raise OSError('file too big')
            return load(rd)
        out, n = [], 0
        while True:
            if body:
                n += len(body)
                if n > limit:
                    raise OSError('file too big')
                if sink:
                    sink(body)
                else:
                    out.append(body)
            _within(s, raw, t0, deadline, 'GitHub')
            body = rd(1024)
            if not body:
                break
        return n if sink else b''.join(out)
    finally:
        s.close()


def vtuple(v):
    return tuple(int(x) for x in str(v).lstrip('v').split('.'))


def ok_name(n):
    if n in NEVER or n.startswith('upd.') or '/' in n or '..' in n:
        return False
    if not (n.endswith('.py') or n.endswith('.html') or n.endswith('.pem')):
        return False
    return all(c.isalpha() or c.isdigit() or c in '_.' for c in n)


class _Hashed:
    # the signed body read as it arrived (_load_signed): what it decoded to, and the SHA-256 of exactly those bytes
    def __init__(self, value, digest):
        self.value, self.digest = value, digest


def parse(raw):
    """Signed manifest text (or the manifest already decoded: a dict) -> trusted body dict, or raise."""
    m = raw if isinstance(raw, dict) else json.loads(raw)
    s = m.get('signed') or {}
    body = s.get('body')
    if isinstance(body, _Hashed):  # (hashed and parsed as it arrived: never held whole)
        if not verify_digest(body.digest, s.get('sig')):
            raise ValueError('the release is not signed by the hawki-pico release key')
        b = body.value
        if not isinstance(b, dict):
            raise ValueError('bad manifest')
    elif not isinstance(body, str) or not verify(body.encode(), s.get('sig')):
        raise ValueError('the release is not signed by the hawki-pico release key')
    else:
        b = json.loads(body)
    vtuple(b['version'])
    for n, v in b['files'].items():
        if not ok_name(n):
            raise ValueError('release lists a file it may not replace: %s' % n)
        if len(v) != 2 or len(v[0]) != 64 or not 0 < int(v[1]) <= 200000:
            raise ValueError('bad entry for %s' % n)
    return b


def _load_signed(rd):
    # the manifest read as it arrives, keeping only its signed part: the readable copy of the file list beside it (half
    # the file) is never built, nor the reply joined into one block (v1.3.72). The signed body (5 KB of escaped JSON)
    # is hashed and parsed as it's decoded, never built as one string (v1.3.74: measured on the Pico, that string was
    # the one allocation too big for its memory, and update checks failed). The signature is then checked against
    # the hash of exactly the bytes that were parsed. Without jsonstream.py (the updater must work whatever else is
    # on the flash): read whole, as before.
    try:
        import jsonstream
    except ImportError:
        b = []
        while True:
            c = rd(1024)
            if not c:
                break
            b.append(c)
        return json.loads(b''.join(b))
    def body(rd2):
        h = hashlib.sha256()

        def hrd(n):
            b = rd2(n)
            if b:
                h.update(b)
            return b
        v = jsonstream.load(hrd, b'', None, (), True)  # (to the string's end: every byte of it hashed)
        return _Hashed(v, h.digest())
    return jsonstream.load(rd, b'', (('signed',),), (), True, {('signed', 'body'): body})


STALE_TRIES, STALE_GAP = 11, 30  # (GitHub's CDN keeps main's files 5 minutes: read again for that long, 30 s apart)


def wanted(m, v):
    """The manifest just read against the release asked for (v): True when it is that one; False when it's an older one -
    GitHub's CDN still giving out its copy from before the release (up to 5 minutes; a query string doesn't get round
    it, tried 2026-12-07): read again a little later; OSError when a newer one is out (never install a release nobody
    saw)."""
    if m['version'] == v:
        return True
    if vtuple(m['version']) < vtuple(v):
        return False
    raise OSError('version %s is out now: check for updates again' % m['version'])


def stale_said(m):
    return 'GitHub was still giving out version %s 5 minutes after: try again in a few minutes' % m['version']


def check(current):
    m = parse(_get('/%s/%s/manifest.json' % (REPO, BRANCH), limit=20000, load=_load_signed))
    return {'current': current, 'latest': m['version'], 'notes': m.get('notes', ''),
            'newer': vtuple(m['version']) > vtuple(current), 'verified': True, 'manifest': m}


def _rm(n):
    try:
        os.remove(n)
    except OSError:
        pass


def _exists(n):
    try:
        os.stat(n)
        return True
    except OSError:
        return False


def _same(n, sha, size):
    # is the file on the Pico already this one? (most files don't change from one release to the next). A ready-built
    # module's X.mpy.html is deleted once app.py has copied it to b/X.mpy (the same bytes): that copy counts as it
    if n.endswith('.mpy.html') and not _exists(n):
        return _same('b/' + n[:-9] + '.mpy', sha, size)
    try:
        if os.stat(n)[6] != size:
            return False
        h = hashlib.sha256()
        with open(n, 'rb') as f:
            while True:
                b = f.read(1024)
                if not b:
                    break
                h.update(b)
        return _hex(h.digest()) == sha
    except OSError:
        return False


def _gone(n):
    # n isn't there: True only when the flash says so (ENOENT); any other error raised - a moment's read error must never
    # look like a missing file, which rolls back a good version (Codex 2026-12-08: commit's whole-install check)
    try:
        os.stat(n)
        return False
    except OSError as ex:
        if ex.args and ex.args[0] == 2:
            return True
        raise


def install(m, current):
    """m must come from parse()/check(). Downloads + verifies the files that changed, then swaps them in."""
    for n in m['files']:
        if not ok_name(n):
            raise ValueError('refusing to write %s' % n)
    if _exists('upd.pending'):
        raise OSError('the last update is still being confirmed: try again in a few minutes')
    import rollback  # main.py/rollback.py never come over the air: make sure they can undo THIS kind of install
    try:
        boot_ok = b'why = rollback.boot_check()' in open('main.py', 'rb').read()
    except OSError:
        boot_ok = False
    if not hasattr(rollback, 'boot_check') or not boot_ok:
        raise OSError('this Pico needs its start-up files (main.py, rollback.py) updated over USB first: run tools/install.sh')
    # only what changed is downloaded, journalled and swapped (v1.2.52 -> 1.2.53 changed 4 of 17 files)
    files = {n: v for n, v in m['files'].items() if not _same(n, v[0], v[1])}
    # room for: each file as it comes down (X.new), and at the next start a changed built module copied into b/; the old
    # files become the backups by a rename, which takes no room (it was counted twice before v1.3.58: 1.3.57 was refused
    # with 964 KB free though it needed about 640 KB)
    cp = sum(v[1] for n, v in m['files'].items() if n.endswith('.mpy.html') and not _same('b/' + n[:-9] + '.mpy', v[0], v[1]))
    need = sum(v[1] for v in files.values()) + cp + 40000  # (cp: every built module whose b/ copy isn't this one yet)
    st = os.statvfs('/')
    if st[0] * st[3] < need:
        raise OSError('not enough flash for the update')
    _CTX[0], _CTX[1] = None, True
    try:
        for n, (sha, size) in files.items():
            for attempt in (0, 1):  # out of memory part-way: collect and start this file again, once
                h = hashlib.sha256()
                try:
                    with open(n + '.new', 'wb') as f:
                        def sink(c):
                            h.update(c)
                            f.write(c)
                        got = _get('/%s/%s/firmware/%s' % (REPO, m['ref'], n), sink, size + 1)
                    break
                except Exception as ex:
                    if attempt or not _oom(ex):
                        raise
                    _CTX[0] = None  # (a fresh TLS context for the retry: the old one may be left unusable)
            if got != size or _hex(h.digest()) != sha:
                raise ValueError('%s did not match the release (download damaged?)' % n)
    except Exception:
        for n in files:
            _rm(n + '.new')
        raise
    finally:
        _CTX[0], _CTX[1] = None, False  # (not kept in memory after the install)
    # everything downloaded and verified. Journal first, then swap.
    for n in m['files']:  # (every file in the release, skipped ones too: an old .bak left by a power cut must never
        _rm(n + '.bak')   # be 'restored' over a current file by a rollback that can't read its journal)
    had = [n for n in files if _exists(n)]
    _rm('upd.tc')  # (app.py's count of a trial's starts: this one's from nothing)
    # a built module's X.mpy.html goes once app.py has copied it to b/X.mpy: that copy is the old version's, and it was
    # overwritten by the new one at the next start, so a rollback ran the old version from source (all of core.py
    # compiled on the Pico) - moved to X.mpy.html.bak, it comes back as X.mpy.html, which app.py copies in again (Codex)
    bm = [n for n in files if n.endswith('.mpy.html') and n not in had and _exists('b/' + n[:-9] + '.mpy')]
    had += bm
    j = {'from': current, 'to': m['version'], 'files': list(files), 'had': had, 'stage': 'swapping', 'boots': 0,
         'id': ''.join('%02x' % c for c in os.urandom(4))}  # (this install's own: app.py's count of its starts, upd.tc, is
                                                            # never one left from another - rollback.py keeps every key)
    try:
        with open('upd.tmp', 'w') as f:
            json.dump(j, f)
        os.rename('upd.tmp', 'upd.pending')
    except Exception:  # (flash full?) nothing was replaced: leave no downloads behind
        for n in files:
            _rm(n + '.new')
        _rm('upd.tmp')
        raise
    try:
        for n in files:
            if n in bm:
                os.rename('b/' + n[:-9] + '.mpy', n + '.bak')
            elif n in had:
                os.rename(n, n + '.bak')
            os.rename(n + '.new', n)
        j['stage'] = 'installed'
        with open('upd.tmp', 'w') as f:
            json.dump(j, f)
        os.rename('upd.tmp', 'upd.pending')
    except Exception as ex:  # e.g. flash full: put everything back now (a power cut is handled at boot)
        rollback.undo('install failed while replacing files: %r' % ex)
        _rm('upd.tmp')
        raise
    finally:
        try:
            tlsres.forget()  # (a new ca.pem in this release, or the old one back: the next connection reads it again)
        except AttributeError:
            pass  # (the fallback without tlsres.py has nothing to forget)
    return m['version']


BAD = object()


def _journal():
    """upd.pending as a dict, None if there is none, or BAD (unreadable). (Here too, not only in rollback.py:
    an older rollback.py, which never comes over the air, can't read a damaged one.)"""
    try:
        f = open('upd.pending')
    except OSError:
        return None
    try:
        with f:
            p = json.load(f)
    except Exception:
        return BAD
    return p if isinstance(p, dict) else BAD


def commit():
    """The new version is running fine: forget the backups. Removing upd.pending is the commit point: cut off
    before it, nothing is lost (a rollback still has every backup); after it, a left-over .bak is harmless
    (install() clears them first). An unreadable upd.pending is cleared the same way."""
    p = _journal()
    if p is None:
        return None
    if p is BAD:
        p = {'had': [n[:-4] for n in os.listdir() if n.endswith('.bak') and ok_name(n[:-4])]}
    elif p.get('stage') != 'installed':
        return None  # never confirm a half-finished install, or a rollback under way
    else:
        bad = [n for n in p.get('had', []) if _gone(n + '.bak')] + [n for n in p.get('files', []) if _gone(n) and not (
            n.endswith('.mpy.html') and not _gone('b/' + n[:-9] + '.mpy'))]
        if bad:  # (a rollback that began and was cut off, its 'undoing' never written: old and new files mixed - confirmed,
            return {'undo': 'the old version was only partly put back (%s): finishing it' % ', '.join(bad[:4])}  # every backup went, Codex)
    try:
        os.remove('upd.pending')
    except OSError:
        return None  # still there: keep every backup
    _rm('upd.tc')  # (app.py's own count of the trial's starts: the next install's starts from nothing)
    for n in p.get('had', []):
        _rm(n + '.bak')
    try:
        with open('upd.last', 'w') as f:
            json.dump({'ok': True, 'from': p.get('from'), 'to': p.get('to')}, f)
    except OSError:
        pass
    return p


def tidy():
    """At start, with no update pending: remove what a power cut during a download left (*.new, upd.tmp)."""
    try:
        os.stat('upd.pending')
        return
    except OSError:
        pass
    for n in os.listdir():
        if n == 'upd.tmp' or n.endswith('.new') and ok_name(n[:-4]):
            _rm(n)
