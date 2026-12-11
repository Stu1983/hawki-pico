// node tests_order_tiles.js firmware/  - the order date's words and colour, the same on the dashboard's Weeks left tile and the
// Oil page's Order tile (and the widget: tests_widget.js): "Order now" / "Now" in red from a day before the date (the date itself
// included), amber within 14 days, plain after. v1.3.254: the Oil page's tile stayed amber at "Now", and the dashboard said
// "Order now" at exactly a day but coloured it amber.
const {JSDOM}=require('jsdom');const fs=require('fs');const path=require('path');
const dir=process.argv[2]||'firmware/',common=fs.readFileSync(path.join(dir,'common.js.html'),'utf8');
const load=f=>fs.readFileSync(path.join(dir,f),'utf8').replace('<script src="/common.js"></script>',()=>'<script>'+common+'</script>');
const UI=load('ui.html'),HI=load('hist.html');
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};const wait=ms=>new Promise(r=>setTimeout(r,ms));
const NOW=Date.UTC(2026,10,16,11)/1000,H=3600,DAY=86400,M='aa:bb:cc:00:00:01';
const cv={step:10,h:1300,l:Array.from({length:131},(_,i)=>+(1323*(1-i/130)).toFixed(1))},mmOf=L=>Math.round(1300*(1-L/1323));
const recs=[];let L=700;for(let t=NOW-30*DAY;t<NOW;t+=H){L-=8/24;recs.push([t,mmOf(L)])}
const b=Buffer.alloc(recs.length*6);recs.forEach(([t,mm],i)=>{b.writeUInt32LE(t,i*6);b.writeUInt16LE(mm,i*6+4)});
const state={tanks:[{mac:M,name:'Tank 1',level:mmOf(L),litres:L,percent:40,age:60,battery:60,cfg:{capacity_l:1323,tank_l:1323,reserve_l:200,height_cm:130}}],found:[],primary:M,update:{version:'1.2.53'},ssid:'x',ip:'192.0.2.5'};
/* the page's own forecast, its order date moved to now + `ahead` days (everything else as worked out) */
function open(html,url,ahead){const errs=[];const w=new JSDOM(html,{url,runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){
 w.Date.now=()=>NOW*1000;w.setInterval=()=>0;w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false};
 w.fetch=async u=>({ok:true,status:200,json:async()=>u.startsWith('/api/state')?state:u.startsWith('/api/curve')?cv:{},arrayBuffer:async()=>u.startsWith('/api/hist')?b.buffer.slice(b.byteOffset,b.byteOffset+b.length):new ArrayBuffer(0)});
 w.onerror=m=>errs.push(String(m))}}).window;
 w.eval(ahead==null?'{const a0=analyse;analyse=function(){const A=a0.apply(this,arguments);if(A)A.fc=null;return A}}':'{const a0=analyse;analyse=function(){const A=a0.apply(this,arguments);if(A&&A.fc&&A.fc.ord!=null)A.fc.ord='+NOW+'+'+ahead+'*86400;return A}}');return {w,errs}}
const cls=e=>e.classList.contains('bad')?'red':e.classList.contains('warn')?'amber':'plain';
(async()=>{
 for(const[ahead,now,colour]of[[0.5,true,'red'],[1,true,'red'],[1.5,false,'amber'],[10,false,'amber'],[20,false,'plain']]){
  {const p=open(UI,'http://pico/#dash',ahead);await wait(1500);const g=id=>p.w.document.getElementById(id);
   const t=g('d_w1').textContent;
   ok((now?t==='Order now':/^Order around/.test(t))&&cls(g('d_wt'))===colour&&!p.errs.length,'dashboard, the date '+ahead+' day(s) ahead: "'+t+'" '+g('d_w2').textContent+', '+cls(g('d_wt'))+(p.errs.length?' ERR '+p.errs.join(' | '):''))}
  {const p=open(HI,'http://pico/history',ahead);await wait(1500);const g=id=>p.w.document.getElementById(id);
   const t=g('t_ord').textContent;
   ok((now?t==='Now':t!=='Now'&&t!=='–')&&cls(g('tl_ord'))===colour&&!p.errs.length,'Oil page, the date '+ahead+' day(s) ahead: "'+t+'" '+g('t_ord2').textContent+', '+cls(g('tl_ord'))+(p.errs.length?' ERR '+p.errs.join(' | '):''))}}
 /* no forecast, and the oil already at or under the reorder level: the Oil page says Now, red too (it was amber; Codex) */
 {const s0=state.tanks[0].litres;state.tanks[0].litres=180;const p=open(HI,'http://pico/history',null);await wait(1500);const g=id=>p.w.document.getElementById(id);state.tanks[0].litres=s0;
  ok(g('t_ord').textContent==='Now'&&/below the reorder level/.test(g('t_ord2').textContent)&&cls(g('tl_ord'))==='red'&&!p.errs.length,'Oil page, no forecast, 180 L under a 200 L reorder level: "'+g('t_ord').textContent+'" '+g('t_ord2').textContent+', '+cls(g('tl_ord'))+(p.errs.length?' ERR '+p.errs.join(' | '):''))}
 console.log(fails?fails+' FAILED':'all passed');process.exit(fails?1:0)})();
