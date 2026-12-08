# 180 — 设置页的 Memory 部分（前端）：生效记忆、审批队列、运行结束后的提议状态

Status: ready-for-agent
Blocked by: 179
Spec: ../spec.md（"作用域与权限"M22；"写入"M9、M11–M14）；ADR-0013 决定 2
Claimed by: —
Branch: —

## Goal

网页前端做三件事：
- **设置页的 Memory 一节**：
  - 按连接列出生效记忆。普通用户只看到接口返回的内容。
  - 组织管理员另有审批队列：每条建议显示连接、kind、文本、证据视图、"曾被拒绝 / 删除"标记、运行发起人和被引用消息的发送人（"本地 / 令牌"照接口显示）。
  - 组织管理员能批准、拒绝、删除、编辑。编辑是新建替换（M12），待批建议不能修改。
  - 409 冲突的原因显示给使用者。
- **运行结束后的提议状态**：对话页的这一轮结束后，查 179 的接口，显示"提议已保存 / 未保存"（M9）。

前端工单：照 AGENTS.md，第 5 步不跑 `da-review`，只跑 `eng:code-review`；第 7 步由主会话派上下文干净的 Opus 5.5 子 agent 审 PR 的 diff。

## Authority

- May edit：`web/src/`：
  - 设置页目录（`web/src/settings-page/`）里新的 Memory 组件；
  - 对话页（`web/src/chat-page/`）显示提议状态；
  - `data/source.ts` 的接口调用；
  - 以及这些文件旁边的 vitest 测试（不是 `acceptance/` 目录）。
- Must not edit：
  - `src/`、`tests/`、`web/src/*/acceptance/`、`web/e2e/`；
  - `web/package.json`、`web/pnpm-lock.yaml`（不加依赖）；
  - `evals/`、`docs/`；
  - `Makefile`、`pyproject.toml`（不加依赖，要加就停下）、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: none
- Spend cap: $0。不调模型。

## Context

- **决定**：decisions.md M9、M12–M14、M22、M29。
- **接口**：179 实现的路径和形状（174 契约 11、179 的测试）。
- **现有前端**：设置页 `web/src/settings-page/`（160），API 调用都经 `web/src/data/source.ts` 的 `send`，失败时取 FastAPI 的 `detail`（160 工单 Context）。在线回放（`web/src/site/`）没有后端，Memory 只在 live 下出现。
- **联调**：真实联调（提议状态有真数据）要等 178 合入；在那之前，截图和手动检查用预置数据（库里直接写入的建议和记忆）。
- 只用 pnpm。

## Acceptance

- [ ] vitest 覆盖：
  - 普通用户看不到审批队列和操作按钮；
  - 管理员批准、拒绝、删除、编辑各调对应接口；
  - 409 的 `detail` 显示给使用者；
  - "曾被拒绝 / 删除"标记；
  - 对话页显示"提议已保存 / 未保存"。
- [ ] 已有的 vitest、`web/src/*/acceptance/`、`web/e2e/` 不改就通过
- [ ] `make check` 通过（含 `pnpm --dir web typecheck`、`pnpm --dir web test`）

## Evidence required

贴到 Comments：
- `pnpm --dir web test` 里本工单测试文件的输出、`make check` 输出。
- 截图（Playwright，本机 local 服务器，库里预置数据，不调模型）：普通用户视图、管理员的审批队列、冲突提示、对话页的提议状态。

## Stop conditions

- 179 的接口缺字段，要改后端才能做。
- 要加前端依赖。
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

### 2026-12-08 主会话：179 实际接口（抄自 179 最终回复，供实现时对照）

**Notes for ticket 180**
- `local` in `started_by`, `senders`, `created_by` or `decided_by` should display as "本地 / 令牌".
- Ordinary people's memory rows are `id/source/kind/text` only.
- `/api/memory/proposals` returns pending proposals only.
- `DELETE` returns 204.
- Run route: an `unsaved` row has `id: null` (proposal fields from the candidate). A run that hasn't been ingested yet also shows its candidates as `unsaved`.
- 404 is an unknown id; 422 is a bad text.
