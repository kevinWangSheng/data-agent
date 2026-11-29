# 153 — `[server].mode`：令牌、监听地址、启动检查、联网、锁定、`/healthz`

Status: done
Blocked by: product-config 144, product-config 146, 151
Spec: ../spec.md（Implementation Decisions（Q7））；决定：`.scratch/product-config/decisions.md` Q8；`docs/adr/0012-settings-ui-and-platform-identity.md`；`.scratch/product-config/decisions.md`"建 settings 工单时主会话定的细节"第 1 条
Claimed by: claude (implement session, 2026-11-28)
Branch: worktree-153-server-mode

## Goal

照 spec Q7 和 `decisions.md` Q8：
- 部署模式：`[server].mode = "local" | "cloud"`，也可由环境变量 `DATA_AGENT_MODE` 给。
- 网页的 bearer 令牌 `DATA_AGENT_ADMIN_TOKEN`（权限 = 组织管理员；没有单独的 `DATA_AGENT_WEB_TOKEN`，定的细节第 1 条）：任何模式下，没令牌都拒绝监听非本机地址。
- cloud 下沙箱后端为 `local` 时拒绝启动。
- 联网：cloud 默认关，配置文件可打开；单次运行不能超过配置，超过就拒绝（409，`run` 退出 2）。
- cloud 下 `dbt_target` 锁定为 `scratch`；和命令行参数冲突时报错拒绝。
- 运行子进程的环境去掉 `DATA_AGENT_ADMIN_TOKEN`。
- 两种模式都有 `GET /healthz`，返回 `{"ready": true}`。

`local`（默认）其余行为不变。151 里标 `TICKET_153` 的测试全部转绿。网页登录（Sign in with Slack、用 `DATA_AGENT_ADMIN_TOKEN` 换签名会话 Cookie）是 settings 159 的，登录页和表单联网默认值是 settings 160 的（ADR-0012；cloud-deploy 156 已作废），不在本工单。

## Authority

- May edit：
  - `src/data_agent/cli.py`：`web` 的启动检查、令牌、运行子进程的环境；`run` 的锁定检查。
  - `src/data_agent/web/app.py`：bearer 鉴权、`/healthz`。
  - `src/data_agent/web/launcher.py`、`src/data_agent/web/conversations.py`：联网的上限与 409。
  - `src/data_agent/im/`：IM 的回合跟随服务器的联网设置。
  - 143/144 合入的配置模块：`[server].mode`、`DATA_AGENT_MODE`、cloud 的默认值。以 143 实际建的文件为准。
  - `tests/`（除 `tests/acceptance/`）。
- Must not edit：
  - `tests/acceptance/`。唯一例外：删掉 151 文件里的 `TICKET_153` 标记，以及因此没用了的 import 或定义（AGENTS.md 硬规矩）。断言、夹具、输入一字不改。
  - `web/src/`（前端归 settings 160）、`evals/`、`skills/`、`sandbox-image/`。
  - `src/data_agent/agent.py`：端点不在本工单（Q8 人定 5）；`config` 事件是 146 的。
  - `Dockerfile`、`deploy/`、`docs/`（文档归 155）。
  - 154 的 git 来源代码。
  - `Makefile`、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: none
- Spend cap: $0。工单 agent 不能 source 模型的 env 文件，不调模型；真实运行交给主会话（见 Evidence required）。

## Context

行号取自 main `e494e49`。140、143、144、146 会移动这些行，认领时按符号名在当前 main 上核对。

- **决定**：
  - spec `.scratch/cloud-deploy/spec.md`"Implementation Decisions（Q7）"。
  - `.scratch/product-config/decisions.md` Q7，以及 **Q8**（"人定的 5 个"第 4、5 条；"主会话定的实现细节"的 `[server]`、`[policy]`、云端三条）。两者不一致时以 Q8 为准。
  - **ADR-0012** 取代 Q7 的"网页：不登录"和 Q8"人定的 5 个"第 3 条（输令牌换 Cookie）：网页登录与会话 Cookie 是 settings 159 的；令牌只有一个 `DATA_AGENT_ADMIN_TOKEN`，既是 bearer 也是没接 Slack 时组织管理员的登录凭据（`.scratch/product-config/decisions.md`"建 settings 工单时主会话定的细节"第 1 条）。Q7、Q8 里写 `DATA_AGENT_WEB_TOKEN` 的地方都读作 `DATA_AGENT_ADMIN_TOKEN`。
  - ADR-0011 第 5 条；ADR-0010 Update 2026-11-27。
- **验收测试**：151 的 `tests/acceptance/test_cloud_startup.py`、`test_cloud_web_token.py`、`test_cloud_locks.py` 里标 `TICKET_153` 的那些。契约 1、2 见 151 的测试 docstring；人审结论写在 151 的 Comments 里。Cookie 与联网默认值的测试已按 ADR-0012 移到 settings 157（标 `TICKET_159`、`TICKET_160`），不是本工单的。
- **配置层**：
  - `[server]` 的 host、port、runs_dir 由 144 接到 `data-agent web`（Q8）；本工单只加 `mode`。
  - `[policy]` 和命令行参数冲突时报错拒绝（Q8）。cloud 的收紧尽量落成"cloud 下 `[policy]` 等节的默认值不同"，复用 143/144 的锁定机制，不另写一套。
  - `config` 事件由 146 写（Q8：第二条事件，在 `version` 之后），记的是生效配置。
- **现状**：
  - 监听地址常量是 `WEB_HOST`（`src/data_agent/cli.py:37-38`），在 `uvicorn.run` 处使用（`cli.py:608`），144 改成从 `[server].host` 读。启动错误都经 `parser.error` 退出 2（`serve_web`，`cli.py:534-600`）。
  - `create_app` 的签名被之前的验收测试钉住（`src/data_agent/web/app.py:73-79`），只能往后加带默认值的参数。
  - API 路由在 `app.py:107-198`。UI 兜底路由（`app.py:210-224`）会吃掉 `/healthz`，所以 `/healthz` 要注册在 `serve_ui`（`app.py:200`）之前。
  - UI 页面和 `/assets/*` 不要凭据：settings 159/160 的登录页要能打开（151 契约 2）。
  - 联网：请求体默认 `network=True`（`app.py:52`、`:61`）。launcher 拼 `--network`（`web/launcher.py:179`），对话拼 `--network`（`web/conversations.py:143`）。IM 的回合不传 `network`（`im/adapter.py:302`），落到 `conversations.py:97` 的默认 `True`。
  - 140 正在给 `data-agent web` 加 `--network/--no-network`：关时要求联网的请求得到 409，IM 跟随。cloud 的联网上限接在 140 的同一处，不另写；认领时看 140 合入的样子。
  - dbt：网页总传 `--dbt-target scratch`（`launcher.py:178`），`run` 的默认值 140 在改（`cli.py:344`）。
  - 沙箱：网页总用 docker（`launcher.py:50`）；`run` 的 `--sandbox` 默认 docker（`cli.py:343`）。
  - 运行子进程由 `serve_web` 的 `start_run` 起（`cli.py:573-589`）。带 `--im` 时它已经用 `im_config.run_env` 去掉 IM 令牌的变量（`im/config.py:127-132`）。`DATA_AGENT_ADMIN_TOKEN` 照这个做法去掉，不带 `--im` 时也去掉。
  - 端点：cloud 照旧认 `DATA_AGENT_BASE_URL`（`agent.py:1237-1246`，部署层）。单次运行现在本来就改不了端点，不改代码、不写测试（Q8 人定 5）。
  - IM 名单为空、缺 `${VAR}`：143 起在所有模式都拒绝（Q8），151 写成守门测试，本工单不用另做。
- **上游先例**：
  - ktx `ktx mcp`：默认绑 127.0.0.1，非本机地址要 bearer token（`docs/research/2026-11-27-config-layering-local-cloud.md:100`）。ktx 另有允许的 host/origin 列表，不在 spec 里，不做。
  - SignalPilot `SP_DEPLOYMENT_MODE=local|cloud`：cloud 要求鉴权（同一文件 `:13`、`:120`）。
- **令牌**：
  - 比较用常数时间（`hmac.compare_digest`）。
  - 令牌的值不进日志、错误信息、事件文件、运行子进程的参数和环境。
  - 鉴权要写成一个函数，settings 159 加 Cookie 会话时在同一处扩展。
- **157 复核补**：157 的 cloud+Slack 测试在回环地址上起 cloud 服务器、不设 `DATA_AGENT_ADMIN_TOKEN`（`test_settings_login.py:333-354` 钉住）；本工单的 cloud 启动检查在回环地址上不能要求管理令牌（151 契约第 2 条"监听非本机地址时"一致）。

## Acceptance

- [ ] `tests/acceptance/test_cloud_startup.py`、`test_cloud_web_token.py`、`test_cloud_locks.py` 里标 `TICKET_153` 的测试去掉标记后通过；守门测试仍通过
- [ ] `local` 模式不变：已有的 `tests/acceptance/test_web_api.py`、`test_chat_api.py`、`test_im_*.py`、`test_seam_a_run_cli.py` 不改就通过。143/141 已改过调用方式的，以合入的为准
- [ ] 令牌的常数时间比较、日志和异常文字不含令牌值，各有单元测试（`tests/` 下，不在 `tests/acceptance/`）
- [ ] 最终回复列出每条收紧的实际表现（报错文字、409 的 detail、`/healthz` 响应），供 155 写进 `docs/deploy.md`
- [ ] `make check` 通过
- [ ] local 模式下网页表单带 `network: true` 的运行照旧带 `--network`（单元测试；151 没钉表单这一侧，因为 144 之前表单返回 422）。
- [ ] cloud 下带错或不带令牌的 `POST /api/runs` 不起运行（单元测试，151 复核 N2 若没进 151 则在这里补）。

## Evidence required

贴到 Comments：
- `make check` 输出。
- `uv run pytest tests/acceptance/test_cloud_startup.py tests/acceptance/test_cloud_web_token.py tests/acceptance/test_cloud_locks.py -v`。

真实运行交给主会话（最终回复写出命令）：
1. 一份 cloud 配置。`data-agent web` 监听 `0.0.0.0`、不设令牌，贴拒绝启动的 stderr。
2. 设了令牌后：`curl` 不带令牌得到 401；带 bearer 的 `GET /api/runs` 得到 200；`GET /healthz` 得到 `{"ready": true}`。
3. 带 bearer 提交一题 `network: true`，得到 409；再提交一题 `network: false`，跑完。花费小，按小规模运行处理。

## Stop conditions

- 151 的某个验收测试看起来不对，或要改它才能转绿。
- product-config 146 没合入（Blocked by），或 143/144 的 `[policy]` 机制表达不了 cloud 的默认值，要改它们的契约。
- 联网上限和 140 合入的做法冲突。
- 要改 `web/src/` 或 `agent.py` 才能转绿。
- 第二轮审查修复后仍不过。
- 不停止、不重启本机的 Docker/colima 守护进程，不改它的配置。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 1
- Model spend: $0
- Outcome: —

## Comments

- 2026-11-27（主会话建票）：cloud-deploy 的部署模式开关。等 product-config 144、146 和本 spec 的验收测试 151 合入。改动在后端（`src/`），照常跑 `da-review` 和 `eng:code-review`。建票时发现的问题按 `decisions.md` Q8 定。
- 2026-11-27（主会话）：按 ADR-0012 调整：网页鉴权里的浏览器登录与会话 Cookie 改由 settings 159 提供，登录页和联网默认值由 settings 160 做（156 作废）；本工单的 bearer `DATA_AGENT_WEB_TOKEN`、启动检查、联网与锁定、`/healthz` 不变。改了 Goal 末句、Authority 的 `web/src/` 归属、Context 里三处 156 的引用、Acceptance 去掉 `TICKET_156`。
- 2026-11-27（主会话）：按 ADR-0012 调整：按"建 settings 工单时主会话定的细节"第 1 条，bearer 令牌改用 `DATA_AGENT_ADMIN_TOKEN`（权限 = 组织管理员），不再有 `DATA_AGENT_WEB_TOKEN`；运行子进程的环境去掉 `DATA_AGENT_ADMIN_TOKEN`。Context 里过时的 Q7"不登录"和 Q8 人定第 3 条改指 ADR-0012。
- 2026-11-28（主会话）：按 151 契约复核补：local 表单联网、401 时不起运行。
- 2026-11-28（主会话）：按 157 合并前契约复核补（回环地址上的 cloud 不要求管理令牌）。
- 2026-11-28（工单 agent，`/implement`）：

  **改动**（分支 `worktree-153-server-mode`：`e47ba08`、`7c80b3c`、`1212b6e`、`f0226c6`）
  - `config.py`：
    - 文件都没设 `[server].mode` 时，用 `DATA_AGENT_MODE` 给出模式。这个值会写进生效配置的 text，所以运行和它的 MCP server 拿到的配置文件里也带着 cloud。
    - cloud 下加两条锁，和 `[policy]` 的锁走同一套机制（`cloud_locks`）：
      - `policy.dbt_target` 锁成 `scratch`，除非文件自己设了这个键。
      - `sandbox.network` 锁成 false，除非文件设成 true。
    - 文件里的 `[policy]` 锁优先于这两条 cloud 锁。
  - `cli.py`：
    - 任何模式下，监听非本机地址都要求设了 `DATA_AGENT_ADMIN_TOKEN`（只含空白也算没设）。
    - cloud 下 `local` 沙箱后端被拒，`web`、`run`、`mcp-server --sandbox local` 都拒。
    - 运行子进程总是带 `env=`，里面去掉了 `DATA_AGENT_ADMIN_TOKEN`；带 `--im` 时 IM 令牌照旧去掉。
  - `web/app.py`：
    - 鉴权只有一个函数 `authorized()`，用 `hmac.compare_digest` 比较；令牌为空时谁都进不来。settings 159 加 Cookie 在这里扩展。
    - 用纯 ASGI 中间件 `RequireToken` 挡所有 `/api*` 请求：在路由、请求体和 id 被处理之前就返回 401。
    - `GET /healthz` 注册在 `serve_ui` 之前。
    - `create_app` 只在末尾加了一个带默认值的参数 `admin_token`。
  - `web/launcher.py`：409 的 detail 改了措辞，cloud 下也说得对，仍包含 `--no-network`。
  - IM 不用改：IM 回合本来就跟随服务器的联网开关。

  **每条收紧的实际表现**（真实输出，供 155 写进 `docs/deploy.md`）
  - 非本机地址、没设令牌，`data-agent web` 退出码 2：
    `data-agent web: error: [server].host 0.0.0.0: listening on an address other than the loopback one (127.0.0.1, ::1, localhost) needs DATA_AGENT_ADMIN_TOKEN set; every /api request then carries it as a bearer token`
  - cloud + `local` 后端：
    `data-agent web: error: b.toml: sandbox.backend = "local" is refused in cloud mode (server.mode from b.toml): cloud runs the sandbox backend in docker only`
  - 用 `DATA_AGENT_MODE=cloud` 再加 `run --sandbox local`：
    `data-agent run: error: cli: sandbox.backend = "local" is refused in cloud mode (server.mode from env:DATA_AGENT_MODE): cloud runs the sandbox backend in docker only`
  - cloud 下 `run --network`：
    `data-agent run: error: c.toml: server.mode = "cloud" holds sandbox.network at false: a single run cannot change it on the command line; set it in a config file`
  - cloud 下 `run --type dbt --dbt-target task`：
    `data-agent run: error: c.toml: server.mode = "cloud" holds policy.dbt_target at "scratch": a single run cannot change it on the command line; set it in a config file`
  - `DATA_AGENT_MODE` 取值不对：`environment: DATA_AGENT_MODE: must be one of local, cloud`
  - 401 响应：`{"detail":"this server needs Authorization: Bearer <DATA_AGENT_ADMIN_TOKEN> on every /api request"}`，响应头 `WWW-Authenticate: Bearer`。
  - 409 的 detail：`this server's runs have no network (no WebSearch or WebFetch, no network in the sandbox): it was started with --no-network or its config turns the network off ([sandbox].network; off in cloud mode unless a config file sets it true); send the request without it`
  - `GET /healthz` 两种模式都返回 `200 {"ready":true}`。

  **需要主会话确认的理解**
  1. cloud 下 `data-agent web --network` 也会被拒，联网只能靠配置文件打开（照 Q7"可在配置里打开"）。
  2. 配置文件写 `[policy].dbt_target = "task"` 会解开 cloud 锁。依据是 Q7"`[policy].dbt_target = "scratch"` 为默认锁定"。
  3. `mcp-server --sandbox local` 在 cloud 下被拒。Authority 只点名了 web 和 run，这条超出了点名范围，是 da-review 提的。
  4. 两个旧单元测试改了断言，原来钉的是"运行不带 `env=`"：
     - `tests/test_im_service.py::test_without_im_runs_get_the_servers_environment`
     - `tests/test_web_trace.py::test_the_web_backend_starts_runs_in_its_own_environment`

     改成：环境等于服务器的环境去掉管理令牌。Langfuse 变量照样传给运行，原意不变。另外 `test_config_limits.py` 里 web_host 那条测试只改了名字。
  5. `/openapi.json`、`/docs`、`/redoc` 不在 `/api` 下，不要凭据，返回 200。里面只有路由的形状，不含令牌（有测试）。留给 155 写进文档、159 决定要不要关掉。

  **下游影响**
  - 159 必须扩展 `authorized()`。在那之前，所有受令牌保护的服务器，浏览器都用不了，只能用 bearer 的 curl。
  - 在回环地址上跑 cloud、不设令牌时，所有 `/api` 都是 401，直到 159 合入（和 157 的 `test_an_empty_or_unset_admin_token_lets_no_one_in` 一致）。

  **测试**
  - 新增 `tests/test_server_mode.py`，49 条：
    - 常数时间比较（拦截 `compare_digest` 调用来验证）；
    - 各种错误凭据；空令牌；非 ASCII 的请求头返回 401 而不是 500；
    - 401 先于读请求体；带错令牌的 `POST /api/runs` 不起运行；
    - local 下表单带 `network: true` 时运行带 `--network`；
    - 设了 `DATA_AGENT_MODE=local` 时 local 配置的 text 和 sha256 不变；
    - 被拒的启动 stderr 里没有令牌；
    - 链路测试：cloud 服务器交给运行的配置和参数（关/开联网、query/dbt/对话回合、模式只来自环境变量），经真实的 `data-agent run` 解析能走到会话，它的 MCP server 配置仍是 cloud。
  - 157 分支的 settings 验收文件临时拷进 `tests/acceptance/` 跑了一次：9 passed, 87 xfailed，没有 XPASS。跑完已删，工作区干净。

  **证据**
  - `make check`：
    - ruff：`All checks passed!`
    - 格式：`553 files already formatted`
    - basedpyright：`0 errors, 0 warnings, 0 notes`
    - pytest：`3896 passed, 3 skipped, 81 deselected, 14 xfailed`
    - web：`Test Files 32 passed (32) / Tests 465 passed (465)`，`exit 0`

    完整输出在 `runs/153/make-check-final.txt`。之后只加了测试提交 `f0226c6`，跑过 ruff、basedpyright 和 `tests/test_server_mode.py`（49 passed）。
  - `uv run pytest tests/acceptance/test_cloud_startup.py tests/acceptance/test_cloud_web_token.py tests/acceptance/test_cloud_locks.py -v`：`36 passed`，输出在 `runs/153/acceptance-v.txt`。

  **审查**（1 轮）
  - `da-review main`：1 条 P2，cloud 下 `mcp-server --sandbox local` 能绕过检查。已修（`7c80b3c`，带回归测试）。
  - `eng:code-review main`：
    - Spec 轴：没有缺漏，也没有错误实现。上面"需要主会话确认的理解"第 2、3 条就是它提的。
    - Standards 轴：没有硬违规。7 条判断类问题：
      1. 重复的 cloud 判断：已修，合成 `is_cloud`（`1212b6e`）。
      2. `MODE_KEY` 一个常量两个用处：不修。改名不会更清楚，注释已说明。
      3. `Lock` 用元组：不修。沿用 144 已有的锁元组形状，改了要动 144 的契约。
      4. `web_host` 的默认参数：不修。`test_config_limits.py` 的已有调用要靠它。
      5. `run_env` 包了一层：不修。它把两个重复的 `Popen` 分支合成了一个。
      6. 测试用了 SDK 的私有 transport：不修。照 `tests/acceptance/cloud_support.py` 和 `test_chat_eval_unchanged.py` 已有的接缝。
      7. docstring 提到 159：不修。工单要求"鉴权写成一个函数，159 在同一处扩展"。

  **真实运行交给主会话**（`DATA_AGENT_ADMIN_TOKEN` 请换成自己生成的值）
  1. 准备 `cloud.toml`，写入 `[server] mode = "cloud"`、`host = "0.0.0.0"`，再加一个数据源。然后运行：
     `env -u DATA_AGENT_ADMIN_TOKEN data-agent web --runs-dir runs --config cloud.toml`
     贴出 stderr。
  2. 设好令牌后启动 `data-agent web --runs-dir runs --config cloud.toml --port 8899`，然后：
     - `curl -i http://<host>:8899/api/runs` → 401
     - `curl -i -H "Authorization: Bearer $DATA_AGENT_ADMIN_TOKEN" http://<host>:8899/api/runs` → 200
     - `curl http://<host>:8899/healthz` → `{"ready":true}`
  3. 先带 bearer 提交 `network: true` → 409；再提交 `network: false`：
     `curl -H "Authorization: Bearer $DATA_AGENT_ADMIN_TOKEN" -H 'Content-Type: application/json' -d '{"task":"How many orders?","task_type":"query","data_source":"<name>","network":false}' http://<host>:8899/api/runs`
     等它跑完。需要 Docker 和模型的 env，放服务器上跑。
- 2026-11-28（主会话）：交回"需要主会话确认的理解"1–5 由主会话定（`decisions.md`"主会话定"第 11 条）：都照做；`/openapi.json`、`/docs`、`/redoc` 开不开留给 159。
- 2026-11-28（主会话）：合并前真实运行（服务器 `f0226c6`，约 $0.014）：(1) cloud + `0.0.0.0` 不设令牌：退出 2，stderr 点名 `DATA_AGENT_ADMIN_TOKEN`。(2) 设了令牌：`/api/runs` 不带令牌 401 + `WWW-Authenticate: Bearer`，错令牌 401，带令牌 200；`/healthz` 200 `{"ready":true}`；`/api/options` 摘要 `name: cloud`、`network: false`。(3) `network: true` 409（detail 如上）；`network: false` 成功、答案 37，`version.config = cloud`，`config` 事件 `mode = "cloud"`、`policy.dbt_target = "scratch"`、`sandbox.network = false`、`backend = "docker"`；运行子进程 argv 带 `--sandbox docker`，另一题起的沙箱容器 `NetworkMode=none`；运行子进程、claude CLI、容器环境里 `DATA_AGENT_ADMIN_TOKEN` 计数都是 0（对照：服务器进程 1）；令牌值在日志和运行目录里 0 处。
- 2026-11-28（主会话）：CI 绿、Codex 无意见（`f0226c6`）；真实运行见上一条。PR #160 squash 合并（`c18cc09aeca774e4fda76ac0870d1fbf3651c610`）。Status done。
