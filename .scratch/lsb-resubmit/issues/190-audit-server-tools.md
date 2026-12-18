# 190 — 轨迹审计：模型服务端工具（搜索、抓取）算命中

Status: ready-for-human
Blocked by: —
Spec: ../spec.md
Claimed by: claude (worktree 190-audit-server-tools)
Branch: worktree-190-audit-server-tools（无提交）

## Goal

`audit-trajectories`（以及调用它的 `lsb-submission` 导出）把"模型 API 服务端执行的工具"也算成外部请求：轨迹或事件文件里出现服务端工具调用（如 Anthropic 格式的 `server_tool_use`、`web_search_tool_result`、`web_fetch_tool_result`，或 usage 里 `server_tool_use.web_search_requests` / `web_fetch_requests` 大于 0），就记为 tool call 命中，退出 1，导出拒绝。

## Authority

- May edit：`evals/audit.py`、`tests/test_audit.py`（或新测试文件）；必要时 `docs/setup.md` 里审计那一小节的一句说明。
- Must not edit：`src/`、`evals/lsb_submission.py` 之外的导出逻辑（导出已调用审计，不用改）、`evals/ablate.py`、`evals/livesqlbench.py`、`tests/acceptance/`、其他工单的文件。
- Server access：`da-remote exec` 只读（看事件文件里这类字段长什么样；只看 dev 题或 `runs/lsb-189-trial`，不看 holdout 逐题）。
- Spend cap：$0。

## Context

1. 来由（主会话 2026-12-18）：DeepSeek 定价页写明 API 有"调用模型时触发的服务端搜索与抓取"（https://api-docs.deepseek.com/quick_start/pricing）。这类请求从模型主机发出，走的是白名单里的模型 API，egress sidecar 拦不到；而 187 的审计只看 `tool_start` 输入和 `tool_end` 内容（`evals/audit.py:150-198`）。现在评测运行禁用 WebSearch/WebFetch（`src/data_agent/agent.py:175-179`、`:2872`），`runs/lsb-189-trial` 的 29 个文件里 `server_tool_use` 出现 0 次，所以这是审计的缺口，不是隔离的缺口。重提交邮件要写"导出前扫描轨迹，外部请求为 0"（decisions 第 2 项），审计得覆盖这条路。
2. 先核实信号落在哪：我们的事件文件（`src/data_agent` 的事件流）和 ATIF 轨迹（`evals/atif.py`、`evals/harbor_agent.py`）是否保留 assistant 消息里的服务端工具块和 result 的 usage。保留哪个就扫哪个；两个都扫得到更好。
3. 规则照 187 的写法：固定常量加测试，不由模型判断；输出仍只给计数、不出题号；新规则名加进 `CALL_RULES` 的汇总。

## Acceptance

- [ ] 单元测试：含 `server_tool_use` 块的 ATIF 轨迹、含该块的事件文件、usage 里 `web_search_requests` 为 1 的事件文件都命中（退出 1）；这些计数为 0 或字段缺失时不命中；`lsb-submission` 遇到这种 trial 拒绝导出、不留输出。
- [ ] 对 `runs/lsb-189-trial/jobs/no-verifiers`（服务器，只读）跑一次审计，贴汇总：应仍为 0 命中。
- [ ] `make check` 通过。

## Evidence required

测试输出；服务器上那次审计的命令和输出。

## Stop conditions

- 事件文件和轨迹里都不保留这类信号，要改 `src/` 才能记录：停下交回，写明缺什么、建议改哪里。
- 审查修复两轮还不过：停下交回。

## Failure handling

Status `ready-for-human`；Comment 写明试了什么、哪里失败、分支名。

## Ledger

- Attempts: 0
- Review rounds: 0
- Model spend: $0
- Outcome: —
- Human review minutes: —

## Comments

### 2026-12-18 主会话：工单 agent 停在 stop condition（抄自其最终回复）

- 事件文件和 ATIF 轨迹都不记录服务端工具块和 usage 里的 server_tool_use：`result` 事件只有 token 与成本字段；`evals/harbor_agent.py:546-610` 只从事件文件生成轨迹。所以 Context 1 里"189 中出现 0 次"不能当作没用过的证据。
- 要补记录需改 `src/data_agent/agent.py`（`record_message` 加 ServerToolUse/ServerToolResult 分支、`result_fields` 写 usage）和 `evals/atif.py`，超出本工单 Authority。
- 另一缺口：以工具名 WebSearch/WebFetch、只带 query 的调用，现有规则都不命中（`scan`、`scan_events` 都返回 False）。评测已禁用这两个工具，属于审计缺口。
- 主会话补证（同日）：本地监听器截获评测方式运行（无 --network）发给模型端点的请求，tools 里没有任何服务端工具（没有带 `type` 的条目，全文无 web_search/web_fetch）；加 --network 时只多出客户端的 WebFetch、WebSearch。模型没有声明的服务端工具就调用不了（API 语义，DeepSeek 兼容端点照此行为是推断，未实测）。产物在会话 scratchpad `websrv/`。
