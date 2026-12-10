# 183 — Memory：快照每行带记忆 id，模型能用 `replaces` 提替换

Status: ready-for-agent
Blocked by: —
Spec: ../spec.md（"写入"M5；"读取"M15、M17、M20）；decisions.md C16
Claimed by: —
Branch: —

## Goal

- 快照行从 `- [<kind>] <text>` 改成 `- [<kind> #<id>] <text>`（`entry_line`/`section`/`render`，`src/data_agent/settings/memory.py:138-145,631`），id 是 `memories.id`。
- 系统提示词的 Memory 一节（`MEMORY_PROMPT`，`src/data_agent/agent.py:286-306`）写明：记忆行里的 `#<id>` 是它的 id；数据推翻一条事实时，用 `remember` 提修正并把 `replaces` 设为那个 id。工具说明（`REMEMBER_DESCRIPTION`，`src/data_agent/mcp_server.py:434`）的 `replaces` 一项同步写出 id 从哪来。
- 容量照旧按渲染后的文本算（M17）。

## Authority

- May edit：`src/data_agent/settings/memory.py`（渲染部分）、`src/data_agent/agent.py`（只改 `MEMORY_PROMPT`）、`src/data_agent/mcp_server.py`（只改 `REMEMBER_DESCRIPTION` 的 `replaces` 一项）、`tests/`（除 `tests/acceptance/`）的单元测试、`docs/setup.md` 里描述快照格式的句子（如有）。
- `tests/acceptance/memory_support.py`：唯一例外（C16），只把契约 1 docstring 里的 `- [<kind>] <text>` 改成新格式；断言、夹具、输入一字不改。
- Must not edit：`tests/acceptance/` 的其他一切、`tests/fixtures/`、`evals/`、`web/`、`skills/`、`Makefile`、`pyproject.toml`、`.github/`、`.claude/`、其他工单文件。
- Server access: 主会话执行 `da-remote`
- Spend cap: $0.5（主会话在服务器上跑一次真实验证）

## Context

- 现状：`render` 只取 `(kind, text)`（`memory.py:637`），模型拿不到 id，所以 M5 的"被数据反例推翻时提一条替换"走不通（decisions.md 178 的"待对齐"）。
- 入库和批准已支持 `replaces`（`memory.py:264-293,433-438`；批准事务 M11）。
- 174 的 `test_memory_store.py:507-560` 断言渲染内容与 24 KB / 190 行舍弃，行格式变长后须仍通过；不通过就停下。

## Acceptance

- [ ] 单元测试：渲染出的行带正确 id；替换后新条的 id 出现、旧条消失。
- [ ] 174 的 `test_memory_*.py` 全部仍通过。
- [ ] `make check` 通过。
- [ ] 真实运行（主会话，服务器）：预置一条错误的 `table` 记忆，问一个能被数据推翻它的问题，记下是否提了带 `replaces` 的候选（观察，不作为合并门槛）。

## Evidence required

`make check` 摘要；渲染出的快照样例；主会话的真实运行命令与 `memory_proposal` 事件原文。

## Stop conditions

- 需要改 Authority 以外的文件，或 174 的验收断言、夹具、输入。
- 已有验收测试因本改动变红且不是 Authority 允许的那一处。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 0
- Review rounds: 0
- Model spend: $0
- Outcome: —

## Comments
