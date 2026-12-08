# 176 — 设置库的记忆表与建议表：候选校验、入库（额度与去重原子）、批准事务、编辑 / 删除 / 拒绝、孤儿、容量、快照渲染

Status: ready-for-agent
Blocked by: 174
Spec: ../spec.md（"写入"的 M5、M8、M11–M14，"读取"的 M15、M17、M19，"作用域与权限"的 M21；Testing Decisions"存储与批准"）；ADR-0013 决定 1、2
Claimed by: —
Branch: —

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

- Attempts: 0
- Review rounds: 0
- Model spend: $0 (data-agent model calls only, read from run event files; Claude Code / Codex subscription usage is not recorded)
- Outcome: — (accepted | returned)
- Human review minutes: — (filled by the human at merge, optional)

## Comments
