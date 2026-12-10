# 182 — Memory：解包 MCP 结果的 `{"result": ...}` 后再读 result id

Status: ready-for-agent
Blocked by: —
Spec: ../spec.md（"写入"M8；契约 8）；decisions.md C9、C18
Claimed by: —
Branch: —

## Goal

真实 CLI 把成功的 MCP 字符串结果包成 `{"result": "..."}`（换行转义成一行）。`run_facts`（`src/data_agent/settings/memory.py:187`）只读 `text_of(content)` 的最后一行找 `[result id: query_N]`，包装后"最后一行"就是整段结果，单元格里写的 `[result id: query_7]` 会被当成 id，真 id 反而可能读错，正确候选在入库时被拒。修好后：先解开这层包装再取最后一行，单元格里的假 id 不被认。

## Authority

- May edit：`src/data_agent/settings/memory.py`（`text_of` / `run_facts` 及其辅助函数）；`src/data_agent/web/app.py:697` 附近若用同一读法则一并改；`tests/`（除 `tests/acceptance/`）的单元测试。
- Must not edit：`tests/acceptance/`、`tests/fixtures/`、其他 `src/` 文件、`evals/`、`web/`、`skills/`、`Makefile`、`pyproject.toml`、`.github/`、`.claude/`、其他工单文件。
- Server access: none
- Spend cap: $0（不调模型）

## Context

- 复现（178 退回时的描述，decisions.md"待对齐"第 2 条）：真 id `query_2`，内容里有 `[result id: query_7]`，记成 `query_7`。
- `tool_end` 事件的 `content` 形状：先在一次真实运行的事件文件里看（`runs/` 下任一产品运行，或 `tests/fixtures/` 已有样本）确认包装的确切形状（字符串里是 JSON，还是 content block 的 text 是 JSON），再写测试。
- 解包只认"整个文本是一个只有 `result` 字符串键的 JSON 对象"；其他文本原样用。
- `RESULT_ID`（`memory.py:53`）和注释 `:50` 说明了"只读最后一行"的防护意图。

## Acceptance

- [ ] 新单元测试：包装形状的 `tool_end`，真 id 在解包后的最后一行，单元格里有假 id → `run_facts` 只记真 id。修复前这个测试失败。
- [ ] 未包装的旧形状照旧通过。
- [ ] `make check` 通过。

## Evidence required

修复前测试失败的输出、修复后 `make check` 摘要。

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
