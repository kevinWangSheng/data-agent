# 159 — 平台身份：Sign in with Slack、Slack 角色与频道成员、管理令牌、按 S1 的权限检查、浏览器会话

Status: done
Blocked by: cloud-deploy 153, 157, 158
Spec: ../spec.md（Implementation Decisions"作用域与权限（S1、S2、S5、S6）""网页登录（S5、S6）"）
Claimed by: claude (2026-11-28)
Branch: worktree-159-platform-identity

## Goal

- cloud 模式的网页用 Sign in with Slack（OpenID Connect）登录，只接受配置里登记的工作区；登录后只看、只改自己所在工作区和自己的个人层；组织管理员（`[server].org_admins`）看全部。
- 没接 Slack 的部署：组织管理员用 `DATA_AGENT_ADMIN_TOKEN` 登录设置页。这个令牌同时是脚本调 API 的 bearer（153 接的），权限 = 组织管理员；没有单独的 `DATA_AGENT_WEB_TOKEN`（定的细节第 1 条）。
- 浏览器会话是 HttpOnly、`Secure` 的 Cookie，值是用 `DATA_AGENT_SESSION_KEY` 签名的会话；cloud 缺这个变量拒绝启动。OIDC 用 `DATA_AGENT_SLACK_OIDC_CLIENT_ID`、`DATA_AGENT_SLACK_OIDC_CLIENT_SECRET`，回调地址由 `[server].public_url` 拼出（定的细节第 7 条）。`/api/*` 和 SSE 事件流都认这个 Cookie。
- local 模式（只监听本机）不登录、不发 Cookie，本机用户即组织管理员（沿用现在的行为；定的细节第 12 条）。
- 网页里发起的运行（表单、网页对话）按登录的人解析设置：组织 + 本人所在工作区 + 个人（定的细节第 5 条），把身份交给 158 的解析函数。
- 权限检查按 spec"谁能改"的表：一个函数回答"这个身份能不能改这一层的这个键"。Slack 角色每次请求查 `users.info`（`is_admin`、`is_owner`），频道成员查 `conversations.members`，缓存 5 分钟，不另存角色表（S9）。

157 里标 `TICKET_159` 的测试全部转绿。设置页的读写接口和页面是 160 的，会话查看是 162 的，本工单提供它们要用的身份和权限函数。

## Authority

- May edit：
  - 新建身份与权限模块（157 契约 1 定的路径，如 `src/data_agent/settings/access.py`、`src/data_agent/web/auth.py`）。
  - `src/data_agent/web/app.py`：登录路由（OIDC 回调、管理令牌换会话）、在 153 写的鉴权函数里加认 Cookie 会话、把登录的身份交给网页运行的设置解析；`create_app` 只往后加带默认值的参数。
  - `src/data_agent/web/launcher.py`、`web/conversations.py`：只在把登录的身份（作用域）传给 158 的解析时改；新参数带默认值。
  - `src/data_agent/cli.py`：`web` 启动时读部署层的登录配置（`DATA_AGENT_SLACK_OIDC_CLIENT_ID`、`DATA_AGENT_SLACK_OIDC_CLIENT_SECRET`、`DATA_AGENT_SESSION_KEY`、`[server].public_url`），缺了的拒绝启动规则照 153 的启动检查；运行子进程的环境去掉 OIDC 密钥和 `DATA_AGENT_SESSION_KEY`（照 153 去掉 `DATA_AGENT_ADMIN_TOKEN` 的做法，在同一处）。
  - 143 建的配置模块：加 `[server].public_url` 等登录相关的部署层键的类型（157 契约 5、定的细节第 7 条）。
  - `tests/acceptance/`：唯一例外，删掉 157 文件里的 `TICKET_159` 标记，以及因此没用了的 import 或定义（AGENTS.md 硬规矩）。
  - `tests/`（除 `tests/acceptance/`）：单元测试。
- Must not edit：
  - `tests/acceptance/` 里除 `TICKET_159` 标记以外的一切；`tests/fixtures/`。
  - `web/src/`：登录按钮、401 时的跳转由 160 做。
  - 158 的存储与解析（只调用；Blocked by 158，不另存角色表的断言和键的分类都用 158 的）；`src/data_agent/im/`（161）。
  - `pyproject.toml`：Slack 的 OpenID 调用用 slack_sdk（`im` extra 里已有）或标准库；要加运行时依赖（如 OIDC、JWT、签名库）就停下。
  - `evals/`、`skills/`、`docs/`（部署文档归 155）、`Dockerfile`、`deploy/`。
  - `Makefile`、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: none
- Spend cap: $0。不调模型、不连真的 Slack；真实登录由主会话在部署后做。

## Context

行号取自 main `30a18e9`。140（in-review）、143、144、153 会移动这些行，认领时按符号名在当前 main 上核对。

- **决定**：spec"作用域与权限""网页登录"；ADR-0012 决定 3、5；`decisions.md` S1、S5、S6、S9 原文；Q8"网页 Cookie：值是签过名的会话值，不是令牌原文"；`decisions.md`"建 settings 工单时主会话定的细节"第 1、5、7、12、13 条（local 不发 Cookie，Q8"local 不带 Secure"作废）。ADR-0012 取代 cloud-deploy 156 的"输一次令牌换 Cookie"（156 已作废）。
- **验收测试**：157 的 `test_settings_permissions.py`、`test_settings_login.py` 里标 `TICKET_159` 的。契约 1、2、5（模块、`org_admins` 写法、OIDC 回调路径、Cookie 名与属性、管理令牌接口）见 157 的测试 docstring 和人审结论。
- **153 留下的**：bearer 鉴权写成一个函数（153 Context"令牌"末条），本工单在同一处加 Cookie 会话，不另写一套。153 已按定的细节第 1 条用 `DATA_AGENT_ADMIN_TOKEN` 作 bearer；本工单让它换到的身份是组织管理员。
- **现状**：
  - 网页没有鉴权；API 路由在 `src/data_agent/web/app.py:107-198`，UI 兜底路由 `app.py:204-224` 会吃掉没注册的路径，登录路由要注册在 `serve_ui`（`app.py:200`）之前。UI 页面和 `/assets/*` 不要凭据，浏览器才能打开登录页（151 契约 2）。
  - 事件流用浏览器的 `EventSource`（`web/src/data/source.ts:206-219`），带不了请求头，所以浏览器只能靠 Cookie。
  - 运行子进程由 `serve_web` 的 `start_run` 起（`src/data_agent/cli.py:573-589`），带 IM 时已用 `im_config.run_env` 去掉 IM 令牌的变量（`im/config.py:127`）。
- **Slack API**（slack_sdk 的异步客户端，`.venv/.../slack_sdk/web/async_client.py`）：`openid_connect_token`（`:5507`）、`openid_connect_userInfo`（`:5535`）、`users_info`（`:6795`）、`conversations_members`（`:4274`）。slack_sdk 只在 `im` extra 里（`pyproject.toml:29-34`）；Sign in with Slack 就用它，不新增依赖，云端镜像装 `data-agent[im]`（155，定的细节第 13 条）。没装 extra 却配了 Slack 登录时，启动报错点名 extra，不影响管理令牌登录。查角色和成员用的 Bot token 照 IM 配置的变量名（`im/config.py:40-44`）。
- **权限**：
  - 表格逐格照 spec"谁能改"；`[policy]` 可把行为类收紧到管理员（键名由 157 契约或 143 的 `[policy]` 定）。
  - 不用 Slack 的"频道管理者"角色（S1）。
  - Discord/Telegram 的工作区层和访问类只组织管理员（S6）；它们的网页登录排在后面（"后续"），所以它们的用户在网页上只能经管理令牌或组织管理员的 Slack 身份进来。
  - 缓存 5 分钟，按（工作区、用户）和（频道）分键；时钟可注入；被撤管理员后过期即失去权限。
- **会话签名**：用 `hmac` 和 `DATA_AGENT_SESSION_KEY` 签；比较用 `hmac.compare_digest`；Cookie、日志、错误信息、事件文件里都没有令牌或 Slack access token 原文。
- **取证**：`docs/research/2026-11-27-chatbot-agent-config.md`（同类产品的身份与管理员权限，第 1、5 条结论）、`docs/research/2026-11-23-im-gateway-designs.md`（Hermes、OpenClaw、LangBot 的权限）；具体做法以 `decisions.md` S1、S5、S6、S9 为准。
- 只用 uv。
- **157 复核补**：本工单的键还包括 `[policy].behavior_admins_only`、`[im.slack].team_id`；`[server].public_url` 归本工单。测试用的 `https_client(app)` 不进 `with`，应用的 lifespan 不跑：OIDC state、存储不能靠 lifespan 初始化。`Access` 不另存角色表，由本工单的单元测试钉住（157 那条只查新库的表结构）。

## Acceptance

- [ ] 157 里标 `TICKET_159` 的测试去掉标记后通过；`git diff main -- tests/acceptance tests/fixtures` 只有这些删除行
- [ ] local 模式不变：已有的 `tests/acceptance/test_web_api.py`、`test_chat_api.py`、`test_im_*.py` 和 151 的守门不改就通过
- [ ] 单元测试：Cookie 签名的验证、篡改与过期；令牌常数时间比较且空令牌不放行；日志和异常文字不含令牌、access token；缓存的过期与按键隔离；运行子进程的环境里没有 OIDC 密钥和 `DATA_AGENT_SESSION_KEY`；local 下任何响应都没有 `Set-Cookie`
- [ ] 最终回复列出部署层新增的键和环境变量（名字、用途、缺了时的报错文字），供 155 写进 `docs/deploy.md`
- [ ] `make check` 通过
- [ ] 151 的 cloud 验收测试（`tests/acceptance/test_cloud_*.py`）照旧通过：cloud 服务器在只设 `DATA_AGENT_ADMIN_TOKEN`、`DATA_AGENT_SESSION_KEY`、没接 Slack 时能启动；`[server].public_url` 只在接了 Slack 登录时才是必填。

## Evidence required

贴到 Comments：
- `make check` 输出。
- `uv run pytest tests/acceptance/test_settings_permissions.py tests/acceptance/test_settings_login.py -v`。
- 不调模型的真实运行（$0）：本机起一个 cloud 配置、设了 `DATA_AGENT_ADMIN_TOKEN` 的服务器，`curl` 不带凭据得到 401；用管理令牌换会话、带 Cookie 的 `GET /api/runs` 得到 200；贴响应头（`Set-Cookie` 的属性，值打码）。

交给主会话（部署后，最终回复写出步骤）：
1. 在 Slack 应用里配好 OpenID 的重定向地址，部署后浏览器点 Sign in with Slack，登录进本工作区。
2. 用另一个工作区的账号登录，被拒。
3. 工作区管理员和普通成员各登录一次，确认能改的键符合 S1（设置页 160 合入前用 API 验证）。

## Stop conditions

- 157 的某个验收测试看起来不对，或要改它才能转绿。
- 153 没留出可扩展的鉴权函数，加 Cookie 要改 153 的结构。
- 要加运行时依赖。
- 第二轮审查修复后仍不过。
- 不停止、不重启本机的 Docker/colima 守护进程。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts：1
- Review rounds：2（Codex 1 轮、eng:code-review 1 轮，各修一次，没有超过 2 轮）
- Model spend：$0
- Outcome：—
-

## Comments

- 2026-11-27（主会话建票）：settings 的身份与权限。等 cloud-deploy 153 和 157 合入。改动在后端，照常跑 `da-review` 和 `eng:code-review`。取代 cloud-deploy 156 的令牌换 Cookie（ADR-0012）。
- 2026-11-27（主会话）：按"建 settings 工单时主会话定的细节"第 1、5、7、12、13 条改票：Blocked by 加 158；`DATA_AGENT_ADMIN_TOKEN` 同时是 bearer；签名密钥 `DATA_AGENT_SESSION_KEY`、OIDC 变量、`[server].public_url`；local 不发 Cookie；网页运行按登录的人解析设置；用 `im` extra 的 slack_sdk。去掉"签名密钥等没定"的停止条件。
- 2026-11-28（主会话）：按 151 契约复核补：151 的 cloud 测试不能被 public_url 必填打破。
- 2026-11-28（主会话）：按 157 合并前契约复核补（键、lifespan、角色表）。
- 2026-11-28（工单 agent；分支 `worktree-159-platform-identity`，`1a3e7e2`…`0039ff4`）：
  **1. `make check`**（最后一次，在 `0039ff4` 上）：exit 0。ruff、格式、basedpyright 都通过（0 errors）。pytest `4158 passed, 3 skipped, 82 deselected, 32 xfailed`。web 32 个测试文件、465 条全部通过。

  **2. 验收测试**：`uv run pytest tests/acceptance/test_settings_permissions.py tests/acceptance/test_settings_login.py -v` 结果是 `26 passed`。`git diff main...HEAD -- tests/acceptance tests/fixtures` 只有删除行：2 处 `TICKET_159 = pytest.mark.xfail(...)` 的定义、21 个 `@TICKET_159`，以及删掉定义后多出的 2 个空行（ruff 的 import 排序要求删）。

  **3. 不调模型的真实运行（$0）**：本机起一个 cloud 配置的服务器（`mode = "cloud"`，监听 127.0.0.1:18765），只设随机生成的 `DATA_AGENT_ADMIN_TOKEN` 和 `DATA_AGENT_SESSION_KEY`，用 `curl` 走一遍：

  | 请求 | 结果 |
  |---|---|
  | `GET /api/runs`，不带凭据 | `401`，`www-authenticate: Bearer` |
  | `POST /auth/token`，令牌错 | `401 {"detail":"wrong token"}`，不发 Cookie |
  | `POST /auth/token`，令牌对 | `200 {"user":null,"workspace":null,"org_admin":true}` |
  | `GET /api/runs`，只带 Cookie | `200 []` |
  | `GET /api/me`，只带 Cookie | `{"user":null,"workspace":null,"org_admin":true}` |

  令牌换会话时的响应头（值已打码）：
  `set-cookie: data_agent_session=<redacted>; HttpOnly; Max-Age=604800; Path=/; SameSite=lax; Secure`

  服务器日志和 Cookie 文件里，令牌和签名密钥原文各出现 0 次；服务器正常退出。

  **4. 审查**

  `da-review main`（Codex）提了 2 条，都属实，已修，各配一个修复前会失败的测试：
  - **P1 登录 CSRF**：别人的回调地址在另一个浏览器打开，会让那个浏览器登成别人。现在发起登录时用一个 Cookie `data_agent_sign_in`（只发往回调路径、10 分钟、HttpOnly/Secure/Lax）把 `state` 绑到发起的浏览器。先核对 Cookie，再用掉 `state`，所以别人拿来的回调地址也用不掉本人的 `state`。
  - **P2**：非 ASCII 的会话 Cookie 会导致 500。现在先按 base64url 的形状校验，不对就 401。

  `eng:code-review main`（Standards 和 Spec 两个子 agent）：
  - 修了：Slack 超时或连不上时回调不再 500，而是 400，错误文字只带异常类型名；组织管理员身份 `ADMIN`、`slack_person`、`slack_workspace`、`/api/me` 的返回体各收成一处定义，消掉重复写法。
  - 不修，理由如下：
    - **网页运行的可见性**：已登录的工作区成员现在能看到、取消、插话到所有运行（`/api/runs`、事件流、cancel、给别人的对话发消息）。这归 162（细节 4、18，本工单写明"会话查看是 162 的"），属于计划内的后续，不是遗漏。但 162 合入前这是真实暴露，见下面"需要你注意的"。
    - `/openapi.json`、`/docs`、`/redoc`（主会话定 11）：定为保持不要凭据。153 的 `test_the_api_schema_pages_hold_no_route_secret` 钉住了这个行为；页面里只有路由形状，新的 `/auth/*` 路由都没进 schema。
    - 没有 OIDC `nonce`：身份只从 `openid.connect.userInfo` 读，不读 id_token（契约 5），用不上。
    - 角色和成员缓存不清旧条目：条目数受一个工作区的人数和频道数限制，过期后会重查。
    - `bot_section` 去掉 `team_id` 再交给 IM 配置：`im/` 不在本工单 Authority 内，161 做多工作区时一并处理。
    - `Login` 和管理令牌成对传参、`web_login` 放在 `cli.py`：沿用 153 在 `cli.py` 做启动检查的位置，属于风格取舍。
    - 多工作区的映射（`teams`、按工作区的客户端）：S5 和细节 6 已定要多工作区。

  **5. 本工单自定的规则**（记进 decisions.md 供人事后看，人可推翻）：
  - 组织管理员（`[server].org_admins`、管理令牌、local 模式）能改组织层、所有工作区层和频道层，但不能改别人的个人层。
  - 不在某个频道里的 Slack 工作区管理员，也能改该频道的行为类键。
  - Discord 和 Telegram 频道的行为类键只有组织管理员能改；本人可改自己的个人层。
  - 登录来源工作区和要改的作用域不一致时，直接拒绝，不查 Slack。
  - 被删除的 Slack 用户算非管理员。Slack 出错时一律拒绝，且不缓存。
  - 登录和会话 Cookie 只在 cloud 模式开。local 模式监听非本机地址（153 的情形）仍只认 bearer，不发 Cookie。
  - 管理令牌换来的会话里存的是令牌的密钥指纹，不是令牌；换令牌后旧会话失效。
  - 配置里已不登记的工作区，它的会话失效。
  - `chat.require_mention` 是本工单先加进 schema 的（类型是 bool、没有默认值、算行为类），因为验收测试要它。它原归 161（细节 8），但 157 契约写了"谁先要谁加"。不给默认值，是为了不改变生效配置的哈希和快照；161 接着用。
  - 测试改动（都在允许范围内）：`tests/test_server_mode.py` 的 cloud 辅助函数补设 `DATA_AGENT_SESSION_KEY`；`tests/test_web_trace.py` 里 `create_app` 的替身补上 `login`、`access` 两个参数。
  **部署后的真实检查（交主会话，接了真实 Slack 应用后）**：
  1. 在 Slack 应用的 OAuth & Permissions 里加重定向地址 `<public_url>/auth/slack/callback`，开启 OpenID 的 `openid`、`profile` 两个 scope。部署时设好上表的变量，在 `[im.slack]` 里写上 `team_id`。然后浏览器打开 `<public_url>/auth/slack/login`，应跳到 Slack 授权页，回来后进入 `/`。再用 `curl -s <public_url>/api/me -H "Cookie: data_agent_session=<浏览器里的值>"` 确认返回的 `workspace` 是 `workspace:slack:<team_id>`。
  2. 用另一个工作区的账号走同样流程，应得到 403，且不发 Cookie。
  3. 工作区管理员和普通成员各登录一次，看 `/api/me`。设置页的写接口归 160，合入前能改哪些键只能这样验：
     ```
     da-remote 'cd <部署目录> && uv run python -c "import asyncio; from data_agent.settings.access import Access, Identity; ..."'
     ```
     或者等 160 合入后用它的 API。`users.info` 和 `conversations.members` 要求 bot token 有 `users:read`、`channels:read`（私有频道还要 `groups:read`）。
- 2026-11-28（主会话）：第 5 条自定规则接受（`decisions.md`"主会话定"第 17 条）；162 合入前的可见性暴露按第 16 条处理（先合 159，162 合入前 cloud 部署不接 Slack 登录，写进 `docs/deploy.md`，归 160）。
- 2026-11-28（工单 agent 交回，主会话抄）**给 `docs/deploy.md` 的新增键和环境变量**（160 照这张表写）：

| 名字 | 用途 | 缺了或不对时 |
|---|---|---|
| `DATA_AGENT_SESSION_KEY` | 签网页会话的密钥；cloud 必填 | 退出 2：`cloud mode needs DATA_AGENT_SESSION_KEY set: the key web sessions are signed with (a long random string)` |
| `DATA_AGENT_SLACK_OIDC_CLIENT_ID` | Slack 应用的 OpenID client id；cloud 且有 `[im.slack]` 时必填 | 退出 2：`Sign in with Slack needs DATA_AGENT_SLACK_OIDC_CLIENT_ID set: the Slack app's OpenID Connect client (Basic Information > App Credentials)` |
| `DATA_AGENT_SLACK_OIDC_CLIENT_SECRET` | 同上，client secret | 同上，点名这个变量 |
| `[server].public_url` | 浏览器访问服务器的 https 地址；回调地址是 `<public_url>/auth/slack/callback`；只在接了 Slack 登录时必填 | 退出 2：`[server].public_url: Sign in with Slack needs the https address browsers reach this server at (its callback is <public_url>/auth/slack/callback)` |
| `[im.slack].team_id` | 允许登录的 Slack 工作区（`T...`）；cloud 且有 `[im.slack]` 时必填 | 退出 2：`[im.slack].team_id: cloud mode signs people in with Slack and needs the team id of the workspace (T...) whose people may sign in` |
| `[policy].behavior_admins_only` | 设为 true 时，频道的行为类键只有工作区管理员能改 | — |
| 没装 `im` extra 却配了 Slack 登录 | — | 退出 2：`Sign in with Slack needs slack_sdk: install data-agent with its im extra (data-agent[im])` |

另外两点：
- 运行子进程拿不到这些变量（会话密钥、两个 OIDC 变量），也拿不到管理令牌。
- 部署文档要写明：Cookie 总是带 `Secure`，所以 cloud 必须经 https 访问。没接 Slack 时不强制填 `public_url`，如果用 http 访问，浏览器会悄悄丢掉 Cookie，令牌登录就不成功。
- 2026-11-28（主会话）：CI 绿、Codex 无意见（`0039ff4`）。PR #167 squash 合并（`4c13999f8be38ca0153bdc075761010572937f6d`）。Status done。真实 Slack 应用的登录检查等部署时做（见上）。
- 2026-12-12（主会话）：部署后的真实检查（服务器升级到 `059211f`，cloud，quick tunnel；子 agent 用人自己的 Chrome 经 playwright-cdp 扩展模式登录）：
  - 第 1 项通过：`/auth/slack/login` 跳到 Slack 授权页（`user_scope=openid,profile`、回调 `<public_url>/auth/slack/callback`），接受后回到 `/`；Cookie `data_agent_session` 带 `Secure`、`HttpOnly`、`SameSite=Lax`，7 天。`GET /api/me` 200：`{"user":"slack:U0BRNRCA82J","workspace":"workspace:slack:T0BRUE5A1E0","org_admin":true}`，`workspace` 和 `[im.slack].team_id` 一致。
  - 第 3 项只验了组织管理员（人本人），结果同上。
  - 待人：第 2 项（另一工作区账号应 403、不发 Cookie）和第 3 项的普通成员，等人建第二个 Slack 账号。
- 2026-12-12（主会话）：第 2 项（另一工作区账号）真实检查。人的 Chrome Profile 1（playwright-cdp-2）登录工作区 shenghui_1（`T0CRZ944Y3G`，用户 `U0CRKS8MSBH`）。打开 `<public_url>/auth/slack/login`：302 到 Slack；选 shenghui_1 后 Slack 报 `Something went wrong when authorizing this app.`，Error details `invalid_team_for_non_distributed_app`，没有回到 `/auth/slack/callback`（服务器日志只有 login 302、`/api/me` 401）；没有 `data_agent_session` Cookie。原因：Slack 应用没开 distribution，只能在本工作区授权，所以别的工作区在 Slack 那一步就被拦，到不了我们的 403。服务端 team_id 不符时 403、不发 Cookie 由验收测试 `tests/acceptance/test_settings_login.py`（"A team the config does not list: 403, no cookie"）和 `tests/test_platform_identity.py:243` 覆盖。主会话定：不为这项检查开 public distribution（会让任何工作区都能装这个应用）；第 2 项按"真实环境由 Slack 拦下 + 服务端路径有测试"结案。
- 2026-12-12（主会话）：两个真实身份的部署后检查（子 agent；ADMIN = `U0BRNRCA82J` 用 Chrome Default，MEMBER = `U0CS353AYU9` 用 Chrome Profile 1，都经 playwright 扩展模式；两人都在 `allowed_users`）：
  - 第 3 项普通成员通过：MEMBER 登录后 `/api/me` 200 `{"user":"slack:U0CS353AYU9","workspace":"workspace:slack:T0BRUE5A1E0","org_admin":false}`（ADMIN 同时 `org_admin:true`）。
  - MEMBER 写入（`PUT /api/settings`）：org 层 `instructions.text`、`limits.effort` 403；工作区层 403（不是工作区管理员）；本人层 `instructions.text` 200（已写 null 撤回），本人层 `chat.sources`（非行为类）403；别人个人层 403 `you may not see the settings of user:slack:U0BRNRCA82J`；频道 `#data-agent-test` 的 `chat.sources` 403、`instructions.text` 200（已撤回，频道里出了设置和撤回两条公告）。和"主会话定"第 17 条一致（`access.py:114-131`，本部署没开 `behavior_admins_only`）。撤回后 `GET /api/settings` 确认个人层、频道层没有存储值。
