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
ok(bool(m) and m.group(1) == 'bd(y[1])-bd(x[1])||y[1].a+y[1].l-x[1].a-x[1].l' and m.group(2) == 'bd(r[1])' and 'function bd(o){return o.bn?o.b/o.bn:-1}' in H,
   'ranked by the time below its own target (then any call for heat, then asking); the bar against the room below longest')
ok("o.bn?'Below its target '+hm2(o.b/3600):'Below its target: not measured',z2)" in D and "style.width=(100*Math.max(0,bd(o))/mx)" in D and "'lo'" not in D and 'o.a/mx' not in D, "the tile's headline is the time below target, its bar that alone")
ok('% of the heating' not in H and 'Heating on ' not in D and 'share of the heating' not in H, 'no "Heating on" total and no share of it anywhere')
ok("'Average '" not in D and 'against ' not in D and 'avg(' not in D, 'no average temperature against an average target in the list')
ok(D.count("mk('div','rml'") == 1 and "mk('div','rml','· Calling for heat '+hm2((o.a+o.l)/3600)" in D, 'one more fact on every tile, the same for every room: calling for heat at any level (the same height)')
RP = H[H.index('/* the days chosen on the Rooms list'):H.index('roomHeatShow(id);roomSched(id)}')]
ok(not any(w in D + RP for w in ("'Asking the boiler", "Asking for its zone", "Valve just open", "'Keeping temperature", "asking the boiler (high)")) and '<b>Asking the boiler</b>' not in H and 'Calling for heat</b>: any call, 1 to 3 bars' in H,
   "Stu: rooms comparable: nowhere on the list or a room's page is a room shown 'asking the boiler' (a wall thermostat reports 2-3 bars where valves report 1 for the same need)")
ok("bn<dn?'\\nmeasured on '+bn+' of '+dn+' days'" in RP and "if(dl>0)A.push([t,Math.min(1,(x+lw)/dl)])" in RP, "the room's page says on how many days below target was measured; its daily bars never past full (a 25-hour day) nor NaN (Codex)")
ok("['Below its target',bn?hmS(b):'–'" in RP and "['Calling for heat',hmS(a+l)" in RP and "(c[1]>=2?A:Lw)" not in RP,
   "the room's page: below its target and calling for heat (any level) in its tiles; its strip one shade for any call")
ok('Rooms by time below their own target temperature. Most first.' in H and '<b>Bar</b>: time below target a day (on the days measured), against the room with the most.' in H and 'Light bar' not in H and 'by time asking' not in H, 'the card and its key say the same')
# the ranking itself, as the page's own expression, on rooms like Stu's
rooms = [('wall A', 41700, 18720, 40500), ('wall B', 39420, 64440, 45900), ('wall C', 25800, 19320, 33300), ('valves K', 22320, 90900, 64800),
         ('valves T', 21840, 94140, 65700), ('valves S', 2100, 136620, 47700), ('none', 0, 0, 0), ('valves same', 100, 5, 47700), ('unmeasured', 90000, 0, 0, 0), ('3 days', 0, 0, 30000, 3)]  # (a, l, b seconds: his 7 days)
js = "const bd=o=>o.bn?o.b/o.bn:-1;const rows=%s.map(([n,a,l,b,bn=7])=>[n,{a,l,b,bn}]).sort((x,y)=>%s);console.log(JSON.stringify(rows.map(r=>r[0])))" % (json.dumps(rooms), m.group(1) if m else '0')
out = json.loads(subprocess.run(['node', '-e', js], capture_output=True, text=True).stdout.strip() or '[]')
ok(out == ['3 days', 'valves T', 'valves K', 'valves S', 'valves same', 'wall B', 'wall A', 'wall C', 'none', 'unmeasured'],
   "his rooms: the cold valve bedroom first, every wall-thermostat room below the valve rooms that are below target longer, though the wall rooms ask the boiler most; equal: more calling first; a room measured on 3 of the 7 days ranked by its time a measured day; one never measured last, however much it asked (%s)" % out)
ok('const lossOK=h=>h&&h.k!=null&&h.k>0&&h.kH>=24;' in H and "'no clear cooling\\nwith the heat off'" in H, 'a room that warms with its heat off: no negative Loses heat, never ranked (Codex)')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
