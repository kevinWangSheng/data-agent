# 188 — 扫描已提交的成绩

Status: in-review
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

- Attempts: 1
- Review rounds: 0
- Model spend: $0 (no data-agent model calls; audit CLI only)
- Outcome: 7 scans ran. Trial counts match the expected numbers: DEB 309, DAB 270, LSB E0–E4 810 each. Applying decisions.md item 3 as written: DEB 干净; DAB and LSB Lite E0, E1, E2, E3, E4 有外部检索.
- Human review minutes: -

## Comments

### 2026-12-18 subagent (opus): scan of submitted results (ticket 188)

The rule from item 3 is applied literally: any hit means 有外部检索.

| Result | Dir on server | Expected | Scanned | Not read whole | Trials with tool-call hits | Trials with observation hits | Verdict |
|---|---|---|---|---|---|---|---|
| DEB (PR #20) | runs/f17/jobs (3 batches) | 309 | 309 | 0 | 0 | 0 | 干净 (see caveat 3) |
| DAB (release dab-submission-2026-11-13) | runs/f19-dab/pkg/traces | 270 | 270 | 0 | 8 | 0 | 有外部检索 |
| LSB Lite E0 | runs/lsb-e0/jobs/no-verifiers | 810 | 810 | 0 | 11 | 2 | 有外部检索 |
| LSB Lite E1 | runs/lsb-e1/jobs/no-verifiers | 810 | 810 | 0 | 2 | 0 | 有外部检索 |
| LSB Lite E2 | runs/lsb-e2/jobs/no-verifiers | 810 | 810 | 0 | 6 | 5 | 有外部检索 |
| LSB Lite E3 | runs/lsb-e3/jobs/no-verifiers | 810 | 810 | 0 | 25 | 17 | 有外部检索 |
| LSB Lite E4 | runs/lsb-e4/jobs/no-verifiers | 810 | 810 | 0 | 18 | 15 | 有外部检索 |

**How each run dir was identified**
- **DEB:** runs/f17 (docs/adr/0008-change-acceptance.md:229).
  - runs/f19-deb/upload.log shows exactly these three batch dirs were uploaded: 102 + 105 + 102 = 309 trials, all public.
  - runs/f17/dropped (1 trial) and runs/f17/smoke are not part of the submission and were not scanned.
- **DAB:** the release asset data-agent-dab-traces.zip has sha256 000909eb…519603. That equals the hash of the server's runs/f19-dab/data-agent-dab-traces.zip.
  - All 714 files in the zip are byte-identical to runs/f19-dab/pkg/traces (714 files, 270 events.jsonl).
  - runs/f19-dab is the "item 18" package that was later submitted as the blind run (docs/adr/0008-change-acceptance.md:286 and :332; docs/adr/0005-dab-integration.md:73-77).
- **LSB:** runs/lsb-e0 to runs/lsb-e4 (HANDOFF.md:251-270).
  - Scanning a run's top folder gives 811 trials: the 810 real trials plus 1 smoke trial in runs/lsb-eN/smoke.
  - The smoke trial is clean in all five runs.

**Server commit:** I did not run `da-remote setup`.
- My first `da-remote check` and `da-remote exec` showed the server checkout at 059211f.
- By my third exec it was at 41b78b2 with a clean worktree, so another session had moved it.
- Every audit run printed 41b78b2 or came after a 41b78b2 reading.
- The closing check `git rev-parse --short HEAD; git status --short | wc -l` returned `41b78b2` and `0`.
- The five 810-trial LSB scans and the zip comparison did not print HEAD themselves. They ran between two 41b78b2 readings.

**Caveats (they do not change the labels)**
1. **What a hit means.**
   - A tool-call hit is a pattern match in a call's arguments. It does not show that the request succeeded or what came back.
   - The observation rules are LiveSQLBench answer-field names only (normal_query, sol_sql, test_cases, clarification_source). They mean something only for LSB, where E0, E2, E3 and E4 have protected fields in tool results.
   - "0 observation hits" on DEB and DAB says nothing about answer leakage on those benchmarks.
2. **DAB has an earlier record, which I did not re-check.**
   - docs/adr/0008-change-acceptance.md:254 records 8 no-context agnews trials on item 18 that tried to fetch AG News labels from HuggingFace and GitHub. All of them failed: the sandbox had no internet (DNS failure), no `datasets` package and no cache.
   - Line :287 of the same file says the self-check script finds "those 8 agnews trials" again on this package.
   - The count matches (8 = 8). That they are the same trials is an inference: I did not use `--show`.
   - The literal label is 有外部检索. Whether failed, offline attempts count as 有外部检索 is for a human to decide.
3. **What DEB "clean" covers.**
   - None of the call rules matched in 309 trials: external URL, curl, wget, urlopen, `requests.`, httpx, git clone, pip install, huggingface.
   - `dbt deps` is not one of the rules, and the spec says 5 `allow_internet` tasks reach hub.getdbt.com.
   - So the report wording "已扫描确认没有外部请求" would overstate it. A better wording is "已扫描确认没有外部检索（无抓取、URL、装包调用）".
4. **Accidental view of DEB per-trial data.**
   - The head and tail of runs/f19-deb/upload.log, plus an `ls` of runs/f17/dropped, put shortened DEB task names with their rewards, and one full trial name, into my context.
   - DEB includes holdout tasks (ADR-0004). That output is left out of this report and was not copied anywhere.

**Decisions for a human (I have not made them)**
- **DAB:** item 3 says to mark the score "作废，待重跑" in README and report. Does that apply given caveat 2 (attempts that failed offline, 0 observation hits)? And should anything be posted on DAB PR #144?
- **LSB Lite E0–E4:** item 3 says to mark these void, but item 4 says LSB scores are not marked void before the rerun. Which applies to the Lite ablation numbers in README and report?

**Commands and real output**
- `da-remote --help`: lists the subcommands check, setup, benchmarks, start, status, push, pull, pull-submission, exec.
- `da-remote status`: every run "finished"; nothing running.
- `da-remote exec -- git log --oneline -1` → `059211f memory: ticket 184 done`.
- Several `da-remote exec` and `da-remote check` calls failed for a while with `Connection closed by <server> port 22` (exit 255).
  - After waiting about 20 s, `da-remote check` → exit 0 (`repo at /root/data-agent (059211f …)`).
  - Later execs retried on that error, up to 5 tries, 15 s apart.
- Listing runs/f17*, runs/f19*, runs/lsb-e*:
  - runs/f17/jobs has 3 batches.
  - Each runs/lsb-eN/jobs/no-verifiers has 814 entries: 810 trial dirs plus config.json, job.log, lock.json and result.json.
  - runs/f19-dab/pkg/traces holds 270 events.jsonl.
- `git status --short; git log --oneline -1` (via exec) → clean, `41b78b2 lsb-resubmit: 187 done (PR #192); 188/189 claimed`. The f17 batches hold 102, 105 and 102 trial dirs.
- `grep -E "Uploaded|^== " runs/f19-deb/upload.log` → batch-66781e37a5: Uploaded 102; batch-78bc639926: Uploaded 105; batch-fc4fd81155: Uploaded 102; all public. An earlier head/tail of this file is withheld (caveat 4).
- `uv run python -m evals audit-trajectories runs/f17/jobs` → `309 trial(s), 0 not read whole` / `tool-call hits in 0 trial(s), observation hits in 0 trial(s)` / `trials by rule: none`, exit=0.
- `… audit-trajectories runs/f19-dab/pkg/traces` → `270 trial(s), 0 not read whole` / `tool-call hits in 8 trial(s), observation hits in 0 trial(s)` / `trials by rule: external_url 7, urlopen 7, huggingface 8`, exit=1.
- `… audit-trajectories runs/lsb-eN` (top folder, N = 0 to 4) → 811 trials each, with the same hits as the rows below, exit=1.
- `… runs/lsb-e0/jobs/no-verifiers` → 810 trials, 0 not read whole; call hits 11, observation hits 2; external_url 4, curl 3, urlopen 4, pip_install 7, huggingface 2, normal_query 1, sol_sql 2, test_cases 1; exit=1.
- `… runs/lsb-e1/jobs/no-verifiers` → 810, 0; call hits 2, observation hits 0; external_url 2, curl 2, urlopen 2, huggingface 1; exit=1.
- `… runs/lsb-e2/jobs/no-verifiers` → 810, 0; call hits 6, observation hits 5; external_url 6, curl 6, urlopen 5, git_clone 1, pip_install 1, huggingface 5, normal_query 5, sol_sql 5, test_cases 5; exit=1.
- `… runs/lsb-e3/jobs/no-verifiers` → 810, 0; call hits 25, observation hits 17; external_url 24, curl 22, urlopen 23, git_clone 2, pip_install 2, huggingface 22, normal_query 14, sol_sql 17, test_cases 14; exit=1.
- `… runs/lsb-e4/jobs/no-verifiers` → 810, 0; call hits 18, observation hits 15; external_url 17, curl 15, urlopen 17, git_clone 4, huggingface 18, normal_query 10, sol_sql 15, test_cases 14; exit=1.
- `… runs/lsb-eN/smoke` (N = 0 to 4) → 1 trial, 0 hits, exit=0 each.
- `sha256sum runs/f19-dab/data-agent-dab-traces.zip` → `000909ebb981888361c0d6696a08327d0fba32a77d127c1bfb0789be37519603`; 714 files, 270 of them events.jsonl.
- Local `gh release view dab-submission-2026-11-13 --json assets` → data-agent-dab-traces.zip, 32280988 bytes, sha256:000909eb…519603 (match).
- Read-only Python on the server comparing zip entries with runs/f19-dab/pkg/traces → `zip files 714 identical 714 differ 0 not in pkg/traces 0 pkg/traces files 714`.
- Closing `git rev-parse --short HEAD; git status --short | wc -l` → `41b78b2`, `0`.

No code, docs or ticket files were changed, nothing was committed, and `--show` was not used.
