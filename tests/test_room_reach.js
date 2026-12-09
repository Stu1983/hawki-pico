/* node tests/test_room_reach.js [qa.bin] - v1.3.171: the room page's "Reaches its target" (hist.html roomReach): each
   time the schedule raised a room's target by 1.5° or more with the room more than 0.3° below it, whether it got there
   before the target changed (or in 4 hours), and how long it took. The page's own code (rqBlock, rqaDecode, roomReach,
   reachTile) taken out of hist.html and run on made-up days; with a file (/api/tado?f=qa), its figures printed. */
const fs = require('fs'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, '..', 'firmware', 'hist.html'), 'utf8');
let fails = 0;
const ok = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) fails++ };
const fn = name => { const a = src.indexOf('function ' + name + '('); let d = 0, i = src.indexOf('{', a); for (; i < src.length; i++) { if (src[i] === '{') d++; else if (src[i] === '}' && !--d) break } return src.slice(a, i + 1) };
const G = new Function(['rqBlock', 'rqaDecode', 'roomReach', 'reachTile', 'reachNote'].map(fn).join('\n') + '\nreturn {rqBlock, rqaDecode, roomReach, reachTile, reachNote}')();
const q4 = t => t == null ? 255 : Math.round((t + 10) * 4);
/* one room's day as the page holds it: temps a quarter each from start a; targets as [quarter, °C] changes */
function day(a, temps, targets) { const u = [0, 0, temps.length, ...temps.map(q4), targets.length, ...targets.flatMap(([k, t]) => [k, q4(t)]), 0]; const o = { T: [], G: [], C: [] }; G.rqBlock(Uint8Array.from(u), 0, a, o, u.length); return o }
const A = 1796601600;  /* (a midnight) */
const flat = (n, v) => Array(n).fill(v);
/* 06:00 the target 10 -> 19; the room 15°, up 1° a quarter: within 0.3 at 19 after 4 quarters (60 min) */
let q = day(A, [...flat(24, 15), 15, 16, 17, 18, 18.8, ...flat(67, 19)], [[0, 10], [24, 19]]);
let R = G.roomReach(q);
ok(R.n === 1 && R.ok === 1 && R.med === 60, 'raised at 06:00, there an hour later: 1 of 1, 60 min (' + JSON.stringify(R) + ')');
/* the target back down at 07:30 before the room got there: missed */
q = day(A, [...flat(24, 14), 14, 14.5, 15, 15.5, 16, 16.5, ...flat(66, 16.5)], [[0, 10], [24, 19], [30, 15]]);
R = G.roomReach(q);
ok(R.n === 1 && R.ok === 0 && R.med === null, 'the target back down before it got there: counted, not reached');
/* a step of 1° only, or the room already warm: not counted */
q = day(A, [...flat(96, 15)], [[0, 15], [24, 16]]);
ok(G.roomReach(q).n === 0, 'a rise under 1.5°: not counted');
q = day(A, [...flat(96, 19)], [[0, 10], [24, 19]]);
ok(G.roomReach(q).n === 0, 'already within 0.3° when raised: not counted');
/* the readings stop part-way (a temperature unknown is waited through; a target unknown ends it as not known) */
q = day(A, [...flat(24, 15), 15, null, null, 18.9, ...flat(68, 19)], [[0, 10], [24, 19]]);
ok(G.roomReach(q).ok === 1 && G.roomReach(q).med === 45, 'temperatures missing for a while: waited through, reached at 45 min');
q = day(A, [...flat(24, 15), 15, 15.2], [[0, 10], [24, 19]]);
ok(G.roomReach(q).n === 0, 'the day ends before it is known: left out, neither reached nor missed');
/* 4 hours at the raised target without getting there: missed */
q = day(A, [...flat(24, 15), ...flat(72, 16)], [[0, 10], [24, 19]]);
ok(G.roomReach(q).n === 1 && G.roomReach(q).ok === 0, 'four hours at the raised target, never there: missed');
/* the median of those reached; the tile */
const two = { T: [], G: [], C: [] };
for (const [k, mins] of [[0, 30], [1, 60], [2, 90]]) { const d = day(A + k * 86400, [...flat(24, 15), ...Array.from({ length: mins / 15 }, (_, i) => 15 + i * 0.1), ...flat(72 - mins / 15, 19)], [[0, 10], [24, 19]]); two.T.push(...d.T); two.G.push(...d.G) }
R = G.roomReach(two);
ok(R.n === 3 && R.ok === 3 && R.med === 60, 'three mornings, 30/60/90 min: median 60');
const t = G.reachTile(R);
ok(t[0] === 'Reaches its target' && t[1] === '3 of 3' && /typically in 1h 00m/.test(t[2]) && t[2].split('\n').length === 3, 'the tile: "3 of 3", typically in 1h 00m, three lines');
ok(G.reachTile({ n: 0, ok: 0, med: null })[1] === '–' && /to judge/.test(G.reachTile({ n: 0, ok: 0, med: null })[2]) && /no readings/.test(G.reachTile(null)[2]), 'none counted: a dash, saying why (none to judge / no readings), never "no raised target"');
/* Codex: the schedule switching heating off (a target of 255 recorded) before it got there: missed, not left out */
q = day(A, [...flat(24, 15), 15, 16, 16, ...flat(69, 16)], [[0, 10], [24, 19], [26, null]]);
R = G.roomReach(q);
ok(R.n === 1 && R.ok === 0, 'heating switched off before it got there: counted as missed (' + JSON.stringify(R) + ')');
/* a target not known at all (no change recorded covering it) is not the same: left out */
q = day(A, [...flat(24, 15), 15, 16], [[0, 10], [24, 19]]);
ok(G.roomReach(q).n === 0, 'the readings stop: left out');
/* Codex: a miss with temperatures missing on the way may have got there unseen: left out */
q = day(A, [...flat(24, 15), 15, null, null, 16, ...flat(68, 16)], [[0, 10], [24, 19], [28, 10]]);
ok(G.roomReach(q).n === 0, 'missed but with temperatures missing on the way: left out');
/* v1.3.178: how far short it was and how long the raised target lasted; the note from them */
q = day(A, [...flat(24, 15), 15, 16, 17, 18, 18.8, ...flat(67, 19)], [[0, 10], [24, 19], [30, 10]]);
R = G.roomReach(q);
ok(R.n === 1 && R.gap === 4 && R.blk === 90, 'raised 4° short, the target lasting 06:00-07:30: gap 4, 90 min (' + JSON.stringify(R) + ')');
let N = G.reachNote({ n: 4, ok: 1, gap: 4, blk: 90 }, 2);
ok(N.length === 2 && N[0] === 'When its target is raised, the new setting usually lasts 1h 30m (last month)' && N[1] === 'At its usual 2.0 °C/h, from 4.0 °C short (as usual) it needs about 1h 45m: longer than the setting lasts', 'mostly missed, needing more than they last (to within 0.3°, as the tile counts): ' + N.join(' | '));
N = G.reachNote({ n: 4, ok: 4, gap: 2, blk: 90 }, 4);
ok(N[1] === 'At its usual 4.0 °C/h, from 2.0 °C short (as usual) it needs about 30 min: the setting lasts long enough', 'mostly reached, in time: long enough: ' + N[1]);
N = G.reachNote({ n: 4, ok: 4, gap: 4, blk: 90 }, 2);
ok(/needs about 1h 45m$/.test(N[1]), 'the rate says too long but it mostly gets there (Codex): the figure only, no verdict against the tile: ' + N[1]);
N = G.reachNote({ n: 4, ok: 0, gap: 1.3, blk: 60 }, 2);
ok(/needs about 30 min$/.test(N[1]), 'the rate says long enough but it mostly misses (Codex): no verdict either: ' + N[1]);
ok(!G.reachNote({ n: 4, ok: 0, gap: 1, blk: 15 }, 2.4)[1].endsWith('longer than the setting lasts') && G.reachNote({ n: 4, ok: 1, gap: 1, blk: 15 }, 0.04).length === 1, 'shown 15 min is never "longer than" a 15 min setting; under 0.1 °C/h no estimate (Codex)');
ok(G.reachNote({ n: 4, ok: 0, gap: 3.25, blk: 90 }, 2)[1].endsWith('longer than the setting lasts') === false, 'the verdict from the need before rounding (97.5 min against 99): ' + G.reachNote({ n: 4, ok: 0, gap: 3.25, blk: 90 }, 2)[1]);
ok(G.reachNote(R, null).length === 1 && G.reachNote({ n: 0 }, 2).length === 0 && G.reachNote(null, 2).length === 0, 'no warm-up rate: the length only; nothing counted: no note');
ok(G.reachNote({ n: 3, ok: 3, blk: 45, gap: 0.4 }, 3)[1].includes('about 15 min'), 'a short need: at least a quarter hour');
q = day(A, [...flat(24, 15), 15, 16, ...flat(70, 16.5)], [[0, 10], [24, 19]]);
ok(G.roomReach(q).blk === null, 'a raised target to the end of the readings: its length not known, left out (Codex) (' + G.roomReach(q).blk + ')');
{const a = day(A, [...flat(24, 15), 15, ...flat(71, 15)], [[0, 10], [24, 19], [25, 10]]), o = { T: [...a.T], G: [...a.G], C: [] };
 for (const dd of [2, 4, 6]) { const x = day(A + dd * 86400, [...flat(24, 15), ...flat(20, 15)], [[0, 10], [24, 19]]); o.T.push(...x.T); o.G.push(...x.G) }
 const r = G.roomReach(o); ok(r.n === 4 && r.blk === null, 'one raised target ending in 15 min, three running into missing days (Codex): no typical length from the one (' + JSON.stringify(r) + ')')}
q = day(A, [...flat(94, 15), 15, 19], [[0, 10], [94, 19]]);
ok(G.roomReach(q).n === 1 && G.roomReach(q).blk === null, 'raised at 23:30, reached at 23:45, then nothing: counted, its length not known');
ok(src.includes('const RR=RQ[id]&&RQ[id].T.length?roomReach(RQ[id]):null;')&&src.includes('reachTile(RR)'), 'a room with no readings (an empty answer): "no readings", not "none to judge"');
ok(/<div class="k">Reaches its target<\/div><div class="v">…<\/div>/.test(src), 'its place held in the page before the figures come (nothing moves)');
if (process.argv[2]) { const b = fs.readFileSync(process.argv[2]); const m = G.rqaDecode(b.buffer.slice(b.byteOffset, b.byteOffset + b.length)); for (const k of Object.keys(m).sort((x, y) => x - y)) { const r = G.roomReach(m[k]); console.log('room ' + k, r.ok + ' of ' + r.n, 'median', r.med, 'gap', r.gap, 'block', r.blk) } }
console.log(fails ? fails + ' failed' : 'all passed');
process.exit(fails ? 1 : 0);
