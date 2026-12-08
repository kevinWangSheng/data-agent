# 174 — Memory：验收测试（开关与评测强制关、存储与批准、读取接线、写入、网页接口、真实模型端到端）

Status: in-review
Blocked by: —
Spec: ../spec.md（Testing Decisions"验收测试接缝""174 提议、人审的契约"）；决定：`docs/adr/0013-memory.md`、`../decisions.md` M1–M30
Claimed by: claude-opus-5-5 (worktree 174c-memory-e2e-cancel)
Branch: worktree-174c-memory-e2e-cancel

## Goal

spec"验收测试接缝"的每一组都有验收测试，写在约定的接缝上。还没实现的行为标预期失败（pytest `xfail(strict=True)`），按转绿的工单分标记：
- 开关、评测强制关、local 拒绝启动、`version` 记状态和原因：`TICKET_175`
- 存储、校验、入库、批准事务、编辑 / 删除 / 拒绝、孤儿、容量、快照渲染：`TICKET_176`
- 运行开始时的快照与交给运行、生成失败、舍弃事件：`TICKET_177`
- `remember` 工具、提示词那一节、`memory_proposal`、消息 id 与发送人、收尾入库：`TICKET_178`
- 网页后端接口与权限：`TICKET_179`
- 真实模型端到端（`integration`）：`TICKET_181`

现在就成立的行为写成守门测试，不标记：
- Docker 沙箱的挂载不含设置库和运行目录里工作区之外的部分；
- `workspace_guard` 拒绝快照路径；
- 网页起的运行用 Docker。

本工单不改 `src/`。由人审过才合并，之后的工单不能改这些测试（唯一例外见 AGENTS.md 硬规矩）。

## Authority

- May edit（都是新建）：
  - `tests/acceptance/memory_support.py`：共用的辅助。已有 support 文件里要用的辅助照抄进来，已有文件只读（照 `settings_support.py` 的做法）。
  - `tests/acceptance/test_memory_switch.py`（`TICKET_175`）
  - `tests/acceptance/test_memory_eval_off.py`（`TICKET_175`）
  - `tests/acceptance/test_memory_store.py`（`TICKET_176`）
  - `tests/acceptance/test_memory_read.py`（`TICKET_177` 和守门）
  - `tests/acceptance/test_memory_write.py`（`TICKET_178`）
  - `tests/acceptance/test_memory_api.py`（`TICKET_179`）
  - `tests/acceptance/test_memory_e2e.py`（`integration`，`TICKET_181`）
  - `tests/fixtures/memory/`：替身事件文件、示例配置（只带 `${VAR}` 引用和 `.example` 主机名）。
- Must not edit：`src/`（不加空壳）、`evals/`、`web/`、`skills/`、`tests/acceptance/` 和 `tests/fixtures/` 里已有的任何文件、`Makefile`、`pyproject.toml`（不加依赖，要加就停下）、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: none
- Spend cap: $0。不调模型、不联网。e2e 测试只写、不跑，由主会话在 181 跑。

## Context

行号取自 main `6cf623d`，认领时按符号名在当前 main 上核对。

- **决定**：spec 全文；ADR-0013；decisions.md M1–M30（原文）。spec"主会话定的契约细节"C1–C10 照写进断言和契约（C4 是契约 8 的引用形状，C3、C5–C8 写成断言）。以下几条另说明：
  - C1（快照重录）、C2（`sdk_env` 默认关闭）是 175 的实现细节，本工单不比较录下的快照；
  - C5（目录落在挂载内拒绝启动）和 C8（拒绝 local 的两处）写进 `test_memory_switch.py`；C3（运行成功）、C9（`query_N` 在 MCP server 内解析，只认 `query_database`，解析不到返回工具失败）写进 `test_memory_write.py`；C6（Telegram、Discord 关）、C10（运行开始时的目录检查）写进 `test_memory_read.py`；C7（能看到的连接）写进 `test_memory_api.py`。
  - 契约 4 里快照目录的参数名定为 `memory_dir`。
- **接缝**：不加 `src/` 空壳，照 157。还不存在的模块和属性经辅助去取：先 `assert` 存在再调用，所以今天的失败是 `AssertionError`，不是 `ImportError`。
  - 辅助照抄 `tests/acceptance/settings_support.py` 的 `module_of`、`attr_of`、`has_parameter`、`patch_attr`、`load_config`。
  - 那个文件的 docstring 说明了做法（`settings_support.py:1-25`）。
- **各组的驱动方式**：
  - **评测入口**：照 141 快照组（`tests/acceptance/product_config_support.py`，截停 SDK 传输、捕获 options 和事件），驱动 harbor 的 `data-agent run` 命令行、DAB `run_query`、jaffle、LiveSQLBench。
    - 只断言 Memory 相关的四样：关闭变量、`autoMemoryDirectory`、`remember` 注册、提示词那一节；再加 `version` 的状态和原因。
    - **不比较**录下的快照。快照重录归 175 和主会话（C1）。
  - **`build_options`**：`src/data_agent/agent.py:2550-2778`。env 在 `:2745` 拼，`settings` 在 `:2769`，MCP server 参数在 `:2627-2654`，系统提示词在 `:2731-2739`。DAB 在 `evals/dab.py:528-542` 调它，并在 `:483-504` 写自己的 `version`。
  - **启动拒绝**：照 151 / 157 的做法，走整条 `data-agent web --config F` 并 monkeypatch `uvicorn.run`。参照 cloud 拒绝 local 的现有检查 `cli.py:612-630`。
  - **网页**：`create_app` 加 `TestClient`，替身 `start_run` 记参数（照 `tests/acceptance/test_web_api.py:122`）。`create_app` 签名（`src/data_agent/web/app.py:647-660`）只能往后加带默认值的参数。
  - **IM**：照抄 `im_support.py` / `settings_support.py` 的替身平台，经 `Adapter` 驱动。
  - **收尾入库**：替身 `start_run` 返回一个立刻退出的假进程，并在运行目录写好事件文件（含 `memory_proposal`、`answer`、`result`）。收尾在 `launcher.py:468-486`。
  - **记录**：`record_message`（`agent.py:2858-2925`）直接喂 SDK 消息对象。
  - **MCP 工具**：`data_server`（`mcp_server.py:344-402`）建出服务后调工具。
  - **登录替身**：照抄 157 的（`settings_support.py`）。
- **预期失败的标记**：照 157。
  - 写法：
    ```python
    TICKET_175 = pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="ticket 175: the memory switch is not built yet"
    )
    ```
  - 只接受 `AssertionError`。报错类的断言写成 `try/except` 再 `assert`。
  - 每个带标记的测试至少有一条正向断言，在该标记的工单合入前一直失败。只有否定断言的检查（如"评测入口没有 `remember`"）要和正向断言（如"关闭变量为 `1`"）放在同一个测试里。
  - 夹具自己失败时抛 `RuntimeError`。
- **e2e**：`integration` 标记，`make test-integration` 跑（`pyproject.toml:108-110`）。照 `tests/acceptance/test_mcp_e2e.py` 的写法，题目和数据是我们自己的（ADR-0004、ADR-0005）。断言 spec"验收测试接缝"最后一组；`--resume` 是否重读只记录、不断言。
- **契约**：spec"174 提议、人审的契约"第 1–11 条，由本工单提议，写进对应测试文件的 docstring，最终回复逐项列出。
- 只用 uv。每个 worktree 用自己的 `runs/`。

## Acceptance

- [ ] spec"验收测试接缝"每一组都有断言，落在 Authority 列的文件里；契约 1–11 写在 docstring 里
- [ ] `TICKET_175`…`TICKET_179` 的测试当前都以预期失败通过，没有被跳过的；守门测试当前通过且不带标记
- [ ] 每个预期失败的原因是功能没做，不是夹具或 import 失败。最终回复给每个标记贴一个 `--runxfail` 跑出的真实失败原因
- [ ] 临时写一个参考实现（不提交，结束后 `git status src/` 干净），证明去掉标记后至少 `TICKET_176` 一组能通过。每组至少一个反向检查会失败，例如：
  - 评测入口没设关闭变量；
  - 入库不原子，并发时超过 3 条；
  - 批准时不查容量；
  - 孤儿条目被注入；
  - 运行失败的候选也入库了；
  - 普通用户能看待批建议。
- [ ] `git diff main -- src/` 为空；`git diff main --stat -- tests/acceptance tests/fixtures` 只有新文件
- [ ] `make check` 通过

## Evidence required

贴到最终回复的 Comments：
- `make check` 的输出（`tee` 存文件）。
- `uv run pytest tests/acceptance/test_memory_*.py -v`：每个测试名，XFAIL 还是 PASSED。
- 每个标记的 `--runxfail` 失败原因。
- 参考实现和反向检查的结果。
- 契约 1–11。

真实运行：本工单不调模型，没有交给主会话的。

## Stop conditions

- 某条行为在约定接缝上测不了，或者要加 `src/` 空壳、改已有验收文件才能测。
- 守门测试写出来现在就不通过。
- 断言需要人还没定的选择，而那条既不在 C1–C10，也不属于契约里由本工单提议的细节。
- spec、ADR-0013、decisions.md 互相矛盾，或者和代码不符。
- 第二轮审查修复后仍不过。
- 不停止、不重启本机的 Docker / colima 守护进程。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 3 (rework round 2)
- Review rounds: 1 (rework 2)
- Model spend: $0

## Comments

### 2026-12-08 工单 agent 最终回复（主会话抄入）

**Real run (step 3).** This ticket only adds tests; there is no product behaviour to run.
- Final `make check` (`runs/make-check.txt`, on `c03fb90`):
  - ruff: "All checks passed!"; basedpyright: "0 errors, 0 warnings, 0 notes".
  - pytest: `4652 passed, 3 skipped, 116 deselected, 91 xfailed, 1 warning in 824.95s`.
  - web tests: `Test Files 38 passed (38)`, `Tests 511 passed (511)`; exit 0.
  - The 3 skipped tests are not memory tests.
  - `106c2e3` changes only a docstring; ruff, format and the memory tests were re-run on it.
- Memory tests, `-v` list in `runs/memory-v.txt`: `7 passed, 4 deselected, 91 xfailed`. The 4 deselected are the e2e tests (`integration` marker). There are no skips and no unexpected passes (XPASS).
- `git diff main...HEAD --name-status`: 17 new files, none modified. `git diff main...HEAD -- src evals` is empty. Local main has since moved ahead by one commit (`af39a34`, decisions.md); it is not part of this branch.

**`--runxfail` reasons per marker** (clean source, `runs/runxfail-reasons.txt`). Every failure is an AssertionError saying the feature is missing.

| Marker | Tests | Reasons |
|---|---|---|
| TICKET_175 | 21 | `CLAUDE_CODE_DISABLE_AUTO_MEMORY=None, not 1` (6); `data-agent run has no --memory-off yet` (4) / `--memory-dir yet` (2); `build_options takes no 'memory_dir'` (1); config loader refuses `memory: unknown section` (1); the 8 start-up controls fail because `data-agent web` exits 2 on `memory: unknown section` |
| TICKET_176 | 33 | `no module data_agent.settings.memory yet` (the concurrency test reports the same error from each worker) |
| TICKET_177 | 9 | config loader refuses `memory: unknown section` (9) |
| TICKET_178 | 24 | `memory: unknown section` (11); `assert 'remember' in {tools}` (10); events `['tool_start', 'tool_end']` with no `memory_proposal` (4); `build_options takes no 'memory_dir'` (1) |
| TICKET_179 | 4 | `memory: unknown section` (4) |
| TICKET_181 | — | none: the e2e was never run |
| Guards (unmarked) | 7 | pass today |

**Reference implementations** (throwaway files under `runs/`, never committed; `src/` and `evals/` restored to HEAD afterwards, worktree clean):
- These groups pass unmarked on the final tests:
  - 175 + 176 + 179: 58 passed;
  - the 178 storage tests: 6 passed;
  - the new real-path steer test, with a throwaway 178 steering piece.
- Not shown green on any reference: the cloud-mode sender test (it only reaches `--sender not in the arguments`), and the 177/178 pieces no reference implements:
  - the remember tool;
  - message ids;
  - the platform and run-start location checks.

**Reverse checks.** Each mutation of a reference makes at least one test fail:
- **176:**
  - `non_atomic` → concurrency test (5/5 runs pass on the reference, 5/5 fail with the mutation);
  - `no_capacity` → capacity by bytes and by lines;
  - `chars_not_bytes` → capacity by bytes;
  - `no_orphan_check` → orphan test;
  - `render_ignores_sources` → snapshot test;
  - `ingest_ignores_is_error` → the new "query whose call is an error" case.
- **175:**
  - `eval_no_off_variable` → the evaluation and switch tests;
  - `dab_no_version_memory` → the DAB case;
  - `web_allows_local` → the local-sandbox refusal;
  - `run_allows_local` → the `--memory-dir` refusal (caught by the stderr check);
  - `c5_store_only` → the three runs-directory cases.
- **177:** `snapshot_of_every_source` → the turn and Slack snapshot tests.
- **178:** `ingest_any_result` → error, timeout, no-answer, died and cancelled.
- **179:** `proposals_open_to_all` → the ordinary-person test.

**Contracts 1–11** (full text in the `tests/acceptance/memory_support.py` docstring):
1. Module `data_agent.settings.memory`: `normalized`, `ingest`, `approve`, `decline`, `edit`, `delete`, `proposals`, `memories`, `render`, `MemoryConflict`, `KINDS`.
   - Quota of 3 per run. Each candidate is checked first, then for a duplicate, then against the quota, so only `pending` proposals count.
   - Duplicates are matched on source + kind + normalized text, against pending proposals and active memories, in one transaction.
   - Evidence is this run's message ids, or `query_N` from a successful `query_database` call on the same source.
   - Capacity: 6 KB (UTF-8) or 40 lines per section; the snapshot is limited to 24 KB or 190 lines, dropping trailing sections.
2. Tables `memory_proposals` and `memories`; `SCHEMA_VERSION = 5`.
3. `[memory] enabled` is a deployment key, default false, not in `SETTINGS_KEYS`.
4. Run flags `--memory-dir`, `--memory-dropped`, `--memory-off REASON`; `build_options(memory_dir=None)` decides the four on/off settings.
   - The prompt section is recognised by its naming `mcp__data__remember`.
   - `data-agent web` refuses to start in these cases:
     - local sandbox, naming `sandbox.backend`;
     - store inside a source's docs, a `[skills].dirs` or a `[plugins].dirs` directory, naming `server.db_path`;
     - runs directory in one of those, naming `runs_dir` or `--runs-dir`.
5. `version.memory = {enabled, reason, dropped}`, with reasons in `REASONS`.
6. `memory_proposal` = `{tool_use_id, candidate}`, written right after a successful remember call.
7. `remember` returns `{candidate, message: RECEIVED}`.
8. Message ids are UUIDs made by the server, passed with `--message-id` and `--sender`.
   - A steer is sent as `{id, text, sender}`, and `steer_delivered` carries `sender`.
   - Senders are `slack:<id>` or `local`.
   - With Memory on, the model sees `[message id: <id>]` before each message.
9. `normalized` = NFKC, casefold, collapsed whitespace, strip, trailing `.`/`。` removed.
10. Source order is the order of `[sources.*]` in the config.
11. Routes `/api/memory`, `/api/memory/proposals` (with `evidence`, `approve`, `decline`), PUT and DELETE `/api/memory/{id}`: admin-only, 403 for others, 409 on conflict. `/api/runs/{id}/memory` goes through `check_run`.

**Reviews.** Codex's first run was interrupted, so I re-ran it.
- **Round 1, on `8cbe4e4`.** Codex raised 4 findings and `eng:code-review` raised Standards 1 + Spec 9. Fixed in `b8c7b7c`:
  - removed four unused helpers;
  - the steer test waits until the run has taken the steer;
  - a steer is driven through the real `SteeredTurn` path;
  - a cloud-mode sender test;
  - the docs-dir refusal also covers skills and plugins directories;
  - an admin sees every source's memories;
  - the e2e allows a clarification before approval, retries the cancel, and asserts instead of bare unpacking;
  - the mount guard checks each mount instead of the exact list.
- **Round 2, on `b8c7b7c`.** Codex raised 1 finding and `eng:code-review` raised Spec 6 + Standards 5. Fixed in `c03fb90`:
  - a cancel attempt counts only if the turn ended `cancelled`;
  - the runs-directory half of the location refusal;
  - each concurrency worker has its own call ids;
  - a failed query whose text names a result id is no evidence;
  - the quota order is written into contract 1;
  - removed the unrelated `autoCompactEnabled` assertion;
  - a steer that never arrives fails as an assertion.

**Not fixed, with reasons:**
- **Fixed sleeps before "nothing stored".** No contract defines when storing finishes, and each negative test has a success control in the same test that stores within that wait.
- **`len(rows) == 12` kept.** Contract 1 stores every candidate as one proposal, and the call ids are now distinct.
- **Evidence view content, the M14 audit text, the "未保存" status.** Not in contracts 1–11; they belong in 179's own unit tests.
- **Evaluations share the `no_snapshot` reason with single runs.** Contract 5 is my choice. ⚑ For the human to confirm.
- **Recording `dropped` and the off reasons is marked TICKET_175.** 175 says `version` records the off reason, and 177's Authority calls the run side "175 留的接口" (the interface 175 leaves). The wording is ambiguous. ⚑ For the alignment session.
- **Workspace location for the store and snapshots.** Checked per run (C10, ticket 177).
- **The single-run planted-memory test has no positive control.** One would need a model call.
- **`query_N` strictness.** As C9 states it.
- **The `later` turn still requires an answer.** After approval an answer is the behaviour under test.
- **The duplicated cloud setup and `memory_support.py` size (about 1,770 lines).** Kept local and in line with `settings_support.py`.

主会话：两条 ⚑ 按 dont-block 规则处理，记入 decisions.md——评测入口与单次运行共用 `no_snapshot` 原因照契约 5 接受；`dropped` 和关闭原因的记录归 `TICKET_175`（run 侧 `--memory-dropped`/`--memory-off` 由 175 做，177 只在 launcher 里传）。

### 2026-12-08 主会话：退回（第 1 轮）

退回：原因——175（#179）合入后，176 分支合 main 后的 CI（run 48032262169）有 6 个 `TICKET_178` 测试失败而非 XFAIL：`test_memory_write.py::test_a_run_that_ended_well_has_its_candidate_stored_pending`、`test_a_run_that_did_not_end_well_has_nothing_stored[proposal_error|proposal_timeout|proposal_no_answer|proposal_died]`、`test_a_cancelled_run_has_nothing_stored`，都是 `RuntimeError: timed out waiting for the proposal to be stored / the control's proposal`（`memory_support.py:1131` 的 `wait_until`）。机制：175 让 `[memory]` 配置可读、176 让 `data_agent.settings.memory` 存在后，测试越过了原来的 AssertionError，停在等待 178 的产品行为（收尾入库）上，而这个等待抛 RuntimeError，和本工单"只接受 AssertionError、夹具自己失败才抛 RuntimeError"的规则不符。

修法范围（只执行本工单已定规则，不改契约）：
- 只改异常类型，且只改"等待的条件是产品行为"的那些等待（如等提议入库、等对照的提议）：超时改为 AssertionError（例如 `wait_until` 加一个按调用区分的参数，或产品行为的等待另用一个断言版本）。等夹具自身的（假进程退出、事件文件写好、服务起来、运行结束 `wait_done`）保持 RuntimeError。
- 不改任何断言内容、输入、超时数值、契约。需要改这些才能修就停下交回。
- 审计所有从带标记测试可达的 `raise RuntimeError`（`memory_support.py` 与 `test_memory_*.py` 全部），按中间状态逐个判断：main + 176；再 + 177；再 + 178 或 + 179（两者会并行合入）。凡是"功能没做"会落到 RuntimeError 的都改。
- 新分支：从 origin/main 建（原分支已 squash 合入）。

证据：在一个不推送的临时分支上合并 origin/main 和 `origin/worktree-176-memory-store`，修前、修后各跑 `uv run pytest tests/acceptance/test_memory_*.py -v`；修后 0 failed、0 XPASS，标 177/178/179 的测试都是 XFAIL，175/176 的全 PASSED。只在修复分支上提交 `tests/acceptance/memory_support.py`、`test_memory_*.py` 的改动。`make check` 通过。审查照工作流第 5 步。

### 2026-12-08 工单 agent 最终回复（主会话抄入）

### 2026-12-08 Ticket agent, rework round 1 (branch `worktree-174b-memory-xfail-fix`)

**Reproduced and fixed.** I made a throwaway branch: `origin/main` (`8e1d391`) merged with `origin/worktree-176-memory-store` (`3a1aaa2`). It was never pushed, and I deleted it afterwards.

| State | Ran | Result |
|---|---|---|
| Before the fix | `uv run pytest tests/acceptance/test_memory_*.py -v` | `6 failed, 61 passed, 4 deselected, 31 xfailed` (`runs/before-fix.txt`) |
| After the fix | same | `61 passed, 4 deselected, 37 xfailed`: 0 failed, 0 XPASS, 0 skipped (`runs/after-fix.txt`) |

- **Before:** the 6 failures were the CI ones. All were `RuntimeError: timed out waiting for the proposal to be stored / the control's proposal` (from `memory_support.py:1131`).
- **After, by file:**
  - PASSED: `test_memory_switch` 17 and `test_memory_eval_off` 4 (all of TICKET_175); `test_memory_store` 33 (all of TICKET_176); 7 safety tests in `test_memory_read` that carry no marker.
  - XFAIL: `test_memory_read` 9 (TICKET_177), `test_memory_write` 24 (TICKET_178), `test_memory_api` 4 (TICKET_179).
- **After `1008cc2`:** I re-ran `test_memory_write.py` alone on the same merge: `24 xfailed` (`runs/after-fix-write.txt`).
- **`--runxfail` on the 6 storage tests after the fix** (`runs/runxfail-storage.txt`): `AssertionError: timed out waiting for the control's proposal` 5 times, and `AssertionError: timed out waiting for the proposal to be stored` once.

**`make check`** (run on `f61a04b`, saved in `runs/make-check.txt`):
- ruff: "All checks passed!"; basedpyright: "0 errors, 0 warnings, 0 notes".
- pytest: `4705 passed, 3 skipped, 116 deselected, 70 xfailed`. The 3 skips are not memory tests.
- web: `Tests 511 passed (511)`.
- `1008cc2` changes one call site. For it I ran ruff check and format plus the write-test re-run above, not a second full `make check`.

**Check of every `raise RuntimeError` that marked tests can reach** (`memory_support.py`, `test_memory_*.py`):
- **Main + 176:** the `--runxfail` run (`runs/runxfail-176.txt`) showed the 6 storage waits were the only `RuntimeError`s; every other failure was already an `AssertionError`. After the fix, the Spec reviewer ran `--runxfail` on the read, write and api tests: 37 failures, all `AssertionError`.
- **Main + 176 + 177:** 177 changes only the run-start path. The 178 tests still stop on assertions: `remember` missing, no Memory section in the prompt, `--sender` missing. The storage waits now fail with `AssertionError`.
- **Adding 178, or 179, on top:**
  - 178 adds no routes, so the 179 tests still fail on 404/405.
  - 179 adds no storing at run end, so the storage tests still stop at the `AssertionError` waits.
- **Left as `RuntimeError` (setup, not the feature):**
  - "the proposal event": the fake run writes `memory_proposal` itself;
  - `wait_done`, `recorder.wait`, and "the IM/Slack turn to start": existing run lifecycle;
  - "server did not start";
  - `seed_memories`, which depends only on 176;
  - `read_events` / `version_of`;
  - `queried`, which checks the existing `query_database` result id.
- `test_memory_e2e.py` has its own `wait_until`, which already raises `AssertionError`.

**Reviews:**
- `da-review main`: no findings (`runs/da-review.txt`). Codex also checked separately that `wait_until` times out with the right error type for each option and still passes on callback errors.
- `eng:code-review main`, Standards: no hard violations. Three judgement calls:
  1. The steer test still converted the error by hand. Fixed in `1008cc2`.
  2. A sibling helper (`test_chat_e2e.py:157`) uses `error: type[Exception]` where this one uses a bool. Not fixed: the ticket says to copy helpers into this file rather than share them, both forms are explicit, and the bool marks setup waits versus feature waits, which is the line this rework is about.
  3. `wait_until` has no direct test. Not fixed: the evidence is the before/after pytest runs above, and Codex's separate check covered each exception type.
- `eng:code-review main`, Spec: pass. Nothing missing and no scope creep. One nit, the steer-wait duplication, is the same one fixed in `1008cc2`.

### 2026-12-08 主会话：退回（第 2 轮）

退回：原因——服务器上真实模型跑 `test_memory_e2e.py`（`--runxfail`，main `d95a94f`）：3 passed、1 failed。失败的是 `test_a_cancelled_run_stores_nothing`（`test_memory_e2e.py:326` `assert proposals(server, run_id) == []`），实际返回一行 `{'id': None, ..., 'status': 'unsaved'}`。取消本身正确：`/cancel` 200、轮次 `cancelled`、事件文件有 1 条 `memory_proposal` 且无 `result`；设置库里没有这次运行的任何提议（只有别的测试批准过的 1 行）。原因：179 的 `GET /api/runs/{id}/memory` 按 M9 把从未入库的候选列为 `unsaved`（`id: None`），180 的前端据此显示"未保存"；契约 11 只写了"该运行的提议"，本测试把"什么都没存"读成了空列表。

修法（照 M9 与契约 11，不改其他契约）：取消那条测试的断言改为"没有任何已入库的提议"——返回的每一行都是 `status == "unsaved"` 且 `id is None`（或直接查设置库里该 run 没有行），并保留"取消真的发生了"的前置断言。同时检查 `test_memory_e2e.py` 与 `memory_support.py` 里其他把路由空列表当"没入库"的地方（如普通问数那条：它本来就没有候选，`[]` 仍然对，保持）。只改断言的判定方式，不改输入、超时、流程。

证据：本地 `make check`；e2e 不在本地跑（要模型），由主会话在服务器复跑。新分支从 origin/main 建（原分支已合入）。

### 2026-12-08 工单 agent 最终回复（主会话抄入）

### 2026-12-08 Ticket agent, rework round 2 (branch `worktree-174c-memory-e2e-cancel`)
- **Commits:**
  - `356f938`: the cancelled run's check becomes "no stored proposal" (M9, C15).
  - `b1d8f3f`: the same check written the way the contract words it, `status == "unsaved"` and `id is None` (review nit).
  - `git diff main...HEAD --stat`: only `tests/acceptance/test_memory_e2e.py`, 3 lines added and 1 removed.
- **Other uses of the route checked:**
  - The plain question at `:284` has no candidate, so `== []` stays.
  - `:249` and `:268` only filter `pending` rows.
  - `memory_support.py` never compares the route's result with an empty list.
- **`make check`** (on `356f938`, saved in `runs/make-check.txt`):
  - ruff: "All checks passed!"; basedpyright: "0 errors, 0 warnings, 0 notes".
  - pytest: `4848 passed, 3 skipped, 116 deselected`.
  - web: `Tests 511 passed (511)`; exit 0.
  - On `b1d8f3f` (which only rewrites the check) I re-ran ruff check, ruff format and basedpyright on the file: all clean.
  - `pytest -m integration --collect-only`: all 4 e2e tests collect.
- **Real run:** none here; it needs the model. The main session re-runs `test_memory_e2e.py` on the server (`--runxfail`).
- **Reviews:**
  - `da-review main` (on `356f938`): no findings ("No actionable defects found"; `runs/da-review.txt`).
  - `eng:code-review main`, Standards: no hard violations. One nit: use `is None` and state the check the positive way. Fixed in `b1d8f3f`.
  - `eng:code-review main`, Spec: nothing missing and no scope creep. The same `is None` nit, fixed in `b1d8f3f`.

### 2026-12-08 主会话：服务器复跑 e2e（`b1d8f3f`，子 agent）

`uv run --no-sync pytest -m integration tests/acceptance/test_memory_e2e.py --runxfail -v`：`4 passed in 163.44s`（口径提议→批准→新对话用上、普通问数不提议、取消的运行不存、单次运行读不到预置记忆）。取消的运行有 1 条 `memory_proposal`、无 `result`，设置库里没有它的行。花费 $0.0234。
