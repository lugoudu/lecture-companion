/* 课堂伴侣 · 阅读页桥接（v1）
 *
 * 方向一：原生 → 网页，调用 window.LC.*（见文件末尾的 API 表）
 * 方向二：网页 → 原生，window.webkit.messageHandlers.lc.postMessage(...)
 *
 * 网页仅请求录音媒体：状态由原生端轮询 /api/v1/state 后推过来，
 * 保证全局只有一份轮询、一份状态存储。
 */
(function () {
  'use strict';

  var PROTOCOL_VERSION = 1;

  var handlers = (window.webkit && window.webkit.messageHandlers) || {};
  var nativeBridge = handlers.lc || null;

  var el = {
    cards: document.getElementById('cards'),
    cardsEmpty: document.getElementById('cardsEmpty'),
    conceptCount: document.getElementById('conceptCount'),
    lines: document.getElementById('lines'),
    linesEmpty: document.getElementById('linesEmpty'),
    partial: document.getElementById('partial'),
    followBtn: document.getElementById('followBtn'),
    toast: document.getElementById('toast')
  };

  var lines = new Map();     // id -> {data, node}
  var cards = new Map();     // id -> {data, node}
  var follow = true;
  var readOnly = false;
  var toastTimer = null;
  var lessonState = {};
  var lessonNotes = [];
  var markedLines = new Set(); // 已带未完成复习项（标记疑问）的行 id
  var editor = null;
  var requests = new Map();
  var requestSequence = 0;
  var noteFooter = document.createElement('div');
  noteFooter.className = 'note-footer';
  el.lines.appendChild(noteFooter);
  var player = document.getElementById('audioPlayer');
  var playerLabel = document.getElementById('audioLabel');
  var recordingPicker = document.getElementById('recordingPicker');
  var playback = [], playbackIndex = 0, playbackGeneration = 0;
  var recordingSignature = '';

  function button(label, action) {
    var b = document.createElement('button');
    b.type = 'button'; b.className = 'link'; b.textContent = label;
    b.addEventListener('click', action); return b;
  }
  // 笔记与文本编辑同一门槛：录音中、暂停、开课前均可写，课堂结束（stopped）只读。
  function editable() { return !readOnly && lessonState.status !== 'stopped'; }
  function request(name, payload, complete) {
    var id = String(++requestSequence);
    requests.set(id, complete || function () {});
    payload = Object.assign({}, payload, {requestId: id});
    intent(name, payload);
  }
  function closeEditor() {
    if (!editor) return;
    var old = editor; editor = null;
    old.box.remove();
    if (old.lineId != null) {
      var entry = lines.get(old.lineId);
      if (entry) entry.node.querySelector('.text').textContent = entry.data.text;
    }
    refreshActions(); renderNotes();
  }
  function beginEditor(parent, value, name, payload, lineId) {
    if (editor) { toast('请先保存或取消当前编辑'); return; }
    setFollow(false);
    var box = document.createElement('div'); box.className = 'inline-editor';
    var input = document.createElement('textarea'); input.value = value;
    input.rows = 4; input.setAttribute('aria-label', name === 'editLine' ? '编辑转写' : '编辑笔记');
    var controls = document.createElement('div'); controls.className = 'edit-actions';
    var hint = document.createElement('span'); hint.className = 'meta'; hint.textContent = 'Enter 保存 · Shift+Enter 换行';
    var save = button('保存', submit), cancel = button('取消', closeEditor);
    controls.appendChild(save); controls.appendChild(cancel); controls.appendChild(hint);
    box.appendChild(input); box.appendChild(controls); parent.appendChild(box);
    editor = {box:box, lineId:lineId, pending:false}; input.focus();
    function submit() {
      if (!editor || editor.pending) return;
      if (!input.value.trim()) { toast('内容不能为空'); return; }
      editor.pending = true; save.disabled = true; cancel.disabled = true; input.disabled = true;
      request(name, Object.assign({}, payload, {text:input.value}), function(error) {
        if (!editor || editor.box !== box) return;
        editor.pending = false; save.disabled = false; cancel.disabled = false; input.disabled = false;
        if (error) { toast(error); input.focus(); } else closeEditor();
      });
    }
    input.addEventListener('keydown', function(event) {
      if (event.isComposing) return;
      if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); submit(); }
      if (event.key === 'Escape' && !editor.pending) closeEditor();
    });
  }
  function lineActions(entry, nextId) {
    var previous = entry.node.querySelector('.edit-actions'); if (previous) previous.remove();
    var data = entry.data, bar = document.createElement('div'); bar.className = 'edit-actions';
    if (editable()) {
      bar.appendChild(button('编辑', function () { beginEditor(entry.node, entry.data.text, 'editLine', {lineId:data.id}, data.id); }));
      // 下一段按显示行序取真实后继：合并产生编号空洞后仍能继续合并（LC-009）。
      var next = nextId != null && lines.get(nextId);
      if (!data.provisional && next && !next.data.provisional) {
        bar.appendChild(button('合并下一段', function () {
          if (editor) { toast('请先保存或取消当前编辑'); return; }
          request('mergeLines', {lineIds:[data.id, nextId]}, function(error) { if (error) toast(error); });
        }));
      }
      if ((data.revisions || []).length) bar.appendChild(button('撤销文字修改', function () {
        if (editor) { toast('请先保存或取消当前编辑'); return; }
        request('undoLine', {lineId:data.id}, function(error) { if (error) toast(error); });
      }));
      bar.appendChild(button('添加笔记', function () { beginEditor(entry.node, '', 'addNote', {lineId:data.id}, data.id); }));
    }
    if (data.locked) {
      var badge = document.createElement('span'); badge.className = 'meta'; badge.textContent = '已改';
      badge.title = '首次识别：' + (data.first_pass_text || ''); bar.appendChild(badge);
    }
    entry.node.appendChild(bar);
  }
  function refreshActions() {
    // 一次遍历建立 id→后继 id 映射（Map 迭代序即行序），避免每行全表扫描。
    var previousId = null, nextOf = {};
    lines.forEach(function(entry) {
      if (previousId !== null) nextOf[previousId] = entry.data.id;
      previousId = entry.data.id;
    });
    lines.forEach(function(entry) {
      if (!editor || editor.lineId !== entry.data.id) lineActions(entry, nextOf[entry.data.id]);
    });
  }
  function renderNotes() {
    disarmNoteDelete(); // 重挂笔记节点前先清掉两段式删除的待确认状态，避免指向已脱离文档的按钮
    if (editor) return;
    lines.forEach(function(entry) {
      var previous = entry.node.querySelector('.line-notes'); if (previous) previous.remove();
      var box = document.createElement('div'); box.className = 'line-notes';
      lessonNotes.filter(function(n) { return n.line_id === entry.data.id; }).forEach(function(n) { box.appendChild(noteNode(n)); });
      entry.node.appendChild(box);
    });
    noteFooter.textContent = '';
    lessonNotes.filter(function(n) { return n.line_id == null; }).forEach(function(n) { noteFooter.appendChild(noteNode(n)); });
    if (editable()) noteFooter.appendChild(button('添加整节课笔记', function () { beginEditor(noteFooter, '', 'addNote', {}, null); }));
  }
  // 两段式删除：全页共享一份待确认状态，先后点两条笔记不会同时停在「确认删除？」
  var noteDeleteArmed = null; // {id, button, timer}
  function disarmNoteDelete() {
    if (!noteDeleteArmed) return;
    clearTimeout(noteDeleteArmed.timer);
    if (noteDeleteArmed.button) noteDeleteArmed.button.textContent = '删除';
    noteDeleteArmed = null;
  }
  function noteNode(note) {
    var node = document.createElement('div'); node.className = 'lesson-note';
    var text = document.createElement('p'); text.textContent = '笔记：' + note.text; node.appendChild(text);
    if (editable()) {
      node.appendChild(button('编辑', function () { beginEditor(node, note.text, 'updateNote', {id:note.id}, note.line_id); }));
      var remove = button('删除', function () {
        if (editor) { toast('请先保存或取消当前编辑'); return; }
        if (!noteDeleteArmed || noteDeleteArmed.id !== note.id) {
          disarmNoteDelete();
          remove.textContent = '确认删除？';
          noteDeleteArmed = {id: note.id, button: remove, timer: setTimeout(disarmNoteDelete, 3000)};
          return;
        }
        disarmNoteDelete();
        request('deleteNote', {id: note.id}, function(error) { if (error) toast(error); });
      });
      remove.addEventListener('blur', function () { if (noteDeleteArmed && noteDeleteArmed.id === note.id) disarmNoteDelete(); });
      node.appendChild(remove);
    }
    return node;
  }
  function playSpan(index) {
    if (!player || !playback[index]) return;
    playbackIndex = index;
    var span = playback[index], generation = ++playbackGeneration;
    player.hidden = false; playerLabel.textContent = (span.approximate ? '约 ' : '') + '回放原录音';
    player.onloadedmetadata = function () {
      if (generation !== playbackGeneration) return;
      player.currentTime = span.start;
      player.play().catch(function () { toast('未能播放录音，请点击播放按钮重试'); });
    };
    player.src = span.url; player.load();
  }
  function playLine(id) {
    if (!readOnly && lessonState.started && !lessonState.paused && lessonState.status !== 'stopped') { toast('请先暂停转写，再回放录音'); return; }
    var entry = lines.get(id);
    playback = ((entry && entry.data.audio) || []).filter(function(a) { return a.url && a.end > a.start; });
    if (!playback.length) { toast('这段没有对应录音；旧课堂可从录音列表手动查找'); return; }
    setFollow(false); playSpan(0);
  }
  if (player) {
    player.addEventListener('timeupdate', function () {
      var span = playback[playbackIndex];
      if (span && player.currentTime >= span.end) {
        player.pause(); if (playbackIndex + 1 < playback.length) playSpan(playbackIndex+1);
      }
    });
    player.addEventListener('ended', function () { if (player.ended && playbackIndex + 1 < playback.length) playSpan(playbackIndex+1); });
    player.addEventListener('error', function () { toast('录音暂时不可播放，请在结束课堂后重试'); });
  }
  if (recordingPicker) recordingPicker.addEventListener('change', function () {
    if (!recordingPicker.value) return;
    playback = []; ++playbackGeneration; player.onloadedmetadata = null;
    player.hidden = false; playerLabel.textContent = '完整录音'; player.src = recordingPicker.value;
    player.play().catch(function () { toast('请点击播放按钮重试'); });
  });

  // ---------------------------------------------------------------- 基础

  function post(payload) {
    payload.v = PROTOCOL_VERSION;
    if (nativeBridge) {
      try {
        nativeBridge.postMessage(payload);
        return true;
      } catch (error) {
        console.warn('bridge failed', error);
      }
    }
    console.log('[mock bridge]', payload);
    return false;
  }

  function toast(text) {
    el.toast.textContent = text;
    el.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.toast.hidden = true; }, 2600);
  }

  function intent(name, data) {
    var payload = { type: 'intent', name: name };
    if (data) {
      for (var key in data) {
        if (Object.prototype.hasOwnProperty.call(data, key)) payload[key] = data[key];
      }
    }
    post(payload);
  }

  function setEmpty(container, emptyNode, isEmpty) {
    if (emptyNode) emptyNode.hidden = !isEmpty;
    if (!isEmpty && emptyNode && emptyNode.parentNode === container) {
      emptyNode.remove();
    }
  }

  // ---------------------------------------------------------------- 概念卡片

  function renderCard(card) {
    var node = document.createElement('article');
    node.className = 'card';
    node.dataset.id = String(card.id);

    var top = document.createElement('div');
    top.className = 'card-top';
    var title = document.createElement('h2');
    title.textContent = card.term || '';
    var source = document.createElement('span');
    source.className = 'source';
    source.textContent = card.src === 'llm' ? 'AI 解释' : '课程词典';
    top.appendChild(title);
    top.appendChild(source);
    node.appendChild(top);

    if (card.ex) {
      var ex = document.createElement('p');
      ex.className = 'ex';
      ex.textContent = card.ex;
      node.appendChild(ex);
    }
    if (card.context) {
      var context = document.createElement('p');
      context.className = 'context';
      context.textContent = card.context;
      node.appendChild(context);
    }

    var actions = document.createElement('div');
    actions.className = 'card-actions';
    var ask = document.createElement('button');
    ask.type = 'button';
    ask.className = 'link';
    ask.textContent = '追问 ↗';
    ask.addEventListener('click', function () {
      if (!readOnly) intent('ask', { cardId: card.id });
    });
    if (!readOnly) actions.appendChild(ask);
    if (card.line_id) {
      var where = document.createElement('button');
      where.type = 'button';
      where.className = 'link';
      where.textContent = (card.t || '') + ' 原句';
      where.addEventListener('click', function () { scrollToLine(card.line_id); });
      actions.appendChild(where);
    }
    node.appendChild(actions);
    return node;
  }

  function setCards(list) {
    // 真实数据到达时先撤掉首屏空态，否则会残留在卡片下方
    if (list.length > 0) {
      var placeholder = document.getElementById('cardsEmpty');
      if (placeholder) placeholder.remove();
    }
    var seen = new Set();
    list.forEach(function (card, index) {
      var id = String(card.id);
      seen.add(id);
      var entry = cards.get(id);
      if (!entry) {
        var node = renderCard(card);
        cards.set(id, { data: card, node: node });
        if (el.cards.children[index]) {
          el.cards.insertBefore(node, el.cards.children[index]);
        } else {
          el.cards.appendChild(node);
        }
        return;
      }
      // 已存在：内容变了才重建，避免整列闪烁
      if (JSON.stringify(entry.data) !== JSON.stringify(card)) {
        var fresh = renderCard(card);
        entry.node.replaceWith(fresh);
        cards.set(id, { data: card, node: fresh });
      }
    });
    cards.forEach(function (entry, id) {
      if (!seen.has(id)) {
        entry.node.remove();
        cards.delete(id);
      }
    });
    var isEmpty = list.length === 0;
    if (isEmpty && !el.cards.querySelector('.empty')) {
      var empty = document.createElement('div');
      empty.className = 'empty';
      empty.innerHTML = '<p class="empty-title">等待知识点</p>' +
        '<p class="empty-hint">讲到新概念时，解释会自动出现在这里</p>';
      el.cards.appendChild(empty);
    }
    el.conceptCount.textContent = isEmpty ? '概念提示' : ('本节 ' + list.length + ' 个概念');
  }

  // ---------------------------------------------------------------- 转写

  /** 标记按钮的已标记态：常显且文案区分，让“标记成功了吗”在阅读页内即有回音 */
  function refreshMark(markBtn, id) {
    var marked = markedLines.has(id);
    markBtn.textContent = marked ? '已标记疑问' : '标记疑问';
    markBtn.title = marked ? '已生成复习项；仍可再次标记' : '';
    if (marked) markBtn.classList.add('marked'); else markBtn.classList.remove('marked');
  }

  function renderLine(line) {
    var node = document.createElement('div');
    node.className = 'line';
    node.id = 'line-' + line.id;
    node.dataset.id = String(line.id);

    var head = document.createElement('div');
    head.className = 'line-head';
    var time = document.createElement('span');
    time.className = 'time';
    time.textContent = line.t || '';
    var mark = document.createElement('button');
    mark.type = 'button';
    mark.className = 'mark-btn';
    refreshMark(mark, line.id);
    mark.addEventListener('click', function () {
      if (!readOnly) intent('mark', { lineId: line.id });
    });
    head.appendChild(time);
    if (!readOnly) head.appendChild(mark);

    var text = document.createElement('p');
    text.className = 'text';
    text.textContent = line.text || '';

    node.appendChild(head);
    node.appendChild(text);
    if ((line.audio || []).some(function(a) { return a.url; })) {
      time.textContent += line.audio.some(function(a) { return a.approximate; }) ? ' · 约 ▶' : ' · ▶';
      time.title = '点击回放这一段';
    }
    time.addEventListener('click', function () { playLine(line.id); });
    var clickTimer;
    text.addEventListener('click', function () {
      clearTimeout(clickTimer);
      clickTimer = setTimeout(function () {
        if (!editor && (!window.getSelection || !String(window.getSelection()))) playLine(line.id);
      }, 250);
    });
    text.addEventListener('dblclick', function () {
      clearTimeout(clickTimer);
      if (editable()) { var entry = lines.get(line.id); beginEditor(node, entry.data.text, 'editLine', {lineId:line.id}, line.id); }
    });
    return node;
  }

  function appendLines(list) {
    var added = 0;
    list.forEach(function (line) {
      var previous = lines.get(line.id);
      if (previous) {
        previous.data = line;
        if (!editor || editor.lineId !== line.id) previous.node.querySelector('.text').textContent = line.text;
        return;
      }
      var node = renderLine(line);
      lines.set(line.id, { data: line, node: node, mark: node.querySelector('.mark-btn') });
      el.lines.insertBefore(node, noteFooter);
      added += 1;
    });
    if (added > 0) {
      var empty = el.lines.querySelector('.empty');
      if (empty) empty.remove();
      if (follow) el.lines.scrollTop = el.lines.scrollHeight;
    }
    refreshActions(); renderNotes();
    return added;
  }

  /** 第二遍改写：同 ID 覆盖文本，复用原节点，不打断滚动与选择 */
  function updateLines(list) {
    var existing = list.filter(function(line) { return lines.has(line.id); });
    appendLines(existing); return existing.length;
  }

  function setFollow(on) {
    follow = !!on;
    el.followBtn.textContent = follow ? '跟随最新 ✓' : '回到最新 ↓';
    if (follow) el.lines.scrollTop = el.lines.scrollHeight;
  }

  function scrollToLine(id) {
    var entry = lines.get(Number(id)) || lines.get(String(id));
    if (!entry) { toast('这条记录还没有出现在页面上'); return; }
    setFollow(false);
    entry.node.scrollIntoView({ block: 'center', behavior: 'smooth' });
    entry.node.classList.add('flash');
    setTimeout(function () { entry.node.classList.remove('flash'); }, 2200);
  }

  el.lines.addEventListener('scroll', function () {
    var nearBottom = el.lines.scrollHeight - el.lines.scrollTop - el.lines.clientHeight < 32;
    if (nearBottom !== follow) setFollow(nearBottom);
  }, { passive: true });

  el.followBtn.addEventListener('click', function () {
    setFollow(true);
    intent('follow', { value: true });
  });

  // ---------------------------------------------------------------- 对外 API

  window.LC = {
    version: PROTOCOL_VERSION,
    removeLines: function(ids) {
      ids.forEach(function(id) { var entry = lines.get(id); if (entry) { entry.node.remove(); lines.delete(id); } });
      refreshActions(); renderNotes();
    },
    setNotes: function(list) {
      if (JSON.stringify(lessonNotes) === JSON.stringify(list)) return;
      lessonNotes = list || []; renderNotes();
    },

    /** 行内「已标记疑问」状态：带未完成复习项的行 id 全量替换 */
    setMarks: function(ids) {
      var next = new Set();
      (Array.isArray(ids) ? ids : []).forEach(function(id) { next.add(Number(id)); });
      var same = next.size === markedLines.size;
      if (same) next.forEach(function(id) { if (!markedLines.has(id)) same = false; });
      if (same) return;
      markedLines = next;
      lines.forEach(function(entry) { if (entry.mark) refreshMark(entry.mark, entry.data.id); });
    },
    setRecordings: function(list) {
      if (!recordingPicker || recordingSignature === JSON.stringify(list)) return;
      recordingSignature = JSON.stringify(list); recordingPicker.textContent = '';
      var placeholder = document.createElement('option'); placeholder.textContent = '选择完整录音'; placeholder.value = '';
      recordingPicker.appendChild(placeholder);
      (list || []).forEach(function(item, i) {
        var option = document.createElement('option'); option.value = item.url;
        option.textContent = '录音 ' + (i+1) + ' · ' + Math.round(item.duration/60) + ' 分钟'; recordingPicker.appendChild(option);
      });
      recordingPicker.hidden = !list.length;
    },
    actionResult: function(result) {
      var callback = requests.get(result.requestId); requests.delete(result.requestId);
      if (callback) callback(result.error || '');
    },

    resetSession: function (isReadOnly) {
      editor = null; requests.clear(); lessonNotes = []; lessonState = {}; noteFooter.textContent = '';
      markedLines = new Set();
      disarmNoteDelete();
      playback = []; ++playbackGeneration;
      if (player) { player.pause(); player.removeAttribute('src'); player.load(); player.hidden = true; playerLabel.textContent = ''; }
      lines.forEach(function (entry) { entry.node.remove(); });
      lines.clear();
      setCards([]);
      window.LC.setPrefixLines([]);
      el.partial.textContent = '';
      if (!el.linesEmpty.parentNode) el.lines.insertBefore(el.linesEmpty, noteFooter);
      el.linesEmpty.hidden = false;
      el.toast.hidden = true;
      readOnly = !!isReadOnly;
      setFollow(true);
    },

    /** 状态栏信息：status/elapsed/started/paused/partial */
    setState: function (state) {
      state = state || {};
      if (player && state.started && !state.paused && state.status !== 'stopped') player.pause();
      var changed = lessonState.status !== state.status || lessonState.paused !== state.paused;
      lessonState = state;
      if (changed) { refreshActions(); renderNotes(); }
      if (typeof state.partial === 'string') {
        el.partial.textContent = state.partial ? '正在识别 · ' + state.partial : '';
      }
      if (state.status === 'idle' && lines.size === 0) {
        el.linesEmpty.hidden = false;
      }
    },

    /** 追加转写（按 id 幂等） */
    appendLines: function (list) {
      if (!Array.isArray(list)) return 0;
      return appendLines(list);
    },

    /** 第二遍修订：同 ID 替换文本 */
    updateLines: function (list) {
      if (!Array.isArray(list)) return 0;
      return updateLines(list);
    },

    /** 概念集合的完整替换（内部按 id 做差量） */
    setCards: function (list) {
      setCards(Array.isArray(list) ? list : []);
    },

    /** 上一节原文（只读前缀），传空数组即清除 */
    setPrefixLines: function (list) {
      var old = document.getElementById('prefix');
      if (old) old.remove();
      if (!Array.isArray(list) || !list.length) return;
      var box = document.createElement('div');
      box.id = 'prefix';
      box.className = 'prefix';
      var head = document.createElement('p');
      head.className = 'prefix-head';
      head.textContent = '上一节 · 只读';
      box.appendChild(head);
      list.forEach(function (line) {
        var row = document.createElement('p');
        row.className = 'prefix-line';
        row.textContent = line.text || '';
        box.appendChild(row);
      });
      el.lines.insertBefore(box, el.lines.firstChild);
    },

    /** 字体缩放，1 为标准 */
    setFontScale: function (scale) {
      var value = Number(scale);
      if (!isFinite(value) || value <= 0) return;
      document.documentElement.style.setProperty('--font-scale', String(value));
    },

    /** 主题 */
    setTheme: function (theme) {
      document.body.dataset.theme = theme === 'dark' ? 'dark' : 'light';
    },

    /** 定位到某一行 */
    scrollToLine: scrollToLine,

    /** 自动跟随开关 */
    setFollow: setFollow
  };

  // ---------------------------------------------------------------- 浏览器自测

  var mock = /(\?|&)mock=1/.test(location.search);
  if (mock) {
    var demoLines = [
      { id: 1, t: '00:03', text: '今天讨论学习率与梯度下降。' },
      { id: 2, t: '00:11', text: '学习率过大可能让优化过程震荡，太小又收敛很慢。' },
      { id: 3, t: '00:24', text: '常用的做法是 warmup 之后接余弦衰减。' }
    ];
    var demoCards = [
      { id: 1, term: '学习率', src: 'dict', ex: '控制每次参数更新的步长。过大会震荡，过小则收敛缓慢。', t: '00:11', line_id: 2, context: '老师：学习率过大可能让优化过程震荡。' },
      { id: 2, term: 'Warmup', src: 'llm', ex: '训练初期把学习率从很小的值线性升到目标值，避免一开始就用大步长。', t: '00:24', line_id: 3 }
    ];
    window.LC.setState({ status: 'running', started: true, partial: '接下来比较 batch size 与' });
    window.LC.appendLines(demoLines);
    window.LC.setCards(demoCards);
    setTimeout(function () {
      window.LC.updateLines([{ id: 2, t: '00:11', text: '学习率过大会让优化过程震荡，太小又收敛很慢。（第二遍校正）' }]);
    }, 900);
  }

  window.addEventListener('error', function (event) {
    post({ type: 'error', message: String(event.message || 'unknown') });
  });

  post({ type: 'ready' });
})();
