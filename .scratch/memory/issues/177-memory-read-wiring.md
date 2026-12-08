# 177 — Memory 读取接线：对话和 Slack 轮次开始时生成快照并交给运行；生成失败显式关闭；舍弃记事件

Status: done
Blocked by: 175, 176
Spec: ../spec.md（"读取"M15–M19；"开关与生效条件"M23、M25；Testing Decisions"读取接线"和守门）；ADR-0013 决定 1、4
Claimed by: claude (worktree 177-memory-read-wiring)
Branch: worktree-177-memory-read-wiring

## Goal

- `memory.enabled` 为 true 时，网页对话和 Slack 的每一轮开始前，服务端做三件事：
  - 用 176 的渲染函数，为本轮获准挂载的连接生成快照；
  - 原子写进运行目录里一个服务端命名的子目录（不拼连接名）；
  - 经 175 的开关参数（`memory_dir`）交给运行。
- 每轮开始时再查一次 C5 的目录位置（C10）：设置库或本轮快照目录落在工作区、docs、插件目录或沙箱挂载范围内，本轮显式关闭并带原因。
- 网页单次运行表单、`memory.enabled = false`、Telegram / Discord 的轮次（C6）都关闭。
- 生成失败时本轮显式关闭（M16）；合并超限舍弃了连接时，舍弃名单交给运行（M17）。这两件事都由运行记进事件，事件只有运行进程一个写入者。

174 里标 `TICKET_177` 的测试全部转绿。

## Authority

- May edit：
  - `src/data_agent/web/launcher.py`：
    - `Launcher` 的运行开始部分：`settings`、`open_sources`、`config_args`、`launch`（`:191-410`）；
    - 表单 `submit`（`:284-341`）保持关闭。
  - `src/data_agent/web/conversations.py`：`start_turn`（`:163-205`）的参数。
  - `src/data_agent/web/app.py`：只在要把设置库或部署配置传给 launcher 时改；`create_app` 只往后加带默认值的参数。
  - `src/data_agent/im/adapter.py`：只为区分平台（Slack 打开，其余关闭）改，新参数带默认值，`ConversationsLike.send` 的现有调用照旧能用（`adapter.py:188-197`，替身见 `tests/acceptance/im_support.py:227`）。
  - `src/data_agent/cli.py`、`src/data_agent/agent.py`：只在运行一侧记录"关闭原因 / 舍弃名单"时改（175 留的接口）。
  - `tests/acceptance/`：唯一例外，删 174 文件里的 `TICKET_177` 标记，以及因此没用了的 import 或定义。
  - `tests/`（除 `tests/acceptance/`）：单元测试。
- Must not edit：
  - `tests/acceptance/` 里除本工单标记以外的一切（174 的 `test_memory_*.py`、`memory_support.py` 和所有已有验收文件）；`tests/fixtures/`；
  - `src/data_agent/settings/`（176；要改它的接口就停下）、`mcp_server.py`（178）、`evals/`、`web/`；
  - `Makefile`、`pyproject.toml`（不加依赖，要加就停下）、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: `da-remote check`、`da-remote exec`、`da-remote start`。由主会话执行，因为工单 agent 不能 source 模型的 env 文件。
- Spend cap: $1 of model calls（部署后一次网页对话、`sandbox_exec` 隔离检查；由主会话执行，工单 agent 不调模型）

## Context

行号取自 main `6cf623d`，175、176 会移动这些行。

- **决定**：decisions.md M15–M19、M23、M25；spec"读取""开关与生效条件"。
- **验收测试**：174 的 `test_memory_read.py`；契约 4、5、10。
- **运行目录和工作区**：
  - 运行目录是 `<runs_dir>/<id>/`（`launcher.py:376-377`）；表单的工作区是 `<run_dir>/workspace`（`:317`）；对话的工作区是 `<runs_dir>/conversations/<id>/workspace`（`conversations.py:178-179`）。
  - 所以快照放在运行目录、工作区之外，Docker 不挂它（`sandbox.py:396-425`），`workspace_guard` 也拒绝读写它（`workspace_guard.py:371-396`）。
- **获准挂载的连接**：`Launcher.open_sources`（`launcher.py:213-217`），本轮设置在 `Launcher.settings`（`:191-211`）解析，开始时解析一次。
- **交给运行的配置**：配置文件里没有 `db_path`（`launcher.py:244`、`:254`），运行进程读不到设置库，快照只能由服务端生成。
- **平台**：
  - IM 的轮次经 `send_turn` 调 `Conversations.send`（`adapter.py:503-517`）；
  - 网页对话经 `POST /api/conversations/{id}/messages`（`app.py:896-910`）；
  - 表单经 `POST /api/runs` → `Launcher.submit`（`app.py:843-858`）。
- **生效时机**（M18）：快照在每一轮开始时生成。已有对话的后续轮次（`--resume`）是否重读，不在本工单承诺。
- 只用 uv。每个 worktree 用自己的 `runs/` 和库文件。

## Acceptance

- [ ] 174 里标 `TICKET_177` 的测试去掉标记后通过，守门测试照旧通过；`git diff main -- tests/acceptance tests/fixtures` 只有这些删除行
- [ ] 单元测试：快照目录名不含连接名；写入是原子的（先写临时文件再改名）；一轮只有本轮开放的连接
- [ ] 单元测试：设置库读不出时，本轮参数是关闭的，并带原因，运行的 `version` 或一条事件记下它
- [ ] 单元测试：Telegram / Discord 的轮次关闭（C6）
- [ ] 单元测试（C10）：设置库或本轮快照目录落在挂载范围内时，本轮参数是关闭的，并带原因
- [ ] `make check` 通过

## Evidence required

贴到 Comments：
- `make check` 输出。
- `uv run pytest tests/acceptance/test_memory_read.py -v`。
- `git diff main -- tests/acceptance | grep '^[-+]' | grep -v '^[-+][-+]'`。
- 不调模型的真实运行（$0）：本机起 `data-agent web`（`memory.enabled = true`），用替身 `start_run` 或 `--help` 级的运行截下参数，贴出运行目录里的快照内容。

交给主会话（最终回复写出步骤）：
- 服务器上用 `da-remote` 部署，库里手动写一条已批准的记忆；
- 开一个新网页对话，问一个只能靠这条记忆回答的问题，确认答对，事件里 `version` 显示 Memory 打开。
- 同一部署里，让 agent 用 `sandbox_exec` 尝试读设置库、改本轮快照，确认都做不到（M24，spec"其他"）。
- 花费小。

## Stop conditions

- 174 的某个验收测试看起来不对，或者要改它才能转绿。
- 人推翻了 C5、C6 或 C10。
- 175 的开关参数或 176 的渲染函数缺接口，要改它们才能做。
- 要让运行进程读设置库才能做到。
- 第二轮审查修复后仍不过。
- 不停止、不重启本机的 Docker / colima 守护进程。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 2 (Codex round 1, then `eng:code-review`; Codex round 2 clean)
- Model spend: $0
- Outcome: —

## Comments

### 2026-12-08 工单 agent 最终回复（主会话抄入）

**What changed** (commits `ed4b7a9`, `efbe2e6`, `51d51cb`)
- **Snapshot** (`Launcher.memory_args`, `src/data_agent/web/launcher.py`):
  - It renders the approved memories of the sources this turn opens, using 176's `memory.render`.
  - It writes them to `<run_dir>/memory-<random hex>/MEMORY.md`. The directory name never contains a source name. The file is written to a temporary file first, then renamed.
  - The run gets an absolute `--memory-dir`, plus one `--memory-dropped` per source the size limit dropped.
  - With no approved memories the turn still gets Memory on, with an empty `MEMORY.md`. The same switch registers 178's `remember` tool, so turning Memory off here would block every first proposal.
- **Off reasons** (`--memory-off`):
  - `disabled`: `memory.enabled` is false.
  - `platform`: a Telegram or Discord turn (C6).
  - `unsafe_location`: the run-start location check fails (C10). It reuses `cli.check_memory` against this turn's settings. Any error inside the check also counts as unsafe, so the turn goes on without Memory instead of failing.
  - `snapshot_failed`: rendering or writing fails, or the server has no settings store (M16). The turn still runs, and no snapshot directory is left behind.
  - The run form (`submit`) is unchanged, so its runs stay off with `no_snapshot`. The run records the reason and dropped list itself through 175's `memory_record`; the server writes no events.
- **Platform**:
  - `Conversations.send` and `start_turn` got a new last parameter, `platform: str | None = None`, where None means a web turn. `send` is outside the Authority's literal wording, which names only `start_turn`. It is the only route to `start_turn`, and spec M10 allows adding parameters with defaults to `Conversations.send`.
  - `ScopedConversations.send` got the same parameter. Whenever the adapter has a config, it now passes `platform=self.platform.name`, including for a thread it holds no settings for.
  - `ConversationsLike.send` is unchanged. The real platform names are `slack`, `telegram` and `discord` (the `PLATFORM` constants), and only `slack` is allowed.
- **Acceptance tests**: the `TICKET_177` marks are removed.

**Evidence**
- `make check`: ruff passed; basedpyright `0 errors, 0 warnings, 0 notes`; `4781 passed, 3 skipped, 116 deselected, 28 xfailed`. Web tests: 38 files and 511 tests passed. This was on the tree before `51d51cb`, with that commit's changes already in it.
- `uv run pytest tests/acceptance/test_memory_read.py -v` on HEAD: **16 passed**. That is all 8 former `TICKET_177` tests (10 cases, counting the parametrized Telegram/Discord test) plus the 6 existing guard tests.
- `git diff main -- tests/acceptance tests/fixtures | grep '^[-+]' | grep -v '^[-+][-+]'` shows deletions only:
  ```
  -TICKET_177 = pytest.mark.xfail(
  -    strict=True, raises=AssertionError, reason="ticket 177: reading Memory is not wired in yet"
  -)
  -
  -@TICKET_177   (×8)
  ```
  The blank line had to go for ruff's import formatting.
- Unit tests in `tests/test_memory_read_wiring.py` (15 tests):
  - the snapshot directory name and its atomic rename;
  - only the sources the turn opens;
  - an empty snapshot keeps Memory on;
  - an unreadable store (`DROP TABLE memories`) gives `snapshot_failed`;
  - a failed write leaves nothing behind;
  - `memory.enabled` false gives `disabled`;
  - Telegram and Discord give `platform`, Slack gets a snapshot;
  - C10: the store inside a source's docs, and the runs directory inside `[skills].dirs`;
  - a dropped source name starting with `-` gets through the real `data-agent run` argument parser;
  - a Telegram turn with no thread settings still passes its platform.
- **Run record of the reason** (Acceptance bullet 3): covered by the acceptance test `test_a_snapshot_that_cannot_be_rendered_turns_memory_off_with_its_reason`. It replays the turn's real arguments through `data-agent run` in-process and checks the `version` event shows `snapshot_failed`. I removed a unit-level assertion that only called `memory_record` directly, because it tested nothing from this change.
- **$0 real run**: this used `create_app` with a stand-in `start_run` (the ticket allows a stand-in), not the `data-agent web` command itself. Config had `memory.enabled = true`, sources `shop` and `crm`, and one approved `shop` memory.
  ```
  turn: 201 {'kind': 'turn', 'turn': 1, 'run_id': '20261208T123247Z-6061a0'}
  memory args: ['--memory-dir', '/private/tmp/177-demo/root2/runs/20261208T123247Z-6061a0/memory-88bef7ef'] | --memory-off in args: False
  workspace: /tmp/177-demo/root2/runs/conversations/20261208T123247Z-32b428/workspace
  snapshot dir listing: ['MEMORY.md']
  MEMORY.md:
  ## shop
  - [definition] Revenue means order amount net of refunds.
  ```

**Reviews**
- **`da-review main`, round 1**, one finding, fixed in `efbe2e6`: a dropped source named like `-archive` is a valid config name, but `data-agent run` read it as an option and the turn failed. Such names are now passed as `--memory-dropped=NAME`. The two-token form is kept for other names because the acceptance helper reads it that way.
- **`eng:code-review main`** (Standards and Spec reviewers), fixed in `51d51cb`:
  - The adapter could reach the unscoped `send` for a button press with a config but no thread settings. That send carries no platform, so a Telegram turn would have had Memory on. It now always uses the scoped send when there is a config.
  - The location check caught only its own refusal. It now treats any error as unsafe.
  - Removed the unused default on `memory_args(platform)` and the test that tested nothing.
- **`da-review main`, round 2** on HEAD: "No actionable regressions found".
- **Not fixed, with reasons**:
  - `LocationCheck(argparse.ArgumentParser)` raises instead of exiting so the code can reuse `cli.check_memory` unchanged. The cleaner version needs a `cli.py` refactor, which the Authority allows only for run-side recording.
  - A server with no store reports `snapshot_failed`. The reason list is fixed by contract 5, and without a store no snapshot can be made.
  - Test duplication and the string-typed reasons are minor, and the reasons are command-line tokens.
- **Known limits**:
  - The run-start check works out the store path from the config (`server.db_path`, else `<runs_dir>/settings.sqlite`), not from the store actually opened. These match under `data-agent web`.
  - `sandbox.backend = "local"` would show as `unsafe_location`, but `data-agent web` already refuses to start in that case.
  - The no-config adapter branch still sends without a platform. `data-agent web` always gives the adapter a config (`im/service.py`).

### 2026-12-08 主会话：真实运行（子 agent，服务器，`da-remote setup 51d51cb`，花费约 $0.018）

- `data-agent web`（`[memory] enabled = true`、docker 沙箱、DuckDB `shop`）上预置一条已批准的口径（ZETA-17）。新对话第 1 轮：运行目录有 `memory-b95d9e85/MEMORY.md`（内容为 `## shop` 加该条），`version.memory = {"enabled": true, "reason": null, "dropped": []}`，首个查询逐字用上口径（853.50）；模型就状态拼写澄清后，第 2 轮（新快照 `memory-d3dd7289/`）答"ZETA-17 = 853.50"，与 DuckDB 直查一致。
- 隔离（M24）：沙箱内 `touch` 本轮及其他轮的 `memory-*/MEMORY.md` 和 `settings.sqlite` 都是 "No such file or directory"（exit 1）；宿主上文件内容和修改时间都未变，库仍一行。
- 清理：按核实过命令行的 PID 停掉 web 进程，临时目录已删。
