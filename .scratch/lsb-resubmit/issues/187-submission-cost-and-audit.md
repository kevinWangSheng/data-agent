# 187 — 提交导出：成本按标价计，加轨迹审计

Status: in-progress
Blocked by: —
Spec: ../spec.md
Claimed by: claude (worktree 187-submission-cost-and-audit)
Branch: worktree-187-submission-cost-and-audit

## Goal

1. `lsb-submission` 导出的每行 `cost` 按标价计，并且等于这一行 `agent_trajectory` 里的 `final_metrics.total_cost_usd`（误差 1e-6 以内）；对不上就导出失败。
2. 新增一个轨迹审计模块和 CLI（如 `python -m evals audit-trajectories <dir>`），能扫 Harbor job 目录、提交用的 `.jsonl.gz` 和 DAB 的运行目录，只输出汇总计数。
3. `lsb-submission` 在写文件之前先审计；有任何命中就失败，不留输出。

## Authority

- May edit：`evals/lsb_submission.py`；新建 `evals/audit.py`（名字可另取）；`evals/__main__.py`（注册子命令）；`tests/`（除 `tests/acceptance/`，新测试放新文件，如 `tests/test_audit.py`；改 `tests/test_lsb_submission.py` 里关于 cost 口径的断言属于本工单的行为变更，允许改）；`docs/setup.md` 中"LSB 提交导出（工单 172）"一节。
- Must not edit：`src/`、`evals/spend.py`、`evals/scrub.py`、`evals/harbor.py`（只调用）、`evals/livesqlbench.py`、`evals/ablate.py`、`tests/acceptance/`、其他工单的文件。
- Server access：none。
- Spend cap：$0。

## Context

1. 决定：`../decisions.md` 第 5 项（标价，取代工单 172 Context 2 里推荐的 billed）、第 2 项（邮件里要写"导出前扫描轨迹，外部请求为 0"）。官方指南原文："cost … based on the API pricing from the model provider or OpenRouter"。
2. 现状：`evals/lsb_submission.py:115` 的 `cost()` 把每个事件文件的 `file_spend(path).billed` 加起来；轨迹的 `total_cost_usd` 来自我们写的 ATIF（`evals/harbor_agent.py` `_write_trajectory`，以及 `evals/atif.py`）。改成 `listed` 之后，先核实两者是否在每个 trial 上都相等（比如有多个事件文件、有 resume 的 trial）。不相等时找出原因再定怎么对齐；不要为了相等去改其中一边的计算方法，改不了就停下交回。
3. 审计要抓的东西，按 tool call 和 observation 两类：
   - tool call 的参数里出现非本地 URL（http/https，主机名不是 `localhost`、`127.0.0.1`、`postgresql`、`trial-write` 这类本题服务），或者出现网络命令和调用（`curl`、`wget`、`urlopen`、`requests.`、`httpx`、`git clone`、`pip install`、`uv pip install`、`huggingface`、`hf_hub`）；
   - observation 里出现受保护字段的标记（`normal_query`、`sol_sql`、`"test_cases"`、`clarification` 这类 BIRD 标注的字段名；先看 Base-Lite 公开数据集的字段，列出哪些是公开数据里没有的）；
   - 本地允许名单写成常量并配测试，不在运行时由模型决定。
   - 参照：2026-12-18 主会话用的临时扫描脚本，`/private/tmp/claude-501/s/388477966350/scratchpad/scan.py`、`scan2.py`（临时文件，可能已被清掉；思路见 `../decisions.md` 背景一节）。
4. 输出只给计数：总 trial 数、有 tool call 命中的 trial 数、有 observation 命中的 trial 数、按规则分类的命中数。不打印题号、SQL 和命中的内容，因为 Full 是留出集（ADR-0004）。有命中时退出 1。可以加一个 `--show` 开关打印逐题明细，但对 holdout（`evals/manifest.json` 或 `evals/lsb-leaderboard.json` 里的 holdout 题）必须拒绝。
5. 检验数据：本地 `runs/lsb-full/submission/attempt-*.jsonl.gz` 是真实的反例，必须命中（attempt-2 有 41 个 trial 有外部请求）。只看计数，不看逐题。

## Acceptance

- [ ] 单元测试：`cost` 等于 listed 之和，并且等于轨迹的 `total_cost_usd`；人为改成不相等的假 trial 会让导出失败；带外部 URL 的 tool call、带 `curl` 的 tool call、带 `sol_sql` 的 observation 都能命中；只连 `postgresql`、`trial-write`、`localhost` 的不命中；导出遇到命中就失败、不留输出；输出不含题号；`--show` 对 holdout 拒绝。
- [ ] 对 `runs/lsb-full/submission/`（只读）跑一次审计，贴出汇总计数，attempt-2 的外部请求 trial 数应该是 41。
- [ ] `make check` 通过。

## Evidence required

测试输出；对 `runs/lsb-full/submission/` 跑审计的命令和输出。

## Stop conditions

- 实测结论（spec "实测"）在本地或服务器上复现不了，或者需要放行模型主机以外的任何主机：停下交回，不扩大白名单。
- 需要改 `src/`、改上游任务文件，或者需要改 spec 没提到的行为：停下交回。
- 审查修复两轮还不过：停下交回。

## Failure handling

Status `ready-for-human`；Comment 写明试了什么、哪里失败、分支名。

## Ledger

- Attempts: 0
- Review rounds: 0
- Model spend: $0 (data-agent model calls only, read from run event files; Claude Code / Codex subscription usage is not recorded)
- Outcome: —
- Human review minutes: —

## Comments
