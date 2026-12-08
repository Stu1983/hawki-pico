// node tests/tests_dayfit.js  - the level the daily figures come from (firmware/common.js.html: dayFit(), analyse()):
// one straight line a day through the hourly readings, joined at the midnights, never rising. No packages needed.
const fs=require('fs'),vm=require('vm'),path=require('path');
const ctx={};vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname,'..','firmware','common.js.html'),'utf8')+';this.analyse=analyse;this.dayFit=typeof dayFit==="function"?dayFit:null;this.midnight=midnight;this.addDays=addDays;this.combine=combine;this.DAY_LAM=typeof DAY_LAM==="number"?DAY_LAM:null;',ctx);
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};
const DAY=86400,H=3600,T0=new Date(2026,10,10).getTime()/1000;  /* a midnight, well clear of a clock change */
/* a seeded random source, so every run sees the same readings */
function rnd(seed){let a=seed>>>0;const u=()=>{a=(a+0x6D2B79F5)|0;let t=Math.imul(a^(a>>>15),1|a);t=(t+Math.imul(t^(t>>>7),61|t))^t;return((t^(t>>>14))>>>0)/4294967296};
 return{u,g:()=>Math.sqrt(-2*Math.log(u()||1e-12))*Math.cos(2*Math.PI*u())}}
/* hourly readings (at :50) of a tank using use[d] litres on day d, evenly through the day: [[t,L]], and the true level */
function house(use,o){o=o||{};const R=rnd(o.seed||1),p=[],step=o.step||0,sd=o.sd||0;let L=o.start||800;
 for(let d=0;d<use.length;d++){for(let h=0;h<24;h++){const t=T0+d*DAY+h*H+50*60,tr=L-use[d]*(h+50/60)/24;let v=tr+sd*R.g();if(step)v=Math.round(v/step)*step;p.push([t,v])}L-=use[d]}
 return p}
const days=(A,n)=>Array.from({length:n},(_,d)=>A.days[ctx.addDays(T0,d)]);
const rms=v=>Math.sqrt(v.reduce((a,b)=>a+b*b,0)/v.length);
if(!ctx.dayFit){ok(false,'dayFit() is defined in common.js');process.exit(1)}

// 1. readings on a straight line: every day reads the true figure
{const use=Array(10).fill(8),p=house(use),F=ctx.dayFit(p.map(x=>x[0]),p.map(x=>x[1]),0.2),u=[];
 for(let j=1;j<F.m.length;j++)u.push(F.k[j-1]-F.k[j]);
 ok(u.every(x=>Math.abs(x-8)<1e-6),'a steady 8 L a day: every day 8 ('+u.map(x=>x.toFixed(3)).join(' ')+')');
 ok(Math.abs(F.at(T0+3.5*DAY)-(800-28))<1e-6,'the level part-way through a day lies on the line: '+F.at(T0+3.5*DAY).toFixed(3));
 ok(F.at(T0-5*DAY)===F.k[0]&&F.at(T0+50*DAY)===F.k[F.k.length-1],'outside the readings: the end levels, never a line run on')}

// 2. a day with nothing burnt between ordinary days still stands out as by far the lowest (v1.3.195: DAY_LAM 1, the pull
// toward its neighbours stronger than 0.2 was - a day off now reads about 2 L, its neighbours about 6.6, the total kept;
// the trade for days out by a fifth less on a real house)
{const use=[8,8,8,0,8,8,8],A=ctx.analyse(house(use),{now:T0+7*DAY}),u=days(A,6);
 ok(u[3]<2.5&&u[3]<u[2]/2.5&&u[3]<u[4]/2.5&&Math.abs(u[2]-8)<1.6&&Math.abs(u[4]-8)<1.6&&Math.abs(u.reduce((a,b)=>a+b,0)-40)<0.5,'8,8,8,0,8,8 reads '+u.map(x=>x.toFixed(2)).join(' '))}
// 2b. what the stronger pull buys: steadier use (8 +- 1.3 L) read through the monitor's noise, with a whole day's readings
// sitting high or low together as real tanks' do - a day out by less than at 0.2
{const e={},R0=rnd(77);for(const lam of [0.2,1]){e[lam]=[];for(let seed=1;seed<=20;seed++){const R=rnd(seed*13),use=Array.from({length:21},()=>Math.max(0,8+1.3*R.g()));
   const p=house(use,{sd:3.4,step:5,seed:seed+40});let d0=-1,sh=0;for(const q of p){const d=Math.floor((q[0]-T0)/DAY);if(d!==d0){d0=d;sh=1.5*R0.g()}q[1]=Math.round((q[1]+sh)/5)*5}
   const F=ctx.dayFit(p.map(x=>x[0]),p.map(x=>x[1]),lam);for(let d=1;d<20;d++)e[lam].push((F.k[d]-F.k[d+1])-use[d])}}
 ok(ctx.DAY_LAM===1&&rms(e[1])<rms(e[0.2])*0.85,'steadier use, day-long shifts: a day out by '+rms(e[1]).toFixed(2)+' L at DAY_LAM, '+rms(e[0.2]).toFixed(2)+' at 0.2')}

// 3. never rises: a tank nobody draws from, read with the monitor's noise in 5 L steps
{const p=house(Array(14).fill(0),{sd:3.4,step:5,seed:3}),A=ctx.analyse(p,{now:T0+14*DAY}),u=days(A,13);
 ok(u.every(x=>x>=-1e-9),'no day is negative');
 ok(u.reduce((a,b)=>a+b,0)<4,'and 13 days of no use add up to next to nothing: '+u.reduce((a,b)=>a+b,0).toFixed(2)+' L');
 ok(A.adj.every((q,i)=>!i||q[1]<=A.adj[i-1][1]+1e-9),'the fitted level never rises')}

// 4. the answer is the best there is: against a slow textbook solver (Hildreth) on small cases, flat stretches and all
{const obj=(ts,ys,lam,m,k)=>{let s=0,d=0;for(let i=0;i<ts.length;i++){while(d<m.length-2&&ts[i]>=m[d+1])d++;const f=(ts[i]-m[d])/(m[d+1]-m[d]);s+=(ys[i]-((1-f)*k[d]+f*k[d+1]))**2}
  for(let j=1;j<m.length-1;j++)s+=lam*(k[j-1]-2*k[j]+k[j+1])**2;return s};
 /* Hildreth on min F(k) with k[j]>=k[j+1]: dense, thousands of sweeps, only fit for a test */
 const ref=(ts,ys,lam,m)=>{const D=m.length,Hm=Array.from({length:D},()=>Array(D).fill(0)),g=Array(D).fill(0);let d=0;
  for(let i=0;i<ts.length;i++){while(d<D-2&&ts[i]>=m[d+1])d++;const f=(ts[i]-m[d])/(m[d+1]-m[d]),e=1-f;Hm[d][d]+=e*e;Hm[d][d+1]+=e*f;Hm[d+1][d]+=e*f;Hm[d+1][d+1]+=f*f;g[d]+=e*ys[i];g[d+1]+=f*ys[i]}
  for(let j=1;j<D-1;j++){const c=[1,-2,1];for(let a=0;a<3;a++)for(let b=0;b<3;b++)Hm[j-1+a][j-1+b]+=lam*c[a]*c[b]}
  for(let j=0;j<D;j++)Hm[j][j]+=1e-9;
  const inv=(M=>{const n=M.length,A=M.map((r,i)=>r.concat(Array.from({length:n},(_,j)=>+(i===j))));for(let c=0;c<n;c++){let p=c;for(let r=c+1;r<n;r++)if(Math.abs(A[r][c])>Math.abs(A[p][c]))p=r;[A[c],A[p]]=[A[p],A[c]];const v=A[c][c];for(let j=0;j<2*n;j++)A[c][j]/=v;for(let r=0;r<n;r++)if(r!==c){const w=A[r][c];if(w)for(let j=0;j<2*n;j++)A[r][j]-=w*A[c][j]}}return A.map(r=>r.slice(n))})(Hm);
  const mul=v=>inv.map(r=>r.reduce((a,x,j)=>a+x*v[j],0)),k0=mul(g),C=D-1;
  /* dual: P=C inv C', q=C k0; mu>=0; k=k0+inv C' mu */
  const Ct=mu=>{const v=Array(D).fill(0);for(let j=0;j<C;j++){v[j]+=mu[j];v[j+1]-=mu[j]}return v};
  const P=Array.from({length:C},(_,a)=>{const e=Array(C).fill(0);e[a]=1;const w=mul(Ct(e));return Array.from({length:C},(_,j)=>w[j]-w[j+1])}),q=Array.from({length:C},(_,j)=>k0[j]-k0[j+1]),mu=Array(C).fill(0);
  for(let it=0;it<20000;it++)for(let j=0;j<C;j++){let s=q[j];for(let b=0;b<C;b++)if(b!==j)s+=P[j][b]*mu[b];mu[j]=Math.max(0,-s/P[j][j])}
  const w=mul(Ct(mu));return k0.map((v,j)=>v+w[j])};
 let worst=0,rises=0,bound=0;
 for(let seed=1;seed<=40;seed++){const R=rnd(seed),nd=3+Math.floor(R.u()*8),use=Array.from({length:nd},()=>R.u()<0.4?0:R.u()*12),p=house(use,{sd:R.u()<0.5?3.4:1.2,step:5,seed:seed+100}).filter(()=>R.u()>0.15);
  const ts=p.map(x=>x[0]),ys=p.map(x=>x[1]),lam=[0,0.2,2][seed%3],F=ctx.dayFit(ts,ys,lam),k=ref(ts,ys.map(v=>v-ys[0]),lam,F.m).map(v=>v+ys[0]);
  const a=obj(ts,ys,lam,F.m,F.k),b=obj(ts,ys,lam,F.m,k);worst=Math.max(worst,(a-b)/Math.max(1,b));
  for(let j=1;j<F.k.length;j++){if(F.k[j]>F.k[j-1]+1e-7)rises++;if(Math.abs(F.k[j]-F.k[j-1])<1e-7)bound++}}
 ok(rises===0,'40 random houses: the level never rises');
 ok(worst<1e-6,'and no fit is worse than the textbook answer (worst by '+worst.toExponential(1)+' of it)');
 ok(bound>20,'with plenty of days held at no use among them ('+bound+')')}

// 5. the monitor's 5 L steps and noise: the daily figures are close to the truth, and closer than the level that only falls was
{let e=[],tot=[];for(let seed=1;seed<=12;seed++){const R=rnd(seed*7),use=Array.from({length:21},()=>Math.max(0,8+3*R.g()));
  const p=house(use,{sd:3.4,step:5,seed}),A=ctx.analyse(p,{now:T0+21*DAY}),u=days(A,20);
  for(let d=1;d<20;d++)e.push(u[d]-use[d]);tot.push(u.slice(1,15).reduce((a,b)=>a+b,0)-use.slice(1,15).reduce((a,b)=>a+b,0))}
 ok(rms(e)<1.9,'12 houses x 19 days: a day is out by '+rms(e).toFixed(2)+' L (the level that only falls: 2.4)');
 ok(e.filter(x=>Math.abs(x)>5).length<=1,'days out by more than 5 L: '+e.filter(x=>Math.abs(x)>5).length+' of '+e.length);
 ok(rms(tot)<3.5,'and a fortnight\'s total by '+rms(tot).toFixed(2)+' L')}

// 6. a mild day spent inside one 5 L step (Stu's and Conor's 1 Dec 2026: both read 0.0 L) is a low day, not no oil at all
{const use=[8,8,8,3,3,8,8,8],p=house(use,{step:5,start:802.4}),A=ctx.analyse(p,{now:T0+8*DAY}),u=days(A,7);
 const flat=p.filter(q=>q[0]>=T0+3*DAY&&q[0]<T0+4*DAY).map(q=>q[1]);
 ok(new Set(flat).size<=2,'(the readings barely move that day: '+[...new Set(flat)].join(', ')+')');
 ok(u[3]>1.5&&u[3]<4.5&&u[4]>1.5&&u[4]<4.5,'3 L days read '+u[3].toFixed(1)+' and '+u[4].toFixed(1)+' L, not 0');
 ok(Math.abs(u[2]-8)<2&&Math.abs(u[5]-8)<2,'and the days either side keep their own: '+u[2].toFixed(1)+', '+u[5].toFixed(1))}

// 7. one misread can't move a day: a reading 300 L out goes by the readings around it
{const use=Array(8).fill(8),p=house(use,{sd:3.4,step:5,seed:5}),q=p.map(x=>x.slice());q[24*4+11][1]-=300;
 const a=days(ctx.analyse(p,{now:T0+8*DAY}),7),b=days(ctx.analyse(q,{now:T0+8*DAY}),7);
 ok(a.every((v,i)=>Math.abs(v-b[i])<0.3),'days with and without it: '+a.map((v,i)=>(b[i]-v).toFixed(2)).join(' '))}

// 8. a delivery in the middle: found as before, and the days either side still read their use
{const use=Array(10).fill(8),p=house(use,{sd:3.4,step:5,seed:9});for(const q of p)if(q[0]>=T0+5*DAY+10*H)q[1]+=500;
 const A=ctx.analyse(p,{now:T0+10*DAY}),u=days(A,9);
 ok(A.fills.length===1&&Math.abs(A.fills[0].add-500)<12,'delivery of 500 L found: '+A.fills.map(f=>Math.round(f.add)));
 ok(u.every(x=>x>=0&&x<16)&&Math.abs(u.reduce((a,b)=>a+b,0)-72)<8,'9 days around it: '+u.map(x=>x.toFixed(1)).join(' '))}

// 9. summer: under a litre a day against 5 L steps. Days may read nothing, never less, and the month adds up
{const use=Array(30).fill(0.8),p=house(use,{sd:3.4,step:5,seed:11}),A=ctx.analyse(p,{now:T0+30*DAY}),u=days(A,29),s=u.reduce((a,b)=>a+b,0);
 ok(u.every(x=>x>=-1e-9)&&Math.abs(s-29*0.8)<5,'29 days at 0.8 L: '+s.toFixed(1)+' L in all (true '+(29*0.8).toFixed(1)+')')}

// 10. the hour-by-hour level (the time-of-day chart) is still there beside it, reading for reading
{const p=house([6,9,7,8],{sd:3.4,step:5,seed:2}),A=ctx.analyse(p,{now:T0+4*DAY});
 ok(A.hrs&&A.hrs.length===p.length&&A.hrs.every((q,i)=>q[0]===p[i][0]&&(!i||q[1]<=A.hrs[i-1][1]+1e-9)),'A.hrs: one level per reading, only falling');
 ok(A.adj.length===p.length&&A.fit.length===p.length,'A.adj and A.fit: one per reading still')}

// 11. sparse readings (typed in from the Magnus app, days apart) then hourly: no day negative, the total kept
{const p=[];let L=900;for(let d=0;d<60;d+=3){p.push([T0-60*DAY+d*DAY+9*H,L]);L-=15}const hr=house(Array(10).fill(8),{sd:3.4,step:5,seed:4,start:L});
 const all=p.concat(hr),A=ctx.analyse(all,{now:T0+10*DAY}),v=Object.values(A.days);
 ok(v.every(x=>x>=-1e-9),'no negative day over 60 sparse days + 10 hourly');
 ok(Math.abs(A.adj[0][1]-900)<6&&Math.abs(A.adj[A.adj.length-1][1]-(L-80))<8,'first and last fitted level near the readings: '+A.adj[0][1].toFixed(1)+', '+A.adj[A.adj.length-1][1].toFixed(1)+' (true '+(L-80)+')')}

// 12. two years of hourly readings: quick enough for a phone on every refresh
{const use=Array.from({length:730},(_,d)=>d%365>150&&d%365<240?0.8:8+4*Math.sin(d/9)),p=house(use,{sd:3.4,step:5,seed:6,start:30000});
 const ts=p.map(x=>x[0]),ys=p.map(x=>x[1]);let t=process.hrtime.bigint();const F=ctx.dayFit(ts,ys,0.2);const ms=Number(process.hrtime.bigint()-t)/1e6;
 ok(ms<400,'730 days, '+p.length+' readings: '+ms.toFixed(0)+' ms');
 ok(F.k.every((v,j)=>!j||v<=F.k[j-1]+1e-7),'never rising over all of it')}

// 13. a sudden fall no burner makes (oil let into another tank, a leak, a theft): a step, not a slope. A straight line through
//     it overshot both sides: 100 L gone at a midnight read as 79 and 68 L on days that truly lost 100 and 0 (found in review)
{const p=Array.from({length:49},(_,i)=>[T0+i*H,i<24?1000:900]),A=ctx.analyse(p,{now:T0+48*H}),u=[A.days[T0],A.days[ctx.addDays(T0,1)]];
 ok(Math.abs(u[0]-100)<1&&Math.abs(u[1])<1,'100 L gone at a midnight, flat either side: days '+u.map(x=>x.toFixed(1)).join(', ')+' (true 100, 0)');
 ok(Math.abs(A.at(T0)-1000)<1&&Math.abs(A.adj[48][1]-900)<1,'the level at each end is the readings\': '+A.at(T0).toFixed(1)+', '+A.adj[48][1].toFixed(1));
 ok(A.drops&&A.drops.length===1&&Math.abs(A.drops[0].amt-100)<1&&A.drops[0].t===T0+24*H,'and it is listed: '+JSON.stringify(A.drops))}
{const use=Array(8).fill(8),p=house(use,{sd:3.4,step:5,seed:21}),q=p.map(x=>x.slice());for(let i=24*4+10;i<q.length;i++)q[i][1]-=100;
 const a=days(ctx.analyse(p,{now:T0+8*DAY}),7),A=ctx.analyse(q,{now:T0+8*DAY}),b=days(A,7);
 ok(b.every((v,i)=>Math.abs(v-a[i]-(i===4?100:0))<5),'100 L lost in the middle of day 5 of a noisy 8 L a day: days '+b.map(x=>x.toFixed(1)).join(' ')+' (without it '+a.map(x=>x.toFixed(1)).join(' ')+')');
 ok(A.adj.every((q2,i)=>!i||q2[1]<=A.adj[i-1][1]+1e-9),'the fitted level still never rises')}
{/* flowing out over two hours counts once */const p=Array.from({length:60},(_,i)=>[T0+i*H,i<30?1000:i===30?940:900]),A=ctx.analyse(p,{now:T0+59*H});
 ok(Math.abs(A.drops.reduce((a,d)=>a+d.amt,0)-100)<1&&Math.abs(A.days[ctx.addDays(T0,1)]-100)<2&&Math.abs(A.days[T0])<2,'100 L gone over two hours: falls of '+A.drops.map(d=>d.amt.toFixed(0)).join(' + ')+' L, days '+A.days[T0].toFixed(1)+', '+A.days[ctx.addDays(T0,1)].toFixed(1))}
{/* two falls three hours apart: both found, nothing left over for the line to overshoot (review: one fall of 150 L, 212 L in all) */
 const p=Array.from({length:73},(_,i)=>[T0+i*H,i<24?1000:i<27?900:800]),A=ctx.analyse(p,{now:T0+72*H}),u=[0,1,2].map(d=>A.days[ctx.addDays(T0,d)]);
 ok(A.drops.length===2&&A.drops.every(d=>Math.abs(d.amt-100)<1)&&Math.abs(u[0]-100)<1&&Math.abs(u[1]-100)<1&&Math.abs(u[2])<1,'two falls of 100 L three hours apart (the first read at the midnight, so the day before\'s): '+A.drops.map(d=>d.amt.toFixed(0)).join(' + ')+' L, days '+u.map(x=>x.toFixed(1)).join(' '))}
{/* ...nor two hours apart, nor one: each counted once (review: 200 then 100 L booked for 200 L gone) */
 for(const gap of[1,2,4]){const p=Array.from({length:73},(_,i)=>[T0+i*H+1800,i<30?1000:i<30+gap?900:800]),A=ctx.analyse(p,{now:T0+72*H+1800}),u=[0,1,2].map(d=>A.days[ctx.addDays(T0,d)]),tot=A.drops.reduce((a,d)=>a+d.amt,0);
  ok(tot<=200+1e-9&&Math.abs(u[1]-200)<3&&Math.abs(u[0])<3&&Math.abs(A.adj[0][1]-1000)<3&&Math.abs(A.adj[72][1]-800)<3,'two falls of 100 L '+gap+' h apart: '+A.drops.map(d=>d.amt.toFixed(0)).join(' + ')+' L booked as falls, days '+u.map(x=>x.toFixed(1)).join(' ')+', level '+A.adj[0][1].toFixed(0)+' to '+A.adj[72][1].toFixed(0))}}
{/* odd readings in the hours after a delivery are no fall (review: a fall of -25 L, a day of -25 L, the level rising) */
 const p=Array.from({length:49},(_,i)=>[T0+i*H,i<20?500:i===24?600:i===25?1100:i===26?850:i===27?1050:1000]),A=ctx.analyse(p,{now:T0+48*H});
 ok(A.drops.every(d=>d.amt>0)&&Object.values(A.days).every(v=>v>=-1e-9)&&A.adj.every((q,i)=>!i||q[1]<=A.adj[i-1][1]+1e-9),'a delivery then four wild readings: falls '+JSON.stringify(A.drops.map(d=>Math.round(d.amt)))+', days '+Object.values(A.days).map(v=>v.toFixed(1)).join(' ')+', the level never rising');
 const q=[500,700,900,1000,1000,1000,1000,1000].map((v,i)=>[T0+(20+i)*H,v]),B=ctx.analyse(Array.from({length:20},(_,i)=>[T0+i*H,500]).concat(q),{now:T0+27*H});
 ok(!B.drops.length,'a tanker pumping over three readings: no fall at all ('+B.drops.length+')')}
{/* oil gone within hours of a delivery is already in the delivery's own figure (it reads that much smaller): not a fall as well */
 const p=Array.from({length:96},(_,i)=>[T0+i*H+1800,(i<40?600:i<42?1100:920)-i*0.3]),A=ctx.analyse(p,{now:T0+95*H+1800}),tot=Object.values(A.days).reduce((a,b)=>a+b,0);
 ok(!A.drops.length&&A.fills.length===1&&Math.abs(A.fills[0].add-320)<5&&tot<40,'500 L delivered, 180 L gone two hours later: a delivery of '+A.fills.map(f=>f.add.toFixed(0))+' L, no fall, '+tot.toFixed(1)+' L used over the 3 days (true 21.6 burnt)')}
{/* two linked tanks: each one's flicker adds up in the two together (review: a fall of 52 L from noise alone) */
 const s=Array.from({length:49},(_,i)=>[T0+i*3*H,500-7.5*i+(i===7?7.5:i===8?-7.5:0)]),p=ctx.combine([s,s.map(([t,v])=>[t+120,v])]),A=ctx.analyse(p,{now:p[p.length-1][0]});
 ok(!A.drops.length,'two tanks burning 5 L an hour between them, read every 3 hours, each flickering 15 L: no fall ('+A.drops.map(d=>d.amt.toFixed(1))+')')}
// 14. ...but ordinary burning is never taken for one: a big boiler flat out (4 L an hour for 6 hours), noise and steps and all
{let n=0,tot=0;for(let seed=1;seed<=30;seed++){const R=rnd(seed*13),p=[];let L=900;for(let h=0;h<96;h++){L-=(h%24>=6&&h%24<12)?4:0.2;p.push([T0+h*H+3000,Math.round((L+3.4*R.g())/5)*5])}
  const A=ctx.analyse(p,{now:T0+96*H});n+=A.drops.length;tot+=Object.values(A.days).reduce((a,b)=>a+b,0)}
 ok(n===0,'30 houses burning 4 L an hour every morning: no fall taken for a sudden one ('+n+')');
 let m=0;for(let seed=1;seed<=12;seed++){const R=rnd(seed*7),use=Array.from({length:21},()=>Math.max(0,8+3*R.g()));m+=ctx.analyse(house(use,{sd:3.4,step:5,seed}),{now:T0+21*DAY}).drops.length}
 ok(m===0,'nor in the 12 ordinary houses of test 5 ('+m+')')}
// 15. the newest reading alone, 100 L down: a misread until the next one agrees (as it always was), then a fall
{const p=Array.from({length:25},(_,i)=>[T0+i*H,i<24?1000:900]),A=ctx.analyse(p,{now:T0+24*H});
 ok(Math.abs(A.adj[24][1]-1000)<1&&!A.drops.length,'one low reading: not believed yet ('+A.adj[24][1].toFixed(1)+')');
 p.push([T0+25*H,900],[T0+26*H,900]);const B=ctx.analyse(p,{now:T0+26*H});
 ok(B.drops.length===1&&Math.abs(B.adj[26][1]-900)<1,'two more agree: the fall is real ('+B.adj[26][1].toFixed(1)+')')}
// 16. the level is never a line run on past the readings (two readings a second apart once gave midnights of +52,000 and -50,000 L)
{const t=T0+12*H,A=ctx.analyse([[t,1000],[t+1,990]],{now:t+1});
 ok([t-3*H,t,t+1,t+3*H].every(x=>{const v=A.at(x);return v==null||(v>=989&&v<=1001)}),'two readings a second apart: the level 3 hours either side '+[t-3*H,t+3*H].map(x=>A.at(x)).map(v=>v==null?'none':v.toFixed(1)).join(', '));
 const p=house([8,8],{sd:3.4,step:5,seed:8}).slice(20),B=ctx.analyse(p,{now:p[p.length-1][0]}),v=B.at(p[0][0]-2*H);
 ok(v!=null&&Math.abs(v-B.adj[0][1])<1e-9,'before the first reading: the level at the first reading ('+v.toFixed(2)+' = '+B.adj[0][1].toFixed(2)+')')}

console.log(fails?fails+' FAILED':'all passed');process.exit(fails?1:0);
