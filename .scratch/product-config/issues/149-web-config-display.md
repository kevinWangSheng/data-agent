# 149 — 网页：运行详情显示生效配置（哈希、配置文件名、可展开的完整配置）

Status: in-progress
Blocked by: 146
Spec: ../spec.md（"生效配置的记录（Q6）"最后一条）
Claimed by: —
Branch: —

## Goal

网页运行详情读事件文件里的 `config` 事件（146 写），显示生效配置的哈希和参与合并的配置文件名，可展开看完整配置。没有 `config` 事件的旧运行照旧显示，标"未记录"。只改前端。

## Authority

- May edit：
  - `web/src/run-view/model.ts`：解析 `config` 事件（现在只认 `version` 等，`model.ts:354-365`；摘要 `:520-550`），加进 `RunView`/`RunSummary` 的类型。
  - `web/src/run-page/Side.tsx`（现在的 `config` 一行在 `Side.tsx:242-243`）或同目录新组件：显示哈希、文件名、展开的完整配置。
  - `web/src/run-view/*.test.ts`、`web/src/run-page/*.test.ts`（新增或修改单元测试，不是 `acceptance/` 目录）。
  - `tests/fixtures/` 下新增一份带 `config` 事件的样例事件文件（如测试需要；只带 `${VAR}` 引用）。
- Must not edit：`web/src/run-view/acceptance/`、`web/src/run-page/acceptance/`、`tests/acceptance/`；`src/`（后端：`config` 事件的字段由 146 定，本工单只读）；`web/src/local/`、`web/src/data/source.ts`（144 改表单）；`evals/`；其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none。
- Spend cap：$0（不调模型）。

## Context

行号以 main `e494e49` 为准。

- **事件从哪来**：网页经 `GET /api/runs/{run_id}/events`（`src/data_agent/web/app.py:120`）拿到整份事件，`config` 事件不需要后端新接口。运行列表的摘要只读前 8 行（`web/runs.py:21-22`），本工单不改列表。
- **字段**：以 146 合入的实现和 141 契约第 6 项为准（建议的是 `config`、`sha256`、`files`、`file_hashes`）。`config` 事件是第二条（`version` 之后，`decisions.md` Q8）；`version.config` 评测是层名、产品是配置文件名（没有文件时 `default`），现有的 `config` 一行照旧显示它。开工前读 146 的最终回复和 `agent.py` 里写 `config` 事件的地方，按真实字段写；字段和这里写的不同时照代码。
- **显示**：spec 只要求"显示哈希和配置文件名，可展开看完整配置"。哈希截短显示、完整值可复制；配置全文按 TOML 原文显示（密钥本来就是 `${VAR}` 原文）。现有的 `config` 一行（`Side.tsx:242-243`，消融名）保留。
- **在线回放**：运行页也用在在线回放（`web/src/site/`），回放的事件文件经过脱敏；没有 `config` 事件或字段缺失时不能报错。
- **前端工单**（AGENTS.md 工作流程末段，人 2026-11-17 定）：第 5 步不跑 `da-review`，只跑 `eng:code-review main`；第 7 步不等 Codex GitHub app，主会话派一个上下文干净的 Opus 5.5 子 agent（只读）审 PR 的 diff。
- 只用 pnpm。

## Acceptance

- [ ] 有 `config` 事件的运行：详情显示哈希、配置文件名，点开显示完整配置；有单元测试（喂手写事件）。
- [ ] 没有 `config` 事件的运行（旧运行、在线回放的样例）照旧显示，标"未记录"；有单元测试。
- [ ] 141 的验收测试和 `web/src/*/acceptance/` 照旧通过。
- [ ] `make check` 通过（含 web 的 typecheck 与 vitest）。

## Evidence required

`make check` 输出；新测试的 vitest 输出；一张截图：本机 `data-agent web` 打开一个有 `config` 事件的运行（可用 146 冒烟留下的事件文件，或测试夹具复制进 `--runs-dir`），展开前后各一张。截图由工单 agent 用 Playwright 自己拍（不调模型）。

## Stop conditions

- 146 的 `config` 事件没有配置文件名或哈希，要改后端才能显示。
- 要改 `acceptance/` 目录里的测试才能通过。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 1
- Model spend: $0
- Outcome: implemented; `make check` passed on `158ae8b`; web typecheck and vitest passed on `180e606`; review fixed in one round
- Human review minutes: —

## Comments

- 2026-11-27（主会话建票）：前端工单，照前端工单的审查（不跑 `da-review`、不等 Codex GitHub app）。141 没给本工单写验收测试标记，验收靠本工单自己的单元测试和截图。
- 2026-11-27（主会话）：按 `decisions.md` Q8 补了 `config` 事件的位置和 `version.config` 的含义。
- 2026-11-28 (ticket agent, branch `worktree-149-web-config-display`, commits `158ae8b` and `180e606`)
  - **Fields** follow ticket 146's `config_event` (`src/data_agent/agent.py`): `config` (the TOML text), `sha256`, `files` and `file_hashes`.
    - The model adds `RunView.effectiveConfig: { text, sha256, files } | null`. null means there is no `config` event.
    - Each field is null when it is missing or has the wrong type. `files` counts only if every entry is a string; otherwise it is null and shows "not recorded", never "code defaults".
    - The existing `config` row (`version.config`) is unchanged.
  - **Display** is in `web/src/run-page/EffectiveConfig.tsx`, inside the Side "Config" block:
    - `config hash`: first 12 characters, full value in the tooltip, plus a Copy button (reuses `CopyButton`).
    - `config files`: file names in merge order, joined with →, full path in the tooltip. An empty list shows "none (code defaults)".
    - `effective config (TOML)`: closed by default, opens to the TOML text.
  - **Decisions the main session can overrule:**
    - The UI is all English, so "未记录" is shown as the existing "not recorded".
    - Files show as names only.
    - `file_hashes` is not shown; the ticket did not ask for it.
  - **Checks:**
    - `make check` on `158ae8b`: ruff "All checks passed!", basedpyright "0 errors, 0 warnings, 0 notes", pytest "3749 passed, 3 skipped, 81 deselected, 54 xfailed", vitest "Test Files 32 passed (32) / Tests 463 passed (463)".
    - After the review fixes (`180e606`): only web changed, so per "按改动面挑最小检查集" I re-ran `pnpm typecheck` (passed) and `pnpm test` (32 files, 463 tests passed).
    - The 9 new tests all pass:
      - `model.test.ts > the effective config (ticket 149)`: 4 tests.
      - `config-record.test.ts`: 5 tests, including opening the full config with a click under jsdom and an old run showing "not recorded".
    - 141's acceptance tests and `web/src/*/acceptance/` were not changed and still pass.
  - **Real run:**
    - Ran `uv run data-agent web --runs-dir /tmp/149-runs --port 8791` (`pnpm build:local` built from `180e606`) and opened it in Playwright.
    - The run with the event is the `tests/fixtures/web/real/query-shop` fixture with a hand-written `config` event inserted as the second event (only `${VAR}` references, generic paths), not a real ticket-146 run.
    - The Config block read `config hash 214ff9542892 Copy`, `config files config.toml → data-agent.toml`; opened, it shows the full TOML.
    - The unmodified `query-shop` run shows `config hash not recorded` and `config files not recorded`; the other rows are unchanged.
    - Screenshots are in `/Users/shenghuikevin/dev/AI/data-agent/.claude/worktrees/149-web-config-display/runs/149-evidence/`:
      - `1-page-collapsed.png` and `3-page-expanded.png`: the whole page, closed and open.
      - `2-config-collapsed.png` and `4-config-expanded.png`: the Config block, closed and open.
      - `5-old-run-not-recorded.png`: the old run.
  - **Review (front-end ticket, so no `da-review`):** `eng:code-review main`.
    - Standards: no hard violations. Spec: nothing missing, no edits outside Authority.
    - Fixed (`180e606`):
      - Renamed the view field `config` to `effectiveConfig` (the Standards review flagged three different things called "config").
      - A `files` list containing non-strings is now null, so it no longer shows "code defaults" (Spec nit).
      - Added a comment saying the first `config` event wins.
    - Not fixed, with reasons:
      - The `'not recorded'` text is a constant in the new component and still literal in `Side.tsx`. Sharing it would mean refactoring existing rows in Side, which is outside this ticket.
      - The list key `${i}-${path}` is harmless; not changed.
      - The "none (code defaults)" label matches the backend docstring ("A run config built in code records the code defaults"); kept.
      - The label "config hash" is the hash of the masked text, which the type comment states; that is enough.
  - **Notes for later:**
    - Online replay: `evals/export.py` scrubs every exported file with `evals scrub`'s rules (`--home`, `--user`, `--hostname`). The absolute paths in `config.files` and `file_hashes` get the same scrub. This ticket did not change the export.
    - `git diff HEAD...main --stat -- web/src/run-view web/src/run-page` is empty: main has not touched these two directories, so the merge should not conflict there.
- 2026-11-28（主会话）：前端工单，PR #159 由上下文干净的 Opus 子 agent 审（不走 Codex）：无 must-fix，字段映射、旧运行、多个 `config` 事件、在线回放、Authority 都对。**退回（第 1 轮）：在原分支 `worktree-149-web-config-display` 上接着修**：
  1. **should-fix**：`web/src/run-page/EffectiveConfig.tsx:54` 的 "effective config (TOML)" 默认收起却看不出能点开（`index.css:697-703` 隐藏了原生箭头，这里没有 `<Caret />`）。照 `Detail.tsx:445` 加 `<Caret />` 和 `flex items-center gap-1`；配测试。
  2. nit（顺手）：复制按钮的可访问名称只有 "Copy"（`CopyButton` 的 `label` 同时是 `aria-label`），改成 `label="Copy hash"`。
  3. nit（顺手）：`model.test.ts` 加一条：有多个 `config` 事件时取第一个（`model.ts:382-386`）。
  4. 截图换成真实运行：146 的冒烟运行事件文件在主会话 scratchpad（路径见派工提示），挑一个带 `config` 事件的（如 DAB 那个），复制到临时 runs 目录用 `data-agent web` 打开截图；截图里不出现密钥（事件里的密钥已打码）。
