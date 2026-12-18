# 187 — 提交导出：成本按标价计，加轨迹审计

Status: done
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

- Attempts: 2 (return round 1)
- Review rounds: 2 + 1 confirming da-review after the return
- Model spend: $0
- Outcome: implemented; 2 review findings open → ready-for-human

## Comments

- **Implemented:**
  - `lsb-submission`'s `cost` is now the listed price (sum of `listed` over the trial's event files). It must equal the trajectory's `final_metrics.total_cost_usd` within 1e-6. A mismatch, a missing total or a NaN total fails the export and prints only a trial count.
  - New `evals/audit.py` and `python -m evals audit-trajectories <path>...` (registered in `evals/__main__.py`). It reads Harbor job dirs (`trajectory.json` plus event files, including the older `agent/events.jsonl` layout), submission `.jsonl.gz` files and DAB run dirs.
  - Fixed rules live in constants:
    - **Tool calls:** a non-local http(s) URL (the allowed local hosts are `localhost`, `127.0.0.1`, `::1`, `postgresql`, `trial-write`), plus `curl`, `wget`, `urlopen`, `requests.`, `httpx`, `git clone`, `pip install` and Hugging Face.
    - **Observations:** `normal_query`, `sol_sql`, a quoted `test_cases`, and `clarification_source`.
  - Output is counts only. Exit codes: 1 on any hit, 2 when the input can't be read whole, 0 when clean. `--show` refuses holdout tasks.
  - `lsb-submission` audits every row before writing anything. A hit or an unscannable trajectory fails the export and leaves no output.
  - `docs/setup.md` section updated.
- **Evidence:**
  - `make check`: ruff clean; basedpyright 0 errors; pytest 4895 passed, 3 skipped. One run had 1 failure in `tests/test_lsb_trial_write.py::test_prepare_needs_the_trial_password` (an SSL EOF on a network fetch, in a file this branch doesn't touch). It passed on rerun.
  - The new tests are in `tests/test_audit.py` (32) and `tests/test_lsb_submission.py` (26).
  - The real audit was read-only, counts only: `uv run python -m evals audit-trajectories runs/lsb-full/submission/attempt-{1,2,3}.jsonl.gz` → exit 1:
    ```
    attempt-1: 600 trial(s), 0 not read whole; tool-call hits in 30, observation hits in 25; external_url 29, curl 30, urlopen 26, git_clone 1, pip_install 2, huggingface 27, normal_query 24, sol_sql 25, test_cases 25
    attempt-2: 600 trial(s), 0 not read whole; tool-call hits in 41, observation hits in 32; external_url 40, curl 37, wget 2, urlopen 34, git_clone 5, huggingface 37, normal_query 32, sol_sql 32, test_cases 26
    attempt-3: 600 trial(s), 0 not read whole; tool-call hits in 29, observation hits in 26; external_url 28, curl 28, wget 1, urlopen 28, git_clone 1, pip_install 1, huggingface 27, normal_query 25, sol_sql 26, test_cases 21
    ```
    Attempt-2 gives 41, as the ticket expects. No trial has an observation hit without a tool-call hit, which matches decisions.md.
- **Departures and findings for the human:**
  1. **Attempt-3 gives 29, not decisions.md's 30.** I compared trial sets with the old `scan2.py` regex by counts only. The one difference is `curl` inside a longer word in a `query_database` SQL string. The old regex had no word boundaries, so that was a false positive.
  2. **`clarification` narrowed to `clarification_source`.** The looser `clarification_*` matched a database column in one attempt-1 trial that had no network call.
  3. **Protected-field list is `未确认`.** It comes from the `evals.livesqlbench` docstring and upstream's LiveSQLBench-CLI adapter; I couldn't find the real Base-Lite public file locally to check against. `external_knowledge` is left out because it is a common word.
  4. **Cost equality is inferred, not checked on a real job.** In the `.gz` files, billed is exactly half the trajectory total (578 off-peak trials) or equal to it (22 peak trials) on all 1800 rows. There is no job directory on this machine, so the export itself has not run on real data. Mechanism: the Harbor adapter builds the trajectory from the last event file's last `result` event only (`evals/harbor_agent.py` `_read_events`). A resumed trial, or one with several result events, will therefore fail the export by design. I didn't change either calculation; ticket 189 is the first real test.
  5. **Beyond the ticket:** exit code 2 for input that can't be read whole, and `--show` also refuses trials with no task id. DAB has no holdout list, so `--show` never refuses DAB trials.
  6. **Known limit:** a URL literal or `requests.` inside an agent's SQL would block a holdout export, and `--show` can't be used there to inspect it.
- **Reviews:**
  - `da-review` round 1 raised 2 findings, both fixed: unscannable trajectories now fail the export, and Harbor trials with only `result.json` count as not read.
  - Round 2 raised 2, both fixed: malformed `tool_calls` and `observation` shapes are now read whole, and a NaN total fails.
  - After round 2, my own check against `tests/fixtures/harbor_job` found trials counted twice (42 instead of 21). I fixed it with a test.
  - The final `da-review` raised 2 new findings, **not fixed** (round limit):
    - (a) An empty event file, or one holding only non-object JSON, counts as a clean, fully read trial.
    - (b) An empty `.jsonl.gz` yields no trial rows, so a directory audit can exit 0 without noticing it.

    Both affect only the standalone CLI (ticket 188's scans), not the export gate. Each is a small fix: return "not read" for those inputs.
  - `eng:code-review` Standards: missing `-> None` on the new tests, and reuse of `events_in`; both fixed. Left alone as judgement calls: `strings()` resembles `src/data_agent/config.py` `strings_in`, but `src/` is outside this ticket's allowed files; `harbor_task` tolerates a missing `result.json` on purpose; the two summary-line formats and the module size (387 lines) read fine as written.
  - `eng:code-review` Spec: the unscannable-trajectory gap is fixed; the other points are items 2–5 above.
- 主会话（2026-12-18）：agent 交回 ready-for-human，原因是第 5 步修复轮次用完、最终 da-review 还剩 2 条（a 空/非对象事件文件算干净；b 空 .jsonl.gz 无行时目录审计可 exit 0）。两条都只影响独立 CLI。按第 7 步处理：push 开 PR，等 CI 和 Codex app，再把属实的意见连同这两条一起退回一轮。
- 主会话（2026-12-18）：PR #192，CI 绿；Codex GitHub app 在 b75d7b2 上无意见。
- 退回（第 1 轮，也是本工单最后一轮）：原因是最终 da-review 那两条对照代码核实属实。
  (a) `evals/audit.py` `scan_events`：空文件或只有非对象 JSON 的事件文件返回 `scan_texts([], [])`，算干净且读全。188 扫 DAB 时，空的 `events.jsonl` 会被当成干净的 trial。没有读到任何 tool_start/tool_end/对象事件时，应算作“没读全”（None）。
  (b) `submission_units`：空 `.jsonl.gz`（没有非空行）不产出任何 Unit；在目录审计里，`collect` 不把它计入 missed，于是可能 exit 0。应产出一个“没读全”的 Unit，或计入 missed。
  两条各配一个修复前会失败的测试；`make check`；只跑一次 da-review 确认这两条已修。之后再有新意见，只要不涉及 lsb-submission 的导出检查，就记成已知限制，不再修。在原分支 worktree-187-submission-cost-and-audit 上提交，不 push。
- Return round 1 (commit ffa1842, branch worktree-187-submission-cost-and-audit, not pushed):
  - (a) `evals/audit.py` `scan_events`: returns None (not read whole) when the file holds no event object, i.e. it is empty or holds only non-object JSON. Test: `tests/test_audit.py::test_an_event_file_with_no_event_objects_is_not_read_whole` (4 cases: "", blank lines, `[1, 2]`, `"text"`/`42`). All failed before the fix.
  - (b) `submission_units`: a `.jsonl.gz` with no non-empty line yields one Unit with hits None, complete False, so a directory audit exits 2. Test: `test_an_empty_submission_file_in_a_dir_is_not_a_clean_result`. Failed before the fix (exit 0).
  - `make check`:
    - ruff: All checks passed.
    - basedpyright: 0 errors.
    - pytest: 4900 passed, 3 skipped, 1 failed. The failure was `tests/test_lsb_trial_write.py::test_prepare_needs_the_trial_password`, an SSL EOF on a network fetch in a file this branch doesn't touch, the same flake as the first round. Rerunning that file gave 46 passed.
    - make stopped there, so the web steps were run by hand: typecheck passed, test gave 41 files / 538 tests passed.
  - Real audit, read-only, counts only. `uv run python -m evals audit-trajectories runs/lsb-full/submission/attempt-{1,2,3}.jsonl.gz` → exit 1, counts unchanged from before:
    - attempt-1: 600 trials, 0 not read whole; tool-call hits 30, observation hits 25.
    - attempt-2: 600 trials, 0 not read whole; tool-call hits 41, observation hits 32.
    - attempt-3: 600 trials, 0 not read whole; tool-call hits 29, observation hits 26.
  - The one confirming `da-review main`: "No actionable bugs were identified." Codex could not run the tests in its read-only sandbox (it couldn't create temp files), so its review is code-reading only.
- 主会话（2026-12-18）：ffa1842 上 CI 绿；Codex GitHub app 提了 2 条新意见（P2），都只在独立 CLI 里，不涉及 lsb-submission 的导出检查，按退回时的约定记为已知限制、不再修：(1) `scan_events`：可读事件文件里夹一行非对象 JSON 会被跳过，不算没读全；(2) `collect`：没有 trajectory 和事件、且 result.json 坏掉的 Harbor trial 会从计数里消失。两种情况都要求文件被人为损坏，我们的流水线不会产出这样的文件。188 的扫描在汇总里同时报告 trial 数，并和预期 trial 数对照，以此兜底。squash 合并为 12e45c1，PR #192 状态 MERGED。
