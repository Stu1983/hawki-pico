"""python3 tests/test_rooms_tiles.py - the Rooms tiles (firmware/hist.html drawRooms), Stu 2026-12-06: ranked by the time
each room spent below its own target (NOT by "asking the boiler": a wall thermostat calls for its whole zone at high
where valve rooms call low, which put the wall-thermostat rooms on top twice, 5 and 6 December, when a valve room is
far colder); no "Heating on" total (it is nearly always on); no average temperature against an average of the targets.
The ranking run on his rooms' own figures."""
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
ok(bool(m) and m.group(1) == 'bd(y[1])-bd(x[1])||y[1].a+y[1].l-x[1].a-x[1].l||y[1].a-x[1].a' and m.group(2) == 'bd(r[1])' and 'function bd(o){return o.bn?o.b/o.bn:-1}' in H,
   'ranked by the time below its own target (then any call for heat, then asking); the bar against the room below longest')
ok("o.bn?'Below its target '+hm2(o.b/3600):'Below its target: not measured',z2)" in D and "style.width=(100*Math.max(0,bd(o))/mx)" in D and "'lo'" not in D and 'o.a/mx' not in D, "the tile's headline is the time below target, its bar that alone")
ok('% of the heating' not in H and 'Heating on ' not in D and 'share of the heating' not in H, 'no "Heating on" total and no share of it anywhere')
ok("'Average '" not in D and 'against ' not in D and 'avg(' not in D, 'no average temperature against an average target in the list')
ok(D.count("mk('div','rml'") == 1 and "(KN[rm]==='wall'?'Asking for its zone ':'Asking the boiler ')+hm2(o.a/3600)" in D and "'Valve just open, not asking '" in D, 'two more facts, a line each, on every tile (the same height)')
ok("Asking for its zone" in D and 'reads high beside a valve room' in H, "a wall thermostat's asking figure says it is for its whole zone, and the key says why it reads high")
ok('Rooms by time below their own target temperature. Most first.' in H and '<b>Bar</b>: time below target, against the room below longest.' in H and 'Light bar' not in H and 'by time asking' not in H, 'the card and its key say the same')
# the ranking itself, as the page's own expression, on rooms like Stu's
rooms = [('wall A', 41700, 18720, 40500), ('wall B', 39420, 64440, 45900), ('wall C', 25800, 19320, 33300), ('valves K', 22320, 90900, 64800),
         ('valves T', 21840, 94140, 65700), ('valves S', 2100, 136620, 47700), ('none', 0, 0, 0), ('valves same', 100, 5, 47700), ('unmeasured', 90000, 0, 0, 0), ('3 days', 0, 0, 30000, 3)]  # (a, l, b seconds: his 7 days)
js = "const bd=o=>o.bn?o.b/o.bn:-1;const rows=%s.map(([n,a,l,b,bn=7])=>[n,{a,l,b,bn}]).sort((x,y)=>%s);console.log(JSON.stringify(rows.map(r=>r[0])))" % (json.dumps(rooms), m.group(1) if m else '0')
out = json.loads(subprocess.run(['node', '-e', js], capture_output=True, text=True).stdout.strip() or '[]')
ok(out == ['3 days', 'valves T', 'valves K', 'valves S', 'valves same', 'wall B', 'wall A', 'wall C', 'none', 'unmeasured'],
   "his rooms: the cold valve bedroom first, every wall-thermostat room below the valve rooms that are below target longer, though the wall rooms ask the boiler most; equal: more calling first; a room measured on 3 of the 7 days ranked by its time a measured day; one never measured last, however much it asked (%s)" % out)
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
