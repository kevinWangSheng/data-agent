# 177 — Memory 读取接线：对话和 Slack 轮次开始时生成快照并交给运行；生成失败显式关闭；舍弃记事件

Status: ready-for-agent
Blocked by: 175, 176
Spec: ../spec.md（"读取"M15–M19；"开关与生效条件"M23、M25；Testing Decisions"读取接线"和守门）；ADR-0013 决定 1、4
Claimed by: —
Branch: —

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

- Attempts: 0
- Review rounds: 0
- Model spend: $0 (data-agent model calls only, read from run event files; Claude Code / Codex subscription usage is not recorded)
- Outcome: — (accepted | returned)
- Human review minutes: — (filled by the human at merge, optional)

## Comments
