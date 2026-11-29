# 172 — LSB 冲榜：从 Harbor job 导出官方提交 JSONL（spec F）

Status: ready-for-agent
Blocked by: 168
本工单内定（spec "主会话已定" 8）：`cost` 的口径、轨迹格式、"第 i 次"怎么分，照下面 Context 的推荐做，写进 Comments 和 `docs/setup.md`。
Spec: ../spec.md
Claimed by: —
Branch: —

## Goal

一条命令从 Full 的 Harbor job 目录生成官方提交用的 JSONL：每题一行，`instance_id`、`pred_sqls`、`agent_trajectory`、`cost`（美元）。job 里每题有 3 个 trial，命令能按"第 1、2、3 次"分别导出，也能算出 3 次各自的汇总分，主会话据此交最好的一次（decisions.md 第 5 项第 2 条）。导出的文件先过 `evals/scrub.py`，查不干净就失败。命令只打印计数和汇总分，不打印逐题内容（Full 是测试集）。

## Authority

- May edit：新建 `evals/lsb_submission.py`（名字可另取）并在 `evals/__main__.py` 注册子命令；`tests/`（除 `tests/acceptance/`）；`docs/setup.md`（导出命令和提交步骤，不写邮箱以外的对外信息）。
- Must not edit：`src/`、`evals/scrub.py`、`evals/spend.py`、`evals/harbor.py`（只调用；要改就停下）、其他 `evals/` 文件、`tests/acceptance/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none。Full 的导出由主会话在服务器上跑。
- Spend cap：$0。

## Context

1. **官方格式**（decisions.md 第 5 项，人 2026-11-29 读的 Submission Guidelines 原文）：JSONL，每题 `instance_id`、`pred_sqls`、`agent_trajectory`、`cost`（美元），每题一份答案。字段的类型、轨迹的格式 `未确认`（只有字段名），本工单按下面的推荐定。
2. **字段从哪来**：
   - `instance_id`：Harbor 的 `task_name` 去掉前缀 `lsb-`（`evals/livesqlbench.py:115-119` `task_id`；`evals/harbor.py:34-62` `load_trials` 读 `result.json` 的 `task_name`）。
   - `pred_sqls`：agent 写的 `/app/pred.json` 的 `predicted_sql` 列表（格式见 `evals/livesqlbench.py:190-214`）。agent 跑完后它被拷进 agent 日志目录（`evals/harbor_agent.py:459-462`），在 trial 目录的 `agent/pred.json`（由 `agent/events/` 的位置推断，`evals/harbor.py:70-74`；`未确认`，写测试前在一个真实 trial 目录核实）。没有或解析不了的，按验证脚本的规则处理（`evals/livesqlbench_verifier.py:364-387` `read_prediction`：原样、修复后、不可解析），不可解析时 `pred_sqls` 为空列表并计数。
   - `agent_trajectory`：推荐用 trial 的 `agent/trajectory.json`（我们写的 ATIF，`evals/harbor_agent.py:506-520`）；没有时记计数。
   - `cost`：从 trial 的事件文件算（`evals/harbor.py:65-67` `event_files`；`evals/spend.py:91-118` `file_spend` 给出 `listed`，标价，和 `billed`，实扣）。推荐用 `billed`（实扣，官方要美元成本，实扣是真实花费），邮件里写明口径；输出里不混用。
3. **"第 i 次"**：Harbor 一个 job、`-k 3`，每题 3 个 trial，trial 名不带次序。推荐：每题按 trial 开始时间排序，第 i 个算第 i 次；`result.json` 里开始时间的字段名以实际文件为准（`evals/ablate.py:344-345` `finished_at` 读的是结束时间，可参考）。基础设施错误被重跑过的 trial 不算（`evals/report.py` `is_infra_error`）。某题不足 3 个有效 trial 时报计数并失败，不悄悄补。
4. **汇总分**：每一次的查询、管理、合计三项准确率（类别同 168 的做法），以及 3 次的平均和波动，供邮件和 README 用。不打印逐题。
5. **遮盖**：导出写到一个新目录，再对它跑 `python -m evals scrub <目录>`（`evals/scrub.py:86-104`，在原处改写，查不干净时退出非 0）；scrub 失败时导出命令失败，不留半成品。另外检查导出的文件里没有 `LSB_PG_WRITE_PASSWORD` 的值（同 `evals/livesqlbench_server.py:652-660` `count_credential` 的做法，只出计数）。
6. 一道审查（只改 `evals/`）。

## Acceptance

- [ ] 单元测试（用假 job 目录：两道题 × 3 个 trial，含一个缺 `pred.json`、一个基础设施错误重跑过的）：
  - 导出第 1 次：每题一行，四个字段齐全，`instance_id` 去掉前缀，`pred_sqls` 和 `pred.json` 一致；
  - 第 i 次按开始时间选 trial；不足 3 个有效 trial 时退出非 0 并只报计数；
  - `cost` 等于该 trial 事件文件按定下的口径算出的值；
  - 事件文件里放一个假 API key 和一个 IPv4：导出文件里都被遮掉；scrub 查不干净时命令失败、不留输出；
  - 打印的内容只有计数和汇总分，不含题号、SQL。
- [ ] 本机对一个已有的开发集 job（如取回的 `runs/lsb-dev-3/jobs/no-verifiers`）跑一次，贴命令和输出（开发集可以看逐题，但命令本身照样只打印计数）。
- [ ] `docs/setup.md` 写导出命令、交哪一次的规则、邮件标题格式 `[livesqlbench-{split}][队名][方法名]`（decisions.md 第 5 项）。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；本机导出的命令与输出（计数、汇总分）；一道审查的结果。

## Stop conditions

- 官方说明里查到和上面推荐矛盾的写法（如 `cost` 必须是标价），停下交回。
- 要改 `evals/scrub.py`、`evals/spend.py`、`evals/harbor.py` 才能做。
- 一道审查修复两轮后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 0
- Review rounds: 0
- Model spend: $0
- Outcome: —
- Human review minutes: —

## Comments

- 2026-11-29（对齐会话建票）：依据 `../../livesqlbench/decisions.md` 第 2–5 项；spec 见 `../spec.md`。
