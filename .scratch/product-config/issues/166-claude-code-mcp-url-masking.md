# 166 — Claude Code MCP 服务器的连接串按组成部分打码（147 之后）

Status: done
Blocked by: 147
Spec: ../spec.md
Claimed by: claude-code (opus-5-5) 2026-11-28
Branch: worktree-166-claude-code-mcp-url-masking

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

- Attempts: 1
- Review rounds: 1 fix round (da-review ×2, eng:code-review ×1)
- Model spend: $0 (no paid model runs; reviews only)
- Outcome: in-review
- Human review minutes: 0

## Comments

- 2026-11-28（主会话建票）：147 退回两轮后 Codex 在 PR #157（`eba6f5e`）上的新 P2。
- 2026-11-28 (ticket agent, branch worktree-166-claude-code-mcp-url-masking, commits 74efd49, 99360f7):
  - Change: ClaudeCodeServer.secrets expands the server's env/headers values the way the CLI does, then adds each URL's password and dotted host (new url_secrets helper, also used by ExternalServers.secrets). ExternalServers.names also takes single-label hosts from claude_code_secrets.
  - Failing before the fix: test_a_claude_code_url_value_has_its_password_and_host_masked_in_events. On the code before the fix, [referenced] and [literal] both failed: AssertionError 'pw-Qz71' not in events. After the first commit the new [template] case still failed (1 failed, 2 passed); it passes after the second commit.
  - make check (output saved to runs/make-check-166-r2.txt): ruff "All checks passed!"; basedpyright "0 errors, 0 warnings, 0 notes"; pytest "3989 passed, 3 skipped, 81 deselected, 93 xfailed"; web "Tests 465 passed (465)"; exit 0.
  - Real run: `uv run python runs/166-real/run.py runs/166-real/home` writes a fake ~/.claude.json with a server whose env holds a referenced URL (${DB_URL}), a literal URL with host mongo-1, and a template mysql://u:${PW}@tpl.example/x, then emits one event. Output: "stderr_tail": "auth failed for [REDACTED] / [REDACTED] at [REDACTED] and [REDACTED]; [REDACTED] at [REDACTED]" (all six passwords/hosts masked).
  - Review: da-review main, round 1: no findings. eng:code-review: Standards flagged duplicated URL-splitting (fixed with url_secrets) and other judgement-call smells (bare tuple, names() re-parsing claude_code_secrets; kept to stay in scope). Spec flagged a templated env URL whose host leaks (fixed, [template] case added). da-review main after the fix: "No actionable regressions".
  - Not fixed, with reasons: (1) The "ticket 166" mention in the docstring stays; the repo cites tickets that way throughout. (2) ExternalServers.names() was edited, which is outside the "about :139" line range; it is needed for "主机名单独出现时也打码" on single-label hosts. (3) Known limitation: for [mcp].file servers, a literal host written around a ${VAR} is still not masked, because that path's rule says literal values are not secrets. This ticket did not change that; a follow-up ticket can decide it if wanted.
- 2026-11-28（主会话）：`ExternalServers.names()` 的改动（超出 `:139` 附近）接受；`[mcp].file` 里写在 `${VAR}` 周围的字面主机不打码记为已知限制（那条路径的规矩是字面值不算密钥）。
- 2026-11-28（主会话）：CI 绿、Codex 无意见（`99360f7`）。PR #164 squash 合并（`ce90a6bcedaa607879b366b4c4db8b87cfa4ebcd`）。Status done。
