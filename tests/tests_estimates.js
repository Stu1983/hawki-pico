// node tests/tests_estimates.js - daily oil from three sources (firmware/common.js.html: useRate, threeHat, blendUse)
const fs=require('fs'),vm=require('vm'),path=require('path');
const ctx={};vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname,'..','firmware','common.js.html'),'utf8')+';this.useRate=useRate;this.threeHat=threeHat;this.blendUse=blendUse;this.blendWeights=blendWeights;',ctx);
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};
let seed=7;const rnd=()=>{seed=(seed*1103515245+12345)%2147483648;return seed/2147483648};
const gauss=()=>{let u=0;for(let i=0;i<12;i++)u+=rnd();return u-6};
const DAY=86400,days=[];for(let i=0;i<120;i++)days.push(1700000000+i*DAY);
const truth={},tank={},fire={},ask={},RB=3.9,RT=0.55;
for(const t of days){const u=Math.max(0.5,8+4*Math.sin(t/DAY/9)+1.5*gauss());truth[t]=u;
 tank[t]=u+3.0*gauss();               /* the tank: a few mm of wobble, about 3 L a day */
 fire[t]=Math.max(0,(u+1.0*gauss())/RB); /* firing hours: close to the oil, about 1 L */
 ask[t]=Math.max(0,(u+2.0*gauss())/RT)}  /* tado hours asked: looser, about 2 L */
const rb=ctx.useRate(tank,fire,days),rt=ctx.useRate(tank,ask,days);
ok(rb&&Math.abs(rb.r-RB)/RB<0.05,'litres per firing hour fitted to the tank: '+(rb&&rb.r.toFixed(2))+' (true '+RB+')');
ok(rt&&Math.abs(rt.r-RT)/RT<0.05,'litres per hour tado asked: '+(rt&&rt.r.toFixed(3))+' (true '+RT+')');
const est={tank,boiler:{},tado:{}};for(const t of days){est.boiler[t]=fire[t]*rb.r;est.tado[t]=ask[t]*rt.r}
const v=ctx.threeHat(est,days);
ok(v&&Math.abs(Math.sqrt(v.tank)-3)<0.6&&Math.abs(Math.sqrt(v.boiler)-1)<0.4&&Math.abs(Math.sqrt(v.tado)-2)<0.5,
 'each source\'s own noise found from the pairs: tank '+Math.sqrt(v.tank).toFixed(2)+', burner '+Math.sqrt(v.boiler).toFixed(2)+', tado '+Math.sqrt(v.tado).toFixed(2)+' L (true 3, 1, 2)');
const b=ctx.blendUse(est,v,days),rms=m=>Math.sqrt(days.reduce((s,t)=>s+(m[t]-truth[t])**2,0)/days.length);
ok(rms(b)<rms(est.boiler)&&rms(b)<rms(est.tank)/2,'the blend is closer to the truth than any one: '+rms(b).toFixed(2)+' L against tank '+rms(tank).toFixed(2)+', burner '+rms(est.boiler).toFixed(2)+', tado '+rms(est.tado).toFixed(2));
const sum=m=>days.reduce((s,t)=>s+m[t],0);
ok(Math.abs(sum(b)-sum(tank))/sum(tank)<0.03,'the long run still the tank\'s: '+sum(b).toFixed(0)+' L against '+sum(tank).toFixed(0));
const w=ctx.blendWeights(v,['tank','boiler','tado']);
ok(w&&Math.abs(w.tank+w.boiler+w.tado-1)<1e-9&&w.boiler>w.tado&&w.tado>w.tank,'weights: burner '+Math.round(w.boiler*100)+'%, tado '+Math.round(w.tado*100)+'%, tank '+Math.round(w.tank*100)+'%');
// fewer sources, gaps
ok(ctx.threeHat({tank,boiler:est.boiler},days)===null&&ctx.threeHat({tank,boiler:est.boiler,tado:null},days)===null,'two sources: no noise split (needs three)');
const gap={...est.tado};for(const t of days.slice(0,115))delete gap[t];
ok(ctx.threeHat({tank,boiler:est.boiler,tado:gap},days)===null,'under 10 days with all three: none');
const b2=ctx.blendUse({tank,boiler:est.boiler,tado:gap},v,days),d0=days[0];
{const w=ctx.blendWeights(v,['tank','boiler']);ok(Math.abs(b2[d0]-(w.tank*tank[d0]+w.boiler*est.boiler[d0]))<1e-9&&Math.abs(w.tank+w.boiler-1)<1e-9,'a day without tado: blended from the two it has (tank '+Math.round(w.tank*100)+'%, burner '+Math.round(w.boiler*100)+'%)')}
ok(Object.keys(ctx.blendUse({tank},null,days)).length===days.length&&ctx.blendUse({tank},null,days)[d0]===tank[d0],'no noise known: the tank as it is');
ok(ctx.useRate(tank,{},days)===null&&ctx.useRate(tank,Object.fromEntries(days.slice(0,5).map(t=>[t,3])),days)===null,'too few days or hours: no rate');
// the errors not independent (two sources wrong together): no split (the tank alone), never most weight to the worst
{const ds=days.slice(0,10),z=t=>(ds.indexOf(t)%2?1:-1),src={tank:{},boiler:{},tado:{}};for(const t of ds){src.tank[t]=10+z(t);src.boiler[t]=10+2*z(t);src.tado[t]=10+3*z(t)}
 ok(ctx.threeHat(src,ds)===null,'errors moving together (tank +z, burner +2z, tado +3z): no split')}
{const wv=ctx.threeHat(est,days),w2=ctx.blendWeights(wv,['tank','boiler','tado']);ok(Math.max(w2.tank,w2.boiler,w2.tado)<=0.7+1e-9,'no source above 70% of the weight ('+Math.round(Math.max(w2.tank,w2.boiler,w2.tado)*100)+'%)')}
{const ds=days.slice(0,14),u={},x={};ds.forEach((t,i)=>{u[t]=i%2?3:-1;x[t]=2});const r=ctx.useRate(u,x,ds);
 ok(r&&Math.abs(r.r*28-14)<1e-9,'the rate from the tank\'s days as they are (negative noisy days not clipped): '+(r&&r.r.toFixed(3))+' L an hour, 14 L over 28 hours')}
// two proxies wrong together (no negative share to give it away): the tank still keeps 15%, none over 70%
{const ds=days.slice(0,10),z=t=>(ds.indexOf(t)%2?1:-1),src={tank:{},boiler:{},tado:{}};for(const t of ds){src.tank[t]=10;src.boiler[t]=10+z(t);src.tado[t]=10+z(t)}
 const vv=ctx.threeHat(src,ds),w=vv&&ctx.blendWeights(vv,['tank','boiler','tado']);
 ok(w&&w.tank>=0.15-1e-9&&Math.max(w.boiler,w.tado)<=0.7+1e-9&&Math.abs(w.tank+w.boiler+w.tado-1)<1e-9,'burner and tado wrong together: tank kept at '+(w&&Math.round(w.tank*100))+'%, burner '+(w&&Math.round(w.boiler*100))+'%, tado '+(w&&Math.round(w.tado*100))+'%')
 const w2=vv&&ctx.blendWeights(vv,['tank','boiler']);ok(w2&&w2.boiler<=0.7+1e-9&&w2.tank>=0.3-1e-9,'...and on a day without tado, the burner still no more than 70% ('+(w2&&Math.round(w2.boiler*100))+'%)')}
// the weights always add to 1 and keep their limits, whatever the noise figures (random cases)
{let bad=0;for(let i=0;i<2000;i++){const vv={tank:Math.exp(6*rnd()-3),boiler:Math.exp(6*rnd()-3),tado:Math.exp(6*rnd()-3)};
  for(const have of [['tank','boiler','tado'],['tank','boiler'],['tank','tado'],['boiler','tado'],['tank']]){const w=ctx.blendWeights(vv,have);let t=0;
   for(const k in w){t+=w[k];if(w[k]>0.7+1e-6&&have.length>1)bad++;if(k==='tank'&&have.length>1&&w[k]<0.15-1e-6)bad++}if(Math.abs(t-1)>1e-9)bad++}}
 ok(!bad,'2000 random noise figures x 5 sets of sources: weights add to 1, none over 70%, the tank never under 15% ('+bad+' wrong)')}
{const w1=ctx.blendWeights({boiler:1,tado:1e20},['boiler','tado']),w2=ctx.blendWeights({tank:1e-310,boiler:1e-310,tado:1e-310},['tank','boiler','tado']),w3=ctx.blendWeights({tank:4},['tank']);
 ok(Math.abs(w1.boiler-0.7)<1e-6&&Math.abs(w1.tado-0.3)<1e-6&&Object.values(w2).every(x=>isFinite(x))&&Math.abs(w2.tank+w2.boiler+w2.tado-1)<1e-9&&w3.tank===1,'extremes: a huge noise gap still capped, tiny noise figures no NaN, one source all of it')}
console.log(fails?'\n'+fails+' failed':'\nall passed');process.exit(fails?1:0);
