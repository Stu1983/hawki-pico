// node tests/test_one_r2.js - the history page's weather note says once how much the temperature accounts for (v1.3.243):
// 9 Dec it said 68% (straight line, every day) and two lines on 86% (heating degree days) over the same 114 days.
const fs=require('fs'),path=require('path');const H=fs.readFileSync(path.join(__dirname,'..','firmware','hist.html'),'utf8');
let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};
const i=H.indexOf("n>=14&&b<0?'Each degree colder: '"),j=H.indexOf(":n<14?'The trend line",i);ok(i>0&&j>i,'the first line found');
const line=H.slice(i+'n>=14&&b<0?'.length,j);
const f=(r2d)=>new Function('b','n','r2','r2d','return '+line)(-0.56,114,0.68,r2d);
ok(f([0.86,0.88,114])==='Each degree colder: 0.56 L a day more (over 114 days)','with the degree-day figure below: no second percentage ('+f([0.86,0.88,114])+')');
ok(f(null)==='Each degree colder: 0.56 L a day more (over 114 days; the temperature accounts for 68% of the ups and downs)','without it: the straight line\'s own figure, as before');
ok(H.includes("'Over '+r2d[2]+' days: the temperature accounts for '"),'the degree-day line unchanged');
process.exit(fails?1:0);
