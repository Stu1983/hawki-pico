// node tests_fitcap.js firmware/  - the tank-capacity fit (several ~2 s curve requests to the Pico) only runs when
// the Deliveries page is open, and isn't redone for the same tank, settings and deliveries.
const {JSDOM}=require('jsdom');const fs=require('fs');const path=require('path');
const dir=process.argv[2],common=fs.readFileSync(path.join(dir,'common.js.html'),'utf8');
const html=fs.readFileSync(path.join(dir,'hist.html'),'utf8').replace('<script src="/common.js"></script>',()=>'<script>'+common+'</script>');
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};
const wait=ms=>new Promise(r=>setTimeout(r,ms));
const NOW=Date.UTC(2026,10,16,11)/1000,H=3600,DAY=86400,M='aa:bb:cc:00:00:01';
const cv={step:10,h:1300,l:Array.from({length:131},(_,i)=>+(1323*(1-i/130)).toFixed(1))},mmOf=L=>Math.round(1300*(1-L/1323));
const recs=[];let L=400,fillT=null;for(let t=NOW-60*DAY;t<NOW;t+=H){L-=8/24;if(!fillT&&t>NOW-30*DAY){L+=600;fillT=t}recs.push([t,mmOf(L)])}
const b=Buffer.alloc(recs.length*6);recs.forEach(([t,mm],i)=>{b.writeUInt32LE(t,i*6);b.writeUInt16LE(mm,i*6+4)});
const state={tanks:[{mac:M,name:'Tank 1',level:mmOf(L),litres:L,percent:30,age:60,cfg:{capacity_l:1323,tank_l:1323,reserve_l:200,height_cm:130}}],found:[],primary:M};
const deliv={[M]:[{t:fillT,litres:610,total:null,ppl:null,supplier:'',note:''}]};
function open(hash){const curves=[];const w=new JSDOM(html,{url:'http://pico/history'+hash,runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){w.Date.now=()=>NOW*1000;
 w.fetch=async u=>{if(/tank_l=/.test(u))curves.push(u);return {ok:true,status:200,json:async()=>u.startsWith('/api/state')?state:u.startsWith('/api/curve')?cv:u.startsWith('/api/deliveries')?deliv:{},
  arrayBuffer:async()=>u.startsWith('/api/hist')?b.buffer.slice(b.byteOffset,b.byteOffset+b.length):new ArrayBuffer(0)}}}}).window;return {w,curves}}
(async()=>{
 {const p=open('');p.w.localStorage.hawkiPage='use';await wait(800);
  ok(p.curves.length===0,'history opened on Usage: no capacity-fit requests ('+p.curves.length+')');
  p.w.page('del');await wait(800);const n=p.curves.length;
  ok(n>0&&/capacity|fits/.test(p.w.document.getElementById('fit').textContent),'opening Deliveries runs it: '+n+' requests, "'+p.w.document.getElementById('fit').textContent.slice(0,60)+'"');
  p.w.renderDeliveries();await wait(500);ok(p.curves.length===n,'shown again (e.g. after saving a delivery): no new requests ('+(p.curves.length-n)+')');
  p.w.page('use');p.w.page('del');await wait(300);ok(p.curves.length===n,'switching pages back and forth: none either')}
 /* a fit cut short by a failed request isn't kept: the next showing tries again */
 {const p=open('#deliveries');let n=0;const real=p.w.fetch;p.w.fetch=async u=>{if(/tank_l=/.test(u)&&++n===3)throw new TypeError('Failed to fetch');return real(u)};
  await wait(800);const a=p.curves.length;p.w.fetch=real;p.w.renderDeliveries();await wait(800);
  ok(p.curves.length>a,'after a failed request the next showing fits again ('+(p.curves.length-a)+' more requests)')}
 /* the very first curve request fails (the Pico busy; a backup view, which works none out): said so, never "working out..." for good (v1.3.250) */
 {const p=open('#deliveries');const real=p.w.fetch;p.w.fetch=async u=>{if(/tank_l=/.test(u))return{ok:false,status:404,json:async()=>({})};return real(u)};
  p.w.renderDeliveries();await wait(800);const t=p.w.document.getElementById('fit').textContent;
  ok(!/working out/.test(t)&&/Could not work out/.test(t),'no curve answered: "'+t.slice(0,110)+'"');
  p.w.fetch=real;const c0=p.curves.length;p.w.page('cost');p.w.page('del');await wait(800);ok(p.curves.length>c0,'...another tab and back to Deliveries tries again, as the message says ('+(p.curves.length-c0)+' requests; Codex)');
  p.w.renderDeliveries();await wait(800);ok(/capacity|fits/.test(p.w.document.getElementById('fit').textContent)&&!/Could not/.test(p.w.document.getElementById('fit').textContent),'...and the next showing works it out')}
 /* above the list, its room kept (two lines a tank with deliveries; none without): the list never jumps (v1.3.261) */
 {const p=open('#deliveries');await wait(800);const d=p.w.document,f=d.getElementById('fit');
  ok(!!(f.compareDocumentPosition(d.getElementById('fills'))&p.w.Node.DOCUMENT_POSITION_FOLLOWING),'the capacity line sits above the list');
  ok(f.style.getPropertyValue('--fn')==='1'&&f.style.marginBottom==='8px','one tank with deliveries: room for one answer ('+f.style.getPropertyValue('--fn')+')');
  p.w.deliveries=()=>[];p.w.renderDeliveries();await wait(300);
  ok(f.style.getPropertyValue('--fn')==='0'&&f.style.marginBottom==='0px'&&f.textContent==='','no deliveries: no gap ('+f.style.getPropertyValue('--fn')+', '+f.style.marginBottom+')')}
 /* linked tanks (the same tank twice): one answer from both tanks' deliveries, on either tank's page and with all tanks
    together; a delivery that started at the outlet is left out while another can be used (two Titans, 30 Dec 2026:
    1,296 L from one, 1,372 L from the one filled from the outlet) */
 {const A='aa:bb:cc:00:00:0a',B='aa:bb:cc:00:00:0b',C='aa:bb:cc:00:00:0c',F=NOW-20*DAY-1800,h=1300,cvOf=v=>({step:10,h,l:Array.from({length:131},(_,i)=>v*(1-i/130))});
  const mk=(from,to)=>{const r=[];for(let t=NOW-40*DAY;t<NOW;t+=H)r.push([t,t<F?from:to]);const b=Buffer.alloc(r.length*6);r.forEach(([t,mm],i)=>{b.writeUInt32LE(t,i*6);b.writeUInt16LE(mm,i*6+4)});return b.buffer.slice(b.byteOffset,b.byteOffset+b.length)};
  /* 500 L each: A up 500 mm (1,300 L fits), B up 475 mm from 3 mm above the outlet (1,368 L), C up 510 mm (1,275 L) */
  const HS={[A]:mk(1100,600),[B]:mk(1297,822),[C]:mk(1100,590)},rec=()=>[{t:F,litres:500,total:null,ppl:null,supplier:'',note:''}];
  const run=async(macs,q,o={})=>{const urls=[],tanks=macs.map((m,i)=>({mac:m,name:'Tank '+(i+1),level:600,litres:700,percent:50,age:60,last_saved:i?undefined:o.saved,cfg:Object.assign({capacity_l:1323,tank_l:1323,reserve_l:200,height_cm:130,isolated:i?null:o.iso||null,mode:i&&!o.on?'off':null},o.alone?{}:{group:'g1'})}));
   const w=new JSDOM(html,{url:'http://pico/history?mac='+q+'#deliveries',runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){w.Date.now=()=>NOW*1000;
    w.fetch=async u=>{urls.push(u);const m=decodeURIComponent((u.match(/mac=([^&]+)/)||[])[1]||''),v=+(u.match(/tank_l=(\d+)/)||[])[1]||1323;if(o.fail&&u.startsWith('/api/hist')&&m===o.fail)return {ok:false,status:503,json:async()=>({}),arrayBuffer:async()=>new ArrayBuffer(0)};
     return {ok:true,status:200,json:async()=>u.startsWith('/api/state')?{tanks,found:[],primary:macs[0]}:u.startsWith('/api/curve')?cvOf(v):u.startsWith('/api/deliveries')?Object.fromEntries(macs.map(m=>[m,rec()])):{},arrayBuffer:async()=>HS[m]&&u.startsWith('/api/hist')?HS[m]:new ArrayBuffer(0)}}}}).window;
   await wait(1000);const f=w.document.getElementById('fit');return {w,urls,f,t:f.textContent,use:[...f.querySelectorAll('button')].map(b=>b.textContent)}};
  for(const[q,n]of[[A,'the first tank\'s page'],[B,'the page of the tank filled from the outlet'],['all','all tanks']]){const p=await run([A,B],q,{on:q==='all'});
   ok(p.use.length===1&&p.use[0]==='Use 1,300 L',n+': one answer, 1,300 L ('+p.use.join(', ')+')');
   ok(/would fit Tank 1's .* delivery better/.test(p.t)&&/Tank 2's .*left out/.test(p.t)&&/outlet/.test(p.t),'...and it says whose delivery is left out and why ("'+p.t.split('\n').slice(1).join(' / ')+'")');
   ok(p.f.style.getPropertyValue('--fn')==='2.1','...the room for it kept ('+p.f.style.getPropertyValue('--fn')+')')}
  {const p=await run([A,C],A);ok(p.use.length===1&&p.use[0]==='Use 1,287 L'&&/these 2 deliveries/.test(p.t)&&!/left out/.test(p.t),'two good deliveries: both count, 1,287 L ('+p.t.slice(0,120)+')')}
  {const p=await run([A,B],B,{alone:true});ok(p.use[0]==='Use 1,368 L'&&/outlet/.test(p.t),'not linked, its only delivery from the outlet: its own answer, with the warning ("'+p.t.split('\n').slice(1).join(' / ')+'")');
   ok(!p.urls.some(u=>u.startsWith('/api/hist')&&u.includes(encodeURIComponent(A))||u==='/api/hist?mac='+A),'...the other tank\'s readings are not asked for')}
  /* a delivery just made, its newest reading not in the linked tank's history yet: counted from any page (Codex) */
  {const old=HS[A];const cut=old.slice(0,Math.ceil((F-(NOW-40*DAY))/H)*6);HS[A]=cut;const p=await run([A,B],B,{saved:[F+1800,600]});HS[A]=old;
   ok(p.use[0]==='Use 1,300 L','the linked tank\'s delivery seen only by its newest saved reading: counted ('+p.use.join(', ')+')')}
  /* a closed valve (its readings held at their average): the same answer from every view (Codex: 1,305 L on one, 1,327 L on the others) */
  {const was=HS[A],n=was.byteLength/6,v=new DataView(was.slice(0)),k=Math.ceil((F-(NOW-40*DAY))/H);for(let i=k-3;i<k;i++)v.setUint16(i*6+4,1090,true);HS[A]=v.buffer;const got=[];
   for(const q of [A,C,'all'])got.push((await run([A,C],q,{on:q==='all',iso:NOW-39*DAY})).use.join());HS[A]=was;
   ok(got[0]&&got.every(x=>x===got[0]),'a tank with its valve closed: the same answer from its page, the other\'s and all tanks ('+got.join(' | ')+')')}
  {const p=await run([A,B],B,{fail:A});ok(p.use.length===0&&/could not read every linked/.test(p.t),'the linked tank\'s readings not to be had: said so, no half answer ("'+p.t.slice(0,90)+'")')}}
 console.log(fails?fails+' FAILED':'all passed');process.exit(fails?1:0)})();
