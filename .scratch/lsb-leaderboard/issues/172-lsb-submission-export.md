# 172 — LSB 冲榜：从 Harbor job 导出官方提交 JSONL（spec F）

Status: done
Blocked by: 168
依赖说明：类别用 168 合入的读法（`diagnostics.json` 的 `category`，`_M_` 兜底）。`scripts/da-remote` 的新子命令和 167（`pull`）、168（LSB 几段）改同一个文件：后合入的先合 main 再审查。
Spec: ../spec.md
Claimed by: claude-opus-5-5 (worktree 172-lsb-submission-export)
Branch: worktree-172-lsb-submission-export

## Goal

一条命令从 Full 的 Harbor job 目录生成官方提交用的 JSONL（gzip 压缩，`.jsonl.gz`）：每题一行，`instance_id`、`pred_sqls`、`agent_trajectory`、`cost`（美元）。job 里每题有 3 个 trial，命令能按"第 1、2、3 次"分别导出（每一次是固定的一组 trial，不能按题挑），也能算出 3 次各自的汇总分，主会话据此交最好的一次（decisions.md 第 5 项第 2 条）；如果 Full 开跑时答案还没到（汇总分算不出），就交第 1 次（spec "主会话已定" 22，开跑前定）。导出的文件先过 `evals/scrub.py`，查不干净就失败；scrub 之后 `pred_sqls` 必须和源文件一字不差，否则失败。命令只打印计数和汇总分，不打印逐题内容（Full 是测试集）。`da-remote` 加一个子命令，只把提交文件从服务器取回本机，谁都不用 `scp`。导出细节由本工单定（spec "主会话已定" 8 里的"10 导出细节"、22），写进 Comments 和 `docs/setup.md`。

## Authority

- May edit：
  - 新建 `evals/lsb_submission.py`（名字可另取）并在 `evals/__main__.py` 注册子命令；
  - `scripts/da-remote`：只限新加一个子命令（如 `pull-submission <name>`）：文件头的用法说明几行、一个函数和 `case` 里的一行，放在 LSB 的位置；别的子命令不动（Context 7）；
  - `tests/`（除 `tests/acceptance/`）：新测试放新文件 `tests/test_lsb_submission.py`、`tests/test_da_remote_submission.py`（要用的辅助函数从 `tests/test_da_remote.py` import，不改那个文件），和 169、170 并行少冲突；
  - `docs/setup.md`：自己一个小节 `### LSB 提交导出（工单 172）`，放在 167 的小节之后，不动 168 的小节（导出命令、取回命令和提交步骤，不写邮箱以外的对外信息）。
- Must not edit：`src/`、`evals/scrub.py`、`evals/spend.py`、`evals/harbor.py`（只调用；要改就停下）、其他 `evals/` 文件、`scripts/da-remote` 里别的部分、`tests/acceptance/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none。Full 的导出和取回由主会话做。
- Spend cap：$0。

## Context

1. **官方格式**（decisions.md 第 5 项，人 2026-11-29 读的 Submission Guidelines 原文）：JSONL，每题 `instance_id`、`pred_sqls`、`agent_trajectory`、`cost`（美元），每题一份答案。字段的类型、轨迹的格式 `未确认`（只有字段名），本工单按下面的推荐定。交 `.jsonl.gz`：lsb-dev-3 的 180 条轨迹共约 19.7 MB，Full 600 条估计约 66 MB 一份 JSONL，压缩后小得多（未实测）；导出时打印压缩前后的字节数。
2. **字段从哪来**：
   - `instance_id`：Harbor 的 `task_name` 去掉前缀 `lsb-`（`evals/livesqlbench.py` `task_id`，168 合入后 `:120-124`；`evals/harbor.py:34-62` `load_trials` 读 `result.json` 的 `task_name`；harbor 的 `task_id` 只去路径、保留 `lsb-`，`:25`，前缀要导出自己去）。
   - `pred_sqls`：agent 写的 `/app/pred.json` 的 `predicted_sql` 列表（格式见 `evals/livesqlbench.py` `instruction`，168 合入后 `:209` 起）。agent 跑完后它被拷进 agent 日志目录（`evals/harbor_agent.py` `_query_command`，`:513`），在 trial 目录的 `agent/pred.json`（主会话 2026-11-29 在 `runs/lsb-dev-3/jobs/no-verifiers/` 的真实 trial 里核实；`artifacts/app/pred.json` 是 Harbor 收的同一份）。没有或解析不了的，按验证脚本的规则处理（`evals/livesqlbench_verifier.py` `read_prediction`，168 合入后 `:868`：原样、修复后、不可解析；`json_repair` 在宿主依赖里，`pyproject.toml:54`），不可解析时 `pred_sqls` 为空列表并计数。
   - `agent_trajectory`：推荐用 trial 的 `agent/trajectory.json`（我们写的 ATIF，`evals/harbor_agent.py` `_write_trajectory`/`populate_context_post_run`，`:558-581`）；没有时记计数。
   - `cost`：从 trial 的事件文件算（`evals/harbor.py:65-74` `event_files`/`events_in`；`evals/spend.py:91-118` `file_spend` 给出 `listed`，标价，和 `billed`，实扣）。一个 trial 有多个事件文件时把每个文件的值加起来。推荐用 `billed`（实扣，官方要美元成本，实扣是真实花费；按 DeepSeek 时段费率算，比标价低，`spend.py:80-88`），邮件里写明口径；输出里不混用。
3. **"第 i 次"**：Harbor 一个 job、`-k 3`，每题 3 个 trial，trial 名不带次序。每题按 trial 的开始时间（`result.json` 的 `started_at`，已核实有这个字段）排序，第 i 个算第 i 次。ablate 用 `harbor job resume` 重跑基础设施错误，它先删掉出错的 trial 再补跑（`evals/ablate.py:36-40`、`:596` 起），所以跑完的 job 里只有重跑后的 trial；重跑过的开始时间更晚，会排到后面的次序里，这是预期行为。job 里还留着基础设施错误的 trial（`evals/report.py` `is_infra_error`，168 合入后 `:112`）时，这些不算有效 trial；某题不足 3 个有效 trial 时退出非 0，只报计数，不悄悄补。
   - 每一次都是固定的一组 trial：各题的第 i 个。**不能按题从 3 个里挑最好的拼成一组**（那是在测试集上挑结果），命令也不提供这种选项。分组规则写进 `docs/setup.md`，在 Full 开跑之前合入。
4. **汇总分**：每一次的查询、管理、合计三项准确率，以及 3 次的平均和波动，供邮件和 README 用。不打印逐题。类别直接 import 168 的 `evals.report.trial_category`（168 合入后 `:412-425`；返回 `(类别, 是否来自 diagnostics)`，值是 `"Query"`/`"Management"`，后者为 False 即按 `_M_` 兜底，计兜底数并打印）；不用 `by_category`（`:428-445`，只有一类题时返回 None，`lsb-dev-3` 只有查询题）。168 之前的 job，如 `lsb-dev-3`，全靠兜底。
   - 没有标准答案的 trial（Full 答案还没到时，168 生成 `gold_answer = false` 的任务；验证脚本在 `diagnostics.json` 写 `gold_answer: "missing"`，`evals/report.py` `no_gold_answer`，168 合入后 `:448`，同样 import）不算 0：汇总分写"未判分"并给出计数，不比较各次。这时交第 1 次（spec "主会话已定" 22，Full 开跑前就定，不看分）；命令照常导出各次，不替人选。
5. **遮盖**：导出写到一个新目录，再对它跑 `python -m evals scrub <目录>`（`evals/scrub.py` 的 `run`，`:355` 起；在原处改写，查不干净时退出非 0）；scrub 失败时导出命令失败，不留半成品。
   - scrub 在原处改写所有解码后的字符串，IPv4、主机名、本机用户名都会换成 `[redacted-*]`（`evals/scrub.py:1-15`）。SQL 字面量里有 IP、或者有和用户名相同的词时，提交的 SQL 会被改坏。所以 scrub 之后（压缩之前）逐行核对 `pred_sqls` 和源 `agent/pred.json` 解析出的列表完全相同；不同就失败，只报行数，不留输出。不改 scrub，也不跳过 scrub。
   - 口令检查：设了 `LSB_PG_WRITE_PASSWORD` 时数它在导出文件里出现几次（照 `evals/livesqlbench_server.py` `count_credential`（168 合入后 `:831`）的做法，只出计数），大于 0 就失败。没设时（本机、工单 agent 都没有这个变量；`write_password()` 没设就退出，168 合入后 `:247-251`，所以不直接调它），只有显式给了 `--no-credential-check` 才继续，并打印"口令检查已跳过"；本机验收用这个开关，Full 的导出在服务器上不加。服务器上的导出照 `docs/setup.md` LSB 一节"口令不进运行产出"的做法：`da-remote exec -- bash -c 'set -a && . ~/.config/data-agent/livesqlbench.env && set +a && uv run --no-sync python -m evals <子命令> --job runs/<Full 运行>/jobs/<config> --out runs/<Full 运行>/submission …'`（命令只打印计数，可以经 `exec`）。不用 `da-remote start`：`start` 只为 LSB 的 `ablate`、`livesqlbench-parity`、`lsb-single-shot` 读 `livesqlbench.env`（168 合入后 `scripts/da-remote` `start` `:602-611`），而且会写 `runs/<名字>/subcommand`、`run.sh`，`pull` 按它判断能取回什么，用 Full 运行的名字会覆盖它。`docs/setup.md` 写这条命令。170 若选了带口令的方案 B，它的口令变量也照同样的规则查；选方案 A 没有口令，不用查。
   - 最后把核对过的 JSONL 压成 `.jsonl.gz`，打印压缩前后的字节数。
6. 一道审查（只改 `evals/` 和 `scripts/da-remote` 的一个新子命令）。
7. **从服务器取回提交文件**：`da-remote pull` 对 holdout 的 ablate 运行只取汇总（`scripts/da-remote:35-38`；168 合入后 `pull` 的 holdout 一段 `:930-950`），Full 在冲榜清单里全是 `holdout`；`da-remote exec` 只把输出打印出来（`:39-42`），会把逐题内容带进 agent 的上下文，IPv4 还会被换成 `<server>`；AGENTS.md 不准 agent 直接 `scp`/`rsync`。所以 `da-remote` 加一个子命令（spec "主会话已定" 22），照 `pull` 的 `copy` 做法：只取服务器 `runs/<name>/submission/` 下的 `*.jsonl.gz`（导出命令约定写到这里），不取 job 目录、答案、逐题分；只落盘、不打印文件内容，只打印取回的文件名和字节数；本机已有同名文件时拒绝覆盖。主会话和工单 agent 都不打开这个文件，交给人发邮件。

## Acceptance

- [ ] 单元测试（假 job 目录：两道题 × 3 个 trial，含一个缺 `pred.json` 的 trial、一题多出一个 `is_infra_error` 的 trial（剩 3 个有效）；另一个假 job 某题只有 2 个有效 trial）：
  - 导出第 1 次：每题一行，四个字段齐全，`instance_id` 去掉前缀，`pred_sqls` 和 `pred.json` 一致，输出是 `.jsonl.gz`；
  - 第 i 次按 `started_at` 选 trial；不足 3 个有效 trial 时退出非 0 并只报计数；命令没有按题挑选的选项；
  - `cost` 等于该 trial 各事件文件按定下的口径算出的值之和；
  - 在假 trial 的 `agent/trajectory.json`（导出 `agent_trajectory` 用的那个文件）里放一个假 API key、一个 IPv4 和本机用户的家目录路径：导出的 JSONL 里都被遮掉，`pred_sqls` 不变；scrub 查不干净时命令失败、不留输出；
  - 一条 `pred.json` 里 SQL 字面量带 IPv4 的假 trial：scrub 改了 `pred_sqls`，命令退出非 0，只报行数，不留输出；
  - 类别：`diagnostics.json` 有 `category` 时按它分；没有时按 `_M_` 兜底并打印兜底数；
  - 假 job 的 trial 全部没有标准答案时：导出成功，汇总只出"未判分 N"，退出 0；
  - 没设 `LSB_PG_WRITE_PASSWORD` 又没给 `--no-credential-check` 时退出非 0；给了时打印"口令检查已跳过"；设了且导出文件里有它时失败；
  - 打印的内容只有计数、字节数和汇总分，不含题号、SQL。
- [ ] `da-remote` 新子命令（照 `tests/test_da_remote.py` 的做法，不连服务器）：只取 `submission/` 下的 `*.jsonl.gz`，不打印内容，本机已有同名文件时拒绝。
- [ ] 本机对主 checkout 的 `/Users/shenghuikevin/dev/AI/data-agent/runs/lsb-dev-3/jobs/no-verifiers`（只读；工单 worktree 里没有 `runs/`，输出写到 worktree 的 `runs/` 或临时目录）跑一次，加 `--no-credential-check`，贴命令和输出（开发集可以看逐题，但命令本身照样只打印计数）。
- [ ] `docs/setup.md` 写导出命令、取回命令、"第 i 次"的分组规则和不能按题挑、交哪一次的规则（交 3 次里汇总分最好的一次；Full 开跑时答案没到就交第 1 次）、邮件标题格式 `[livesqlbench-{split}][队名][方法名]`（decisions.md 第 5 项）。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；本机导出的命令与输出（计数、字节数、汇总分）；`da-remote` 新子命令的测试输出；一道审查的结果。

## Stop conditions

- 官方说明里查到和上面推荐矛盾的写法（如 `cost` 必须是标价、不收 gzip），停下交回。
- 要改 `evals/scrub.py`、`evals/spend.py`、`evals/harbor.py` 才能做。
- 一道审查修复两轮后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 1
- Model spend: $0
- Outcome: 实现完，一道审查已修；最后一次 `make check`（`5de5cea`）因本机磁盘满没跑完，以 PR 的 CI 代替（同一个 `make check`）
- Human review minutes: 0

## Comments

- 2026-11-29（对齐会话建票）：依据 `../../livesqlbench/decisions.md` 第 2–5 项；spec 见 `../spec.md`。
- 2026-11-29（主会话，审查之后）：照审查改（spec "主会话已定" 22）：scrub 之后核对 `pred_sqls` 和源 `pred.json` 一字不差，不同就失败；遮盖测试改成把密钥放进 `agent/trajectory.json`；去掉做不出来的"重跑过的基础设施错误"夹具；本机不要求 `LSB_PG_WRITE_PASSWORD`（`--no-credential-check`）；只能整次选，不按题挑；类别用 168 的 `diagnostics.json` 读法；没有标准答案时不算 0，Full 答案没到就交第 1 次（开跑前定）；输出 gzip；`da-remote` 加只取提交文件的子命令（Authority 加 `scripts/da-remote` 的这一个子命令）；`pred.json` 位置已核实为 `agent/pred.json`，开始时间用 `started_at`。
- 2026-11-29（主会话，派工前第二次审查）：上下文干净的只读子 agent 审 169/170/172 后照改：服务器上的 Full 导出用 `da-remote exec` 加载 `livesqlbench.env`，不用 `start`（不覆盖 Full 运行的 `subcommand`）；类别直接 import `evals.report.trial_category`、`no_gold_answer`，不用 `by_category`；新测试放新文件、`docs/setup.md` 自己一个小节；行号按 168 分支更新。
- **What was built:**
  - `evals/lsb_submission.py`, registered as `python -m evals lsb-submission --job <job> --out <new dir> [--no-credential-check] [--hostname/--home/--user, passed through to scrub]`.
  - `da-remote pull-submission <name>`.
  - `docs/setup.md` subsection "LSB 提交导出（工单 172）".
  - `tests/test_lsb_submission.py` (19 tests) and `tests/test_da_remote_submission.py` (7 tests).
- **Export details decided here (spec "主会话已定" 8, 22):**
  - One run writes all three files, `attempt-1/2/3.jsonl.gz`; there is no per-attempt flag and no per-task picking option.
  - Attempt i is each task's i-th valid trial (infrastructure errors removed), ordered by the parsed `started_at`. A task must have exactly 3 valid trials; fewer or more exits 1 with counts only. A missing or zoneless `started_at` also fails.
  - `agent_trajectory` is the ATIF JSON object, `null` when missing or not JSON (counted).
  - `pred_sqls` is read with `read_prediction`; missing or unparsable gives `[]` (counted).
  - `cost` is the billed USD: the sum of `file_spend().billed` over the trial's event files. An unreadable event file fails the export with a count.
  - If any trial lacks a gold answer, all scores print as "未判分 N" and the files are still exported.
  - Scrub's own per-file detail is suppressed; only its counts line and a problem count are printed.
  - Gzip is deterministic (no file name, mtime 0).
  - The files are written to a staging dir beside `--out` and renamed into place only when every check passes. An existing `--out` is refused.
- **Local run:**
  `uv run python -m evals lsb-submission --job /Users/shenghuikevin/dev/AI/data-agent/runs/lsb-dev-3/jobs/no-verifiers --out runs/lsb-dev-3-submission/submission --no-credential-check` exited 0:
  ```
  lsb-submission: 60 task(s) x 3 attempt(s); 0 infrastructure-error trial(s) left out
  scrub: changed 0 file(s) of 3; redactions: key=0 endpoint=0 host=0 ip=0 home=0 user=0
  口令检查已跳过
  attempt-1.jsonl.gz: 60 line(s), 6600642 bytes, gzip 1623493
  attempt-2.jsonl.gz: 60 line(s), 6436171 bytes, gzip 1612927
  attempt-3.jsonl.gz: 60 line(s), 6262714 bytes, gzip 1531822
  pred.json: missing 0, repaired 0, unparsable 0 (pred_sqls []); no trajectory 0 (agent_trajectory null)
  categories: 180 trial(s) by the task id's _M_ (no diagnostics category)
  attempt 1: query 55.0% (60), management n/a (0), total 55.0% (60)
  attempt 2: query 50.0% (60), management n/a (0), total 50.0% (60)
  attempt 3: query 53.3% (60), management n/a (0), total 53.3% (60)
  mean of attempts: query 52.8% sd 2.5 (min 50.0, max 55.0), management n/a, total 52.8% sd 2.5 (min 50.0, max 55.0)
  ```
  The mean matches `evals score` (52.78%). Attempt 1 costs about $0.83 for 60 trials.
- **Checks:**
  - `make check` on `517c119`: exit 0; pytest 4521 passed, 3 skipped; web 511 passed; ruff and basedpyright clean.
  - `shellcheck` (via `uvx --from shellcheck-py`) is clean on `scripts/da-remote`.
  - After the fix, `5de5cea`: ruff and basedpyright are clean on the changed files, and the 26 new tests pass. The full `make check` is still to run (disk full).
- **Review (one review, `eng:code-review main`, per spec "两道审查 + Codex PR 审查" line):**
  - **Fixed in `5de5cea`:**
    - An unreadable or undecodable event file raised an uncaught exception whose traceback printed the trial path. It now fails with a count only; a regression test failed before the fix.
    - `started_at` was sorted as text; it is now parsed as a time with a zone, with a test.
    - `export` was renamed `write_attempts`.
  - **Not fixed:**
    - `credential_count` duplicates `livesqlbench_server.count_credential`. That function calls `write_password()`, which exits when the variable is unset, and it is not in this ticket's Authority.
    - `run_scrub` parses scrub's printed output. `evals/scrub.py` must not be edited, and printing its detail would show line numbers and paths.
    - The `case` entry is 4 lines rather than one, following the existing pattern.
    - The extra failures (more than 3 trials, no start time) are conservative and print counts only.
    - The `da-remote` tests check rsync's arguments, as `tests/test_da_remote.py` does.
    - A hard kill can leave a `.submission.partial-*` dir; `pull-submission` never takes it.
  - **Not verified:** the official guidelines' field types, as already noted in the ticket. The second (170) credential variable is not checked; add it only if 170 picks option B.
- 2026-11-29（主会话）：本机磁盘满，最后一次本地 `make check` 没跑；第一次完整 `make check` 已过（4521 + web 511），之后只有审查修复 `5de5cea`。以 PR CI 为准。
- 2026-11-29（主会话）：PR #175 CI 绿（含 make check），squash 合并。
