/* node tests/test_rs_fetch.js - v1.3.167: the Heating page's schedules (RS) fetched once however many ask at once, and a
   change saved from the page while that fetch is under way kept, a room taken out staying out. The page's own code
   (roomSched's first statement, the editor's put) taken out of hist.html and run. */
const fs = require('fs'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, '..', 'firmware', 'hist.html'), 'utf8');
let fails = 0;
const ok = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) fails++ };
const a = src.indexOf('async function roomSched(id){'), b = src.indexOf('if(!RS)return;', a);
ok(a > 0 && b > a, 'roomSched found');
const head = src.slice(a + 'async function roomSched(id){'.length, b);
const pm = src.match(/const put=(sc=>\{const f=v=>\{[^]*?\};if\(RSP\)RSP=RSP\.then\(f\);else RS=f\(RS\)\})/);
ok(!!pm, 'put found');
function world(file) {
  const W = { RS: null, RSP: null, fetches: 0, pend: [], file };
  W.fetch = () => { W.fetches++; return new Promise(r => W.pend.push(() => r({ ok: true, json: () => JSON.parse(JSON.stringify(W.file)) }))) };
  W.load = new Function('W', 'id', 'with(W){return (async()=>{' + head + 'return RS})()}');
  W.put = (id, sc) => new Function('W', 'id', 'sc', 'with(W){(' + pm[1] + ')(sc)}')(W, id, sc);
  W.flush = async () => { while (W.pend.length) { W.pend.shift()(); await new Promise(r => setTimeout(r, 0)) } await new Promise(r => setTimeout(r, 0)) };
  return W;
}
(async () => {
  let W = world({ '1': [1], '2': [2] });
  const ps = [W.load(W, '1'), W.load(W, '2'), W.load(W, '1'), W.load(W, '1'), W.load(W, '2'), W.load(W, '1')];
  await W.flush(); await Promise.all(ps);
  ok(W.fetches === 1 && W.RS && W.RS['2'][0] === 2 && W.RSP === null, 'six asking at once: one fetch (%d), the schedules kept'.replace('%d', W.fetches));
  W = world({ '1': [1], '2': [2] });
  const p1 = W.load(W, '1');
  W.put('1', null);
  await W.flush(); await p1;
  const after = await W.load(W, '1');
  ok(W.fetches === 1 && after && !('1' in after) && after['2'][0] === 2, 'a room taken out while the fetch is under way: stays out, the others there');
  W = world({ '1': [1], '2': [2] });
  const p2 = W.load(W, '1');
  W.put('1', [9]);
  await W.flush(); await p2;
  const r2 = await W.load(W, '1');
  ok(r2 && r2['1'][0] === 9 && r2['2'][0] === 2, 'a room changed while the fetch is under way: the change kept over the older copy');
  W = world({ '1': [1], '2': [2] });
  const pB = W.load(W, '2');  /* (room B's page waiting; room A's save comes back, its editor gone: no roomSched after it) */
  W.put('1', [7]);
  await W.flush();
  const rB = await pB;
  ok(rB && rB['2'][0] === 2 && rB['1'][0] === 7 && W.RSP === null, 'a save chained on while another room waits: that room still drawn, the change in, nothing left pending');
  W = world({ '1': [1] });
  W.RS = { '1': [1], '2': [2] };
  W.put('2', [5]);
  ok(W.fetches === 0 && W.RS['2'][0] === 5 && W.RS['1'][0] === 1, 'no fetch under way: changed in place');
  ok(/RS=null;RSP=null;dl\.close\(\);dl\.remove\(\);if\(ROOM\)await roomSched\(ROOM\);/.test(src), 'read again from tado: the old copy and any fetch under way dropped, the room drawn before the message');
  console.log(fails ? fails + ' failed' : 'all passed');
  process.exit(fails ? 1 : 0);
})();
