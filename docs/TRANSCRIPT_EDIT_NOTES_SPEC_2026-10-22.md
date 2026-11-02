# 转写编辑与课堂笔记 · 实施说明

日期：2026-10-22
范围：后端（`companion.py` / `native_backend.py`）为主；前端（`static/reading/` + Swift 桥接）配合。
本文只覆盖这两项功能，不涉及安装包与模型分发。

---

## 0. 目标

1. 上课录音中与暂停转写时，用户都能直接修改转写文本，改动立即保存并锁定，不被第二遍校正覆盖；支持把被 VAD 切开的相邻两段合并成一段。
2. 录音中、暂停转写时与开课前，用户都能在任意转写段落旁、以及最新段落末尾添加课堂笔记；笔记可编辑、可删除，导出时跟随原文。（2026-11-02 LC-009 更新：原规格要求“暂停时才可写笔记”，产品决策改为录音中直接可写；仅课堂结束后只读。）

---

## 1. 数据模型变更

### 1.1 line 增加字段（均可缺省，缺省即旧行为）

```json
{
  "id": 12,
  "t": "03:41",
  "text": "当前显示的文本",
  "first_pass_text": "首次识别原文",
  "line_revision": 2,
  "provisional": false,

  "locked": false,          // 用户手改过 → 第二遍不得覆盖
  "edited_at": null,        // ISO 时间；非空即视为已编辑
  "revisions": []           // 编辑历史，用于撤销；每项 {"text": "...", "at": "..."}，最多保留 10 条
}
```

### 1.2 新增 note 集合（与 cards / reviews 平级）

```json
{ "id": "n_3f2a", "line_id": 12, "text": "老师这里的假设和上一讲不一致",
  "created_at": "2026-10-22 10:03:11", "updated_at": "..." }
```

- `line_id` 可空：为空表示“整节课的独立笔记”，不挂某一行。
- 笔记不参与 ASR 校正、不参与术语统计、不进待复习。

### 1.3 课堂 JSON 顶层

`lines` / `cards` / `reviews` 之外新增 `notes: []`。旧文件没有该键时按空数组处理。

---

## 2. 接口（API v1）

沿用现有约定：`{ok, api_version}` 信封、`Idempotency-Key`、错误体 `{ok:false,error:{code,message}}`。

| 方法/路径 | 请求体 | 成功返回 | 错误 |
|---|---|---|---|
| POST `/api/v1/line/update` | `{line_id, text, lock?}` | `{line}` | 404 `line_not_found`；409 `lesson_closed` |
| POST `/api/v1/line/merge` | `{line_ids:[a,b]}` | `{line, removed_lines:[b]}` | 409 `not_adjacent` / `line_provisional` / `lesson_closed` |
| POST `/api/v1/line/undo` | `{line_id}` | `{line}` | 409 `nothing_to_undo` |
| POST `/api/v1/note` | `{line_id?, text, position?}` | `{note}` | 400 `empty_note` |
| POST `/api/v1/note/update` | `{id, text}` | `{note}` | 404 `note_not_found` |
| POST `/api/v1/note/delete` | `{id}` | `{removed:true}` | 404 |

说明：

- `line/update` 默认 `lock=true`；显式 `lock=false` 时只改文本、允许第二遍继续覆盖（仅调试用）。
- `position` 目前只支持 `"after"`（默认），即插在该行之后。
- 结束课堂后（`STOP` 已置位）这些写接口一律返回 409 `lesson_closed`，历史课堂保持只读。

---

## 3. 增量状态协议扩展

`/api/v1/state` 的响应增加两个字段，语义与 `cards` 一致（`null` = 未变化，数组 = 全量替换）：

```json
{
  "updated_lines": [ ... ],   // 已存在，包含被编辑、被合并（保留行）以及第二遍改写的行
  "removed_lines": [13],      // 新增：被合并掉/被删除的行 id
  "notes": [ ... ]            // 新增：笔记集合
}
```

客户端合并顺序：先应用 `removed_lines`，再应用 `updated_lines`，最后处理 `notes`。

---

## 4. 关键规则

### 4.1 锁定与第二遍

第二遍（Qwen3-ASR）写回前必须检查：

```python
if line.get("locked") or line.get("edited_at"):
    return  # 用户已定稿，跳过
```

- 编辑动作立即把该行 `locked=true` 并写入 `edited_at`。
- `first_pass_text` 保留原值，不随编辑变化，便于事后对比。
- 正在排队等待第二遍的行被编辑时，从队列中移除该行，直接提交用户文本。

### 4.2 合并

- 只允许同一会话内**相邻**两行（2026-11-02 LC-009 更新：相邻 = `lines` 数组位置相邻；原“`id` 连续”要求在合并产生编号空洞后阻止了合并产物继续与下一段合并，已放宽），且两行都 `provisional=false`。
- 合并结果：保留前一行 `id` 与 `t`，`text = 前.text + 后.text`（重叠部分去重：若前文末尾与后文开头有 ≥4 字完全相同的片段，去掉重复部分）。
- 合并后该行 `locked=true`，`revisions` 追加合并前的前行文本。
- **引用迁移**（必须全部做）：
  - `cards[].line_id`：`b → a`
  - `cards[].occurrences[].line_id`：`b → a`
  - `reviews[].line_id`：`b → a`
  - `notes[].line_id`：`b → a`
  - `cards[].context` 若保存了原句文本，不强制改（保持历史原样）

### 4.3 撤销

- 仅针对用户编辑与合并（不撤销第二遍的改写）。
- `revisions` 为栈，`line/undo` 弹出最后一条恢复文本，恢复后仍 `locked=true`。
- 最多保留 10 条，超出丢弃最旧的。

### 4.4 导出

`notes.md` 的内容顺序：原文行 → 该行下的笔记（缩进、以 `> 笔记：` 前缀区分）→ 下一行。整节课级笔记（`line_id` 为空）放在文末。

---

## 5. 前端配合（我方实现，供后端对齐）

阅读页通过现有 `lc` 桥接发送意图，原生端再调上面的接口：

| 意图 | 载荷 | 原生行为 |
|---|---|---|
| `editLine` | `{lineId, text}` | `POST /line/update`，成功后本地替换 |
| `mergeLines` | `{lineIds:[a,b]}` | `POST /line/merge` |
| `undoLine` | `{lineId}` | `POST /line/undo` |
| `addNote` | `{lineId?, text}` | `POST /note` |
| `updateNote` / `deleteNote` | `{id, text?}` | 对应接口 |

渲染约定：

- 已编辑行显示一个细小的「已改」标记（悬停显示原首遍文本）
- 笔记与原文视觉区分（缩进、浅色底、`笔记` 前缀），不参与“标记疑问”
- 编辑态下该行禁止被增量推送整段替换（按 id 原地更新文本即可）

---

## 6. 兼容与迁移

- 旧课堂 JSON 无 `locked` / `revisions` / `notes` → 按 `false` / `[]` / `[]` 处理，不做批量迁移。
- 历史课堂只读：所有写接口在 `STOP` 后返回 409；前端隐藏编辑与笔记入口。
- 导出与总结读取 `text`（终稿），不使用 `first_pass_text`。

---

## 7. 验收清单

后端单测（新增）：

1. 编辑一行 → 该行 `locked=true`、`edited_at` 非空、`updated_lines` 携带该行
2. 锁定行收到第二遍结果 → 文本不变
3. 合并相邻两行 → 保留前行 id、后行进入 `removed_lines`、`cards.occurrences` / `reviews.line_id` / `notes.line_id` 全部指向前行
4. 合并非相邻行 → 409 `not_adjacent`
5. 撤销 → 恢复上一次文本，仍 `locked`
6. 笔记增删改 → `notes` 全量替换语义正确
7. 结束课堂后调用四个写接口 → 409 `lesson_closed`
8. `notes.md` 导出包含笔记且在正确位置

手工验收（真机）：

1. 上课中修改一行，等 30 秒确认第二遍没有覆盖
2. 把被切断的两段合并，检查复习项「原句」仍能定位
3. 在最新段落下写一条笔记，刷新界面后仍在
4. 结束课堂后打开历史，编辑入口不可用
