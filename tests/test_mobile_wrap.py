"""python3 tests/test_mobile_wrap.py - pages on a phone (Stu, 2026-12-06): no line left with one word on it. The pages
wrap their text 'pretty' (no single-word last lines, in Chrome), and the texts he pointed at say it shorter.
Checked in Chromium at 360, 390 and 412 px with the real data: no single-word lines left (work wrap/orph.js)."""
import os
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
U, H = (open(os.path.join(FW, n)).read() for n in ('ui.html', 'hist.html'))
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += not c


ok(all('Roboto,sans-serif;text-wrap:pretty}' in x for x in (U, H)), 'both pages wrap text pretty (never one word alone on a last line)')
ok("history, say" not in U and "Readings from before this Pico, like the Magnus app's history" in U, "Earlier readings: no stray 'say'")
ok("'Keep a copy of this ID away from the Pico.\\nIf the Pico dies, it gets your history back.'" in U, 'Online backup: the ID note shorter')
ok(U.count("$('d_rT').textContent='Using'+bn[0]") == 2 and "bn[0].replace(' · ','\\n')" not in U, "Using tile: 'tank + burner' in its title, not a line of its own")
ok("$('d_r3').title='';$('d_rT').textContent='Using';$('d_rT').title='';" in U, "no tank shown: the Using title back to plain 'Using' (Codex)")
ok('Read again from tado"' not in H, 'the schedule note names the button as it now reads (Codex)')
ok("hasAvg?['Average']:[]" in open(os.path.join(FW, 'common.js.html')).read() and "['Temperature',avg(tt)" in H and '<label for="cAt" style="white-space:nowrap">' in U, 'second pass (dialogs, two-word texts): table header, room tile title, correction labels')
ok("e.textContent=ok?r.toFixed(1):'–';if(ok){const u=document.createElement('small');u.textContent=' L/day';e.appendChild(document.createElement('wbr'))" in H and 'id="t_rate" style="white-space:nowrap"' not in H, "the history page's rate: unit small after a break point (never nowrap: 320 px overflowed, Codex)")
print('all passed' if not fails else '%d failed' % fails)
raise SystemExit(1 if fails else 0)
