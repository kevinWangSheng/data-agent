# 168 — LSB 冲榜：管理题的生成与判分、对拍、分类报分、Full 的数据准备（spec B）

Status: ready-for-agent
Blocked by: —
主会话已定（spec "主会话已定" 8、9、11、12）：驱动（8）和分类报分（12）在本工单内定，写进 Comments；可以改 `scripts/da-remote` 里 LiveSQLBench 的几段（9）；Full 的 HF 数据集 id、revision、dump 地址由本工单第一步查证，答案文件由人放到服务器（11）。冲榜清单由 167 建，本工单只往它的 `holdout` 补 Full 的题号。
Spec: ../spec.md
Claimed by: —
Branch: —

## Goal

生成器能按需生成管理题（Lite 90 道；Full 189 道的数据到手后同一条路径），任务说明要的是一组修改语句；验证脚本照上游跑管理题的测试用例；对拍脚本把管理题也算进 oracle 和与上游逐题对照；报告分查询、管理、合计三行。先交一个服务器上跑的统计脚本：Lite 管理题的标准 SQL 里不能放进事务的语句有多少。默认行为（只生成查询题、60/120 划分）不变。

## Authority

- May edit：
  - `evals/livesqlbench.py`：`query_records`（`:151-152`）旁加管理题的选择、`instruction`（`:190-214`）加管理题的说明、`task_toml`（`:217-266`）、`write_task`（`:314-357`）、`generate_tasks`（`:360-411`）加可选参数；`compose` 一段归 167，不动；`inline_assets` 一路归 169 删，不动；
  - `evals/livesqlbench_verifier.py`：加管理题的判分（照上游，见 Context 3）；查询题的判分不变；
  - `evals/livesqlbench_server.py`：`tasks`、`prepare`（`:376-393`）、`check`（`:395-452`）加管理题和 Full 的数据准备；
  - `evals/livesqlbench_parity.py`：oracle 和对拍覆盖管理题；
  - `evals/report.py`、`evals/ablate.py` 的 `markdown`/`write_reports`（`evals/ablate.py:839-944`）：只限分类报分；
  - 新建统计脚本（第一步）；167 建的冲榜清单：只往 `holdout` 补 Full 600 的题号（Full 数据到手后）；
  - `evals/livesqlbench_images/`：只在本工单决定换驱动时改 `Dockerfile.main`；只在 Full 需要时改 `init-db.sh` 的表顺序；
  - `scripts/da-remote`：只限 LiveSQLBench 的几段：变量（`:130-132`，加 Full 的目录和答案文件名）、`benchmarks` 的 LiveSQLBench 一段（`:504-536`，准备 Full 的数据、dump、镜像、题目）、`check` 的 LiveSQLBench 检查（`:301-315`）；`pull` 归 167，不动；
  - `tests/`（除 `tests/acceptance/`）；`NOTICE`（复制上游代码时登记）；`docs/setup.md`。
- Must not edit：`src/`、`skills/`、`evals/profiles/`、`evals/harbor_agent.py`、`evals/manifest.json` 和 `evals/livesqlbench_databases.json`（旧清单不动，spec "主会话已定" 5）、`tests/acceptance/`、127 的契约（名字、参数、返回类型）、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：工单 agent 没有。统计、生成任务、oracle、对拍都由主会话在服务器上跑（push 后 `da-remote setup`、`benchmarks`、`start`）。
- Spend cap：$0（不调模型）。

## Context

1. **第一步：统计脚本**（decisions.md 第 3 项第 3 条）。在服务器上读 Lite 的答案文件和公开 JSONL，对 90 道管理题：
   - 数 `sol_sql` 里不能在事务里跑的语句：在一次性库里 `BEGIN` 后逐条执行、看 Postgres 的报错 SQLSTATE `25001`（active_sql_transaction），不靠关键字表；同时按语句开头的关键字分组计数（`VACUUM`、`CREATE INDEX CONCURRENTLY`、`CREATE DATABASE`、`ALTER SYSTEM` 等）。
   - 数测试用例用到的上游辅助函数（`evaluation/src/evaluation.py:62-73` 的 `global_env` 那组名字）和连接方法（`conn.cursor`、`conn.commit` 等），给第 3 条选驱动用。
   - 同在第一步：查证 Full 的公开数据（HF 数据集 id、revision、库 dump 的下载地址），从 HF 数据集卡、上游 README 和 `LiveSQLBench-CLI` 的文档取，写进 Comments 和代码常量（照 Lite 的 `HF_DATASET`、`HF_REVISION`，`evals/livesqlbench.py:94-96`）。查不到就停下交回这一部分。
   - 数 `efficiency` 为真的题（上游 `performance_compare_by_qep`）。
   - 只打印计数，不打印 SQL、测试用例原文、题号（答案不外泄，旧 spec U7）。脚本由主会话用 `da-remote start` 跑；注意上游的 `db_utils.execute_queries` 每条语句后 `commit`（`db_utils.py:58`，psycopg2 默认不自动提交），所以上游判分时这类语句本身也会失败，统计结果要一起写进 Comments。
2. **生成器**：
   - 现在只为 `Query` 写任务（`evals/livesqlbench.py:151-152`）；验收测试钉死了默认行为（`tests/acceptance/test_livesqlbench_tasks.py:59-68`，`tests/acceptance/test_livesqlbench_split.py` 的 60/120）。新加一个可选参数（如 `categories`），默认只有 `Query`，CLI 加对应开关；`split` 不动。
   - 管理题的任务说明：库、题面、三份资料路径（同查询题），输出格式写明要的是一组修改语句（按顺序执行），写进 `/app/pred.json` 的 `predicted_sql`，格式和查询题相同（上游 `evaluator.py` 同样读 `predicted_sql` 列表）。不写 `sol_sql`、`test_cases`、`external_knowledge`。
   - `task.toml`：`[metadata] task_type` 和 `category`（分类报分用，本工单内定）；验证阶段的写库角色照旧只在 `[verifier.env]`（`:244-248`）。
   - `preprocess_sql` 照旧在库容器启动时跑（`write_task` 写 `db_init/preprocess.sql`）；`clean_up_sqls` 上游怎么用要读 `evaluation/src/evaluation.py` 的 `process_one_instance`（`:233` 起）后照做。
3. **判分**（照上游 `LiveSQLBench-CLI/adapters/livesqlbench/template/tests/evaluator.py` 和 `evaluation/src/`，@ `e15cd22`）：
   - 流程：从 `<库>_template` 新建 `<库>_process_1`（我们已有，`evals/livesqlbench_verifier.py:402-480` `PostgresExecute`）→ 跑 `preprocess_sql` → 跑预测的语句（出错记 0）→ 依次 `exec` 每个测试用例，`global_env` 是上游那组辅助函数，`local_env` 是 `conn`、`pred_sqls`、`sol_sqls`、`db_name`、`kwargs`（`evaluation.py:56-116`、`:191-230`）→ 全部通过才是 1。
   - 上游代码复制进来时保留 MIT 头（"Copyright (c) 2024 bird_sql"，根 `LICENSE`）和 Apache-2.0 头（`LiveSQLBench-CLI/`），登记 `NOTICE`。
   - 驱动（本工单内定，写进 Comments）：上游测试用例拿 psycopg2 的连接（`db_utils.py:4-6`），我们是 psycopg 3（`evals/livesqlbench_images/Dockerfile.main:12`）。推荐照上游用 psycopg2 跑测试用例；第一步的统计显示测试用例只用到两边都有的连接方法时，可以留在 psycopg 3，理由写进 Comments；换镜像里的包会改 `image_version`（`evals/livesqlbench.py:122-128`），所有镜像要重建、任务要重新生成，写进给主会话的服务器顺序。
   - 输出只有 reward 和不含答案的诊断（测试用例的 stdout、断言信息都不写出；上游会打印，`evaluation.py:89`、`:105-115`）。
4. **对拍**（照工单 136，`evals/livesqlbench_parity.py`）：
   - oracle：每道管理题拿标准 SQL 当预测，期望接近全对；判错的开发集题按题号和类别报。
   - 对拍：同一批答案上，上游评测器和我们的验证脚本逐题 reward 一致。上游一侧现有脚本已经在上游环境镜像里跑上游 `test.sh`+`evaluator.py`（`evals/livesqlbench_parity.py:1-24`、`:264-296`）。
   - `dev_set`（`:342-351`）按 `evals/manifest.json` 的 `dev` 判断哪些题号能报；改成按 167 的冲榜清单判断（Lite 270 都算 dev，Full 只出计数）；167 没合入时先照旧。
5. **分类报分**：报告和 `ablation.md` 分查询、管理、合计三行（合计是榜单口径）。类别从生成的任务读（本工单内定，写进 Comments；推荐 `[metadata] category`，报告从 `--tasks-dir` 读）；data-eng-bench、DAB 的报告不变。
6. **Full 的数据准备**（decisions.md 第 5 项第 6 条）：22 个库的 dump、镜像、题目，和 Lite 走同一条路径（`prepare` 的下载、校验、建镜像，`evals/livesqlbench_server.py:101-116`、`:183-374`）。HF 数据集名、revision、dump 地址由第一步查证（spec "主会话已定" 11）。答案文件由人放到服务器，位置照 Lite（`../da-benchmarks/` 下；Lite 是 `livesqlbench-answers.jsonl`，`scripts/da-remote:132`）；本工单约定 Full 的文件名（如 `livesqlbench-full-answers.jsonl`），写进 `docs/setup.md` 和最终回复的交接。答案没到时照 Lite 的做法生成"没有标准答案"的任务（`evals/livesqlbench.py` `gold_answer = false`），能冒烟、不能判分。可以先做 Lite，Full 留成同一工单的第二个提交。Full 的 600 个题号补进 167 冲榜清单的 `holdout`。`init-db.sh:15-36` 已有 22 个 `*_template` 的表顺序（推断是 Full 的库，`未确认`）。建之前主会话查服务器磁盘（Full 约 272 MB 数据，`docs/research/2026-11-23-livesqlbench.md:113`）。
7. **不外泄**：Full 是测试集，只看汇总。任何命令打印 Full 的结果时只出计数。

## Acceptance

- [ ] 第一步的统计脚本：单元测试用替身执行器（不连库）测分组和"只出计数"；主会话在服务器上跑出的计数贴进 Comments。
- [ ] 单元测试（只用公开字段的小样例，不连库、不调模型）：
  - 默认参数时生成的任务和改动前逐字节相同（`tests/acceptance/test_livesqlbench_tasks.py` 全部照旧通过）；
  - 打开管理题时，每道管理题一个任务，说明要一组修改语句写进 `/app/pred.json`，不含 `sol_sql`、`test_cases`、`external_knowledge` 的内容；`[metadata]` 有类别；
  - 管理题判分：替身执行器下，预测出错记 0；测试用例断言失败记 0；全部通过记 1；测试用例里的 `print` 和断言信息不出现在 `diagnostics.json` 和 stdout；
  - 查询题判分的现有测试全部照旧；
  - 报告：一个含两类题的假 job 出三行（查询、管理、合计），只有一类题时和今天的输出相同。
- [ ] `uv run pytest tests/acceptance -k livesqlbench -q` 通过。
- [ ] 本机用公开 HF 数据生成 Lite 270 道任务（管理题开），Harbor `Task()` 都能加载，贴命令和输出（$0）。
- [ ] 给主会话的服务器顺序写全：统计 → 重建镜像（如果改了）→ 重新生成 → `check` → oracle → 对拍；对拍要求：oracle 管理题接近全对（判错的逐题有类别），和上游逐题一致。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；本机生成与加载的命令和输出；统计脚本的本地测试输出；服务器顺序。主会话跑完后把统计计数、oracle 和对拍的汇总贴进 Comments。

## Stop conditions

- 查不到 Full 的公开数据（HF id、revision、dump 地址）：先交 Lite 部分，停下说明。
- 167 没合入、而本工单要往冲榜清单补 Full 题号：先交别的部分，停下说明。
- 默认参数下做不到现有任务逐字节不变，或要改 `tests/acceptance/`。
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
- 2026-11-29（主会话）：驱动、分类报分由本工单定；可改 `scripts/da-remote` 的 LiveSQLBench 几段；Full 公开数据由第一步查证；答案文件位置照 Lite（spec "主会话已定" 8、9、11、12）。
