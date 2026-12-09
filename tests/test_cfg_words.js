// node tests/test_cfg_words.js firmware/  - Config's freeze note and the boiler's learned levels in plain words (v1.3.237)
const fs=require('fs'),path=require('path');const dir=process.argv[2]||path.join(__dirname,'..','firmware');
const U=fs.readFileSync(path.join(dir,'ui.html'),'utf8');let fails=0;const ok=(c,m)=>{console.log((c?'ok   ':'FAIL ')+m);if(!c)fails++};
const i=U.indexOf('function frzTxt('),j=U.indexOf('function clockTxt(',i);ok(i>=0&&j>i,'frzTxt found');
const frzTxt=new Function(U.slice(i,j)+';return frzTxt')();
let t=frzTxt({freeze:{busy:['Wi-Fi scan']},freezes:10});
ok(t==='Last freeze on record: time not known, while busy with: Wi-Fi scan.\nIt restarted itself. 10 freezes counted.',t);
t=frzTxt({freeze:{busy:[],last:'Wi-Fi scan'},freezes:10});ok(t==='Last freeze on record: time not known, last step started: Wi-Fi scan.\nIt restarted itself. 10 freezes counted.','a step started and finished is not called busy (Codex): '+t);
t=frzTxt({freeze:{at:1796000000,soft:1,last:'web request'},freezes:1});
ok(/^Last freeze on record: around .+, last step started: web request \(the software stopped\)\.\nIt restarted itself\.$/.test(t),'with a time, a phase and the software stop; one freeze: no count: '+t);
t=frzTxt({freeze:{},freezes:2});ok(t==='Last freeze on record: time not known.\nIt restarted itself. 2 freezes counted.',t);
ok(/If it ever freezes/.test(frzTxt({})),'none yet');
t=frzTxt({freeze:{busy:['Wi-Fi scan'],rs:1796000000},freezes:19});ok(/^Last freeze on record: time not known \(it restarted around .+\), while busy with: Wi-Fi scan\.\nIt restarted itself\. 19 freezes counted\.$/.test(t),'a freeze with no time: when it restarted, said as that: '+t);
t=frzTxt({freeze:{at:1796000000,rs:1796000090},freezes:3});ok(/^Last freeze on record: around /.test(t),'its own time first: '+t);
ok(U.includes("' · learned power: idle '")&&U.includes('power levels (idle, pump only, firing)')&&U.includes("', pump only '")&&!U.includes('learned: idle'),"the boiler's levels named as the help below names them (idle, pump only, firing)");
console.log(fails?'\n'+fails+' failed':'\nall passed');process.exit(fails?1:0);
