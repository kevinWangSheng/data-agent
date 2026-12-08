# 179 — Memory 网页后端接口：生效记忆的查看（按授权连接）、审批（组织管理员）、单次运行的提议状态

Status: in-review
Blocked by: 176、177
Spec: ../spec.md（"作用域与权限"M21、M22；"写入"M9、M11–M14；Testing Decisions"网页接口"）；ADR-0013 决定 2
Claimed by: claude (Opus 5.5)
Branch: worktree-179-memory-web-api

## Goal

`src/data_agent/web/app.py` 加 Memory 的接口（路径和形状见 174 契约 11），存储调 176，权限用现有的 `Access` 和 `Viewing`：
- **查看生效记忆**：普通用户只看到自己有权使用的连接的生效文本（C7：`chat.sources` 给这个人开放的连接，和 `/api/options` 同一规则）。组织管理员看全部。
- **审批**：待批建议列表（带证据视图和"曾被拒绝 / 删除"标记），以及批准、拒绝、删除、编辑，只有组织管理员能做（`Access.is_org_admin`；本地模式是本人）。冲突返回 409。审计显示运行发起人和被引用消息的发送人，本地或令牌模式显示"本地 / 令牌"（M14）。
- **单次运行的提议状态**（M9）：运行结束后网页查到这次运行每条候选的状态（已保存待批 / 重复 / 拒收及原因 / 未保存）。权限沿用 `check_run`，不额外过滤（M22、M29）。

174 里标 `TICKET_179` 的测试全部转绿。

## Authority

- May edit：
  - `src/data_agent/web/app.py`：只加新路由，注册在 UI 兜底路由之前。要改 `create_app`（`:647-660`）的签名就先停下。
  - `tests/acceptance/`：唯一例外，删 174 文件里的 `TICKET_179` 标记，以及因此没用了的 import 或定义。
  - `tests/`（除 `tests/acceptance/`）：接口的单元测试。
- Must not edit：
  - `tests/acceptance/` 里除本工单标记以外的一切（174 的 `test_memory_*.py`、`memory_support.py` 和所有已有验收文件）；`tests/fixtures/`；
  - `src/data_agent/settings/`（176；要改它的接口就停下）、`launcher.py`、`conversations.py`（177、178）、`web/`（180）、`evals/`；
  - `Makefile`、`pyproject.toml`（不加依赖，要加就停下）、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: none
- Spend cap: $0

## Context

行号取自 main `6cf623d`。

- **决定**：decisions.md M21、M22、M9、M11–M14、M29。
- **验收测试**：174 的 `test_memory_api.py`；契约 11。
- **现有接口和权限**：
  - 设置 API 的写法：`app.py:588-627`。
  - `/api/options` 按作用域列开放的数据源：`app.py:789-812`，用 `where_of`、`Launcher.open_sources`（`launcher.py:213-217`）。
  - 运行的查看权限：`Viewing`（`runs.py:57-67`）、`check_run`（`app.py:833`）。
  - 身份与组织管理员：`Identity`、`ADMIN`、`Access.is_org_admin`（`access.py:52-70`、`:102-105`）。
  - `GET /api/me` 的返回被 157 钉成恰好三个字段（160 工单 Context），不要往里加字段。
- **审查**：本工单只改后端，照常跑 `da-review` 和 `eng:code-review`。
- 只用 uv。

## Acceptance

- [ ] 174 里标 `TICKET_179` 的测试去掉标记后通过；`git diff main -- tests/acceptance tests/fixtures` 只有这些删除行
- [ ] 单元测试：普通用户的每个审批接口都 403，库不变；查看接口不返回待批建议、证据、别的连接的条目
- [ ] 单元测试：冲突（已不是待批、被替换条目失效、超容量）返回 409 和原因
- [ ] 单元测试：单次运行的提议状态，没权限看这次运行的人得 403
- [ ] `make check` 通过

## Evidence required

贴到 Comments：
- `make check` 输出。
- `uv run pytest tests/acceptance/test_memory_api.py -v`。
- `git diff main -- tests/acceptance | grep '^[-+]' | grep -v '^[-+][-+]'`。
- 不调模型的真实运行（$0）：本机 `data-agent web`，库里写入一条待批建议，用 `curl` 走一遍：列出、批准、查看，以及冲突（重复批准）。贴出请求和响应。

## Stop conditions

- 174 的某个验收测试看起来不对，或者要改它才能转绿。
- 要改 176 的存储接口，或要改运行记录的权限（M22 明确不改）。
- 人推翻了 C7。
- 要改 `create_app` 的签名。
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

**Evidence (final HEAD `6a6939a`)**
- `make check`: `All checks passed!` · `642 files already formatted` · `0 errors, 0 warnings, 0 notes` · `4798 passed, 3 skipped, 116 deselected, 24 xfailed` · web `Tests 511 passed (511)` · `exit=0`
- `uv run pytest tests/acceptance/test_memory_api.py -v`: 4 PASSED (`test_an_ordinary_person_sees_only_their_sources_memories_and_nothing_else`, `test_an_org_admin_lists_approves_declines_edits_and_deletes`, `test_a_change_that_conflicts_is_409_and_changes_nothing`, `test_a_run_s_proposal_status_is_shown_to_whoever_sees_the_run`)
- `git diff main -- tests/acceptance | grep '^[-+]' | grep -v '^[-+][-+]'`: only the removal of `TICKET_179 = pytest.mark.xfail(...)` (3 lines) and `pytestmark = TICKET_179`.
- Real run, no model ($0): `data-agent web --config /tmp/mem179/config.toml --runs-dir /tmp/mem179/runs2 --port 8779` in local mode; one pending proposal and its run file written through `memory.ingest`.
  - `GET /api/memory/proposals` → 200, one row: `status: pending`, `started_by: local`, `senders: ["local"]`
  - `GET /api/memory/proposals/1/evidence` → 200, `{"ref":"m-1","kind":"message","text":"Revenue means order amount net of refunds.","sender":"local"}`
  - `POST /api/memory/proposals/1/approve` → 200, `{"id":1,...,"status":"active","created_by":"local"}`
  - `GET /api/memory` → 200, memory 1 active
  - `POST /api/memory/proposals/1/approve` again → **409** `{"detail":"proposal 1 is approved, not pending"}`
  - `PUT /api/memory/1 {"text":"Revenue is net of refunds."}` → 200, memory 2 `replaces: 1`; a second `PUT /api/memory/1` → **409** `{"detail":"memory 1 is replaced, not active"}`
  - `GET /api/runs/20261208T100000Z-real0001/memory` → 200, `status: approved`, `decided_by: local`
- Unit tests in `tests/test_web_memory.py` (13). They cover:
  - an ordinary person's 403s, including unknown ids, with the tables unchanged;
  - the view leaving out pending proposals, evidence and other connections;
  - the three kinds of 409 (no longer pending, replaced memory no longer active, past capacity);
  - 404 and 422;
  - `local` recording;
  - the evidence view, including a missing or unparseable event file;
  - the run route: 403 for someone who can't see the run, `unsaved`, and an unparseable file;
  - refused settings showing no memories.

**Reviews**
- `da-review main`, round 1 (`653649d`): no actionable defects.
- `eng:code-review main`, round 1:
  - Fixed: an ordinary person was getting full memory rows; they now get only `id/source/kind/text` (M22).
  - Fixed: a corrupt event file came back as 422; it is now handled.
  - Fixed: the error-mapping helper had an `Any` return and the misleading name `changing`; it is now typed and renamed `store_call`.
  - Fixed: the test file's copied `QUERY_TOOL` constant; it now imports `memory.QUERY_TOOL`.
  - Fixed: `[]` could not tell "never proposed" from "voided"; voided candidates now show as `unsaved`.
  - Not fixed: `evidence_of` repeats the event parsing in `memory.run_facts`, and the proposal routes filter all proposals in the web layer rather than with a filtered store query. Fixing either means editing `src/data_agent/settings/memory.py`, which this ticket's Authority forbids. It belongs in a later 176-area ticket.
  - Not fixed: `store_of` and `admin` repeat the shape of `add_settings`' `scope_of` and `by`. They are small, and the two record different writers on purpose (`local` per M14, versus `local:web` / `admin:token` for settings).
- `da-review main`, round 2 (`6a6939a`): no actionable defects. `eng:code-review` was not re-run on the fix commits.

**Open point for the alignment session (C7 vs M22)**
- When the policy refuses a person's settings, `/api/options` falls back to every source. `GET /api/memory` shows that person no memories instead.
- I went with M22 ("只能看到自己有权使用的连接"), since a refused person can use no connection. A test covers it.
- This differs from the "same rule as `/api/options`" wording in C7, so it should be recorded in decisions.md or overturned.

**Notes for ticket 180**
- `local` in `started_by`, `senders`, `created_by` or `decided_by` should display as "本地 / 令牌".
- Ordinary people's memory rows are `id/source/kind/text` only.
- `/api/memory/proposals` returns pending proposals only.
- `DELETE` returns 204.
- Run route: an `unsaved` row has `id: null` (proposal fields from the candidate). A run that hasn't been ingested yet also shows its candidates as `unsaved`.
- 404 is an unknown id; 422 is a bad text.
