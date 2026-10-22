const fs=require('fs'),vm=require('vm');
class Node {
  constructor(tag='div'){this.tag=tag;this.children=[];this.dataset={};this.listeners={};this.classList={add(){},remove(){}};this.style={setProperty(){}};this.hidden=false;this.textContent='';this.scrollHeight=100;this.scrollTop=0;this.clientHeight=100;}
  appendChild(n){if(n.parentNode)n.remove();this.children.push(n);n.parentNode=this;return n;}
  remove(){if(this.parentNode){this.parentNode.children=this.parentNode.children.filter(n=>n!==this);this.parentNode=null;}}
  insertBefore(n,b){if(n.parentNode)n.remove();let i=this.children.indexOf(b);this.children.splice(i<0?this.children.length:i,0,n);n.parentNode=this;}
  replaceWith(n){const p=this.parentNode;if(p){const i=p.children.indexOf(this);p.children[i]=n;n.parentNode=p;this.parentNode=null;}}
  querySelector(s){return this.children.find(n=>s==='.'+n.className)||null;}
  addEventListener(name,fn){this.listeners[name]=fn;}
  scrollIntoView(){}
  set textContent(value){this._text=value;this.children=[];}
  get textContent(){return this._text;}
  setAttribute(){}
  removeAttribute(name){delete this[name];}
  load(){}
  play(){this.played=true;return Promise.resolve();}
  pause(){this.played=false;}
  focus(){}
}
const nodes={};for(const id of ['cards','cardsEmpty','conceptCount','lines','linesEmpty','partial','followBtn','toast','audioPlayer','audioLabel','recordingPicker'])nodes[id]=new Node();
nodes.cards.appendChild(nodes.cardsEmpty);nodes.lines.appendChild(nodes.linesEmpty);
const messages=[];
const context={document:{getElementById:id=>nodes[id]||null,createElement:t=>new Node(t),documentElement:new Node(),body:new Node()},window:{webkit:{messageHandlers:{lc:{postMessage:m=>messages.push(m)}}},addEventListener(){}},location:{search:''},console,setTimeout:()=>0,clearTimeout(){},Map,Set};
vm.createContext(context);vm.runInContext(fs.readFileSync('static/reading/bridge.js','utf8'),context);
const lc=context.window.LC;
const assert = require('assert/strict');
lc.resetSession(false);
lc.setCards([{id:1,term:'学习率',ex:'解释',line_id:1,t:'00:01'}]);
let card=nodes.cards.children.find(n=>n.className==='card');
let actions=card.children.find(n=>n.className==='card-actions');
assert.equal(actions.children.length,2);
actions.children[0].listeners.click();
assert.equal(messages.at(-1).name,'ask');
lc.appendLines([{id:1,t:'00:01',text:'旧课堂原文'}]);
lc.resetSession(false);
lc.appendLines([{id:1,t:'00:01',text:'新课堂原文'}]);
let rows=nodes.lines.children.filter(n=>n.className==='line');
assert.equal(rows.length,1);
assert.equal(rows[0].children.find(c=>c.className==='text').textContent,'新课堂原文');
lc.resetSession(true);
lc.appendLines([{id:1,t:'00:01',text:'只读历史'}]);
lc.setCards([{id:1,term:'历史概念',ex:'解释',line_id:1}]);
rows=nodes.lines.children.filter(n=>n.className==='line');
assert.equal(rows[0].children[0].children.some(n=>n.className==='mark-btn'),false);
card=nodes.cards.children.find(n=>n.className==='card');
actions=card.children.find(n=>n.className==='card-actions');
assert.equal(actions.children.length,1);
assert.ok(actions.children[0].textContent.includes('原句'));
lc.resetSession(false);
lc.appendLines([{id:1,t:'00:01',text:'恢复实时'}]);
rows=nodes.lines.children.filter(n=>n.className==='line');
assert.equal(rows[0].children[0].children.some(n=>n.className==='mark-btn'),true);
console.log('PASS: card source/ask, session reset, archive read-only, return to live');

lc.appendLines([{id:1,t:'00:01',text:'第二遍校正'}]);
rows=nodes.lines.children.filter(n=>n.className==='line');
assert.equal(rows.length,1);
assert.equal(rows[0].children.find(c=>c.className==='text').textContent,'第二遍校正');
console.log('PASS: same-ID refinement replaces text without duplicate rows');

lc.setState({status:'running',paused:false});
let entry=nodes.lines.children.find(n=>n.className==='line');
entry.querySelector('.edit-actions').children.find(n=>n.textContent==='编辑').listeners.click();
let editor=entry.querySelector('.inline-editor'), input=editor.children[0];
input.value='用户草稿';
lc.appendLines([{id:1,t:'00:01',text:'晚到的校正'}]);
assert.equal(input.value,'用户草稿');
assert.equal(entry.querySelector('.text').textContent,'第二遍校正');
editor.children[1].children[0].listeners.click();
const request=messages.at(-1);
assert.equal(request.name,'editLine'); assert.equal(request.text,'用户草稿');
lc.actionResult({requestId:request.requestId,error:'写入失败'});
assert.equal(input.value,'用户草稿'); assert.equal(input.disabled,false);
editor.children[1].children[0].listeners.click();
const retry=messages.at(-1);
lc.appendLines([{id:1,t:'00:01',text:'用户草稿',locked:true,first_pass_text:'初稿'}]);
lc.actionResult({requestId:retry.requestId,error:''});
assert.equal(entry.querySelector('.inline-editor'),null);
assert.equal(entry.querySelector('.text').textContent,'用户草稿');
lc.appendLines([{id:2,t:'00:02',text:'合并被删除的段落'}]);
lc.removeLines([2]);
assert.equal(nodes.lines.children.filter(n=>n.className==='line').length,1);
lc.setState({status:'paused',paused:true});
assert.ok(entry.querySelector('.edit-actions').children.some(n=>n.textContent==='添加笔记'));
lc.setNotes([{id:'n1',line_id:1,text:'自己的理解'}]);
assert.equal(entry.querySelector('.line-notes').children[0].children[0].textContent,'笔记：自己的理解');
lc.setState({status:'stopped',paused:true});
assert.equal(entry.querySelector('.edit-actions').children.some(n=>n.textContent==='编辑'),false);
console.log('PASS: editor survives refinement, failure preserves draft, ack closes, removed lines, notes, finished read-only');

lc.resetSession(true);
lc.appendLines([{id:1,t:'00:10',text:'旧课堂',audio:[{url:'/api/v1/audio?recording=old',start:4.5,end:10,approximate:true}]}]);
entry=nodes.lines.children.find(n=>n.className==='line');
entry.children[0].children[0].listeners.click();
assert.equal(nodes.audioPlayer.src,'/api/v1/audio?recording=old');
nodes.audioPlayer.onloadedmetadata();
assert.equal(nodes.audioPlayer.currentTime,4.5);
assert.equal(nodes.audioPlayer.played,true);
assert.ok(nodes.audioLabel.textContent.startsWith('约'));
nodes.audioPlayer.currentTime=10;nodes.audioPlayer.listeners.timeupdate();
assert.equal(nodes.audioPlayer.played,false);
lc.resetSession(false);
assert.equal(nodes.audioPlayer.src,undefined);
assert.equal(nodes.audioPlayer.hidden,true);
console.log('PASS: historical audio seeks to span, approximate label, stops at end and clears on session switch');
