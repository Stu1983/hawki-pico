// Ribs are typed by their top edge but saved as centres (ribs_cm).
// NODE_PATH=<dir>/node_modules node tests/tests_ribs_top.js firmware/ui.html
const {JSDOM}=require('jsdom');const fs=require('fs');const path=require('path');
const common=fs.readFileSync(path.join(path.dirname(process.argv[2]),'common.js.html'),'utf8');
const html=fs.readFileSync(process.argv[2],'utf8').replace('<script src="/common.js"></script>',()=>'<script>'+common+'</script>');
const state={tanks:[{mac:'aa:bb:cc:00:00:01',name:'Back tank',level:701,litres:617.2,percent:46.7,battery:62,rssi:-70,age:3,
  cfg:{shape:'cuboid',height_cm:123,length_cm:173,width_cm:69,tank_l:1306,windows:2,window_model:'measured',outlet_cm:9.5,
  win_bottom_cm:45,win_top_cm:79,win_outer_w_cm:39,win_inner_w_cm:17,win_inner_h_cm:14,ribs_cm:[31.5,62.5,93.5],rib_h_cm:12.5,rib_depth_cm:1.5}}],found:[],ssid:'x',ip:'1.2.3.4',ap:null};
let posted=null,fail=0;
const dom=new JSDOM(html,{runScripts:'dangerously',pretendToBeVisual:true,beforeParse(w){
  w.fetch=async(u,o)=>{if(o&&o.body&&/tank/.test(u))posted=JSON.parse(o.body);return {ok:true,json:async()=>state}};
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false};
  w.alert=m=>{console.log('ALERT',m);fail++};w.onerror=m=>{console.log('ERR',m);fail++}}});
const eq=(a,b,what)=>{const ok=JSON.stringify(a)===JSON.stringify(b);console.log(ok?'ok  ':'FAIL',what,JSON.stringify(a));if(!ok)fail++};
setTimeout(async()=>{const w=dom.window,d=w.document,ins=()=>[...d.querySelectorAll('#ribbox input')];
  w.edit('aa:bb:cc:00:00:01');
  eq(ins().map(i=>i.value),['37.75','68.75','99.75'],'stored centres shown as tops');
  eq(ins().every(i=>i.checkValidity()),true,'tops pass the form validation');
  eq(w.ribVals(),[31.5,62.5,93.5],'tops read back as the same centres');
  eq(d.querySelector('#viz').textContent.includes('37.8'),true,'drawing labels the top edge');
  d.getElementById('m_nr').value='4';w.ribInputs();ins()[3].value='110';
  eq(w.ribVals(),[31.5,62.5,93.5,103.75],'adding a rib keeps the typed tops');
  d.getElementById('m_rh').value='10';eq(w.ribVals(),[32.75,63.75,94.75,105],'band change keeps tops, moves centres');
  d.getElementById('m_rh').value='';eq(w.ribVals()[0],31.75,'blank band uses 12 cm');
  d.getElementById('m_rh').value='12.5';d.getElementById('m_nr').value='3';w.ribInputs();
  ins()[0].value='4';const f0=fail;posted=null;await w.saveTank({preventDefault(){}});await new Promise(r=>setTimeout(r,50));
  eq(fail===f0+1&&posted===null,true,'top below the band height is refused');fail=f0;ins()[0].value='37.75';
  await w.saveTank({preventDefault(){}});await new Promise(r=>setTimeout(r,50));
  eq(posted&&posted.ribs_cm,[31.5,62.5,93.5],'saved as centres');
  /* the windows' flat middle: shown, drawn straight-sided (a trapezoid, no curve) and saved */
  const P=()=>[...d.querySelectorAll('#viz path')].map(p=>p.getAttribute('d')).find(x=>/Z$/.test(x)&&(x.match(/L/g)||[]).length===7);
  const xs=()=>P().match(/-?[\d.]+/g).map(Number);
  eq(!!P()&&!/Q/.test(d.querySelector('#viz').innerHTML),true,'front view: straight slopes, no curve');
  eq(Math.abs(xs()[2]-xs()[4])<1e-6,true,'no flat middle given: the slopes meet in the middle');
  d.getElementById('m_fl').value='34.5';w.draw();
  {const x=xs();eq(+((x[4]-x[2])/(x[6]-x[0])).toFixed(3),0.5,'34.5 of 69 cm: flat for half the width')}
  posted=null;await w.saveTank({preventDefault(){}});await new Promise(r=>setTimeout(r,50));
  eq(posted&&posted.win_flat_cm,34.5,'flat middle saved');
  w.fill(Object.assign({},state.tanks[0].cfg,{win_flat_cm:20}));eq(d.getElementById('m_fl').value,'20','and shown again');
  /* the Windows tab: a height is typed, the top edge is saved; its own lettered drawing, the same letters on the boxes */
  const v=(k,x)=>{const e=d.getElementById(k);if(x!==undefined)e.value=x;return e.value};
  w.fill(Object.assign({name:'Back tank'},state.tanks[0].cfg));eq([v('m_wb'),v('m_wh')],['45','34'],'45 to 79 shows as a height of 34');
  w.ftab('det');eq(d.querySelectorAll('#viz [data-m]').length,0,'other tabs: the whole tank');
  w.ftab('win');const G=l=>d.querySelector('#viz [data-m="'+l+'"]');
  eq([...d.querySelectorAll('.mrow b')].map(b=>b.textContent),[...d.querySelectorAll('#viz [data-m]')].map(g=>g.dataset.m),'every box has its letter in the drawing');
  const len=l=>{const n=G(l).querySelector('.ms').getAttribute('d').match(/-?[\d.]+/g).map(Number);return Math.abs(n[2]-n[0])+Math.abs(n[3]-n[1])};
  v('m_fl','34.5');w.draw();const k=len('B')/34;
  eq([['A',45],['C',39],['D',17],['E',14],['F',34.5]].filter(([l,x])=>Math.abs(len(l)/k-x)>0.2),[],'all to one scale');
  v('m_wb','47');w.draw();posted=null;await w.saveTank({preventDefault(){}});await new Promise(r=>setTimeout(r,50));
  eq(posted&&[posted.win_bottom_cm,posted.win_top_cm,'win_h' in posted],[47,81,false],'bottom moved: the height stays, the top follows');
  v('m_wb','5');w.draw();eq([...d.querySelectorAll('#viz .mb')].every(c=>+c.getAttribute('cy')<=212&&+c.getAttribute('cy')>=8.5),true,'a window near the ground: every letter stays in the drawing');v('m_wb','47');w.draw();
  d.getElementById('m_hi').dispatchEvent(new w.FocusEvent('focusin',{bubbles:true}));
  eq([...d.querySelectorAll('#viz [data-m]')].filter(g=>!g.classList.contains('off')).map(g=>g.dataset.m),['E'],'tapping a box picks out its measurement');
  d.getElementById('m_hi').dispatchEvent(new w.FocusEvent('focusout',{bubbles:true}));
  for(const x of ['m_wb','m_wh','m_wo','m_wi','m_hi','m_fl'])v(x,'');w.draw();
  eq(/NaN|undefined|Infinity/.test(d.getElementById('viz').innerHTML),false,'nothing filled in: still draws');
  eq(d.querySelectorAll('#viz .ms.g').length,6,'and every measurement is a guess (dashed)');
  {const f=fail;posted=null;await w.saveTank({preventDefault(){}});eq(fail===f+1&&posted===null,true,'and it is refused');fail=f}
  console.log(fail?fail+' FAILED':'all passed');process.exit(fail?1:0)},300);
