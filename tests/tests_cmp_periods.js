// node tests/tests_cmp_periods.js firmware/  - the Heating page's "Compare two periods" (hist.html cmpFit, drawCmp; v1.3.248, Stu:
// "is it fair to compare across a much longer period?"): the second period's firing against the first's AT THE SAME OUTSIDE
// TEMPERATURE (a line through the first period's days), each period's averages, days estimated from hourly averages counted
// for the firing only, the rooms' minutes below target per room, and the periods kept. Made-up days.
const {JSDOM}=require('jsdom');const fs=require('fs');const path=require('path');
const dir=process.argv[2]||'firmware/',common=fs.readFileSync(path.join(dir,'common.js.html'),'utf8');
const page=fs.readFileSync(path.join(dir,'hist.html'),'utf8').replace('<script src="/common.js"></script>',()=>'<script>'+common+'</script>');
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};
const wait=ms=>new Promise(r=>setTimeout(r,ms));
/* 1) the line, on its own */
{const w=new JSDOM(page,{url:'http://pico/heating',runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){w.fetch=async()=>({ok:false,status:404,json:async()=>({}),arrayBuffer:async()=>new ArrayBuffer(0)})}}).window;
 const F=w.cmpFit;const line=T=>200-10*T;
 const A=[2,4,6,8,10].map(T=>({T,fire:line(T)})),B=[3,7,9].map(T=>({T,fire:line(T)+12}));
 let r=F(A,B);ok(Math.abs(r.d-12)<1e-9&&r.se<1e-6&&!r.out,'firing 12 min a day over the first period\'s line: +12 (got '+r.d+', se '+r.se+')');
 ok(Math.abs(r.exp-(200-10*19/3))<1e-9,'...against what the first would have fired at the second\'s mean temperature ('+r.exp.toFixed(1)+')');
 r=F(A,[{T:20,fire:0}]);ok(r.out,'a second period far milder than any of the first\'s days: flagged as beyond the line');
 r=F(A.slice(0,4),B);ok(/5 whole days/.test(r.why||''),'4 days in the first period: not enough ('+r.why+')');
 r=F([5,5.5,6,6.2,6.5].map(T=>({T,fire:100})),B);ok(/2 °C/.test(r.why||''),'the first period\'s days all within 2 °C: no line ('+r.why+')');
 r=F(A,[{T:null,fire:50}]);ok(/no whole days with temperatures/.test(r.why||''),'no temperatures in the second period: said so');
 /* with noise the se is the difference of means' (the line's uncertainty included) */
 /* any figure, not just the firing: the rooms' minutes below target (v1.3.252); days without it left out of that figure only */
 {const Ar=[2,4,6,8,10].map(T=>({T,fire:line(T),below:90-3*T})),Br=[3,7,9].map(T=>({T,fire:line(T),below:90-3*T-20})).concat([{T:5,fire:line(5),below:null}]);
  const rb=F(Ar,Br,'below'),rf=F(Ar,Br);ok(Math.abs(rb.d+20)<1e-9&&Math.abs(rf.d)<1e-9,'rooms 20 min a day less below target at the same temperature: '+rb.d+' (firing: '+rf.d+')');
  ok(/5 whole days/.test(F(Ar.map((x,i)=>i?x:{...x,below:null}),Br,'below').why||''),'a first-period day with no rooms figure: 4 days, not enough for the rooms line')
  /* rooms read only on the first period's cold days, the second period mild: the rooms line is stretched though the firing one isn't (Codex) */
  const Aw=[2,4,6,8,10,14,18,20].map(T=>({T,fire:line(T),below:T<=10?90-3*T:null})),Bw=[18,19,20].map(T=>({T,fire:line(T),below:60}));
  ok(F(Aw,Bw,'below').out&&!F(Aw,Bw).out,'the rooms line beyond its own days, the firing one not: flagged for the rooms only')}
 const An=[1,3,5,7,9,11].map((T,i)=>({T,fire:line(T)+(i%2?6:-6)}));r=F(An,[{T:6,fire:line(6)}]);ok(r.se>0&&Math.abs(r.d)<6,'noisy first period: d '+r.d.toFixed(1)+' se '+r.se.toFixed(1))}
/* 2) the card on the page: made-up boiler hours, weather and rooms */
(async()=>{
 const w=new JSDOM(page,{url:'http://pico/heating',runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){
  w.localStorage.hawkiPageH='boil';w.localStorage.hawkiCmp=JSON.stringify(['2026-11-01','2026-11-10','2026-11-11','2026-11-15']);
  w.fetch=async()=>({ok:false,status:404,json:async()=>({}),arrayBuffer:async()=>new ArrayBuffer(0)})}}).window;
 await wait(300);
 const day=(y,m,d)=>new Date(y,m-1,d).getTime()/1000,di=(y,m,d)=>Math.round(Date.UTC(y,m-1,d)/864e5)-10957;
 /* 1-10 Nov: fire 200-10*T min/day spread over the hours, 2 starts an hour... days 1-5 estimated only (hourly averages); 11-15 Nov: 15 min a day more */
 const BLd={},BLe={},wx={},rows=[];
 for(let d=1;d<=15;d++){const T=d%5*2,t=day(2026,11,d),fire=(200-10*T+(d>10?15:0))*60,h0=Math.floor(t/3600),n=Math.round((day(2026,11,d+1)-t)/3600);
  for(let h=0;h<n;h++){if(d<=5)BLe[h0+h]=fire/n;else BLd[h0+h]=[fire/n,600,1,100]}
  wx[di(2026,11,d)]=[T-2,T+2];for(let r=1;r<=3;r++)rows.push([di(2026,11,d),r,0,0,19,20,d>10?30:60])}
 w.eval('now='+(day(2026,11,20)+43200)+';BL={d:'+JSON.stringify(BLd)+',e:'+JSON.stringify(BLe)+'};RWX=Promise.resolve('+JSON.stringify(wx)+');TD={h:{},r:'+JSON.stringify(rows)+',rFrom:0,n:{},kinds:{}};PG="boil"');
 await w.eval('drawCmp()');const d=w.document,v=id=>d.getElementById(id).textContent;
 ok(['cpA0','cpA1','cpB0','cpB1'].map(x=>d.getElementById(x).value).join(' ')==='2026-11-01 2026-11-10 2026-11-11 2026-11-15','the periods kept from before are used');
 ok(v('cpA_n')==='10'&&v('cpB_n')==='5'&&v('cpA_d')==='5'&&v('cpB_d')==='5','whole days, and of them read in detail: '+v('cpA_n')+'/'+v('cpA_d')+' | '+v('cpB_n')+'/'+v('cpB_d'));
 ok(v('cpA_s')==='24.0'&&v('cpB_s')==='24.0','starts a day from the detailed days only: '+v('cpA_s')+' | '+v('cpB_s'));
 ok(v('cpA_p')==='4h 00m','heating on, burner off: '+v('cpA_p'));
 ok(v('cpA_r')==='60 min'&&v('cpB_r')==='30 min','rooms below target, each room a day: '+v('cpA_r')+' | '+v('cpB_r'));
 ok(/fired 15 min a day more/.test(v('cpN'))&&/clear difference/.test(v('cpN')),'at the same outside temperature: '+v('cpN').slice(0,120));
 ok(/the days read in detail only/.test(v('cpN')),'says where starts come from when some days are estimated');
 /* the rooms' minutes below target put to the weather the same way (v1.3.252, Stu: did running the pump longer get the heat to the rooms?) */
 ok(/Rooms below target \(each room, a day\), at the same outside temperature: 30 min less in the second period, give or take 0 min: a clear difference\./.test(v('cpN')),'the rooms at the same outside temperature: '+v('cpN').slice(v('cpN').indexOf('Rooms')));
 /* a period picked: kept */
 d.getElementById('cpB1').value='2026-11-13';d.getElementById('cpB1').onchange();await wait(50);
 ok(JSON.parse(w.localStorage.hawkiCmp)[3]==='2026-11-13'&&v('cpB_n')==='3','a new end date: kept and used ('+w.localStorage.hawkiCmp+', '+v('cpB_n')+' days)');
 /* the minutes shown never read "2h 60m" */
 w.eval('BL.d={};BL.e={}');const h0=Math.floor(day(2026,11,12)/3600);for(let h=0;h<24;h++)w.eval('BL.d['+(h0+h)+']=['+(179.6*60/24)+',0,1,100]');
 d.getElementById('cpB0').value=d.getElementById('cpB1').value='2026-11-12';await w.eval('drawCmp()');ok(v('cpB_f')==='3h 00m','179.6 min a day shows as 3h 00m, not 2h 60m ('+v('cpB_f')+')');
 /* a day read only half of each hour (24 hours at 50%): not a whole day (Codex: its part-firing counted as a full day's) */
 w.eval('BL.d={};BL.e={}');const h1=Math.floor(day(2026,11,13)/3600);for(let h=0;h<24;h++)w.eval('BL.d['+(h1+h)+']=[60,0,1,50]');
 d.getElementById('cpB0').value=d.getElementById('cpB1').value='2026-11-13';await w.eval('drawCmp()');ok(v('cpB_n')==='0','a day read at 50% each hour: not counted ('+v('cpB_n')+')');
 /* the first period never fired: no percentage (was +Infinity%); both nothing: "no clear difference" (was "give or take 0: clear") */
 w.eval('BL.d={};BL.e={}');for(let k=1;k<=7;k++){const hh=Math.floor(day(2026,11,k)/3600);for(let h=0;h<24;h++)w.eval('BL.d['+(hh+h)+']=[0,0,0,100]')}
 d.getElementById('cpA0').value='2026-11-01';d.getElementById('cpA1').value='2026-11-05';d.getElementById('cpB0').value='2026-11-06';d.getElementById('cpB1').value='2026-11-07';
 await w.eval('drawCmp()');ok(/the same/.test(v('cpN'))&&/no clear difference/.test(v('cpN')),'neither period fired: '+v('cpN').slice(0,110));
 const h2=Math.floor(day(2026,11,6)/3600);for(let h=0;h<24;h++)w.eval('BL.d['+(h2+h)+']=[150,0,1,100]');await w.eval('drawCmp()');
 ok(!/Infinity|NaN|%\)/.test(v('cpN'))&&/more/.test(v('cpN')),'the first period never fired, the second did: no percentage: '+v('cpN').slice(0,140));
 /* overlapping periods: not compared (Codex: the same days on both sides read as no difference with a spread) */
 d.getElementById('cpA0').value='2026-11-01';d.getElementById('cpA1').value='2026-11-06';d.getElementById('cpB0').value='2026-11-06';d.getElementById('cpB1').value='2026-11-07';
 await w.eval('drawCmp()');ok(/overlap/.test(v('cpN')),'periods sharing a day: '+v('cpN').slice(0,90));
 /* the rooms read only on the first period's cold days, the second mild: the rooms' sentence says it is a guess beyond them (Codex) */
 {const BLx={},wxx={},rx=[],T=d=>d<=8?[2,4,6,8,10,14,18,20][d-1]:d<=10?5:[18,19,20][d-11];
  for(let k=1;k<=13;k++){const t=day(2026,11,k),hh=Math.floor(t/3600);for(let h=0;h<24;h++)BLx[hh+h]=[(200-5*T(k))*60/24,0,1,100];wxx[di(2026,11,k)]=[T(k)-1,T(k)+1];if(k<=5||k>10)for(let r=1;r<=2;r++)rx.push([di(2026,11,k),r,0,0,19,20,k>10?60:90-3*T(k)])}
  w.eval('BL={d:'+JSON.stringify(BLx)+',e:{}};RWX=Promise.resolve('+JSON.stringify(wxx)+');TD={h:{},r:'+JSON.stringify(rx)+',rFrom:0,n:{},kinds:{}}');
  d.getElementById('cpA0').value='2026-11-01';d.getElementById('cpA1').value='2026-11-08';d.getElementById('cpB0').value='2026-11-11';d.getElementById('cpB1').value='2026-11-13';
  await w.eval('drawCmp()');const s=v('cpN');ok(/27 min more in the second period/.test(s)&&/The rooms' days in the second period were milder or colder than any of the first's: a guess beyond them\./.test(s)&&!/Its weather was outside/.test(s),'rooms only on cold first-period days: '+s.slice(s.indexOf('Rooms')))}
 /* too few room days in the first period: the rooms' sentence says what it needs, in words that read */
 {const BLy={},wxy={},ry=[];for(let k=1;k<=13;k++){const T=k%5*2,t=day(2026,11,k),hh=Math.floor(t/3600);for(let h=0;h<24;h++)BLy[hh+h]=[(200-5*T)*60/24,0,1,100];wxy[di(2026,11,k)]=[T-1,T+1];if(k<=3||k>10)ry.push([di(2026,11,k),1,0,0,19,20,50])}
  w.eval('BL={d:'+JSON.stringify(BLy)+',e:{}};RWX=Promise.resolve('+JSON.stringify(wxy)+');TD={h:{},r:'+JSON.stringify(ry)+',rFrom:0,n:{},kinds:{}}');
  d.getElementById('cpA0').value='2026-11-01';d.getElementById('cpA1').value='2026-11-08';d.getElementById('cpB0').value='2026-11-11';d.getElementById('cpB1').value='2026-11-13';
  await w.eval('drawCmp()');ok(/Rooms below target: the first period needs 5 days with room figures and temperatures\./.test(v('cpN')),'3 room days in the first period: '+v('cpN').slice(v('cpN').indexOf('Rooms')))}
 console.log(fails?fails+' FAILED':'all passed');process.exit(fails?1:0)})();
