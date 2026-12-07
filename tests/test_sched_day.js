/* node tests/test_sched_day.js [sched.json] - v1.3.183: the Rooms page's "Schedules side by side" (hist.html schedDay):
   every room's tado schedule for one day, a block "on" at the chosen target or above, the rooms on at each minute, the
   stretches with just one room on (the boiler heating that room alone), rows in evening/morning/name order. The page's
   own function taken out of hist.html and run on made-up schedules; with a file (/api/tado?f=s), its answer printed
   (rooms by number only). */
process.env.TZ = 'Europe/London';  /* (callDay lays the day on the local clock) */
const fs = require('fs'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, '..', 'firmware', 'hist.html'), 'utf8');
let fails = 0;
const ok = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) fails++ };
const fn = name => { const a = src.indexOf('function ' + name + '('); let d = 0, i = src.indexOf('{', a); for (; i < src.length; i++) { if (src[i] === '{') d++; else if (src[i] === '}' && !--d) break } return src.slice(a, i + 1) };
const {schedDay, callDay} = new Function(['schedDay', 'sdSolo', 'sdRank', 'callDay', 'rqBlock', 'rqaDecode'].map(fn).join('\n') + '\nreturn {schedDay, callDay, rqaDecode}')();
const hm = m => String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');
const wk = (...b) => b.map(x => ['MONDAY_TO_SUNDAY', ...x]);
/* three rooms heated one after another in the evening (youngest first), a fourth on alone in the morning */
const rs = {
  _kinds: {1: 'VALVE'},
  '1': wk(['00:00', '18:30', 15], ['18:30', '20:00', 20], ['20:00', '00:00', 15]),
  '2': wk(['00:00', '19:00', 15], ['19:00', '20:30', 20], ['20:30', '24:00', 15]),
  '3': wk(['00:00', '19:30', 15], ['19:30', '21:00', 20], ['21:00', '24:00', 15]),
  '4': [['MONDAY_TO_FRIDAY', '00:00', '07:00', 15], ['MONDAY_TO_FRIDAY', '07:00', '08:00', 19], ['MONDAY_TO_FRIDAY', '08:00', '24:00', 15],
        ['SATURDAY', '00:00', '24:00', 15], ['SUNDAY', '00:00', '09:00', 15], ['SUNDAY', '09:00', '10:00', 19], ['SUNDAY', '10:00', '24:00', 15]],
  '5': wk(['00:00', '24:00', null])
};
const names = {1: 'C', 2: 'B', 3: 'A', 4: 'D'};
let r = schedDay(rs, names, 0, 'eve', 17);
ok(r.rows.length === 5 && !r.rows.some(x => x.id[0] === '_'), 'every room a row, the kinds left out');
ok(r.rows.map(x => x.id).join() === '1,2,3,4,5', 'evening order: 18:30, 19:00, 19:30, then a morning-only room, then one never on (' + r.rows.map(x => x.id) + ')');
ok(r.rows[0].bs.filter(b => b.up).length === 1 && r.rows[0].bs[2].e === 1440, 'only the 20° block is on at 17°+; an end of 00:00 is midnight');
ok(r.cnt[18 * 60 + 45] === 1 && r.cnt[19 * 60 + 15] === 2 && r.cnt[19 * 60 + 45] === 3 && r.cnt[20 * 60 + 15] === 2 && r.cnt[21 * 60] === 0, 'rooms on at each minute');
const al = r.alone.map(x => hm(x.a) + '-' + hm(x.e) + ' ' + x.id).join(' | ');
ok(al === '07:00-08:00 4 | 18:30-19:00 1 | 20:30-21:00 3', 'one room on alone: the morning room and each end of the evening run (' + al + ')');
ok(r.flat === 1 && r.rows[4].flat, 'a room never on that day: counted, at the bottom');
r = schedDay(rs, names, 0, 'morn', 17);
ok(r.rows[0].id === '4', 'morning order: the room on at 07:00 first');
r = schedDay(rs, names, 0, 'name', 17);
ok(r.rows.slice(0, 4).map(x => x.name).join('') === 'ABCD' && r.rows[4].name === 'Room 5', 'by name (a room without one: "Room <id>"), never-on rooms last');
r = schedDay(rs, names, 5, 'eve', 17);
ok(r.rows.find(x => x.id === '4').flat && r.alone.length === 2, 'Saturday: the weekday-only morning room is not on; its own day type read');
r = schedDay(rs, names, 6, 'eve', 17);
ok(r.alone.some(x => x.id === '4' && x.a === 540 && x.e === 600), 'Sunday: its own block, 09:00-10:00');
r = schedDay(rs, names, 0, 'eve', 21);
ok(r.cnt.every(c => c === 0) && r.flat === 5 && r.alone.length === 0, 'a higher line than any target: nothing on, nothing alone');
r = schedDay(rs, names, 0, 'eve', 15);
ok(r.cnt[3 * 60] === 4 && r.flat === 1, 'at 15°+ the set-backs of all four rooms count as on (the room with heating off still never is)');
/* bad input: no schedules, odd blocks, reversed times */
ok(schedDay(null, {}, 0, 'eve', 17).rows.length === 0 && schedDay({}, {}, 0, 'eve', 17).alone.length === 0, 'no schedules: no rows');
r = schedDay({'9': [['MONDAY', '10:00', '09:00', 20], 'x', ['MONDAY', '25:00', '26:00', 20], ['MONDAY', '12:00', '13:00', 'hot'], ['MONDAY', '14:00', '15:00', 20]]}, {}, 0, 'eve', 17);
ok(r.rows.length === 1 && r.rows[0].bs.length === 2 && r.cnt[14 * 60 + 30] === 1 && r.cnt[12 * 60 + 30] === 0, 'reversed, past-midnight and non-blocks left out; a target that is not a number is off');
/* the move hints (Stu: "knocked forward 15 mins, 2 rooms would be sharing"), whole-day minutes with one room on */
r = schedDay(rs, names, 0, 'eve', 17);
const hint = id => (r.alone.find(x => x.id === id && x.hint) || {}).hint;
ok(r.solo === 120, 'minutes with one room on this day: 60 + 30 + 30 (' + r.solo + ')');
ok(JSON.stringify(hint('1')) === JSON.stringify({s: 30, a: 1110, e: 1200, was: 120, n: 90}), "the first evening room 30 min later: starts with the second, 90 not 120 (" + JSON.stringify(hint('1')) + ')');
ok(hint('3') && hint('3').s === -30 && hint('3').n === 90, 'the last one 30 min earlier: 90');
ok(!hint('4'), 'the morning room alone with nothing to share: no hint');
/* never past another room's start (rooms heated in a chosen order keep it) */
r = schedDay({'X': wk(['18:00', '19:00', 20]), 'Y': wk(['18:30', '18:35', 20]), 'W': wk(['19:30', '20:30', 20])}, {}, 0, 'eve', 17);
ok(!r.alone.some(x => x.id === 'X' && x.hint), 'moving the first room 45 or 60 min would save most, but takes it past the second start: no hint');
ok(r.alone.every(x => !x.hint || Math.abs(x.hint.s) <= 60) && r.alone.every(x => !x.hint || x.hint.n <= x.hint.was - 15), 'hints: 60 min at most, 15 min saved at least');
r = schedDay({'1': wk(['10:00', '11:00', 20], ['11:15', '12:15', 20])}, {}, 0, 'eve', 17);
ok(r.solo === 120 && r.alone.every(x => !x.hint), "one room alone: moving a run onto its own other run shares nothing, no hint (Codex)");
/* a room with weekday blocks and its own Monday (Codex): Monday's alone, the room counted once */
r = schedDay({'1': [['MONDAY_TO_FRIDAY', '00:00', '24:00', 20], ['MONDAY', '00:00', '12:00', 21], ['MONDAY', '12:00', '24:00', 15]]}, {}, 0, 'eve', 17);
ok(r.cnt[600] === 1 && r.cnt[720] === 0 && r.rows[0].bs.length === 2, "a day's own blocks over the weekdays': one set, counted once");
r = schedDay({'1': [['MONDAY_TO_FRIDAY', '00:00', '24:00', 20], ['MONDAY', '00:00', '24:00', 21]]}, {}, 1, 'eve', 17);
ok(r.cnt[720] === 1 && r.rows[0].bs[0].t === 20, 'Tuesday of that room: the weekdays\' blocks');
r = schedDay({'1': wk(['00:00', '13:00', 20], ['12:00', '24:00', 20])}, {}, 0, 'eve', 17);
ok(r.cnt[750] === 1, 'overlapping blocks of one room: counted once');
/* as it happened (callDay): each room calling for heat at any level, from its 15-minute record */
const T0 = Date.UTC(2026, 11, 7) / 1000, T1 = T0 + 86400, q = h => T0 + h * 3600;  /* (a winter day: London = UTC) */
const rq = {
  '1': {C: [[q(0), 0, q(18.5)], [q(18.5), 1, q(19.5)], [q(19.5), 0, q(24)]]},  /* one bar */
  '2': {C: [[q(0), 0, q(19)], [q(19), 3, q(20)], [q(20), 0, q(24)]]},  /* a wall thermostat's three bars: counted the same */
  '3': {C: [[q(0), 0, q(24)]]},  /* never called */
  '4': {C: [[q(-24), 2, q(0)]]}  /* only the day before: not a row */
};
r = callDay(rq, {1: 'A', 2: 'B', 3: 'C'}, T0, T1, 'eve');
ok(r.rows.map(x => x.id).join() === '1,2,3', 'rooms with a record that day, the one never calling last, a room with none that day left out (' + r.rows.map(x => x.id) + ')');
ok(r.cnt[18 * 60 + 40] === 1 && r.cnt[19 * 60 + 10] === 2 && r.cnt[19 * 60 + 40] === 1 && r.cnt[20 * 60] === 0, 'calls at any level counted the same, once a room');
ok(r.alone.map(x => x.id + ' ' + hm(x.a) + '-' + hm(x.e)).join(' | ') === '1 18:30-19:00 | 2 19:30-20:00' && r.solo === 60, 'one room calling alone: 60 min (' + r.alone.map(x => hm(x.a) + '-' + hm(x.e)).join() + ')');
ok(r.alone.every(x => !x.hint), 'no move hints for what happened');
ok(callDay({}, {}, T0, T1, 'eve').rows.length === 0 && callDay({'1': {C: 'x'}, '2': {}}, {}, T0, T1, 'eve').rows.length === 0, 'no records: no rows');
/* a day the clocks go forward (29 March 2026: 23 hours): laid on the local clock, 01:00-02:00 never there */
const S0 = Date.UTC(2026, 2, 29) / 1000, S1 = S0 + 23 * 3600;  /* (local midnight = 00:00 UTC; the next = 23:00 UTC) */
r = callDay({'1': {C: [[S0, 1, S1]]}}, {}, S0, S1, 'eve');
ok(r.cnt[30] === 1 && r.cnt[90] === 0 && r.cnt[150] === 1 && r.cnt[23 * 60 + 45] === 1, 'clocks forward: 00:00-01:00 and 02:00-24:00 called, the missing hour empty');
/* the clocks go back (25 October 2026: 25 hours, 01:00-02:00 twice; Codex): two rooms an hour apart are not sharing */
const B0 = Date.UTC(2026, 9, 24, 23) / 1000, B1 = Date.UTC(2026, 9, 26) / 1000;  /* (local midnights: 23:00 UTC the day before (BST), 00:00 UTC after) */
r = callDay({'A': {C: [[B0 + 3600, 1, B0 + 4500]]}, 'B': {C: [[B0 + 7200, 1, B0 + 8100]]}}, {}, B0, B1, 'eve');
ok(r.cnt[60] === 1 && r.solo === 30 && r.alone.length === 2 && r.alone.every(x => x.a === 60 && x.e === 75), 'clocks back: each of the two 01:00 quarters one room alone, 30 min, never "2 calling" (' + r.cnt[60] + ', ' + r.solo + ')');
r = callDay({'A': {C: [[B0 + 3600, 1, B0 + 4500]]}, 'B': {C: [[B0 + 3600, 1, B0 + 4500]]}}, {}, B0, B1, 'eve');
ok(r.cnt[60] === 2 && r.solo === 0, '...and two rooms in the same 01:00 quarter: sharing');
r = callDay({'A': {C: [[T0 + 420, 1, T0 + 600]]}}, {}, T0, T1, 'eve');
ok(r.rows[0].bs.length === 1 && r.rows[0].bs[0].a === 0 && r.rows[0].bs[0].e === 15, 'a call not on a quarter: its quarter');
/* with the real schedules: the answer printed (ids only) */
if (process.argv[2]) {
  const real = JSON.parse(fs.readFileSync(process.argv[2]));
  for (const d of [0, 5]) { const x = schedDay(real, {}, d, 'eve', 17); console.log('day', d, 'rows', x.rows.length, 'never on', x.flat, 'most at once', Math.max(...x.cnt), 'alone:', x.alone.filter(a => a.e - a.a >= 5).map(a => hm(a.a) + '-' + hm(a.e) + ' ' + a.id).join(' | ')) }
}
if (fails) { console.log(fails + ' FAILED'); process.exit(1) }
console.log('all passed');
