# 188 — 扫描已提交的成绩

Status: in-progress
Blocked by: 187
Spec: ../spec.md
Claimed by: orchestrator subagent (opus)
Branch: — (main checkout, no code changes)

## Goal

用 187 的审计 CLI 扫一遍下面三份成绩的轨迹，只出汇总计数，然后按 `../decisions.md` 第 3 项的规则给出每份成绩是"干净"还是"有外部检索"：
- DEB 已提交的 309 个 trial（PR #20）；
- DAB 已上榜的 270 条轨迹；
- LSB Base-Lite 的 E0–E4 消融运行。

## Authority

- 由主会话派子 agent 执行。不改代码，不改文档（结论由主会话写进工单和 report）。
- Server access：`da-remote` 只读命令和 `da-remote exec`（在服务器上用当前 main 跑审计 CLI）。
- Spend cap：$0。

## Context

- 运行目录先在服务器 `runs/` 下找（`lsb-e0`…`lsb-e4`、DEB 的提交运行、DAB 的提交运行；名字以服务器上的为准，找不到的列出来）。DAB 的轨迹也在 GitHub release `dab-submission-2026-11-13` 里（README 有链接）。
- DEB 和 DAB 的评测集里含 holdout：只看汇总，不用 `--show`。

## Acceptance

- [ ] 每份成绩一行：扫描的 trial 数、tool call 命中数、observation 命中数，以及结论（干净 / 有外部检索 / 找不到运行目录）。

## Stop conditions

找不到运行目录，或者审计 CLI 在某类目录上跑不起来：如实报告，不要换成别的扫描方法硬凑结论。

## Failure handling

Status `ready-for-human`，写明哪份没扫成、为什么。

## Ledger

- Attempts: 0
- Review rounds: 0
- Model spend: $0 (data-agent model calls only, read from run event files; Claude Code / Codex subscription usage is not recorded)
- Outcome: —
- Human review minutes: —

## Comments
