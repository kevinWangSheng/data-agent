# 179 — Memory 网页后端接口：生效记忆的查看（按授权连接）、审批（组织管理员）、单次运行的提议状态

Status: ready-for-agent
Blocked by: 176、177
Spec: ../spec.md（"作用域与权限"M21、M22；"写入"M9、M11–M14；Testing Decisions"网页接口"）；ADR-0013 决定 2
Claimed by: —
Branch: —

## Goal

`src/data_agent/web/app.py` 加 Memory 的接口（路径和形状见 174 契约 11），存储调 176，权限用现有的 `Access` 和 `Viewing`：
- **查看生效记忆**：普通用户只看到自己有权使用的连接的生效文本（C7：`chat.sources` 给这个人开放的连接，和 `/api/options` 同一规则）。组织管理员看全部。
- **审批**：待批建议列表（带证据视图和"曾被拒绝 / 删除"标记），以及批准、拒绝、删除、编辑，只有组织管理员能做（`Access.is_org_admin`；本地模式是本人）。冲突返回 409。审计显示运行发起人和被引用消息的发送人，本地或令牌模式显示"本地 / 令牌"（M14）。
- **单次运行的提议状态**（M9）：运行结束后网页查到这次运行每条候选的状态（已保存待批 / 重复 / 拒收及原因 / 未保存）。权限沿用 `check_run`，不额外过滤（M22、M29）。

174 里标 `TICKET_179` 的测试全部转绿。

## Authority

- May edit：
  - `src/data_agent/web/app.py`：只加新路由，注册在 UI 兜底路由之前。要改 `create_app`（`:647-660`）的签名就先停下。
  - `tests/acceptance/`：唯一例外，删 174 文件里的 `TICKET_179` 标记，以及因此没用了的 import 或定义。
  - `tests/`（除 `tests/acceptance/`）：接口的单元测试。
- Must not edit：
  - `tests/acceptance/` 里除本工单标记以外的一切（174 的 `test_memory_*.py`、`memory_support.py` 和所有已有验收文件）；`tests/fixtures/`；
  - `src/data_agent/settings/`（176；要改它的接口就停下）、`launcher.py`、`conversations.py`（177、178）、`web/`（180）、`evals/`；
  - `Makefile`、`pyproject.toml`（不加依赖，要加就停下）、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: none
- Spend cap: $0

## Context

行号取自 main `6cf623d`。

- **决定**：decisions.md M21、M22、M9、M11–M14、M29。
- **验收测试**：174 的 `test_memory_api.py`；契约 11。
- **现有接口和权限**：
  - 设置 API 的写法：`app.py:588-627`。
  - `/api/options` 按作用域列开放的数据源：`app.py:789-812`，用 `where_of`、`Launcher.open_sources`（`launcher.py:213-217`）。
  - 运行的查看权限：`Viewing`（`runs.py:57-67`）、`check_run`（`app.py:833`）。
  - 身份与组织管理员：`Identity`、`ADMIN`、`Access.is_org_admin`（`access.py:52-70`、`:102-105`）。
  - `GET /api/me` 的返回被 157 钉成恰好三个字段（160 工单 Context），不要往里加字段。
- **审查**：本工单只改后端，照常跑 `da-review` 和 `eng:code-review`。
- 只用 uv。

## Acceptance

- [ ] 174 里标 `TICKET_179` 的测试去掉标记后通过；`git diff main -- tests/acceptance tests/fixtures` 只有这些删除行
- [ ] 单元测试：普通用户的每个审批接口都 403，库不变；查看接口不返回待批建议、证据、别的连接的条目
- [ ] 单元测试：冲突（已不是待批、被替换条目失效、超容量）返回 409 和原因
- [ ] 单元测试：单次运行的提议状态，没权限看这次运行的人得 403
- [ ] `make check` 通过

## Evidence required

贴到 Comments：
- `make check` 输出。
- `uv run pytest tests/acceptance/test_memory_api.py -v`。
- `git diff main -- tests/acceptance | grep '^[-+]' | grep -v '^[-+][-+]'`。
- 不调模型的真实运行（$0）：本机 `data-agent web`，库里写入一条待批建议，用 `curl` 走一遍：列出、批准、查看，以及冲突（重复批准）。贴出请求和响应。

## Stop conditions

- 174 的某个验收测试看起来不对，或者要改它才能转绿。
- 要改 176 的存储接口，或要改运行记录的权限（M22 明确不改）。
- 人推翻了 C7。
- 要改 `create_app` 的签名。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 0
- Review rounds: 0
- Model spend: $0 (data-agent model calls only, read from run event files; Claude Code / Codex subscription usage is not recorded)
- Outcome: — (accepted | returned)
- Human review minutes: — (filled by the human at merge, optional)

## Comments
