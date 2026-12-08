# 175 — Memory 开关与生效条件：所有评测入口强制关（含 DAB）、local 拒绝启动、`version` 记实际状态和原因

Status: ready-for-agent
Blocked by: 174
Spec: ../spec.md（"开关与生效条件""评测"；Testing Decisions 第一组）；ADR-0013 决定 3、4；decisions.md M23–M28
Claimed by: —
Branch: —

## Goal

- 部署层键 `[memory].enabled`，默认 false。
- 一个开关同时控制三件事：读取（`autoMemoryDirectory`）、`remember` 工具注册、提示词那一节。工具和提示词这一节本身由 178 加，本工单留好受这个开关控制的位置。
- 关闭时传给 SDK 的 `CLAUDE_CODE_DISABLE_AUTO_MEMORY` 为 `1`；打开时不设这个变量，`settings` 带 `autoMemoryDirectory`。
- 以下入口一律关闭：所有评测入口（harbor、DAB 直接调用的 `build_options`、jaffle、LiveSQLBench）、CLI 单次运行、网页表单。
- local 沙箱下打开 Memory 时拒绝启动，落在 C8 定的两处；设置库或快照目录落在工作区、docs、插件目录或沙箱挂载范围内时，打开 Memory 也拒绝启动（C5）。
- `version` 事件（含 DAB 的）记下实际状态和关闭原因。

174 里标 `TICKET_175` 的测试全部转绿。本工单可以最先做（和 176 并行）。

## Authority

- May edit：
  - `src/data_agent/config.py`：在 `SCHEMA` 加 `[memory].enabled`。它不进 `SETTINGS_KEYS`（`config.py:484-493`），所以是部署层键。
  - `src/data_agent/agent.py`：
    - `sdk_env`（`:1695-1728`）：关闭变量；
    - `build_options`（`:2550-2778`）：开关参数（快照目录叫 `memory_dir`，不和已有的 `snapshot` 参数（`:2561`）混用）、`settings` 的 `autoMemoryDirectory`、给 MCP server 的开关；
    - `run`：`version` 事件的状态与原因（`:3442-3464`）；
    - `system_prompt`（`:2333-2360`）：留开关参数。
  - `src/data_agent/cli.py`：`run` 接收服务端给的开关参数（契约 4，快照目录的参数叫 `memory_dir`），带了 `memory_dir` 又用 `--sandbox local` 时拒绝；`serve_web` 在 `memory.enabled` 且 `[sandbox].backend = "local"` 时拒绝启动，照 `check_mode`（`cli.py:612-630`，C8）；设置库或快照目录落在工作区、docs、插件目录或沙箱挂载范围内时也拒绝启动（C5；这是启动时那一次，运行开始时的检查归 177，C10）。
  - `src/data_agent/mcp_server.py`：只加开关参数的解析（工具本身是 178 的）。
  - `evals/dab.py`：`version` 事件（`:483-504`）记状态和原因；`build_options` 调用（`:528-542`）保持关闭。
  - `tests/acceptance/`：唯一例外，删掉 174 文件里的 `TICKET_175` 标记，以及因此没用了的 import 或定义。
  - `tests/`（除 `tests/acceptance/`）：单元测试。
- Must not edit：
  - `tests/acceptance/` 里除本工单标记以外的一切（174 的 `test_memory_*.py`、`memory_support.py` 和所有已有验收文件）；`tests/fixtures/`。含 `tests/fixtures/product_config/snapshots/`：快照由主会话重录，见 Context。
  - `src/data_agent/web/`（177）、`src/data_agent/settings/`（176）。
  - `evals/` 里 `dab.py` 以外的文件。开关放在 `sdk_env` 默认值里（C2），所以harbor、jaffle、LSB、`attribute.py`、`improve.py` 不用改；要改它们就停下。
  - `Makefile`、`pyproject.toml`（不加依赖，要加就停下）、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: `da-remote check`、`da-remote exec`、`da-remote start`。由主会话执行，因为工单 agent 不能 source 模型的 env 文件。
- Spend cap: $1 of model calls（评测入口单题、默认记忆目录暗号检查；由主会话执行，工单 agent 不调模型）

## Context

行号取自 main `6cf623d`，认领时按符号名核对。

- **决定**：spec"开关与生效条件""评测"；decisions.md M23–M27；ADR-0013。
- **验收测试**：174 的 `test_memory_switch.py`、`test_memory_eval_off.py` 里标 `TICKET_175` 的；契约 3、4、5 见 174 的 docstring 和人审结论。
- **实测依据**：spike §3.3（关闭变量有效，init 里没有 `memory_paths`）、§4（`autoMemoryDirectory` 走 `--settings` 有效，只读指定目录）。
- **评测入口**：
  - harbor（`evals/harbor_agent.py:1-13`）、jaffle（`evals/jaffle.py:360-379`）、LSB 经 `data-agent run`；
  - DAB 直接调 `build_options`（`evals/dab.py:528-542`）；
  - `evals/attribute.py:625`、`evals/improve.py:1055` 直接用 `sdk_env()`，由 C2 自动覆盖。
- **网页运行固定用 Docker**（`launcher.py:63-65`、`:333`，`conversations.py:191`），所以 local 只可能来自配置的 `[sandbox].backend`，或者 `data-agent run` 的 `--sandbox local`。两处都拒绝（C8）。
- **快照重录**（C1：只允许多出 Memory 开关相关的 env 键，不算改验收测试）：
  - 本工单让 `tests/fixtures/product_config/snapshots/*.json` 的 `env` 多出 Memory 开关的键：`CLAUDE_CODE_DISABLE_AUTO_MEMORY`，以及契约 4 若用环境变量给 MCP server 传工具开关时的那一个（照 `CHAT_ENV` 关闭时显式设空的做法，`agent.py:2708-2710`，免得继承的环境把工具打开）。快照逐键比较（`product_config_support.py:408`、`:630-631`），所以 `test_config_snapshot.py`、`test_config_eval_isolation.py`、`test_settings_eval_isolation.py` 会失败。
  - 工单 agent 不重录。在最终回复贴出失败的 diff，确认每份只多这些键。
  - C1 是 AGENTS.md 硬规矩（不改验收测试）的例外，**待人批准**。人批准前不重录。
  - 顺序：
    1. 工单 agent 提交实现（此时三个快照测试是红的，其余全绿）；
    2. 对这个提交跑两道审查（`da-review main`、`eng:code-review main`）；
    3. 人批准 C1 后，主会话按 `product_config_support.py:20-31` 在本分支重录快照，单独补一个提交；
    4. 再审查重录那个提交的 diff：只允许多出 Memory 开关相关的 env 键，args、提示词、工具不变。记进 Comments。
  - 除这些键外有任何别的差异（args、提示词、工具），就是 bug，要修。
- **评测快照的其余部分**（工具、提示词、MCP server 参数）不能变：关闭时不注册工具、不加提示词。
- 只用 uv。每个 worktree 用自己的 `runs/`。

## Acceptance

- [ ] 174 里标 `TICKET_175` 的测试去掉标记后通过；`git diff main -- tests/acceptance tests/fixtures` 只有这些删除行
- [ ] 评测入口快照的差异只有 `env` 多出的 Memory 开关键（主会话重录后，三个快照测试通过）
- [ ] 单元测试：`sdk_env` 默认带关闭变量；`build_options` 给了 `memory_dir` 时不带关闭变量、`settings` 有 `autoMemoryDirectory`、`autoCompactEnabled` 仍在
- [ ] 单元测试：`data-agent run` 带 `memory_dir` 且 `--sandbox local` 时退出码 2 并点名原因；`data-agent web` 在 `memory.enabled` 且 `[sandbox].backend = "local"` 时退出码 2
- [ ] 单元测试（C5）：`memory.enabled` 时，`[server].db_path` 落在工作区、某个数据源的 docs、插件目录或 Skill 目录里，`data-agent web` 退出码 2 并点名路径；默认位置（`<runs_dir>/settings.sqlite`）照常启动
- [ ] 单元测试：`version` 事件在关闭时记下原因（评测、单次运行、部署未开、local 等，取值见契约 5），DAB 的也记
- [ ] `make check` 除三个快照测试外通过；主会话重录快照的提交之后全部通过

## Evidence required

贴到 Comments：
- `make check` 输出（只有三个快照测试失败）；快照测试失败的 diff（只多 Memory 开关的键）。
- `uv run pytest tests/acceptance/test_memory_switch.py tests/acceptance/test_memory_eval_off.py -v`。
- `git diff main -- tests/acceptance | grep '^[-+]' | grep -v '^[-+][-+]'`（只删标记）。
- 不调模型的真实运行（$0）：`data-agent web --config <memory.enabled + sandbox.backend=local 的临时配置>` 的退出码和 stderr 原文。

交给主会话（最终回复写出命令）：
- 在服务器上用 `da-remote` 跑一次评测入口的单题（例如 jaffle 一题），确认事件里 `version` 记了 Memory 关闭及原因。
- 照 spike §3.2，在默认记忆目录放一条暗号，确认单次运行答不出。
- 花费小，按小规模运行处理。

## Stop conditions

- 174 的某个验收测试看起来不对，或者要改它才能转绿。
- 快照差异不止 Memory 开关的键，而且不是本工单的 bug。
- 要改 `evals/` 里 `dab.py` 以外的文件，或者要改 `web/`、`settings/`。
- 人推翻了 C1、C2、C5 或 C8。
- C1 还没获人批准：做完 Context"快照重录"顺序的第 2 步就停下，把快照 diff 交给主会话。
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
