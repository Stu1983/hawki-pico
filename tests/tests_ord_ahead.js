// node tests_ord_ahead.js firmware/  - the Weeks left tile's line under the order date: the forecast's own average use
// to that date, and "colder"/"milder" only when the weather it goes by for those days differs 15%+ from the last 7 days'
// AND its own use moves the same way (v1.3.251).
const fs=require('fs'),path=require('path'),vm=require('vm');const dir=process.argv[2];
const ctx={console,self:{}};vm.createContext(ctx);vm.runInContext(fs.readFileSync(path.join(dir,'common.js.html'),'utf8')+';this.ordAhead=ordAhead;this.ordAheadText=ordAheadText;this.analyse=analyse;this.wxHeat=wxHeat;this.wxKey=wxKey;',ctx);
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};
const DAY=86400,T0=Date.UTC(2026,11,11,12)/1000,fmt=t=>new Date(t*1000).toISOString().slice(5,10);
/* A forecast as analyse() gives it: rate(t) (step i from T0 ahead; pastRate a day before T0), the path sim() makes from it
   (clipped at empty), the order date the first step at or under the reserve; the weather h: need(i) ahead, pastNeed before. */
function A(rate,need,pastNeed,o={}){const t0=o.t0||T0,start=o.start??350,reserve=o.reserve??150,pastRate=o.pastRate??(pastNeed&&need?rate(0)*pastNeed/need(0):rate(0));
 const R=t=>t<t0?pastRate:rate(Math.floor((t-t0)/DAY));const p=[[t0,start]];let l=start,ord=null,ordK=null;
 for(let i=0;i<60;i++){const t=t0+i*DAY;l-=R(t);p.push([t+DAY,Math.max(0,l)]);if(ord==null&&l<=reserve){ord=t+DAY;ordK=p.length-1}}  /* (ordK: the step it is reached in, as analyse()'s sim since v1.3.253) */
 let h=null;if(need){h=o.h||(t=>t<t0?pastNeed:need(Math.floor((t-t0)/DAY)));h.has=t=>o.noPast?t>=t0:true}
 /* the same forecast in other weather (analyse()'s rateWith): its use scales with the weather's need, or (flat) takes no notice of it */
 const rateWith=hf=>o.flat||!h?R:(t=>R(t)*hf(t)/h(t));
 return Object.assign({fc:{ord,path:p,ordK},rate:R,rateWith,wxh:h,wx:'Town'},o.A||{})}
{const a=A(()=>10,()=>2,1.5),o=ctx.ordAhead(a),t=ctx.ordAheadText(a,fmt);
 ok(Math.abs(o.r-10)<1e-9&&o.days===20,'10 L a day to the date: r '+o.r+' over '+o.days+' days');
 ok(Math.abs(o.w-2/1.5)<1e-9&&t.text==='10 L/day: colder','33% more heating than the last 7 days, use up with it: "'+t.text+'"');
 ok(/33% more heating than the last 7 days/.test(t.title),'the hover says by how much: "'+t.title+'"')}
{const t=ctx.ordAheadText(A(()=>4,()=>1,1.5),fmt);ok(t.text==='4.0 L/day: milder'&&/33% less heating/.test(t.title),'milder ahead: "'+t.text+'" / '+t.title)}
{const t=ctx.ordAheadText(A(()=>7,()=>1.6,1.5),fmt);ok(t.text==='7.0 L/day','7% more heating: no word ("'+t.text+'")');ok(/needs 7% more heating/.test(t.title),'...the hover still gives it')}
{const t=ctx.ordAheadText(A(()=>7,()=>1.52,1.5),fmt);ok(/about the same heating as the last 7 days/.test(t.title),'within 5%: "about the same" ('+t.title+')')}
{const t=ctx.ordAheadText(A(()=>9,()=>2,1.5,{noPast:true}),fmt);ok(t.text==='9.0 L/day'&&/from now to [0-9-]+\.$/.test(t.title),'last 7 days without weather: no comparison ("'+t.text+'" / '+t.title+')')}
{const t=ctx.ordAheadText(A(()=>9,null),fmt);ok(t.text==='9.0 L/day','no weather at all: the use alone')}
{const a=A(i=>i<5?7:12,i=>i<5?1.4:2.3,1.5),o=ctx.ordAhead(a);let s=0;for(let i=0;i<o.days;i++)s+=i<5?7:12;
 ok(Math.abs(o.r-s/o.days)<1e-9,'mild days then a cold spell: the average of the days to the date ('+o.r.toFixed(2)+')')}
/* only weather the forecast really goes by (Codex): the history to fit it may be short, or a typical year still partly on the usual weather */
for(const[f,why]of[[{wx:null},'the built-in shape (A.wx null)'],[{yearL:2200,wxFig:'Town',wxW:0.5},'a typical year half on the usual weather'],[{yearL:2200,wxFig:null,wxW:0},'a typical year with no weather'],[{useOwn:true,ownWx:null},'earlier years not put to the weather']]){
 const t=ctx.ordAheadText(A(()=>10,()=>2,1.5,{A:f}),fmt);ok(t.text==='10 L/day'&&/from now to [0-9-]+\.$/.test(t.title),why+': no colder/milder ("'+t.text+'" / '+t.title+')')}
for(const[f,why]of[[{yearL:2200,wxFig:'Town',wxW:1},'a typical year on the weather in full'],[{useOwn:true,ownWx:'Town',wx:null},'earlier years put to the weather']]){
 const t=ctx.ordAheadText(A(()=>10,()=>2,1.5,{A:f}),fmt);ok(t.text==='10 L/day: colder',why+': "'+t.text+'"')}
/* Codex 1: no reserve, the last step runs the tank past empty: the path is clipped at 0, the average is still the rates' */
{const o=ctx.ordAhead(A(()=>10,null,null,{start:25,reserve:0}));ok(o&&o.days===3&&Math.abs(o.r-10)<1e-9,'25 L at 10 L/day, no reserve: 10 L/day over 3 days, not 8.3 from the clipped path ('+(o&&o.r)+')')}
/* Codex 2: colder weather ahead the forecast doesn't follow (an earlier summer taken as it was): no "colder" */
{const t=ctx.ordAheadText(A(()=>1,()=>2,0.1,{start:170,pastRate:1,flat:true,A:{useOwn:true,ownWx:'Town'}}),fmt);ok(t.text==='1.0 L/day','weather 20x colder, the forecast takes no notice: "'+t.text+'"')}
{const t=ctx.ordAheadText(A(()=>1.75,()=>2,0.1,{start:170,pastRate:1.73,flat:true,A:{useOwn:true,ownWx:'Town'}}),fmt);ok(t.text==='1.8 L/day','...and its use rising a little for another reason, as it happens the same way: still no "colder" ("'+t.text+'")')}
{const t=ctx.ordAheadText(A(()=>5,()=>2,1.5,{pastRate:7}),fmt);ok(t.text==='5.0 L/day: colder','less use than last week, but the weather adds to it: "colder" is still true ("'+t.text+'")')}
/* Codex 3: the days sim() reads are the calendar days its steps fall on (from 18:00, not the next noon) */
{const t0=Date.UTC(2026,11,11,18)/1000,d13=Date.UTC(2026,11,13)/1000,h=t=>t>=d13?1.7:1;
 const t=ctx.ordAheadText(A(()=>10,()=>1,1,{t0,h,start:350,reserve:335,pastRate:10}),fmt);
 ok(t.text==='10 L/day'&&/about the same heating/.test(t.title),'order Dec 13 18:00: Dec 11 and 12 read (same as the week before), not Dec 13: "'+t.text+'" / '+t.title)}
{const seen=[],t0=Date.UTC(2026,9,26,11,30)/1000,h=t=>{if(t<t0)seen.push(new Date(t*1000).toLocaleDateString('en-GB',{timeZone:'Europe/London'}));return 1};
 ctx.ordAhead(A(()=>10,()=>1,1,{t0,h}));ok(seen.length===7&&new Set(seen).size===7&&seen[0]==='25/10/2026'&&seen[6]==='19/10/2026','after the clocks go back: 7 different days, 25 Oct back to 19 Oct ('+seen.join(' ')+')')}
/* the real analyse(), Codex's cases: colder weather ahead the forecast takes no notice of gets no word, and rateWith(its own weather) is rate */
{const U=Date.UTC(2026,6,15)/1000,P=[];for(let i=0;i<=400*24;i++){const x=i/24;P.push([U-400*DAY+i*3600,630-x-x*x/800])}
 const norm=[9,8.5,7.5,5.5,3,1,0.3,0.4,1.5,4,6.5,8.5],rec={},cold={};for(let i=-800;i<0;i++)rec[ctx.wxKey(U+i*DAY)]=[13,13];for(let i=0;i<20;i++)cold[ctx.wxKey(U+i*DAY)]=[0,0];
 const a=ctx.analyse(P,{now:U,reserve:20,heat:ctx.wxHeat(rec,cold,norm)}),t=ctx.ordAheadText(a,fmt);ok(t&&!/colder|milder/.test(t.text),'summer, earlier years taken as they were (and rising), a cold forecast: "'+(t&&t.text)+'"')}
{const T=(y,m,d)=>Date.UTC(y,m-1,d)/1000,U=T(2026,12,11),P=[];for(let t=T(2025,10,1);t<=T(2025,11,30);t+=3600)P.push([t,1000-5*(t-T(2025,10,1))/DAY]);for(let t=T(2026,11,1);t<=U;t+=3600)P.push([t,500-5*(t-T(2026,11,1))/DAY]);
 const rec={},fc={};for(let i=-7;i<0;i++)rec[ctx.wxKey(U+i*DAY)]=[12.5,12.5];for(let i=0;i<16;i++)fc[ctx.wxKey(U+i*DAY)]=[10.5,10.5];
 const a=ctx.analyse(P,{now:U,reserve:200,heat:ctx.wxHeat(rec,fc,Array(12).fill(1))}),t=ctx.ordAheadText(a,fmt);
 ok(a.useOwn&&!a.wx&&t&&!/colder|milder/.test(t.text),'earlier years with no day to match fall back to the built-in shape: no "colder" ("'+(t&&t.text)+'")');
 const h=a.wxh,own=t=>h.has(t)?h(t):h.usual(t),rw=a.rateWith(own);let mx=0;for(let i=0;i<400;i++){const tt=U+i*DAY;mx=Math.max(mx,Math.abs(rw(tt)-a.rate(tt)))}ok(mx===0,'rateWith(its own weather) is rate, 400 days ('+mx+')')}
ok(ctx.ordAhead({fc:{ord:null,path:[[T0,100],[T0+DAY,99]]},rate:()=>1})===null,'no order date: nothing');
ok(ctx.ordAhead({fc:{ord:T0,path:[[T0,100]]},rate:()=>1})===null,'order date now (tank at the reserve): nothing');
ok(ctx.ordAhead(null)===null&&ctx.ordAhead({})===null,'no forecast: nothing');
console.log(fails?fails+' FAILED':'all passed');process.exit(fails?1:0);
