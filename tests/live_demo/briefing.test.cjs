const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element{
 constructor(tag,text){this.tag=tag;this.textContent=text;this.children=[];this.value='';this.disabled=false;}
 append(...n){this.children.push(...n);}replaceChildren(...n){this.children=n;}setAttribute(){}
}
const find=(node,pred)=>pred(node)?node:node.children.map(n=>find(n,pred)).find(Boolean);
const allText=n=>[n.textContent,...n.children.map(allText)].join(' ');
const tick=()=>new Promise(setImmediate);
(async()=>{
 const root=new Element('section'),pending=[];
 const context=vm.createContext({window:{},document:{getElementById:()=>root,createElement:t=>new Element(t)}});
 vm.runInContext(fs.readFileSync('app/enterprise/static/briefing.js','utf8'),context);
 const api=(path,body)=>new Promise((resolve,reject)=>pending.push({path,body,resolve,reject}));
 const data={date:'2026-11-23',timezone:'Asia/Kolkata',report_id:'r1',retail:null,retail_note:'Role restricted',work:{status:'available',total_changes:0,changes:[],note:'Recorded changes only'},limitations:[]};
 const first=context.window.dailyBriefing.start(api);
 pending.shift().reject(Object.assign(Error('Invalid token'),{status:401}));
 await assert.rejects(first,/Invalid token/,'initial failure must reach connection form');
 const second=context.window.dailyBriefing.start(api);pending.shift().resolve(data);await second;
 assert.match(allText(root),/does not mean no work/);
 const form=find(root,n=>n.tag==='form'),input=find(form,n=>n.tag==='textarea'),send=find(form,n=>n.tag==='button');
 input.value='What work?';form.onsubmit({preventDefault(){}});
 assert.equal(pending[0].body.report_id,'r1');assert.equal(send.disabled,true);
 const old=pending.shift();
 const refresh=find(root,n=>n.textContent==='Refresh report');refresh.onclick();
 pending.shift().resolve({...data,report_id:'r2'});await tick();
 old.resolve({answer:'STALE ANSWER',date:data.date,method:'local'});await tick();
 assert.doesNotMatch(allText(root),/STALE ANSWER/);
 const form2=find(root,n=>n.tag==='form');find(form2,n=>n.tag==='textarea').value='Sales?';
 form2.onsubmit({preventDefault(){}});pending.shift().reject(Object.assign(Error('Changed'),{status:409}));await tick();
 assert.equal(find(form2,n=>n.tag==='button').disabled,true);assert.match(allText(root),/report changed/);
 refresh.onclick();const late=pending.shift();context.window.dailyBriefing.stop();late.resolve(data);await tick();
 assert.equal(root.children.length,0,'disconnect cannot repopulate private content');
 console.log('PASS briefing login errors, role empty state, stale question suppression, conflict recovery and disconnect');
})().catch(e=>{console.error(e);process.exitCode=1;});
