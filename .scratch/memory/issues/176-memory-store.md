# 176 — 设置库的记忆表与建议表：候选校验、入库（额度与去重原子）、批准事务、编辑 / 删除 / 拒绝、孤儿、容量、快照渲染

Status: done
Blocked by: 174
Spec: ../spec.md（"写入"的 M5、M8、M11–M14，"读取"的 M15、M17、M19，"作用域与权限"的 M21；Testing Decisions"存储与批准"）；ADR-0013 决定 1、2
Claimed by: claude-code (Opus 5.5)
Branch: worktree-176-memory-store

## Goal

设置库加记忆的数据层，全部是纯函数和存储函数，不接运行，也不接网页：
- 迁移到第 5 版：生效记忆表、建议表（状态：已保存待批 / 重复 / 拒收附原因 / 已批准 / 已拒绝），并记审计字段（M14）。表名由 174 契约 2 定。
- **候选校验**（M5）：
  - 连接是本次获准挂载的；kind 是四类之一；`text` 不超过 200 字符，没有换行和控制字符。
  - 证据引用属于本运行：口径类引用用户消息；事实类引用一次成功的查询，且查询的连接等于 `source`。
  - `replaces` 是同一连接、仍在生效的条目。
- **入库**（M8）：给一次运行的候选和这次运行的事件，在一个事务里校验、按"连接 + kind + 规范化文本"去重、限每次运行最多 3 条，写出每条的状态。去重和额度检查原子执行。
- **批准**（M11）：一个事务里检查三件事：仍待批准；被替换的条目仍生效且同连接；批准后这个连接的容量不超限。不满足返回冲突。
- **编辑、再提、孤儿**：
  - 编辑等于管理员新建一条替换旧条，记前后内容、人和时间（M12）。
  - 拒绝和删除过的内容可以再提，查询时带"曾被拒绝 / 删除"（M13）。
  - 孤儿（连接已不在配置里）不能批准（M19）。
- **容量**（M17）：每个连接渲染后不超过 6 KB 且不超过 40 行，按 UTF-8 字节数和行数算。
- **快照渲染**（M15、M17）：给一组获准连接，渲染出 MEMORY.md 文本，只含生效、非孤儿的条目，按连接分节。合并后超过 24 KB 或 190 行（含标题）时，按固定的连接顺序（契约 10）整节舍弃排在后面的连接，并返回舍弃名单。

174 里标 `TICKET_176` 的测试全部转绿。

## Authority

- May edit：
  - `src/data_agent/settings/store.py`：`SCHEMA_VERSION`（`:53`）和 `MIGRATIONS`（`:64-96`）加第 5 版。
  - 新建 `src/data_agent/settings/memory.py`（或 174 契约 1 定的模块）：校验、入库、批准、编辑、删除、拒绝、渲染。
  - `tests/acceptance/`：唯一例外，删 174 文件里的 `TICKET_176` 标记，以及因此没用了的 import 或定义。
  - `tests/`（除 `tests/acceptance/`）：单元测试。
- Must not edit：
  - `tests/acceptance/` 里除本工单标记以外的一切（174 的 `test_memory_*.py`、`memory_support.py` 和所有已有验收文件）；`tests/fixtures/`；
  - `src/data_agent/agent.py`、`cli.py`、`mcp_server.py`（175、178）、`src/data_agent/web/`（177、179）、`evals/`、`web/`；
  - `Makefile`、`pyproject.toml`（不加依赖，要加就停下）、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。sqlite 用标准库。
- Server access: none
- Spend cap: $0

## Context

行号取自 main `6cf623d`。

- **决定**：decisions.md M5、M8、M11–M14、M17、M19、M21；spec"写入""读取"。
- **验收测试**：174 的 `test_memory_store.py`；契约 1、2、9、10 见 174 的 docstring 和人审结论。
- **设置库现状**：
  - 每次操作开一个连接；写入是 `BEGIN IMMEDIATE`，跨线程、跨进程串行（`store.py:18-20`、`:278-290`）。
  - 迁移按版本号，每版一个事务（`store.py:8-10`、`:622-660`）。
  - 只读打开在 `store.py:263-266`、`:670`。
- **证据从哪里来**（入库函数的输入是运行的事件列表，由 178 读出交给本工单的函数）：
  - 查询是 `sql` 事件，带 `tool_use_id` 和 `database`（`agent.py:2904-2911`）；成功看同一个 `tool_use_id` 的 `tool_end` 的 `is_error`（`:2912-2925`）。
  - 用户消息的 id 见 178（契约 8）。
  - 查询证据引用 `query_N`，由 178 的 `remember` 在 MCP server 内解析成连接、写进候选（C9）；本模块只复核引用属于本次运行的事件，以及候选里的连接等于 `source`。用户声明引用消息 id（C4，契约 8）。
- **连接**：`[sources.<name>]` 的名字（`config.py:315`）。孤儿 = 名字已不在当前配置里（M19）。
- **审计**（M14）：运行发起人、被引用消息的发送人；本地或令牌模式记成"本地 / 令牌"。身份的写法照 `Identity`（`access.py:52-70`）。
- **权限不在这里判**：照 `store.py:22`，函数接受"操作人"作参数。
- 只用 uv。每个 worktree 用自己的库文件。

## Acceptance

- [ ] 174 里标 `TICKET_176` 的测试去掉标记后通过；`git diff main -- tests/acceptance tests/fixtures` 只有这些删除行
- [ ] 单元测试：第 4 版的库升级到第 5 版，原有设置还在；空库直接建到第 5 版
- [ ] 单元测试：两个进程同时为同一运行入库 5 条候选，结果最多 3 条"已保存待批"，没有重复
- [ ] 单元测试：两个批准各自检查都通过、合起来超容量时，后一个返回冲突（事务内检查）
- [ ] 单元测试：渲染出的文本，每个连接不超过 6 KB / 40 行；合并超限时舍弃名单和整节舍弃都对；没有孤儿、没有待批条目
- [ ] `make check` 通过

## Evidence required

贴到 Comments：
- `make check` 输出。
- `uv run pytest tests/acceptance/test_memory_store.py -v`。
- `git diff main -- tests/acceptance | grep '^[-+]' | grep -v '^[-+][-+]'`。
- 不调模型的真实运行（$0）：临时目录里升级一份第 4 版的库，`sqlite3 <db> .schema` 贴出新表；用一个小脚本入库、批准、渲染，贴出渲染出的 MEMORY.md。

## Stop conditions

- 174 的某个验收测试看起来不对，或者要改它才能转绿。
- 迁移要改已有的表或数据。
- 人推翻了 C4（引用形状）或 C9。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 2
- Model spend: $0
- Outcome: —

## Comments

### 2026-12-08 工单 agent 最终回复（主会话抄入）

**What was built**
- **Migration 5** (`src/data_agent/settings/store.py`): sets `SCHEMA_VERSION = 5` and adds the `memories` and `memory_proposals` tables, with audit fields: `started_by`, `senders`, `created_by/at`, `decided_by/at`, `ended_by/at`. No existing table or data is changed.
- **New module** `src/data_agent/settings/memory.py`, following contract 1: `normalized`, `ingest`, `approve`, `decline`, `edit`, `delete`, `proposals`, `memories`, `render`, `MemoryConflict`.
- **Unit tests** in `tests/test_settings_memory.py`. The name `test_memory_store.py` was already taken by the acceptance file. `tests/test_settings_store.py` now expects the two new tables.

**`make check` on HEAD `01ead73`** (log at `runs/make-check-176-final.log`)
- ruff: All checks passed!
- basedpyright: 0 errors, 0 warnings, 0 notes
- pytest: 4704 passed, 3 skipped, 116 deselected, 58 xfailed, 1 warning in 834.93s
- web: Tests 511 passed (511)

**`uv run pytest tests/acceptance/test_memory_store.py -v`**: 33 passed in 1.74s. Every test passes, including all 10 wrong-candidate cases, the concurrent ingest, and the 24 KB and 190-line drops.

**`git diff main -- tests/acceptance tests/fixtures | grep '^[-+]' | grep -v '^[-+][-+]'`**
```
-TICKET_176 = pytest.mark.xfail(
-    strict=True, raises=AssertionError, reason="ticket 176: the memory store is not built yet"
-)
-pytestmark = TICKET_176
-
```

**Real run at $0** (`runs/real-176/demo.py`). It makes a version 4 store in a temp directory with a channel override, upgrades it, ingests 5 candidates, approves the pending ones and renders:
```
version 5 channel effort low
1 shop definition pending  ('slack:U0ALICE01',)
2 shop pitfall pending  ()
3 crm preference pending  ('slack:U0BOB0002',)
4 shop definition duplicate  ('slack:U0BOB0002',)
5 crm table rejected query_1 is not a query of crm ()
dropped ()
----- MEMORY.md -----
## shop
- [definition] Revenue means order amount net of refunds.
- [pitfall] orders.status 'test' marks test orders; filter them (raw.orders, 2026-12-08).

## crm
- [preference] Report customer counts by signup month.
```
`sqlite3 <db> "PRAGMA user_version" ".schema memories" ".schema memory_proposals"`:
```
5
CREATE TABLE memories (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, norm TEXT NOT NULL, status TEXT NOT NULL, replaces INTEGER REFERENCES memories (id), proposal_id INTEGER REFERENCES memory_proposals (id), created_by TEXT NOT NULL, created_at TEXT NOT NULL, ended_by TEXT, ended_at TEXT);
CREATE INDEX memories_by_source ON memories (source, status);
CREATE TABLE memory_proposals (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, tool_use_id TEXT, source TEXT, kind TEXT, text TEXT, norm TEXT, evidence_refs TEXT NOT NULL, queries TEXT NOT NULL, replaces INTEGER, status TEXT NOT NULL, reason TEXT, previously TEXT, started_by TEXT NOT NULL, senders TEXT NOT NULL, created_at TEXT NOT NULL, decided_by TEXT, decided_at TEXT, UNIQUE (run_id, tool_use_id));
CREATE INDEX memory_proposals_by_text ON memory_proposals (source, kind, norm);
```

**Acceptance unit tests** (`tests/test_settings_memory.py`)
- A version 4 store upgrades to 5 and keeps its override, change history and session runs; an empty file is built straight at version 5.
- Two real subprocesses ingest the same run with 5 candidates each, over 3 rounds. Every round ends with exactly 3 pending, 3 duplicate and 4 rejected, and no text is pending twice.
- Two concurrent approvals that each fit alone but overflow together at 40 lines: one succeeds, the other raises `MemoryConflict`.
- Rendering: each section stays within 6 KB and 40 lines; past the snapshot limit, the overflowing section and every one after it are dropped, even a small one that would fit; no pending proposals or orphans appear.
- Also covered: audit fields, ingesting a run twice is idempotent, and rejecting a candidate never aborts the other candidates of the run.

**Reviews**
- **`da-review` round 1** (on `d272ebe`): two P2s, both fixed in `b99457f`. A `replaces` id beyond sqlite's INTEGER, or an unpaired surrogate in a rejected candidate, raised inside the ingest transaction and rolled back the run's valid proposals. Ids are now bounded and stored strings, reason included, escape surrogates.
- **`eng:code-review main`** (Standards and Spec reviewers). Fixed in `f88c099` and `cfea58d`:
  - Text with Cf format characters (bidi overrides, zero-width characters) is now refused.
  - The section capacity check counts the section's trailing newline, as rendered. A new test passes with this and fails without it.
  - `proposal_id` now has a foreign key to `memory_proposals`.
  - The test seed uses `QUOTA` instead of a literal 3.
- **`da-review` round 2** (on `cfea58d`): two P2s, both fixed in `01ead73` with tests written first.
  - A cell in a query result holding the text `[result id: query_N` was read as an id. Only the result's last line, which the server appends (`mcp_server.py:591`), is read now.
  - A `replaces` string over 4,300 digits made `int()` raise. Decimal ids are now limited to 19 digits.
  - Codex has not reviewed `01ead73`; this was the last fix round allowed.

**Not fixed, with reasons**
- **Module size and divergent change** (`memory.py`, about 650 lines): it holds one cohesive API, contract 1's. Splitting out the event checking is a refactor for later, not a defect.
- **Status strings written as literals:** they appear in both SQL and Python, and the set is fixed by contract 1. Named constants would add indirection without changing behaviour.
- **Duplicated query shapes and guards** (`previously_of` and `is_duplicate`; the not-pending and not-active guards): they are short and each is used twice. Left plain, per "plain, explicit code".
- **`seed` and `ingest_and_approve` in the tests:** they differ in the sources they pass and in the tag.
- **`proposals()` and `memories()` flagged as speculative:** both are contract 1 API.
- **`previously` is computed at ingest time, not at read time:** the stored proposal carries the flag. A text deleted after a pending proposal was stored won't be flagged on that proposal; that edge is left.
- **Candidates without a `tool_use_id` are stored again on a repeat ingest:** contract 6 says every event has one.

**Choices beyond contract 1's wording** (each can be overruled in an alignment session)
- **Quota:** counts proposals saved pending, including those later approved or declined. The result equals "only pending count" because ingest is idempotent per `remember` call.
- **Duplicate active text:** `approve` and `edit` raise `MemoryConflict` when the same text is already active for that source and kind. This keeps one active memory per text.
- **Orphan edits:** `edit` refuses an orphan's memory, as M19 does for approval.
- **Unknown ids:** they raise `MemoryNotFound` (a `LookupError`); 179 can map it to 404.
- **Citations:** a definition or preference must cite at least one user message (M5, "只能来自用户明确声明").
- **Whitespace:** stored text has outer whitespace stripped.
- **Cf characters:** refusing them also refuses ZWJ/ZWNJ, which emoji and Persian or Indic text use. 178's `remember` argument check should match `text_problem`.
- **Snapshot layout:** the section line count includes the `## source` header, sections are separated by a blank line, and there is no top title.

### 2026-12-08 主会话

- Codex GitHub app：无意见。首次合 main（含 175）后 CI 有 6 个 `TICKET_178` 测试以 RuntimeError 失败，原因在 174 的等待辅助，不是 176 的缺陷；退回 174 修复（PR #181）后再合 main，CI 绿，合入（PR #180）。
