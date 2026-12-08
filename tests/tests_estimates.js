// node tests/tests_estimates.js - daily oil from three sources (firmware/common.js.html: useRate, threeHat, blendUse)
const fs=require('fs'),vm=require('vm'),path=require('path');
const ctx={};vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname,'..','firmware','common.js.html'),'utf8')+';this.useRate=useRate;this.blendNote=blendNote;this.fmtDM=fmtDM;this.threeHat=threeHat;this.blendUse=blendUse;this.blendWeights=blendWeights;this.analyse=analyse;this.heatDays=heatDays;this.useRates=useRates;this.midnight=midnight;this.addDays=addDays;',ctx);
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
{const x={};days.slice(3,20).forEach(d=>x[d]=2);const r=ctx.useRate(tank,x,days);ok(r&&r.f===days[3]&&r.n===17,'the rate says its first day counted (the Heating page named "the last 60 days" for 60 days read within 120, Codex)')}
ok(ctx.useRate(tank,{},days)===null&&ctx.useRate(tank,Object.fromEntries(days.slice(0,5).map(t=>[t,3])),days)===null,'too few days or hours: no rate');
// the errors not independent (two sources wrong together): no split (the tank alone), never most weight to the worst
{const ds=days.slice(0,10),z=t=>(ds.indexOf(t)%2?1:-1),src={tank:{},boiler:{},tado:{}};for(const t of ds){src.tank[t]=10+z(t);src.boiler[t]=10+2*z(t);src.tado[t]=10+3*z(t)}
 ok(ctx.threeHat(src,ds)===null,'errors moving together (tank +z, burner +2z, tado +3z): no split')}
{const wv=ctx.threeHat(est,days),w2=ctx.blendWeights(wv,['tank','boiler','tado']);ok(Math.max(w2.tank,w2.boiler,w2.tado)<=0.85+1e-9,'no source above 85% of the weight ('+Math.round(Math.max(w2.tank,w2.boiler,w2.tado)*100)+'%)')}
{const ds=days.slice(0,14),u={},x={};ds.forEach((t,i)=>{u[t]=i%2?3:-1;x[t]=2});const r=ctx.useRate(u,x,ds);
 ok(r&&Math.abs(r.r*28-14)<1e-9,'the rate from the tank\'s days as they are (negative noisy days not clipped): '+(r&&r.r.toFixed(3))+' L an hour, 14 L over 28 hours')}
// two proxies wrong together (no negative share to give it away): the tank still keeps 15%, none over 70%
{const ds=days.slice(0,10),z=t=>(ds.indexOf(t)%2?1:-1),src={tank:{},boiler:{},tado:{}};for(const t of ds){src.tank[t]=10;src.boiler[t]=10+z(t);src.tado[t]=10+z(t)}
 const vv=ctx.threeHat(src,ds),w=vv&&ctx.blendWeights(vv,['tank','boiler','tado']);
 ok(w&&w.tank>=0.15-1e-9&&Math.max(w.boiler,w.tado)<=0.85+1e-9&&Math.abs(w.tank+w.boiler+w.tado-1)<1e-9,'burner and tado wrong together: tank kept at '+(w&&Math.round(w.tank*100))+'%, burner '+(w&&Math.round(w.boiler*100))+'%, tado '+(w&&Math.round(w.tado*100))+'%')
 const w2=vv&&ctx.blendWeights(vv,['tank','boiler']);ok(w2&&w2.boiler<=0.85+1e-9&&w2.tank>=0.15-1e-9,'...and on a day without tado, the burner still no more than 85% ('+(w2&&Math.round(w2.boiler*100))+'%)')}
// the weights always add to 1 and keep their limits, whatever the noise figures (random cases)
{let bad=0;for(let i=0;i<2000;i++){const vv={tank:Math.exp(6*rnd()-3),boiler:Math.exp(6*rnd()-3),tado:Math.exp(6*rnd()-3)};
  for(const have of [['tank','boiler','tado'],['tank','boiler'],['tank','tado'],['boiler','tado'],['tank']]){const w=ctx.blendWeights(vv,have);let t=0;
   for(const k in w){t+=w[k];if(w[k]>0.85+1e-6&&have.length>1)bad++;if(k==='tank'&&have.length>1&&w[k]<0.15-1e-6)bad++}if(Math.abs(t-1)>1e-9)bad++}}
 ok(!bad,'2000 random noise figures x 5 sets of sources: weights add to 1, none over 85%, the tank never under 15% ('+bad+' wrong)')}
{const w1=ctx.blendWeights({boiler:1,tado:1e20},['boiler','tado']),w2=ctx.blendWeights({tank:1e-310,boiler:1e-310,tado:1e-310},['tank','boiler','tado']),w3=ctx.blendWeights({tank:4},['tank']);
 ok(Math.abs(w1.boiler-0.85)<1e-6&&Math.abs(w1.tado-0.15)<1e-6&&Object.values(w2).every(x=>isFinite(x))&&Math.abs(w2.tank+w2.boiler+w2.tado-1)<1e-9&&w3.tank===1,'extremes: a huge noise gap still capped, tiny noise figures no NaN, one source all of it')}
// end to end: analyse() given the house's firing and tado hours (o.blend): its daily figures closer to the truth than the
// tank's own, the tank's own kept as tankDays, the long run still the tank's
{const H=3600,t0=ctx.midnight(Date.UTC(2026,8,1)/1000)+H,days=150,pts=[],tru={},fh={},ah={};let L=2000;
 for(let d=0;d<days;d++){const day=ctx.addDays(t0-H,d),u=Math.max(0.8,7+4*Math.sin(d/11)+1.2*gauss());tru[day]=u;
  fh[day]=Math.max(0,(u+0.8*gauss())/3.9);ah[day]=Math.max(0,(u+1.6*gauss())/0.6);
  for(let h=0;h<24;h+=2){L-=u/12;pts.push([day+h*H+60,L+2.5*gauss()])}}
 const tnow=pts[pts.length-1][0]+H,A0=ctx.analyse(pts,{now:tnow}),A1=ctx.analyse(pts,{now:tnow,blend:{boiler:fh,tado:ah}});
 const cmp=A=>{let s=0,n=0;for(const t in A.days){if(tru[t]==null)continue;s+=(A.days[t]-tru[t])**2;n++}return Math.sqrt(s/n)};
 ok(A1.blend&&A1.blend.days>100,'blended: '+(A1.blend&&A1.blend.days)+' days, weights tank '+Math.round(A1.blend.w.tank*100)+'%, burner '+Math.round(A1.blend.w.boiler*100)+'% (tado the witness)');
 ok(cmp(A1)<cmp(A0)*0.85&&cmp(A1)<0.65,'the daily figures closer to the truth: '+cmp(A1).toFixed(2)+' L a day against the tank\'s own '+cmp(A0).toFixed(2));
 ok(cmp(A0)<0.9,'...and the tank\'s own closer than it was before v1.3.195 (DAY_LAM 1; 1.08 at 0.2): '+cmp(A0).toFixed(2));
 ok(A1.tankDays&&Object.keys(A1.tankDays).every(t=>A1.tankDays[t]===A0.days[t]),'the tank\'s own days kept (tankDays), as without the blend');
 const sum=m=>Object.keys(m).filter(t=>tru[t]!=null).reduce((s,t)=>s+m[t],0);
 ok(Math.abs(sum(A1.days)-sum(A0.days))/sum(A0.days)<0.03,'the long run still the tank\'s: '+sum(A1.days).toFixed(0)+' L against '+sum(A0.days).toFixed(0));
 ok(Number.isFinite(A1.rate(tnow+30*86400))&&A1.rate(tnow+30*86400)>0,'a forecast from the blended days: '+A1.rate(tnow+30*86400).toFixed(1)+' L a day in a month');
 {const nt=A1.blend&&ctx.blendNote(A1)[1];const want=ctx.fmtDM(ctx.addDays(ctx.addDays(ctx.midnight(tnow),-1),-22));ok(A1.blend&&A1.blend.rbFrom===ctx.addDays(ctx.addDays(ctx.midnight(tnow),-1),-22)&&nt.endsWith('(since '+want+': '+A1.blend.rates.boiler.toFixed(1)+' L a firing hour)'),'the blend note names the rate\'s days (not "lately": the Heating page and the forecast give theirs over other days, v1.3.216): '+(nt||'').slice(-50));
  const B2=Object.assign({},A1.blend,{rbFrom:ctx.addDays(ctx.midnight(tnow),-80)});ok(ctx.blendNote({blend:B2})[1].endsWith('(since '+ctx.fmtDM(ctx.addDays(ctx.midnight(tnow),-80))+': '+B2.rates.boiler.toFixed(1)+' L a firing hour)'),'...and when the days around yesterday have too few, the 120 days')}
 const A2=ctx.analyse(pts,{now:tnow,blend:{boiler:fh}});ok(!A2.blend&&Object.keys(A2.days).every(t=>A2.days[t]===A0.days[t]),'without all three: the tank\'s own days, unchanged')}
// a sudden loss (100 L gone, a leak or a theft) stays its day's: not smoothed away by the heating hours, nor taken as heating
{const H=3600,t0=ctx.midnight(Date.UTC(2026,8,1)/1000)+H,pts=[],fh={},ah={};let L=2000;const dd=ctx.addDays(t0-H,60);
 for(let d=0;d<90;d++){const day=ctx.addDays(t0-H,d),u=7+3*Math.sin(d/9);fh[day]=u/3.9;ah[day]=u/0.6;
  for(let h=0;h<24;h+=2){L-=u/12;if(day===dd&&h===10)L-=100;pts.push([day+h*H+60,L+1.0*gauss()])}}
 const tnow=pts[pts.length-1][0]+H,A0=ctx.analyse(pts,{now:tnow}),A1=ctx.analyse(pts,{now:tnow,blend:{boiler:fh,tado:ah}});
 ok(A0.drops.length===1,'(the loss found as a drop: '+A0.drops.map(x=>x.amt.toFixed(0)+' L').join(', ')+')');
 ok(A1.blend&&A1.days[dd]>95,'the day of the loss: '+(A1.days[dd]||0).toFixed(1)+' L blended (tank '+A0.days[dd].toFixed(1)+' L): the loss kept');
 ok(A1.blend&&Math.abs(A1.blend.rates.boiler-3.9)/3.9<0.08,'the rate not inflated by it: '+(A1.blend&&A1.blend.rates.boiler.toFixed(2))+' L a firing hour (true 3.9)')}
// a short history (12 days): the recent rate from the blended days as well
{const H=3600,t0=ctx.midnight(Date.UTC(2026,10,1)/1000)+H,pts=[],fh={},ah={};let L=900;
 for(let d=0;d<12;d++){const day=ctx.addDays(t0-H,d),u=6+2*Math.sin(d);fh[day]=(u+0.5*gauss())/3.9;ah[day]=(u+gauss())/0.6;for(let h=0;h<24;h+=2){L-=u/12;pts.push([day+h*H+60,L+2.0*gauss()])}}
 const tnow=pts[pts.length-1][0]+H,A1=ctx.analyse(pts,{now:tnow,blend:{boiler:fh,tado:ah}});
 if(A1.blend){const d=A1.recentDays,today=ctx.midnight(tnow);let s=0;for(let k=1;k<=d;k++)s+=A1.days[ctx.addDays(today,-k)];
  ok(Math.abs(A1.recent-Math.max(0,s/d))<1e-9,'12 days of readings: the recent rate ('+A1.recent.toFixed(2)+' L a day over '+d+' days) from the blended days')}
 else ok(true,'12 days of readings: too few for a blend here (none: the tank\'s own)')}
// a loss at a midnight reading: the day before's, as the tank's own days have it
{const H=3600,t0=ctx.midnight(Date.UTC(2026,8,1)/1000),pts=[],fh={},ah={};let L=2000;const dd=ctx.addDays(t0,60);
 for(let d=0;d<90;d++){const day=ctx.addDays(t0,d),u=7+3*Math.sin(d/9);fh[day]=u/3.9;ah[day]=u/0.6;
  for(let h=0;h<24;h+=2){L-=u/12;if(day===dd&&h===0)L-=100;pts.push([day+h*H,L+1.0*gauss()])}}
 const tnow=pts[pts.length-1][0]+H,A0=ctx.analyse(pts,{now:tnow}),A1=ctx.analyse(pts,{now:tnow,blend:{boiler:fh,tado:ah}}),pd=ctx.addDays(dd,-1),big=A0.days[pd]>50?pd:dd,oth=big===pd?dd:pd;
 ok(A1.blend&&Math.abs(A1.days[big]-A0.days[big])<6&&Math.abs(A1.days[oth]-A0.days[oth])<6,'a loss at a midnight reading: kept on the tank\'s own day ('+A0.days[big].toFixed(0)+' L tank, '+(A1.days[big]||0).toFixed(0)+' L blended; the other day '+A0.days[oth].toFixed(1)+' and '+(A1.days[oth]||0).toFixed(1)+')')}
// readings that stopped two days ago: the recent rate still from the window's blended days
{const H=3600,t0=ctx.midnight(Date.UTC(2026,10,1)/1000)+H,pts=[],fh={},ah={};let L=900;
 for(let d=0;d<12;d++){const day=ctx.addDays(t0-H,d),u=6+2*Math.sin(d);fh[day]=(u+0.5*gauss())/3.9;ah[day]=(u+gauss())/0.6;for(let h=0;h<24;h+=2){L-=u/12;pts.push([day+h*H+60,L+2.0*gauss()])}}
 const tnow=pts[pts.length-1][0]+2*86400,A1=ctx.analyse(pts,{now:tnow,blend:{boiler:fh,tado:ah}}),A0=ctx.analyse(pts,{now:tnow});
 ok(!A1.blend||A1.recent!==A0.recent,'readings stopped two days ago: the recent rate '+(A1.recent!=null?A1.recent.toFixed(2):'-')+' from the blended days (tank alone '+(A0.recent!=null?A0.recent.toFixed(2):'-')+')')}
// heatDays: whole days only, firing (every hour but one read) and tado (every hour)
{const t1=ctx.midnight(Date.UTC(2026,10,10,12)/1000),d=ctx.addDays(t1,-1),h0=Math.floor(d/3600),BL={d:{},e:{}},TH={};
 for(let h=h0;h<h0+24;h++){if(h!==h0+5)BL.d[h]=[600,300,1,100];TH[h]=[1200,1800]}
 const d2=ctx.addDays(t1,-2),g0=Math.floor(d2/3600);for(let h=g0;h<g0+20;h++){BL.d[h]=[600,0,1,100];TH[h]=[1200,0]}
 const hd=ctx.heatDays(BL,TH,t1+3600,5);
 ok(Math.abs(hd.boiler[d]-23*600/3600)<1e-9&&Math.abs(hd.tado[d]-24*1200/3600)<1e-9&&hd.boiler[d2]==null&&hd.tado[d2]==null,'heatDays: a day missing one firing hour counts, one missing four doesn\'t; tado needs every hour')}
// which views get the blend (common.js blendFor: the dashboard and the Oil page): the whole house in use, one tank not isolated
{const ui=fs.readFileSync(path.join(__dirname,'..','firmware','common.js.html'),'utf8'),m=/function blendFor\(S,ts\)\{[\s\S]*?\n \/\*[\s\S]*?\*\/\n return [^\n]*\}/.exec(ui);
 const g={modeOf:c=>c&&c.mode==='off'?'off':'normal'};vm.createContext(g);vm.runInContext(m[0]+';this.blendFor=blendFor',g);
 const T1={mac:'a',cfg:{mode:null,isolated:null}},T2off={mac:'b',cfg:{mode:'off',isolated:123}},T2={mac:'b',cfg:{mode:null,isolated:null}},T1iso={mac:'a',cfg:{mode:null,isolated:5}};
 ok(g.blendFor({tanks:[T1,T2off]},[T1])&&g.blendFor({tanks:[T1,T2]},[T1,T2])&&g.blendFor({tanks:[T1]},[T1]),'blended: this house (tank 2 off, every tank in use shown), both tanks in use together, a single tank');
 ok(!g.blendFor({tanks:[T1,T2]},[T1])&&!g.blendFor({tanks:[T1iso,T2off]},[T1iso])&&!g.blendFor({tanks:[]},[]),'not: one of two tanks in use, a lone isolated tank, no tanks')}
// each day its own rate (useRates): when litres an hour drift with the season, one rate for 120 days is biased in the
// latest weeks; the 45 days around each day are not
{const ds=days.slice(),tk={},hx={};ds.forEach((t,i)=>{const r=0.9+0.8*i/ds.length,u=6+3*Math.sin(i/7);tk[t]=u+0.3*gauss();hx[t]=u/r});
 const one=ctx.useRate(tk,hx,ds).r,R=ctx.useRates(tk,hx,ds,22),last=ds.slice(-14);
 const bias=f=>last.reduce((s,t)=>s+f(t)-tk[t],0)/14;
 ok(Math.abs(bias(t=>hx[t]*R[t]))<0.3&&Math.abs(bias(t=>hx[t]*one))>0.8,'a rate drifting through the season: the last fortnight '+bias(t=>hx[t]*R[t]).toFixed(2)+' L a day off with each day\'s own rate, '+bias(t=>hx[t]*one).toFixed(2)+' with one rate for all')}
// the long run kept the tank's even with a spike day (each window scaled to the tank's total)
{const H=3600,t0=ctx.midnight(Date.UTC(2026,8,1)/1000)+H,pts=[],fh={},ah={};let L=3000;
 for(let d=0;d<120;d++){const day=ctx.addDays(t0-H,d),u=d===60?40:6+2*Math.sin(d/8);fh[day]=(6+2*Math.sin(d/8))/3.9;ah[day]=(6+2*Math.sin(d/8))/0.6;
  for(let h=0;h<24;h+=3){L-=u/8;pts.push([day+h*H+60,L+1.5*gauss()])}}
 const tnow=pts[pts.length-1][0]+H,A0=ctx.analyse(pts,{now:tnow}),A1=ctx.analyse(pts,{now:tnow,blend:{boiler:fh,tado:ah}});
 const sum=m=>Object.keys(A1.days).filter(t=>A0.days[t]!=null).reduce((s,t)=>s+m[t],0);
 ok(A1.blend&&Math.abs(sum(A1.days)-sum(A0.days))/sum(A0.days)<0.003,'a spike day the heating never saw: the long run still the tank\'s ('+sum(A1.days).toFixed(0)+' L against '+sum(A0.days).toFixed(0)+')')}
// tado a witness: never in a day's figure while the burner has one; standing in on a day without
{const vv={tank:4,boiler:0.25,tado:1.5},d1=days[0],d2=days[1],src={tank:{[d1]:10,[d2]:10},boiler:{[d1]:9},tado:{[d1]:20,[d2]:12}};
 const b=ctx.blendUse(src,vv,[d1,d2]),w1=ctx.blendWeights(vv,['tank','boiler']),w2=ctx.blendWeights(vv,['tank','tado']);
 ok(Math.abs(b[d1]-(w1.tank*10+w1.boiler*9))<1e-9&&Math.abs(b[d2]-(w2.tank*10+w2.tado*12))<1e-9,'tado left out of a day the burner read ('+b[d1].toFixed(2)+' L, its 20 L ignored); on a day without firing it stands in ('+b[d2].toFixed(2)+' L)')}
// a spike on the very first day (Codex's case): the whole record still the tank's
{const H=3600,t0=ctx.midnight(Date.UTC(2026,8,1)/1000)+H,pts=[],fh={},ah={};let L=3000;
 for(let d=0;d<60;d++){const day=ctx.addDays(t0-H,d),u=d===1?45:3;fh[day]=2;ah[day]=2;for(let h=0;h<24;h+=3){L-=u/8;pts.push([day+h*H+60,L+0.5*gauss()])}}
 const tnow=pts[pts.length-1][0]+H,A0=ctx.analyse(pts,{now:tnow}),A1=ctx.analyse(pts,{now:tnow,blend:{boiler:fh,tado:ah}});
 const ks=Object.keys(A1.days).filter(t=>A0.days[t]!=null),s0=ks.reduce((s,t)=>s+A0.days[t],0),s1=ks.reduce((s,t)=>s+A1.days[t],0);
 ok(!A1.blend||Math.abs(s1-s0)/s0<0.003,'a spike near the start: the whole record still the tank\'s ('+s1.toFixed(1)+' L against '+s0.toFixed(1)+(A1.blend?'':', no blend made')+')')}
console.log(fails?'\n'+fails+' failed':'\nall passed');process.exit(fails?1:0);
