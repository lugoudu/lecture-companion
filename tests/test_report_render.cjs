/* report.js 渲染与状态机回归（仿 test_reading_bridge.cjs 的 Node stub 模式）。
 * 重点守护 LC-004 修复区：孤立管道行不再死循环白屏；表格/标题/时间戳 span；
 * idle/error 态按钮随 archived/canGenerate 显隐。 */
const fs = require('fs'), vm = require('vm');

class Node {
  constructor(tag = 'div') { this.tag = tag; this.children = []; this.dataset = {}; this.listeners = {}; this.classList = { add() {}, remove() {} }; this.style = { setProperty() {} }; this.hidden = false; this.className = ''; this.textContent = ''; }
  appendChild(n) { if (n.parentNode) n.remove(); this.children.push(n); n.parentNode = this; return n; }
  remove() { if (this.parentNode) { this.parentNode.children = this.parentNode.children.filter(n => n !== this); this.parentNode = null; } }
  querySelector(s) { return this.children.find(n => s === '.' + n.className) || null; }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  set textContent(value) { this._text = value; this.children = []; }
  get textContent() { return this._text; }
}

const ids = ['docHead', 'docMeta', 'stateIdle', 'stateRunning', 'stateError', 'errorText',
  'doc', 'toast', 'retryBtn', 'generateBtn', 'runningLeave', 'runningProgress', 'prevLink', 'backLink'];
const nodes = {};
for (const id of ids) nodes[id] = new Node();
// 对照 report.html：stateIdle 内是 .state-title / .state-body 两个子节点。
nodes.stateIdle.appendChild(Object.assign(new Node(), { className: 'state-title' }));
nodes.stateIdle.appendChild(Object.assign(new Node(), { className: 'state-body' }));

const messages = [];
const context = {
  document: {
    getElementById: id => nodes[id] || null,
    createElement: t => new Node(t),
    documentElement: new Node(),
    body: new Node(),
  },
  window: {
    webkit: { messageHandlers: { lc: { postMessage: m => messages.push(m) } } },
    addEventListener() {},
  },
  location: { search: '' },
  console,
  setTimeout: () => 0,
  clearTimeout() {},
  URLSearchParams,
};
vm.createContext(context);
vm.runInContext(fs.readFileSync('static/reading/report.js', 'utf8'), context);
const lc = context.window.LC;
const assert = require('assert/strict');
const idleTitle = () => nodes.stateIdle.children.find(n => n.className === 'state-title');
const idleBody = () => nodes.stateIdle.children.find(n => n.className === 'state-body');

// ---- LC-004 回归：孤立管道行（表格头却无分隔行）必须按段落收掉并正常返回。
lc.setReport({ status: 'done', markdown: '| 孤立管道行 |', generated_at: '2026-10-25 10:00', model: 'demo' });
assert.ok(nodes.doc.innerHTML.includes('<p>| 孤立管道行 |</p>'));
lc.setReport({ status: 'done', markdown: '前文\n| 孤立管道 |\n后文' });
assert.ok(nodes.doc.innerHTML.includes('<p>前文 | 孤立管道 | 后文</p>'));
console.log('PASS: isolated pipe lines render as paragraphs and terminate (no infinite loop)');

// ---- 标题 / 表格 / 时间戳 span / meta
lc.setReport({ status: 'done', markdown: '# 高级机器学习\n\n回看 00:12 的定义。\n\n| 术语 | 解释 |\n|---|---|\n| 稀疏 | 多数为零 |',
  generated_at: '2026-10-25 10:00', model: 'demo' });
const html = nodes.doc.innerHTML;
assert.ok(html.includes('<h1>高级机器学习</h1>'));
assert.ok(html.includes('<span class="ts" data-t="00:12">00:12</span>'));
assert.ok(html.includes('<table><thead><tr><th>术语</th><th>解释</th></tr></thead><tbody><tr><td>稀疏</td><td>多数为零</td></tr></tbody></table>'));
assert.equal(nodes.docMeta.textContent, '生成于 2026-10-25 10:00 · demo');
assert.equal(nodes.doc.hidden, false);
console.log('PASS: heading, table, timestamp span and meta render');

// ---- 列表渲染（无序/有序）与 3 位分钟时间戳（两节连堂超 99 分钟的长课）
lc.setReport({ status: 'done', markdown: '## 值得回看的位置\n- 00:12 稀疏特征的定义\n- 100:05 连堂后半段\n' });
const listHtml = nodes.doc.innerHTML;
assert.ok(listHtml.includes('<ul><li><span class="ts" data-t="00:12">00:12</span> 稀疏特征的定义</li>' +
  '<li><span class="ts" data-t="100:05">100:05</span> 连堂后半段</li></ul>'), listHtml);
lc.setReport({ status: 'done', markdown: '### 1. 长课知识点（100:05）\n讲解正文。\n\n1. 第一步\n2. 第二步' });
const longHtml = nodes.doc.innerHTML;
assert.ok(longHtml.includes('<h3>1. 长课知识点（<span class="ts" data-t="100:05">100:05</span>）</h3>'), longHtml);
assert.ok(longHtml.includes('<ol><li>第一步</li><li>第二步</li></ol>'), longHtml);
console.log('PASS: bullet/ordered lists render; 3-digit minute timestamps get spans');

// ---- 时间戳点击 → jumpToTime 意图
nodes.doc.listeners.click({ target: { closest: s => (s === '.ts' ? { dataset: { t: '00:12' } } : null) } });
const jump = messages.at(-1);
assert.equal(jump.type, 'intent');
assert.equal(jump.name, 'jumpToTime');
assert.equal(jump.t, '00:12');
console.log('PASS: timestamp click posts jumpToTime');

// ---- idle 态按钮随 archived/canGenerate 显隐
lc.setReport({ status: 'idle', archived: false });
assert.equal(nodes.generateBtn.hidden, false);
assert.equal(nodes.retryBtn.hidden, false);
assert.equal(idleTitle().textContent, '还没有课后报告');
lc.setReport({ status: 'idle', archived: true, canGenerate: false });
assert.equal(nodes.generateBtn.hidden, true);
assert.equal(nodes.retryBtn.hidden, true);
assert.equal(idleTitle().textContent, '这节课堂没有保存报告');
assert.equal(idleBody().textContent, '历史课堂的报告只能查看，不能重新生成。');
lc.setReport({ status: 'idle', archived: true, canGenerate: true });
assert.equal(nodes.generateBtn.hidden, false);
assert.equal(nodes.retryBtn.hidden, false);
assert.equal(idleTitle().textContent, '还没有课后报告');
console.log('PASS: idle buttons follow archived/canGenerate');

// ---- error 态沿用当前目标的能力；running 态隐藏正文
lc.setReport({ status: 'error', error: '模型调用超时', archived: true, canGenerate: false });
assert.equal(nodes.stateError.hidden, false);
assert.equal(nodes.errorText.textContent, '模型调用超时');
assert.equal(nodes.retryBtn.hidden, true);
lc.setReport({ status: 'error', error: '再次失败', archived: false });
assert.equal(nodes.retryBtn.hidden, false);
lc.setReport({ status: 'running' });
assert.equal(nodes.stateRunning.hidden, false);
assert.equal(nodes.doc.hidden, true);
console.log('PASS: error retry capability and running state visibility');

// ---- ①失败态保留并展示上次报告正文：渲染 + 链接在错误提示与正文间切换
const prevMd = '# 上次报告\n\n回看 00:12 的定义。';
lc.setReport({ status: 'error', error: '模型调用超时，请重试', markdown: prevMd, generated_at: '2026-10-23 11:02', model: 'demo' });
assert.equal(nodes.stateError.hidden, false);
assert.equal(nodes.errorText.textContent, '模型调用超时，请重试');
assert.equal(nodes.prevLink.hidden, false, '有上次正文必须给出查看入口');
assert.ok(nodes.doc.innerHTML.includes('<h1>上次报告</h1>'), '错误态也要渲染上次正文');
assert.ok(nodes.doc.innerHTML.includes('<span class="ts" data-t="00:12">00:12</span>'));
assert.equal(nodes.doc.hidden, true, '默认停留在错误提示视图');
// 切到上次正文 → 回到错误提示，链接文案随视图变化
nodes.prevLink.listeners.click();
assert.equal(nodes.doc.hidden, false, '切换后显示上次正文');
assert.equal(nodes.stateError.hidden, true);
assert.equal(nodes.docHead.hidden, false);
assert.equal(nodes.docMeta.textContent, '生成于 2026-10-23 11:02 · demo');
assert.equal(nodes.backLink.hidden, false);
nodes.backLink.listeners.click();
assert.equal(nodes.stateError.hidden, false, '返回错误提示视图');
assert.equal(nodes.doc.hidden, true);
assert.equal(nodes.backLink.hidden, true);
assert.equal(nodes.prevLink.textContent, '查看上次报告');
console.log('PASS: error state renders previous report and toggles between views');

// 首次生成即失败（没有上次正文）时不出入口，也不渲染空正文
lc.setReport({ status: 'error', error: '本节暂无转写，无法生成课后报告。' });
assert.equal(nodes.prevLink.hidden, true);
assert.equal(nodes.stateError.hidden, false);
assert.equal(nodes.doc.hidden, true);
console.log('PASS: error without previous markdown hides the toggle');

// ---- ②生成中显示真实分段进度；无进度退回通用文案
// 先回归视觉验证发现的残留 bug：错误正文视图切到 running/done 后 backLink 必须收起。
lc.setReport({ status: 'error', error: '再次失败', markdown: prevMd });
nodes.prevLink.listeners.click();
assert.equal(nodes.backLink.hidden, false);
lc.setReport({ status: 'running' });
assert.equal(nodes.backLink.hidden, true, 'running 态不得残留返回链接');
lc.setReport({ status: 'error', error: '再次失败', markdown: prevMd });
nodes.prevLink.listeners.click();
lc.setReport({ status: 'done', markdown: '# 新报告' });
assert.equal(nodes.backLink.hidden, true, 'done 态不得残留返回链接');
lc.setReport({ status: 'running', progress: { done: 2, total: 5 } });
assert.ok(nodes.runningProgress.textContent.includes('已完成 2/5 段'), nodes.runningProgress.textContent);
lc.setReport({ status: 'running', progress: { done: 5, total: 5 } });
assert.ok(nodes.runningProgress.textContent.includes('已完成 5/5 段'));
lc.setReport({ status: 'running' });
assert.equal(nodes.runningProgress.textContent, '按知识点分段归纳，长课堂需要一两分钟。', '无 progress 时用通用文案');
console.log('PASS: running shows segment progress with graceful fallback');

// ---- 生成/重试按钮发出 generateReport 意图并进入 running
nodes.generateBtn.listeners.click();
assert.equal(messages.at(-1).name, 'generateReport');
assert.equal(nodes.stateRunning.hidden, false);
nodes.retryBtn.listeners.click();
assert.equal(messages.at(-1).name, 'generateReport');
console.log('PASS: generate/retry buttons post generateReport');
