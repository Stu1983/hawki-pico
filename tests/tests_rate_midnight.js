// node tests/tests_rate_midnight.js firmware/  - just after midnight the dashboard works its figures out again, so the day just
// finished shows in "Litres a day" at once. The analysis counts as fresh for 10 minutes, and until v1.3.257 one from 23:55 was
// still used at 00:02: the finished day was missing for up to 10 minutes (Codex, v1.3.245; found again in the memory notes, 11 Dec).
const {JSDOM}=require('jsdom');const fs=require('fs');const path=require('path');
const dir=process.argv[2]||'firmware/',common=fs.readFileSync(path.join(dir,'common.js.html'),'utf8');
const pg=n=>fs.readFileSync(path.join(dir,n),'utf8').replace('<script src="/common.js"></script>',()=>'<script>'+common+'</script>');
const cv={step:10,h:1300,l:Array.from({length:131},(_,i)=>+(1323*(1-i/130)).toFixed(1))};
const DAY=86400,mmOf=L=>Math.round(1300*(1-L/1323)),A1='aa:bb:cc:00:00:01';
const D0=Date.UTC(2026,11,15,23,55)/1000;  /* 23:55 on 15 Dec (London is on UTC in December) */
let clock=D0;
/* 40 days of readings every 15 minutes, 8 L a day, up to the clock (the stub hands out those before it) */
const T0=D0-40*DAY,all=[];for(let t=T0;t<=D0+DAY;t+=900)all.push([t,mmOf(1000-8*(t-T0)/DAY)]);
const histBuf=since=>{const r=all.filter(p=>p[0]<=clock&&p[0]>=(since||0)),b=Buffer.alloc(r.length*6);r.forEach(([t,mm],i)=>{b.writeUInt32LE(t,i*6);b.writeUInt16LE(mm,i*6+4)});return b.buffer.slice(b.byteOffset,b.byteOffset+b.length)};
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};const wait=ms=>new Promise(r=>setTimeout(r,ms));
async function run(all){
 clock=D0;let hists=0;const A2='aa:bb:cc:00:00:02';
 const w=new JSDOM(pg('ui.html'),{url:'http://pico/#dash',runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){
  w.Date.now=()=>clock*1000;w.setInterval=()=>0;w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false};
  const L=()=>1000-8*(clock-T0)/DAY,tk=mac=>({mac,name:mac===A1?'Tank 1':'Tank 2',level:mmOf(L()),litres:L(),percent:40,age:60,battery:60,cfg:{capacity_l:1323,reserve_l:200,height_cm:130}});
  w.fetch=async u=>{if(u.startsWith('/api/hist'))hists++;const st={tanks:all?[tk(A1),tk(A2)]:[tk(A1)],found:[],primary:all?'all':A1,update:{version:'1.3.257'},ssid:'x',ip:'192.0.2.5'};
   return {ok:true,status:200,json:async()=>u.startsWith('/api/state')?st:u.startsWith('/api/curve')?cv:{},arrayBuffer:async()=>/^\/api\/hist\?mac=/.test(u)?histBuf(+(new URL(u,'http://pico').searchParams.get('since'))||0):new ArrayBuffer(0)}};
  w.onerror=m=>console.log('ERR',m)}}).window;
 /* the analysis "Litres a day" is drawn from: drawRate's own argument, caught as the page hands it over */
 w.eval('{const d0=drawRate;drawRate=function(A){window.__A=A;return d0.apply(this,arguments)}}');
 const lastBar=()=>{const t=w.__A&&w.__A.days;if(!t)return null;const ks=Object.keys(t).map(Number).sort((a,b)=>a-b);return ks.length?new Date(ks[ks.length-1]*1000).toISOString().slice(0,10):null};
 const who=all?'all tanks':'one tank';
 await wait(2500);
 const h0=hists,d0=lastBar();
 ok(d0!=null,who+', 23:55: the dashboard has worked out its days (newest '+d0+')');
 clock=D0+7*60;  /* 00:02, 7 minutes on: within the 10 minutes an analysis counts as fresh */
 await w.dash();await wait(2500);
 const d1=lastBar();
 ok(hists>h0,who+', 00:02: worked out again (the readings asked for again: '+(hists-h0)+'), not the analysis from before midnight');
 ok(d1!=null&&d1>d0,'...so the analysis now runs to the new day: newest '+d1+' (before: '+d0+')');
 clock=D0+9*60;const h1=hists;await w.dash();await wait(1500);
 ok(hists===h1,'...00:04: the 00:02 analysis is of today: kept (no new requests)');
 w.close()}
(async()=>{
 await run(false);await run(true);
 console.log(fails?fails+' FAILED':'all passed');process.exit(fails?1:0)})();
