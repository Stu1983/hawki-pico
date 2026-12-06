// The stamps the pages add to data requests so the browser keeps the answers (common.js.html: dataKey, dataV, and the
// fetch wrapper). No npm packages needed.
const fs = require('fs'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, '..', 'firmware', 'common.js.html'), 'utf8');
const grab = n => { const i = src.indexOf('function ' + n + '('); let d = 0; const j = src.indexOf('{', i); for (let k = j; k < src.length; k++) { if (src[k] === '{') d++; else if (src[k] === '}') { d--; if (!d) return src.slice(i, k + 1) } } };
eval(grab('dataKey') + '\n' + grab('dataV'));
let fails = 0; const ok = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) fails++ };
const st = { h: { 'c0:04:56:c4:0c:71': 'aa' }, c: { 'c0:04:56:c4:0c:71': 'cc' }, w: 'w0', w1: 'w1', ww: 'w2', wfw: 'w3', b: 'b0', bh: 'b1', th: 't0', tr: 't1', to: 't2', tk: 't3', ts: 't4', tq: '102.7', p: 'p0', ph: 'p1', d: 'd0', tn: 't5' };
const cases = [['/api/hist?mac=c0:04:56:c4:0c:71', 'aa'], ['/api/hist?mac=C0%3A04%3A56%3AC4%3A0C%3A71', 'aa'], ['/api/curve?mac=c0:04:56:c4:0c:71', 'cc'], ['/api/curve?mac=c0:04:56:c4:0c:71&tank_l=1300', 'cc'],
  ['/api/weather', 'w0'], ['/api/weather?f=1', 'w1'], ['/api/weather?f=w', 'w2'], ['/api/weather?f=fw', 'w3'], ['/api/boiler', 'b0'], ['/api/boiler?f=h', 'b1'],
  ['/api/tado?f=h', 't0'], ['/api/tado?f=r', 't1'], ['/api/tado?f=r&from=9795', 't1'], ['/api/tado?f=o', 't2'], ['/api/tado?f=k', 't3'], ['/api/tado?f=s', 't4'], ['/api/tado?f=qa&from=9803&to=9835', '102.7'], ['/api/prices', 'p0'], ['/api/prices?h=1', 'p1'], ['/api/deliveries', 'd0'], ['/api/tado?f=n', 't5']];
ok(cases.every(([u, k]) => dataKey(u, st) === k), 'each data answer has its stamp (' + cases.filter(([u, k]) => dataKey(u, st) !== k).map(c => c[0]).join(', ') + ')');
ok(dataV('/api/tado?f=qa&from=9803&to=9835', st) === '/api/tado?f=qa&from=9803&to=9835&v=102.7' && dataV('/api/weather', st) === '/api/weather?v=w0' && dataV('/api/tado?f=r&from=9795', st) === '/api/tado?f=r&from=9795&v=t1', 'added as ?v= or &v=');
const never = ['/api/state', '/api/deliveries?x=1', '/api/forecast', '/api/tado?f=now', '/api/tado?f=q&room=3&from=1&to=2', '/api/tado', '/api/tado/schedule', '/api/boiler/sensors', '/api/hist?mac=c0:04:56:c4:0c:71&since=5',
  '/api/hist?mac=ff:ff:ff:ff:ff:ff', '/api/weather?v=old', '/api/weather?f=zz', '/', '/common.js', 'https://example.org/api/weather', '/api/battlog?mac=x'];
ok(never.every(u => dataV(u, st) === u), 'never: the live state, the forecast, live rooms, changes, readings since a time, a tank it has no stamp for, one already stamped, other sites (' + never.filter(u => dataV(u, st) !== u).join(', ') + ')');
ok(dataV('/api/weather', null) === '/api/weather' && dataV('/api/weather', {}) === '/api/weather' && dataV('/api/tado?f=k', Object.assign({}, st, { tk: '0' })) === '/api/tado?f=k', 'no stamps (an older Pico, the shared view) or a file not there: asked for plainly');
// the wrapper: stamps come from each /api/state answer; none between a change (any non-GET) and a state asked for after it
const i = src.indexOf("if(typeof window!=='undefined'&&window.fetch&&!window.fetch.hv)"); let d = 0, e = -1; for (let k = src.indexOf('{', i); k < src.length; k++) { if (src[k] === '{') d++; else if (src[k] === '}') { d--; if (!d) { e = k + 1; break } } }
const seen = []; let stNow = st; const waits = [];
const resp = j => ({ ok: true, clone: () => ({ json: () => Promise.resolve(j) }) });
let slowNext = false, late = null;
global.window = { fetch: (u, o) => { seen.push(u); if (u === '/api/state') { if (slowNext) return new Promise(r => { late = () => r(resp({ st: Object.assign({}, st, { w: 'old' }) })) }); return Promise.resolve(resp({ st: stNow })) } if (o && o.method) return new Promise(r => waits.push(r)); return Promise.resolve(resp({})) } };
eval(src.slice(i, e));
const f = global.window.fetch, tick = () => new Promise(r => setTimeout(r, 0));
(async () => {
  f('/api/weather'); await f('/api/state'); await tick(); f('/api/weather'); f('/api/weather', { headers: {} }); f('/api/weather', { cache: 'reload' });
  const post = f('/api/delivery', { method: 'POST', body: '{}' }); f('/api/weather');
  stNow = Object.assign({}, st, { w: 'w8' }); await f('/api/state'); await tick(); f('/api/weather');  // (asked for while the change was under way: not trusted)
  waits[0](resp({})); await post; await tick(); f('/api/weather');
  stNow = Object.assign({}, st, { w: 'w9' }); await f('/api/state'); await tick(); f('/api/weather');
  ok(JSON.stringify(seen) === JSON.stringify(['/api/weather', '/api/state', '/api/weather?v=w0', '/api/weather?v=w0', '/api/weather', '/api/delivery', '/api/weather', '/api/state', '/api/weather', '/api/weather', '/api/state', '/api/weather?v=w9']),
    'the wrapper: plain before any state; stamped from the state answer itself; plain when the request sets its own caching; plain from a change until a state asked for after it finished, then the new stamp (' + seen.join(' ') + ')');
  // a state asked for earlier that answers later: its older stamps never replace newer ones
  slowNext = true; const pa = f('/api/state'); slowNext = false;
  stNow = Object.assign({}, st, { w: 'new' }); await f('/api/state'); await tick();
  late(); await pa; await tick(); seen.length = 0; f('/api/weather');
  ok(seen[0] === '/api/weather?v=new', "an earlier state answering after a later one: the later one's stamps stay (" + seen[0] + ')');
  ok(global.window.fetch.hv === 1, 'wrapped once');
ok(dataKey('/api/deliveries?x=1', st) === null && dataKey('/api/tado?f=now', st) == null, 'deliveries with anything after it, and tado now (live), never stamped');
  console.log(fails ? '\n' + fails + ' failed' : '\nall passed'); process.exit(fails ? 1 : 0);
})();
