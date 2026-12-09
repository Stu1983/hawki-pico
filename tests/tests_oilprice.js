/* node tests/tests_oilprice.js firmware/common.js.html - the month chart's price, common.js monthPpl(): one rule for the
   dashboard and the history page. v1.3.230: August was 28 L at £32 on the dashboard (today's receipt) and £17 on the
   history page (the receipt in force then) (Stu's screens, 9 Dec 2026). */
const fs = require('fs'), vm = require('vm'), path = require('path');
const cp = process.argv[2] || 'firmware/common.js.html', dir = path.dirname(cp);
const src = fs.readFileSync(cp, 'utf8');
let fails = 0;
const ok = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) fails++ };
const i = src.indexOf('function dlvMatch('), j2 = src.indexOf('\n', src.indexOf('function needFills(', i));
ok(src.indexOf('function costPpl(') > i && src.indexOf('function costPpl(') < j2, 'costPpl inside the block');
ok(i > 0 && j2 > i, 'common.js has dlvMatch, rcptPpl, monthPpl and needFills');
const c = { H: 3600 };
vm.createContext(c);
vm.runInContext(src.slice(i, j2), c);
const A = 'aa:00:00:00:00:01', B = 'aa:00:00:00:00:02', r = x => Math.round(x * 100) / 100;
const D = { [A]: [{ t: 1000, litres: 500, ppl: 60 }, { t: 3000, litres: 500, total: 560 }, { t: 2000, litres: 0, ppl: 99 }],
  [B]: [{ t: 2500, litres: 300, ppl: 80 }] };
ok(r(c.monthPpl(D, [A], [A, B], 70, 2500)) === 60, 'a time between two receipts: the one in force then');
ok(r(c.monthPpl(D, [A], [A, B], 70, 3000)) === 112 && r(c.monthPpl(D, [A], [A, B], 70, 9e9)) === 112, 'on or after the newest: the newest (a forecast month: the chart passes now)');
ok(r(c.monthPpl(D, [A], [A, B], 70, 500)) === 60, 'before every receipt: the oldest');
ok(r(c.monthPpl(D, [A], [A, B], 70, 2200)) === 60, 'a record of 0 litres is no oil in the tank: skipped (Codex: 99p here on one page, 60p on the other)');
ok(r(c.monthPpl(D, [A, B], [A, B], 70, 2700)) === 80, 'all tanks: every shown tank\'s receipts together');
ok(r(c.monthPpl(D, ['cc'], [A, B], 70, 2700)) === 80, 'no receipt of the shown tanks: any tank\'s');
ok(c.monthPpl({}, [A], [A], 70, 2700) === 70 && c.monthPpl(null, [A], [A], 70, 2700) === 70, 'no receipts at all: today\'s quote');
ok(c.monthPpl({}, [A], [A], undefined, 2700) === null, 'nothing at all: no price');
/* a receipt saved with a total and no litres: its litres from the delivery the readings show (the nearest within 36 h),
   as the Deliveries list prices it (Codex: £28 on the month chart against 60p/L on the Deliveries page) */
const H = 3600, T0 = 1.8e9, D2 = { [A]: [{ t: T0, litres: null, ppl: null, total: 300 }] }, F2 = { [A]: [{ t: T0 + 5 * H, add: 500 }] };
ok(r(c.monthPpl(D2, [A], [A], 100, T0 + 9e5, F2)) === 60, 'total, no litres: litres from the matched delivery (60p, not the 100p quote)');
ok(c.monthPpl(D2, [A], [A], 100, T0 + 9e5, null) === 100, '...without the deliveries it cannot be priced: the quote');
ok(c.monthPpl(D2, [A], [A], 100, T0 + 9e5, { [A]: [{ t: T0 + 40 * H, add: 500 }] }) === 100, '...a delivery over 36 h away is not its delivery');
ok(c.needFills(D2, [A]) && !c.needFills(D, [A, B]) && !c.needFills(null, [A]), 'needFills: only for such a receipt (the dashboard works the deliveries out only then)');
/* dlvMatch is hist.html's old match(), moved: the same pairing */
const recs = [{ t: T0 }, { t: T0 + 10 * H }, { t: T0 + 100 * H }], fills = [{ t: T0 + 9 * H, add: 1 }, { t: T0 + 1 * H, add: 2 }, { t: T0 + 300 * H, add: 3 }];
const m = c.dlvMatch(recs, fills, A).map(x => [x.t, x.f && x.f.add, x.r && x.r.t]);
ok(JSON.stringify(m) === JSON.stringify([[T0 + 10 * H, 1, T0 + 10 * H], [T0, 2, T0], [T0 + 300 * H, 3, null], [T0 + 100 * H, null, T0 + 100 * H]]) && recs.length === 3, 'dlvMatch: nearest record within 36 h per delivery, the rest alone; the records passed in left as they were');
/* both pages call it, each with the tanks its chart shows */
const ui = fs.readFileSync(path.join(dir, 'ui.html'), 'utf8'), hist = fs.readFileSync(path.join(dir, 'hist.html'), 'utf8');
ok(/priceAt:at=>monthPpl\(DLV&&DLV\.d,\[t\.mac\],[^;]*,at,\{\[t\.mac\]:A&&A\.fills\}\)/.test(ui) && /priceAt:at=>monthPpl\(DLV&&DLV\.d,ts\.map\(x=>x\.mac\),[^;]*,at,TF\)/.test(ui) && /TF=!needFills\(DLV&&DLV\.d,ts\.map\(x=>x\.mac\)\)\?null:TFC&&TFC\.k===tk\?TFC\.v:\(TFC=\{k:tk,v:Object\.fromEntries\(ts\.map\(\(t,k\)=>\[t\.mac,analyse\(series\[k\]/.test(ui) && /t\.level!==16383&&\(!s\.length\|\|now-t\.age>s\[s\.length-1\]\[0\]\)\)s\.push/.test(ui), 'the dashboard\'s month charts (one tank, all tanks) use monthPpl with each tank\'s deliveries');
ok(/function priceAt\(t\)\{return T\?monthPpl\(D,T\.all\?T\.tanks\.map\(x=>x\.mac\):\[T\.mac\][^;]*,t,T\.all\?TF:\{\[T\.mac\]:A&&A\.fills\}\)/.test(hist) && /const match=dlvMatch;/.test(hist) && !/function match\(/.test(hist) && /drawMonthsTo\([^)]*\{priceAt\}\)/.test(hist), 'the history page\'s month chart uses monthPpl');
/* the Costing tiles (v1.3.231): the dashboard's oilPrice and the history page's running cost by the same rule, the newest
   receipt (at Infinity), with each page's deliveries for total-only receipts; the history page's "Last price paid" skips 0 litres */
ok(/function oilPrice\(macs,F\)\{return costPpl\(DLV\?DLV\.d:\{\},macs,S\.tanks\.map\(t=>t\.mac\),S\.price&&S\.price\.now&&S\.price\.now\[2\],F\)\}/.test(ui), 'dashboard oilPrice is costPpl');
ok(r(c.costPpl(D, [A], [A, B], 70).p) === 112 && c.costPpl(D, [A], [A, B], 70).src === 'at 112p/L paid' && c.costPpl(D, ['cc'], [B], 70).src === 'at 80p/L paid' && c.costPpl({}, [A], [A], 70).src === 'at 70p/L quoted' && c.costPpl({}, [A], [A], null) === null, 'costPpl: own newest, any tank, quote (labelled), nothing');
ok(r(c.costPpl({ [A]: [{ t: 1, litres: 500, ppl: 60 }, { t: 2, litres: null, ppl: 90 }] }, [A], [A], null).p) === 90, 'a price with no litres and no delivery seen: still the newest price (Codex: last price 60p beside running cost 90p)');
ok(/todayCost\(A,ok,t\?\[t\.mac\]:[^;]*,t\?\{\[t\.mac\]:A&&A\.fills\}:null\)/.test(ui) && /todayCost\(A,ok,ts\.map\(x=>x\.mac\),TF\)/.test(ui) && ui.indexOf('TF=!needFills') < ui.indexOf('todayCost(A,ok,ts.map'), 'both dashboard Costing tiles pass their tanks and deliveries (TF worked out before it is used)');
ok(/const cp=T\?costPpl\(D,T\.all\?T\.tanks\.map\(x=>x\.mac\):\[T\.mac\],\(S&&S\.tanks\|\|\[\]\)\.map\(x=>x\.mac\),S&&S\.price&&S\.price\.now&&S\.price\.now\[2\],T\.all\?TF:\{\[T\.mac\]:A&&A\.fills\}\)/.test(hist) && /' average\\n'\+cp\.src;/.test(hist) && /dl=deliveries\(\)\.filter\(x=>x\.r&&rcptPpl\(x\.r,x\.f\)!=null\),last=dl\[0\]/.test(hist) && /c_last'\)\.textContent=rcptPpl\(last\.r,last\.f\)/.test(hist), 'history Costing tile: costPpl, its label from it; last price paid by rcptPpl (the same receipt)');
ok(r(c.monthPpl(D, [A], [], null, Infinity)) === 112 && r(c.monthPpl(D2, [A], [], null, Infinity, F2)) === 60, 'at Infinity: the newest receipt (with its delivery\'s litres when it has none)');
ok(c.zeroLitres({ [A]: [{ t: 1, litres: 0, ppl: 60 }] }, [A]) && !c.zeroLitres({ [A]: [{ t: 1, litres: 0, ppl: 60 }, { t: 2, litres: 500 }] }, [A]) && !c.zeroLitres({}, [A]) && !c.zeroLitres({ [A]: [{ t: 1, litres: 0 }] }, [A]), 'zeroLitres: only when every record is 0 litres with a price (a real delivery without its price: ask for the price, Codex)');
process.exit(fails ? 1 : 0);
