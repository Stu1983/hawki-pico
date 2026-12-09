// node tests/tests_month_gaps.js firmware/  - "Usage by month" when a month has days without readings: those days are
// filled in (across a gap: the straight line between the readings either side; otherwise the month's own litres a day)
// and drawn apart from the measured, so a Pico set up on the 19th never shows November as 33 L.
const {JSDOM}=require('jsdom');const fs=require('fs');const path=require('path');
const dir=process.argv[2]||path.join(__dirname,'..','firmware'),common=fs.readFileSync(path.join(dir,'common.js.html'),'utf8');
const pg=fs.readFileSync(path.join(dir,'hist.html'),'utf8').replace('<script src="/common.js"></script>',()=>'<script>'+common+'</script>');
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};
const wait=ms=>new Promise(r=>setTimeout(r,ms));
const NOW=Date.UTC(2026,10,23,18,30)/1000,H=3600,DAY=86400,M='aa:bb:cc:00:00:02';
const cv={step:10,h:1300,l:Array.from({length:131},(_,i)=>1300-i*10)};  /* 1 L a mm: litres = 1300 - distance */
/* the friend's tank: hourly from 19 Nov 18:53 (heard at odd seconds), using 9.3 L a day; maybe one reading typed in for 29 Oct */
function hist(oct){const r=[];if(oct==='gap'){r.push([Date.UTC(2026,10,19,12)/1000,1300-1000],[Date.UTC(2026,10,23,12)/1000,1300-960]);const b=Buffer.alloc(12);r.forEach(([t,mm],i)=>{b.writeUInt32LE(t,i*6);b.writeUInt16LE(mm,i*6+4)});return b.buffer.slice(b.byteOffset,b.byteOffset+b.length)}if(oct)r.push([Date.UTC(2026,9,29,8)/1000,1300-436]);const t0=Date.UTC(2026,10,19,18,53,58)/1000;
 for(let t=t0;t<=NOW;t+=H)r.push([t,Math.round(1300-(310-9.3*(t-t0)/DAY))]);
 const b=Buffer.alloc(r.length*6);r.forEach(([t,mm],i)=>{b.writeUInt32LE(t,i*6);b.writeUInt16LE(mm,i*6+4)});return b.buffer.slice(b.byteOffset,b.byteOffset+b.length)}
const state={tanks:[{mac:M,name:'Tank 1',level:1300-283,litres:283,percent:22,age:60,cfg:{capacity_l:1300,reserve_l:60,height_cm:130}}],found:[],primary:M,year_l:2200,update:{version:'1.3.28',boot:1},pin_set:true,ssid:'x',ip:'192.0.2.5'};
function open(oct){return new JSDOM(pg,{url:'http://pico/history?mac='+M,runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){w.Date.now=()=>NOW*1000;w.setInterval=()=>0;
 w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false};w.localStorage.hawkiSession='s';
 w.fetch=async u=>({ok:true,status:200,json:async()=>u.startsWith('/api/state')?state:u.startsWith('/api/curve')?cv:{},text:async()=>'{}',clone(){return this},arrayBuffer:async()=>u.startsWith('/api/hist')?hist(oct):new ArrayBuffer(0)})}}).window}
(async()=>{const fcs=[];
 for(const oct of[true,false]){const w=open(oct);await wait(900);const d=w.document;
  const rows=[...d.querySelectorAll('#tbl tr')].map(r=>[...r.children].map(c=>c.textContent)),nov=rows.find(x=>x[0]==='Nov')[1];
  const tot=+nov.match(/^(\d+) L/)[1],fill=+(nov.match(/≈(\d+) filled in/)||[0,0])[1],st=d.getElementById('c2s').textContent,lg=d.getElementById('lg2').textContent;
  /* measured: 19 Nov midnight-to-midnight days, 20-22 Nov = 3 x 9.3 = 28 L */
  if(oct){/* 29 Oct 436 L to 19 Nov ~310 L: ~5.9 L a day across the gap, so 1-19 Nov ~ 19 x 5.9 = 112 L */
   ok(fill>=100&&fill<=125&&tot>=fill+25&&tot<=fill+40,'a reading on 29 Oct, the Pico from 19 Nov: November filled in across the gap: '+nov);
   const oc=rows.find(x=>x[0]==='Oct')[1],ol=+oc.match(/^(\d+) L/)[1];ok(ol>=12&&ol<=22&&/filled in/.test(oc),'October gets only its share of that gap (29-31 Oct), nothing multiplied out from it: '+oc)}
  else ok(fill>=150&&fill<=200&&tot>=fill+25,'no earlier reading: 1-19 Nov at the measured 9.3 L a day: '+nov);
  fcs.push(nov.match(/\+ ≈(\d+) L = ≈\d+ L$/)[1]);if(fcs.length===2)ok(fcs[0]===fcs[1],'the forecast is the same with or without the gap filled in (it never feeds the forecast): '+fcs.join(' / '));
  ok(/No readings \(filled in\)/.test(lg)&&/L filled in\)/.test(st),'legend and summary say part of it is filled in: '+st);
  {const tips=[];w.showTip=(e,l)=>tips.push(l.join('|'));[...d.querySelectorAll('#c2 .mhit')].forEach(h=>h.dispatchEvent(new w.Event('pointerdown')));
   const tn=tips.find(t=>t.startsWith('Nov ')),mt=tn&&tn.match(/Month total ≈ (\d+) L/),tb=nov.match(/= ≈(\d+) L$/);
   ok(mt&&tb&&mt[1]===tb[1]&&/about \d+ L (of it )?on \d+ days? without readings/i.test(tn),'used, filled in and forecast: the tooltip\'s month total is the table\'s ('+(mt&&mt[1])+' / '+(tb&&tb[1])+')');
   {const sf=tn&&tn.match(/So far, 1–(\d+) Nov: (\d+) L/),fc=tn&&tn.match(/Forecast, (\d+)–30 Nov: ≈ (\d+) L/),pa=[...(tn||'').matchAll(/(\d+% less than|\d+% more than|the same as) an average year's ([^|]+)/g)];
    ok(sf&&fc&&+fc[1]===+sf[1]+1&&Math.abs(+sf[2]+ +fc[2]-+mt[1])<=1&&pa.length===3&&/1–\d+ Nov/.test(pa[0][2])&&/–30 Nov/.test(pa[1][2])&&/November \(\d+ L\)/.test(pa[2][2]),
     'the month under way in two parts, each against the same days of an average year, then the whole month ("25% less" for the month next to "13% less" for the days gone alone read as a contradiction, Stu): '+tn)}}
  const bar=[...d.querySelectorAll('#c2 rect[opacity="0.4"]')];ok(bar.length>=1,'the filled-in part drawn lighter, on the measured bar')}
 /* the last reading 4 days ago: those days are the forecast's, never filled in as well */
 {const T2=NOW;const w=new JSDOM(pg,{url:'http://pico/history?mac='+M,runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){w.Date.now=()=>(T2+4*DAY)*1000;w.setInterval=()=>0;
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false};w.localStorage.hawkiSession='s';
  w.fetch=async u=>({ok:true,status:200,json:async()=>u.startsWith('/api/state')?Object.assign({},state,{tanks:[Object.assign({},state.tanks[0],{age:4*DAY})]}):u.startsWith('/api/curve')?cv:{},text:async()=>'{}',clone(){return this},arrayBuffer:async()=>u.startsWith('/api/hist')?hist(false):new ArrayBuffer(0)})}}).window;
  await wait(900);const nov=[...w.document.querySelectorAll('#tbl tr')].map(r=>[...r.children].map(c=>c.textContent)).find(x=>x[0]==='Nov')[1],m=nov.match(/^(\d+) L.*≈(\d+) filled in\) \+ ≈(\d+) L = ≈\d+ L$/);
  ok(m&&+m[2]<=200&&+m[1]+ +m[3]<=330,'readings stopped 4 days ago: the days since are only forecast, not filled in too: '+nov)}
 {const w=open('gap');await wait(900);const d=w.document,tips=[];w.showTip=(e,l)=>tips.push(l.join('|'));[...d.querySelectorAll('#c2 .mhit')].forEach(h=>h.dispatchEvent(new w.Event('pointerdown')));
  const tn=tips.find(t=>t.startsWith('Nov '))||'';ok(tn&&!/So far, 1–/.test(tn),"two readings 4 days apart, nothing measured a whole day: no 'so far, 1-22 Nov' for the few days filled in (it said '1-22 Nov: 30 L, 83% less', Codex): "+tn)}
 /* v1.3.209: the forecast part of the month under way gets the same "allowing for the weather" line as the days so far,
   so the two compare like with like (they said 13% less allowing for the weather, then 19% less with "its weather 7%
   milder": Stu, 8 Dec 2026); never when the forecast doesn't go by the weather (wxW 0) */
 {const vm=require('vm'),c={};vm.createContext(c);vm.runInContext(common+';this.mSplitLines=mSplitLines;this.L0=null;',c);c.L0=v=>Math.round(v)+' L';
  const DAYn=86400,dim=31,d1=7,avgD=10,wx=t=>{const d=new Date(t*1000).getDate();return d<=7?0.98:d<=23?0.93:1},A={avg:()=>avgD,wxW:1,wxh:Object.assign(t=>wx(t),{usual:()=>1,has:t=>new Date(t*1000).getDate()<=23}),avgWx:t=>new Date(t*1000).getDate()<=23?avgD*wx(t):null};
  const q={y:2026,m:11,dim,used:0.87*avgD*0.98*d1,est:0,miss:0,fc:0.86*avgD*(16*0.93+8),avg:avgD*dim},w={u:q.used,e:avgD*0.98*d1,r:0.98,n:d1};
  const L=[];vm.runInContext('mSplitLines',c)(L,A,q,d1,null,v=>v,w);const T=L.join('|');
  ok(/· The weather was 2% milder\. Against an average year in that weather: 13% less\|Forecast, 8–31 Dec[^|]*\|· \d+% less than an average year's 8–31 Dec\|· The weather looks 5% milder\. Against an average year in that weather: 14% less\|Month total/.test(T),'the forecast part allowing for its weather too, beside the days so far: '+L.slice(2,6).join(' / '));
  const L2=[];vm.runInContext('mSplitLines',c)(L2,{...A,wxW:0},q,d1,null,v=>v,w);
  ok(L2.filter(x=>/Against an average year in that weather/.test(x)).length===1&&!/milder than usual/.test(L2.join('|')),'no weather used by the forecast (wxW 0): only the days so far get the line')
  const L3=[];vm.runInContext('mSplitLines',c)(L3,{...A,avgWx:t=>new Date(t*1000).getDate()>20?null:A.avgWx(t),avgSrc:t=>new Date(t*1000).getDate()>20?'own':'given'},q,d1,null,v=>v,w);
  const L4=[];vm.runInContext('mSplitLines',c)(L4,{...A,avgWx:t=>new Date(t*1000).getDate()>23?null:A.avgWx(t),avgSrc:t=>new Date(t*1000).getDate()>23?'own':'given'},q,d1,null,v=>v,w);
  ok(L4.filter(x=>/Against an average year in that weather/.test(x)).length===1,'your own earlier readings past the 16-day forecast (their own year\'s weather): no line either (Codex)');
  ok(L3.filter(x=>/Against an average year in that weather/.test(x)).length===1,'an average year partly from your own earlier readings (no weather to put them to): no "allowing for the weather" for the forecast part')}
process.exit(fails?1:0)})();
