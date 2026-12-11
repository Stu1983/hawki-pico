// node tests/tests_start_level.js firmware/  - the forecast's start level is the Pico's (Home Assistant's order date steps on
// from core._level_now): common.js startLevel is that rule line for line, and the dashboard and the Oil page start from it.
// Until v1.3.259 all tanks started from the middle of the summed levels (and a standby tank from its held average) while the
// Pico sums each tank's own middle of 3 (Codex: 915.9 vs 905.8 L with opposite jitter).
const {JSDOM}=require('jsdom');const fs=require('fs');const path=require('path');const {execFileSync}=require('child_process');
const dir=process.argv[2]||'firmware/',common=fs.readFileSync(path.join(dir,'common.js.html'),'utf8');
const pg=n=>fs.readFileSync(path.join(dir,n),'utf8').replace('<script src="/common.js"></script>',()=>'<script>'+common+'</script>');
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};const wait=ms=>new Promise(r=>setTimeout(r,ms));
const vm=require('vm'),ctx={};vm.createContext(ctx);vm.runInContext(common+';this.startLevel=startLevel',ctx);
/* the Pico's rule, run in python on each case (the real core.py) */
const PY=`
import ast,sys,json
src=open(sys.argv[1]).read();tree=ast.parse(src);
exec(compile(ast.Module([n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_level_now' or isinstance(n,ast.Assign) and any(getattr(t,'id','')=='REFILL_L' for t in n.targets)],[]),'core','exec'),g:={})
out=[]
for case in json.loads(sys.stdin.read()):
    g['hist_tail']=lambda m,n,c=case:[tuple(x) for x in c[-n:]];g['reading']=lambda t,v:(v,None)
    out.append(g['_level_now']('m',{})[0])
print(json.dumps(out))`;
const pico=cases=>JSON.parse(execFileSync('python3',['-c',PY,path.join(dir,'core.py')],{input:JSON.stringify(cases)}).toString());
/* 1: random tails: jitter of a 5 mm step, falls, deliveries big and small (a jerry can under 30 L), 1-6 readings */
let seed=7;const rnd=()=>(seed=(seed*16807)%2147483647)/2147483647;
const cases=[];for(let n=0;n<400;n++){const k=1+Math.floor(rnd()*6),c=[];let L=200+rnd()*800;
 for(let i=0;i<k;i++){const r=rnd();L+=r<0.1?40+rnd()*500:r<0.2?16+rnd()*13:r<0.3?-(1+rnd()*8):(rnd()<0.5?5.2:-5.2);c.push([1797000000+i*3600,Math.round(L*10)/10])}cases.push(c)}
const want=pico(cases),got=cases.map(c=>ctx.startLevel(c));
const bad=cases.map((c,i)=>Math.abs(got[i]-want[i])<1e-9?null:JSON.stringify(c)+' js '+got[i]+' pico '+want[i]).filter(Boolean);
ok(bad.length===0,'startLevel = core._level_now on 400 random reading tails ('+(bad.length?bad[0]:'all the same')+')');
ok(ctx.startLevel([])===null,'no readings: none');
/* 2: the dashboard, all tanks: Codex's case - each tank jitters the other way */
const cv={step:10,h:1300,l:Array.from({length:131},(_,i)=>+(1323*(1-i/130)).toFixed(1))},mmOf=L=>Math.round(1300*(1-L/1323));
const DAY=86400,NOW=Date.UTC(2026,11,11,21,0)/1000,A1='aa:bb:cc:00:00:01',A2='aa:bb:cc:00:00:02';
function hist(L0,jit){const r=[];for(let t=NOW-30*DAY,i=0;t<NOW-600;t+=3600,i++)r.push([t,mmOf(L0-6*(t-(NOW-30*DAY))/DAY)+(t>NOW-4*3600?jit[Math.floor((t-(NOW-4*3600))/3600)]:0)]);return r}
const H1=hist(700,[0,5,0,5]),H2=hist(600,[5,0,5,0]);
const buf=r=>{const b=Buffer.alloc(r.length*6);r.forEach(([t,mm],i)=>{b.writeUInt32LE(t,i*6);b.writeUInt16LE(mm,i*6+4)});return b.buffer.slice(b.byteOffset,b.byteOffset+b.length)};
const toLit=mm=>{const x=mm/cv.step,i=Math.min(cv.l.length-2,Math.max(0,Math.floor(x)));return cv.l[i]+(cv.l[i+1]-cv.l[i])*(x-i)};
async function post(tanks,primary,hists){let body=null;
 const w=new JSDOM(pg('ui.html'),{url:'http://pico/#dash',runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){
  w.Date.now=()=>NOW*1000;w.setInterval=()=>0;w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false};
  w.fetch=async(u,o)=>{if(u==='/api/forecast'&&o&&o.method==='POST'){body=JSON.parse(o.body);return {ok:true,status:200,text:async()=>'',json:async()=>({})}}
   const st={tanks,found:[],primary,update:{version:'1.3.259'},ssid:'x',ip:'192.0.2.5'},m=(u.match(/mac=([^&]+)/)||[])[1];
   return {ok:true,status:200,json:async()=>u.startsWith('/api/state')?st:u.startsWith('/api/curve')?cv:{},arrayBuffer:async()=>u.startsWith('/api/hist')&&hists[decodeURIComponent(m)]?buf(hists[decodeURIComponent(m)]):new ArrayBuffer(0)}};
  w.onerror=m=>{fails++;console.log('ERR',m)}}}).window;
 for(let i=0;i<40&&!body;i++)await wait(250);w.close();return body}
const tk=(mac,h,extra)=>Object.assign({mac,name:mac.slice(-2),level:h[h.length-1][1],litres:300,percent:25,age:30,battery:60,last_saved:h[h.length-1],cfg:Object.assign({capacity_l:1323,reserve_l:150,height_cm:130},extra||{})});
(async()=>{
 const p=pico([H1.map(([t,mm])=>[t,toLit(mm)]),H2.map(([t,mm])=>[t,toLit(mm)])]);
 const b=await post([tk(A1,H1),tk(A2,H2)],'all',{[A1]:H1,[A2]:H2});
 ok(b&&Math.abs(b.cur-(p[0]+p[1]))<0.05,'all tanks, opposite jitter: the dashboard starts from '+(b&&b.cur)+' L = the Pico\'s '+(p[0]+p[1]).toFixed(2)+' L (each tank\'s middle of 3, summed)');
 ok(b&&b.t0===Math.max(H1[H1.length-1][0],H2[H2.length-1][0]),'...at the newest reading of the two, as the Pico');
 /* 3: one standby tank (valve shut): held at its average for the chart, but the start level is the Pico's */
 const H3=hist(500,[0,5,0,5]),p3=pico([H3.map(([t,mm])=>[t,toLit(mm)])])[0];
 const b3=await post([tk(A1,H3,{mode:'standby',isolated:true})],A1,{[A1]:H3});
 ok(b3==null||Math.abs(b3.cur-p3)<0.05,'one standby tank: if a forecast is sent, it starts from the Pico\'s level ('+(b3&&b3.cur)+' / '+p3.toFixed(2)+')');
 /* 4: one tank in use: unchanged in the ordinary case */
 const b4=await post([tk(A1,H1)],A1,{[A1]:H1}),p4=pico([H1.map(([t,mm])=>[t,toLit(mm)])])[0];
 ok(b4&&Math.abs(b4.cur-p4)<0.05,'one tank: the Pico\'s level ('+(b4&&b4.cur)+' / '+p4.toFixed(2)+')');
 /* 5: all tanks, one just added with no reading yet: its oil is unknown, so no all-tanks forecast (the Pico gives Home
    Assistant none then: Codex - a date from the others' oil alone was weeks early or late) */
 {let body=null;const tA=tk(A1,H1),tB=Object.assign(tk(A2,H2),{name:'Back tank',level:null,last_saved:null,age:null});
  const w=new JSDOM(pg('ui.html'),{url:'http://pico/#dash',runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){
   w.Date.now=()=>NOW*1000;w.setInterval=()=>0;w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false};
   w.fetch=async(u,o)=>{if(u==='/api/forecast'&&o&&o.method==='POST'){body=JSON.parse(o.body);return {ok:true,status:200,text:async()=>'',json:async()=>({})}}
    const st={tanks:[tA,tB],found:[],primary:'all',update:{version:'1.3.259'},ssid:'x',ip:'192.0.2.5'};
    return {ok:true,status:200,json:async()=>u.startsWith('/api/state')?st:u.startsWith('/api/curve')?cv:{},arrayBuffer:async()=>u.startsWith('/api/hist?mac='+A1)?buf(H1):new ArrayBuffer(0)}};
   w.onerror=m=>{fails++;console.log('ERR',m)}}}).window;
  await wait(4000);const d=w.document,tx=id=>d.getElementById(id).textContent;
  ok(body===null&&tx('d_w')==='–'&&tx('d_w1')==='No forecast yet:'&&tx('d_w2')==='no reading from Back tank','all tanks, one with no reading yet: no forecast sent, and the tile says why ('+[tx('d_w'),tx('d_w1'),tx('d_w2')].join(' | ')+')');w.close()}
 /* ...and the Oil page (all tanks) shows no forecast then either */
 {const tA=tk(A1,H1),tB=Object.assign(tk(A2,H2),{name:'Back tank',level:null,last_saved:null,age:null});
  const w=new JSDOM(pg('hist.html'),{url:'http://pico/history?mac=all',runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){
   w.Date.now=()=>NOW*1000;w.setInterval=()=>0;w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false};
   w.fetch=async(u,o)=>{if(o&&o.method==='POST')return {ok:true,status:200,text:async()=>'',json:async()=>({})};
    const st={tanks:[tA,tB],found:[],primary:'all',update:{version:'1.3.259'},ssid:'x',ip:'192.0.2.5',price:{now:[0,0,60]}};  /* (a quote: the running costs are worked out) */
    return {ok:true,status:200,json:async()=>u.startsWith('/api/state')?st:u.startsWith('/api/curve')?cv:u.startsWith('/api/deliveries')?{}:{},arrayBuffer:async()=>u.startsWith('/api/hist?mac='+A1)?buf(H1):new ArrayBuffer(0)}};
   w.onerror=m=>{fails++;console.log('ERR',m)}}}).window;
  await wait(5000);const a=w.eval('typeof A!=="undefined"&&A');
  ok(a&&a.n>0&&a.fc==null,'the Oil page, all tanks, one with no reading: the readings shown, no forecast ('+(a&&a.n)+' readings, fc '+(a&&a.fc)+')');
  const d=w.document,c4=d.getElementById('c_run4').textContent,lv=d.querySelectorAll('#c1 path').length,mb=w.eval('typeof A!=="undefined"&&A&&A.fmonths?Object.values(A.fmonths).filter(v=>v>0).length:0');
  ok(c4==='next 30 days: no forecast yet'&&lv>0&&!/Could not load/.test(d.getElementById('sub').textContent),'...the costs worked out without one, and the charts drawn (Codex: the 30-day cost threw on A.fc.path and stopped them): "'+c4+'", '+lv+' level-chart paths');
  const fb=d.querySelectorAll('#c2 rect[stroke-dasharray]').length;ok(mb>0&&fb===0,'...and no forecast bars (dashed) in the month chart ('+mb+' forecast months kept, '+fb+' drawn)');w.close()}
 console.log(fails?fails+' FAILED':'all passed');process.exit(fails?1:0)})();
