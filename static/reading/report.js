/* 课后报告 · 渲染与状态机
 * 原生 → 网页：LC.setReport({markdown, status, generated_at, model, error})
 * 网页 → 原生：{type:'intent', name:'generateReport'|'jumpToTime', ...}
 * 网页不发 HTTP；状态由原生推送。
 */
(function () {
  'use strict';

  var handlers = (window.webkit && window.webkit.messageHandlers) || {};
  var bridge = handlers.lc || null;

  var el = {
    head: document.getElementById('docHead'),
    meta: document.getElementById('docMeta'),
    idle: document.getElementById('stateIdle'),
    running: document.getElementById('stateRunning'),
    runningProgress: document.getElementById('runningProgress'),
    error: document.getElementById('stateError'),
    errorText: document.getElementById('errorText'),
    prevLink: document.getElementById('prevLink'),
    backLink: document.getElementById('backLink'),
    doc: document.getElementById('doc'),
    toast: document.getElementById('toast')
  };

  var toastTimer = null;
  // 错误态的两个视图：'error'（提示 + 重试）或 'doc'（上次成功正文）。
  var errorView = 'error';

  function post(payload) {
    if (bridge) { try { bridge.postMessage(payload); return; } catch (e) { console.warn(e); } }
    console.log('[report mock]', payload);
    toast('（浏览器预览）' + (payload.name || payload.type));
  }

  function toast(text) {
    el.toast.textContent = text;
    el.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.toast.hidden = true; }, 2200);
  }

  // ---------------------------------------------------------------- markdown

  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  function inline(text) {
    var s = esc(text);
    s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/`([^`]+)`/g, '<code>$1</code>');
    // 时间戳 → 可点击片段；分钟允许 3 位（两节连堂超 99 分钟的课堂，fmt_elapsed 输出 100:05）。
    s = s.replace(/(^|[\s（(])(\d{1,3}:\d{2})(?=[\s）)，。、]|$)/g,
      function (m, pre, t) { return pre + '<span class="ts" data-t="' + t + '">' + t + '</span>'; });
    return s;
  }

  function render(md) {
    var lines = String(md || '').split(/\r?\n/);
    var out = [], i = 0, list = null;

    function flushList() {
      if (!list) return;
      out.push('<' + list.tag + '>' + list.items.map(function (t) { return '<li>' + t + '</li>'; }).join('') + '</' + list.tag + '>');
      list = null;
    }

    while (i < lines.length) {
      var line = lines[i];

      if (/^\s*$/.test(line)) { flushList(); i++; continue; }

      var h = line.match(/^(#{1,3})\s+(.*)$/);
      if (h) {
        flushList();
        var lvl = h[1].length;
        out.push('<h' + lvl + '>' + inline(h[2]) + '</h' + lvl + '>');
        i++; continue;
      }

      if (/^\s*\|.*\|\s*$/.test(line) && /^\s*\|[\s:|-]+\|?\s*$/.test(lines[i + 1] || '')) {
        flushList();
        var head = line.split('|').slice(1, -1).map(function (c) { return c.trim(); });
        i += 2;
        var rows = [];
        while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) {
          rows.push(lines[i].split('|').slice(1, -1).map(function (c) { return c.trim(); }));
          i++;
        }
        out.push('<table><thead><tr>' + head.map(function (c) { return '<th>' + inline(c) + '</th>'; }).join('') +
          '</tr></thead><tbody>' + rows.map(function (r) {
            return '<tr>' + r.map(function (c) { return '<td>' + inline(c) + '</td>'; }).join('') + '</tr>';
          }).join('') + '</tbody></table>');
        continue;
      }

      if (/^\s*([-*]|\d+\.)\s+/.test(line)) {
        var ordered = /^\s*\d+\.\s+/.test(line);
        if (!list || list.ordered !== ordered) {
          flushList();
          list = { ordered: ordered, tag: ordered ? 'ol' : 'ul', items: [] };
        }
        list.items.push(inline(line.replace(/^\s*(?:[-*]|\d+\.)\s+/, '')));
        i++; continue;
      }

      if (/^>\s?/.test(line)) {
        flushList();
        var quote = [];
        while (i < lines.length && /^>\s?/.test(lines[i])) { quote.push(lines[i].replace(/^>\s?/, '')); i++; }
        out.push('<blockquote>' + quote.map(inline).join('<br>') + '</blockquote>');
        continue;
      }

      if (/^\s*---+?\s*$/.test(line)) { flushList(); out.push('<hr>'); i++; continue; }

      flushList();
      var para = [];
      // 表格块已在上面整块消费；走到这里的 | 行是孤立文本，按段落收掉，
      // 否则外层 i 永不前进（曾有孤立管道行导致渲染死循环白屏）。
      while (i < lines.length && !/^\s*$/.test(lines[i]) && !/^(#{1,3})\s/.test(lines[i]) &&
             !/^\s*([-*]|\d+\.)\s+/.test(lines[i]) && !/^>/.test(lines[i])) {
        para.push(lines[i]); i++;
      }
      out.push('<p>' + inline(para.join(' ')) + '</p>');
    }
    flushList();
    return out.join('\n');
  }

  // ---------------------------------------------------------------- 状态

  function show(which) {
    el.idle.hidden = which !== 'idle';
    el.running.hidden = which !== 'running';
    el.error.hidden = which !== 'error';
    el.doc.hidden = which !== 'done';
    el.head.hidden = which !== 'done';
  }

  function setReport(report) {
    report = report || {};
    var status = report.status || (report.markdown ? 'done' : 'idle');
    errorView = 'error'; // 新载荷一律从错误提示视图进入，切换只在同一错误态内有效
    // backLink 位于两个状态块之外，任何非错误态都必须显式收起，
    // 否则“错误正文视图 → running/done”会把它残留在页面上。
    el.backLink.hidden = true;
    if (status === 'done' && report.markdown) {
      var meta = [];
      if (report.generated_at) meta.push('生成于 ' + report.generated_at);
      if (report.model) meta.push(report.model);
      el.meta.textContent = meta.join(' · ');
      try {
        el.doc.innerHTML = render(report.markdown);
      } catch (err) {
        el.doc.innerHTML = '<p style="color:#a8523c">渲染失败：' + esc(String(err)) + '</p>';
      }
      show('done');
      return;
    }
    if (status === 'running') {
      // 分段进度由原生轮询 /jobs 透传（progress.done/total）；旧后端或刚受理时
      // 没有 progress，退回通用文案。GET /report 不带进度，离开再回来同样是通用文案。
      // awaitJob 串行轮询（700ms），progress 按到达顺序展示即可。
      var pr = report.progress;
      el.runningProgress.textContent = (pr && pr.total > 0)
        ? '已完成 ' + pr.done + '/' + pr.total + ' 段，长课堂需要一两分钟。'
        : '按知识点分段归纳，长课堂需要一两分钟。';
      show('running');
      return;
    }
    if (status === 'error') {
      el.errorText.textContent = report.error || '未知错误';
      // 重试按钮与生成按钮同一能力判断，避免 error 态沿用上一目标的权限。
      var retryCanGen = !report.archived || !!report.canGenerate;
      document.getElementById('retryBtn').hidden = !retryCanGen;
      // 失败时后端保留了上次成功的正文（live/归档两路径都保留）：渲染出来供切换，
      // 没有上次正文（首次生成即失败）就不给入口。
      var prev = report.markdown && String(report.markdown).trim();
      el.prevLink.hidden = !prev;
      if (prev) {
        var prevMeta = [];
        if (report.generated_at) prevMeta.push('生成于 ' + report.generated_at);
        if (report.model) prevMeta.push(report.model);
        el.meta.textContent = prevMeta.join(' · ');
        try {
          el.doc.innerHTML = render(report.markdown);
        } catch (err) {
          el.doc.innerHTML = '<p style="color:#a8523c">渲染失败：' + esc(String(err)) + '</p>';
        }
      }
      showErrorView('error');
      return;
    }
    // 历史课堂：后端支持生成就给按钮，否则说明只读
    var canGen = !report.archived || !!report.canGenerate;
    document.getElementById('retryBtn').hidden = !canGen;
    document.getElementById('generateBtn').hidden = !canGen;
    el.idle.querySelector('.state-title').textContent =
      canGen ? '还没有课后报告' : '这节课堂没有保存报告';
    el.idle.querySelector('.state-body').textContent =
      canGen ? '根据这节课的转写稿整理知识点，生成后可在此阅读。'
             : '历史课堂的报告只能查看，不能重新生成。';
    show('idle');
  }

  // 错误态视图切换：提示（重试）与上次正文之间来回，链接随所在视图换文案。
  function showErrorView(view) {
    errorView = view;
    var hasDoc = view === 'doc' && !!el.doc.innerHTML;
    el.error.hidden = view !== 'error';
    el.doc.hidden = !hasDoc;
    el.head.hidden = !hasDoc;
    el.backLink.hidden = !hasDoc;
    el.prevLink.textContent = view === 'error' ? '查看上次报告' : '返回错误提示';
  }

  // 时间戳点击 → 让原生跳到原文
  el.doc.addEventListener('click', function (event) {
    var ts = event.target.closest('.ts');
    if (ts) post({ type: 'intent', name: 'jumpToTime', t: ts.dataset.t });
  });

  document.getElementById('generateBtn').addEventListener('click', function () {
    post({ type: 'intent', name: 'generateReport' });
    setReport({ status: 'running' });
  });
  document.getElementById('retryBtn').addEventListener('click', function () {
    post({ type: 'intent', name: 'generateReport' });
    setReport({ status: 'running' });
  });
  document.getElementById('runningLeave').addEventListener('click', function () {
    post({ type: 'intent', name: 'leaveReport' });
  });
  // 错误态：在错误提示与上次成功正文之间切换
  el.prevLink.addEventListener('click', function () { showErrorView('doc'); });
  el.backLink.addEventListener('click', function () { showErrorView('error'); });

  window.LC = {
    setReport: setReport,
    setTheme: function (t) { document.body.dataset.theme = t === 'dark' ? 'dark' : 'light'; },
    setFontScale: function (v) {
      var n = Number(v);
      if (isFinite(n) && n > 0) document.documentElement.style.setProperty('--font-scale', String(n));
    }
  };

  // ---------------------------------------------------------------- 浏览器预览

  var q = new URLSearchParams(location.search);
  if (q.has('mock')) {
    var demo = [
      '# 高级机器学习 · 2026-10-23',
      '',
      '## 本讲概览',
      '这一讲从稀疏特征出发，解释了为什么现实数据里大量特征取值为零，并由此引出特征叠加假说：',
      '模型之所以仍然有效，是因为许多弱特征线性叠加后足以形成判别力。随后老师用 ReLU 与正则化说明这条假说在训练中的体现。',
      '',
      '## 知识点',
      '### 1. 稀疏特征与特征叠加假说（00:12）',
      '**是什么**：稀疏特征指一行样本里绝大多数维度为零的特征表示，例如 one-hot 编码的类别特征。',
      '**为什么重要**：它决定了模型必须能从少量非零维度中提取信号，也解释了为什么线性模型在高维稀疏数据上仍然有效。',
      '**老师举的例子**：推荐系统里用户只交互过几十个物品，但物品库有上百万个，向量因此极度稀疏。',
      '',
      '### 2. ReLU 的作用（01:45）',
      'ReLU 把负值截断为零，使网络输出具备稀疏性，同时在正区间保持梯度为常数，缓解梯度消失。',
      '老师强调它并非“让模型更强”，而是让优化过程更稳定。',
      '',
      '## 术语表',
      '| 术语 | 一句话解释 |',
      '|---|---|',
      '| 稀疏特征 | 绝大多数维度为零的表示 |',
      '| 特征叠加 | 多个弱特征线性组合后形成判别力 |',
      '',
      '## 值得回看的位置',
      '- 00:12 稀疏特征的定义',
      '- 01:45 ReLU 与训练稳定性'
    ].join('\n');
    var state = q.get('state') || 'done';
    var archived = q.has('archived');
    var canGen = q.has('cangen');
    setTimeout(function () {
      if (state === 'running') {
        var p = q.has('progress') ? q.get('progress').split('/') : null;
        setReport({ status: 'running', progress: p ? { done: +p[0], total: +p[1] } : undefined });
      }
      else if (state === 'idle') setReport({ status: 'idle', archived: archived, canGenerate: archived ? canGen : true });
      else if (state === 'error') setReport({ status: 'error', error: '模型调用超时，请重试', markdown: demo, generated_at: '2026-10-23 11:02', model: 'deepseek-flash' });
      else if (archived) setReport({ status: 'idle', archived: true });
      else setReport({ status: 'done', markdown: demo, generated_at: '2026-10-23 11:02', model: 'deepseek-flash' });
    }, 250);
  } else {
    setReport({ status: 'idle' });
  }

  post({ type: 'ready' });
})();
