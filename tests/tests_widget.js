// node tests/tests_widget.js  - the Scriptable widget (firmware/widget.js.html), run against stand-ins for Scriptable's
// classes: what it shows for one tank, several, a tank switched off, no tanks, the monitor out of reach (the last figures,
// marked as old), the order-by colours, the lock-screen sizes, and the address from the widget's parameter.
const fs = require('fs'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, '..', 'firmware', 'widget.js.html'), 'utf8');
let fails = 0; const ok = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) fails++ };

function run({ state, fail, family = 'small', param = '', cache = null, now = Date.parse('2026-11-18T12:00:00Z'), inApp = false, answers = [], served = null, code = src, icloud = false, down = [] }) {
  const texts = [], files = { ...(cache ? { '/docs/hawki-widget.json': cache } : {}) }, asked = [], alerts = [];
  /* Scriptable's Alert: records what it was asked, answers from `answers` in turn (0 = the first action, -1 = cancel) */
  class Alert { constructor() { this.acts = []; alerts.push(this) } addAction(s) { this.acts.push(s) } addCancelAction(s) { this.cancel = s } async presentAlert() { return answers.length ? answers.shift() : -1 } }
  const fmFor = dir => ({ documentsDirectory: () => dir, joinPath: (a, b) => a + '/' + b,
      writeString: (p, s) => { files[p] = s }, readString: p => { if (!(p in files)) throw new Error('none'); return files[p] } });
  class Color { constructor(h) { this.hex = h } static dynamic(a) { return a } }
  class Stack {
    constructor() { this.items = [] }
    addText(s) { const t = { s, textColor: null }; texts.push(t); this.items.push(t); return t }
    addStack() { const k = new Stack(); this.items.push(k); return k }
    addSpacer() {} bottomAlignContent() {}
    addImage(i) { return { i } }
  }
  class ListWidget extends Stack { async presentSmall() {} }
  const env = {
    args: { widgetParameter: param }, config: { widgetFamily: family, runsInWidget: !inApp },
    FileManager: { local: () => fmFor('/docs'), iCloud: () => { if (!icloud) throw new Error('iCloud is off'); return fmFor('/icloud') } },
    module: { filename: (icloud ? '/icloud' : '/docs') + '/Oil.js' }, Alert,
    Request: class { constructor(u) { asked.push(u); this.u = u } async loadJSON() { if (fail || down.some(d => this.u.startsWith(d))) throw new Error('The request timed out.'); return state }
      async loadString() { if (served == null) throw new Error('The request timed out.'); return served } },
    Color, ListWidget, Font: { systemFont: n => n, boldSystemFont: n => n },
    Size: class {}, Rect: class {}, Path: class { addRoundedRect() {} },
    DrawContext: class { addPath() {} setFillColor() {} fillPath() {} getImage() { return {} } },
    Script: { setWidget(w) { env.out = w }, complete() {} },
    ListWidgetShown: null,
  };
  const RealDate = Date;
  global.Date = class extends RealDate { constructor(...a) { super(...(a.length ? a : [now])) } static now() { return now } };
  const fn = new (Object.getPrototypeOf(async function () {}).constructor)(...Object.keys(env), code);
  return fn(...Object.values(env)).then(() => { global.Date = RealDate; return { texts, out: env.out, files, asked, alerts, all: texts.map(t => t.s).join(' | ') } });
}

const tank = (o) => Object.assign({ mac: 'aa:bb:cc:00:00:01', name: 'Tank 1', litres: 611.4, percent: 46, age: 720, order_by: new Date(2026, 11, 29, 9).toISOString(), cfg: {} }, o);
(async () => {
  let r = await run({ state: { primary: 'aa:bb:cc:00:00:01', tanks: [tank()] } });
  ok(/611/.test(r.all) && /46%/.test(r.all) && /Tank 1/.test(r.all), 'one tank: litres, % and its name (' + r.all + ')');
  ok(/Order by Tue 29 Dec/.test(r.all) && /read 12 min ago/.test(r.all), '...the order-by date and how old the reading is');
  ok(r.asked[0] === 'http://hawki-pico.local/api/state' && r.out.url === 'http://hawki-pico.local/', 'asks hawki-pico.local; a tap opens the page');
  ok(JSON.parse(r.files['/docs/hawki-widget.json']).v.litres === 611, 'keeps the figures for when it can\'t reach the monitor');

  r = await run({ state: { primary: 'all', tanks: [tank(), tank({ mac: 'b', name: 'Tank 2', litres: 300, percent: 25, order_by: new Date(2026, 11, 20, 9).toISOString() })] } });
  ok(/2 tanks/.test(r.all) && /911/.test(r.all) && /Order by Sun 20 Dec/.test(r.all), 'both tanks on the dashboard: added together, the earlier order date (' + r.all + ')');
  ok(/ 36% /.test(' '+r.texts.map(t=>t.s).join(' ')+' '), '...% of the two together, 911 of 2,529 L (' + r.all + ')');

  r = await run({ state: { primary: 'all', tanks: [tank(), tank({ mac: 'b', name: 'Tank 2', litres: 900, cfg: { mode: 'off' } })] } });
  ok(/611/.test(r.all) && !/1511/.test(r.all), 'a tank switched off is left out (' + r.all + ')');

  r = await run({ state: { primary: 'all', tanks: [tank({ litres: 0, percent: 0, cfg: { capacity_l: 1000 } }), tank({ mac: 'b', name: 'Tank 2', litres: 500, percent: 50, cfg: { capacity_l: 1000 } })] } });
  ok(/ 25% /.test(' ' + r.texts.map(t => t.s).join(' ') + ' '), 'an empty tank still counts towards the % (0 + 500 of 2,000 L: 25%) (' + r.all + ')');
  r = await run({ state: { primary: 'aa:bb:cc:00:00:01', tanks: [tank({ litres: null, percent: null }), tank({ mac: 'b', name: 'Tank 2', litres: 500 })] } });
  ok(/Tank 1/.test(r.all) && /No reading yet/.test(r.all) && !/500/.test(r.all), 'the chosen tank has no reading yet: says so, never shows another (' + r.all + ')');
  r = await run({ state: { primary: 'all', tanks: [tank({ litres: null }), tank({ mac: 'b', name: 'Tank 2', litres: 500 })] } });
  ok(/2 tanks/.test(r.all) && /No reading yet/.test(r.all), 'all tanks, one without a reading: no part-total passed off as the whole (' + r.all + ')');
  r = await run({ state: { primary: null, tanks: [] } });
  ok(/No tanks added yet/.test(r.all), 'no tanks: says so');

  const cache = JSON.stringify({ pico: 'http://hawki-pico.local', at: Date.parse('2026-11-18T08:30:00Z'), v: { name: 'Tank 1', litres: 615, percent: 47, orderBy: new Date(2026, 11, 29, 9).toISOString(), age: 60 } });
  r = await run({ fail: true, cache });
  const asOf = r.texts.find(t => /as of/.test(t.s));
  ok(/615/.test(r.all) && asOf && asOf.textColor.hex === '#c98a1a', 'out of reach: the last figures, marked "as of" in amber (' + r.all + ')');
  const old = JSON.stringify({ pico: 'http://hawki-pico.local', at: new Date(2026, 10, 16, 8, 30).getTime(),  /* (local: the widget shows the phone's time) */ v: { name: 'Tank 1', litres: 640, percent: 49, orderBy: null, age: 60 } });
  r = await run({ fail: true, cache: old });
  ok(/as of Mon 08:30/.test(r.all), 'old figures from earlier in the week: the day too (' + r.all + ')');
  r = await run({ fail: true, cache: JSON.stringify({ pico: 'http://hawki-pico.local', at: new Date(2026, 10, 1, 8, 30).getTime(), v: { name: 'Tank 1', litres: 700, percent: 53, age: 60 } }) });
  ok(/as of 1 Nov/.test(r.all), 'older still: the date (' + r.all + ')');
  r = await run({ fail: true, cache: old, param: 'http://192.168.1.99' });
  ok(/Can't reach the monitor/.test(r.all) && !/640/.test(r.all), 'another monitor\'s address: never shows the figures kept for this one (' + r.all + ')');
  r = await run({ fail: true, cache: old, family: 'accessoryInline' });
  ok(/as of Mon/.test(r.all), 'lock screen, one line, old figures: says how old (' + r.all + ')');
  r = await run({ fail: true, cache: old, family: 'accessoryCircular' });
  ok(/old/.test(r.all), 'lock screen, round, old figures: marked "old" (' + r.all + ')');
  r = await run({ state: { primary: 'aa:bb:cc:00:00:01', tanks: [tank({ cfg: { mode: 'off' } }), tank({ mac: 'b', name: 'Tank 2', litres: 500 })] } });
  ok(/Tank 1/.test(r.all) && /611/.test(r.all), 'the tank picked on the dashboard, though switched off: still that one, as the dashboard shows (' + r.all + ')');
  r = await run({ fail: true });
  ok(/Can't reach the monitor/.test(r.all) && /home Wi-Fi/.test(r.all), 'out of reach with nothing kept: says so, and to check the home Wi-Fi');

  /* (v1.3.254: the dashboard's rule - "Order now" in red from a day before the date, amber within 14 days; "now" is 18 Nov 12:00 UTC) */
  for (const [ob, want, colour] of [['2026-11-19T11:00:00Z', /Order now/, '#c4423b'], ['2026-11-19T13:00:00Z', /Order by/, '#c98a1a'],
    [new Date(2026, 10, 25, 9).toISOString(), /Order by/, '#c98a1a'], ['2026-12-02T11:00:00Z', /Order by/, '#c98a1a'],
    ['2026-12-02T13:00:00Z', /Order by/, '#6b7385'], [new Date(2026, 11, 5, 9).toISOString(), /Order by/, '#6b7385'], [new Date(2026, 10, 10, 9).toISOString(), /Order now/, '#c4423b']]) {
    r = await run({ state: { primary: 'aa:bb:cc:00:00:01', tanks: [tank({ order_by: ob })] } });
    const t = r.texts.find(x => /Order/.test(x.s));
    ok(t && want.test(t.s) && t.textColor.hex === colour, ob.slice(0, 10) + ': "' + (t && t.s) + '" in ' + colour);
  }
  /* a standby tank with oil: switch to it, as the dashboard says (v1.3.254); not one under its reorder level, nor in the all-tanks view */
  const spare = (l, mode = 'standby') => tank({ mac: 'b', name: 'Spare', litres: l, cfg: { capacity_l: 1300, reserve_l: 200, mode } });
  for (const [label, st, want] of [
    ['standby with 500 L, the date 12 h ahead', { primary: 'aa:bb:cc:00:00:01', tanks: [tank({ order_by: '2026-11-19T00:00:00Z' }), spare(500)] }, /^Switch to Spare now$/],
    ['...the date 10 days ahead', { primary: 'aa:bb:cc:00:00:01', tanks: [tank({ order_by: '2026-11-28T09:00:00Z' }), spare(500)] }, /^Switch to Spare by Sat 28 Nov$/],
    ['standby under its reorder level (150 L): order', { primary: 'aa:bb:cc:00:00:01', tanks: [tank({ order_by: '2026-11-19T00:00:00Z' }), spare(150)] }, /^Order now$/],
    ['the spare switched off: order', { primary: 'aa:bb:cc:00:00:01', tanks: [tank({ order_by: '2026-11-19T00:00:00Z' }), spare(500, 'off')] }, /^Order now$/]]) {
    r = await run({ state: st });
    const t = r.texts.find(x => /Order|Switch/.test(x.s));
    ok(t && want.test(t.s), label + ': "' + (t && t.s) + '"');
  }
  /* a newer widget on the monitor (v1.3.255): "new version" on the widget; run in Scriptable, it asks, and only "Update" writes */
  {
    const V = +/\nconst WIDGET_V = (\d+);/.exec(src)[1], core = fs.readFileSync(path.join(__dirname, '..', 'firmware', 'core.py'), 'utf8');
    ok(+(/\nWIDGET_V = (\d+)/.exec(core) || [])[1] === V, 'the monitor\'s WIDGET_V (core.py) is this script\'s, ' + V);
    const wr = fs.readFileSync(path.join(__dirname, '..', 'firmware', 'webreq.py'), 'utf8');
    ok(src.split("'http://hawki-pico.local'").length === 2 && /\nconst PICO_DEFAULT = 'http:\/\/hawki-pico\.local';/.test(src) && wr.includes(`sub=(b"'http://hawki-pico.local'", ("'http://%s.local'" % HOSTNAME).encode())`) && src.indexOf("'http://hawki-pico.local'") + 30 < 2048,
      'the monitor puts its name in the one place: PICO_DEFAULT, within the first 2 KB it reads (webreq.py /widget.js, core.send_file sub)');
    const st = n => ({ primary: 'aa:bb:cc:00:00:01', tanks: [tank()], widget_v: n });
    /* the monitor's copy, as webreq.py hands it out: its own name put in, and (here) the next version */
    const next = src.replace("'http://hawki-pico.local'", "'http://oil.local'").replace('\nconst WIDGET_V = ' + V + ';', '\nconst WIDGET_V = ' + (V + 1) + ';');
    r = await run({ state: st(V) });
    ok(!/new version/.test(r.all) && !r.alerts.length, 'the same version: nothing said (' + r.all + ')');
    r = await run({ state: st(V + 1) });
    ok(/read 12 min ago · new version/.test(r.all) && !r.alerts.length && !('/docs/Oil.js' in r.files), 'a newer one, as the widget: "new version" under the reading, nothing asked or written');
    r = await run({ state: st(V + 1), fail: false });
    r = await run({ state: st(V + 1), fail: true, cache: r.files['/docs/hawki-widget.json'] });
    ok(/as of .* · new version/.test(r.all), '...out of reach: still said, from what was kept (' + r.all + ')');
    r = await run({ state: st(V + 1), inApp: true, answers: [-1], served: next });
    ok(r.alerts.length === 1 && /newer version/.test(r.alerts[0].message) && !('/docs/Oil.js' in r.files) && !r.asked.some(u => /widget\.js/.test(u)), 'run in Scriptable, "Not now": nothing fetched or written');
    const mine = src.replace("'http://hawki-pico.local'", "'http://192.168.1.50'");
    r = await run({ state: st(V + 1), inApp: true, answers: [0, 0], served: next, code: mine });
    const w = r.files['/docs/Oil.js'] || '';
    ok(r.asked.includes('http://192.168.1.50/widget.js') && w.includes('\nconst WIDGET_V = ' + (V + 1) + ';') && w.includes("\nconst PICO_DEFAULT = 'http://192.168.1.50';") && !w.includes('oil.local') && r.alerts[1].title === 'Updated',
      '"Update": the monitor\'s copy written over this script, keeping the address it was set up with (' + (r.alerts[1] && r.alerts[1].title) + ')');
    r = await run({ state: st(V + 1), inApp: true, answers: [0, 0], served: next, icloud: true });
    ok(/WIDGET_V = /.test(r.files['/icloud/Oil.js'] || '') && !('/docs/Oil.js' in r.files), '...a script kept in iCloud: written there');
    for (const [label, bad] of [['not newer', src], ['not this widget', '<html>Not found</html>'], ['cut short', next.slice(0, 3000)]]) {
      r = await run({ state: st(V + 1), inApp: true, answers: [0, 0], served: bad });
      ok(!('/docs/Oil.js' in r.files) && r.alerts[1] && r.alerts[1].title === 'Not updated', 'the monitor\'s copy ' + label + ': nothing written, says so (' + (r.alerts[1] && r.alerts[1].message) + ')');
    }
    r = await run({ state: st(V + 1), param: 'http://192.168.1.57' });
    const kept = r.files['/docs/hawki-widget.json'];
    r = await run({ state: st(V + 1), inApp: true, answers: [0, 0], served: next, cache: kept, down: ['http://hawki-pico.local'] });
    ok(r.asked[0] === 'http://hawki-pico.local/api/state' && r.asked[1] === 'http://192.168.1.57/api/state' && r.asked.includes('http://192.168.1.57/widget.js') && /WIDGET_V = /.test(r.files['/docs/Oil.js'] || ''),
      'a widget set up with an address in its Parameter, then run in Scriptable (no Parameter there), its own address not answering: the last one used, and updated');
    r = await run({ state: st(V + 1), inApp: true, answers: [0, 0], served: next, cache: kept });
    ok(r.asked[0] === 'http://hawki-pico.local/api/state' && r.asked.includes('http://hawki-pico.local/widget.js') && !r.asked.some(u => /192\.168\.1\.57/.test(u)),
      '...its own address answering (two monitors, one script each): that one, never the other\'s');
    /* an address with a quote in it: the updated script still runs, with the same address */
    const odd = "http://example.local/o'neil$&";
    r = await run({ state: st(V + 1), inApp: true, answers: [0, 0], served: next, code: src.replace("'http://hawki-pico.local'", () => JSON.stringify(odd)) });
    let pd = null;try { pd = new Function(r.files['/docs/Oil.js'].split('\n').find(l => l.startsWith('const PICO_DEFAULT')) + '\nreturn PICO_DEFAULT')() } catch (e) { pd = String(e) }
    ok(pd === odd, 'an address with a quote, $& in it: the updated script keeps it, and still parses (' + pd + ')');
    r = await run({ state: st(V + 1), inApp: true, answers: [0, 0], served: next, code: src.replace("'http://hawki-pico.local'", () => JSON.stringify('http://a\rb')) });
    try { pd = new Function(r.files['/docs/Oil.js'].split('\n').find(l => l.startsWith('const PICO_DEFAULT')) + '\nreturn PICO_DEFAULT')() } catch (e) { pd = String(e) }
    ok(pd === 'http://a\rb', '...a carriage return in it (Codex): still parses');
    r = await run({ state: st(V + 1), inApp: true, answers: [0, 0], served: "// HAWKi oil widget\nconst WIDGET_V = 99;\nconst PICO_DEFAULT = 'http://x.local';\nScript.complete();\n" });
    ok(!('/docs/Oil.js' in r.files) && r.alerts[1].title === 'Not updated', 'a stub with the right markers but nothing else (Codex): not written');
    r = await run({ state: st(V), param: 'http://192.168.1.57' });
    r = await run({ state: st(V), cache: r.files['/docs/hawki-widget.json'] });
    ok(r.asked[0] === 'http://hawki-pico.local/api/state', '...as the widget, no Parameter: its own address, never the last one used');
    r = await run({ state: st(V + 1), inApp: true, answers: [0, 0], served: null });
    ok(!('/docs/Oil.js' in r.files) && r.alerts[1].title === 'Not updated', 'out of reach while updating: nothing written');
  }
  r = await run({ state: { primary: 'aa:bb:cc:00:00:01', tanks: [tank({ order_by: null })] } });
  ok(!/Order/.test(r.all), 'no forecast yet (the dashboard not opened): no order-by line');

  r = await run({ state: { primary: 'aa:bb:cc:00:00:01', tanks: [tank()] }, family: 'accessoryRectangular' });
  ok(r.texts.length === 3 && /Oil 611 L/.test(r.texts[0].s) && /Order by/.test(r.texts[1].s), 'lock screen (rectangular): three short lines (' + r.all + ')');
  r = await run({ state: { primary: 'aa:bb:cc:00:00:01', tanks: [tank()] }, family: 'accessoryInline' });
  ok(r.texts.length === 1 && r.texts[0].s === 'Oil 611 L · 46%', 'lock screen (one line): "' + r.texts[0].s + '"');
  r = await run({ state: { primary: 'aa:bb:cc:00:00:01', tanks: [tank()] }, param: ' http://192.168.1.57/ ' });
  ok(r.asked[0] === 'http://192.168.1.57/api/state' && r.out.url === 'http://192.168.1.57/', 'an address in the widget\'s parameter is used, tidied');
  process.exit(fails ? 1 : 0);
})();
