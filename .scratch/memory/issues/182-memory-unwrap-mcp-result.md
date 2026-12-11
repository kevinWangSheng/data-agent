# 182 — Memory：解包 MCP 结果的 `{"result": ...}` 后再读 result id

Status: done
Blocked by: —
Spec: ../spec.md（"写入"M8；契约 8）；decisions.md C9、C18
Claimed by: claude (worktree 182)
Branch: worktree-182-memory-unwrap-mcp-result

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

- Attempts: 1
- Review rounds: 1
- Model spend: $0
- Outcome: accepted

## Comments

### 2026-12-10 工单 agent 最终回复（主会话抄入）

- Wrapped shape confirmed in real event files (tests/fixtures/charts/run/events.jsonl, runs/f19c-dab/.../yelp/query7/run2/events.jsonl): tool_end `content` is a string whose whole text is `{"result":"…\n…[result id: query_N; …]"}`.
- Fix: `unwrapped()` in src/data_agent/settings/memory.py, applied inside `text_of`. It unwraps only a JSON object whose one key is a `result` string; any other text is used as it is. run_facts and the web evidence view (app.py:696) both go through text_of, so app.py is unchanged; the evidence excerpt now shows the unwrapped text.
- Tests:
  - tests/test_settings_memory.py::test_a_wrapped_result_names_only_the_id_on_its_last_line: real id query_2, query_7 inside a cell.
  - ::test_an_unwrapped_string_result_is_read_as_before: the old shape.
  - tests/test_web_memory.py::test_the_evidence_view_reads_a_wrapped_result_as_the_store_does.
- Red before the fix: `assert ['rejected', 'pending'] == ['pending', 'rejected']`. The real query_2 was rejected and the fake query_7 was kept. The web test also failed against the pre-fix memory.py.
- make check on ba04b63: ruff passed; 646 files already formatted; basedpyright 0 errors; pytest 4851 passed, 3 skipped; web Test Files 41 passed, Tests 538 passed.
- Real behaviour (`uv run python -c` calling memory.run_facts on real event files):
  - charts fixture: 3/3 wrapped query_database results → {query_1, query_2, query_3}.
  - runs/f19c-dab yelp query7 run2: 13/13 wrapped → query_1…query_13.
  - database is None in both because these older files have no `sql` events.
- da-review main (Codex): "No actionable regressions found". It also reproduced query_7 being read on the pre-fix text_of.
- eng:code-review main:
  - Spec: no findings.
  - Standards: no hard violations. The double `cast` nit was fixed in ba04b63 (now uses `mapping_of`).
- Not fixed (would need files outside Authority): the same {"result": …} unwrapping exists in src/data_agent/agent.py:3053-3067 and web/src/run-view/model.ts:224-245. agent.py is looser (accepts any dict that has a `result` string). Candidate for a follow-up ticket that shares one helper.


- 主会话：agent.py:3053-3067 与 web/src/run-view/model.ts:224-245 各有一份解包逻辑，记入后续清单，不在本工单。

### 2026-12-10 主会话

PR #188 合入（CI 绿、Codex GitHub app 无意见）。
