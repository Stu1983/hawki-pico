# v1.3.152: an imported backup forgets the dashboard's kept deliveries too (their price came from the old ones)
import os, re
H = open(os.path.join(os.path.dirname(__file__), '..', 'firmware', 'ui.html')).read()
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += not c


m = re.search(r'function anReset\(\)\{([^}]*)\}', H)
ok(m and 'if(DLV)DLV.at=0' in m.group(1), 'anReset: the deliveries kept for the price asked for again with the history (kept if that fails)')
ok("if(DLV&&Date.now()-DLV.at<6e5)return DLV.d" in H, 'dlvLoad still keeps them 10 minutes otherwise')
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
