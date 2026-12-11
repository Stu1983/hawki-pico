// node tests_ord_crossing.js firmware/  - the order date (A.fc.ord) and the dry date are the moment within the day the forecast
// reaches the reorder level / empty (v1.3.253). Until then they were the end of the forecast's day step, which ends at the
// clock time of the last reading: up to a day late, and moving with the time of day of the reading (9 date changes in 36 h of
// Stu's readings, 11 Dec). Steady made-up use: the moment must not depend on when in the day the last reading came.
const fs=require('fs'),path=require('path'),vm=require('vm');const dir=process.argv[2]||'firmware/';
const ctx={console,self:{}};vm.createContext(ctx);vm.runInContext(fs.readFileSync(path.join(dir,'common.js.html'),'utf8')+';this.analyse=analyse;this.ordAhead=ordAhead;',ctx);
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};
const DAY=86400,H=3600,T0=Date.UTC(2026,10,1)/1000,PER=8;  /* 8 L a day, steadily, from 900 L */
const P=[];for(let t=T0;t<=T0+40*DAY;t+=H)P.push([t,900-PER*(t-T0)/DAY]);
const run=cut=>ctx.analyse(P.filter(p=>p[0]<=cut),{now:cut,reserve:200});
/* the readings stop at each hour of one day: the moment the forecast reaches 200 L is the same each time */
const ords=[],steps=[];let a0=null;
for(let h=0;h<24;h+=2){const cut=T0+30*DAY+h*H,A=run(cut);if(!a0)a0=A;ords.push(A.fc.ord);const p=A.fc.path,k=A.fc.ordK;steps.push(p[k][0])}
const spread=(Math.max(...ords)-Math.min(...ords))/H,sspread=(Math.max(...steps)-Math.min(...steps))/H;
ok(spread<6&&sspread>18,'readings to different hours of a day: the order moment moves '+spread.toFixed(1)+' h (the forecast itself following the readings), the old step ends '+sspread.toFixed(1)+' h');
{const A=a0,p=A.fc.path,k=A.fc.ordK,r=A.rate(p[k-1][0]);
 ok(k>=1&&p[k][1]<=200&&p[k-1][1]>200,'ordK is the day step the level reaches 200 L in ('+p[k-1][1].toFixed(1)+' -> '+p[k][1].toFixed(1)+' L)');
 ok(A.fc.ord>p[k-1][0]&&A.fc.ord<=p[k][0]&&Math.abs(A.fc.ord-(p[k-1][0]+(p[k-1][1]-200)/r*DAY))<1,'ord falls within that step, where the level crosses 200 L');
 const d=A.fc.dry,kd=p.findIndex(x=>x[1]<=0);ok(kd>=1&&d>p[kd-1][0]&&d<=p[kd][0],'dry too: within the step the oil runs out in');
 const o=ctx.ordAhead(Object.assign({},A,{wxh:null}));ok(o&&o.days===k,'ordAhead counts the days to that step ('+(o&&o.days)+')')}
/* at or under the reorder level already: now */
{const A=ctx.analyse(P.filter(p=>p[0]<=T0+39*DAY),{now:T0+39*DAY,reserve:700});ok(A.fc.ord===A.fc.path[0][0]&&A.fc.ordK===0,'under the reorder level already: the date is now (ordK 0)')}
console.log(fails?fails+' FAILED':'all passed');process.exit(fails?1:0);
