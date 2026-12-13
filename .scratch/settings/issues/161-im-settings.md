# 161 — IM 里的设置：`!configure`、频道改动公告、临时覆盖、"在网页打开"链接、作用域映射

Status: done
Blocked by: 158, product-config 146, 159
Spec: ../spec.md（Implementation Decisions"IM（S4、S8、S1）""临时覆盖（S4）""作用域与权限"的作用域部分）
Claimed by: claude-opus-5-5 (eng:implement, 2026-11-28)
Branch: worktree-161-im-settings

## Goal

- `@bot !configure`（Slack）/ `/configure`（Telegram、Discord）：回一个只有本人可见（Slack ephemeral；Telegram、Discord 私信）的链接，打开本频道的设置页。
- 频道层的任何设置改动，bot 在该频道发一条"谁改了什么"（S1）。IM 里没有写频道设置的命令，改动来自设置页（160）或别的写入方；公告挂在 158 存储的频道层写路径上。
- 临时覆盖（S4）：频道或线程里任何人可在消息里写覆盖（语法照 157 契约 4）。模型、effort、数据源、MCP 一律对整个线程生效直到再换（定的细节第 9 条）；模型和 effort 在 `[policy]` 范围内，数据源和 MCP 只能从本频道已开放的里挑；Skill 和说明在线程开始时固定。越界：bot 回复不允许，不悄悄替换。用了什么覆盖记进 146 的 `config` 事件（覆盖是生效配置的一部分，不另加事件，不改 `agent.py`；定的细节第 10 条）。
- bot 每次回复带"在网页打开"链接，指向这次运行的详情页（S8），地址由 `[server].public_url` 拼出（定的细节第 7 条）；链接不带权限。
- 会话索引由本工单写：每个 IM 回合起运行后记 线程 → 运行 id、所属频道（私聊记本人）（定的细节第 3 条）。`im/threads.json` 照旧是 IM 自己的线程映射。
- "是否要 @ 才回复"（行为类设置）接到 adapter 的触发规则上；默认值保持现有触发规则（定的细节第 8 条）。
- 多个 Slack 工作区：配置写 `[im.slack.workspaces.<名字>]`，各写 token 的环境变量名；每个工作区一个 Socket Mode 连接（定的细节第 6 条、S5）。
- Telegram 私信发不出（用户没先和 bot 私聊过）时，在群里回一句提示"先私聊 bot 一次"，不带链接（定的细节第 14 条）。
- 作用域映射：Slack 消息带工作区 id；Discord 服务器、Telegram 每个 bot 一个工作区；频道 = Slack 频道 / Discord 频道 / Telegram 群；私聊 = 个人层（S6）。每个回合按这个作用域经 158 解析生效设置。

157 里标 `TICKET_161` 的测试全部转绿。

## Authority

- May edit：
  - `src/data_agent/im/`：`platform.py`（`Incoming` 加工作区 id、`Platform` 加只本人可见的发送，新字段和方法带默认值或默认实现，157 契约 7）、`adapter.py`（`!configure`、覆盖的解析与拒绝、链接、公告、作用域）、`slack.py`、`telegram.py`、`discord_bot.py`（各自的工作区 id、只本人可见的发送、`/configure` 命令注册）、`format.py`（链接的格式）。
  - `src/data_agent/web/conversations.py`、`web/launcher.py`：只在把作用域和单次覆盖传给运行时改；`Conversations.send` 的现有签名照旧能用（新参数带默认值）。
  - `src/data_agent/web/app.py`：只在频道层写入后触发公告时，接一个回调（设置页的写接口是 160 的；若 160 先合入，在它的写路径上挂公告）。
  - `src/data_agent/im/config.py`、`im/service.py` 和 143 建的配置模块里 `[im.*]` 的类型：`[im.slack.workspaces.<名字>]` 的形状和每个工作区一个平台实例。
  - 158 的模块：只加会话索引里"线程开始时的快照""线程的当前覆盖"的读写和写入调用（若 158 没提供），不改表结构以外的东西。
  - `tests/acceptance/`：唯一例外，删掉 157 文件里的 `TICKET_161` 标记，以及因此没用了的 import 或定义（AGENTS.md 硬规矩）。
  - `tests/`（除 `tests/acceptance/`）：单元测试。
  - `docs/setup.md`：IM 一节加 `!configure`、覆盖语法、所需的 Slack scope。
- Must not edit：
  - `tests/acceptance/` 里除 `TICKET_161` 标记以外的一切（含 `test_im_*.py`、`im_support.py`）；`tests/fixtures/`。
  - 159 的身份与权限（只调用）；`web/src/`（160）；`src/data_agent/agent.py`（覆盖经生效配置文件传给运行，进 146 的 `config` 事件，不改 agent）。
  - `pyproject.toml`、`evals/`、`skills/`、`Dockerfile`、`deploy/`。
  - `Makefile`、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: none
- Spend cap: $0。工单 agent 不能 source 模型的 env 文件，不调模型、不连真的 IM 平台；真实回合由主会话在部署后跑。

## Context

行号取自 main `30a18e9`。140（in-review）、143、144、153、158 会移动这些行，认领时按符号名在当前 main 上核对。

- **决定**：spec"IM""临时覆盖"；ADR-0012 决定 2、4、6；`decisions.md` S1、S2、S4、S5、S6、S8 原文；`decisions.md`"建 settings 工单时主会话定的细节"第 3、6–10、14 条。
- **验收测试**：157 的 `test_settings_im.py` 里标 `TICKET_161` 的；契约 3、4、7、8、9（作用域标识、覆盖语法、平台新方法与工作区配置的键、链接格式、`config` 事件里覆盖的字段与会话索引的形状）见 157 的测试 docstring 和人审结论。已有的 `tests/acceptance/test_im_*.py` 不改就通过。
- **现状**：
  - `Incoming`（`src/data_agent/im/platform.py:35-52`）没有工作区 id；`Platform`（`platform.py:105-130`）只有 `send`、`edit`、`typing`。
  - `Adapter.handle_message`（`src/data_agent/im/adapter.py:238-275`）：触发规则（私聊、@、bot 的线程）、允许名单、`/new`、`stop`、空消息，然后 `send_turn`（`:298-316`）经 `conversations.send(conversation, text)`（`:302`）。`!configure` 和覆盖的解析接在允许名单之后、`send_turn` 之前。被拒时的回复照 `Refused` 的做法（`:303-305`）。
  - 线程映射 `<runs_dir>/im/threads.json`（`adapter.py:96-97`、模块 docstring `:16-25`）；会话索引（158 建的表）由本工单写，`threads.json` 不变。
  - IM 配置今天是每个平台一张表（`src/data_agent/im/config.py:64-124` `load_config`、`read_table`，token 键 `:41-45`）；143 把它并进 `config.toml` 的 `[im.*]`。`[im.slack.workspaces.<名字>]` 在 143 合入后的形状上加。
  - Slack：`to_incoming`（`im/slack.py:176-196`）没读事件的 `team`；发送经 `chat_postMessage`（`slack.py:131-146`）；只本人可见用 `chat_postEphemeral`（slack_sdk `async_client.py:3562`）。`/new` 在 Slack 上没有对应命令，Slack 用 `@bot !configure`（spec）。
  - Telegram：`start` 里 `set_my_commands` 注册 `/new`（`im/telegram.py:157-158`），`/configure` 照这个加；`to_incoming`（`telegram.py:284`）。私信要用户先和 bot 私聊过，发不出时在群里回一句提示"先私聊 bot 一次"，不带链接（定的细节第 14 条）。
  - Discord：`/new` 是全局斜杠命令，已用只本人可见的回复（`im/discord_bot.py:34-37`、`:235-240`），`/configure` 照这个做。
  - 触发规则由 `tests/acceptance/test_im_triggers.py:29-62` 钉住。
- **"在网页打开"链接**：运行详情页地址 `<base>runs/<id>`（`web/src/run-page/route.ts` `routeUrl`）；公开地址是 `[server].public_url`（定的细节第 7 条），链接格式见 157 契约 8。
- **公告**：频道层改动的公告文字写"谁（平台用户的显示方式）改了哪个键、改前改后"；密钥类只写"改过"（S9）。
- **覆盖记进运行事件**：写进 146 的 `config` 事件（定的细节第 10 条）。覆盖经生效配置文件传进运行（158 的那条路），子进程照旧写 `config` 事件，所以不改 `agent.py`。
- **"是否要 @ 才回复"**：归本工单（定的细节第 8 条）。在作用域解析之后读它，接在 `handle_message` 的触发判断（`adapter.py:243`）上；默认值保持现在的触发规则。
- **取证**：`docs/research/2026-11-27-chatbot-agent-config.md` 第 3 条结论（Dust `+Agent`、Cursor `repo=`/`model=`、Devin `!org` 的消息内覆盖）；线程内换模型照 Claude in Slack（`decisions.md` S4 原文）；`docs/research/2026-11-23-im-gateway-designs.md`（Hermes、OpenClaw 的命令与权限）。
- 只用 uv。
- **151 钉住的接缝**（151 契约复核 N4）：`tests/acceptance/test_cloud_locks.py:172-182` 用了 `app.state.conversations`、`Conversations.create()`、`send(conversation, text)`（不带 `network` 参数）和 `data_agent.web.launcher.Refused`；本工单改 IM 时保持 `send(conversation, text)` 用默认值可调用。
- **157 复核补**：`chat.require_mention` 是本工单的键（May edit 照此放宽）；`[server].public_url` 归 159，所以加 Blocked by 159。`Adapter.threads` 的键形状保持今天的 `(平台, 频道, 线程)`（`test_settings_sessions.py:117` 直接读它，改了 162 的测试会报 KeyError 而不是断言失败）；多工作区时另存，不改这个键。Discord、Telegram 注册 `/configure` 由本工单的单元测试覆盖（157 只测了适配器的文本路径）。

## Acceptance

- [ ] 157 里标 `TICKET_161` 的测试去掉标记后通过；`git diff main -- tests/acceptance tests/fixtures` 只有这些删除行
- [ ] 已有的 `tests/acceptance/test_im_*.py` 不改就通过
- [ ] 单元测试：覆盖语法的解析（各种写法、和正文分开、越界）；三个平台的工作区 id；`[im.slack.workspaces.<名字>]` 的加载与报错；会话索引的写入；Telegram 私信发不出时的提示；公告里密钥类只写"改过"
- [ ] `docs/setup.md` 写了 `!configure`、`/configure`、覆盖语法、Slack 应用要加的 scope（`users:read`、`channels:read` 等，照实际用到的 API 核实）
- [ ] `make check` 通过

## Evidence required

贴到 Comments：
- `make check` 输出。
- `uv run pytest tests/acceptance/test_settings_im.py tests/acceptance/test_im_*.py -v`。

交给主会话（部署后，最终回复写出步骤）：
1. 在 Slack 频道 `@bot !configure`，确认只有自己看到链接、链接打开本频道设置。
2. 在设置页改频道说明，频道里出现公告。
3. 在线程里写一条带模型覆盖的问题，确认运行用了该模型（运行详情或事件），同一线程下一问仍用它；写一个 `[policy]` 不允许的模型，bot 回复不允许。
4. 点回复里的"在网页打开"，看到运行详情。
5. Telegram 或 Discord 跑一次 `/configure`。花费小，按小规模运行处理。

## Stop conditions

- 157 的某个验收测试看起来不对，或要改它才能转绿。
- 要改已有的 `test_im_*.py` 或 `ConversationsLike.send` 的现有签名才能做到。
- 覆盖进不了 146 的 `config` 事件，要改 `agent.py`。
- 覆盖语法在 157 人审结论里没定。
- 第二轮审查修复后仍不过。
- 不停止、不重启本机的 Docker/colima 守护进程。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 2 (da-review 1, eng:code-review 1)
- Model spend: $0
- Outcome: —

## Comments

- 2026-11-27（主会话建票）：IM 里的设置。等 158 合入。改动在后端，照常跑 `da-review` 和 `eng:code-review`。`!configure` 的链接按 157 契约的地址格式拼，不依赖 160 已合入；IM 里只有覆盖（任何人可用，S4），没有写频道设置的命令，所以不需要 159 的权限检查。公告挂在频道层的写路径上：160 没合入时，挂在 158 存储的写函数上（或留一个回调），最终回复写明。
- 2026-11-27（主会话）：按"建 settings 工单时主会话定的细节"第 3、6–10、14 条改票：本工单写会话索引；`[im.slack.workspaces.<名字>]`；"是否要 @"归本工单；覆盖都对整个线程生效、记进 `config` 事件；链接用 `[server].public_url`；Telegram 私信回退。去掉"公开地址没定""多工作区形状没定""记覆盖要改 `agent.py`"三条停止条件（最后一条改成"进不了 `config` 事件"）。
- 2026-11-28（主会话）：按 151 契约复核补：保持 151 钉住的 IM 接缝。
- 2026-11-28（主会话）：加 Blocked by product-config 146（覆盖记进 `config` 事件，`decisions.md`"主会话定"第 3 条）。
- 2026-11-28（主会话）：按 157 合并前契约复核补（`chat.require_mention`、Blocked by 159、`Adapter.threads` 键形状、`/configure` 注册）。
- 2026-11-28（主会话）：157 第 2 轮复核补：IM 回合的运行文件（`--config`、工作区）在测试的 teardown 之后仍要在磁盘上，157 的重跑会读。
- 2026-11-28（工单 agent；分支 `worktree-161-im-settings`，`2fd9694`…`2d0ff4c`）：
  **Checks run**
  - `make check` (last run, after every fix): exit 0. Python: 4245 passed, 3 skipped, 15 xfailed, 92 deselected, in 863.92s. Web: 465 passed. basedpyright: 0 errors.
  - `uv run pytest tests/acceptance/test_settings_im.py tests/acceptance/test_im_*.py -v`: **78 passed**. That covers the 18 tests in `test_settings_im.py` (13 were marked `TICKET_161`) and the existing `test_im_*.py` files, which I did not change.
  - `git diff main...HEAD -- tests/acceptance tests/fixtures`: 17 deleted lines in `test_settings_im.py` (the `TICKET_161` definition and its 13 decorators). Nothing was added.

  **What was built**
  - **Workspace id and private messages per platform:**
    - Slack: `Incoming.workspace_id` is the event's `team`, falling back to the bot's own team from `auth.test`. Private messages use `chat.postEphemeral`, posted in the channel rather than the thread, because Slack's docs say ephemeral messages show in a thread only once it is active.
    - Telegram: the workspace is the bot's id. `/configure` and `/configure@bot` reach the bot in groups, the command is registered next to `/new`, and private messages go to the person's own chat.
    - Discord: the workspace is the server id, also on `/new`. `/configure` is a slash command whose ephemeral reply carries the link; outside a `/configure` it falls back to a DM.
  - **Adapter** (`im/adapter.py`):
    - Each message is scoped to its channel, or to the workspace plus the person in a direct chat.
    - `chat.require_mention = false` lets a channel drop the mention.
    - `!configure` / `/configure` sends the settings link privately. If Telegram can't reach the person, the group gets one hint with no link.
    - Overrides follow contract 4 and are checked before anything is kept or run: `[policy]`, the channel's open sources and MCP servers, and the main model's efforts.
    - A thread's Skills and instructions are pinned at its first message. Pins and overrides live in the session index and survive a restart; `/new` resets both.
    - Every turn is recorded with `Store.record_run`. Each answer ends with `<public_url>/runs/<id>`.
    - Channel-layer changes are announced at the next `poll` by reading the change records; secret keys are announced only as changed.
  - **Turn settings:** `Launcher.settings` and `Conversations.send` take `overrides` and `pinned` as keywords with defaults. `send(conversation, text)` still works, and the overrides end up in the run's `config` event. `agent.py` is unchanged.
  - **Store:** migration 3 adds `sessions.overrides`. New methods: `save_thread`, `record_run`, `run_entry`, `last_change`, `changes_after`.
  - **Multiple Slack workspaces:** `[im.slack.workspaces.<name>]` (`team_id`, `bot_token_env`, `app_token_env`) gets one bot each. Every workspace's token variable is stripped from the runs' environment. A missing variable stops the server with exit 2, naming the variable. With several workspace bots, `threads.json` entries carry `workspace_id` so the bots don't overwrite each other.
  - **Docs:** `docs/setup.md` has a new section "IM 里的设置". The only Slack scope needed is `chat:write`, which the manifest already has (checked against the `chat.postEphemeral` docs on 2026-11-28).
  - **Unit tests:** new `tests/test_im_settings.py` (36 tests), plus additions to the Slack, Telegram, Discord and store test files.

  **Reviews**
  - `da-review` round 1 found two real bugs, both fixed in `c82154d` with regression tests:
    - An override like `source=${DATA_AGENT_SESSION_KEY}` was expanded against the server's environment, and the refusal text showed the secret. Any `$` in an override is now refused before resolving.
    - Discord's `/new` had no server id, which reset the thread to an unscoped `Where()`. `/new` now carries the id, and a reset with no scope keeps the thread's known one.
  - `eng:code-review` (Standards and Spec), fixed in `2d0ff4c`:
    - An overrides-only first message now pins the thread too.
    - The "message me privately first" hint now goes only to Telegram; other platforms get a neutral failure message.
    - Removed the unused `PlatformConfig.workspace_name`.
    - Made the `public_url` expression explicit.
    - Narrowed `except Exception` to `ConfigError`.
  - **Not fixed, with reasons:**
    - Splitting the settings code out of `adapter.py` (now about 1000 lines), and the smaller duplication smells (`changes_after` vs `history`, `handle_configure` vs `handle_new`): a structural refactor after review would add risk without changing behaviour. Better done as a follow-up.
    - Announcements show a bare user id, not a Slack mention: Slack's markdown conversion escapes `<@…>`, and the contract only requires the user id.
    - Slack Connect shared channels: a message's `team` may be the sender's team. This follows contract 7; not checked against Slack docs.
  **部署后的真实检查（交主会话）**：
  1. **Slack `!configure`:** in a channel, send `@bot !configure`. Only you should see the link, and it should open `…/settings?scope=channel%3Aslack%3A<team>%3A<channel>`. Nothing should appear for others in the channel.
  2. **Announcement:** change the channel's `instructions.text` on the settings page. A line naming you and the key should appear in that channel.
  3. **Overrides:**
     - In a thread, send `@bot model=deepseek-v4-pro effort=high How many orders?`. Check the run's `config` event shows `roles.main`/`limits.effort`, and that a follow-up question in the thread without the mention uses the same values.
     - Add the model to `[policy].disabled_models` and send it again. The bot should say "Not allowed" and no run should start.
     - If the server's env sets `DATA_AGENT_MODEL`, `model=` is refused by design; test `effort=` instead or unset the variable.
  4. **Run link:** click the `Open in the web UI` link and check the run's page opens.
  5. **Telegram or Discord:** run `/configure` once.
     - Telegram: try it first as a user who has never messaged the bot privately; the group should get the hint with no link.
     - Discord: the command may take a while to appear after its global sync.
- 2026-11-28（主会话）：自定的 5 条接受（`decisions.md`"主会话定"第 18 条）；多工作区下 Sign in with Slack 只认 `[im.slack].team_id`、权限检查用第一个工作区的 token，进后续清单（`cli.web_login`）。
- 2026-11-28（主会话）：CI 绿、Codex 无意见（`2d0ff4c`）。154 合入后 `web/launcher.py` 一行冲突，主会话合并 origin/main 解掉（`resolve(..., overrides, pinned)` 外面套 154 的 `with_pulls`）；ruff、format、basedpyright 通过，IM 设置、git 来源、设置运行、IM 触发相关 7 个测试文件 215 passed；全量交 CI。
- 2026-11-28（主会话）：CI 绿（`8092f83`）。PR #168 squash 合并（`90ff0d1b99c580b8992288d39ceb80f3b548e1c8`）。Status done。真实 Slack/Telegram/Discord 检查等部署时做（见上）。
- 2026-12-12（主会话）：部署后的真实检查（服务器升级到 `059211f`，cloud，quick tunnel；子 agent 用人自己的 Chrome 经 playwright-cdp 扩展模式登录）：bot `U0CLVL842BW`，频道 #data-agent-test（`C0CLANBP0RM`）。
  - 第 1 项通过：Slack 网页版发 `@data-agent !configure`，只有本人可见一条 `This channel's settings: <public_url>/settings?scope=channel%3Aslack%3AT0BRUE5A1E0%3AC0CLANBP0RM`；Slack MCP 读频道历史没有这条。
  - 第 2 项通过：设置页改频道 `instructions.text` 后频道出现 `U0BRNRCA82J set this channel's instructions.text to "…".`；Reset 后出现 `U0BRNRCA82J removed this channel's instructions.text (it was "…").`（已还原）。
  - 第 3 项通过（部署设了 `DATA_AGENT_MODEL`，照设计改测 `effort=`）：`@bot effort=high How many orders are in the demo source?` → 10，run `20261212T102318Z-706f2c`，`config` 事件 `effort = "high"`；同线程不 @ 追问 → 4，run `20261212T102438Z-c9f2de`，`effort = "high"` 延续。`@bot model=deepseek-v4-pro …` → `Not allowed: model=deepseek-v4-pro: the deployment fixes the model through DATA_AGENT_MODEL. Nothing was run, and this thread's settings stay as they were.`，没起运行。
  - 第 3 项的 `disabled_models` 一步在这个部署上测不了：`im/adapter.py` `override_error` 对来自 env 的 `roles.main` 先拒绝，到不了 `check_policy`；要测得去掉密钥文件里的 `DATA_AGENT_MODEL`，没做。单元测试覆盖。
  - 第 4 项通过：回复带 `Open in the web UI: <public_url>/runs/<id>`；登录后运行页内容完整（Timeline、SQL、Success、答案、结果表）；未登录 `/api/runs/…` 401。
  - 第 5 项（Telegram/Discord）照 2026-12-06 人定暂缓。
  - 新发现（进后续，见 product-config decisions"后续"）：加粗里夹行内代码时 Slack 显示字面 `**`（如 `**4 of the 10 orders have \`amount >= 100\`.**`）。机制：`im/slack.py` `convert_text` 先按 `INLINE_CODE` 切段，成对的 `**` 被切到两段，`BOLD` 对不上。`>=` 显示正常，没有二次转义。
- 2026-12-13（主会话）：人定第 3 项的 `disabled_models` 一步不在线上测（要去掉部署的 `DATA_AGENT_MODEL`），以单元测试覆盖为准；第 5 项（Telegram/Discord）继续暂缓。
