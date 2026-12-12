# 160 — 设置页（前端为主）：分层编辑、来源标注、锁定灰显、不一致提示与覆盖、改动历史；登录页；联网勾选跟随生效设置

Status: done
Blocked by: 158, 159
Spec: ../spec.md（Implementation Decisions"设置的两类键（S7）""作用域与权限""网页登录"；"存储与审计"的改动记录）；cloud-deploy 156 的联网默认值部分（156 已作废，并入本工单）
Claimed by: claude-code (Opus 5.5) 2026-11-28
Branch: worktree-160-settings-page

## Goal

网页有一个设置页：
- 按层（组织、工作区、频道、个人）查看和编辑设置类的键；每个值标来源（代码默认 / 文件 / 数据库的哪层 / 锁定）；`[policy]` 锁定的键灰显不可改；当前身份不能改的键（S1）只读；部署层的键（数据源连接、模型列表、`[server]`、`[policy]` 等）可看不可改，数据源只显示名字、类型、是否只读，提示新增找部署管理员（S3）。
- 文件与数据库不一致时提示，组织管理员有"用文件的值覆盖"按钮。
- 每层可看改动历史。
- 打开 `!configure` 给的链接直接到该频道的设置。
- 未登录时（API 401）显示登录页：cloud 有 Sign in with Slack 按钮；没接 Slack 的部署显示管理令牌输入框（159 的接口）。local 不出现登录页。
- 网页表单和对话页的"联网"勾选默认值取自 `/api/options` 给的生效联网设置，不再写死 `true`；409 的 `detail` 显示给使用者（原 cloud-deploy 156 的第二部分）。

157 里标 `TICKET_160` 的测试全部转绿。

## Authority

- May edit：
  - `web/src/`：
    - 新的设置页目录（如 `web/src/settings-page/`）和登录页组件；
    - `App.tsx`：设置页和登录页的路由、401 时显示登录页；
    - `data/source.ts`：设置接口、登录接口、401 的识别、`RunOptions` 加联网默认值；
    - `local/NewRun.tsx`、`chat-page/Conversation.tsx`：联网勾选的默认值；
    - 以及这些文件旁边的 vitest 测试（不是 `acceptance/` 目录）。
  - `src/data_agent/web/app.py`，只做设置页要的后端接口：按层读写、来源与锁定、"用文件的值覆盖"、改动历史（157 契约 6），`/api/options` 加联网默认值字段。存储调 158、权限调 159，不在这里另写一套。
  - `tests/acceptance/`：唯一例外，删掉 157 文件里的 `TICKET_160` 标记，以及因此没用了的 import 或定义（AGENTS.md 硬规矩）。
  - `tests/`（除 `tests/acceptance/`）：后端接口的单元测试。
- Must not edit：
  - `tests/acceptance/` 里除 `TICKET_160` 标记以外的一切；`web/src/*/acceptance/`；`tests/fixtures/`。
  - `src/data_agent/` 里 `web/app.py` 以外的文件：158 的存储、159 的身份与权限、161 的 IM、`launcher.py`/`conversations.py` 的联网上限与 409（153）。
  - `web/e2e/`、`web/package.json`、`web/pnpm-lock.yaml`（不加依赖）。
  - `evals/`、`skills/`、`docs/`（文档归 155）、`Dockerfile`、`deploy/`。
  - `Makefile`、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: none
- Spend cap: $0。不调模型。

## Context

行号取自 main `30a18e9`。product-config 144（表单不列消融配置、显示生效配置摘要）、149（运行详情显示配置），cloud-deploy 153，以及 158、159 都会改这些文件。认领时按符号名在当前 main 上核对。

- **决定**：spec"设置的两类键（S7）""作用域与权限"的表"网页登录"；ADR-0012 决定 1、3、5；`decisions.md` S1、S3、S7、S9 原文；Q8"人定的 5 个"第 4 条（联网默认关、单次运行不能超过配置、409、表单的联网勾选默认值跟服务器配置走）。ADR-0012 后，`[sandbox].network` 是设置类键，"服务器配置"读作当前身份、当前作用域的生效设置。
- **验收测试**：157 的 `test_settings_api.py`、`test_settings_seed.py` 里标 `TICKET_160` 的（接口路径与形状、`/api/options` 联网默认值的字段名，见 157 契约 6 和人审结论）。前端没有验收测试，由本工单在 `web/src/` 旁写 vitest。
- **后端现状**：
  - API 路由在 `src/data_agent/web/app.py:107-198`；`/api/options` 在 `:107-114`；UI 兜底路由在 `:204-224`，新接口注册在 `serve_ui`（`:200`）之前。`create_app` 签名（`:73-79`）被钉住，只往后加带默认值的参数。
  - 鉴权与会话由 159 接进 app；存储与解析由 158 提供。
- **前端现状**：
  - 路由在 `web/src/App.tsx:47-59`（`Place`、`currentPlace`）；运行详情页地址 `<base>runs/<id>`（`web/src/run-page/route.ts` `readRoute`、`routeUrl`）。
  - 所有 API 调用经 `localSource` 的 `send`（`web/src/data/source.ts:233-240`），失败时经 `reason` 取 FastAPI 的 `detail`（`source.ts:346-352`）。同源 `fetch` 默认带 Cookie；`EventSource`（`browserStream`，`source.ts:206-219`）同源时也带 Cookie。
  - `RunOptions`（`source.ts:37`）现在只有 `data_sources`、`task_types`、`configs`（144 会改）；表单在 `local/NewRun.tsx:23-34` 的 `useEffect` 读它。
  - 联网勾选写死默认 `true`：`web/src/local/NewRun.tsx:18`（勾选框 `:103`，提交 `:53`）、`web/src/chat-page/Conversation.tsx:73`（勾选组件 `:26-47`，发送 `:101`）。对话页经 `live.options()`（`source.ts:332`）拿 options。
  - 现有错误显示（如 `NewRun.tsx:33`）照旧；409 的 `detail` 用同一处显示。
  - 在线回放（`web/src/site/`，`VITE_DATA_SOURCE` 不是 `local` 时，`App.tsx:40-42`）没有后端：设置页和登录页只在 live 下出现，回放构建不受影响。
  - local 服务器上网页的样子和现在一样：没有登录页，勾选默认跟 `/api/options`（local 默认联网，ADR-0010）。
- **取证**：`docs/research/2026-11-27-chatbot-agent-config.md` 第 1、2、11 条结论（行为配置放在产品的管理面；组织 > 工作区 > 频道的继承；nao 用环境变量播种、界面存过的不覆盖）；S7 的"用文件的值覆盖"是为避开 Open WebUI 的旧值陷阱（`decisions.md` S7 原文）。
- **审查分两半**（`decisions.md`"建 settings 工单时主会话定的细节"第 2 条）：
  - 后端文件（`src/data_agent/web/app.py` 和 `tests/` 下的单元测试）：第 5 步跑 `da-review main` 和 `eng:code-review main`；第 7 步照后端工单读 Codex GitHub app 的意见（只看后端文件的条目）。
  - 前端文件（`web/src/`）：照 AGENTS.md 前端工单，不用 Codex；第 5 步的 `eng:code-review main` 覆盖它，第 7 步由主会话派一个上下文干净的 Opus 5.5 子 agent（只读）审 PR 里 `web/src/` 的 diff。
  - 最终回复分开列出后端和前端的改动，以及两半各自的审查结果。
- 只用 pnpm、uv。
- **157 复核补**：`GET /api/me` 的返回被 157 钉成恰好 `{user, workspace, org_admin}` 三个字段（`test_settings_login.py:196`），不要加字段；测试不跑 lifespan，设置 API 不能靠 lifespan 初始化。
- **按作用域列选项**（158 交回）：`/api/options` 今天仍列出 `chat.sources` 关掉的数据源（提交会得 400）；设置页和运行表单按登录的人所在作用域只列开放的数据源和 MCP 服务器。

## Acceptance

- [ ] 157 里标 `TICKET_160` 的测试去掉标记后通过；标 `TICKET_158`、`TICKET_159` 的照旧通过
- [ ] vitest 覆盖：
  - 每个值的来源标注；锁定的键灰显不可改；不能改的键只读；部署层的键只读、数据源不显示连接串。
  - 不一致提示；非管理员看不到"用文件的值覆盖"；管理员点了之后调覆盖接口、提示消失。
  - 保存调写接口；403、4xx 的 `detail` 显示给使用者。
  - 改动历史按层显示；密钥类只显示"改过"。
  - API 返回 401 时显示登录页；cloud 有 Slack 登录按钮；管理令牌提交成功回到原页面、失败显示错误。
  - 联网勾选的默认值取自 `/api/options`：`false` 时不勾，`true` 时勾；409 的 `detail` 显示给使用者。
- [ ] 不登录的 local 服务器上，已有的 vitest、`web/src/*/acceptance/` 和 `web/e2e/chat.spec.ts` 不改就通过（`make test-integration` 的 Playwright 部分由主会话跑）
- [ ] 后端接口的单元测试：权限拒绝时库不变；数据源接口的响应里没有连接串和密码
- [ ] `make check` 通过（含 `pnpm --dir web typecheck`、`pnpm --dir web test`）
- [ ] `docs/deploy.md` 补 159 新增的键和环境变量（`DATA_AGENT_SESSION_KEY`、`DATA_AGENT_SLACK_OIDC_CLIENT_ID`/`_SECRET`、`[server].public_url`、`[im.slack].team_id`、`[policy].behavior_admins_only`、缺了时的报错原文、Cookie 总是 `Secure` 所以 cloud 必须走 https）、Slack 应用要配的重定向地址和 scope（`openid`、`profile`，bot 的 `users:read`、`channels:read`、`groups:read`），以及"162 合入前 cloud 部署不要接 Slack 登录"（`decisions.md`"主会话定"第 16 条；162 合入后删掉这句）。159 交回里的表格原文见 159 工单最后一条工单 agent Comment。本工单 Authority 照此放宽到 `docs/deploy.md`。

## Evidence required

贴到 Comments：
- `make check` 输出。
- `uv run pytest tests/acceptance/test_settings_api.py tests/acceptance/test_settings_seed.py -v`。
- `pnpm --dir web test` 里本工单测试文件的输出。
- 截图（工单 agent 用 Playwright 自己拍，不调模型）：本机 local 服务器的设置页（来源标注、锁定灰显、不一致提示、改动历史），以及一个用管理令牌登录的 cloud 服务器的登录页。

交给主会话（部署后，最终回复写出步骤）：
1. 浏览器 Sign in with Slack，打开设置页，看到自己工作区的层；普通成员改频道说明成功、改模型被拒。
2. 在 Slack 里 `@bot !configure` 拿到的链接直接打开该频道的设置（161 合入后）。
3. cloud 不开联网时表单勾选默认不勾；勾上提交得到 409 的提示。截图贴进 Comments。

## Stop conditions

- 157 的某个验收测试看起来不对，或要改它才能转绿。
- 158 的存储或 159 的权限函数缺接口，要改它们的代码才能做。
- 157 契约 6 没写进测试，或人审结论和 S1、S3、S7 矛盾。
- 要加前端依赖或运行时依赖。
- 第二轮审查修复后仍不过。
- 不停止、不重启本机的 Docker/colima 守护进程。本工单不需要 Docker。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 3
- Review rounds: 4
- Model spend: $0

## Comments

- 2026-11-27（主会话建票）：设置页，前端为主。等 158、159 合入。审查见 Context"审查分两半"。原 cloud-deploy 156 的"联网勾选跟随服务器配置"并入本工单（156 作废）。设置的 HTTP API（带权限检查）归本工单。
- 2026-11-27（主会话）：按"建 settings 工单时主会话定的细节"第 2 条改票：设置的 HTTP API 归本工单；审查分两半（后端文件 `da-review` + `eng:code-review` + Codex GitHub app，前端文件 Opus）。
- 2026-11-28（主会话）：按 157 合并前契约复核补（`/api/me` 形状、lifespan）。
- 2026-11-28（主会话）：按 158 交回补 Context：`/api/options` 按作用域列选项。
- 2026-11-28（主会话）：按 159 交回补验收标准：`docs/deploy.md` 的登录配置和"162 前不接 Slack 登录"。
- 2026-11-28（工单 agent；分支 `worktree-160-settings-page`，`8b5bea9`…`cf2cdc8`）：
  **Real run** (local server, `data-agent web --config /tmp/da160/demo/local/config.toml`, with `[policy] network=false, max_budget_usd=2`; the store was seeded with `effort=high` and the file then changed to `low`):
  - `PUT instructions.text` → 200.
  - `PUT sandbox.network=true` → `{"detail":"sandbox.network: org sets it, but the config's [policy] locks it (policy)"}`.
  - `/api/options` → `['shop'] network_default False`.
  - `GET /api/settings?scope=org` → `mismatches [{'key':'limits.effort','file':'low','db':'high'}]`. `sandbox.network` came back `locked`, read-only; `server.port` came back `deployment`, read-only.
  - History rows were attributed to `config:files`, then `local:web`.
  - A cloud server with only the admin token: `/auth/methods` → `{"slack":false,"token":true}`, `/api/me` → 401. Signing in with the token went back to `/settings?scope=org`.
  - This run and the screenshots were taken at `2166d7d`, before both review-fix rounds.

  **Screenshots:** in `/tmp/da160/shots/` (copies also in the worktree's `.playwright-mcp/`; both go away with the worktree):
  - `settings-local-org.png`: source labels, the locked row greyed out, the mismatch notice;
  - `settings-local-history.png`, `settings-local-sources.png`;
  - `login-cloud-token.png`;
  - `cloud-after-token-signin.png`.

  **Acceptance tests:** `uv run pytest tests/acceptance/test_settings_api.py tests/acceptance/test_settings_seed.py tests/test_web_settings.py -v` → 22 passed, including all 5 tests that were marked `TICKET_160`. In those two acceptance files, the only edit was removing the marker and its definition.

  **Changes, backend:**
  - `app.py`:
    - the settings routes `GET`/`PUT /api/settings`, `/history` and `/use-file`;
    - `/api/options` lists only the person's open sources and adds `network_default`;
    - a new `GET /auth/methods` tells the sign-in page whether the server has Slack and/or the token form.
  - `tests/test_web_settings.py`: 11 unit tests, including "a refusal leaves the store unchanged" and "no connection string or password in any response".

  **Changes, frontend** (`web/src/`):
  - the new `settings-page/` folder (settings page, sign-in page, `model.ts`);
  - `App.tsx` (routes, 401 shows the sign-in page, the return address is kept across Slack sign-in);
  - `source.ts` (account and settings calls, 401 handling);
  - the network box in `NewRun.tsx` and `Conversation.tsx`;
  - vitest files next to each.

  **Changes, docs** (`docs/deploy.md`): the sign-in variables and the 159 table, https for cloud, the Slack app's redirect URL and scopes, the "before 162" paragraph, and a short settings-page section.

  **Reviews:**
  - `da-review main` (Codex) raised 5 P2s, all correct, all fixed in `16c67d6` with tests:
    - use-file skipped the per-key permission check;
    - a stored value that a later `[policy]` lock blocks couldn't be cleared from the page;
    - saving an empty list sent `null`;
    - the form's network box used the startup switch instead of the effective setting;
    - a save answered after switching layers could overwrite the new layer.
  - `eng:code-review main` fixes (`cf2cdc8`): a dead branch, an unused `signOut`, optional API fields made required, a wrong docstring, the docs wording for "162 前" and for `behavior_admins_only`, and a restored caveat in the "见后续" block.
  - Not fixed, with reasons:
    - Backend:
      - `Overlay` subclasses `Store` (Refused Bequest): `resolve` takes a `Store`, and 158's code is outside Authority.
      - `app.py` is about 920 lines: Authority only allows `app.py`, so no new module.
      - Kind strings aren't a `Literal`: judgement call.
    - Frontend:
      - The textarea is chosen by hardcoding `instructions.text`: the schema has no long-text type.
      - Duplicated busy/error blocks: judgement call.
      - The 6-level page-title ternary in `App.tsx`: judgement call.
  - The round-2 fixes have not been reviewed again.
  - I did not run `web/e2e` or the online-site build; Playwright belongs to the main session's `make test-integration`.
  - The frontend half still needs the clean-context Opus review of the PR's `web/src/` diff.

  **Implementer choices** (to record in `decisions.md`):
  1. A new `GET /auth/methods` route; nothing told the page whether Slack sign-in exists.
  2. Writer labels in the history when no single person writes: `local:web` (local mode) and `admin:token` (the admin token).
  3. Read rule: anyone signed in reads the org layer; a workspace and its channels are readable by people signed in from that workspace; a personal layer by its owner; org admins read everything. Otherwise 403.
  4. `PUT` with `value: null` takes the layer's value away (Reset).
  5. Extra fields: `type`, `choices` and `resettable` on each key, `errors` on the layer, `open` on each source.
  6. Mismatches are returned only for the org layer.
  7. The settings page lists all data sources with an `open` flag, against the ticket's "只列开放的": an editor needs the full set to change `chat.sources`. The run form lists only open sources.
  8. `/api/options` has no MCP list; the form doesn't pick MCP servers.
  9. The token form shows only when the server has no Slack sign-in.
  10. Clearing a list that has items saves `[]` (opens nothing); taking the value away is Reset.

  **Needs a human decision or follow-up:**
  - **Slack before 162 is stricter than decision 16 says.** In cloud mode, configuring `[im.slack]` forces Slack sign-in. So until 162 merges, a cloud deployment can't run the Slack bot at all, not just skip Slack sign-in. Please put "delete the before-162 paragraph in `docs/deploy.md`" into 162's acceptance criteria.
  - **Handoff step 3 can't be done in the run form.** With the network off, the form's box is disabled, so it can never send a run that gets a 409. Do step 3 from the chat page's network toggle instead.
  - **Known limit:** the settings page checks permission once per key, and Slack errors aren't cached. During a Slack outage each page load makes about two failing Slack calls per key. The answer only depends on behaviour key vs access key, so it's a small follow-up.
  **部署后的真实检查（交主会话）**：
  1. In a browser, Sign in with Slack and open Settings; you should see your workspace's layers. As an ordinary member, changing the channel's `instructions.text` succeeds and changing `roles.main` is refused with 403.
  2. After 161 merges: in Slack, `@bot !configure`; the link should open that channel's settings directly.
  3. On cloud with the network not turned on, the form's network box starts unticked and is disabled. To see the 409, use the chat page: tick the network toggle and send a message. Screenshot both into Comments.
- 2026-11-28（主会话）：实现者自定 1–10 接受（`decisions.md`"主会话定"第 19 条）；"162 之前"比第 16 条写的更严（cloud 配了 `[im.slack]` 就强制 Slack 登录，162 前 cloud 部署整个不能跑 Slack bot），第 16 条已改、删那段写进 162 验收标准。前端部分另派上下文干净的 Opus 审。
- 2026-11-28（主会话）：前端由上下文干净的 Opus 子 agent 审（`cf2cdc8`）：无 must-fix；字段、401/返回地址、层切换竞态、Reset 与空列表、锁定与部署标签、网络框默认、安全（无 token 存储、无 innerHTML）都对。退回第 1 轮要修的前端项（等 Codex 一起）：
  1. **should-fix**：`web/src/settings-page/SettingsPage.tsx:248` 的 `useEffect(() => setText(editText(row.value)), [row.value])`：每次保存的回应都是新 JSON，列表值每次是新数组，保存任何键都会冲掉列表行（如 `chat.sources`）未保存的编辑。依赖改成 `editText(row.value)`（字符串）；配测试。
  2. **should-fix**：`web/src/local/NewRun.tsx:123-137` 网络框现在跟随生效设置，标签还写 "(off on this server)"、`askedNetwork`/`NetworkBox` 注释还说"服务器的开关"；改成如 "(off in the settings here)"，注释同改。
  3. 可访问性（顺手）：每行的 Save/Reset 加 `aria-label`（含键名）；只读原因不只放 `title`（屏幕阅读器读不到），在行内给可见或 `sr-only` 文字；锁图标加 `role="img"`。
  4. 历史时间标 UTC（`SettingsPage.tsx:362` 截掉了 `+00:00`）。
  5. 可选：放弃的 Slack 登录留下的返回地址，在 `/api/me` 成功时清掉（`LoginPage.tsx:73`、`App.tsx:71-75`）；`Conversation.dom.test.ts` 那条 `act(...)` 警告包进 `await act(async …)`。
- 2026-11-28（主会话）：PR #169 CI 绿；Codex 1 条 P2，加进第 1 轮。**退回（第 1 轮）：在原分支 `worktree-160-settings-page` 上接着修**：上一条 Comment 的前端 1–5，加：
  6. **带点的名字的键过设置 API 丢了边界**（`src/data_agent/web/app.py:452` 附近）：`[mcp.servers."gh.mirror"]` 这种合法配置，`Key` 转成字符串后 `gh.mirror` 的边界没了；GET 标为可编辑，保存返回的键（如 `mcp.servers.gh.mirror.allowedTools`）时交给 `Access.can_edit` 的是普通字符串，`node_at` 拆成别的段，403。这类 MCP 服务器在设置页改不了也重置不了。API 里保留键的段（如返回时用 TOML 风格的带引号写法 `mcp.servers."gh.mirror".allowedTools`，或单独给 `parts` 数组），收到后先还原成 `Key` 再做权限检查和存储；前端照传。配修复前会失败的测试（GET 后原样 PUT 带点名字的键成功）。
  - 先 merge origin/main（161 已合入，`web/app.py`、`docs/deploy.md` 可能冲突，两边行为都保留）。
- 2026-11-29（工单 agent，退回第 1 轮；`c1f6907`…`2a2677a`）：
  - 2026-11-29 (ticket agent; returned round 1; branch `worktree-160-settings-page`, `c1f6907`…`2a2677a`):

    **Merge.** Merged origin/main into the branch (`c1f6907`). The only conflict was the import block of `web/app.py`; I kept both sides. Main's git refresh is unchanged.

    **The 6 returned items:**
    1. **List edits wiped by saving another key** (`c448ede`). The text box now reloads only when the value's text changes, not on every save answer. Test: `SettingsPage.dom.test.ts` "a list's edit not yet saved stays…", which failed before.
    2. **Network box wording** (`c448ede`). The label now reads "(off in the settings here)", and the comments on `askedNetwork` and `NetworkBox` say "effective settings"; `NewRun.test.ts` checks the new text.
    3. **Accessibility** (`c448ede`):
       - Save and Reset have an `aria-label` that names the key;
       - the read-only reason is also on the page as screen-reader text (`sr-only`);
       - the lock icon has `role="img"`.

       Tested.
    4. **History times in UTC** (`c448ede`). The time is converted through `Date` and shown with "UTC". The test uses a `+01:00` time and failed before.
    5. **Optional items** (`c448ede`, `0ee05a6`):
       - **Return address.** The kept address is still taken on every load, but used only when the page landed on is the site's root `/`, where Slack's callback always sends the person. Any other address the person opens is not redirected. The Comment asked to clear it when `/api/me` succeeds instead. Known gap: opening `/` itself after giving up a Slack sign-in still goes to the old address.
       - **`act(...)` warnings.** Fixed in `Conversation.dom.test.ts`, `NewRun.dom.test.ts`, `SettingsPage.dom.test.ts` and `SignIn.dom.test.ts`. The full web suite now shows 0 of them.
    6. **Keys with a dot in a name** (`c448ede`):
       - The API now writes a key with TOML quoting where needed (`key_text`, e.g. `mcp.servers."gh.mirror".allowedTools`).
       - Write, Reset and "use the file's values" turn the key back into its parts (`key_of`) before the permission check and the store. A key that isn't in that exact form gets 422.
       - Mismatches and errors give the key with its parts too.
       - Test `test_a_key_through_a_name_with_a_dot_is_written_as_the_page_got_it`: GET, then PUT, use-file and Reset with the exact key from GET; the old unquoted form gets 403, a broken one 422. It failed before (KeyError).
       - **The Codex premise only half holds.** `data-agent web` refuses an MCP server name with a dot at startup (`cli.serve_web` → `config_mcp` → `external_mcp.check_server`). Real run: `[mcp.servers."gh.mirror"]` → `data-agent web: error: [mcp]: MCP server 'gh.mirror': a name has only letters, digits, '-' and '_'`. So the dotted MCP write is reached only through `create_app` in the unit test. Model names can hold dots (`[models."gpt-4.1"]`), and their rows now show with quoting.

    **Real run** (local server, `data-agent web --config /tmp/da160/r1/config.toml` with `[models."gpt-4.1"]`):
    - GET → `models."gpt-4.1".input_price deployment False`; the `roles.main` choices include `gpt-4.1`.
    - PUT `roles.main=gpt-4.1` → `[('roles.main', 'gpt-4.1', 'org')]`.
    - PUT `models."gpt-4.1".input_price` → `{"detail":"you may not change models.\"gpt-4.1\".input_price in org"}`.
    - PUT key `limits.effort # x` → `{"detail":"limits.effort # x: not a key"}`.

    **Browser check** (Playwright, built UI, local server, `2a2677a` code), with `args = ["--header", "Accept: application/json,text/plain"]`:
    - The editor shows one item per line, and an unchanged Save keeps the value as `["--header","Accept: application/json,text/plain"]`.
    - While a delayed write was on its way, Save on `limits.effort` was disabled; it was enabled again after the answer.
    - Screenshot: `/tmp/da160/shots/settings-list-one-per-line.png`.

    **Found during the merge check (`2a2677a`).** `data-agent web` gives the app its config with the git values already pulled. So the settings page showed the pull's local path for a git-valued key (e.g. `skills.dirs`). Saving it unchanged wrote that path into the store, which a later pull's cleanup may delete, and created a false mismatch. Probe before the fix:
    - `PUT unchanged: 200 [['/tmp/…/pull/skills']] [{'key': 'skills.dirs', 'file': ['git+https://…'], 'db': ['/tmp/…/pull/skills']}]`

    Fix in `app.py` (`written`, the same rule as `config.with_pulls`): a value that is the files' pulled value shows as its git value as written. Saving it unchanged now gets the store's 422 ("a git source is set only in the deployment's config files"), and nothing is stored. Test: `test_a_git_value_shows_as_written_and_is_not_saved_as_its_pull`, which failed before.

    **Checks:**
    - `make check` (one copy, at `c448ede`'s code, output in `runs/make-check-160-r1.txt`): ruff and format clean, basedpyright `0 errors, 0 warnings, 0 notes`, pytest `4361 passed, 3 skipped, 92 deselected, 3 xfailed`, web `Test Files 38 passed, Tests 507 passed`.
    - After `0ee05a6` and `2a2677a`, I didn't run full pytest again (memory is tight). I re-ran:
      - `pnpm --dir web test` → `38 passed / 509 passed`, 0 `act` warnings;
      - `pnpm --dir web typecheck` → 0 errors;
      - ruff, format and basedpyright → clean;
      - `uv run pytest tests/acceptance/test_settings_api.py tests/acceptance/test_settings_seed.py tests/test_web_settings.py -v` → 24 passed, including all 5 tests that used to be marked `TICKET_160` (output in `runs/accept-160-r1.txt`).

    **Reviews:**
    - `da-review main` (Codex) raised 2 P2s, both on the frontend; both are right and both are fixed in `0ee05a6`, with tests:
      - Lists were edited joined by commas, so an item holding a comma came back as several items. They are now edited one item per line, kept exactly as written, including empty items; only a final newline is dropped.
      - Two saves at once let an older layer snapshot overwrite a newer one. The page now makes one change at a time: all Save, Reset and "use the file's values" buttons are disabled while one is on its way.
    - `eng:code-review main`, Standards: no hard violations. Judgement calls:
      - Fixed:
        - a comment on the `key_of` parse;
        - `here()` computed twice in `App.tsx`;
        - error keys now go through the same parts lookup as mismatches.
      - Not fixed, with reasons:
        - Keys sent as a list of parts instead of a TOML string: contract 6 pins `key` as a string.
        - `Mismatch.key` and `Change.key` are plain dotted strings (158's types, outside Authority). Mismatches and errors are mapped back through the layer's own keys. History still shows `mcp.servers.gh.mirror…` unquoted; that is display only.
        - The return address assumes Slack lands on `/`, matching the server's hardcoded `RedirectResponse("/")`; it is in the docstring.
        - No test for `utcText`'s fallback on a time it can't read.
        - The read-only reason is both a `title` and `sr-only` text; I kept the tooltip for sighted users.
    - `eng:code-review main`, Spec: items 1–6 done and Authority respected; nothing missing beyond the item 5 gap above.
    - Not reviewed again:
      - `0ee05a6` (list editor and one change at a time): frontend, for the main session's clean-context Opus review.
      - `2a2677a`: a backend change (`written`) plus the list's empty items.

    **Known limit, for the main session:** the store takes MCP server names the runtime refuses (`mcp.servers.bad__name.command` → 200 even before this round); now a dotted name (`mcp.servers."x.y".command` → 200) joins them. Checking names belongs to 158's store (`checked_value`), not `app.py`. Suggest a follow-up ticket.

    **Implementer choices** (to record in `decisions.md`):
    1. Keys go over the settings API as TOML-quoted dotted keys, checked strictly both ways; any other form gets 422.
    2. List settings are edited one item per line, kept exactly as written.
    3. One change at a time per settings page.
    4. The return address is used only when the page loads at `/`, instead of being cleared when `/api/me` succeeds.
    5. A git-valued key shows its git value as written, not the pull's path.

  ---
- 2026-11-29（主会话）：实现者自定 1–5 接受（`decisions.md`"主会话定"第 20 条）；存储收下运行时会拒的 MCP 服务器名进后续清单。新前端提交另派 Opus 审。
- 2026-11-29（主会话）：第 1 轮前端由上下文干净的 Opus 子 agent 复审（`cf2cdc8..2a2677a`）：返回的 1–6 都修好、都有修复前会失败的测试，一次只改一处的锁不会卡住；无 must-fix。第 2 轮（最后一轮）要修的前端项（等 Codex 当前 head 的意见一起）：
  1. **should-fix**：列表最后一项是空串时丢掉（`web/src/settings-page/model.ts:77-78`、`:86`）：`editText(['a', ''])` 得 `'a\n'`，`parseValue` 去掉末尾空行回来成 `['a']`，原样保存就悄悄改了值；只有空串或空白项的列表（`['']`、`[' ']`）被 `:61` 的 `trimmed === ''` 分支变成 `[]`。`editText` 在最后一项是空串时多加一个换行，列表在文字有换行或非空时不走 trim 捷径；加 `['a', '']`、`['']`、`[' ']` 的往返测试。
  2. 可选：只读原因的 `title` 和 `sr-only` 可能被读两遍（`SettingsPage.tsx:308-312`），去掉 `title` 或用 `aria-describedby`；列表编辑框高度封顶约 8 行（`:355`）。
- 2026-11-29（主会话）：Codex 在 `2a2677a` 上无新意见。**退回（第 2 轮，最后一轮）：在原分支上修上一条 Comment 的第 1 条（可选第 2 条）**；先 merge origin/main。
- (2026-11-29, ticket agent; returned round 2; branch `worktree-160-settings-page`, `34d1812`…`7540029`):

- **Merge.** Merged origin/main (`34d1812`) with no conflicts. It only brought in changes to `.scratch/` and `decisions.md`.
- **Item 1: a list's empty last item was dropped** (`885445e`, `web/src/settings-page/model.ts`).
  - `editText` adds a newline after an empty last item, so `['a','']` becomes `'a\n\n'` and `['']` becomes `'\n'`.
  - `parseValue` now handles lists first, before any trimming. Only text with no characters at all means "no items": `[]` when the value is a list now, otherwise unset. Blank lines count as items.
  - Test: `model.test.ts` "a list whose last item is empty, or whose items are all blank, comes back the same". It covers `['a','']`, `['']`, `[' ']`, `['','']`, `['a',' ']` and `[]`. Before the fix it failed with `expected [ 'a' ] to deeply equal [ 'a', '' ]`.
  - I changed one assertion in this ticket's own unit test. `parseValue('list[str]', ' ', ['shop'])` was expected to give `[]` and now gives `[' ']`. That old expectation was the bug the return described ("列表在文字有换行或非空时不走 trim 捷径").
- **Item 2, optional** (`885445e`, `7540029`, `SettingsPage.tsx`).
  - **Read-only reason.** The value no longer has a `title` repeating the reason. It is now said once, as screen-reader-only text. Sighted users still see the lock icon, "held by [policy]", the separate Deployment section, and the absence of an input box.
  - **List editor height.** The list editor is at most 8 lines tall; longer lists scroll.
  - **Tests.** In `SettingsPage.dom.test.ts`, the no-tooltip check and "a long list's editor stops growing at 8 lines" both failed before the fix. I also confirmed the narrowed no-tooltip check fails again when the `title` is put back.
- **Checks:**
  - `pnpm --dir web test` → `Test Files 38 passed (38)`, `Tests 511 passed (511)`.
  - `pnpm --dir web typecheck` → 0 errors.
  - Not run, as instructed: full `make check`, `da-review` (frontend change), and a browser check.
- **Review** (`eng:code-review`, one run):
  - Standards: no hard violations.
    - Fixed (`7540029`): the new test's check for no `[title]` covered the whole row, and the Reset button has a title. It now checks only the value.
    - Not fixed, with reasons:
      - The "newline ends the last item" rule lives in both `editText` and `parseValue`. They are inverses, and the round-trip test holds them together.
      - The magic numbers 2 and 8 are explained in the comment.
      - `['a','']` gets 3 editor lines: cosmetic.
      - An item ending in `\r` or holding `\n` can't round-trip. This is old behaviour and inherent to one item per line; nobody asked for it.
  - Spec: items 1 and 2 are fully done, each with a test that failed before the fix. Authority respected, no scope creep.
- **Known behaviour change, for the main session:**
  - Text of only whitespace or blank lines is now saved as items, as the return asked. For example, a stray Enter in a cleared `chat.sources` saves `['']`, not `[]`. I haven't checked how the server's validation treats an empty source name.
  - Sighted users no longer get a tooltip with the read-only reason. The return allowed removing the `title`; using `aria-describedby` would have kept the tooltip.
- 2026-11-29（主会话）：第 2 轮前端由上下文干净的 Opus 子 agent 复审（`34d1812..7540029`）：无 must-fix/should-fix；列表各情形往返成立，新测试修复前会失败；`chat.sources` 和内联 `chat.mcp` 里的空名被 422 拒绝、不存。nit：用 `mcp.file` 时空名到运行时才报错、报错里名字显示为空，进后续清单（"主会话定"第 22 条）。
- 2026-11-29（主会话）：第 2 轮核查：CI 绿（`7540029`）；Codex 1 条新 P2（`docs/deploy.md:168` 说换管理令牌后"旧会话全部失效"，实际只让管理令牌登录的会话失效，Slack 会话要换 `DATA_AGENT_SESSION_KEY`；对照 `settings/login.py` `sign`/`verify` 属实）。本工单已用完 2 轮，文档一句由主会话在本分支直接改。
- 2026-11-29（主会话）：CI 绿（`978959a`）。PR #169 squash 合并（`5fbaf873aa651783c97e160e74456f4430ca9876`）。Status done。部署后的真实检查见上。`docs/deploy.md` 的"162 合入前"一段由 162 合并时删。
- 2026-12-12（主会话）：部署后的真实检查（服务器升级到 `059211f`，cloud，quick tunnel；子 agent 用人自己的 Chrome 经 playwright-cdp 扩展模式登录）：
  - 加载通过：四层（组织、工作区 T0BRUE5A1E0、频道 C0CLANBP0RM、个人）都在；`sandbox.network` 显示 "locked by [policy]" 不可改；`roles.main` 来源 "environment DATA_AGENT_MODEL"。
  - 保存通过：频道层 `instructions.text` 保存后来源为 "database: channel layer"，`/api/settings/history` 记 `user=slack:U0BRNRCA82J`、`before=null`；Reset 后多一条 `after=null`，`/api/settings` 回到 `value=null, source=null`（已还原）。
  - Memory 一节通过：显示 demo 的 definition 一条，待批为空；`/api/memory` 200（1 条 active），`/api/memory/proposals` 返回 `[]`。
