"""python3 tests/test_rooms_tiles.py - the Rooms tiles (firmware/hist.html drawRooms), as Stu asked on 2026-12-06:
ranked by the time each room asked the boiler; no "Heating on" total (it is nearly always on); no average temperature
against an average of the targets (a temperature the room was never set to). The ranking run on rooms like his."""
import os, re, subprocess, sys, json
H = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'firmware', 'hist.html')).read()
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


i = H.index('function drawRooms()')
D = H[i:H.index('drawOil();lossWhenSeen()}', i)]
D = re.sub(r'/\*.*?\*/', '', D, flags=re.S)  # (what runs, not what the comments say)
m = re.search(r"\.sort\(\(x,y\)=>(.*?)\),\s*mx=Math\.max\(1,\.\.\.rows\.map\(r=>(.*?)\)\);", D, re.S)
ok(bool(m) and m.group(1) == 'y[1].a-x[1].a||y[1].b-x[1].b||y[1].l-x[1].l' and m.group(2) == 'r[1].a',
   'ranked by the time asking the boiler (then the time below target, then the valve just open); the bar against the room that asked most')
ok("'Asking the boiler '+hm2(o.a/3600)" in D and "style.width=(100*o.a/mx)" in D and "'lo'" not in D, "the tile's headline is the time asking the boiler, its bar that alone")
ok('% of the heating' not in H and 'Heating on ' not in D and 'share of the heating' not in H, 'no "Heating on" total and no share of it anywhere')
ok("'Average '" not in D and 'against ' not in D and 'avg(' not in D, 'no average temperature against an average target in the list')
ok(D.count("mk('div','rml'") == 1 and "'Below its target '" in D and "'Valve just open, not asking '" in D, 'two more facts, a line each, on every tile (the same height)')
ok("KN[rm]==='wall'?'Wall thermostat: asks for its zone'" in D, 'a wall thermostat says it asks for its whole zone')
ok('Rooms by time asking the boiler for heat. Most first.' in H and '<b>Bar</b>: asking the boiler, against the room that asked most.' in H and 'Light bar' not in H, 'the card and its key say the same')
# the ranking itself, as the page's own expression, on rooms like Stu's
js = "const rows=%s.map((o,i)=>[String(i),o]).sort((x,y)=>%s);console.log(JSON.stringify(rows.map(r=>r[0])))" % (
    json.dumps([{'a': 8880, 'l': 152100, 'b': 48600}, {'a': 2100, 'l': 136620, 'b': 47700}, {'a': 21840, 'l': 94140, 'b': 65700},
                {'a': 2100, 'l': 10, 'b': 50000}, {'a': 0, 'l': 500, 'b': 0}, {'a': 0, 'l': 900, 'b': 0}]), m.group(1) if m else '0')
out = subprocess.run(['node', '-e', js], capture_output=True, text=True).stdout.strip()
ok(out == '["2","0","3","1","5","4"]', 'six rooms: most asking first whatever the valve-open time; equal asking: more time below target first; neither: the valve open longer first (%s)' % out)
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
