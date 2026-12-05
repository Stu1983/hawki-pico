// The Rooms page's all-rooms answer and each room's warm-up / heat loss (hist.html: rqBlock, rqDecode, rqaDecode,
// outsideAt, roomHeat). No npm packages needed: the functions are taken from the page and run here.
process.env.TZ = 'UTC';
const fs = require('fs'), path = require('path');
const s = fs.readFileSync(path.join(__dirname, '..', 'firmware', 'hist.html'), 'utf8');
const grab = n => { const i = s.indexOf('function ' + n + '('); if (i < 0) throw new Error('no ' + n); let d = 0; const j = s.indexOf('{', i); for (let k = j; k < s.length; k++) { if (s[k] === '{') d++; else if (s[k] === '}') { d--; if (!d) return s.slice(i, k + 1) } } };
eval(['rqBlock', 'rqDecode', 'rqaDecode', 'outsideAt', 'roomHeat', 'ohDecode', 'roomOilH', 'roomsParse'].map(grab).join('\n'));
let fails = 0;
const ok = (c, what) => { console.log((c ? 'ok   ' : 'FAIL ') + what); if (!c) fails++ };
const q4 = c => c == null ? 255 : Math.round((c + 10) * 4);
// a room's day block: <H room><B n> temps, <B k> [quarter, target code], <B k> [quarter, call level]
const block = (rid, temps, tg, cl) => Buffer.concat([Buffer.from([rid & 255, rid >> 8, temps.length]), Buffer.from(temps.map(q4)),
  Buffer.from([tg.length].concat(...tg.map(([k, c]) => [k, q4(c)]))), Buffer.from([cl.length].concat(...cl.map(([k, c]) => [k, c])))]);
const dayHdr = (day, start) => { const b = Buffer.alloc(6); b.writeUInt16LE(day, 0); b.writeUInt32LE(start, 2); return b };
const ab = b => b.buffer.slice(b.byteOffset, b.byteOffset + b.length);
const D0 = 9600, T0 = 946684800 + D0 * 86400;
// two days, two rooms each: f=qa framing against f=q for each room
const days = [0, 1].map(k => {
  const a = block(3, Array.from({ length: 96 }, (_, i) => 18 + (i % 4) * 0.25), [[0, 15], [28, 19], [40, 15]], [[0, 0], [28, 2], [36, 0]]);
  const b = block(7, Array.from({ length: 96 }, () => 16), [[0, null]], [[0, 0]]);
  return { day: D0 + k, start: T0 + k * 86400, a, b };
});
const qa = Buffer.concat(days.map(d => { const body = Buffer.concat([d.a, d.b]), l = Buffer.alloc(2); l.writeUInt16LE(body.length, 0); return Buffer.concat([dayHdr(d.day, d.start), l, body]) }));
const all = rqaDecode(ab(qa));
for (const [rid, key] of [[3, 'a'], [7, 'b']]) {
  const one = rqDecode(ab(Buffer.concat(days.map(d => Buffer.concat([dayHdr(d.day, d.start), d[key]])))));
  ok(JSON.stringify(all[rid]) === JSON.stringify(one), 'room ' + rid + ': the all-rooms answer decodes as its own (' + one.T.length + ' quarter hours)');
}
// cut short anywhere: never throws, never runs past the end
let threw = false;
for (let n = 0; n < qa.length; n++) { try { rqaDecode(ab(qa.subarray(0, n))) } catch (e) { threw = true } }
ok(!threw, 'the answer cut short at every byte: decoded as far as it goes, never an error');
// a room twice in one day: the first, as f=q sends it
{ const body = Buffer.concat([days[0].a, block(3, Array(96).fill(5), [[0, 15]], [[0, 0]])]), l = Buffer.alloc(2); l.writeUInt16LE(body.length, 0);
  const m = rqaDecode(ab(Buffer.concat([dayHdr(D0, T0), l, body])));
  ok(m[3].T.length === 96 && m[3].T[0][1] === 18, 'a room twice in a day: the first block only') }
// outside: the day's lowest at 6 am, highest at 3 pm
const wx = {}; for (let d = D0 - 2; d < D0 + 40; d++) wx[d] = [2, 10];
ok(outsideAt(wx, T0 + 6 * 3600) === 2 && outsideAt(wx, T0 + 15 * 3600) === 10 && Math.abs(outsideAt(wx, T0 + 10.5 * 3600) - 6) < 1e-9 && outsideAt({}, T0) == null,
  'outside: 2 at 6 am, 10 at 3 pm, 6 half way; none without the day');
// a room cooling exponentially towards outside (k = 0.02 an hour) with no heat, and warming at 2 C an hour while heated
{ const T = [], G = [], C = []; const k = 0.02;
  for (let d = 0; d < 30; d++) {
    const a = T0 + d * 86400;
    for (let i = 0; i < 96; i++) {
      const t = a + i * 900, hr = i / 4, o = outsideAt(wx, t);
      let temp;
      if (hr >= 6 && hr < 8) temp = 15 + 2 * (hr - 6);  // heated: 15 -> 19 in two hours
      else if (hr >= 8) { const o0 = outsideAt(wx, a + 8 * 3600); temp = o + (19 - o0) * Math.exp(-k * (hr - 8)) }  // (roughly: the lead over outside decays)
      else temp = 15;
      T.push([t, Math.round(temp * 4) / 4]);
    }
    G.push([a, q4(5), a + 6 * 3600], [a + 6 * 3600, q4(19), a + 8 * 3600], [a + 8 * 3600, 255, a + 86400]);
    C.push([a, 0, a + 6 * 3600], [a + 6 * 3600, 2, a + 8 * 3600], [a + 8 * 3600, 0, a + 86400]);
  }
  const h = roomHeat({ T, G, C }, wx);
  ok(h.up != null && Math.abs(h.up - 2) < 0.3 && h.upN === 30, 'warming 2 C an hour while heated: ' + (h.up || 0).toFixed(2) + ' (' + h.upN + ' spells)');
  ok(h.k != null && h.k > 0.005 && h.k < 0.04 && h.kH > 24, 'cooling with no heat: ' + (h.k || 0).toFixed(3) + ' an hour (' + h.kH.toFixed(0) + ' h)');
  const none = roomHeat({ T, G: [], C: [] }, wx);
  ok(none.upN === 0 && none.kN === 0, 'quarter hours without their target or call recorded: used for neither');
}
// the burner's firing shared among the rooms by their minutes on (roomOilH, from the hours file: ohDecode)
{ const H = 3600, a = T0, h0 = a / H, d = D0;
  // the file: day d (24 hours) with rooms 3 and 7, day d+1 with room 3 only (7's report missing), day d+2 both
  const blk = (day, start, rooms) => { const parts = [Buffer.from([day & 255, day >> 8, start & 255, (start >> 8) & 255, (start >> 16) & 255, start >>> 24, 24, Object.keys(rooms).length])];
    for (const r of Object.keys(rooms)) { const m = rooms[r], nb = []; let kn = 0; for (let i = 0; i < 24; i++) if (m[i] != null) kn |= 1 << i; kn >>>= 0;
      for (let i = 0; i < 24; i += 2) nb.push(((m[i] || 0) / 4) | (((m[i + 1] || 0) / 4) << 4)); parts.push(Buffer.from([+r & 255, +r >> 8, kn & 255, (kn >> 8) & 255, (kn >> 16) & 255, kn >>> 24].concat(nb))) } return Buffer.concat(parts) };
  const z = () => Array(24).fill(0);
  const m3 = z(), m7 = z(); m3[0] = 60; m7[0] = 20; m3[1] = 60; m3[3] = 0; m7[3] = 0;
  const file = Buffer.concat([Buffer.from('HKO1'), blk(d, a, { 3: m3, 7: m7 }), blk(d + 1, a + 86400, { 3: m3 }), blk(d + 2, a + 2 * 86400, { 3: z(), 7: m7 })]);
  const OH = ohDecode(ab(file));
  ok(OH[d].r[3][0] === 60 && OH[d].r[7][0] === 20 && OH[d + 1].r[7] === undefined && OH[d].n === 24, 'the hours file read back: minutes on an hour, each room, each day');
  const D = {};
  D[h0] = [600, 0, 1, 100]; D[h0 + 1] = [300, 0, 1, 100]; D[h0 + 3] = [10, 0, 0, 20];
  D[h0 + 24] = [900, 0, 1, 100]; D[h0 + 48] = [400, 0, 1, 100];
  const o = roomOilH(OH, { d: D, e: { [h0 + 3]: 200 } }, d, d + 2);
  ok(Math.abs(o.s[3] - (450 + 300)) < 1e-6 && Math.abs(o.s[7] - (150 + 400)) < 1e-6 && o.none === 200 && o.unk === 900 && o.tot === 600 + 300 + 200 + 400 && o.days === 3,
    'shared by minutes on (60:20 -> 3:1), all to the one on, firing with none on kept apart (a part-read hour from its estimate), a day a room expected is missing from: not known (' + JSON.stringify(o) + ')');
  ok(Math.abs(o.s[3] + o.s[7] + o.none - o.tot) < 1e-6, '...every second of firing accounted for once');
  // a room added part-way (only from day d+2): not expected before, so day d+1 with room 3 alone is known
  const file2 = Buffer.concat([Buffer.from('HKO1'), blk(d, a, { 3: m3 }), blk(d + 1, a + 86400, { 3: m3 }), blk(d + 2, a + 2 * 86400, { 3: z(), 7: m7 })]);
  const o2 = roomOilH(ohDecode(ab(file2)), { d: D, e: {} }, d, d + 2);
  ok(o2.unk === 0 && Math.abs(o2.s[3] - (600 + 300 + 900)) < 1e-6, 'a room added part-way: not expected before its first day (' + JSON.stringify(o2.s) + ')');
  // a whole day missing between days read: its firing not known; an hour a room's calls don't cover: not known
  const file3 = Buffer.concat([Buffer.from('HKO1'), blk(d, a, { 3: m3 }), blk(d + 2, a + 2 * 86400, { 3: m3 })]);
  const o3 = roomOilH(ohDecode(ab(file3)), { d: D, e: {} }, d, d + 2);
  const mp = z(); mp[0] = null; mp[1] = 60;
  const o4 = roomOilH(ohDecode(ab(Buffer.concat([Buffer.from('HKO1'), blk(d, a, { 3: mp })]))), { d: D, e: {} }, d, d);
  // (the page's day boundaries come from the blocks, not the browser: checked with a block starting off UTC midnight)
  const file5 = Buffer.concat([Buffer.from('HKO1'), blk(d, a - 3600, { 3: m3 }), blk(d + 2, a + 2 * 86400 - 3600, { 3: m3 })]);
  const D5 = { [h0 + 23]: 700 };  // (the home's day d+1 starts an hour before UTC midnight: its first hour is h0+23)
  const o5 = roomOilH(ohDecode(ab(file5)), { d: Object.fromEntries(Object.entries(D5).map(([k, v]) => [k, [v, 0, 1, 100]])), e: {} }, d, d + 2);
  ok(o5.unk === 700, "a missing day's hours from the house's own day (the block before it), not the browser's midnight (" + o5.unk + ')');
  // ...and a 23-hour day missing (the clocks going forward): never counted twice with the next day read
  const file6 = Buffer.concat([Buffer.from('HKO1'), blk(d, a, { 3: m3 }), blk(d + 2, a + 47 * 3600, { 3: m3 })]);
  const o6 = roomOilH(ohDecode(ab(file6)), { d: { [h0 + 47]: [600, 0, 1, 100] }, e: {} }, d, d + 2);
  ok(o6.unk === 0 && Math.abs(o6.tot - 600) < 1e-6, 'a missing 23-hour day: its last hour is the next day read, counted once (' + JSON.stringify([o6.unk, o6.tot]) + ')');
  const file7 = Buffer.concat([Buffer.from('HKO1'), blk(d, a, { 3: m3 }), blk(d + 2, a + 49 * 3600, { 3: m3 })]);
  const o7 = roomOilH(ohDecode(ab(file7)), { d: { [h0 + 48]: [600, 0, 1, 100] }, e: {} }, d, d + 2);
  ok(o7.unk === 600 && o7.tot === 0, "a missing 25-hour day: its last hour counted as not known (" + JSON.stringify([o7.unk, o7.tot]) + ')');
  ok(o3.unk === 900 && o4.unk === 600 && Math.abs(o4.s[3] - 300) < 1e-6, 'a day missing between days read, and an hour a room\'s calls don\'t cover: their firing not known (' + o3.unk + ', ' + o4.unk + ')');
  let threw = false; for (let n = 0; n < file.length; n++) { try { ohDecode(ab(file.subarray(0, n))) } catch (e) { threw = true } }
  ok(!threw, 'the hours file cut short at every byte: read as far as it goes');
}
// each room's days (roomsParse): the whole file, or its mark and the blocks from a day on (the first load)
{ const row = (rm, a, lw, t, g, bl) => { const b = Buffer.alloc(10); b.writeUInt16LE(rm, 0); b.writeUInt16LE(a, 2); b.writeUInt16LE(lw, 4); b[6] = t; b[7] = g; b.writeUInt16LE(bl, 8); return b };
  const blk = (day, rows) => Buffer.concat([Buffer.from([day & 255, day >> 8, rows.length]), ...rows]);
  const b1 = blk(9700, [row(3, 60, 30, 110, 112, 15), row(4, 0, 0, 255, 255, 65535)]), b2 = blk(9701, [row(3, 10, 5, 108, 112, 600)]), b3 = blk(9701, [row(3, 20, 5, 108, 112, 600)]);
  const all = roomsParse(ab(Buffer.concat([Buffer.from('HKR2'), b1, b2, b3]))), part = roomsParse(ab(Buffer.concat([Buffer.from('HKR2'), b2, b3])));
  ok(all.length === 3 && JSON.stringify(all.find(r => r[0] === 9701)) === JSON.stringify([9701, 3, 20, 5, 17, 18, 600]) && all.find(r => r[1] === 4)[4] === null && all.find(r => r[1] === 4)[6] === null
    && JSON.stringify(part) === JSON.stringify(all.filter(r => r[0] >= 9701)) && roomsParse(new ArrayBuffer(0)).length === 0,
    "room days: a day read twice keeps its last; the days from one on read as the same rows as the whole file's; nothing from nothing");
}
console.log(fails ? '\n' + fails + ' failed' : '\nall passed');
process.exit(fails ? 1 : 0);
