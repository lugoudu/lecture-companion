const fs=require('fs'),vm=require('vm');
class Node {
  constructor(tag='div'){this.tag=tag;this.children=[];this.dataset={};this.listeners={};this.classList={add(){},remove(){}};this.style={setProperty(){}};this.hidden=false;this.textContent='';this.scrollHeight=100;this.scrollTop=0;this.clientHeight=100;}
  appendChild(n){if(n.parentNode)n.remove();this.children.push(n);n.parentNode=this;return n;}
  remove(){if(this.parentNode){this.parentNode.children=this.parentNode.children.filter(n=>n!==this);this.parentNode=null;}}
  insertBefore(n,b){if(n.parentNode)n.remove();let i=this.children.indexOf(b);this.children.splice(i<0?this.children.length:i,0,n);n.parentNode=this;}
  replaceWith(n){const p=this.parentNode;if(p){const i=p.children.indexOf(this);p.children[i]=n;n.parentNode=p;this.parentNode=null;}}
  querySelector(s){const cls=s.slice(1);const seek=cs=>{for(const n of cs){if(n.className===cls)return n;const f=seek(n.children);if(f)return f;}return null;};return seek(this.children);}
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

// ---- 笔记入口：录音 running 态即可直接记（LC-009 移除暂停门槛），结束后只读 ----
lc.resetSession(false);
lc.setState({status:'running',started:true,paused:false});
lc.appendLines([{id:1,t:'00:01',text:'运行中的段落'},{id:2,t:'00:05',text:'第二段'}]);
let lineEntry=nodes.lines.children.find(n=>n.className==='line');
let noteFooterNode=nodes.lines.children.find(n=>n.className==='note-footer');
let addNoteBtn=lineEntry.querySelector('.edit-actions').children.find(n=>n.textContent==='添加笔记');
assert.ok(addNoteBtn,'录音中行操作里应有「添加笔记」');
addNoteBtn.listeners.click();
let openEditor=lineEntry.querySelector('.inline-editor');
assert.ok(openEditor,'录音中点击打开行内笔记编辑器');
openEditor.children[0].value='上课随手记';
openEditor.children[1].children[0].listeners.click();
let addNoteMsg=messages.at(-1);
assert.equal(addNoteMsg.name,'addNote');
assert.equal(addNoteMsg.lineId,1);
assert.equal(addNoteMsg.text,'上课随手记');
assert.ok(noteFooterNode.children.some(n=>n.textContent==='添加整节课笔记'),'录音中页脚应有「添加整节课笔记」');
lc.actionResult({requestId:addNoteMsg.requestId,error:''});
assert.equal(lineEntry.querySelector('.inline-editor'),null,'成功回执后编辑器关闭');
lc.setState({status:'stopped',paused:false});
assert.equal(lineEntry.querySelector('.edit-actions').children.some(n=>n.textContent==='添加笔记'),false,'课堂结束后行级笔记入口消失');
noteFooterNode=nodes.lines.children.find(n=>n.className==='note-footer');
assert.equal(noteFooterNode.children.some(n=>n.textContent==='添加整节课笔记'),false,'课堂结束后页脚笔记入口消失');
console.log('PASS: notes writable while recording without pausing, read-only after stop');

// ---- 笔记编辑/删除意图流：updateNote 含 id、失败留草稿、回执清请求表 ----
lc.resetSession(false);
lc.setState({status:'paused',started:true,paused:true});
lc.appendLines([{id:1,t:'00:01',text:'可暂停编辑的段落'},{id:2,t:'00:05',text:'第二段'}]);
lc.setNotes([{id:'n1',line_id:1,text:'第一段的理解'},{id:'n2',line_id:null,text:'整节课的疑问'}]);
lineEntry=nodes.lines.children.find(n=>n.className==='line');
let noteBox=lineEntry.querySelector('.line-notes');
assert.equal(noteBox.children.length,1,'行级笔记渲染在对应段落下');
let noteOne=noteBox.children[0];
assert.equal(noteOne.children[0].textContent,'笔记：第一段的理解');
noteOne.children.find(n=>n.textContent==='编辑').listeners.click();
let noteEditor=noteOne.querySelector('.inline-editor');
assert.ok(noteEditor,'点击编辑打开行内编辑器');
let noteInput=noteEditor.children[0];
noteInput.value='修改后的理解';
noteEditor.children[1].children[0].listeners.click();
let updateMsg=messages.at(-1);
assert.equal(updateMsg.name,'updateNote');
assert.equal(updateMsg.id,'n1','updateNote 意图载荷必须带笔记 id');
assert.equal(updateMsg.text,'修改后的理解');
lc.actionResult({requestId:updateMsg.requestId,error:'保存失败'});
noteEditor=noteOne.querySelector('.inline-editor');
assert.ok(noteEditor,'失败时编辑器保留');
assert.equal(noteEditor.children[0].value,'修改后的理解','失败时草稿不丢');
noteEditor.children[1].children[0].listeners.click();
let retryMsg=messages.at(-1);
lc.actionResult({requestId:retryMsg.requestId,error:''});
assert.equal(noteOne.querySelector('.inline-editor'),null,'成功回执后编辑器关闭');
console.log('PASS: updateNote carries note id, failure keeps draft, success closes editor');

// ---- 两段式删除：第一次点击只进入待确认，第二次才发 deleteNote ----
noteBox=lineEntry.querySelector('.line-notes');
let noteAfterEdit=noteBox.children[0];
let deleteBtn=noteAfterEdit.children.find(n=>n.textContent==='删除');
intentsBefore=messages.length;
deleteBtn.listeners.click();
assert.equal(messages.length,intentsBefore,'第一次点击删除不得发出意图');
assert.equal(deleteBtn.textContent,'确认删除？','第一次点击后按钮变为待确认文案');
deleteBtn.listeners.click();
assert.equal(messages.length,intentsBefore+1,'第二次点击才发出 deleteNote');
assert.equal(deleteBtn.textContent,'删除','发出后按钮文案还原');
let deleteMsg=messages.at(-1);
assert.equal(deleteMsg.name,'deleteNote');
assert.equal(deleteMsg.id,'n1','deleteNote 意图载荷必须带笔记 id');
nodes.toast.textContent='';
lc.actionResult({requestId:deleteMsg.requestId,error:''});
lc.actionResult({requestId:deleteMsg.requestId,error:'迟到的报错'});
assert.equal(nodes.toast.textContent,'','回执处理后会清请求表，重复 actionResult 不得触发回调');
// 后端按全量 notes 替换推送删除结果：行级笔记消失，整节课笔记保留
lc.setNotes([{id:'n2',line_id:null,text:'整节课的疑问'}]);
assert.equal(lineEntry.querySelector('.line-notes').children.length,0,'删除后由 notes 全量替换驱动笔记消失');
noteFooterNode=nodes.lines.children.find(n=>n.className==='note-footer');
let footerNote=noteFooterNode.children.find(n=>n.className==='lesson-note');
assert.ok(footerNote&&footerNote.children[0].textContent==='笔记：整节课的疑问','整节课笔记渲染在页脚');
console.log('PASS: two-stage delete arms then fires deleteNote with id, request table cleared after ack');

// ---- 两条笔记共享待确认：改点另一条时前一条还原 ----
lc.setNotes([{id:'n3',line_id:1,text:'理解一'},{id:'n4',line_id:1,text:'理解二'}]);
noteBox=lineEntry.querySelector('.line-notes');
let delA=noteBox.children[0].children.find(n=>n.textContent==='删除');
let delB=noteBox.children[1].children.find(n=>n.textContent==='删除');
delA.listeners.click();
assert.equal(delA.textContent,'确认删除？');
delB.listeners.click();
assert.equal(delA.textContent,'删除','改点另一条时前一条先还原');
assert.equal(delB.textContent,'确认删除？');
delB.listeners.click();
assert.equal(messages.at(-1).name,'deleteNote');
assert.equal(messages.at(-1).id,'n4');
console.log('PASS: armed delete state is shared across notes');

// ---- 笔记编辑/删除按钮随课堂状态：running 可用（LC-009），stopped 只读 ----
lc.setState({status:'running',started:true,paused:false});
assert.ok(lineEntry.querySelector('.line-notes').children[0].children.some(n=>n.textContent==='编辑'),'录音中笔记即可编辑');
lc.setState({status:'stopped',paused:false});
assert.equal(lineEntry.querySelector('.line-notes').children[0].children.some(n=>n.textContent==='编辑'),false,'课堂结束后笔记编辑按钮消失');
lc.setState({status:'paused',started:true,paused:true});
assert.ok(lineEntry.querySelector('.line-notes').children[0].children.some(n=>n.textContent==='编辑'),'暂停态保持可编辑');
console.log('PASS: note edit buttons available while running, read-only after stop');

// ---- 合并迁移：后端把 line_id 迁到保留行后，网页按新载荷把笔记挂到保留行 ----
lc.setNotes([{id:'n5',line_id:2,text:'跟随段落的笔记'}]);
let lineTwo=nodes.lines.children.find(n=>n.dataset.id==='2');
assert.equal(lineTwo.querySelector('.line-notes').children.length,1,'迁移前笔记挂在第二段下');
lc.removeLines([2]);                                        // 原生先推 removeLines
lc.appendLines([{id:1,t:'00:01',text:'可暂停编辑的段落第二段合并后'}]); // 再推合并保留行
lc.setNotes([{id:'n5',line_id:1,text:'跟随段落的笔记'}]);   // 后端迁移后的 notes 全量替换
lineEntry=nodes.lines.children.find(n=>n.className==='line');
assert.ok(lineEntry.querySelector('.line-notes').children.some(n=>n.children[0].textContent.includes('跟随段落的笔记')),'line_id 迁移后笔记渲染在保留行下');
assert.equal(nodes.lines.children.filter(n=>n.dataset.id==='2').length,0,'被合并行不再渲染');
noteFooterNode=nodes.lines.children.find(n=>n.className==='note-footer');
assert.equal(noteFooterNode.children.some(n=>n.className==='lesson-note'&&n.children[0].textContent.includes('跟随段落的笔记')),false,'迁移笔记不得重复出现在页脚');
console.log('PASS: merged line_id migration re-anchors note on surviving line after setNotes');

// ---- 合并后继：编号空洞后「合并下一段」仍显示，且载荷带真实下一段 id（LC-009） ----
lc.resetSession(false);
lc.setState({status:'running',started:true,paused:false});
lc.appendLines([{id:1,t:'00:01',text:'第一段'},{id:2,t:'00:05',text:'第二段'},{id:3,t:'00:09',text:'第三段'}]);
let firstRow=nodes.lines.children.find(n=>n.dataset.id==='1');
let mergeBtn=firstRow.querySelector('.edit-actions').children.find(n=>n.textContent==='合并下一段');
assert.ok(mergeBtn,'有下一段时应显示「合并下一段」');
mergeBtn.listeners.click();
let mergeMsg=messages.at(-1);
assert.equal(mergeMsg.name,'mergeLines');
assert.deepEqual([...mergeMsg.lineIds],[1,2]);
lc.actionResult({requestId:mergeMsg.requestId,error:''});
// 模拟原生推送合并结果：删除 2、更新 1，行序出现编号空洞（1,3）
lc.removeLines([2]);
lc.appendLines([{id:1,t:'00:01',text:'第一段第二段'}]);
firstRow=nodes.lines.children.find(n=>n.dataset.id==='1');
mergeBtn=firstRow.querySelector('.edit-actions').children.find(n=>n.textContent==='合并下一段');
assert.ok(mergeBtn,'合并产生编号空洞后「合并下一段」仍显示');
mergeBtn.listeners.click();
mergeMsg=messages.at(-1);
assert.deepEqual([...mergeMsg.lineIds],[1,3],'载荷使用真实下一段 id 而非 id+1');
lc.actionResult({requestId:mergeMsg.requestId,error:''});
lc.removeLines([3]);
firstRow=nodes.lines.children.find(n=>n.dataset.id==='1');
assert.equal(firstRow.querySelector('.edit-actions').children.some(n=>n.textContent==='合并下一段'),false,'末段无下一段时不显示合并按钮');
console.log('PASS: merge button survives id gap and carries real successor id');

// ---- setMarks：标记疑问后行内按钮变「已标记疑问」，清空后还原 ----
lc.resetSession(false);
lc.setState({status:'running',started:true,paused:false});
lc.appendLines([{id:7,t:'00:01',text:'要标记的段落'}]);
let markRow=nodes.lines.children.find(n=>n.dataset.id==='7');
let markBtn=markRow.children[0].children.find(n=>n.className==='mark-btn');
assert.equal(markBtn.textContent,'标记疑问');
lc.setMarks([7]);
assert.equal(markBtn.textContent,'已标记疑问','setMarks 后按钮文案切换为已标记');
markBtn.listeners.click();
assert.equal(messages.at(-1).name,'mark','已标记行仍可再次标记');
assert.equal(messages.at(-1).lineId,7);
lc.setMarks([]);
assert.equal(markBtn.textContent,'标记疑问','复习项清空后按钮还原');
console.log('PASS: setMarks toggles in-line marked state, marked line remains clickable');
