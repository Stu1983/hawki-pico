// node tests_ord_ahead_page.js firmware/ui.html  - the Weeks left tile draws the forecast's own use to the order date under it
// (v1.3.251), and clears it (text and hover) when there is no order date.
const {JSDOM}=require('jsdom');const fs=require('fs');const path=require('path');
const common=fs.readFileSync(path.join(path.dirname(process.argv[2]),'common.js.html'),'utf8');
const html=fs.readFileSync(process.argv[2],'utf8').replace('<script src="/common.js"></script>',()=>'<script>'+common+'</script>');
const cv={step:10,h:1300,l:Array.from({length:131},(_,i)=>+(1323*(1-i/130)).toFixed(1))};
const NOW=Date.UTC(2026,10,16,11)/1000,H=3600,M='aa:bb:cc:00:00:01';
function hist(fall){const n=30*24,b=Buffer.alloc(n*6);for(let i=0;i<n;i++){b.writeUInt32LE(NOW-(n-i)*H,i*6);b.writeUInt16LE(600+Math.floor(i*fall),i*6+4)}return b.buffer.slice(b.byteOffset,b.byteOffset+b.length)}
const state=(lvl,l)=>({tanks:[{mac:M,name:'Tank 1',level:lvl,litres:l,percent:48,age:60,battery:60,cfg:{capacity_l:1323,reserve_l:200,height_cm:130}}],found:[],primary:M,update:{version:'1.2.53'},ssid:'x',ip:'192.0.2.5'});
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};const wait=ms=>new Promise(r=>setTimeout(r,ms));
function page(st,HB){const errs=[];const dom=new JSDOM(html,{url:'http://pico/#dash',runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){
 w.Date.now=()=>NOW*1000;w.setInterval=()=>0;w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false};
 w.fetch=async u=>({ok:true,status:200,json:async()=>u.startsWith('/api/state')?st:u.startsWith('/api/curve')?cv:{},arrayBuffer:async()=>u.startsWith('/api/hist')?HB:new ArrayBuffer(0)});
 w.onerror=m=>errs.push(String(m))}});return {w:dom.window,d:dom.window.document,errs}}
(async()=>{
 {const p=page(state(672,640),hist(0.1));await wait(1500);const g=id=>p.d.getElementById(id);
  const t=g('d_w3').textContent,ti=g('d_w3').title;
  ok(/Order around/.test(g('d_w1').textContent)&&/^\d+(\.\d)? L\/day$/.test(t),'under "'+g('d_w2').textContent+'": "'+t+'" (no weather here: no colder/milder)');
  ok(/^The forecast uses about \d+(\.\d)? L a day from now to /.test(ti)&&ti.includes(t.split(' ')[0]),'the hover gives the same figure: "'+ti+'"');
  ok(!p.errs.length,'no page errors '+p.errs.join(' | '))}
 {const p=page(state(600,700),hist(0));await wait(1500);const g=id=>p.d.getElementById(id);
  ok(g('d_w3').textContent.trim()===''&&g('d_w3').title==='','no use, no order date: the line and its hover empty ("'+g('d_w2').textContent+'")')}
 /* an 'As last 4 wks' date 1 day from the order date says nothing: the use line instead; 4 days away: that date, as before */
 for(const[dd,want]of[[1,'use'],[4,'like']]){const p=page(state(672,640),hist(0.1));
  p.w.eval('{const a0=analyse;analyse=function(){const A=a0.apply(this,arguments);if(A&&A.fc&&A.fc.ord!=null)A.like={r:1.2,seen:1.2,need:1.2,ord:A.fc.ord-'+dd+'*86400,dry:null};return A}}');
  await wait(1500);const t=p.d.getElementById('d_w3').textContent;
  ok(want==='use'?/^\d+(\.\d)? L\/day$/.test(t):/^As last 4 wks: /.test(t),'like date '+dd+' day(s) earlier: "'+t+'"')}
 process.exit(fails?1:0)})();
