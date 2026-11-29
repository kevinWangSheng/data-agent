# 158 — 设置存储：sqlite、迁移、四层作用域、播种、生效设置解析、改动记录

Status: done
Blocked by: product-config 143, product-config 144, 157
Spec: ../spec.md（Implementation Decisions"设置的两类键（S7）""作用域与权限"的作用域部分"临时覆盖（S4）"的解析部分"存储与审计（S9）"）
Claimed by: claude-code (opus 5.5), 2026-11-28
Branch: worktree-158-settings-store

## Goal

设置类的键存进 sqlite 单文件（`[server].db_path`，和 `runs_dir` 同卷），按 组织 → 工作区 → 频道 → 个人 四层各存一份覆盖：
- 库带版本号，启动时自动迁移。表：组织、工作区、设置覆盖（按作用域）、会话索引（线程 → 运行、所属频道）、改动记录（S9）。
- 首次启动用 `config.toml` 的设置类键播种组织层；之后改文件不覆盖库；文件和库不一致时能列出来；给"用文件的值覆盖"一个存储层的函数（接口和按钮是 160 的）。
- 每次运行开始解析一次生效设置：代码默认 < 文件 < 数据库（组织 < 工作区 < 频道，或 组织 < 工作区 < 个人）< 单次覆盖；`[policy]` 最后裁剪，越界报错。每个键带来源（代码默认 / 文件 / 数据库的哪层 / 单次覆盖 / 锁定）。
- 每次写入记改动：谁、何时、哪层、哪个键、改前改后；密钥类只记"改过"。
- 网页和 IM 起的运行拿到的是这份解析结果（经 141 契约 4 的"服务器写一份生效配置进运行目录、子进程带 `--config`"那条路）。
- 单独的 `data-agent run`：配了 `[server].db_path` 且文件存在时读组织层，否则只读文件；`data-agent config show` 默认显示组织层，`--workspace`、`--channel`、`--user` 选看某个作用域，标出数据库来源和不一致（定的细节第 11 条）。
- 评测入口不碰库（ADR-0011 第 3 条）。

157 里标 `TICKET_158` 的测试全部转绿。权限检查（谁能写哪层）是 159 的；本工单的写函数接受"写的人"作为参数、不做权限判断。

## Authority

- May edit：
  - 新建 `src/data_agent/settings/`（或 157 契约 1 定的模块路径）：存储、迁移、播种、解析、改动记录。
  - 143 建的配置模块（`src/data_agent/config.py` 或 143 实际建的文件）：加 `[server].db_path`、`[server].org_admins` 两个部署层键的类型；给设置类键加"属于设置类"的标记（S7 的划分），不改 143 的加载与合并。
  - `src/data_agent/cli.py`：`web` 启动时打开库、迁移、播种；`run` 在配了 `db_path` 且文件存在时读组织层；`config show` 加 `--workspace`、`--channel`、`--user`，标数据库来源和不一致。
  - `src/data_agent/web/app.py`、`web/launcher.py`、`web/conversations.py`：只改"每次运行拿到哪份生效配置"（运行开始时解析一次，写进运行目录）。`create_app` 只往后加带默认值的参数。
  - `src/data_agent/im/adapter.py`：只在把作用域（工作区、频道或个人）传给运行时改；新参数带默认值，`ConversationsLike.send` 的现有调用照旧能用。`!configure`、覆盖语法、公告是 161 的。
  - `tests/acceptance/`：唯一例外，删掉 157 文件里的 `TICKET_158` 标记，以及因此没用了的 import 或定义（AGENTS.md 硬规矩）。
  - `tests/`（除 `tests/acceptance/`）：单元测试。
  - `docs/setup.md`：`[server].db_path`、`org_admins`、设置类与部署层的划分、`config show` 的来源列。
- Must not edit：
  - `tests/acceptance/` 里除 `TICKET_158` 标记以外的一切；`tests/fixtures/`（含 141 的快照）。
  - `evals/`：评测入口不读库，也不需要改。
  - `src/data_agent/agent.py`：读库只在 `cli.py` 的 `run` 入口，生效配置照旧经 143 的加载结果交给 agent。
  - `web/src/`（160）；159 的登录与权限代码；161 的 IM 命令。
  - `pyproject.toml`：sqlite 用标准库 `sqlite3`，不加依赖（要加就停下）。
  - `Makefile`、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: none
- Spend cap: $0。工单 agent 不能 source 模型的 env 文件，不调模型；真实运行交给主会话（见 Evidence required）。

## Context

行号取自 main `30a18e9`。140（in-review）、143、144 会移动这些行，认领时按符号名在当前 main 上核对。

- **决定**：spec"设置的两类键（S7）"（哪些键是部署层、哪些是设置类）、"存储与审计（S9）"；ADR-0012 决定 1、2、7、8；`decisions.md` S2、S7、S9 原文，Q8"`[policy]` 和命令行参数冲突：报错"；`decisions.md`"建 settings 工单时主会话定的细节"第 3、5、6、11 条。
- **验收测试**：157 的 `test_settings_resolve.py`、`test_settings_seed.py`、`test_settings_eval_isolation.py` 里标 `TICKET_158` 的。契约 1–3（模块名、`db_path` 默认、作用域标识、单次覆盖和线程快照的形状）见 157 的测试 docstring 和人审结论。
- **配置层**：143 的加载器与 schema、144 的"配置接到运行上"。product-config 144 已按 ADR-0012 调整：144 只做文件层，"文件 + 数据库"的生效设置归本工单；本工单在 144 留下的那一处解析入口上叠数据库和单次覆盖，不另写一套合并。
- **子进程怎么拿到设置**：141 契约 4（建议：网页服务器把生效配置写进运行目录，子进程参数带 `--config <那个文件>`），以 141/143/144 合入的为准。现在的拼法：表单 `launcher.py:159-183`（`--config` 在 `:166`），对话 `conversations.py:132-149`（`--config full` 在 `:138`、`CONFIG = "full"` 在 `:45`）；IM 的回合经 `conversations.send`（`im/adapter.py:302`），不传作用域。
- **作用域**：
  - 频道里 = 工作区 + 频道；私聊 = 工作区 + 个人（S2）。数据结构从一开始就按多工作区（S5），每条覆盖带工作区 id。
  - IM 今天的 `Incoming`（`im/platform.py:35-52`）没有工作区 id；Slack 的 `to_incoming`（`im/slack.py:176-196`）没读事件的 `team`。把工作区 id 带进 `Incoming` 是 161 的（作用域映射）；本工单的解析函数接受作用域参数，161 合入前 IM 一侧用一个默认工作区（定的细节第 6 条；多工作区的配置形状 `[im.slack.workspaces.<名字>]` 由 161 实现），最终回复写明默认工作区的 id。
  - 网页里发起的运行（表单、网页对话）：设置用 组织 + 本人所在工作区 + 个人（同私聊，定的细节第 5 条）。本工单的解析函数接受这个作用域；"本人"是谁由 159 的身份给出（159 Blocked by 本工单），159 合入前网页运行按组织层解析（local 本机用户即组织管理员）。
- **Skill 和说明在线程开始时固定**（S4）：解析函数接受"线程开始时的快照"；快照存在会话索引里。本工单只建会话索引的表和读写函数（线程 → 运行 id、所属频道或本人），由 161 写（定的细节第 3 条）；`im/threads.json` 照旧是 IM 自己的线程映射。
- **播种**：首次启动（库不存在或组织层为空，以契约为准）用文件的设置类键播种；之后改文件不覆盖。不一致的判定按键逐个比；"用文件的值覆盖"在存储层是一个函数，写一条改动记录。
- **改动记录里的密钥类**：设置类键里值本身是密钥的（若有，例如 `[mcp]` 内联服务器的 `${VAR}` 引用）只记"改过"；判定照 143 的明文密钥规则。
- **`config show`**：143 的输出加数据库来源；默认组织层，`--workspace`、`--channel`、`--user` 选作用域（定的细节第 11 条）。
- **评测**：评测入口（`evals/harbor_agent.py`、`evals/dab.py`、`evals/jaffle.py`、`evals/ablate.py`）经 `data-agent run --config <评测配置文件>`。显式 `--config` 只读给的文件（Q1），评测配置文件不写 `[server]`（没有 `db_path`，也没有推出默认库路径的 `runs_dir`），所以按第 11 条不读库。`db_path` 的默认值若由 `runs_dir` 推出，单独 `run` 只在文件给了 `[server]` 时才算"配了"，最终回复写明实际规则；157 的评测隔离守门钉住这一点。
- **网页运行的生效配置文件**：写进运行目录、交给子进程的那份不带 `[server].db_path`，否则子进程按第 11 条会在已解析好的频道或个人值上再叠一次组织层。
- **迁移**：照常见做法用 `PRAGMA user_version` 或一张版本表，迁移按版本号顺序执行，启动时自动升级；备份即复制文件（S9）。
- 只用 uv。每个 worktree 用自己的 `runs/` 目录和库文件。
- **157 复核补的范围**：本工单的键还包括 `chat.sources`、`chat.mcp`、`instructions.text`、`[policy].max_budget_usd`（157 的测试要），May edit 照此放宽到 `config.py` 里这几个键的定义。**生效设置真的作用到运行**归本工单：`web/launcher.py` 的 `config_args` 和 `cli.py` 的 `run` 路径只把 `chat.sources` 开放的数据源、`chat.mcp` 开放的 MCP 服务器交给运行，`instructions.text` 进提示词（经 148 的 `## Instructions`，本工单可为此改 `agent.py` 里读说明文本的那一处）。个人层写访问类键：存储接受、解析时不算（spec"个人层只影响私聊里的行为类"）。存储在 `cli.py` 里 `uvicorn.run` 之前打开并播种，不依赖应用的 lifespan。

## Acceptance

- [ ] 157 里标 `TICKET_158` 的测试去掉标记后通过；`git diff main -- tests/acceptance tests/fixtures` 只有这些删除行
- [ ] 141 的快照守门组、评测隔离组，157 的评测隔离守门，以及其他已合入的验收测试照旧通过
- [ ] 单元测试：迁移（空库、旧版本库）、播种只发生一次、改动记录的密钥类只记"改过"、并发写入不丢（sqlite 的锁）
- [ ] 单元测试：单独的 `data-agent run` 配了 `db_path` 且文件存在时用组织层的值、文件不存在时只用文件；交给网页运行子进程的生效配置文件不带 `db_path`
- [ ] 单元测试：库里组织层改了一个键（如 `[limits].max_turns.query`），网页表单一次运行、对话一轮、IM 一轮经替身 `start_run` 拿到的生效配置文件里是库里的值
- [ ] `docs/setup.md` 写了 `db_path`、`org_admins`、两类键的划分、`config show` 的来源列
- [ ] `make check` 通过
- [ ] 一次频道运行的会话里只有 `chat.sources`、`chat.mcp` 开放的数据源和 MCP 服务器，`instructions.text` 在提示词里（157 的验收测试钉住；本工单的单元测试覆盖 CLI `run` 路径）。
- [ ] 个人层的访问类键（如 `limits.max_budget_usd`）存得进、解析时不算（单元测试）。

## Evidence required

贴到 Comments：
- `make check` 输出。
- `uv run pytest tests/acceptance/test_settings_resolve.py tests/acceptance/test_settings_seed.py tests/acceptance/test_settings_eval_isolation.py -v`。
- `git diff main -- tests/acceptance | grep '^[-+]' | grep -v '^[-+][-+]'`（只删标记）。
- 不调模型的真实运行（$0）：临时目录起一次 `data-agent web --config <示例>`（再停掉），用 `sqlite3 <db> .schema` 贴出表；改配置文件后 `data-agent config show` 贴出不一致的标注。

交给主会话（最终回复写出命令）：库里组织层改 `[limits].max_turns.query = 5`，网页对话问一题，确认运行目录里的生效配置和事件里的轮数上限是库里的值。花费小，按小规模运行处理。

## Stop conditions

- 157 的某个验收测试看起来不对，或要改它才能转绿。
- 144 没留下单一的解析入口，叠数据库要改 144 的契约。
- 要让评测入口读库，或改 `evals/`，才能做到。
- 要加运行时依赖。
- 第二轮审查修复后仍不过。
- 不停止、不重启本机的 Docker/colima 守护进程。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 3
- Review rounds: 6 (2 on this return: da-review, eng:code-review)
- Model spend: $0
- Outcome: return round 2 fixed by conditional strict; Codex 2×P2 and one eng:code-review bug fixed; merged with main

## Comments

- 2026-11-27（主会话建票）：settings 的存储与解析。等 product-config 143、144 和 157 合入。改动在后端，照常跑 `da-review` 和 `eng:code-review`。从 144 接过"文件 + 数据库"的生效设置（ADR-0012）。
- 2026-11-27（主会话）：按"建 settings 工单时主会话定的细节"第 3、5、6、11 条改票：会话索引只建表、由 161 写；网页运行用 组织 + 本人工作区 + 个人；161 前用默认工作区；单独 `run` 读组织层、`config show` 选作用域。去掉"`run` 读库""作用域没定"两条停止条件。
- 2026-11-27（主会话）：**派工前要定**：141 的 `test_config_cli.py` 已钉 `config show --workspace DIR` = 找项目级配置的目录（143 同义），和本工单"`--workspace` 选 Slack 工作区作用域"冲突；验收测试合入后不改，本工单要换一个旗标名。派 158 前由人定。
- 2026-11-28（主会话）：`config show` 选看工作区作用域的参数定为 `--im-workspace`（`--workspace DIR` 保留 143 的意思）；`--channel`、`--user` 不变（`decisions.md`"主会话定"第 2 条）。正文里写 `--workspace` 作用域的地方都按这个读。
- 2026-11-28（主会话）：按 157 合并前契约复核补（键的范围、设置作用到运行、个人层访问类键、存储不靠 lifespan）。
- 2026-11-28（主会话）：157 第 2 轮的契约后果：数据服务器的 `--config` 文件里也不能有 `chat.sources` 关掉的数据源。多数据源时 `cli.server_config` 今天写入全部 `[sources.*]`，要从交给运行的生效配置里去掉关掉的，只过滤 `sources_task` 不够（`test_settings_*.py` 的 `data_sources_of` 也读这个文件）。
- 2026-11-28（主会话）：157 第 2 轮复核补：157 的重跑在 `with product(...)`/`served(...)` 退出后才读运行的 `--config` 和工作区文件，清理运行目录时保留到重跑之后；关掉的数据源除 `--source` 和 `[sources.*]` 外也不能从别处（如 `--source-dictionary`）进运行，由本工单 CLI `run` 路径的单元测试覆盖。
- 2026-11-28（主会话）：165 交回：网页/IM 运行的配置文件现在只写"用户写的键"（`EffectiveConfig.written()`，来源不是代码默认）。本工单的每回合设置和覆盖要以非默认来源进生效配置（如数据库层、命令行覆盖），否则不会写进运行文件、157 的重跑断言会失败。
- 2026-11-28 (claude-code opus 5.5) — **Implementation**
  - The new `src/data_agent/settings/store.py`:
    - one sqlite file, version kept in `PRAGMA user_version`, `SCHEMA_VERSION = 2`;
    - v1 creates organizations, workspaces, overrides (each carrying its workspace id) and changes;
    - v2 adds the session index (`sessions`, `session_runs`), which 161 will write.
  - The new `src/data_agent/settings/resolve.py`:
    - `Where` / `resolve` / `Settings` / `Pinned` / `Mismatch`, plus `opened()`, which drops closed sources and MCP servers from the config.
  - Wiring:
    - `config.py` gains the six keys (none has a default, so 141's snapshots are unchanged), plus `is_settings_key` / `is_behaviour_key` and `file_value`.
    - `agent.py` appends `instructions.text` after the instructions files.
    - `Launcher.settings` / `config_args` resolve once at the start of each web run.
    - `create_app(store=None)`.
    - `cli`: `web` opens and seeds the store before `uvicorn.run`; `run` reads it read-only; `config show` takes `--im-workspace` / `--channel` / `--user`.
  - Rules I fixed myself (recorded here for the human to review afterwards):
    1. **IM scope:** IM turns pass no scope and resolve at the org layer. Adding a keyword argument to the adapter's `send` call would break the stand-ins in `tests/acceptance/im_support.py`. There is no default workspace and no id to report; 161 brings the workspace id.
    2. **Process values over the store:** values from the environment (`DATA_AGENT_MODEL`) and the command line stay above the store, just as they stay above the files. Web child processes reapply the environment anyway, so this keeps the two consistent.
    3. **Store path:** `run` reads only an explicitly written `[server].db_path`. `config show` also falls back to `<server.runs_dir>/settings.sqlite`.
    4. **Seeded change records:** the change records written by seeding have user `config:files`.
    5. **Bad stored value at startup:** an org-layer value that breaks `[policy]` prints a warning at `web` startup instead of refusing to start; each run then returns 400, so it can still be fixed in 160's UI.
    6. **Stored network:** a stored `sandbox.network` overrides the file's value, but never `--no-network` or `[policy]`.
    7. **Overrides only narrow:** a message's `chat.sources` / `chat.mcp` override can only narrow what the scope opens.
    8. **Registered models:** a stored `roles.*` must name a registered `[models.*]` entry.
- **Evidence (step 3, $0, no model calls)**
  - `make check` (final run): ruff and format pass, basedpyright reports 0 errors, pytest **3911 passed, 3 skipped, 81 deselected, 92 xfailed**, web 465 passed, exit 0. The baseline before this ticket was 3832 passed, 129 xfailed.
  - `uv run pytest tests/acceptance/test_settings_resolve.py tests/acceptance/test_settings_seed.py tests/acceptance/test_settings_eval_isolation.py -v` → **43 passed, 1 xfailed**. The xfail is 160's `test_an_org_admin_takes_the_files_value…`.
  - `git diff main...HEAD -- tests/acceptance tests/fixtures | grep '^[-+]' | grep -v '^[-+][-+]'` shows 0 added lines. The deletions are the `TICKET_158` decorators, the three marker definitions, and the blank lines left behind that ruff required removing.
  - Real run: in a temp dir, `uv run data-agent web --config <dir>/config.toml` (config with `[server].runs_dir`, `effort = "high"`, `max_turns.query = 40`), `/api/options` returned 200, then I stopped it with SIGINT. `sqlite3 runs/settings.sqlite .schema` showed tables `organizations`, `workspaces`, `overrides(scope,key,parts,value,workspace,updated_at)`, `changes(id,at,user,scope,key,before,after,secret)`, `sessions`, `session_runs` and index `changes_by_scope`; `PRAGMA user_version` = 2. The seed rows were `org|limits.max_turns.query|40` and `org|limits.effort|"high"`, both by `config:files`.
  - I then changed the file to `effort = "low"`. `data-agent config show` printed `limits.effort = "high"  # org`, followed by `# The files and the settings store's org layer (…/settings.sqlite) disagree:` and `#   limits.effort: the files give "low", the store "high"`.
- **Reviews**
  - **Round 1, `da-review main` (Codex), 4×P2, all real, all fixed in `a311d44`:**
    - a message's source/MCP override could open what the scope closes;
    - `run` checked the policy and the run config before applying the store;
    - a stored network value could not override the file's `false`;
    - seeding and `use_file` lost a file's `roles.main` hidden by `DATA_AGENT_MODEL`.
  - **Round 2, `eng:code-review main` (Standards + Spec), fixed in `1316e2c`:**
    - dead code removed (`SCOPE_KINDS`, `Store.scopes`), the one hard violation;
    - settings resolved twice per web run, so the network decision and the config file could disagree;
    - a stored model was not checked against the registered `[models.*]` (S7);
    - the server refused to start on a stored value that breaks the policy;
    - `file_value` moved to `config.py`;
    - the store-path logic was duplicated;
    - names: `run_config(apply_store=)`, `checked_value(label=)`.
  - **Not fixed, with reasons:**
    - **Deleted file keys:** a key removed from the file is not listed as a mismatch. The contract defines a mismatch as a key the files and the store give different values. Org values set later by an admin would otherwise all show up as mismatches.
    - **Form lists closed sources:** `/api/options` still lists sources that `chat.sources` closes (submitting one returns 400). `app.py`'s Authority covers only which config a run gets; showing per-scope options is 160's.
    - **No default IM workspace:** covered under rule 1 above.
    - **`file_of` change:** `file_of` in 143's `config.py` now recognises the new source labels. Without that, `config show` treats `org` as a file path; it is not a change to 143's loading or merging.
    - **Unwired `where` parameter:** `Conversations.send` / `Launcher.submit` take `where`, but nothing passes it yet. It is kept as the seam 159 and 161 call.
    - **Scattered "opened" logic:** the meaning of "opened" is spread across `opened()`, `open_servers()`, `config_args` and `run_settings_of`. Each handles a different input (inline config, `[mcp].file`, the launcher's own sources, `--data-source-name`).
- **Rebase:** main has moved (now `43cae0a`), and 147 / 153 / 165 touch `cli.py` and `agent.py` too. Whichever merges later rebases.
- **For the main session (small paid run):** set the org layer's `limits.max_turns.query = 5`:
  - `uv run python -c "from pathlib import Path; from data_agent.config import load_effective_config as l; from data_agent.settings.store import open_store as o; c=l([Path('<config>')],{},{}); o(Path('<runs_dir>/settings.sqlite'), c).set('org','limits.max_turns.query',5,by='slack:<id>')"`
  - then ask one question in a web conversation;
  - check that `<runs_dir>/<run_id>/config/<name>.toml` contains `max_turns.query = 5` (and no `db_path`), and that the run's `config` event shows the same limit.
- 2026-11-28（主会话）：本工单自定的 1–8 条规则接受（`decisions.md`"主会话定"第 13 条）；IM 作用域归 161，表单按作用域列选项归 160（已写进 160）。
- 2026-11-28（主会话）：合并前真实运行（服务器 `1316e2c`，约 $0.008）：存储组织层设 `limits.max_turns.query = 5` 后网页对话问"How many orders are there?"：运行的 `config/config.toml` 有 `query = 5`、没有 `db_path`；`config` 事件同；`turn_budget` `max_turns: 5`；答案 37 orders、`success`。`config show` 输出 `limits.max_turns.query = 5  # org` 和"files give 40, the store 5"的不一致提示。
- 2026-11-28（主会话）：PR #162 Codex GitHub app 2 条 P2。**退回（第 1 轮）：在原分支 `worktree-158-settings-store` 上接着修**：
  1. **选择列表没展开就校验**（`src/data_agent/settings/resolve.py:281` 附近）：`chat.sources = ["${SOURCE_NAME}"]`、`SOURCE_NAME=shop` 时加载器已展开成 `["shop"]`，这里却拿未展开的 `${SOURCE_NAME}` 去比登记的名字、拒绝运行；`resolve(config, None)` 就能复现，只用文件的合法配置起不来。`chat.mcp` 的内联选择同理。改成校验展开后的值；配修复前会失败的单元测试。
  2. **设置改坏后连引导消息也被拒**（`src/data_agent/web/conversations.py:115` 附近）：回合运行中把设置改成解析失败的值（如存的预算高于 `policy.max_budget_usd`），之后的引导消息在到达"有回合在跑"的判断前就被拒，而在跑的回合仍用原来合法的配置。先判断是不是引导，再为新回合解析设置；联网请求的校验保留。配修复前会失败的单元测试。
  - 先 merge origin/main（147、165、153 已合入）。
- 2026-11-28 (claude-code opus 5.5) — **Return round 1**
  - **Merge of origin/main**
    - Conflicts in 5 files: `cli.py`, `config.py`, `web/app.py`, `web/launcher.py` and `tests/test_web_trace.py`. Both sides' behaviour is kept:
      - `create_app` takes both `store` and `admin_token`;
      - `run_config` runs `check_mode` and then `loaded`;
      - `web_store` sits beside 153's `web_host` and `is_loopback`;
      - `config_args` takes 165's `written()` of the resolved settings, so store-layer values, which have a non-default source, still reach the run file.
    - My own test `test_the_form_and_a_conversations_turn_get_the_stores_value_at_their_start` asserted `server.port == 8765`, a code default that `written()` now leaves out. The test now writes `port = 8770` in the file. This is my unit test, not an acceptance test.
    - **Where 147 and 158 met:** with `mcp.claude_code_config` on, `chat.mcp` did not close the user's Claude Code servers. Worse, `opened()` dropped the narrowing table of a closed one, so that server would have mounted with every tool. Fixed (`16fa1b4`):
      - `cli.open_servers` now filters the file servers and the Claude Code servers by `chat.mcp`;
      - a `chat.mcp` name is unknown only when the file and the Claude Code config both lack it;
      - `resolve` skips its inline-only `chat.mcp` check when `claude_code_config` is on.
      - Test: `test_run_mounts_only_the_claude_code_servers_chat_mcp_opens`.
    - 166 merged cleanly.
  - **Fix 1: selections checked after expansion** (`a80d8d0`)
    - `resolve` checks `chat.sources` and `chat.mcp` against their expanded values: the loader's value for an unchanged key, otherwise a guarded `expand`.
    - A message's override narrowing now also compares expanded names on both sides.
    - Test: `test_a_selection_is_checked_as_its_references_expand`. It failed before the fix with `no data source '${SOURCE_NAME}'`.
  - **Fix 2: a steer comes before resolving** (`a80d8d0`)
    - In `Conversations.send`, under the lock, the steer branch now comes before `launcher.settings()`. A stored value the policy refuses blocks only the next new turn (400).
    - Test: `test_a_steer_reaches_the_running_turn_after_the_settings_break`. It failed before the fix with a 400.
  - **Evidence**
    - `make check` at `1f8ab7c` passed (exit 0): ruff "All checks passed!", basedpyright 0 errors, pytest **4084 passed, 3 skipped, 82 deselected, 56 xfailed**, web 465 passed.
    - After the nit commit `a562eee` I re-ran only ruff, format, basedpyright and the settings files (`tests/test_settings_runs.py`, `tests/test_settings_store.py`, the three acceptance settings files): 90 passed, 1 xfailed. The xfail is 160's test.
    - `git diff main...HEAD -- tests/acceptance tests/fixtures | grep '^[-+]' | grep -v '^[-+][-+]'` shows 0 added lines.
  - **Review 1, `da-review main` (Codex): 3×P2, all real, all fixed in `5efa85e`, each with a test that failed first**
    1. A steer asking for the network was checked against the server's switch. A turn the store had given the network got a 409. Now `Running.network` records the turn's own network and the steer is checked against it (409 message `STEER_NETWORK_OFF`).
    2. A file's `roles.main` equal to `DATA_AGENT_MODEL` got no `overridden` entry, so seeding skipped it and `use_file` deleted the override. Added `EffectiveConfig.under_env`, which records the file's value whether or not the environment changes it; `overridden` (what the warnings read) is that set filtered to changed values, so its contents are unchanged. Test: `test_seeding_and_using_the_file_keep_a_value_the_environment_repeats`.
    3. A stored role whose `${VAR}` is unset raised a bare KeyError, which could stop the server at startup or give a 500. It now goes through the guarded expansion and becomes a `SettingsError` naming the key. Test: `test_a_stored_role_whose_variable_is_unset_is_refused_naming_it`.
  - **Review 2, `eng:code-review main` (Standards + Spec, fresh context): nothing blocking**
    - Fixed in `a562eee`:
      - `check_policy` no longer takes the `environ` it stopped using;
      - the "disabled" error names the expanded model;
      - `expanded()` returns None for an unset key, which removes the three repeated guards.
    - Not fixed, with reasons:
      - **Same fact in `overridden` and `under_env`:** the reviewer marked it defensible. The warnings read the changed ones and seeding reads all of them; folding them together would change what 145's warning reads.
      - **`under_env` touches 143's loader body:** the merge result is unchanged (same raw, sources, `overridden`, text and hash); it only keeps one more fact. It was the smallest fix for Codex's #2.
      - **`Running.network` and the steer 409 are outside "which config a run gets":** this is how fix 2 was carried out. A steer is now checked against the running turn's own network instead of the store, which is the behaviour the return asked for.
- 2026-11-28（主会话）：`under_env` 碰了 143 加载器（合并结果不变）、`Running.network` 和引导的 409 两处接受。
- 2026-11-28（主会话）：退回第 1 轮核查：Codex 在 `a562eee` 上 1 条新 P2（另两条是已修的旧意见）。**退回（第 2 轮，最后一轮）：在原分支 `worktree-158-settings-store` 上接着修**：
  1. **`chat.mcp` 取消选择的 Claude Code 服务器仍会被 CLI 自己加载**（`src/data_agent/cli.py:692` 附近、`agent.py` 的 `build_options`）：只要留下一个 Claude Code 服务器，`strict_mcp_config` 就是 False，147 实测过这时 CLI 会自己读 `~/.claude.json` 的全部服务器，取消选择的那些照样起来、暴露工具（运行的元数据里却没有）。现有测试只看 `external.claude_code`，抓不到。先用打包的 CLI 实测（$0，假 HOME 里放两个 Claude Code 服务器、只显式传一个）：`strict_mcp_config = True` 加显式传入选中服务器的配置时，选中的能用、没选中的不起。实测成立就改成总是 strict（显式传选中的配置），并改 `decisions.md`"主会话定"第 7 条的说明由主会话做（在回复里写明实测结果）；实测不成立就停下交回、写清 CLI 的行为。配一个看到 CLI 实际会话里服务器集合的测试（或实测记录）。
  - 先 merge origin/main。
- 2026-11-28 (claude-code opus 5.5) — **Return round 2**
  - **Merge of origin/main**: `5461437`, ticket files only, no conflicts.
  - **Measurement** ($0; bundled CLI 2.1.330; fake HOME whose `.claude.json` has two stdio servers, `alpha` and `beta`; only `alpha` passed through `--mcp-config`; `ANTHROPIC_BASE_URL` pointed at a dead port; script in `/tmp/158-strict/run.sh` and `srv.py`):
    ```
    == nostrict flags: []
    started: alpha beta
    init mcp_servers: [{'name': 'alpha', 'status': 'connected', 'source': 'dynamic'}, {'name': 'beta', 'status': 'connected', 'source': 'user'}]
    mcp tools: ['mcp__alpha__ping', 'mcp__beta__ping']
    == strict flags: [--strict-mcp-config]
    started: alpha
    init mcp_servers: [{'name': 'alpha', 'status': 'connected', 'source': 'dynamic'}]
    mcp tools: ['mcp__alpha__ping']
    ```
    - The measurement holds: when not strict, the server we did not pass starts and exposes its tools. When strict, only the server we passed starts, and its `${MARKS}` is still expanded.
  - **Deviation: not always strict.**
    - `tests/acceptance/test_config_skills.py:240` asserts `strict_mcp_config is not True` for a `claude_code_config = true` run that mounts every Claude Code server. Always-strict would turn that test red, and it is an acceptance test I may not edit.
    - What I did instead (`7b9b1c4`): strict is off only when the run mounts every server of the Claude Code file, checked by the new `ExternalServers.mounts_every_claude_code_server()`. That method compares the mounted servers with every name in the file, carried on the new `claude_code_known` field.
    - When `chat.mcp` leaves a server out, or a narrowing `allowedTools = []` does, the run is strict. The second case had the same hole: its old warning said "the CLI may still start it"; it now says the server is not started.
    - `build_options` in `agent.py` changed by one expression plus its docstring and comment. `docs/setup.md` was updated to match.
  - **Tests**: these failed before the fix.
    - `test_run_mounts_only_the_claude_code_servers_chat_mcp_opens`, extended to check strict is True.
    - `test_a_claude_code_server_a_table_allows_nothing_is_not_started_either`.
    - Also added: `test_with_every_claude_code_server_mounted_strict_stays_off`, which keeps 147's rule.
    - The CLI's real server set is shown only by the measurement record above, not by an automated test.
  - **Review 1, `da-review main` (Codex): 2×P2, both real, both in earlier 158 code, fixed in `0071bff`**
    1. `DATA_AGENT_BASE_URL` stayed on the file's main model when the store or a message changed `roles.main`. Test: `test_the_environments_endpoint_follows_the_main_model_the_settings_pick`.
    2. A conversation turn checked every source, including ones `chat.sources` closes, so a missing closed file gave a 400. Test: `test_a_turn_checks_only_the_sources_its_settings_open`.
  - **Review 2, `eng:code-review main` (Standards + Spec, fresh context)**
    - Spec: one real bug, fixed in `c3fa947`. The endpoint was added before `check_policy`, so an unregistered main model looked registered and passed. It is now added after `check_policy`, and the endpoint test also checks that `no-such-model` is still refused (that check failed first).
    - Spec agreed the deviation is justified and that the edge cases are correct: no Claude Code file, every server closed, a narrowed server, `DATA_AGENT_MODEL` also set, and `start_turn` with `settings=None`.
    - Standards, fixed in `c3fa947`:
      - one shared filter, `Launcher.open_sources`;
      - `claude_code_complete` renamed to `mounts_every_claude_code_server`;
      - the extended test uses the new `claude_code_home` fixture;
      - `session_options` returns `ClaudeAgentOptions`;
      - an unneeded `set()` removed.
    - Standards, not fixed, with reasons:
      - **The endpoint rule is in both `config.py:814-819` and `resolve.py`.** Sharing one helper would mean editing 143's loader body, which the Authority forbids. It is two lines.
      - **The three `claude_code_*` fields on `ExternalServers` travel together.** Storing the whole `ClaudeCodeConfig` instead would change a type other tickets use, for no change in behaviour.
  - **Evidence**:
    - `make check` at `c3fa947` passed (exit 0): ruff "All checks passed!", basedpyright 0 errors, pytest **4088 passed, 3 skipped, 82 deselected, 56 xfailed**, web 465 passed.
    - No file under `tests/acceptance` or `tests/fixtures` changed this round.
  - **Outside the original Authority**: `agent.py` (`build_options`, which the return names) and `external_mcp.py`.
  - **For the main session**:
    - The note on `decisions.md` "主会话定" item 7 should say "strict unless the run mounts every Claude Code server (CLI 2.1.330 measurement above); always strict would need test_config_skills.py:240 changed".
    - When every server is mounted, strict is still off, so whether claude.ai connectors or user-plugin MCP servers also load stays 未确认, as in 147.
    - Going fully strict is a decision for an alignment session about that acceptance test.
- 2026-11-28（主会话）：按条件开 strict 接受（"主会话定"第 7 条已改）；超出 Authority 的 `agent.py`（`build_options`）和 `external_mcp.py` 接受。
- 2026-11-28（主会话）：退回第 2 轮核查：CI 绿、Codex 当前 head 无新意见（`c3fa947`）。PR #162 squash 合并（`90d25e4f67ce9bb6cde414a3f3a1eac601df4b58`）。Status done。
