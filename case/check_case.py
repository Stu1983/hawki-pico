"""python3 case/check_case.py - checks the case make_case.py builds (same libraries): every part one closed body, the
lid seats on the base without touching it the right way round and cannot go on the other way (the key), the text is
inlaid INLAY deep with solid lid under all of it. Exits 1 on a failure."""
import os
import sys
import numpy as np
import trimesh
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_case as M

fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


def vol(m):
    return 0.0 if m.is_empty else float(m.volume)


def both(a, c):
    return trimesh.boolean.intersection([a, c], engine='manifold')


b = M.base()
l, t = M.lid()
ok(b.is_watertight and l.is_watertight and t.is_watertight and len(b.split()) == 1 and len(l.split()) == 1, 'base, lid and text: closed, the base and the lid one body each')
up = l.copy()
up.apply_translation((0, 0, M.BASE_H))
v = vol(both(b, up))
ok(v < 0.01, 'the lid on the right way round touches nothing (%.3f mm3 shared with the base)' % v)
rev = l.copy()
rev.apply_transform(trimesh.transformations.rotation_matrix(np.pi, (0, 0, 1), (M.OUT_L / 2, M.OUT_W / 2, 0)))
rev.apply_translation((0, 0, M.BASE_H))
v = vol(both(b, rev))
ok(v > 3, 'the lid the wrong way round meets the key (%.1f mm3 in the way): it cannot seat' % v)
ok(abs(t.bounds[1][2] - M.TOP) < 1e-6 and abs(t.bounds[0][2] - (M.TOP - M.INLAY)) < 1e-6, 'text flush with the lid face, %.1f mm deep' % M.INLAY)
ok(vol(both(l, t)) < 0.01, 'lid and text share no volume (two bodies for two filaments)')
d = t.copy()
d.apply_translation((0, 0, -M.INLAY))  # (the text's own shape, moved to just under itself)
under = min(M.INLAY, M.TOP - M.INLAY)  # (how much of that is inside the lid's plate)
u = vol(both(l, d))
ok(M.TOP - M.INLAY >= 0.8 and abs(u - t.volume * under / M.INLAY) < 0.05,
   '%.1f mm of lid left behind the text (0.8 at least), solid under every part of it (never over the thinned button): %.2f of %.2f mm3' % (M.TOP - M.INLAY, u, t.volume * under / M.INLAY))
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
