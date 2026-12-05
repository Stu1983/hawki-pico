"""dayblk.compact: one block a day, every block of a day merged wherever it sits (v1.3.89)."""
import os, sys, random, shutil, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import dayblk as D
import asyncio
C = lambda *a: asyncio.run(D.compact(*a))

fails = 0


def ok(c, what):
    global fails
    print(('ok   ' if c else 'FAIL ') + what)
    if not c:
        fails += 1


MAG, SIZE = b'HKX1', 3
d = tempfile.mkdtemp()
p = os.path.join(d, 'f.bin')
H = lambda day, k: D.hour_of(day, k)

# days written again out of order (a recount, an import): the copies merged, the last figures winning
rnd = random.Random(7)
want = {}
for rep in range(4):
    for day in rnd.sample(range(9000, 9040), 40):
        hrs = {}
        for k in rnd.sample(range(24), rnd.randint(1, 24)):
            b = bytes([rnd.randrange(256) for _ in range(SIZE)])
            hrs[H(day, k)] = b
            want[H(day, k)] = b
        D.append(p, MAG, SIZE, hrs)
before = D.read(p, MAG, SIZE)
ok(before == want, 'the file as written reads the last figures (%d hours)' % len(want))
n0 = os.path.getsize(p)
saved = C(p, MAG, SIZE)
bl = list(D.blocks(p, MAG, SIZE))
ok(D.read(p, MAG, SIZE) == want, 'compacted: every hour as before, the last figures winning')
ok([x[0] for x in bl] == sorted(set(x[0] for x in bl)) and len(bl) == 40, 'one block a day, the days in order (%d blocks)' % len(bl))
ok(saved == n0 - os.path.getsize(p) and os.path.getsize(p) == 4 + sum(5 + SIZE * len(h) for _, h in bl), 'the bytes saved: %d of %d' % (saved, n0))
m = os.path.getmtime(p)
ok(C(p, MAG, SIZE) == 0 and os.path.getmtime(p) == m, 'already one block a day: left alone (the flash spared)')

# an earlier copy's hour the later block doesn't have is kept (a merge, not a replace)
q = os.path.join(d, 'g.bin')
D.append(q, MAG, SIZE, {H(9100, 3): b'abc', H(9100, 4): b'def'})
D.append(q, MAG, SIZE, {H(9101, 0): b'xyz'})
D.append(q, MAG, SIZE, {H(9100, 4): b'DEF', H(9100, 9): b'ghi'})
C(q, MAG, SIZE)
ok(D.read(q, MAG, SIZE) == {H(9100, 3): b'abc', H(9100, 4): b'DEF', H(9100, 9): b'ghi', H(9101, 0): b'xyz'} and len(list(D.blocks(q, MAG, SIZE))) == 2,
   "a day's blocks apart in the file: merged, the later hour winning, the earlier's other hours kept")

# a block cut short at the end (the power went mid-write): dropped, the rest kept
r = os.path.join(d, 'h.bin')
shutil.copy(q, r)
with open(r, 'ab') as f:
    f.write(D.pack(9102, {1: b'123', 2: b'456'}, SIZE)[:-2])
ok(C(r, MAG, SIZE) == 5 + 2 * SIZE - 2 and D.read(r, MAG, SIZE) == D.read(q, MAG, SIZE), 'a block cut short at the end: dropped, nothing else changed')

# days in order but one block each with a later day written before an earlier: reordered
s = os.path.join(d, 'i.bin')
D.append(s, MAG, SIZE, {H(9201, 0): b'bbb'})
D.append(s, MAG, SIZE, {H(9200, 0): b'aaa'})
ok(C(s, MAG, SIZE) == 0 and [x[0] for x in D.blocks(s, MAG, SIZE)] == [9200, 9201], 'days out of order, no copies: put in order (no bytes saved)')

# no file, an empty one, another format: nothing done
ok(C(os.path.join(d, 'none.bin'), MAG, SIZE) == 0, 'no file: nothing')
e = os.path.join(d, 'e.bin')
open(e, 'wb').write(b'HKZ9' + b'\0' * 20)
ok(C(e, MAG, SIZE) == 0 and open(e, 'rb').read() == b'HKZ9' + b'\0' * 20, 'another format: left untouched')
open(e, 'wb').write(MAG)
ok(C(e, MAG, SIZE) == 0 and open(e, 'rb').read() == MAG, 'just the mark: left alone')

# the real boiler hours file shape: thousands of blocks (the index stays small: 6 bytes a block)
t = os.path.join(d, 'big.bin')
want = {}
with open(t, 'wb') as f:
    f.write(MAG)
    for rep in range(6):
        for day in range(9000, 9300):
            k = (day + rep) % 24
            b = bytes([rep, day & 255, k])
            want[H(day, k)] = b
            f.write(D.pack(day, {k: b}, SIZE))
saved = C(t, MAG, SIZE)
ok(D.read(t, MAG, SIZE) == want and len(list(D.blocks(t, MAG, SIZE))) == 300, '1800 blocks over 300 days: 300 blocks, every hour kept (saved %d)' % saved)

# it lets the rest run every few blocks; a block added meanwhile is kept, after the merged days (still winning)
u = os.path.join(d, 'u.bin')
shutil.copy(t, u)
with open(u, 'ab') as f:
    for day in range(9000, 9100):
        f.write(D.pack(day, {23: bytes([9, 9, 9])}, SIZE))
want_u = D.read(u, MAG, SIZE)
naps = [0]


async def nap():
    naps[0] += 1
    if naps[0] == 3:  # (another task adds a day's figures while the merge is going on)
        D.append(u, MAG, SIZE, {H(9050, 23): b'NEW', H(9400, 0): b'new'})


asyncio.run(D.compact(u, MAG, SIZE, nap, 16))
want_u[H(9050, 23)] = b'NEW'
want_u[H(9400, 0)] = b'new'
ok(naps[0] >= 6 and D.read(u, MAG, SIZE) == want_u, 'it lets the rest run (%d times); figures added meanwhile kept, and winning' % naps[0])
ok(C(u, MAG, SIZE) > 0 and D.read(u, MAG, SIZE) == want_u and C(u, MAG, SIZE) == 0, '...merged in at the next tidy')

# Codex's case: a block cut short at the end, and another task adding a day while the merge pauses (append repairs the
# cut block by replacing the file): the merge finishes, the new figures kept and winning, the cut block gone
for cut in (7, 8):
    v = os.path.join(d, 'v%d.bin' % cut)
    with open(v, 'wb') as f:
        f.write(MAG)
        for day in range(9000, 9032):
            f.write(D.pack(day, {0: b'old'}, SIZE))
        f.write(D.pack(9032, {0: b'abc', 1: b'def'}, SIZE)[:cut])
    nv = [0]

    async def nap2():
        nv[0] += 1
        if nv[0] == 1:
            D.append(v, MAG, SIZE, {H(9000, 0): b'NEW'} if cut == 7 else {H(9001, 5): b'ab'[:0] + b'xyz'})
    asyncio.run(D.compact(v, MAG, SIZE, nap2, 16))
    rv = D.read(v, MAG, SIZE)
    ok(rv[H(9000, 0)] == (b'NEW' if cut == 7 else b'old') and (cut == 7 or rv[H(9001, 5)] == b'xyz') and len(rv) == 32 + (cut == 8)
       and not os.path.exists(v + '.cmp') and not os.path.exists(v + '.tmp'),
       'a cut block at the end and a day added during the merge (%d cut bytes): finished, the new figures kept' % cut)
# a later day before an earlier: put in order, nothing saved (0)
ok(C(s, MAG, SIZE) == 0, 'a tidy file: 0')

shutil.rmtree(d)
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
