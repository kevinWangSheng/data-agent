# 181 — Memory：文档、部署示例、真实模型端到端验收、Slack 手动演示

Status: done
Blocked by: 178, 179, 180
Spec: ../spec.md（"验收"；Testing Decisions"真实模型端到端"；"读取"M18；"评测"M27）；ADR-0013
Claimed by: claude-code (opus 5.5) 2026-12-08
Branch: worktree-181-memory-docs-and-e2e

## Goal

- **文档**：
  - `README.md`：Memory 是什么、怎么打开；评测一律强制关。成绩表注明 DEB、DAB、LSB 的已有分数不重跑、原样保留，依据是"以后的评测都强制关闭"（M27）。
  - `docs/setup.md`：`[memory].enabled`、生效条件（网页或 Slack 对话 + Docker）、local 拒绝启动、权限、生效时机（M18）。
  - `docs/deploy.md`：部署时打开 Memory；设置库和快照的位置（M24）。
  - `deploy/config.example.toml`：打开 `[memory] enabled = true`（M23）。
- **真实模型端到端**：主会话在服务器上跑 174 的 `test_memory_e2e.py`，转绿后删掉 `TICKET_181` 标记。
- **`--resume` 实测**：是否重读记忆，实测结果写进文档，不作承诺（M18）。
- **Slack 手动演示步骤**：写进最终回复，由主会话部署后照做（M28）。

## Authority

- May edit：
  - `README.md`、`docs/setup.md`、`docs/deploy.md`、`deploy/config.example.toml`；
  - `tests/acceptance/test_memory_e2e.py`：唯一例外，只删 `TICKET_181` 标记，以及因此没用了的 import 或定义。
- Must not edit：`src/`、`evals/`、`web/`、`skills/`、`tests/acceptance/` 里除本工单标记以外的一切（174 的 `test_memory_*.py`、`memory_support.py` 和所有已有验收文件）；`tests/fixtures/`、`Makefile`、`pyproject.toml`（不加依赖，要加就停下）、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。文档里不写密钥和服务器 IP。
- Server access: `da-remote check`、`da-remote exec`、`da-remote start`。由主会话执行，因为工单 agent 不能 source 模型的 env 文件。
- Spend cap: $3 of model calls（e2e、`--resume` 实测、Slack 演示；按小规模运行处理）

## Context

- **决定**：decisions.md M18、M23、M24、M27、M28；spec"验收"。
- **e2e 的写法**：`test_memory_e2e.py` 由 174 写（`integration` 标记，`make test-integration` 跑，`pyproject.toml:108-110`、`Makefile:30-31`）。
- **README 的结构**：成绩在 `README.md:15` 的 `## Results` 表，限制在 `## Limitations`（`:533`）。
- **部署示例现状**：`deploy/config.example.toml` 没有 `[memory]`；设置库和运行目录在同一个绑定卷上（`deploy/docker-compose.yml:63`）。
- **生效时机**（M18）：只保证对之后新建的对话生效；关闭开关也清不掉已注入对话历史的内容。
- **Slack 演示**（M28）：在 Slack 里声明一条口径 → 运行结束 → 网页设置页批准 → Slack 开新线程问，用上它。

## Acceptance

- [ ] `test_memory_e2e.py` 在服务器上去掉标记后通过（主会话跑）；`git diff main -- tests/acceptance` 只有删标记的行
- [ ] README、`docs/setup.md`、`docs/deploy.md`、部署示例写了 Goal 列的内容；README 注明已有分数不重跑
- [ ] `--resume` 的实测结果写进 `docs/setup.md`
- [ ] `make check` 通过

## Evidence required

贴到 Comments：
- `make check` 输出。
- 主会话：服务器上（`da-remote`）`make test-integration` 里 `test_memory_e2e.py` 的输出，以及花费（从事件文件读）。
- 主会话：`--resume` 实测的命令和结果；Slack 演示的截图或消息原文。

## Stop conditions

- e2e 失败、原因在 175–179 的实现里：退回对应工单，不在本工单修代码。
- 花费到 $3。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 1
- Model spend: $0 by this agent (the main session's server runs: e2e $0.025, `--resume` about $0.013)
- Outcome: —

---

## Comments

### 2026-12-08 主会话：给本工单的实测结果（服务器，main `d95a94f`，子 agent）

- **e2e**（`uv run --no-sync pytest -m integration tests/acceptance/test_memory_e2e.py --runxfail -v`，env 在服务器命令内 source）：`1 failed, 3 passed in 180.92s`。通过：口径提议 → 批准 → 新对话用上（"20 big orders … using the saved definition"）；普通问数不提议；单次运行读不到预置记忆。失败：取消的运行那条，原因在 174 的断言（见 174 退回第 2 轮），不是 175–179 的实现。花费 $0.025。
- **`--resume` 实测**（M18）：对话 A 第 1 轮快照为空；随后批准一条新口径（"jade order = amount ≥ 77"）；第 2 轮进程参数带 `--resume 3851fa73-…`（同一会话），运行目录有新快照 `memory-2c07fe12/MEMORY.md` 含该条，回答"11 … I used the stored definition"，与 DuckDB 直算一致。结论：这次实测中续接的轮次也拿到每轮新生成的快照并用上新批准的记忆；只是一次观察，不作承诺。花费约 $0.013。
- 附带：网页服务端起的轮次默认带 `--network`（`sandbox.network` 默认开），不是评测入口。

### 2026-12-08 工单 agent 最终回复（主会话抄入）

- `make check` (on `247fb3d`; log at `/tmp/181-check.txt`): exit 0. ruff "All checks passed!"; basedpyright "0 errors, 0 warnings, 0 notes"; pytest "4848 passed, 3 skipped, 116 deselected"; web "Test Files 41 passed (41), Tests 538 passed (538)". The review fixes in `6adef83` only touch docs and a TOML comment. After them, `pytest tests/test_deploy.py` gave 16 passed (it loads the example config through `load_effective_config`) and pre-commit passed. I did not rerun the full `make check`.
- `git diff main -- tests/acceptance` contains only the `TICKET_181 = pytest.mark.xfail(...)` definition and four `@TICKET_181` lines.
- **Real run (main session)**: on the server, at the merged base, run `make test-integration` (or `uv run --no-sync pytest -m integration tests/acceptance/test_memory_e2e.py -v`; `--runxfail` is no longer needed). Paste the 4/4 output and the spend from the event files.
- `--resume`: the main session's measurement already in Comments (`d95a94f`) is written into the setup.md section as one observation, not a promise.
- **Review 1, `da-review main`**: "No actionable regressions found."
- **Review 2, `eng:code-review main`**: Standards found no hard violations and every doc claim matched the code. Spec found nothing missing and no edits outside Authority.
  - Fixed: the stale "见后续" notes on the settings store in deploy.md (lines 112, 229, 277) and `config.example.toml:15`; the README "measure the same agent" wording; and the git-pull exception in deploy.md, checked against `git_sources.py:57`.
  - Not fixed:
    - The overlap between README, deploy.md and setup.md stays, because the Goal asks for each file and the short versions link to setup.md.
    - The new Limitations bullet stays because its content is accurate (M19/M30, `render` at `settings/memory.py:139`).
    - The stale docstring at `test_memory_e2e.py:7` is left because Authority forbids editing it.
    - C8's `data-agent run --memory-dir --sandbox local` refusal is not documented because it is an internal flag path.

### 2026-12-08 主会话：去掉标记后的 e2e（服务器 `6adef83`，子 agent）

`uv run --no-sync pytest -m integration tests/acceptance/test_memory_e2e.py -v -rA`（不带 `--runxfail`）：`4 passed in 166.57s`，exit 0。花费 $0.0252；本工单模型花费合计约 $0.086（上限 $3）。Slack 手动演示（M28）步骤见下，需要人在 Slack 里操作，且要先在生产部署打开 `[memory] enabled = true`。

**Slack demo steps (M28)**, for the main session to run on the deployment once `[memory] enabled = true` is set and the server has restarted:
1. In a Slack thread with the bot (an allowed user), state a definition and ask about it, for example: `@bot For us, a big order is an order whose amount is at least 100. How many big orders are there?`
2. When the turn ends, open the run in the web UI (the link at the end of the answer). Under the turn it should say the proposal was saved, or the run's `memory_proposal` event should be there.
3. Sign in as an org admin, open Settings → Memory, check the evidence on the pending proposal, and approve it.
4. Start a new top-level message in Slack (a new thread): `@bot How many big orders are there?` The answer should use the stored definition, and the number should match a direct DuckDB/Postgres count.
5. Save the message text or screenshots from steps 1, 3 and 4, plus that run's `version.memory` (it should be on).

### 2026-12-08 主会话

PR #187 合入（CI 绿、Codex 无意见）。剩 Slack 手动演示（M28）：要人在 Slack 操作，且要先在生产部署打开 Memory，未做。


### 2026-12-10 主会话：Slack 演示（M28）通过

部署：服务器 Compose（cloud 模式，`fe8e5b8`），Cloudflare quick tunnel 提供 https；数据源 `demo`（DuckDB，orders 10 行，amount >= 100 的 4 行）。

1. 人在 Slack 私聊机器人发 `Please remember this definition: a big order is an order whose amount is at least 100. How many big orders are there?`（run `20261210T101721Z-87a16a`）：回答 4；`memory_proposal` 事件，proposal #2 pending，`started_by` = `slack:U0BRNRCA82J`。
2. 人用 Sign in with Slack 登录网页，Settings → Memory 批准：memory #2 active，`created_by` = `slack:U0BRNRCA82J`。
3. 主会话经 Slack MCP 以人的身份新发顶层消息 `How many big orders are there?`（run `20261210T110402Z-b948e2`）：`version.memory` = enabled；快照 `MEMORY.md` 含该定义；回答 "There are 4 big orders"，写明 "I used the stored definition"；没有反问门槛、没有新提议。费用 $0.0039。
4. 对照：记忆为空时同一问题（run `20261210T090638Z-9761a0`）反问用哪个门槛。

发现（交对齐会话，不在本工单修）：
- deepseek-flash 不总会主动提议：同句定义+提问，网页那次调了 `remember`，Slack 06:16 那次（`20261210T061644Z-08a011`）没调；明确说 "Please remember" 时会调。
- 每次运行的 `web-run.json` 的 `status` 结束后仍是 `running`（未核实是否 bug）。
- 经 Slack MCP 发的消息被附上 "*发送工具* Claude Code (data-agent)" 后缀，进了 task 文本。
