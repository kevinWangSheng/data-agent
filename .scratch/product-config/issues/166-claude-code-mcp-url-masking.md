# 166 — Claude Code MCP 服务器的连接串按组成部分打码（147 之后）

Status: ready-for-agent
Blocked by: 147
Spec: ../spec.md
Claimed by: —
Branch: —

## Goal

挂进运行的 Claude Code MCP 服务器，它们引用的环境变量或写死的 `env` 值里有连接串时，运行的事件文件里不出现连接串的密码或主机名（单独出现时也打码），和 `[mcp].file` 的服务器（`ExternalServers.secrets()`）同一套。来源：147 退回两轮后 PR #157 上 Codex 的 P2（AGENTS.md 第 7 步：之后的新意见转给后续工单）。

## Authority

- May edit：`src/data_agent/external_mcp.py`（`ClaudeCodeConfig` 收集打码值的那部分，约 `:139`）、`tests/`（除 `tests/acceptance/`）。
- Must not edit：`tests/acceptance/`、`skills/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none。
- Spend cap：$0。

## Context

- 现象（Codex P2，`external_mcp.py:139`）：Claude Code 服务器引用含连接 URL 的环境变量时，只收集整串，不收集其中的密码和主机名；服务器报连接或鉴权错误时单独带出这些部分，`record_message()` 或 SDK 报错的 `stderr_tail` 会把它们原样写进可公开的事件文件。`ExternalServers.secrets()` 已经为这种情况拆出 URL 组成部分，新的 Claude Code 路径绕过了它。
- 改法：对收集到的 Claude Code 值（含写死的 `env` 值）套用同样的 URL 组成部分提取。

## Acceptance

- [ ] 单元测试：Claude Code 服务器的 `env` 引用（和写死）一个带用户名密码主机的连接串，事件里单独出现的密码和主机名都被打码；修复前会失败。
- [ ] `make check` 通过。

## Evidence required

- 修复前失败的测试输出；`make check` 结果。

## Stop conditions

- 要改验收测试才能过：停下交回。

## Failure handling

照 AGENTS.md 工作流程。

## Ledger

- Attempts:
- Review rounds:
- Model spend:
- Outcome:
- Human review minutes:

## Comments

- 2026-11-28（主会话建票）：147 退回两轮后 Codex 在 PR #157（`eba6f5e`）上的新 P2。
