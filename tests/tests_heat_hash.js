// node tests/tests_heat_hash.js firmware/  - the Heating page opened at its House address (/heating#house, as a reload or a link
// leaves it) on a Pico with tado but no boiler sensor (Conor's): the House section must show once tado's hours are in. Until
// v1.3.249 every section was hidden while no tab had data, and when House appeared tabShow skipped showing it again because it
// was already the page asked for (Stu, 11 Dec: Conor's backup view, Heating, an empty House tab). Also /heating with nothing
// remembered, and #rooms on a Pico without rooms: House shown.
const {JSDOM}=require('jsdom');const fs=require('fs');const path=require('path');
const dir=process.argv[2]||'firmware/',common=fs.readFileSync(path.join(dir,'common.js.html'),'utf8');
const page=fs.readFileSync(path.join(dir,'hist.html'),'utf8').replace('<script src="/common.js"></script>',()=>'<script>'+common+'</script>');
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};
const wait=ms=>new Promise(r=>setTimeout(r,ms));
const NOW=Date.UTC(2026,11,11,12)/1000;
/* tado house hours, day blocks (dayblk.py, common.js tadoParse): 'HKT1', then <H day><3 bytes: hours present> and each hour's
   <BB> minutes asking the boiler, minutes any room calling */
function tadoHours(sz){const days=10,out=[Buffer.from('HKT1')];const d0=Math.floor(NOW/86400)-10957-days;
 for(let d=d0;d<d0+days;d++){const h=Buffer.alloc(5+24*sz);h.writeUInt16LE(d,0);h[2]=h[3]=h[4]=255;for(let k=0;k<24;k++)for(let j=0;j<sz;j++)h[5+k*sz+j]=k>=6&&k<9?40:0;out.push(h)}
 const b=Buffer.concat(out);return b.buffer.slice(b.byteOffset,b.byteOffset+b.length)}
async function open(hash,ls,pg){const w=new JSDOM(pg||page,{url:'http://pico/heating'+hash,runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){
  w.Date.now=()=>NOW*1000;w.setInterval=()=>0;for(const k in ls||{})w.localStorage.setItem(k,ls[k]);
  const state={tanks:[],found:[],primary:null,update:{version:'1.3.249'},tado:{on:true,days:10},ssid:'x',ip:'192.0.2.5'};
  w.fetch=async u=>{const p=String(u);
   if(p.startsWith('/api/state'))return{ok:true,status:200,json:async()=>state};
   if(p.startsWith('/api/tado?f=h'))return{ok:true,status:200,arrayBuffer:async()=>w.__TH};
   return{ok:true,status:200,json:async()=>({}),arrayBuffer:async()=>new ArrayBuffer(0)}};
  w.onerror=m=>console.log('ERR',m)}}).window;
 return w}
(async()=>{
 for(const [hash,ls,name] of [['#house',{},'opened at #house'],['',{},'opened at /heating, nothing remembered'],['#rooms',{},'opened at #rooms (no rooms here)'],['#house',{hawkiPageH:'boil'},'#house with Boiler remembered']]){
  let shown=false,txt='';
  for(const sz of [2]){const w=await open(hash,ls);w.__TH=tadoHours(sz);await wait(900);const d=w.document,heat=d.querySelector('.pg_heat');
   const on=heat&&!heat.hidden,t=(d.getElementById('tdC')||{}).textContent||'';if(on&&t.trim()){shown=true;txt=t;break}txt=(on?'shown but empty':'hidden')+' (sz '+sz+')'}
  ok(shown,name+': the House section shows ('+txt.slice(0,60)+')')}
 /* Codex (11 Dec): opened at #house, the Boiler tab comes first and is picked; tado's hours later: the pick stays (House used to take over) */
 {const day0=Math.floor(NOW/86400)-10957-3,bb=[Buffer.from('HKB1')];for(let d=day0;d<day0+3;d++){const h=Buffer.alloc(5+24*4);h.writeUInt16LE(d,0);h[2]=h[3]=h[4]=255;for(let k=0;k<24;k++){h[5+k*4]=20;h[6+k*4]=10;h[7+k*4]=1;h[8+k*4]=100}bb.push(h)}
  const BB=Buffer.concat(bb),boil=BB.buffer.slice(BB.byteOffset,BB.byteOffset+BB.length);let go;const late=new Promise(r=>go=r);
  const w=new JSDOM(page,{url:'http://pico/heating#house',runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){w.Date.now=()=>NOW*1000;w.setInterval=()=>0;
   const state={tanks:[],found:[],primary:null,update:{version:'1.3.249'},tado:{on:true},boiler:{on:true},ssid:'x',ip:'192.0.2.5'};
   w.fetch=async u=>{const p=String(u);if(p.startsWith('/api/state'))return{ok:true,status:200,json:async()=>state};
    if(p.startsWith('/api/boiler'))return{ok:true,status:200,arrayBuffer:async()=>p.includes('f=h')?new ArrayBuffer(0):boil};
    if(p.startsWith('/api/tado?f=h')){await late;return{ok:true,status:200,arrayBuffer:async()=>tadoHours(2)}}
    return{ok:true,status:200,json:async()=>({}),arrayBuffer:async()=>new ArrayBuffer(0)}}}}).window;
  await wait(700);const d=w.document,bt=d.querySelector('#pgs button[data-pg="boil"]');
  ok(bt&&!bt.hidden,'the Boiler tab is there first');bt.click();await wait(50);go();await wait(700);
  const pr=[...d.querySelectorAll('#pgs button')].find(b=>b.getAttribute('aria-pressed')==='true');
  ok(pr&&pr.dataset.pg==='boil'&&!d.querySelector('.pg_boil').hidden,'Boiler picked while tado was loading: still Boiler once tado\'s hours are in ('+(pr&&pr.dataset.pg)+')')}
 /* the backup view of an older Pico (pages before v1.3.249, which the view serves as they were): the share worker's TABFIX */
 const {TABFIX}=await import(path.resolve(__dirname,'../cloud/share-worker/src/share.js'));
 const fixed="&&(PG!==k||document.querySelector('.pg_'+k).hidden))page(k);";
 ok(page.includes(fixed),'the page has the fix (to take it out for an older page)');
 const old=page.replace(fixed,"&&PG!==k)page(k);"),withTF=s=>s.replace(/<head[^>]*>/i,m=>m+TABFIX);
 for(const [pg,name] of [[old,'an older page'],[withTF(old),'an older page with the worker\'s TABFIX'],[withTF(page),'a fixed page with TABFIX too']]){
  const w=await open('#house',{},pg);w.__TH=tadoHours(2);await wait(900);const d=w.document,heat=d.querySelector('.pg_heat'),on=!!heat&&!heat.hidden&&!!(d.getElementById('tdC')||{}).textContent.trim();
  const shownPgs=[...d.querySelectorAll('.pg')].filter(x=>!x.hidden).length;
  ok(pg===old?!on:on&&shownPgs===1,name+' at #house: House '+(on?'shown':'empty')+(pg===old?' (the bug, as it was)':'')+', sections shown '+shownPgs)}
 console.log(fails?fails+' FAILED':'all passed');process.exit(fails?1:0)})();
