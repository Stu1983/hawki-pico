// The Rooms page's all-rooms answer and each room's warm-up / heat loss (hist.html: rqBlock, rqDecode, rqaDecode,
// outsideAt, roomHeat). No npm packages needed: the functions are taken from the page and run here.
process.env.TZ = 'UTC';
const fs = require('fs'), path = require('path');
const s = fs.readFileSync(path.join(__dirname, '..', 'firmware', 'hist.html'), 'utf8');
const grab = n => { const i = s.indexOf('function ' + n + '('); if (i < 0) throw new Error('no ' + n); let d = 0; const j = s.indexOf('{', i); for (let k = j; k < s.length; k++) { if (s[k] === '{') d++; else if (s[k] === '}') { d--; if (!d) return s.slice(i, k + 1) } } };
eval(['rqBlock', 'rqDecode', 'rqaDecode', 'outsideAt', 'roomHeat'].map(grab).join('\n'));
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
console.log(fails ? '\n' + fails + ' failed' : '\nall passed');
process.exit(fails ? 1 : 0);
