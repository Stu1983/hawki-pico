// node tests/tests_live_add.js firmware/  - the dashboard's forecast starts from the same readings as the Pico's order date
// (core.level_now: the middle of the last 3 SAVED readings, at the newest one's time). Until v1.3.258 the page added the level
// heard now, timed now, as one more reading: the newest one again (or one never saved, the first after a restart), so the
// middle of 3 was the newest on its own. 11 Dec: saved 320.7, 320.7, 315.5 -> the Pico 320.7, the dashboard 315.5, and Home
// Assistant's order date 13 hours from the dashboard's. Now each page adds only the Pico's newest SAVED reading
// (state's last_saved), when the history it holds doesn't have it yet. A Pico from before then (no last_saved): as it was.
const {JSDOM}=require('jsdom');const fs=require('fs');const path=require('path');const {execFileSync}=require('child_process');
const dir=process.argv[2]||'firmware/',common=fs.readFileSync(path.join(dir,'common.js.html'),'utf8');
const pg=n=>fs.readFileSync(path.join(dir,n),'utf8').replace('<script src="/common.js"></script>',()=>'<script>'+common+'</script>');
const cv={step:10,h:1300,l:Array.from({length:131},(_,i)=>+(1323*(1-i/130)).toFixed(1))};
const DAY=86400,H=3600,mmOf=L=>Math.round(1300*(1-L/1323)),A1='aa:bb:cc:00:00:01';
const NOW=Date.UTC(2026,11,11,20,41)/1000;
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};const wait=ms=>new Promise(r=>setTimeout(r,ms));
/* 40 days, hourly, 9 L a day; the last 4 jitter by one 5 mm step as on 11 Dec (320.7 / 315.5 L) */
function readings(){const r=[];for(let t=NOW-40*DAY;t<NOW-5*H;t+=H)r.push([t,mmOf(700-9*(t-(NOW-40*DAY))/DAY)]);
 const j=[880,875,875,880];j.forEach((mm,i)=>r.push([NOW-(5-i)*H+60,mm]));return r}
const buf=r=>{const b=Buffer.alloc(r.length*6);r.forEach(([t,mm],i)=>{b.writeUInt32LE(t,i*6);b.writeUInt16LE(mm,i*6+4)});return b.buffer.slice(b.byteOffset,b.byteOffset+b.length)};
/* the Pico's own start level for these saved readings: core._level_now run on them (python, the real code) */
function picoLevel(saved){const py=`
import ast,sys,json
src=open(sys.argv[1]).read();tree=ast.parse(src);ns={}
exec(compile(ast.Module([n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_level_now' or isinstance(n,ast.Assign) and any(getattr(t,'id','')=='REFILL_L' for t in n.targets)],[]),'core','exec'),ns)
r=json.loads(sys.argv[2]);ns['hist_tail']=lambda m,n:[tuple(x) for x in r[-n:]]
L=json.loads(sys.argv[3]);ns['reading']=lambda t,mm:(L[str(mm)],None)
print(json.dumps(ns['_level_now']('m',{})))`;
 const lmap={};for(const mm of new Set(saved.map(x=>x[1])))lmap[mm]=toLit(mm);
 return JSON.parse(execFileSync('python3',['-c',py,path.join(dir,'core.py'),JSON.stringify(saved.slice(-4)),JSON.stringify(lmap)]).toString())}
let toLit=null,errs=0;
async function run({histHas,live,lastSaved,goodAt}){
 let body=null;
 const w=new JSDOM(pg('ui.html'),{url:'http://pico/#dash',runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){
  w.Date.now=()=>NOW*1000;w.setInterval=()=>0;w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false};
  const tk={mac:A1,name:'Tank 1',level:live,litres:300,percent:25,age:30,good_at:goodAt,battery:60,cfg:{capacity_l:1323,reserve_l:150,height_cm:130}};
  if(lastSaved!==undefined)tk.last_saved=lastSaved;
  w.fetch=async(u,o)=>{if(u==='/api/forecast'&&o&&o.method==='POST'){body=JSON.parse(o.body);return {ok:true,status:200,text:async()=>'',json:async()=>({})}}
   const st={tanks:[tk],found:[],primary:A1,update:{version:'1.3.258'},ssid:'x',ip:'192.0.2.5'};
   return {ok:true,status:200,json:async()=>u.startsWith('/api/state')?st:u.startsWith('/api/curve')?cv:{},arrayBuffer:async()=>u.startsWith('/api/hist?mac='+A1)?buf(histHas):new ArrayBuffer(0)}};
  w.onerror=m=>{errs++;console.log('ERR',m)};w.addEventListener('unhandledrejection',e=>{errs++;console.log('ERR (promise)',e.reason&&e.reason.message)})}}).window;
 w.eval('{const f=liveAdd;liveAdd=function(){const r=f.apply(this,arguments);(window.__la=window.__la||[]).push(r);return r}}');  /* (each reading the page considered adding, and what it added) */
 for(let i=0;i<40&&!body;i++)await wait(250);
 const la=w.__la||[];
 if(!toLit)toLit=mm=>w.eval('toL')(mm,cv);
 w.close();return {body,la}}
(async()=>{
 const R=readings(),last=R[R.length-1];
 /* 1: the history holds every saved reading; the advert repeats the newest (its level, heard now) */
 let b,r=await run({histHas:R,live:last[1],lastSaved:[last[0],last[1]],goodAt:NOW-600});b=r.body;
 let p=picoLevel(R);
 ok(b&&Math.abs(b.cur-p[0])<0.01,'the advert repeating the newest reading: start level '+(b&&b.cur)+' L = the Pico\'s '+p[0]+' L (the middle of 875, 875, 880 mm: not the newest alone)');
 ok(b&&b.t0===p[1],'...and from the newest saved reading\'s time ('+(b&&b.t0)+' = '+p[1]+'), so Home Assistant\'s date is the dashboard\'s');
 /* 2: a reading saved after the page loaded its history (one tank's is kept 10 minutes): added, at its saved time */
 const R2=R.concat([[NOW-300,875]]);
 r=await run({histHas:R,live:875,lastSaved:[NOW-300,875],goodAt:NOW-300});b=r.body;p=picoLevel(R2);
 ok(b&&Math.abs(b.cur-p[0])<0.01&&b.t0===p[1],'a reading saved since the history was loaded: added (start '+(b&&b.cur)+' L at '+(b&&b.t0)+'; the Pico '+p[0]+' L at '+p[1]+')');
 /* 3: just after a restart: the first advert's reading is not saved (its age is unknown), whatever its level */
 r=await run({histHas:R,live:870,lastSaved:[last[0],last[1]],goodAt:NOW-60});b=r.body;p=picoLevel(R);
 ok(b&&Math.abs(b.cur-p[0])<0.01&&b.t0===p[1],'the first reading heard after a restart (not saved): not counted, as on the Pico ('+(b&&b.cur)+' L)');
 /* 4: a Pico from before v1.3.258 (no last_saved, e.g. an older backup): the level heard now, as before */
 r=await run({histHas:R,live:870,lastSaved:undefined,goodAt:NOW-60});b=r.body;
 ok(b&&b.t0===NOW-30,'a Pico without last_saved: the live level, timed now, as before ('+(b&&b.t0)+')');
 /* 5: nothing saved yet at all (a new tank): no reading added, no error */
 r=await run({histHas:[],live:870,lastSaved:null,goodAt:NOW-60});b=r.body;
 ok(b===null&&r.la.length>0&&r.la.every(x=>x===null),'a tank with nothing saved yet: the page got as far as adding a reading ('+r.la.length+' looks), added none, sent no forecast');
/* 6: the chart follows a newly saved reading too (Codex): the history kept, the advert's level the same, only last_saved
    moves on -> the level chart redrawn with the tiles' analysis, not left on the old one */
 for(const all of [false,true]){const A2='aa:bb:cc:00:00:02',tk={mac:A1,name:'Tank 1',level:880,litres:300,percent:25,age:30,good_at:NOW-600,battery:60,cfg:{capacity_l:1323,reserve_l:150,height_cm:130},last_saved:[R[R.length-1][0],880]};
  const w=new JSDOM(pg('ui.html'),{url:'http://pico/#dash',runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){
   w.Date.now=()=>NOW*1000;w.setInterval=()=>0;w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false};
   w.fetch=async(u,o)=>{if(o&&o.method==='POST')return {ok:true,status:200,text:async()=>'',json:async()=>({})};const t2=Object.assign({},tk,{mac:A2,name:'Tank 2',last_saved:[R[R.length-1][0],880]}),st={tanks:all?[tk,t2]:[tk],found:[],primary:all?'all':A1,update:{version:'1.3.258'},ssid:'x',ip:'192.0.2.5'};
    return {ok:true,status:200,json:async()=>u.startsWith('/api/state')?st:u.startsWith('/api/curve')?cv:{},arrayBuffer:async()=>/^\/api\/hist\?mac=/.test(u)?buf(R):new ArrayBuffer(0)}};
   w.onerror=m=>{errs++;console.log('ERR',m)}}}).window;
  w.eval('{const f=drawLvl;drawLvl=function(o){window.__lv=o&&o.A&&o.A.cur;return f.apply(this,arguments)}}');
  await wait(3000);const c0=w.__lv;
  tk.last_saved=[NOW-300,880];await w.load();await wait(2500);const c1=w.__lv;
  ok(c0!=null&&c1!=null&&Math.abs(c0-c1)>1,(all?'all tanks':'one tank')+': a reading saved later at the same level: the level chart redrawn from it ('+c0+' -> '+c1+' L)');w.close()}
 ok(errs===0,'no page errors in any case ('+errs+')');
 console.log(fails?fails+' FAILED':'all passed');process.exit(fails?1:0)})();
