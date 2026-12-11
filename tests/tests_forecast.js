// node tests/tests_forecast.js  - the seasonal model in firmware/common.js.html, without a browser
const fs=require('fs'),vm=require('vm'),path=require('path');
const ctx={};vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname,'..','firmware','common.js.html'),'utf8')+';this.analyse=analyse;this.hwShape=hwShape;this.heatShape=heatShape;this.wxHeat=wxHeat;this.windFit=windFit;this.wxParseW=wxParseW;this.wxKey=wxKey;this.WX_BASE=WX_BASE;this.WX_LAG=WX_LAG;this.burnerLine=burnerLine;this.burnerHow=burnerHow;this.tryBack=tryBack;this.tryLines=tryLines;this.howText=howText;this.howLines=howLines;this.likeText=likeText;this.hasFc=hasFc;this.yearFor=yearFor;this.fcBody=fcBody;this.combine=combine;this.holdIsolated=holdIsolated;this.flatten=flatten;',ctx);
/* the suite runs at the production damping toward the usual (WX_G, v1.3.219); the few synthetic houses that heat exactly
   by the raw degree days (and the raw weather's own arithmetic: the lag) switch it off for their block, rawOn()..rawOff() */
const G0=vm.runInContext('WX_G',ctx),setG=g=>vm.runInContext('WX_G='+g,ctx),rawOn=()=>setG(1),rawOff=()=>setG(G0);
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};
const DAY=86400,H=3600,T=(y,m,d)=>new Date(y,m,d,12).getTime()/1000;
// a household: hot water 0.85 L/day in August (+25 % in Feb), heating only Sep-May
function series(from,to,heat){const p=[];let L=1000;for(let t=from;t<to;t+=H){const d=new Date(t*1000),m=d.getMonth();
 L-=(0.85/ctx.hwShape(T(2026,7,15))*ctx.hwShape(t)+(heat&&(m<5||m>7)?heat*ctx.heatShape(t):0))/24;p.push([t,L])}return p}
// 1. summer-only data: the forecast for next August is the measured baseline, not a heating guess
{const now=T(2026,8,1),A=ctx.analyse(series(T(2026,5,1),now,0),{now});
 ok(A.hw&&Math.abs(A.hw.perDay-0.85)<0.05,'summer baseline measured: '+(A.hw&&A.hw.perDay.toFixed(2))+' L/day');
 const aug=A.rate(T(2027,7,15)),jan=A.rate(T(2027,0,15));
 ok(Math.abs(aug-0.85)<0.1,'next August forecast '+aug.toFixed(2)+' L/day');
 ok(jan>4&&Number.isFinite(jan),'January still forecasts heating (typical share): '+jan.toFixed(1)+' L/day');
 ok(Number.isFinite(A.fc.ord||0),'no NaN with zero heating in the recent window')}
// 2. into the heating season: heating sized from recent use, summer still at the baseline
{const now=T(2026,10,16),A=ctx.analyse(series(T(2026,5,1),now,4),{now});
 ok(A.heatFit===1,'heating fitted from recent use');
 const jan=A.rate(T(2027,0,15)),exp=0.85/ctx.hwShape(T(2026,7,15))*ctx.hwShape(T(2027,0,15))+4*ctx.heatShape(T(2027,0,15));
 ok(Math.abs(jan-exp)/exp<0.1,'January '+jan.toFixed(2)+' vs true '+exp.toFixed(2));
 ok(Math.abs(A.rate(T(2027,6,15))-0.85)<0.15,'July back to hot water only: '+A.rate(T(2027,6,15)).toFixed(2))}
// 3. no summer data yet: falls back to the typical 15 % share
{const now=T(2026,10,16),A=ctx.analyse(series(T(2026,9,1),now,4),{now});
 ok(!A.hw&&A.recent>0&&Number.isFinite(A.rate(T(2027,0,15))),'no baseline: typical-share model, finite forecast')}
// 4. June: a heating week then a missed 29 L top-up must not drag the baseline far from 1 L/day
{const p=[];let L=500;const t0=T(2026,5,1);for(let t=t0;t<t0+24*DAY;t+=H){const d=(t-t0)/DAY;L-=(d<7?4:1)/24;if(Math.abs(t-T(2026,5,9))<H/2)L+=29;p.push([t,L])}
 const A=ctx.analyse(p,{now:t0+24*DAY});ok(A.hw&&A.hw.perDay>=0.8,'odd June: baseline '+(A.hw&&A.hw.perDay.toFixed(2))+' L/day (true hot water 1.0) is not too low')}
// 5. oil warming/cooling: a steady +-2 L drift across a month (about 6 C on a 600 L tank) moves the baseline under 20 %.
//    (Known limit: a one-way 8 L drift in a month would read ~28 % low; summer air temperature rarely shifts that much.)
{const p=[];const t0=T(2026,6,1);for(let t=t0;t<t0+30*DAY;t+=H){const d=(t-t0)/DAY;p.push([t,600-d-2*Math.cos(Math.PI*d/30)])}
 const A=ctx.analyse(p,{now:t0+30*DAY});ok(A.hw&&A.hw.perDay>0.8,'drifting July: baseline '+(A.hw&&A.hw.perDay.toFixed(2))+' L/day (true 1.0)')}
// 6. under 21 summer days: no baseline yet
{const p=[];const t0=T(2026,6,1);for(let t=t0;t<t0+16*DAY;t+=H)p.push([t,600-(t-t0)/DAY]);ok(!ctx.analyse(p,{now:t0+16*DAY}).hw,'16 summer days: no baseline yet')}
// 7. a second year using a steady 10 % more (older boiler): the forecast carries the 10 % on
{const p=[];let L=5000;const t0=T(2024,8,1),t1=T(2026,2,1);
 for(let t=t0;t<t1;t+=H){const yr2=t>=T(2025,8,1),d=new Date(t*1000),m=d.getMonth();
  const base=0.85/ctx.hwShape(T(2026,7,15))*ctx.hwShape(t)+(m<5||m>7?6*ctx.heatShape(t):0);
  L-=base*(yr2?1.1:1)/24;if(L<300)L+=3000;p.push([t,L])}
 const A=ctx.analyse(p,{now:t1});
 ok(A.useOwn&&Math.abs(A.k-1.1)<0.03&&A.kDays>100,'steady +10 % year: scaled by '+(A.k&&A.k.toFixed(3))+' over '+A.kDays+' days');
 const tt=T(2026,3,15),want=1.1*(0.85/ctx.hwShape(T(2026,7,15))*ctx.hwShape(tt)+6*ctx.heatShape(tt));
 ok(Math.abs(A.rate(tt)/want-1)<0.08,'April forecast '+A.rate(tt).toFixed(2)+' vs this year\'s rate '+want.toFixed(2)+' L/day');
 ok(A.fc&&A.fc.dry>t1,'one forecast, no extra margin added')}
// 8. heating follows the real weather: a fortnight 6 C colder than usual just before 'now'
rawOn();
{const norm=[9,8.5,7.5,5.5,3,1,0.3,0.4,1.5,4,6.5,8.5],now=T(2026,10,16);  /* usual degree days a day, by month */
 const rec={},fc={};const usualT=t=>{const m=new Date(t*1000).getMonth();return WX(norm[m])};function WX(dd){return ctx.WX_BASE-dd}
 for(let t=T(2026,5,1);t<now+DAY/2;t+=DAY){const tm=usualT(t)-(t>now-14*DAY?6:0);rec[ctx.wxKey(t)]=[tm-3,tm+3]}  /* (through today's date: stepping a day from noon reached it in London only because the October clock change moved the steps to 11:00) */
 for(let t=now;t<now+16*DAY;t+=DAY){const tm=usualT(t);fc[ctx.wxKey(t)]=[tm-3,tm+3]}  /* the forecast: back to normal */
 const h=ctx.wxHeat(rec,fc,norm);ok(typeof h==='function','wxHeat builds from 12 monthly averages');
 ok(ctx.wxHeat(rec,fc,[1,2])===null&&ctx.wxHeat(rec,fc,null)===null,'no usable averages: no weather model (built-in UK shape instead)');
 /* true use: 0.85 L/day hot water + 0.5 L per degree day */
 const per=0.5,p=[];let L=1200;for(let t=T(2026,5,1);t<now;t+=H){const v=rec[ctx.wxKey(t)],dd=Math.max(0,ctx.WX_BASE-(v[0]+v[1])/2);
  const m=new Date(t*1000).getMonth();L-=(0.85/ctx.hwShape(T(2026,7,15))*ctx.hwShape(t)+(m<5||m>7?per*dd:0))/24;p.push([t,L])}
 const A=ctx.analyse(p,{now,heat:h,wxName:'Coleraine'}),B=ctx.analyse(p,{now});
 const tj=T(2027,0,15),want=0.85/ctx.hwShape(T(2026,7,15))*ctx.hwShape(tj)+per*norm[0];
 ok(Math.abs(A.rate(tj)/want-1)<0.12,'after a cold snap, January with the weather: '+A.rate(tj).toFixed(2)+' vs true '+want.toFixed(2)+' (built-in UK shape says '+B.rate(tj).toFixed(2)+')');
 ok(A.rate(tj)<B.rate(tj),'the cold fortnight is not taken as the new normal');
 const t5=now+5*DAY,w5=0.85/ctx.hwShape(T(2026,7,15))*ctx.hwShape(t5)+per*norm[10];
 ok(Math.abs(A.rate(t5)/w5-1)<0.15,'next week follows the forecast: '+A.rate(t5).toFixed(2)+' vs '+w5.toFixed(2));
 ok(/Coleraine's weather: the 16-day forecast/.test(ctx.howText(A))&&/typical UK year/.test(ctx.howText(B)),'the words name the source: '+ctx.howText(A).slice(0,160))}
// 9. recent days missing their weather: the fit would be skewed, so the built-in shape is used instead
rawOff();
{const norm=[9,8.5,7.5,5.5,3,1,0.3,0.4,1.5,4,6.5,8.5],now=T(2026,10,16),rec={},fc={};
 for(let t=T(2026,5,1);t<now-7*DAY;t+=DAY)rec[ctx.wxKey(t)]=[2,8];
 const p=[];let L=900;for(let t=T(2026,5,1);t<now;t+=H){L-=3/24;p.push([t,L])}
 const A=ctx.analyse(p,{now,heat:ctx.wxHeat(rec,fc,norm),wxName:'Coleraine'});
 ok(A.wx===null&&/typical UK year/.test(ctx.howText(A)),'a week of missing weather: built-in shape, and the words say so')}
// 10. two tanks: one in use (6 L/day, in 3.5 L steps), one idle and jittering 0 / 2 / 7 L, starting later
{const now=T(2026,10,17),q=v=>Math.round(v/3.5)*3.5,a=[],b=[];let L=600;
 for(let t=now-20*DAY;t<=now;t+=H){L-=6/24*(new Date(t*1000).getHours()<7?0.2:1.3);a.push([t,q(L)])}
 const jit=[2.1,7.4,0,2.1,7.4,2.1,7.4,7.4,2.1,0];let i=0;for(let t=now-DAY;t<=now;t+=H)b.push([t+60,jit[i++%jit.length]]);
 const A1=ctx.analyse(a,{now}),AC=ctx.analyse(ctx.combine([a,b]),{now});
 ok(Math.abs(AC.avgs[3]-A1.avgs[3])<0.3&&Math.abs(AC.avgs[7]-A1.avgs[7])<0.3,'idle tank jitter does not move the combined use: 3-day '+AC.avgs[3].toFixed(2)+' vs '+A1.avgs[3].toFixed(2)+', 7-day '+AC.avgs[7].toFixed(2)+' vs '+A1.avgs[7].toFixed(2));
 ok(Math.abs(A1.avgs[3]-6)<0.6,'3-day use from a line through the readings, not two end readings: '+A1.avgs[3].toFixed(2)+' L/day (true 6)');
 const slow=[];let S2=500;for(let t=now-10*DAY;t<=now;t+=H){S2-=0.9/24;slow.push([t,q(S2)])}
 const fl=ctx.flatten(slow);ok(fl[0][1]-fl[fl.length-1][1]>5,'a tank slowly in use (0.9 L/day, summer hot water) is not flattened: '+(fl[0][1]-fl[fl.length-1][1]).toFixed(1)+' L over 10 days')}
// 11. full-day averages match the chart's bars; an isolated tank never counts as use but its deliveries do
{const now=T(2026,10,17)+3*H,p=[];let L=800;const per=[9,9,9,9,8.7,6.4,7.0];  /* the last three days: 8.7, 6.4, 7.0 */
 for(let d=0;d<per.length;d++)for(let h=0;h<24;h++){p.push([T(2026,10,10+d)-12*H+h*H,L]);L-=per[d]/24}p.push([now,L]);
 const A=ctx.analyse(p,{now});ok(Math.abs(A.avgs[3]-(8.7+6.4+7.0)/3)<0.25,'3-day average = the last 3 full days: '+A.avgs[3].toFixed(2)+' (bars 8.7, 6.4, 7.0 -> 7.37)');
 const a=p.map(x=>[x[0],x[1]]),b=p.map((x,i)=>[x[0]+60,(i%3?2.1:7.4)+(i>40?500:0)]);  /* isolated: jitter, and a 500 L delivery */
 const C=ctx.analyse(ctx.combine([a,b],[false,true]),{now});
 ok(Math.abs(C.avgs[3]-A.avgs[3])<0.2,'isolated tank jitter not counted: '+C.avgs[3].toFixed(2)+' vs '+A.avgs[3].toFixed(2));
 ok(C.fills.length===1&&Math.abs(C.fills[0].add-500)<10,'a delivery into the isolated tank still shows: '+(C.fills[0]&&Math.round(C.fills[0].add))+' L')}
// 12. isolated since a time: readings before it are left alone (marking it today must not rewrite past use)
{const now=T(2026,10,15),p=[];for(let i=0;i<=336;i++)p.push([now-14*DAY+i*H,600-2*i/24]);const cut=now;
 const h=ctx.holdIsolated(p,cut);ok(h.every((x,i)=>x[1]===p[i][1]),'isolated from now: none of the 14 days of use before it is changed');
 const h2=ctx.holdIsolated(p.concat([[now+H,572.3],[now+2*H,571.8]]),cut);ok(Math.abs(h2[h2.length-1][1]-(572+572.3+571.8)/3)<0.01,'readings from the isolation time on are held: '+h2[h2.length-1][1].toFixed(2));
 const all=ctx.holdIsolated(p,true);ok(all[all.length-1][1]>580,'true (older settings) still holds every reading');
 const C=ctx.analyse(ctx.combine([p],[cut]),{now});ok(C.recent>1.5,'use before the isolation time still counts: '+(C.recent||0).toFixed(2)+' L/day')}
// 13. right after a delivery the forecast starts from the new level, not the old one (median of the last 4 readings
//     straddled the delivery for the first 2 readings: 'Order now' straight after a fill)
{const now=T(2026,10,16),p=[];let L=200;for(let t=now-20*DAY;t<now-2*H;t+=H){L-=8/24;p.push([t,L])}const low=L;
 for(const k of [1,2,3]){const q=p.slice();for(let j=k;j>=1;j--)q.push([now-(j-1)*H,low+900-(k-j)*8/24]);
  const A=ctx.analyse(q,{now,reserve:200});
  ok(A.fills.length===1&&Math.abs(A.cur-(low+900))<5&&A.fc&&A.fc.ord>now+30*DAY,k+' reading(s) after a +900 L delivery: starts from '+Math.round(A.cur)+' L (real '+Math.round(low+900)+'), order '+(A.fc&&A.fc.ord?Math.round((A.fc.ord-now)/DAY)+' days away':'-'))}}
{const now=T(2026,10,16),p=[];let L=200;for(let t=now-20*DAY;t<now-2*H;t+=H){L-=8/24;p.push([t,L])}const low=L;
 p.push([now-H,low+400],[now,low+900]);const A=ctx.analyse(p,{now,reserve:200});  /* read once while the tanker was still pumping */
 ok(Math.abs(A.cur-(low+900))<5,'a delivery read part-way: starts from the full level '+Math.round(A.cur)+' L (real '+Math.round(low+900)+')')}
// A typical year's oil given in Config stands in for LAST YEAR: each month is forecast from its curve, scaled by how
// this year is running against it; a month with real readings from an earlier year goes by those alone, never mixed.
{const J=(y)=>T(y,0,15),monthSum=(f,y,m)=>{let s=0;const n=new Date(y,m+1,0).getDate();for(let d=1;d<=n;d++)s+=f(T(y,m,d));return s};
 /* a house: hot water 0.9 L/day in August (more in winter), and the rest of 2,100 L a year on heating; under(f) = that heating x f */
 const hwD=t=>0.9*ctx.hwShape(t),heatD=t=>(2100-0.9*1.125*365)/365*ctx.heatShape(t),curve=t=>hwD(t)+heatD(t),summer=t=>{const m=new Date(t*1000).getMonth();return m>=5&&m<=7},under=f=>t=>hwD(t)+(summer(t)?0:f*heatD(t)),  /* (heating off June to August, so August is hot water alone) */plain=t=>2100/365*(0.15*ctx.hwShape(t)/1.125+0.85*ctx.heatShape(t));
 const run=(from,to,f)=>{const p=[];let L=9000;for(let t=from;t<=to;t+=H){L-=f(t)/24;p.push([t,L])}return p};
 /* v1.3.206: a sudden loss (a theft, a leak) is not use: the forecast never learns from it - not the recent rate (100 L stolen
    2 days ago made 8 L/day read 15 and the forecast twice the house's use), not the typical year's scale, not next year's
    same dates */
 {const now=T(2026,11,8),mkp=(from,f,theft)=>{let sd=3;const rnd=()=>{sd=(sd*16807)%2147483647;return sd/2147483647-0.5};const p=[];let L=9000;
   for(let t=from;t<=now;t+=H){L-=f(t)/24;for(const th of theft)if(th<=t&&th>t-H)L-=100;p.push([t,L+0.5*rnd()])}return p};
  const flat=()=>8,th=[now-2.5*DAY];
  for(const span of [40,4]){const A0=ctx.analyse(mkp(now-span*DAY,flat,[]),{now}),A1=ctx.analyse(mkp(now-span*DAY,flat,th),{now});
   ok(/The (99|100|101) L lost suddenly in those days is left out/.test(ctx.howText(A1))&&!/lost suddenly/.test(ctx.howText(A0)),'...and the words say the loss was left out: '+(ctx.howText(A1).match(/[^.]*lost suddenly[^.]*/)||['(none)'])[0].slice(0,110));
   ok(A1.drops.length===1&&Math.abs(A1.rate(now+3*DAY)/A0.rate(now+3*DAY)-1)<0.03,'100 L stolen 2 days ago, '+span+' days of readings: the forecast as without it ('+A1.rate(now+3*DAY).toFixed(2)+' vs '+A0.rate(now+3*DAY).toFixed(2)+' L/day)')}
  const f=under(0.8),B0=ctx.analyse(mkp(T(2026,7,6),f,[]),{now,yearL:2100}),B1=ctx.analyse(mkp(T(2026,7,6),f,th),{now,yearL:2100});
  ok(/The (99|100|101) L lost suddenly in those days is left out/.test(ctx.howText(B1))&&ctx.howLines(B1).every(x=>x.length<=112),'...and said, on a line a phone shows whole');
  ok(B1.drops.length===1&&Math.abs(B1.kS-B0.kS)<0.01,'...with a typical year: the same scale ('+Math.round(B1.kS*100)+'% vs '+Math.round(B0.kS*100)+'%)');
  const n2=T(2027,11,8),pp=(theft)=>{let sd=3;const rnd=()=>{sd=(sd*16807)%2147483647;return sd/2147483647-0.5};const p=[];let L=9000;for(let t=T(2025,7,6);t<=n2;t+=H){L-=f(t)/24;for(const x of theft)if(x<=t&&x>t-H)L-=100;p.push([t,L+0.5*rnd()])}return p};
  const C0=ctx.analyse(pp([]),{now:n2}),C1=ctx.analyse(pp([T(2026,11,20)]),{now:n2}),d=T(2027,11,20);
  ok(C1.drops.length===1&&Math.abs(C1.rate(d)/C0.rate(d)-1)<0.03,'100 L stolen last 20 December: this 20 December\'s forecast as without it ('+C1.rate(d).toFixed(2)+' vs '+C0.rate(d).toFixed(2)+' L/day)')}
 /* v1.3.206: every way the forecast explains itself, in lines a phone shows whole (no-figure ones ran to 145-236 characters) */
 {const now=T(2026,11,8),mkp=from=>{const p=[];let L=9000;for(let t=from;t<=now;t+=H){L-=under(0.8)(t)/24;p.push([t,L])}return p};
  const cs=[['no summer of your own',ctx.analyse(mkp(now-40*DAY),{now})],['a summer of your own',ctx.analyse(mkp(T(2026,7,6)),{now})]];
  for(const [nm,A] of cs.slice())cs.push([nm+', with a place\'s weather',{...A,wx:'Newtownabbey'}]);
  cs.push(['earlier years, with weather',{...cs[1][1],useOwn:true,k:0.93,kDays:120,ownWx:'Newtownabbey',wx:'Newtownabbey'}]);
  for(const [nm,A] of cs){const L=ctx.howLines(A);ok(L.length>=2&&L.every(x=>x.length<=112)&&L.join('. ')+'.'===ctx.howText(A),nm+': '+L.length+' lines, the longest '+Math.max(...L.map(x=>x.length)))}}
 /* v1.3.206: the scale from the tank's litres over those days, not the blend's: the burner's litres per hour went up in the
    last three weeks (its and tado's hours read 15% under; the blend's days then came to 78.6%), so the blend's latest days read under until the weeks after come in; the
    tank's total over those days (17 since v1.3.208, 15 since v1.3.246) is right on its own */
 {let sd=7;const rnd=()=>{sd=(sd*16807)%2147483647;return sd/2147483647-0.5};const now=T(2026,11,8),f=under(0.8),p=[],fh={},ah={};let L=9000;
  for(let t=T(2026,7,6);t<=now;t+=H){L-=f(t)/24;p.push([t,L+0.8*rnd()])}
  for(let d=T(2026,7,6)-12*H;d<now-DAY;d+=DAY){const k=new Date(d*1000);const m=new Date(k.getFullYear(),k.getMonth(),k.getDate()).getTime()/1000;let u=0;for(let h=0;h<24;h++)u+=f(m+h*H+H/2)/24;
   fh[m]=Math.max(0,u/3.3*(m>now-22*DAY?0.85:1)+0.25*rnd());ah[m]=Math.max(0,u/1.2*(m>now-22*DAY?0.85:1)+1.2*rnd())}
  const A=ctx.analyse(p,{now,yearL:2100,blend:{boiler:fh,tado:ah}});
  ok(A.blend&&Math.abs(A.kS-0.8)<0.006,'the burner\'s and tado\'s hours reading 15% under in the last three weeks: the scale still the tank\'s 80% ('+Math.round(A.kS*100)+'%, blend '+(A.blend?'on':'off')+')')}
 /* v1.3.213: before the tank monitor, the burner's firing hours stand in as the house's own earlier days (for the forecast only).
    Its tank readings start in August, its burner's hours in February. (1) A house like Stu's: last year at this year's level through
    March, its heating at 60% of that in April and May; (2) last spring all at half this year's level (Codex: copied as it was, the
    forecast read 40% low): the stand-ins carry the spring's shape at this year's level, measured on the days of like heating demand */
 {const now=T(2026,11,8),f=under(0.8),p=[];let L=9000;for(let t=T(2026,7,6);t<=now;t+=H){L-=f(t)/24;p.push([t,L])}
  const burner=lv=>{const fh={};for(let i=0;;i++){const m=new Date(2026,1,1+i).getTime()/1000;if(m>=now-DAY)break;let u=0;for(let h=0;h<24;h++){const x=m+h*H+H/2;u+=(hwD(x)+(summer(x)?0:(m<T(2026,7,6)-DAY?lv(x):0.8)*heatD(x)))/24}fh[m]=u/3.3}return fh};  /* (lv before the tank monitor only: since, the house as the tank has it, 80%) */
  const mon=(X,y,mo)=>{let s=0;for(let d=new Date(y,mo,1).getTime()/1000+DAY/2;d<new Date(y,mo+1,1).getTime()/1000;d+=DAY)s+=X.rate(d);return s};
  const truth=(lv,y,mo)=>{let s=0;for(let d=new Date(y,mo,1).getTime()/1000+DAY/2;d<new Date(y,mo+1,1).getTime()/1000;d+=DAY)s+=hwD(d)+(summer(d)?0:lv(d)*heatD(d));return s};
  const stu=x=>{const mo=new Date(x*1000).getMonth();return mo===3||mo===4?0.48:0.8},fh=burner(stu);
  const A=ctx.analyse(p,{now,yearL:2100,blend:{boiler:fh}}),N=ctx.analyse(p,{now,yearL:2100});
  ok(A.burner&&Math.abs(A.burner.r-3.3)<0.1&&A.burner.fitDays>=14,'the burner\'s litres an hour from the tank over the heating-season days both have: '+(A.burner&&A.burner.r.toFixed(2))+' (true 3.3)');
  const a4=mon(A,2027,3),n4=mon(N,2027,3),w4=truth(stu,2027,3),a3=mon(A,2027,2),w3=truth(stu,2027,2);
  ok(Math.abs(a4-w4)<0.05*w4&&n4>a4*1.15&&Math.abs(a3-w3)<0.05*w3,'next April goes by last April\'s fall-off: '+a4.toFixed(0)+' L (truth '+w4.toFixed(0)+'; the figure\'s shape alone '+n4.toFixed(0)+'), March '+a3.toFixed(0)+' (truth '+w3.toFixed(0)+') [scaled '+(A.burner&&A.burner.sc.toFixed(2))+']');
  const half=x=>0.4,B=ctx.analyse(p,{now,yearL:2100,blend:{boiler:burner(half)}}),w4b=truth(x=>0.8,2027,3),b4=mon(B,2027,3);
  ok(Math.abs(b4-w4b)<0.05*w4b,'last spring at half this year\'s level: next April at this year\'s, '+b4.toFixed(0)+' L (truth '+w4b.toFixed(0)+'; as it was would be '+truth(half,2027,3).toFixed(0)+')');
  ok(A.burner.to<new Date(2026,5,15).getTime()/1000&&A.burner.from>=new Date(2026,1,1).getTime()/1000,'only heating-season days stand in (a summer\'s short burns take more oil an hour): '+new Date(A.burner.from*1000).toDateString()+' to '+new Date(A.burner.to*1000).toDateString());
  ok(JSON.stringify(A.months)===JSON.stringify(N.months)&&A.hw&&N.hw&&A.hw.perDay===N.hw.perDay&&Math.abs(A.avg(new Date(2027,3,10).getTime()/1000)-N.avg(new Date(2027,3,10).getTime()/1000))<1e-9&&A.kS===N.kS,'the months, the hot water, the average year and how you run now keep to the tank\'s readings');
  ok(Math.abs(mon(A,2026,11)-mon(N,2026,11))<1e-6&&A.fc.ord===N.fc.ord,'nothing near: December and the order date as they were');
  {const bh=(hw,wx,sc)=>ctx.burnerHow({burner:{from:T(2026,1,19),to:T(2026,4,20),r:3.3,sc,hw,wx,fitDays:45,fitFrom:T(2026,9,20)}});
   ok(/Allowing for the weather, you now heat 83% as much as then, so those days' heating is scaled to 83%\.$/.test(bh(true,true,0.83))&&/as the tank has shown over 45 heating days since 20 Oct\./.test(bh(true,true,0.83))&&!/undefined|NaN/.test(bh(false,false,1.33))&&/For the time of year, you now use 133% as much as then, so those days are scaled to 133%\.$/.test(bh(false,false,1.33))&&/Allowing for the weather, you now use 85% as much as then, so those days are scaled to 85%/.test(bh(false,true,0.85)),'the scale said as what it is: now against then; the whole figure without your own hot water, the time of year without weather (Codex)')}
  {const o={now,yearL:2100,blend:{boiler:fh}},r=ctx.tryBack(p,o,A,7),L=ctx.tryLines(r);
   ok(r&&r.n===7&&r.a>0&&Math.abs(r.f/r.a-1)<0.25&&/^Tried on the last 7 days, from the readings before them: ≈ \d+ L against \d+ L used \((spot on|\d+% (under|over))\)$/.test(L[0])&&L.every(x=>x.length<=112),'the forecast tried on the last 7 days, from the readings before them (v1.3.217): '+L[0]);
   const fx={};for(const k in fh)fx[k]=+k>=r.t0?fh[k]*50:fh[k];const r2=ctx.tryBack(p,{now,yearL:2100,blend:{boiler:fx}},A,7);ok(r2&&Math.abs(r2.f-r.f)<1e-6,'...from nothing after them: their burner hours changed, its forecast the same ('+r.f.toFixed(1)+' / '+(r2&&r2.f.toFixed(1))+')');
   const Ag=Object.assign({},A,{days:Object.assign({},A.days)});delete Ag.days[new Date(new Date(r.t0*1000).getFullYear(),new Date(r.t0*1000).getMonth(),new Date(r.t0*1000).getDate()+3).getTime()/1000];const Ad=Object.assign({},A,{drops:[{t:r.t0+2*86400+12*3600,amt:10}]}),rd=ctx.tryBack(p,o,Ad,7);ok(rd&&Math.abs(rd.a-(r.a-10))<1e-6&&Math.abs(rd.f-r.f)<1e-6,'a sudden loss among the days is not counted as used (Codex)');
   ok(ctx.tryBack(p,o,Ag,7)===null&&ctx.tryBack(p.slice(0,1),o,A,7)===null&&ctx.tryLines(null).length===0,'none with a day among them unmeasured, or nothing before them')}
  const L2=ctx.howLines(A);ok(L2.some(x=>/^Before the tank monitor \(Feb 2026 to (May|Jun) 2026\), it goes by how long your burner ran$/.test(x))&&L2.some(x=>/^Each hour it ran counts as 3\.\d L, as the tank has shown over \d+ heating days since \d+ (Aug|Sep|Oct)$/.test(x))&&L2.some(x=>/^For the time of year, you now heat (\d+)% as much as then, so those days' heating is scaled to \1%$/.test(x))&&L2.every(x=>x.length<=112),'and the words say so: '+L2.filter(x=>/burner|firing|as much as then/.test(x)).join(' / '));
  const fh2={};for(const k in fh)if(+k<T(2026,7,6))fh2[k]=fh[k];
  ok(ctx.analyse(p,{now,yearL:2100,blend:{boiler:fh2}}).burner===null,'no days both have: no rate, so no stand-ins');
  ok(ctx.analyse(p,{now,yearL:2100,blend:{boiler:{}}}).burner===null,'no burner hours: none');
  const Nf=ctx.analyse(p,{now,blend:{boiler:fh}});ok(Nf.burner===null&&!ctx.howLines(Nf).some(x=>/burner/.test(x)),'no figure (the model, never earlier days): no stand-ins, and no words about them (Codex)');
  const late={};for(const k in fh)if(+k<new Date(2026,1,8).getTime()/1000||+k>=T(2026,7,6))late[k]=fh[k];
  ok(ctx.analyse(p,{now,yearL:2100,blend:{boiler:late}}).burner===null,'7 stand-in days, too few to reach any date: none, and no words (Codex)')
  const hwOnly=x=>{const mo=new Date(x*1000).getMonth();return mo<=2?0.01:0.4},H2=ctx.analyse(p,{now,yearL:2100,blend:{boiler:burner(hwOnly)}}),h4=mon(H2,2027,3);
  ok(!H2.burner&&Math.abs(h4-n4)<1e-6||H2.burner&&H2.burner.sc<=2&&h4<2*n4,'reference days that barely heated (1% of the figure): no blow-up, April '+h4.toFixed(0)+' L (Codex: 4,706)');
  {const nm=[9,8.5,7.5,5.5,3,1,0.3,0.4,1.5,4,6.5,8.5],rc={};for(let d=1;d<=20;d++){const m=now-d*DAY;rc[ctx.wxKey(m)]=[2,6]}const hp=ctx.wxHeat(rc,{},nm),P2=ctx.analyse(p,{now,yearL:2100,heat:hp,blend:{boiler:fh}});
   ok(P2.wxW>0&&P2.wxW<1&&P2.burner===null,'the weather\'s way still coming in (20 days of weather, '+Math.round(P2.wxW*100)+'%): no stand-ins (Codex: a mixed scale read 42% high)')}
  {const Q=ctx.analyse(p,{now,yearL:2100,blend:{boiler:burner(x=>0.2)}});ok(Q.burner===null&&Math.abs(mon(Q,2027,3)-n4)<1e-6,'last spring at a quarter of this year\'s level: too unlike, none (Codex: capped at x2 it read 40% low)')}
  {const q=(y,m)=>({y,m,dim:new Date(y,m+1,0).getDate(),fc:100}),bl=(X,y,m,d1)=>ctx.burnerLine?ctx.burnerLine(X,q(y,m),d1||0):'';
   ok(bl(A,2027,3)===(A.burner&&A.burner.hw?"· Based on your burner's running time last April, adjusted for how you heat now":"· Based on your burner's running time last April, adjusted for how you use oil now")&&bl({...A,burner:{...A.burner,hw:true}},2027,3).endsWith('how you heat now')&&bl({...A,burner:{...A.burner,hw:false}},2027,3).endsWith('how you use oil now')&&bl(N,2027,3)===''&&bl(A,2027,0)===''&&bl(A,2027,6)==='','a month the stand-ins forecast says so on its tip (April 36% under an average year beside March\'s 15% had no reason, v1.3.214): '+bl(A,2027,3));
   const fm={};for(const k in fh)if(+k>=new Date(2026,1,22).getTime()/1000)fm[k]=fh[k];const AM=ctx.analyse(p,{now,yearL:2100,blend:{boiler:fm}}),fb=bl(AM,2027,1);  /* (a burner record from 22 Feb: its days reach from the 21st, under half the month) */ok(/^· From \d+ Feb: based on your burner's running time last February, adjusted for how you heat now$/.test(fb)&&bl(A,2027,3,25)==="· Based on your burner's running time last April, adjusted for how you heat now",'part of a month: from the day they start ('+fb+'); a month under way: its days left')
   const fe={};for(const k in fh)if(+k<new Date(2026,4,10).getTime()/1000||+k>=T(2026,7,6))fe[k]=fh[k];const AE=ctx.analyse(p,{now,yearL:2100,blend:{boiler:fe}}),me=bl(AE,2027,4);
   ok(/^· 1–\d+ May: based on your burner's running time last May, adjusted for how you heat now$/.test(me),'a burner record that ends in May: the days it covers, not "From 1 May" (Codex): '+me)}
  const yr={};for(let i=0;;i++){const m=new Date(2025,8,1+i).getTime()/1000;if(m>=now-DAY)break;let u=0;for(let h=0;h<24;h++){const x=m+h*H+H/2;u+=(hwD(x)+(summer(x)?0:(m<T(2026,7,6)-DAY?0.4:0.8)*heatD(x)))/24}yr[m]=u/3.3}
  const Y=ctx.analyse(p,{now,yearL:2100,blend:{boiler:yr}}),wj=truth(x=>0.8,2027,0),yj=mon(Y,2027,0);
  ok(Y.kS===N.kS&&Y.k==null&&Math.abs(yj-wj)<0.05*wj,'a burner year back to last September (at half this year\'s level): how you run now and how this year compares untouched (kS '+Y.kS.toFixed(3)+', k '+Y.k+'), January '+yj.toFixed(0)+' L (truth '+wj.toFixed(0)+'; Codex: the stand-ins took over the scale, 275 -> 172)')}
 /* v1.3.205: how the house is running NOW - its last 21 days (17 since v1.3.208, 15 since v1.3.246) - not the season's average: 60% of the figure's heating until
    a month ago, 90% since: the forecast follows the 90% (the season's 69% made the rest of December 30% under an average
    year beside a first week 15% under, Stu 8 Dec 2026); too few recent heating days: the whole season, as before */
 {const now=T(2026,11,8),sw=now-30*DAY,f=t=>t<sw?under(0.6)(t):under(0.9)(t),A=ctx.analyse(run(T(2026,7,6),now,f),{now,yearL:2100});
  const nxt=t=>A.rate(t)/under(0.9)(t);
  ok(Math.abs(A.kS-0.9)<0.04&&A.kSDays===15&&Math.abs(nxt(now+10*DAY)-1)<0.05,'heating up from 60% to 90% of the figure a month ago: the forecast goes by the 90% ('+Math.round(A.kS*100)+'% over '+A.kSDays+' days; next week '+Math.round(nxt(now+10*DAY)*100)+'% of that house)');
  const n2=T(2026,9,28),B=ctx.analyse(run(T(2026,7,6),n2,t=>under(0.7)(t)),{now:n2,yearL:2100});
  ok(B.kSDays>=14&&Math.abs(B.kS-0.7)<0.04,'late October, three weeks of heating: the same 70% (its last 15 heating days) ('+Math.round(B.kS*100)+'% over '+B.kSDays+' days)')}
 {const now=T(2026,10,18),A=ctx.analyse(run(T(2026,7,6),now,t=>under(0.8)(t)),{now,yearL:2100}),A0=ctx.analyse(run(T(2026,7,6),now,t=>under(0.8)(t)),{now});
  ok(Math.abs(A.kS-0.8)<0.03&&A.kSHw&&Math.abs(A.hw.perDay-0.9)<0.05&&A.kSDays===15,'hot water measured in August (0.9 L/day), heating a fifth under the figure since: '+Math.round(A.kS*100)+'% over '+A.kSDays+' days');
  const jan=monthSum(A.rate,2027,0),fig=monthSum(curve,2027,0);
  ok(Math.abs(jan-monthSum(under(0.8),2027,0))<8&&jan<0.83*fig,'January: your hot water as it is + four fifths of the figure\'s heating: '+Math.round(jan)+' L (figure '+Math.round(fig)+')');
  ok(Math.abs(monthSum(A.avg,2027,0)-fig)<2&&A.avgSrc(J(2027))==='given','the average-year line is the figure itself: '+Math.round(monthSum(A.avg,2027,0)));
  ok(/With no year of your own readings yet, it starts from the 2,100 L.*hot water is your own: 0\.9\d L\/day.*heating is scaled to (79|80|81)%: your last \d+ heating days against what it gives for them/.test(ctx.howText(A)),'and the words say so: '+ctx.howText(A).slice(0,150))}
 {const now=T(2026,7,16),A=ctx.analyse(run(T(2026,7,6),now,t=>0.5*curve(t)),{now,yearL:2100});
  ok(A.kS===1&&!A.kSHw&&Math.abs(A.rate(J(2027))-plain(J(2027)))<0.01,'under 14 days of readings: the figure as it is ('+A.rate(J(2027)).toFixed(1)+' L/day in January)')}
 {const now=T(2026,10,18),A=ctx.analyse(run(T(2026,7,6),now,under(0.1)),{now,yearL:2100});
  ok(A.kS===0.3,'a figure far too high: its heating is followed down only to 30%')}
 {const now=T(2026,8,5),A=ctx.analyse(run(T(2026,7,6),now,under(0.8)),{now,yearL:2100});
  ok(A.kSHw&&A.kS===1,'summer only: hot water measured, but no heating yet to compare, so the figure\'s heating as it is')}
 {const now=T(2026,10,18),A=ctx.analyse(run(T(2026,8,20),now,t=>0.8*plain(t)),{now,yearL:2100});
  ok(!A.kSHw&&Math.abs(A.kS-0.8)<0.02&&Math.abs(A.rate(J(2027))-0.8*plain(J(2027)))<0.15,'no summer month of readings: hot water stays at 15% and the whole figure is scaled ('+Math.round(A.kS*100)+'%)')}
 /* summer only, whatever was used: nothing to say about the heating, so the figure's winter stands, and it does not jump the day the hot water is first measured */
 for(const use of [0,0.9,4]){const jan=d=>{const now=T(2026,7,1)+d*DAY,A=ctx.analyse(run(T(2026,7,1),now,()=>use),{now,yearL:2100});return [monthSum(A.rate,2027,0),A.kS,A.kSHw]};
  const b=jan(20),a=jan(23),far=jan(29);/* (4 L/day of hot water is most of the figure: once measured, less of it is left for heating, so January rightly comes down; the scale itself never moves) */
  ok(b[1]===1&&a[1]===1&&far[1]===1&&(use===4?a[0]<b[0]&&a[0]>200:Math.abs(a[0]-b[0])<0.16*b[0])&&b[0]>280,use+' L/day all August: January '+Math.round(b[0])+' L before the hot water is measured, '+Math.round(a[0])+' after ('+(a[2]?'measured':'not')+'), '+Math.round(far[0])+' at the end')}
 {const A=ctx.analyse(run(T(2026,5,1),T(2026,5,30),()=>0.9),{now:T(2026,5,30),yearL:2100});ok(A.kS===1&&monthSum(A.rate,2027,0)>300,'hot water only all June: the winter forecast is not cut ('+Math.round(monthSum(A.rate,2027,0))+' L in January)')}
 {const j=y=>{const now=T(2026,8,1),A=ctx.analyse(run(T(2026,7,1),now,()=>0.9),{now,yearL:y});return [monthSum(A.rate,2027,0),A.kSHwCap,ctx.howText(A)]},a=j(615),b=j(616),c=j(100);
  ok(Math.abs(a[0]-b[0])<1&&a[1]&&!b[1],'a figure about the size of your hot water alone: no jump as it crosses 60% ('+a[0].toFixed(1)+' -> '+b[0].toFixed(1)+' L in January)');
  ok(c[0]>0&&isFinite(c[0])&&/looks too small/.test(c[2])&&!/0\.90 L\/day/.test(c[2]),'a figure far too small: a sane rate, and the words say it looks too small')}
 /* the worked example: figure Jan 340; Jan 2027 really 240 -> Jan 2028 is forecast from 240, not from an average with 340 */
 {const now=T(2027,10,18),use=t=>(t>=T(2027,0,1)-DAY/2&&t<T(2027,1,1)-DAY/2?240/31:under(0.8)(t)),p=run(T(2026,7,6),now,use),A=ctx.analyse(p,{now,yearL:2100});
  const j28=monthSum(A.rate,2028,0);
  ok(A.useOwn&&Math.abs(A.k-1)<0.03,'second winter: compared with your own last year ('+Math.round(A.k*100)+'%)');
  ok(Math.abs(j28-240)<14,'January 2028 goes by the 240 L of January 2027, not an average with the figure\'s 340: '+Math.round(j28)+' L');
  ok(Math.abs(monthSum(A.avg,2028,0)-240)<14&&A.avgSrc(J(2028))==='own','and the average-year line for January is that 240 L: '+Math.round(monthSum(A.avg,2028,0)));
  ok(A.avgSrc(T(2027,6,15))==='given'&&Math.abs(monthSum(A.avg,2027,6)-monthSum(curve,2027,6))<1,'July, before the readings began: still the figure, as it is');
  ok(/Dates with no earlier year of your own yet go by the 2,100 L/.test(ctx.howText(A)),'and the words say so')}
 /* readings from January, now November of the same year: next January goes by the real January already */
 {const now=T(2026,10,18),use=t=>new Date(t*1000).getMonth()===0?240/31:under(0.8)(t),A=ctx.analyse(run(T(2026,0,1),now,use),{now,yearL:2100}),j=monthSum(A.rate,2027,0);
  ok(!A.useOwn&&Math.abs(j-240)<14,'a first year that began in January: next January is the real 240 L, not the figure ('+Math.round(j)+' L)')}
 /* a third year: the average of the two real Januaries only */
 {const now=T(2028,10,18),use=t=>{const d=new Date(t*1000);return d.getMonth()===0?(d.getFullYear()===2027?240:235)/31:under(0.8)(t)},A=ctx.analyse(run(T(2026,7,6),now,use),{now,yearL:2100});
  const a=monthSum(A.avg,2029,0);ok(Math.abs(a-237.5)<12,'two real Januaries (240, 235): the average is theirs alone, '+Math.round(a)+' L, never pulled up by the figure\'s 340')}
 /* no figure given: nothing here changes a forecast with no earlier years */
 {const now=T(2026,10,18),p=run(T(2026,7,6),now,t=>under(0.8)(t)),A=ctx.analyse(p,{now});ok(A.kS===null&&A.yearL===null&&A.avgSrc(J(2027))==='model','no figure: the forecast is your own readings and the weather, as before')}
 ok(ctx.yearFor({year_l:2100,tanks:[{mac:'a',cfg:{}},{mac:'b',cfg:{mode:'off'}}]},['a'])===2100&&ctx.yearFor({year_l:2100,tanks:[{mac:'a',cfg:{}},{mac:'b',cfg:{}}]},['a'])===null&&ctx.yearFor({tanks:[]},[])===null,'the figure is the whole house\'s: used only for a view holding every tank in use');
 ok(ctx.yearFor({year_l:2100,tanks:[{mac:'a',cfg:{mode:'standby'}}]},['a'])===null,'no tank in use: the figure is not applied')}
// a new monitor, one night of readings, with a typical year given: a forecast straight away, from the figure alone
{const now=T(2026,10,20),p=[];for(let t=now-14*H,L=900;t<=now;t+=H,L-=0.4)p.push([t,L]);
 const A=ctx.analyse(p,{now,yearL:2100,reserve:200}),A0=ctx.analyse(p,{now,reserve:200});
 ok(A.recent==null&&A.fromYear&&ctx.hasFc(A)&&A.fc.ord>now+30*DAY&&A.fc.ord<now+200*DAY,'one night + 2,100 L a year: order by '+(A.fc&&new Date(A.fc.ord*1000).toDateString()));
 const jan=A.rate(T(2027,0,15)),jul=A.rate(T(2027,6,15));
 ok(jan>jul*2&&Math.abs(Object.values(A.fmonths).reduce((a,b)=>a+b,0)/400*365-2100)<300,'...spread by the weather: January '+jan.toFixed(1)+' L/day, July '+jul.toFixed(1)+', about 2,100 a year');
 ok(/used as it is/.test(ctx.howText(A))&&!/NaN|undefined/.test(ctx.howText(A)),'...and says it is the figure as given: '+ctx.howText(A).slice(0,90)+'…');
 ok(!ctx.hasFc(A0)&&!A0.fc,'no figure given: no forecast until 2 days of readings, as before')}
// A typical year given, and the real weather: a cold spell reads as a cold spell, not as this house using more
rawOn();
{const norm=[9,8.5,7.5,5.5,3,1,0.3,0.4,1.5,4,6.5,8.5],now=T(2026,10,20),WX=dd=>ctx.WX_BASE-dd,uT=t=>WX(norm[new Date(t*1000).getMonth()]);
 const mk=(dT,fT)=>{const rec={},fc={};for(let t=T(2026,6,1);t<now+DAY/2;t+=DAY){const tm=uT(t)-(t>now-27.5*DAY?dT:0);  /* (by date: today and the 27 dates before it, wherever the clock changes put the steps) */rec[ctx.wxKey(t)]=[tm-3,tm+3]}
  for(let t=now;t<now+16*DAY;t+=DAY){const tm=uT(t)-fT;fc[ctx.wxKey(t)]=[tm-3,tm+3]}return [rec,fc,ctx.wxHeat(rec,fc,norm)]};
 const yr=2100,hw=0.9,heatY=(yr-hw*1.125*365)/365;
 /* the house: hot water 0.9 L/day (more in winter), heating 70% of the figure's, in the weather it really had */
 const house=(rec,h)=>{const p=[];let L=1500;for(let t=T(2026,6,6);t<=now;t+=H){const m=new Date(t*1000).getMonth();L-=(hw*ctx.hwShape(t)+(m>=5&&m<=7?0:0.7*heatY*h(t)))/24;p.push([t,L])}return p};
 const [r1,f1,h1]=mk(4,4),A=ctx.analyse(house(r1,h1),{now,heat:h1,wxName:'Coleraine',yearL:yr,reserve:200});
 ok(Math.abs(A.kS-0.7)<0.04,'four weeks 4 C colder than usual: still 70% of the figure\'s heating ('+Math.round(A.kS*100)+'%), not more');
 const t5=now+5*DAY,t40=now+40*DAY;
 ok(Math.abs(A.rate(t5)-(hw*ctx.hwShape(t5)+0.7*heatY*h1(t5)))<0.3,'the next 16 days follow the forecast: '+A.rate(t5).toFixed(2)+' L/day');
 ok(Math.abs(A.rate(t40)-(hw*ctx.hwShape(t40)+0.7*heatY*h1.usual(t40)))<0.3,'after that, the usual weather: '+A.rate(t40).toFixed(2)+' L/day');
 ok(A.like&&A.like.r>1.15&&A.like.ord<A.fc.ord,'"if it stays like this": '+(A.like&&A.like.r.toFixed(2))+' x the usual, order '+(A.like?Math.round((A.fc.ord-A.like.ord)/DAY):'-')+' days sooner');
 const [r2,f2,h2]=mk(-3,-3),M=ctx.analyse(house(r2,h2),{now,heat:h2,wxName:'Coleraine',yearL:yr,reserve:200});
 ok(Math.abs(M.kS-0.7)<0.04&&M.like&&M.like.r<0.9&&M.like.ord>M.fc.ord,'a mild spell works the other way: '+Math.round(M.kS*100)+'%, staying mild orders later');
 {const sv=[],rc=Object.assign({},r1),kd=ctx.wxKey(now);rc[kd]=[-15,-9];const hc=ctx.wxHeat(rc,f1,norm);  /* (the last reading's own day much colder: counted, it would move the 4 weeks' figure) */for(const hh of [12,13,23]){const nn=now+(hh-12)*H;const ps=house(r1,h1),lp=ps[ps.length-1];for(let x=lp[0]+H,L=lp[1];x<=nn;x+=H){L-=0.4;ps.push([x,L])}const B=ctx.analyse(ps,{now:nn,heat:hc,wxName:'Coleraine',yearL:yr,reserve:200});sv.push(B.like?B.like.seen.toFixed(4):'-')}
  ok(sv[0]!=='-'&&sv[0]===sv[1]&&sv[1]===sv[2],'"as last 4 wks": the same 28 days whatever the time of the last reading (after noon it took 29, v1.3.210): '+sv.join(' / '))}
 const N=ctx.analyse(house(r1,h1),{now,yearL:yr,reserve:200});
 ok(N.like==null&&N.kS>0.75,'no weather for the place: as before, the usual weather throughout ('+Math.round(N.kS*100)+'%), no second view');
 const [r3,f3]=mk(4,4);for(let t=now-10*DAY;t<now;t+=DAY)delete r3[ctx.wxKey(t)];const h3=ctx.wxHeat(r3,f3,norm),G=ctx.analyse(house(r1,h1),{now,heat:h3,yearL:yr,reserve:200});
 ok(G.like==null,'10 of the last 28 days without weather: no "if it stays like this" (it needs 21)')
 {const K=ctx.analyse(house(r1,h1),{now,heat:h3,wxName:'Coleraine',yearL:yr,reserve:200});
  ok(Math.abs(K.kS-A.kS)<0.05,'the last 10 days without weather: the comparison still uses the place\'s weather ('+Math.round(K.kS*100)+'% vs '+Math.round(A.kS*100)+'%), no jump')}
 ok(Math.abs(A.like.seen-1.6)<0.15&&/(5\d|6\d)% colder than usual/.test(ctx.howText(A)),'the words give the weeks as they were ('+Math.round((A.like.seen-1)*100)+'%), not the 50% cap the date uses');
 {const L2={fc:{ord:1},like:{r:1.3,seen:1.3,ord:1}};ok(ctx.likeText(L2,String)===''&&!/second date/.test(ctx.howText(Object.assign({},A,L2))),'the same date either way: no second date, and the words don\'t mention one')}
 ok(/\d+% colder than usual, needing that much more heating\. The second date/.test(ctx.howText(A))&&/^.+ as last 4 wks$/.test(ctx.likeText(A,String)),'the words: '+ctx.likeText(A,()=>'D')+' / '+ctx.howText(A).slice(-150));
 rawOff();  /* (the rest of this block needs no raw weather: the summer case at the production damping, Codex) */
 {const nowS=T(2026,6,25),rec={},fc={};for(let t=T(2026,4,1);t<nowS;t+=DAY){const tm=uT(t)-5;rec[ctx.wxKey(t)]=[tm-3,tm+3]}const hS=ctx.wxHeat(rec,fc,norm);
  const p=[];let L=1500;for(let t=T(2026,4,1);t<=nowS;t+=H){L-=1/24;p.push([t,L])}const S=ctx.analyse(p,{now:nowS,heat:hS,yearL:yr,reserve:200});
  ok(S.like==null&&ctx.likeText(S,String)==='','a cold July: no "if it stays this cold" outside the heating season')}}
// weather only for the last few weeks (a new place, or a gap): the weather's way blends in from 14 to 28 days of it, no jump
rawOff();
{const norm=Array(12).fill(5),run=(end,from)=>{const rec={},fc={};for(let t=from;t<end;t+=DAY)rec[ctx.wxKey(t)]=[3.5,3.5];for(let t=end;t<end+16*DAY;t+=DAY)fc[ctx.wxKey(t)]=[3.5,3.5];
  const p=[];let L=800+6*45;for(let t=end-45*DAY;t<=end;t+=H){L-=6/24;p.push([t,L])}return ctx.analyse(p,{now:end,heat:ctx.wxHeat(rec,fc,norm),wxName:'X',yearL:2100,reserve:200})};
 const from=T(2026,9,31);let prev=null,worst=0,wks=0;for(let d=0;d<20;d++){const e=T(2026,10,8)+d*DAY,A=run(e,from),o=A.fc.ord;if(prev!=null){worst=Math.max(worst,Math.abs(A.kS-prev[0]));wks=Math.max(wks,Math.abs((o-prev[1])/DAY))}prev=[A.kS,o]}
 ok(worst<0.08&&wks<12,'blending in day by day: the scale moves at most '+worst.toFixed(3)+' a day, the order date '+wks.toFixed(0)+' days')}
// earlier years are put to the weather (v1.3.22): a cold winter last year is not next winter's forecast, nor a cold spell now a change in use
{const norm=[9,8.5,7.5,5.5,3,1,0.3,0.4,1.5,4,6.5,8.5],per=0.5,hw0=0.85/ctx.hwShape(T(2026,7,15));
 const usT=t=>ctx.WX_BASE-norm[new Date(t*1000).getMonth()];
 /* cold: degree days above the usual on a day (the actual weather) */
 const mk=(from,now,cold)=>{const rec={},fc={};for(let t=from;t<now+16*DAY;t+=DAY){const tm=usT(t)-cold(t);(t<now?rec:fc)[ctx.wxKey(t)]=[tm-3,tm+3]}
  const p=[];let L=1500;for(let t=from;t<now;t+=H){const v=rec[ctx.wxKey(t)]||fc[ctx.wxKey(t)],dd=Math.max(0,ctx.WX_BASE-(v[0]+v[1])/2),m=new Date(t*1000).getMonth();
   L-=(hw0*ctx.hwShape(t)+(m<5||m>7?per*dd:0))/24;if(L<400)L+=1000;p.push([t,L])}
  return{p,h:ctx.wxHeat(rec,fc,norm)}};
 const true_=t=>hw0*ctx.hwShape(t)+per*norm[new Date(t*1000).getMonth()];
 {const now=T(2026,11,1),cold=t=>t>=T(2025,11,1)&&t<T(2026,2,1)?3:t>=now-21*DAY?2:0,{p,h}=mk(T(2025,5,1),now,cold);
  const A=ctx.analyse(p,{now,heat:h,wxName:'X'}),B=ctx.analyse(p,{now}),tj=T(2027,0,15);
  ok(A.useOwn&&Math.abs(A.k-1)<0.05,'a cold 3 weeks now, against last year put to the same weather: '+Math.round(A.k*100)+'% (no weather: '+Math.round(B.k*100)+'%)');
  ok(Math.abs(A.rate(tj)/true_(tj)-1)<0.08,'last January 3 degree days colder than usual: next January '+A.rate(tj).toFixed(2)+' vs usual-weather '+true_(tj).toFixed(2)+' (as it was: '+B.rate(tj).toFixed(2)+')');
  ok(B.rate(tj)>1.15*true_(tj),'...where taking it as it was would have forecast it high');
  const t5=now+5*DAY;ok(Math.abs(A.rate(t5)/(hw0*ctx.hwShape(t5)+per*(norm[11]+2))-1)<0.1,'the next 16 days follow the forecast (still cold): '+A.rate(t5).toFixed(2));
  ok(Math.abs(A.rate(T(2027,6,15))-hw0*ctx.hwShape(T(2027,6,15)))<0.15,'summer: hot water as it was');
  ok(A.like&&A.like.ord<A.fc.ord,'"if it stays this cold" also on earlier years: '+(A.like&&new Date(A.like.ord*1000).toDateString()));
  ok(/Their heating is put to X's weather/.test(ctx.howText(A)),'and the words say so')}
 {/* one year with a typical-year figure: next January goes by this January, put to the usual weather */
  const now=T(2026,10,15),cold=t=>t<T(2026,2,1)?3:0,{p,h}=mk(T(2025,11,1),now,cold);
  const A=ctx.analyse(p,{now,heat:h,wxName:'X',yearL:2500}),tj=T(2027,0,15);
  ok(!A.useOwn&&Math.abs(A.rate(tj)/true_(tj)-1)<0.08,'a figure and a cold January of your own: next January '+A.rate(tj).toFixed(2)+' vs usual-weather '+true_(tj).toFixed(2))}}
// one old reading pasted in (Earlier readings), then the Pico's own hourly readings from 3 weeks later: a rate from those
{const t0=T(2026,10,19),p=[[T(2026,9,29),524]];for(let t=t0,L=310;t<t0+4*DAY;t+=H){L-=9.5/24;p.push([t,L])}
 const A=ctx.analyse(p,{now:t0+4*DAY});ok(A.recent!=null&&Math.abs(A.recent-9.5)<0.6&&A.span>=2&&ctx.hasFc(A),'an old pasted reading 3 weeks before: still a rate from the 4 days since ('+(A.recent&&A.recent.toFixed(2))+' L/day, true 9.5)')}
{/* only one reading after the gap, or under 2 days since it: no rate yet (as for a first start), never NaN */
 const a=T(2026,9,29),b=T(2026,10,19);let A=ctx.analyse([[a,710],[b,500]],{now:b});ok(A.recent==null&&!ctx.hasFc(A),'one reading 3 weeks after another: no rate yet');
 const p=[[a,710]];for(let t=b;t<b+30*H;t+=H)p.push([t,500-10*(t-b)/DAY]);A=ctx.analyse(p,{now:b+30*H});ok(A.recent==null,'30 hours of readings after the gap: not yet');
 const y=ctx.analyse([[a,710],[b,500]],{now:b,yearL:2000});ok(y.fc&&Number.isFinite(y.rate(b+DAY))&&Number.isFinite(y.fc.ord||0),'...with a typical year given: that forecast, finite')}
// the steady fall (v1.3.43): readings flickering a 5 mm step (3.6 L) up and down give no negative days and the same total
{const t0=T(2026,10,10)-12*H,p=[];for(let k=0;k<10*24;k++){const t=t0+k*H,lv=800-7*k/24,q=Math.floor(lv/3.6)*3.6+(k%5===2?3.6:0);p.push([t,q])}
 const A=ctx.analyse(p,{now:p[p.length-1][0]}),d=Object.values(A.days);
 ok(d.length>=8&&d.every(v=>v>=0),'flicker: no day reads as oil gained ('+d.map(v=>v.toFixed(1)).join(' ')+')');
 ok(Math.abs(d.slice(1,-1).reduce((a,b)=>a+b,0)/(d.length-2)-7)<1.5,'flicker: about the 7 L a day used');
 ok(A.fit.length===p.length&&A.fit.every((f,k)=>!k||f[1]<=A.fit[k-1][1]+1e-9),'out.fit: one per reading, never rising without a delivery')}
// deliveries under 30 L (a jerry can): only once 2 more readings confirm them; a single spike, or the newest reading alone, never
{const h=T(2026,10,10),mk=a=>a.map((v,k)=>[h+k*H,v]);
 ok(!ctx.analyse(mk([500,500,500,500,520]),{now:h+5*H}).fills.length,'the newest reading 20 L up: not a delivery yet');
 ok(!ctx.analyse(mk([500,500,520,500,500,500]),{now:h+6*H}).fills.length,'one reading 20 L up between others: not a delivery');
 const A=ctx.analyse(mk([500,500,500,520,520,520,520]),{now:h+7*H});ok(A.fills.length===1&&Math.abs(A.fills[0].add-20)<1,'20 L that holds: a delivery of 20 L');
 ok(ctx.analyse(mk([500,500,500,560]),{now:h+4*H}).fills.length===1,'60 L: a delivery at once, as before')}
// 12. wind: a house that loses heat faster on windy days (each km/h over the usual counts as 0.25 C colder); like a real house it keeps
//     its warmth a day or two (WX_LAG: its heating goes by that much of the days before's temperature), the wind counting on the day
const lagT=(get,t)=>{const a=get(t),b=get(t-DAY),c=get(t-2*DAY);return b==null?a:c==null?ctx.WX_LAG[0]*a+(1-ctx.WX_LAG[0])*b:ctx.WX_LAG[0]*a+ctx.WX_LAG[1]*b+ctx.WX_LAG[2]*c};
rawOn();
{const norm=[9,8.5,7.5,5.5,3,1,0.3,0.4,1.5,4,6.5,8.5],normw=[22,21,20,18,16,15,14,14,16,18,20,21],now=T(2026,10,16),rec={},fc={},wind={},fwind={};let sd=7;const rnd=()=>(sd=(sd*16807)%2147483647)/2147483647;
 const uw=t=>{const m=new Date(t*1000).getMonth();return normw[m]};  /* (the test's usual wind: the month's; the page blends between months, close enough for k) */
 for(let t=T(2026,5,1);t<now+16*DAY;t+=DAY){const m=new Date(t*1000).getMonth(),tm=ctx.WX_BASE-norm[m]+(rnd()-0.5)*8,k=ctx.wxKey(t),past=t<now+DAY/2;(past?rec:fc)[k]=[tm-3,tm+3];(past?wind:fwind)[k]=Math.round((uw(t)-12+rnd()*24)*10)/10}
 for(let d=1;d<=3;d++)fc[ctx.wxKey(now+d*DAY)]=fc[ctx.wxKey(now+4*DAY)].slice();fwind[ctx.wxKey(now+3*DAY)]=45;fwind[ctx.wxKey(now+4*DAY)]=5;  /* two forecast days alike but for the wind (and the days before them alike too: the warmth a house keeps) */
 const H0=ctx.wxHeat(rec,fc,norm,wind,fwind,normw),run=(kTrue,fw)=>{const p=[];let L=1500;for(let t=T(2026,5,1);t<now;t+=H){const k=ctx.wxKey(t),Tm=x=>{const v=rec[ctx.wxKey(x)];return v?(v[0]+v[1])/2:null},dd=Math.max(0,ctx.WX_BASE-lagT(Tm,t)+kTrue*(wind[k]-H0.wref(t)));
   L-=(0.85+0.5*dd)/24;p.push([t,L])}return ctx.analyse(p,{now,heat:ctx.wxHeat(rec,fc,norm,wind,fw||fwind,normw),wxName:'Coleraine'})};
 const A=run(0.25),B=run(0),C=ctx.analyse([[now-30*DAY,900],[now,800]],{now,heat:ctx.wxHeat(rec,fc,norm,wind,fwind,null)});
 {const ex={};for(let i=0;i<400;i++){const t0=new Date(2026,5,1+i).getTime()/1000;if(new Date(2026,5,2+i).getTime()/1000>now)break;const m=t0+DAY/2,k=ctx.wxKey(m),Tm=x=>{const v=rec[ctx.wxKey(x)];return v?(v[0]+v[1])/2:null};ex[t0]=0.85+0.5*Math.max(0,ctx.WX_BASE-lagT(Tm,m)+0.25*(wind[k]-H0.wref(m)))}
  const fx=ctx.windFit(ex,{},H0,now);ok(Math.abs(fx.k-0.25)<=0.02,'the wind fit on the days\' exact litres: '+fx.k+' C per km/h (true 0.25)')}
 /* (through the readings it comes out a little under: the level is smoothed across midnight, which blurs one windy day into the next more than
    it does the temperature, itself spread over 3 days: 0.22 before v1.3.211, 0.20 since) */
 ok(A.wind&&A.wind.k>=0.18&&A.wind.k<=0.29&&A.wind.n>=28,'windy days cost this house more: fitted '+(A.wind&&A.wind.k.toFixed(2))+' C per km/h (true 0.25) from '+(A.wind&&A.wind.n)+' days'+' (tried '+(A.wind&&A.wind.tried)+', gain '+(A.wind&&A.wind.gain&&A.wind.gain.toFixed(1))+')');
 ok(A.rate(now+3*DAY)-A.rate(now+4*DAY)>0.5*0.25*40*0.6,'a windy forecast day (45 km/h) forecasts more than a calm one (5 km/h) as cold, near the 5 L a day it truly costs: '+A.rate(now+3*DAY).toFixed(2)+' vs '+A.rate(now+4*DAY).toFixed(2));
 ok(B.wind&&B.wind.k===0&&Math.abs(B.rate(now+3*DAY)-B.rate(now+4*DAY))<0.01,'a house the wind makes no difference to: none counted ('+(B.wind&&B.wind.gain.toFixed(2))+')');
 ok(!(C.wind&&C.wind.k)&&ctx.wxHeat(rec,fc,norm,wind,fwind,null).withWind===undefined&&ctx.wxHeat(rec,fc,norm,wind,fwind,[1,2]).withWind===undefined,'no usual wind yet (an older Pico, a shared view, the 10 years still coming): temperature alone');
 const fw2={...fwind};for(const k in fw2)fw2[k]=60;const A2=run(0.25,fw2),tp=now-20*DAY,t30=now+30*DAY;
 ok(A2.wind.k===A.wind.k&&A2.wxh(tp)===A.wxh(tp)&&Math.abs(A2.rate(t30)-A.rate(t30))<1e-9,'a stormier forecast changes neither the fit, nor how past days count, nor the forecast past its 16 days');
 const recA={...rec};delete recA[ctx.wxKey(now-DAY)];const fcA={...fc,[ctx.wxKey(now-DAY)]:rec[ctx.wxKey(now-DAY)]},wA={...wind,[ctx.wxKey(now-DAY)]:99},fwA={...fwind,[ctx.wxKey(now-DAY)]:7};
 ok(ctx.wxHeat(recA,fcA,norm,wA,fwA,normw).wind(now-DAY)===7,'a day the archive hasn\'t got yet: its wind from the forecast, as its temperature');
 const b=new ArrayBuffer(8),v=new DataView(b);v.setUint16(0,9800,true);v.setUint16(2,234,true);v.setUint16(4,9801,true);v.setUint16(6,65535,true);
 const pw=ctx.wxParseW(b);ok(Object.keys(pw).length===1&&Object.values(pw)[0]===23.4,'wind file: km/h x10, 65535 = none')}
// 13. a clock change: the 23-hour day in March is a whole day for the wind fit
rawOff();
{const norm=Array(12).fill(10),normw=Array(12).fill(20),rec={},wind={},days={},gap={};
 const tmOf=x=>{const v=rec[ctx.wxKey(x)];return v?v[0]:null};for(let i=0;i<28;i++){const t=new Date(2026,2,2+i).getTime()/1000,k=ctx.wxKey(t+DAY/2),tm=3+i%5;rec[k]=[tm,tm];wind[k]=i%2?30:10}
 for(let i=0;i<28;i++){const t=new Date(2026,2,2+i).getTime()/1000,k=ctx.wxKey(t+DAY/2);days[t]=2+ctx.WX_BASE-lagT(tmOf,t+DAY/2)+0.2*(wind[k]-20)}  /* (the house keeps its warmth as the model says, v1.3.211) */
 const h=ctx.wxHeat(rec,{},norm,wind,{},normw),f=ctx.windFit(days,gap,h,new Date(2026,2,30).getTime()/1000);
 ok(f.n===28&&Math.abs(f.k-0.2)<0.021,'28 days across the spring clock change all count: '+f.n+' days, k '+f.k)}
// 13b. a house keeps its warmth (v1.3.211): a mild day after a cold spell needs more than after mild days; the first day with weather, and the usual weather past the forecast, as they were
rawOn();
{const norm=Array(12).fill(6),now=T(2026,11,10),mid=d=>T(2026,11,d)+DAY/2,mk=temps=>{const rec={};temps.forEach((v,i)=>rec[ctx.wxKey(mid(1+i))]=[v,v]);return ctx.wxHeat(rec,{},norm)};
 const cold=mk([0,0,10]),mild=mk([10,10,10]),one=mk([4]),B=ctx.WX_BASE,yr=cold.yr;
 ok(Math.abs(cold(mid(3))*yr-(B-(0.5*10+0.3*0+0.2*0)))<1e-9&&Math.abs(mild(mid(3))*yr-(B-10))<1e-9,'a mild day after two cold ones counts as '+(cold(mid(3))*yr).toFixed(2)+' degree days, after mild ones '+(mild(mid(3))*yr).toFixed(2));
 ok(Math.abs(one(mid(1))*yr-(B-4))<1e-9,'the first day with weather: its own temperature');
 ok(Math.abs(cold(mid(20))-cold.usual(mid(20)))<1e-12&&Math.abs(cold(mid(4))-cold.usual(mid(4)))<1e-12,'a day without weather: the usual, whatever came before')
 const gap=(()=>{const rec={};rec[ctx.wxKey(mid(1))]=[0,0];rec[ctx.wxKey(mid(3))]=[10,10];return ctx.wxHeat(rec,{},norm)})();
 ok(Math.abs(gap(mid(3))*yr-(B-(0.5*10+0.3*10+0.2*0)))<1e-9,'a day before missing: today stands in for it, the one before still counts: '+(gap(mid(3))*yr).toFixed(2));
 const dst=(()=>{const rec={},k=(d)=>ctx.wxKey(new Date(2026,2,d,12).getTime()/1000);rec[k(27)]=[0,0];rec[k(28)]=[0,0];rec[k(29)]=[10,10];rec[k(30)]=[10,10];return ctx.wxHeat(rec,{},norm)})();
 const m30=new Date(2026,2,30).getTime()/1000,n30=m30+12*3600,o25=new Date(2026,9,25,23).getTime()/1000;
 ok(Math.abs(dst(m30)-dst(n30))<1e-12,'the day before by the calendar across the spring clock change: midnight and noon of 30 Mar alike ('+(dst(m30)*yr).toFixed(2)+' / '+(dst(n30)*yr).toFixed(2)+')');
 const au=(()=>{const rec={},k=(d)=>ctx.wxKey(new Date(2026,9,d,12).getTime()/1000);rec[k(23)]=[0,0];rec[k(24)]=[0,0];rec[k(25)]=[10,10];return ctx.wxHeat(rec,{},norm)})();
 ok(Math.abs(au(o25)*yr-(B-5))<1e-9,'25 Oct at 23:00 (the 25-hour day): the day before is the 24th, not the 25th itself: '+(au(o25)*yr).toFixed(2));
 const sn=[10,10,10,10,10,10,1,1,1,1,1,1],b12=m=>{const d=new Date(m*1000),y=d.getFullYear(),dim=k=>new Date(y,k+1,0).getDate(),f=d.getMonth()+(d.getDate()-.5)/dim(d.getMonth())-.5,m0=(Math.floor(f)+12)%12,w=f-Math.floor(f);return sn[m0]*(1-w)+sn[(m0+1)%12]*w},ux=(()=>{const rec={};for(let d=-3;d<60;d++){const m=new Date(2026,5,d+1,12).getTime()/1000,v=B-b12(m);rec[ctx.wxKey(m)]=[v,v]}return ctx.wxHeat(rec,{},sn)})(),j28=new Date(2026,5,28,12).getTime()/1000;
 ok(Math.abs(ux(j28)/ux.usual(j28)-1)<0.01,'days at the usual temperature, the demand falling fast (June into July): counted as usual, '+(ux(j28)/ux.usual(j28)).toFixed(4)+' (1.0336 with the usual not kept the same way, Codex)')}
// 14. the average year in the weather a day really had (the monthly chart's "allowing for the weather")
rawOff();
rawOn();
{const norm=[9,8.5,7.5,5.5,3,1,0.3,0.4,1.5,4,6.5,8.5],now=T(2026,10,20),rec={},fc={};
 for(let t=T(2026,5,1);t<now;t+=DAY){const m=new Date(t*1000).getMonth(),tm=ctx.WX_BASE-norm[m]*(m===10?1.5:1);rec[ctx.wxKey(t)]=[tm-2,tm+2]}  /* November half as cold again as usual */
 const h=ctx.wxHeat(rec,fc,norm),p=[];let L=1500;for(let t=T(2026,5,1);t<now;t+=H){L-=2/24;p.push([t,L])}
 const A=ctx.analyse(p,{now,heat:h,yearL:2000}),tn=T(2026,10,10),to=T(2026,9,16);  /* (mid-month: the usual weather is the month's own, not blended with the next) */
 ok(A.avgWx(to)>0&&Math.abs(A.avgWx(to)/A.avg(to)-1)<0.01,'a day of usual weather: the same as the average year ('+A.avgWx(to).toFixed(2)+' vs '+A.avg(to).toFixed(2)+')');
 ok(A.avgWx(tn)>A.avg(tn)*1.3,'a day half as cold again: the average year needs more heating that day ('+A.avgWx(tn).toFixed(2)+' vs '+A.avg(tn).toFixed(2)+')');
 ok(A.avgWx(now+30*DAY)===null&&ctx.analyse(p,{now,yearL:2000}).avgWx(tn)===null,'no weather that day (to come, or none set): none')
 const rec2={...rec};for(let t=now-7*DAY;t<now;t+=DAY)delete rec2[ctx.wxKey(t)];const A2=ctx.analyse(p,{now,heat:ctx.wxHeat(rec2,fc,norm)});
 ok(A2.avgWx(to)===null,'no typical year, and the last week without weather (the model falls back to the built-in shape): none, never a different baseline')}
// howLines: the forecast's words a fact a line; the same words as howText, no sentence cut, a place name with a full stop kept whole
rawOff();
{const now=T(2026,11,5),p=series(T(2026,8,1),now,true);
 const A=ctx.analyse(p,{now,yearL:2200}),L=ctx.howLines(A),full=ctx.howText(A);
 ok(L.length>=2&&L.every(x=>x&&!/\.$/.test(x)&&/^[A-Z]/.test(x)),'howLines: '+L.length+' lines, each starting a sentence, none empty');
 ok(L.join('. ')+'.'===full,'...and together exactly the words of howText');
 const B={...A,wxFig:'St. Albans',wxW:1},LB=ctx.howLines(B),fb=ctx.howText(B);
 ok(/St\. Albans/.test(fb)&&LB.some(x=>/St\. Albans's weather/.test(x))&&LB.join('. ')+'.'===fb,'a place name with a full stop (St. Albans) is not cut: '+LB.find(x=>/Albans/.test(x)).slice(0,90));
 ok(ctx.howLines({...A,wxFig:null}).join('. ')+'.'===ctx.howText({...A,wxFig:null}),'no place set: the same')
  /* v1.3.126: no line of the explanation over 112 characters (they were up to 220: a phone wrapped them over 5 lines) */
  const W={...A,wxFig:'Coleraine',wxW:1,wxh:true,wind:{k:0.2,wnow:18,n:58},kSHw:true,kSHwCap:false,hw:{perDay:0.93},kSDays:65,kS:0.68},LW=ctx.howLines(W);
  ok(LW.length>=7&&LW.every(x=>x.length<=112)&&LW.join('. ')+'.'===ctx.howText(W),'with weather, wind and hot water: '+LW.length+' lines, the longest '+Math.max(...LW.map(x=>x.length))+' characters');
  ok(LW.some(x=>/^It is spread over the year by Coleraine's weather$/.test(x))&&LW.some(x=>/^Each 10 km\/h of wind over the usual for the time of year \(about 18 km\/h now\) counts like 2\.0 °C colder$/.test(x))&&LW.some(x=>/^Fitted to its last 58 heating days$/.test(x))&&LW.some(x=>/^A house keeps its warmth for a day or two$/.test(x))&&LW.some(x=>/^So each day counts half its own temperature, half the 2 days before$/.test(x))&&!ctx.howLines({...W,wxh:null}).some(x=>/keeps its warmth/.test(x))&&LW.some(x=>/^It takes each day so far as it really was, then the 16-day forecast/.test(x)),'the weather and the wind each on lines of their own');
  const N={...A,wxFig:null,kSHw:false,kSDays:20,kS:0.9},LN=ctx.howLines(N);ok(LN.some(x=>/^It is scaled to 90%: your last 20 heating days against what it gives for them/.test(x))&&!/, and it is/.test(ctx.howText(N)),'no hot water of your own measured: "It is scaled…" a sentence of its own');
  const LC=ctx.howLines({...W,kSHwCap:true}),LO=ctx.howLines({...N,useOwn:false,kSDays:5});  /* (the figure too small for its hot water: 129 characters, Codex) */
  ok(LC.some(x=>/^Summer hot water alone is over 60% of it/.test(x))&&LC.every(x=>x.length<=112)&&LO.every(x=>x.length<=112),'the hot-water cap and the few-days cases under 112 too'+[...LC,...LO].filter(x=>x.length>112).map(x=>' | '+x.length+': '+x).join(''));
  ok(L.every(x=>x.length<=112)&&LB.every(x=>x.length<=112),'the plain cases too'+[...L,...LB].filter(x=>x.length>112).map(x=>' | '+x.length+': '+x).join(''))}
// the forecast by month across the autumn clock change: each date once (86400 s steps counted 25 Oct twice, Codex 2026-12-08)
{const now=new Date(2026,9,24,1,0).getTime()/1000,A=ctx.analyse(series(T(2026,7,1),now,6),{now});  /* (the last reading at 00:00 on 24 Oct) */
 if(A.fmonths&&A.rate){let want=0;for(let d=24;d<=31;d++)want+=A.rate(new Date(2026,9,d,0,0).getTime()/1000);  /* (from the last reading, 24 Oct 00:00, at that clock time) */const got=A.fmonths['2026-9'];
  ok(Math.abs(got-want)<0.01*want,'October forecast across the clock change: 8 dates (24-31 Oct) once each: '+(got&&got.toFixed(1))+' / '+want.toFixed(1)+(new Date(2026,9,25).getTimezoneOffset()!==new Date(2026,9,26).getTimezoneOffset()?'':' (no clock change in this time zone)'))}}
// v1.3.213: the loader passes the burner's days on alone (no tado): they stand in before the tank monitor (Codex)
/* the heating need damped toward the usual (WX_G, v1.3.219): a mild week takes more heat per degree day than a cold one */
{setG(0.7);const norm=Array(12).fill(6),now=T(2026,11,29),mid=d=>T(2026,11,d)+DAY/2,rec={};
 for(let d=1;d<=28;d++)rec[ctx.wxKey(mid(d))]=[ctx.WX_BASE-8.4,ctx.WX_BASE-8.4];  /* 4 weeks at 8.4 degree days, 40% over the usual 6 */
 const h=ctx.wxHeat(rec,{},norm),yr=h.yr,m=mid(20);
 ok(Math.abs(h.raw(m)*yr-8.4)<1e-9&&Math.abs(h(m)*yr-(6+0.7*2.4))<1e-9&&Math.abs(h(mid(31))-h.usual(mid(31)))<1e-12,'a day 40% colder than usual needs 28% more heating ('+(h(m)*yr).toFixed(2)+' of '+(h.raw(m)*yr).toFixed(2)+' degree days); a day without weather, the usual');
 const warm={};for(let d=1;d<=3;d++)warm[ctx.wxKey(mid(d))]=[25,25];const hw=ctx.wxHeat(warm,{},norm);
 const mildw={};for(let d=1;d<=3;d++)mildw[ctx.wxKey(mid(d))]=[ctx.WX_BASE-1,ctx.WX_BASE-1];const hm=ctx.wxHeat(mildw,{},norm);
 ok(hw.raw(mid(3))===0&&hw(mid(3))===0&&Math.abs(hm(mid(3))*yr-(6+0.7*(1-6)))<1e-9,'a day too warm to need heating needs none (summer as it was, Codex); a mild one (1 degree day) takes '+(hm(mid(3))*yr).toFixed(2));
 const near=x=>{const r={};for(let d=1;d<=3;d++)r[ctx.wxKey(mid(d))]=[ctx.WX_BASE-x,ctx.WX_BASE-x];return ctx.wxHeat(r,{},norm)(mid(3))*yr};
 ok(near(0.01)<0.05&&near(0)===0&&Math.abs(near(0.02)-near(0.01))<0.05,'no jump at the edge of needing heat: 0.01 and 0.02 degree days take '+near(0.01).toFixed(3)+' and '+near(0.02).toFixed(3)+' (Codex: 13.49 against 13.51 C made 1.5 and 0.5 L a day)');
 /* the 4 weeks' figures (like): a house heating by the damped need, its forecast weather mild */
 const p=[];let L=1500;for(let t=T(2026,10,1);t<now;t+=H){L-=(1+0.4*h(t)*yr)/24;p.push([t,L])}
 const fc={};for(let d=29;d<=31;d++)fc[ctx.wxKey(mid(d))]=[ctx.WX_BASE-3,ctx.WX_BASE-3];const A=ctx.analyse(p,{now,heat:ctx.wxHeat(rec,fc,norm)});
 const lk=A.like,hw2=ctx.howText(A);
 ok(lk&&Math.abs(lk.seen-1.4)<0.02&&Math.abs(lk.need-1.28)<0.02,'the last 4 weeks: '+(lk&&lk.seen.toFixed(2))+'x the usual weather, '+(lk&&lk.need.toFixed(2))+'x the usual heating');
 ok(!/needing that much/.test(hw2)||!ctx.likeText(A,String),'the words don\'t say the heating rose as much as the cold: '+((hw2.match(/The last 4 weeks[^.]*\./)||['(not shown)'])[0]));
 rawOff()}

(async()=>{const c2={};vm.createContext(c2);vm.runInContext(fs.readFileSync(path.join(__dirname,'..','firmware','common.js.html'),'utf8'),c2);
 c2.fetch=()=>Promise.resolve({ok:true,arrayBuffer:()=>Promise.resolve(new ArrayBuffer(0))});c2.boilParse=()=>({d:{1:1},e:{}});c2.tadoParse=()=>({});
 let bo={},ta={};c2.heatDays=()=>({boiler:bo,tado:ta});
 const run=async(b,tt,boot)=>{bo=b;ta=tt;return vm.runInContext('heatBlend',c2)({boiler:{on:true},update:{boot}})};
 const r1=await run({100:2},{},'b1'),r2=await run({100:2},{100:5},'b2'),r3=await run({},{100:5},'b3');
 ok(r1&&r1.boiler[100]===2&&r1.tado===null,'the burner\'s hours alone: passed on (tado null), so they can stand in before the tank monitor');
 ok(r2&&r2.tado[100]===5,'both: as before');ok(r3===null,'tado alone: nothing (no stand-ins, no blend without the burner)');
 {const T0=1796000000,F=L=>ctx.analyse(L.map((v,i)=>[T0+i*3600,v]),{now:T0+10*3600}).fills;
  ok(F([500,700,700,400,400]).length===0&&F([500,700,700,500,500]).length===0,'a rise that falls back within hours is no delivery: never one of -100 L or 0 L (Codex v1.3.238)');
  const f=F([500,1000,1000,1000,1000]);ok(f.length===1&&f[0].add===500,'a real one still is: '+JSON.stringify(f));
  const a=ctx.analyse([500,700,700,400,400,390,380].map((v,i)=>[T0+i*3600,v]),{now:T0+10*3600});ok(a.fills.length===0,'...and nothing added back to the use for it')}
 process.exit(fails?1:0)})();
