'use strict';
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let live = null, archive = null, archiveFile = '', shownSession = '', lineCount = 0, lastRevision = -1;
let follow = true, tab = 'learn', activeReview = null, settings = null, drafts = {}, draftProvider = 'glm';
let askBusy = false, lastMessageSignature = '', silenceSince = null, toastTimer, fetching = false;
const current = () => archive || live;
function toast(text){$('toast').textContent=text;$('toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,4500);}
async function api(path, body){
  const response=await fetch(path,body===undefined?{cache:'no-store'}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  let data;try{data=await response.json();}catch{throw new Error('连接中断，请稍后重试。');}
  if(!response.ok||data.ok===false)throw new Error(data.error||'操作失败，请稍后重试。');return data;
}
async function action(fn){try{return await fn();}catch(e){toast(e.message);}}
function selectTab(name){tab=name;$('learnView').hidden=name!=='learn';$('reviewView').hidden=name!=='review';document.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('active',b.dataset.tab===name));document.querySelector('.mobile-switch').hidden=name!=='learn';}
function mobileView(name){document.body.dataset.mobileView=name;document.querySelectorAll('[data-view]').forEach(b=>b.classList.toggle('active',b.dataset.view===name));}
function setFollow(on){follow=on;$('followBtn').textContent=on?'跟随最新 ✓':'回到最新 ↓';if(on)$('lines').scrollTop=$('lines').scrollHeight;}
function prose(text){
  // Escape all model/user content before modest Markdown formatting. No raw HTML.
  return String(text||'').split(/\n/).map(line=>{
    const safe=esc(line).replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>');
    if(/^#{1,4} /.test(line))return '<h3>'+safe.replace(/^#{1,4} /,'')+'</h3>';
    return safe;
  }).join('\n');
}
function jump(id){
  selectTab('learn');mobileView('transcript');setFollow(false);
  const line=$('line-'+id);if(!line){toast('这条记录没有可定位的转写原句。');return;}
  line.scrollIntoView({block:'center',behavior:'smooth'});line.classList.add('flash');setTimeout(()=>line.classList.remove('flash'),2500);
}
function renderCards(s){
  $('conceptEmpty').hidden=!!s.cards.length;$('conceptCount').textContent=s.cards.length?'本节 '+s.cards.length+' 个概念':'概念提示';
  const box=$('cards'), scroll=box.scrollTop;
  const openIds=new Set([...box.querySelectorAll('details[open]')].map(d=>d.dataset.id));
  box.innerHTML=s.cards.map(c=>`<article class="concept"><div class="concept-top"><h3>${esc(c.term)}</h3><span class="source">${c.src==='llm'?'AI 解释':'课程词典'}</span></div><p class="ex">${esc(c.ex)}</p><div class="concept-actions"><button class="text-btn" data-tutor="${c.id}">${archive?'查看原句':'再解释一下 ↗'}</button>${archive?'':`<button class="text-btn" data-save-card="${c.id}">加入复习</button>`}<button class="text-btn" data-jump="${c.line_id||''}">${esc(c.t)} 原句</button></div><details data-id="${c.id}" ${openIds.has(String(c.id))?'open':''}><summary>课堂关联与出现位置</summary>${c.detail?`<p>${esc(c.detail)}</p>`:''}${c.why?`<p>${esc(c.why)}</p>`:''}<p class="context">${esc(c.context||'暂无关联原句')}</p><div class="occurrences">${(c.occurrences||[]).map(o=>`<button class="text-btn" data-jump="${o.line_id}">${esc(o.t)}</button>`).join('')}</div></details></article>`).join('');
  box.scrollTop=scroll;
}
function renderReviews(s){
  const reviews=s.reviews||[];const done=reviews.filter(r=>r.done).length;
  $('reviewCount').textContent=reviews.length-done;$('reviewProgress').textContent=reviews.length?`已掌握 ${done} / ${reviews.length}`:'';
  $('reviews').innerHTML=reviews.length?reviews.map(r=>`<article class="review-row ${r.done?'done':''}"><input type="checkbox" aria-label="已掌握：${esc(r.title)}" data-done="${r.id}" ${r.done?'checked':''} ${archive?'disabled':''}><div><h3>${esc(r.title)}</h3><p>${esc(r.context.slice(0,180))}${r.context.length>180?'…':''}</p><div class="review-meta"><button class="text-btn" data-jump="${r.line_id||''}">${esc(r.t)} 回看原句</button><span>${r.messages?.length?Math.floor(r.messages.length/2)+' 次追问':'等待理解'}</span></div></div><button data-review="${r.id}">${archive?'查看解释':'继续理解 ↗'}</button></article>`).join(''):'<div class="empty"><h3>还没有待复习的内容</h3><p>听课时点「这里没懂」，或把概念加入复习。<br>问题会和课堂原句一起保存在这里。</p></div>';
  const summary=s.summary||({running:'正在整理整节课，课堂原文与疑问已先保存。',error:'AI 总结未完成：'+(s.summary_error||'请稍后重试。'),done:'课堂记录已保存。未开启 AI 自动整理，可查看概念与个人疑问。'}[s.summary_status])||'结束课堂后，开启的 AI 助教会整理本讲主线和你的疑问。';
  $('summary').innerHTML=prose(summary);$('summaryBtn').hidden=!!archive||s.summary_status!=='error';
}
function renderTutor(){
  if(!activeReview)return;
  const r=current()?.reviews?.find(x=>x.id===activeReview);if(!r)return;
  $('tutorTitle').textContent=r.title;$('tutorContext').textContent=r.context||'这条标记发生在转写生成之前。';$('tutorExplanation').textContent=r.explanation||'';
  $('sourceBtn').textContent=r.t;$('sourceBtn').dataset.line=r.line_id||'';
  const sig=JSON.stringify(r.messages||[]);
  if(sig!==lastMessageSignature){
    lastMessageSignature=sig;
    $('messages').innerHTML=r.messages?.length?r.messages.map(m=>`<div class="message ${m.role==='user'?'user':'assistant'}"><div class="role">${m.role==='user'?'你的问题':'助教解释'}</div><div class="prose">${prose(m.content)}</div></div>`).join(''):'<div class="empty small"><p>从这个问题开始，问到理解为止。</p><p class="muted">可以先选一个方向，也可以直接输入问题。</p></div>';
    $('messages').scrollTop=$('messages').scrollHeight;
  }
  $('askForm').hidden=!!archive;$('quickQuestions').hidden=!!archive;
}
function resetView(){shownSession='';lineCount=0;lastRevision=-1;activeReview=null;lastMessageSignature='';if($('tutorDialog').open)$('tutorDialog').close();setFollow(true);}
function render(s){
  if(!s)return;
  if(s.session_id!==shownSession){shownSession=s.session_id;lineCount=0;lastRevision=-1;$('lines').innerHTML='';$('cards').innerHTML='';}
  $('archiveNotice').hidden=!archive;$('courseDate').textContent=(s.started_at||'我的课堂').slice(0,16)+(archive?' · 历史记录':' · 我的课堂');
  const stopped=['stopped','finishing','error'].includes(s.status);
  $('recordStatus').textContent=archive?'历史课堂':({idle:'未开始',running:'录音中',paused:'已暂停',stopped:'已结束',finishing:'正在收尾',starting:'正在准备',error:'识别异常'}[s.status]||'准备中');
  $('statusDot').className='dot '+(s.status==='running'&&!archive?'running':s.status==='error'?'error':'');$('elapsed').textContent=s.elapsed||s.lines.at(-1)?.t||'00:00';
  $('meterFill').style.width=Math.min(100,(s.in_rms||0)*1800)+'%';
  const started=!!s.started;
  $('startBtn').hidden=started||!!archive;
  $('pauseBtn').hidden=!started;$('finishBtn').hidden=!started;$('markBtn').hidden=!started;
  $('pauseBtn').textContent=s.paused?'继续录音':'暂停录音';$('pauseBtn').disabled=stopped||!!archive;$('finishBtn').disabled=stopped||!!archive;
  $('markBtn').disabled=!!archive||s.status==='finishing';$('markBtn').textContent=stopped?'＋ 记录疑问':'＋ 这里没懂';
  const provider=s.provider==='deepseek'?'DeepSeek':'GLM';$('aiStatus').textContent=archive?'历史课堂':s.llm_on?provider+' · '+(s.ai_status||'等待课堂内容'):'AI 助教未开启';$('aiStatus').title=$('aiStatus').textContent;
  $('exportBtn').href='/notes.md'+(archiveFile?'?file='+encodeURIComponent(archiveFile):'');
  if(s.status==='running'&&!s.in_rms&&!archive){silenceSince??=Date.now();}else{silenceSince=null;}
  const warning=s.note||(silenceSince&&Date.now()-silenceSince>30000?'麦克风暂未收到声音，请检查输入设备或麦克风授权。':'');
  $('notice').hidden=!warning&&!s.note_file;$('notice').className='notice'+(!warning&&s.note_file?' success':'');
  $('notice').textContent=warning||(s.summary_status==='running'?'课堂记录已保存，AI 正在整理本讲回顾。':'课堂记录已保存，可继续追问、复习或导出笔记。');
  $('saveState').textContent=archive?'已保存的课堂记录':(s.save_on?'录音分段保存 · 学习记录自动保存':'录音保存已关闭 · 学习记录自动保存');
  if(s.lines.length<lineCount){$('lines').innerHTML='';lineCount=0;}
  if(!s.lines.length){$('lines').innerHTML=started
    ? '<div class="empty small"><p>等待课堂声音…</p><p class="muted">讲解会逐段出现在这里。</p></div>'
    : '<div class="empty small"><p>还没有开始录音</p><p class="muted">点左上角「开始上课」，本节课才会开始采集音频。</p></div>';}
  else if(s.lines.length>lineCount){
    if(lineCount===0)$('lines').innerHTML='';
    const fragment=document.createDocumentFragment();
    s.lines.slice(lineCount).forEach(l=>{const el=document.createElement('div');el.className='line';el.id='line-'+l.id;el.innerHTML=`<div class="line-head"><span class="time">${esc(l.t)}</span>${archive?'':`<button class="text-btn" data-mark-line="${l.id}">标记疑问</button>`}</div><p class="text">${esc(l.text)}</p>`;fragment.appendChild(el);});
    $('lines').appendChild(fragment);lineCount=s.lines.length;if(follow)$('lines').scrollTop=$('lines').scrollHeight;
  }
  s.lines.forEach(l=>{const text=$('line-'+l.id)?.querySelector('.text');if(text&&text.textContent!==l.text)text.textContent=l.text;});
  $('partial').textContent=s.partial?'正在识别 · '+s.partial:'';
  if(lastRevision!==s.revision){renderCards(s);renderReviews(s);lastRevision=s.revision;}else{
    // Summary and job status may change independently of card/review revisions.
    const status=s.summary_status+'|'+s.summary;
    if($('summary').dataset.status!==status){renderReviews(s);$('summary').dataset.status=status;}
  }
  renderTutor();
}
async function tick(){if(fetching)return;fetching=true;try{const next=await api('/state');if(live&&next.session_id!==live.session_id&&!archive){resetView();toast('已连接到新的课堂。');}live=next;if(!archive)render(live);}catch{$('recordStatus').textContent='连接中断，正在重试';$('statusDot').className='dot error';}finally{fetching=false;}}
async function reviewFor(body,open){const d=await api('/review',body);await tick();if(open)openTutor(d.review.id);else toast('已加入待复习，原句已一起保存。');}
function openTutor(id){activeReview=id;lastMessageSignature='';$('askStatus').textContent='';$('question').value='';renderTutor();$('tutorDialog').showModal();}
async function watchJob(id,onProgress){
  while(true){const j=await api('/jobs?id='+encodeURIComponent(id));if(j.status==='done')return j.result;if(j.status==='error')throw new Error(j.error);onProgress?.();await new Promise(resolve=>setTimeout(resolve,1000));}
}
async function ask(question){
  if(askBusy||!question.trim())return;askBusy=true;$('askBtn').disabled=true;$('question').disabled=true;document.querySelectorAll('[data-question]').forEach(b=>b.disabled=true);
  $('askStatus').textContent='正在结合课堂原文解释…';
  try{const d=await api('/ask',{review_id:activeReview,question});await watchJob(d.job_id);$('question').value='';await tick();$('askStatus').textContent='解释已保存到复习记录';}
  catch(e){$('askStatus').textContent=e.message;}finally{askBusy=false;$('askBtn').disabled=false;$('question').disabled=false;document.querySelectorAll('[data-question]').forEach(b=>b.disabled=false);}
}
function rememberDraft(){if(!settings)return;drafts[draftProvider]={...drafts[draftProvider],base_url:$('baseUrl').value,model:$('model').value,api_key:$('apiKey').value};}
function showProvider(name){
  draftProvider=name;const p=drafts[name];$('baseUrl').value=p.base_url;$('model').value=p.model;$('apiKey').value=p.api_key||'';$('apiKey').placeholder=p.has_key?'已配置，留空保留原密钥':'填写此服务商的 API Key';$('glmPresets').hidden=name!=='glm';
  $('modelOptions').innerHTML=(name==='glm'?['glm-5.3','glm-5.3-Flash']:['deepseek-flash','deepseek-v4-pro']).map(m=>`<option value="${m}">`).join('');$('settingsStatus').textContent='';
}
async function openSettings(){settings=await api('/settings');drafts=structuredClone(settings.profiles);$('provider').value=settings.provider;showProvider(settings.provider);$('aiEnabled').checked=!!live?.llm_on;$('saveMedia').checked=!!live?.save_on;$('saveMedia').disabled=['stopped','finishing'].includes(live?.status);$('settingsDialog').showModal();}
function settingsBody(){rememberDraft();return{provider:draftProvider,...drafts[draftProvider],on:$('aiEnabled').checked};}
function applyFont(value){document.documentElement.style.setProperty('--fs',value);try{localStorage.setItem('lcReadingScale',value);}catch{}}
try{const v=localStorage.getItem('lcReadingScale')||'1';$('fontSize').value=['1','1.15','1.3'].includes(v)?v:'1';applyFont($('fontSize').value);}catch{}
async function finish(){const d=await api('/finish',{});selectTab('review');await tick();await watchJob(d.job_id);await tick();toast(live?.summary_status==='error'?'课堂已保存；AI 总结失败，可重试。':'本节课已保存。');}
document.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;
  if(b.dataset.close)$(b.dataset.close).close();
  if(b.dataset.tab)selectTab(b.dataset.tab);
  if(b.dataset.view)mobileView(b.dataset.view);
  if('jump' in b.dataset)jump(Number(b.dataset.jump));
  if(b.dataset.markLine)action(()=>reviewFor({line_id:Number(b.dataset.markLine)},false));
  if(b.dataset.tutor){const c=current().cards.find(x=>x.id===Number(b.dataset.tutor));if(archive)jump(c.line_id);else action(()=>reviewFor({card_id:c.id},true));}
  if(b.dataset.saveCard)action(()=>reviewFor({card_id:Number(b.dataset.saveCard)},false));
  if(b.dataset.review)openTutor(b.dataset.review);
  if(b.dataset.question)ask(b.dataset.question);
});
document.addEventListener('change',e=>{if(e.target.dataset.done)action(async()=>{await api('/review/update',{id:e.target.dataset.done,done:e.target.checked});await tick();});});
$('startBtn').onclick=()=>action(async()=>{await api('/start',{});toast('已开始录音，正在准备识别…');await tick();});
$('markBtn').onclick=()=>action(()=>reviewFor({},false));$('pauseBtn').onclick=()=>action(async()=>{await api(live.paused?'/resume':'/pause',{});await tick();});
$('finishBtn').onclick=()=>$('finishDialog').showModal();$('confirmFinish').onclick=()=>{$('finishDialog').close();action(finish);};$('summaryBtn').onclick=()=>action(finish);
$('followBtn').onclick=()=>setFollow(!follow);$('lines').addEventListener('wheel',e=>{if(e.deltaY<0)setFollow(false);},{passive:true});$('lines').addEventListener('touchstart',()=>setFollow(false),{passive:true});$('lines').addEventListener('keydown',e=>{if(['ArrowUp','PageUp','Home'].includes(e.key))setFollow(false);});
$('settingsBtn').onclick=()=>action(openSettings);$('provider').onchange=()=>{rememberDraft();showProvider($('provider').value);};
$('codingPreset').onclick=()=>{$('baseUrl').value='https://open.bigmodel.cn/api/coding/paas/v4';};$('standardPreset').onclick=()=>{$('baseUrl').value='https://open.bigmodel.cn/api/paas/v4';};
$('testBtn').onclick=async()=>{$('testBtn').disabled=true;$('saveSettings').disabled=true;$('settingsStatus').className='form-status';$('settingsStatus').textContent='正在测试连接…';try{const d=await api('/settings/test',settingsBody());await watchJob(d.job_id);$('settingsStatus').textContent='连接成功，当前接口和模型可正常响应。';}catch(e){$('settingsStatus').textContent=e.message;$('settingsStatus').className='form-status error';}finally{$('testBtn').disabled=false;$('saveSettings').disabled=false;}};
$('settingsForm').onsubmit=async e=>{e.preventDefault();$('saveSettings').disabled=true;try{await api('/settings',settingsBody());if(!$('saveMedia').disabled&&$('saveMedia').checked!==live.save_on)await api('/save',{on:$('saveMedia').checked});applyFont($('fontSize').value);$('apiKey').value='';drafts={};$('settingsDialog').close();await tick();toast('设置已保存。');}catch(err){$('settingsStatus').textContent=err.message;$('settingsStatus').className='form-status error';}finally{$('saveSettings').disabled=false;}};
$('settingsDialog').addEventListener('close',()=>{$('apiKey').value='';drafts={};settings=null;});
$('askForm').onsubmit=e=>{e.preventDefault();ask($('question').value);};$('sourceBtn').onclick=()=>{$('tutorDialog').close();jump(Number($('sourceBtn').dataset.line));};
$('historyBtn').onclick=()=>action(async()=>{const rows=await api('/sessions');$('historyList').innerHTML=rows.filter(r=>r.session_id!==live?.session_id).map(r=>`<button class="history-row" data-history="${r.file}">${esc(r.started_at)}<span>${r.lines} 段转写 · ${r.reviews} 条复习记录</span></button>`).join('')||'<div class="empty small"><p>暂无已保存的历史课堂。</p></div>';$('historyDialog').showModal();});
$('historyList').onclick=e=>{const b=e.target.closest('[data-history]');if(b)action(async()=>{archiveFile=b.dataset.history;archive=await api('/session?file='+encodeURIComponent(archiveFile));resetView();render(archive);$('historyDialog').close();selectTab('review');});};
$('backLive').onclick=()=>{archive=null;archiveFile='';resetView();render(live);selectTab('learn');};
setInterval(tick,1200);tick();
