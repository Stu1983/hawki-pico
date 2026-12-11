// node tests/tests_rate_chart.js firmware/  - the dashboard's "Litres a day" on the shared chart over time (v1.3.245, Stu: "the
// same zoom and day filters as the other charts, currently it only shows the last 30 days"): range buttons (30 days at first),
// a range picked shows that many days and is remembered, today (not a whole day) left out; and the shared chart's grid with
// days of nearly nothing (1e-15 L from rounding) drawn at once (until v1.3.245 that ran the page out of memory).
const {JSDOM}=require('jsdom');const fs=require('fs');const path=require('path');
const dir=process.argv[2]||'firmware/',common=fs.readFileSync(path.join(dir,'common.js.html'),'utf8');
const pg=n=>fs.readFileSync(path.join(dir,n),'utf8').replace('<script src="/common.js"></script>',()=>'<script>'+common+'</script>');
const cv={step:10,h:1300,l:Array.from({length:131},(_,i)=>+(1323*(1-i/130)).toFixed(1))};
const NOW=Date.UTC(2026,10,16,11)/1000,H=3600,mmOf=L=>Math.round(1300*(1-L/1323));
/* 120 days of hourly readings: 1200 L falling 8 L a day (flat = every day the same: nothing used) */
function hist(days,L0,perDay){const n=days*24,b=Buffer.alloc(n*6);for(let i=0;i<n;i++){b.writeUInt32LE(NOW-(n-i)*H,i*6);b.writeUInt16LE(mmOf(L0-perDay*i/24),i*6+4)}return b.buffer.slice(b.byteOffset,b.byteOffset+b.length)}
const A1='aa:bb:cc:00:00:01';
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};
const wait=ms=>new Promise(r=>setTimeout(r,ms));
function open(HB,ls){return new JSDOM(pg('ui.html'),{url:'http://pico/#dash',runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){
 w.Date.now=()=>NOW*1000;w.setInterval=()=>0;w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false};
 w.localStorage.hawkiSession='s';for(const k in ls||{})w.localStorage.setItem(k,ls[k]);
 const state={tanks:[{mac:A1,name:'Tank 1',level:mmOf(250),litres:250,percent:19,age:60,battery:60,cfg:{capacity_l:1323,reserve_l:200,height_cm:130}}],found:[],primary:A1,update:{version:'1.3.245'},ssid:'x',ip:'192.0.2.5'};
 w.fetch=async(u,o)=>({ok:true,status:200,json:async()=>u.startsWith('/api/state')?state:u.startsWith('/api/curve')?cv:{},arrayBuffer:async()=>u.startsWith('/api/hist?mac='+A1)?HB:new ArrayBuffer(0)});
 w.onerror=m=>console.log('ERR',m)}}).window}
const bars=d=>[...d.querySelectorAll('#c_rate g path')].filter(p=>/var\(--acc2\)/.test(p.getAttribute('fill')||'')).length;
(async()=>{
 const HB=hist(120,1200,8);
 {const w=open(HB);const d=w.document,row=d.getElementById('c_rate_rg');
  ok(row&&row.parentNode===d.getElementById('c_rate').parentNode&&row.nextElementSibling===d.getElementById('c_rate'),'the range row sits in the page above the chart before anything is drawn (no jump when it fills)');
  await wait(700);
  const btns=[...row.querySelectorAll('button')].map(b=>b.textContent),on=row.querySelector('button[aria-pressed=true]');
  ok(btns.join(' ')==='7d 14d 30d 60d 90d 1y All','range buttons as the other charts: '+btns.join(' '));
  ok(on&&on.textContent==='30d','30 days at first, as before ('+(on&&on.textContent)+')');
  const n30=bars(d);ok(n30>=29&&n30<=30,'30 days: '+n30+' bars (today left out)');
  const line=[...d.querySelectorAll('#c_rate g path')].find(p=>p.getAttribute('stroke')==='var(--acc)');ok(!!line,'the 7-day average line is there');
  [...row.querySelectorAll('button')].find(b=>b.textContent==='90d').click();await wait(50);
  const n90=bars(d);ok(n90>=88&&n90<=90,'90d picked: '+n90+' bars');
  ok(w.localStorage.getItem('hawkiR_c_rate')==='90','the range picked is remembered ('+w.localStorage.getItem('hawkiR_c_rate')+')');
  [...row.querySelectorAll('button')].find(b=>b.textContent==='All').click();await wait(50);
  const nAll=bars(d);ok(nAll>n90&&nAll<=120,'All: every whole day there is ('+nAll+')');
  const txt=d.getElementById('c_rate').textContent;ok(/ L/.test(txt),'the litres axis is labelled');
  /* the tooltip: a day's litres and its 7-day average */
  const hit=[...d.querySelectorAll('#c_rate rect')].pop();ok(!!hit,'a hover area for the tooltip');
  /* then a tank without whole days (another tank picked, or this one gone): its range buttons and zoom must not bring back
     the last tank's days under the new tank's name (Codex, v1.3.245) */
  const keep=[...row.querySelectorAll('button')].length;w.drawRate(null,NOW);
  ok(row.querySelectorAll('button').length===0&&d.body.contains(row),'no data: the range buttons go, their row stays (no jump) ('+keep+' -> '+row.querySelectorAll('button').length+')');
  w.eval('TCS.c_rate&&tcDraw(TCS.c_rate)');ok(bars(d)===0&&/after 2 days/.test(d.getElementById('c_rate').textContent),'...and a redraw (a zoom, a drag) still shows no days: '+bars(d)+' bars, "'+d.getElementById('c_rate').textContent+'"');
  w.drawRate({days:{}},NOW);w.eval('TCS.c_rate&&tcDraw(TCS.c_rate)');ok(bars(d)===0&&/No full days/.test(d.getElementById('c_rate').textContent),'a tank with no whole days yet: the same ('+bars(d)+' bars)');
  const Ad={days:{}},m0=w.eval('midnight')(NOW);for(let i=1;i<=40;i++)Ad.days[m0-i*86400]=5;{w.drawRate(Ad,NOW);ok(row.querySelectorAll('button').length===7&&bars(d)>0,'days back: the buttons and bars back ('+row.querySelectorAll('button').length+', '+bars(d)+')')}}
 {const w=open(HB,{hawkiR_c_rate:'7'});await wait(700);const on=w.document.querySelector('#c_rate_rg button[aria-pressed=true]');
  ok(on&&on.textContent==='7d','a range remembered from before is used ('+(on&&on.textContent)+')');const n=bars(w.document);ok(n>=6&&n<=7,'7 days: '+n+' bars')}
 /* the shared chart's grid with days of nearly nothing: drawn at once, a few lines, not a page out of memory */
 {const w=open(hist(40,600,0));const t0=Date.now();await wait(700);const d=w.document,gl=d.querySelectorAll('#c_rate line.gl').length;
  ok(gl>0&&gl<=12,'a flat tank (days of ~0 L): the grid drawn with '+gl+' lines in '+(Date.now()-t0)+' ms')}
 {const dom=new JSDOM('<svg id="s"></svg>',{runScripts:'outside-only',pretendToBeVisual:true});const w=dom.window;
  w.eval(common+';var NS="http://www.w3.org/2000/svg";function $(i){return document.getElementById(i)}function el(t,a,p,x){const e=document.createElementNS(NS,t);for(const k in a)e.setAttribute(k,a[k]);if(x!=null)e.textContent=x;if(p)p.appendChild(e);return e}function niceStep(m,n){const r=m/n,p=Math.pow(10,Math.floor(Math.log10(r||1))),q=r/p;return(q<=1?1:q<=2?2:q<=2.5?2.5:q<=5?5:10)*p}const fmtD=t=>String(t);function showTip(){}function hideTip(){}');
  const svg=w.document.getElementById('s'),T=1790000000;let threw=null;
  try{w.stdChart(svg,640,170,T,T+10*86400,'day',{unit:'L',series:[{kind:'bars',color:'x',pts:[[T,5.3e-15],[T+86400,0],[T+2*86400,2e-16]],w:86400}]})}catch(e){threw=e}
  const n=svg.querySelectorAll('line.gl').length;ok(!threw&&n>0&&n<=12,'stdChart on its own, values of 1e-15: '+n+' grid lines'+(threw?' THREW '+threw:''))}
 console.log(fails?fails+' FAILED':'all passed');process.exit(fails?1:0)})();
