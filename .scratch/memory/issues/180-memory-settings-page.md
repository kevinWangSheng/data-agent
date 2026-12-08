# 180 — 设置页的 Memory 部分（前端）：生效记忆、审批队列、运行结束后的提议状态

Status: in-review
Blocked by: 179
Spec: ../spec.md（"作用域与权限"M22；"写入"M9、M11–M14）；ADR-0013 决定 2
Claimed by: claude-opus-5-5 (implement session)
Branch: worktree-180-memory-settings-page

## Goal

网页前端做三件事：
- **设置页的 Memory 一节**：
  - 按连接列出生效记忆。普通用户只看到接口返回的内容。
  - 组织管理员另有审批队列：每条建议显示连接、kind、文本、证据视图、"曾被拒绝 / 删除"标记、运行发起人和被引用消息的发送人（"本地 / 令牌"照接口显示）。
  - 组织管理员能批准、拒绝、删除、编辑。编辑是新建替换（M12），待批建议不能修改。
  - 409 冲突的原因显示给使用者。
- **运行结束后的提议状态**：对话页的这一轮结束后，查 179 的接口，显示"提议已保存 / 未保存"（M9）。

前端工单：照 AGENTS.md，第 5 步不跑 `da-review`，只跑 `eng:code-review`；第 7 步由主会话派上下文干净的 Opus 5.5 子 agent 审 PR 的 diff。

## Authority

- May edit：`web/src/`：
  - 设置页目录（`web/src/settings-page/`）里新的 Memory 组件；
  - 对话页（`web/src/chat-page/`）显示提议状态；
  - `data/source.ts` 的接口调用；
  - 以及这些文件旁边的 vitest 测试（不是 `acceptance/` 目录）。
- Must not edit：
  - `src/`、`tests/`、`web/src/*/acceptance/`、`web/e2e/`；
  - `web/package.json`、`web/pnpm-lock.yaml`（不加依赖）；
  - `evals/`、`docs/`；
  - `Makefile`、`pyproject.toml`（不加依赖，要加就停下）、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: none
- Spend cap: $0。不调模型。

## Context

- **决定**：decisions.md M9、M12–M14、M22、M29。
- **接口**：179 实现的路径和形状（174 契约 11、179 的测试）。
- **现有前端**：设置页 `web/src/settings-page/`（160），API 调用都经 `web/src/data/source.ts` 的 `send`，失败时取 FastAPI 的 `detail`（160 工单 Context）。在线回放（`web/src/site/`）没有后端，Memory 只在 live 下出现。
- **联调**：真实联调（提议状态有真数据）要等 178 合入；在那之前，截图和手动检查用预置数据（库里直接写入的建议和记忆）。
- 只用 pnpm。

## Acceptance

- [ ] vitest 覆盖：
  - 普通用户看不到审批队列和操作按钮；
  - 管理员批准、拒绝、删除、编辑各调对应接口；
  - 409 的 `detail` 显示给使用者；
  - "曾被拒绝 / 删除"标记；
  - 对话页显示"提议已保存 / 未保存"。
- [ ] 已有的 vitest、`web/src/*/acceptance/`、`web/e2e/` 不改就通过
- [ ] `make check` 通过（含 `pnpm --dir web typecheck`、`pnpm --dir web test`）

## Evidence required

贴到 Comments：
- `pnpm --dir web test` 里本工单测试文件的输出、`make check` 输出。
- 截图（Playwright，本机 local 服务器，库里预置数据，不调模型）：普通用户视图、管理员的审批队列、冲突提示、对话页的提议状态。

## Stop conditions

- 179 的接口缺字段，要改后端才能做。
- 要加前端依赖。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 1
- Model spend: $0 (no data-agent model calls)
- Outcome: — (accepted | returned)
- Human review minutes: —

## Comments

### 2026-12-08 主会话：179 实际接口（抄自 179 最终回复，供实现时对照）

**Notes for ticket 180**
- `local` in `started_by`, `senders`, `created_by` or `decided_by` should display as "本地 / 令牌".
- Ordinary people's memory rows are `id/source/kind/text` only.
- `/api/memory/proposals` returns pending proposals only.
- `DELETE` returns 204.
- Run route: an `unsaved` row has `id: null` (proposal fields from the candidate). A run that hasn't been ingested yet also shows its candidates as `unsaved`.
- 404 is an unknown id; 422 is a bad text.

### 2026-12-08 工单 agent 最终回复（主会话抄入）

### 2026-12-08 ticket agent (claude-opus-5-5): implemented

**What changed (all within Authority, `web/src/` only)**
- `data/source.ts`:
  - New types `MemoryRow`, `Proposal`, `Evidence`, `RunProposal`, `MemorySource`.
  - The memory calls hang off an optional `AccountSource.memory`, plus an optional `LiveSource.runMemory`. Optional so the existing test fakes compile unchanged.
  - `send` now accepts a 204 with no body (`DELETE /api/memory/{id}`).
- `settings-page/MemorySection.tsx` and `memory.ts`, mounted in `SettingsPage.tsx`:
  - **Everyone:** active memories grouped by connection.
  - **Org admins only:** each memory has Made by, Edit and Delete. Edit is a `PUT` that creates a replacement memory (M12).
  - **Approval queue:** each card shows connection, kind, text and a "previously declined / deleted" mark (M13). It also shows who started the run and who sent the cited messages; `local` is shown as "local / token" (M14). There is an evidence view, plus Approve and Decline.
  - Pending proposals have no edit control (M12). A non-admin never requests `/api/memory/proposals`.
  - Any refusal (409 or 422) shows its `detail` in a `role="alert"`, and both lists are re-read after every action.
- `chat-page/ProposalStatus.tsx`, wired through an optional `Transcript.afterTurn` and `Conversation.tsx`:
  - Once a turn ends, it reads `GET /api/runs/{id}/memory` and shows "Proposal saved / Proposal not saved" with the reason (M9).
  - A running turn is not asked. A turn with no proposals, or a failed read, shows nothing.
  - The online replay never fetches it.

**Decisions made (recorded here, not asked)**
- **English labels.** The web UI is all English, so 本地 / 令牌 → "local / token" and 提议已保存 / 未保存 → "Proposal saved / Proposal not saved".
- **Ingest lag.** 179 reports a run's candidates as `unsaved` until they are ingested, and ingest happens after the turn's `result` event. So for a successful turn, `unsaved` shows as "Checking…". It is re-read 6 times with doubling waits starting at 1 s (about 1 minute in total). Only after that does it show "Proposal not saved".
- **Ordinary-user screenshot.** Local mode is always the org admin, so for that one screenshot the browser session intercepted `/api/me` (`org_admin: false`) and trimmed `/api/memory` to `id/source/kind/text`. All the other screenshots use the real backend.

**Tests (`pnpm --dir web test`, this ticket's files)**
```
✓ src/data/memory.test.ts (5): reads memories and pending proposals; evidence; approve/decline/edit/delete each call their route (DELETE 204 → undefined); conflict fails with detail; a run's proposals
✓ src/settings-page/MemorySection.dom.test.ts (10): ordinary person sees memories by source, no queue or buttons, proposals never asked; no memory yet; admin queue shows connection/kind/text, started_by, senders ("local / token"), previously declined/deleted; pending proposal has only Evidence/Approve/Decline (M12); evidence view; approve and decline call routes + re-read; delete; edit replaces with new text; 409 detail shown in role=alert; empty queue
✓ src/chat-page/ProposalStatus.dom.test.ts (8): saved proposal waiting for approval; duplicate/rejected not saved with reason; failed turn not saved; nothing proposed → nothing shown; running turn not asked; unstored candidates show "Checking…" then re-read to saved; still unstored after last read → not saved; failed read shows nothing
Test Files  41 passed (41)   Tests  534 passed (534)   (baseline before this ticket: 38 files / 511 tests)
```
The existing vitest, `web/src/*/acceptance/` and `web/e2e/` files were not changed.

**`make check` (HEAD `e048eef`)**
```
ruff: All checks passed! · 642 files already formatted · basedpyright: 0 errors, 0 warnings, 0 notes
pytest: 4798 passed, 3 skipped, 116 deselected, 24 xfailed, 1 warning in 1138.12s
pnpm --dir web typecheck: clean · pnpm --dir web test: 41 files / 534 tests passed · exit 0
```

**Real run (local server, preset data, no model calls)**
- Commands:
  - `pnpm --dir web build:local`
  - `uv run python tests/fixtures/chat/build_sources.py runs/180-evidence/sources`
  - `uv run python runs/180-evidence/seed.py runs/180-evidence/runs orders,customers`
  - `uv run data-agent web --runs-dir runs/180-evidence/runs --port 8798 --config runs/180-evidence/sources/sources.toml`
- The seed scripts are gitignored and not committed.
- Seed output: `proposals [(1,'approved',None),(2,'approved',None),(3,'approved',None),(4,'declined',None),(5,'pending','declined'),(6,'pending',None),(7,'duplicate',None)]`
- Screenshots (Playwright, in `runs/180-evidence/`):
  - `ordinary.png`: memories only, `buttons: 0`, `queue: 0`, and the only memory request was `/api/memory`.
  - `admin-queue.png`: queue with a "previously declined" card and an evidence view open.
  - `conflict.png`: a real 409. Proposal 5 was declined through the API, then Approve was clicked on the stale page, which showed `proposal 5 is declined, not pending`.
  - `chat-status.png`:
    - Turn 1: "Proposal saved Weeks start on Monday. (waiting for an organisation admin's approval)" and "Proposal not saved Revenue means … (the same memory is already there or waiting for approval)".
    - Turn 2 (failed): "Proposal not saved Refunds are recorded in their own table. (the turn did not finish, so its proposals were dropped)".
- Approve, edit and delete in the browser against the real API:
  - Approve added `4:Weeks start on Monday.`
  - Edit produced `5:Revenue means order amount net of refunds and tax. (replaces 1)`
  - Delete removed memory 2.

**Reviews.** Frontend ticket, so no `da-review`. `eng:code-review main` ran with Standards and Spec reviewers (Opus):
- **Standards:** no hard violations.
- **Fixed in `e048eef`:**
  - Spec (c)1: a wrong "not saved" could show during ingest lag; it now shows "Checking…" with a ~1 min backoff.
  - The two lists' load errors overwrote each other; they are now separate.
  - Opening the evidence again mid-read sent a second request; there is now an in-flight guard.
  - Removed a needless `useMemo` wrapper.
  - `saved` was computed three times; it is now computed once.
  - `bySource` was O(n²) because it rebuilt each group by spread; it now uses `push`.
  - The types were missing the backend fields `queries`, `status`, `ended_by` and `ended_at`; they now have them.
- **Not fixed, with reasons:**
  - *Status as a union type:* the server owns the status set. An unknown status falls back to showing its raw name, which is safer than an exhaustive union that breaks when the backend adds a status.
  - *Props passed through `ActiveMemories` and `Queue`:* that is two levels in one file, and a context would add machinery for no behaviour.
  - *Up to 4N requests on opening a conversation:* bounded, and only while candidates read `unsaved`.
  - *A run with a successful `result` whose process then fails:* the UI cannot tell this apart. After the backoff it shows "Proposal not saved (the server did not store it)", which is correct in the end.
- Review rounds: 1.

**Note for merge (step 7):**
- Real proposal status needs 178 merged. Until then a live run produces no `memory_proposal` events.
- The ~1 min backoff assumes ingest finishes within about a minute of the turn's `result` event. Worth checking in a real run after 178 merges.

### 2026-12-08 主会话：PR #185 审查（上下文干净的 Opus 子 agent，前端工单不用 Codex）与退回（第 1 轮）

审查结论：无阻断；API 路径、字段、状态码与 `app.py` 一致；typecheck 与 534 个测试通过。

退回：原因——
1. `web/src/chat-page/ProposalStatus.tsx:48-49`：重读失败时 catch 只 `setChecking(false)` 并保留上一次的 `unsaved` 行，于是一次网络抖动（第二次读 502）就让成功轮次永久显示"Proposal not saved (the server did not store it)"，违背 M9。修法：中途读失败算一次重试继续查，或在重试用尽且最后一次失败时显示中性的"无法确认"，不显示"未保存"；补一个"先成功读到 unsaved、再失败"的测试（修前失败）。
2. （顺手，低成本）`SettingsPage.tsx:129` 的 `admin={me.org_admin}` 没有页面级测试：加一个页面级测试，普通用户（`org_admin: false`）看不到审批队列和按钮、不请求 `/api/memory/proposals`。

不修（记为已知限制）：~63 秒的退避窗口——178 的真实运行里入库在 `result` 后 6 秒内完成，正常情况够用；超时后显示"未保存"直到刷新。删除无确认、错误提示位置、`source.ts:198` 注释不准：nit，工单 agent 可顺手改注释，其余不做。

### 2026-12-08 工单 agent 最终回复（退回第 1 轮后，主会话抄入）

### 2026-12-08 ticket agent (claude-opus-5-5): returned round 1, fixed

**Commits** (on top of `e048eef`; only `web/src/` changed):
- `f5a3e05`: the two returned items, plus the `source.ts` comment.
- `45cf2f9`: review nits.
- `1f617c4`: removes timing flakiness from the retry tests.

**Return item 1: a failed re-read made a successful turn show "not saved"** (`web/src/chat-page/ProposalStatus.tsx`). The fix does both things the return comment allowed:
- **A failed read after an answer** keeps the last answer and counts as one of the reads, so checking continues.
- **When the last read fails** and a candidate still reads `unsaved`, it shows a neutral "Could not confirm (the server could not be reached; reload the page to see whether it was saved)". It never shows "Proposal not saved" in that case.
- **A failure on the very first read** still shows nothing, as before (a server without the route).
- **New tests:**
  - "unsaved → 502 → saved" should end at "Proposal saved".
  - "unsaved → every later read fails" should end at "Could not confirm" after 7 reads.
  - Both failed against the old `ProposalStatus.tsx`: `2 failed | 8 passed`. Both pass now.

**Return item 2: page-level test of `admin={me.org_admin}`.** Two tests added to `SettingsPage.dom.test.ts`:
- With `org_admin: false`, the Memory section has no queue and 0 buttons. The only memory call made is `['memories']`, so proposals are never requested.
- An org admin gets the queue and the buttons.
- Mutation check: changing it to `admin={true}` makes the ordinary-person test fail (`1 failed | 21 passed`).

**`source.ts` comment:** now reads "The live server's account always has it; optional so stand-ins without memory need not."

**Flake found and fixed.** In `make check`, the round-1 test "a successful turn's candidates not stored yet are read again" failed once. The 5 ms retry could fire before the "Checking…" assertion ran. In `1f617c4` the second read now waits on a promise the test releases, and the other retry tests wait for the outcome instead of sleeping a fixed time. After that, 5 runs of that test file in a row passed.

**`make check` (HEAD `1f617c4`, exit 0)**
```
ruff: All checks passed! · 642 files already formatted · basedpyright: 0 errors, 0 warnings, 0 notes
pytest: 4798 passed, 3 skipped, 116 deselected, 24 xfailed, 1 warning in 1170.16s
pnpm --dir web typecheck: clean · pnpm --dir web test: 41 files / 538 tests passed · make-exit=0
```
The full log is `runs/180-evidence/make-check-r2.log`.

**Real run (local server, preset data from round 1, no model calls)**
- Commands:
  - `pnpm --dir web build:local`
  - `uv run data-agent web --runs-dir runs/180-evidence/runs --port 8798 --config runs/180-evidence/sources/sources.toml`
- Headless Playwright opened `/chats/c-memory-demo` and intercepted `**/api/runs/run-chat-1/memory`:
  - **Scenario A:** read 1 was rewritten to `unsaved`, read 2 returned 502, read 3 passed through to the server.
    - First display: "Checking… Weeks start on Monday. (not stored yet)".
    - Final display: "Proposal saved Weeks start on Monday. (approved)" and "Proposal not saved Revenue means … (the same memory is already there or waiting for approval)".
    - Screenshot: `runs/180-evidence/r2-retry-after-502.png`.
  - **Scenario B:** read 1 was rewritten to `unsaved`, reads 2–7 all returned 502.
    - After 63 s it showed "Could not confirm … (the server could not be reached; reload the page to see whether it was saved)" on both lines.
    - The failed turn 2 still showed "Proposal not saved … (the turn did not finish, so its proposals were dropped)".
    - Screenshot: `runs/180-evidence/r2-last-read-failed.png`.
- I stopped the server afterwards.

**Review.** This is a frontend ticket, so no `da-review`. `eng:code-review e048eef` ran with Standards and Spec reviewers (Opus):
- **Spec:** both return items are done. The reviewer traced first-read failure, unsaved → fail → unsaved, a failure on the last read, and failed turns; all were correct. No blockers.
- **Standards:** no hard violations.
- **Fixed in `45cf2f9`:**
  - The `RETRIES` doc now mentions the failed-last-read case.
  - Renamed `unknown` → `lastReadFailed` and `open` → `hasUnsaved`.
  - The new tests no longer use fixed sleeps.
- **Not fixed, with reasons:**
  - *Two booleans could be one state, and the "unconfirmed" text bypasses `whatBecame`:* merging them is a refactor beyond what was returned. Behaviour and tests are correct as they are.
  - *`as unknown as` cast on the memory stub in the page test:* this is the existing pattern in this repo's test fakes. The component-level tests already type-check the memory calls.
  - *State not reset when `runId` changes:* this was already the case before this change. Each turn mounts its own `ProposalStatus` (Conversation.tsx), so `runId` never changes on a mounted instance.
  - *A network failure on the first read still shows nothing:* the earlier behaviour, which the return did not ask to change. Known limitation.
  - *An extra admin page test:* the positive case that goes with the requested ordinary-person test. Kept.
- Review rounds this attempt: 1.

### 2026-12-08 主会话：PR #185 复审（上下文干净的 Opus 子 agent）

无阻断。5 项都成立：重读失败不再误显示"未保存"；最后一次失败显示中性的"Could not confirm"；新测试在旧代码上失败（2 failed）且不靠墙钟（3 次连跑都过）；页面级权限测试经变异验证（`admin={true}` 时失败）；无回归（41 文件 / 538 测试）。一条 nit（effect 重启时不重置状态）目前不可达，不修。
