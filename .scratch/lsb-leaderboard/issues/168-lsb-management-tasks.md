# 168 — LSB 冲榜：管理题的生成与判分、对拍、分类报分、Full 的数据准备（spec B）

Status: done
Blocked by: —
Spec: ../spec.md
Claimed by: claude (worktree 168-lsb-management)
Branch: worktree-168-lsb-management

## Goal

生成器能按需生成管理题（Lite 90 道；Full 189 道的数据到手后同一条路径），任务说明要的是一组修改语句；验证脚本照上游跑管理题的测试用例（测试用例用 psycopg2）；对拍脚本把管理题也算进 oracle 和与上游逐题对照；报告分查询、管理、合计三行。先交一个服务器上跑的统计步骤（`livesqlbench-parity stats`）：Lite 管理题的标准 SQL 里不能放进事务的语句有多少。服务器上的 `prepare` 生成 Lite 全部 270 道任务；数据准备分 `lite`、`full` 两个变体。默认行为（`generate_tasks` 只生成查询题、60/120 划分）不变。实现方式由主会话 2026-11-29 定（spec "主会话已定" 8、9、11、14、18）。

## Authority

- May edit：
  - `evals/livesqlbench.py`：`query_records`（`:151-152`）旁加管理题的选择、`instruction`（`:190-214`）加管理题的说明、`task_toml`（`:217-266`）、`write_task`（`:314-357`）、`generate_tasks`（`:360-411`）加可选参数，模块说明里题号前缀那句（`:9-12`，Context 6）；`compose` 一段归 167，不动；`inline_assets` 一路归 169 删，不动、不为 Full 扩展（Full 不生成 `tasks-inline`）；
  - `evals/livesqlbench_verifier.py`：加管理题的判分（照上游，见 Context 3）和 `diagnostics.json` 的 `category`；查询题的判分不变；可以放进复制来的上游辅助代码（或随任务放进 `tests/`）；
  - `evals/livesqlbench_server.py`：整个模块里 LiveSQLBench 数据准备的部分（`fetch`、`images`、`prepare`、`check`、`tasks`、`run_step`、`add_parser` 和模块常量），加 `lite`/`full` 两个数据变体（Context 6）；
  - `evals/livesqlbench_parity.py`：oracle 和对拍覆盖管理题，`passed()`、`oracle_category`、`scored_tasks`，新加 `stats` 一步（Context 1）；
  - `evals/report.py`、`evals/ablate.py` 的 `markdown`/`write_reports`（`evals/ablate.py:839-944`）：只限分类报分；
  - 167 建的冲榜清单 `evals/lsb-leaderboard.json`：只往 `dev` 补 90 道管理题的题号、往 `holdout` 补 Full 600 道的题号（spec "主会话已定" 14）；167 的清单测试跟着改：`dev` 正好 270（180 + 90），`holdout` 600、和 `dev` 不重叠（这是 167 的测试文件里唯一可以改的地方）；
  - `evals/livesqlbench_images/Dockerfile.main`：加 `psycopg2-binary==2.9.9`（Context 3）；`init-db.sh` 不改（22 个 Full 库的表顺序已有，审查 2026-11-29 对照过；要改就停下：它是复制来的上游文件，头部写着只改了别处，改了要同时改头部和 `NOTICE:135`）；
  - `scripts/da-remote`：只限 LiveSQLBench 的几段：变量（`:130-132`，加 Full 的目录和答案文件名）、`benchmarks` 的 LiveSQLBench 一段（`:504-536`，准备 Lite、Full 的数据、dump、镜像、题目）、`check` 的 LiveSQLBench 检查（`:301-315`）；`start` 不改（`livesqlbench-parity` 已经拿到写库凭据，`:581-588`）；`pull` 归 167，不动；
  - `tests/`（除 `tests/acceptance/`）；`NOTICE`（复制上游代码时登记）；`docs/setup.md`。
- Must not edit：`src/`、`skills/`、`evals/profiles/`、`evals/harbor_agent.py`、`evals/__main__.py`、`evals/manifest.json` 和 `evals/livesqlbench_databases.json`（旧清单不动，spec "主会话已定" 5）、`tests/acceptance/`、127 的契约（`evaluate` 的名字、参数、返回类型）、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：工单 agent 没有。统计、重建镜像、生成任务、oracle、对拍都由主会话在服务器上跑（push 后 `da-remote setup`、`benchmarks`、`start`）。
- Spend cap：$0（不调模型）。

## Context

1. **第一步：统计**（decisions.md 第 3 项第 3 条；spec "主会话已定" 18）。做成 `python -m evals livesqlbench-parity stats` 一步（`evals/livesqlbench_parity.py`，复用它起库容器的做法，`run_group`、`verifier_env` `:406-410`）。这样主会话用 `da-remote start <名> -- livesqlbench-parity stats --root ../da-benchmarks/livesqlbench --answers ../da-benchmarks/livesqlbench-answers.jsonl` 就能拿到写库凭据（`scripts/da-remote:581-588`），不用改 `start`。对 Lite 90 道管理题：
   - 数 `sol_sql` 里不能在事务里跑的语句：每题一个一次性库，`BEGIN` 后每条语句前 `SAVEPOINT`，出错就 `ROLLBACK TO SAVEPOINT`，记下 SQLSTATE 后继续，最后 `ROLLBACK`。不靠关键字表认定；按语句开头的关键字分组计数（`VACUUM`、`CREATE INDEX CONCURRENTLY`、`CREATE DATABASE`、`ALTER SYSTEM` 等）。按语句和按题各报计数：含 `25001`（active_sql_transaction）的题数、语句数，其他报错按 SQLSTATE 类别计数。
   - 数测试用例用到的上游辅助函数（`evaluation/src/evaluation.py:62-73` 的 `global_env` 那组名字）和连接方法（`conn.cursor`、`conn.commit` 等），另数测试用例原文里直接引用 `psycopg2` 的题数。只用来在 Comments 里记录，驱动已定（Context 3）。
   - 数测试用例里调用 `performance_compare_by_qep` 的题（上游的效率判定在测试用例里；`efficiency` 不是 Lite、Full 的 HF 字段，`run_evaluation_phase` 收了也不用，`evaluation.py:191-230`）。
   - 数没有测试用例的管理题（Context 3 的判法）。
   - 只打印计数，不打印 SQL、测试用例原文、题号（答案不外泄，旧 spec U7）。上游的 `execute_queries`（`db_utils.py:303`）调 `perform_query_on_postgresql_databases`，它每条语句后 `commit`（`:58`）；`SET statement_timeout`（`:53`）已在非自动提交的连接上开了事务，所以上游判分时这类语句本身也会失败。我们的 `PostgresExecute` 也一样（`evals/livesqlbench_verifier.py:459-466`），两边同样失败。统计结果由主会话贴进 Comments。
   - 170 要的权限计数（新角色在事务里跑 `sol_sql` 的成功、权限不足、`25001`，加 `tableowner` 分布）可以复用这一步的做法，由 170 加；本工单不做。
2. **生成器**：
   - 现在只为 `Query` 写任务（`evals/livesqlbench.py:151-152`）；验收测试钉死了默认行为（`tests/acceptance/test_livesqlbench_tasks.py:59-68`，`tests/acceptance/test_livesqlbench_split.py` 的 60/120）。新加一个可选参数（如 `categories`），默认只有 `Query`，CLI 加对应开关；`split` 不动。
   - 服务器上的 `prepare` 对 Lite 打开管理题，生成全部 270 道到 `ROOT/tasks`；`check`：`tasks` 期望 270，分别报查询、管理的任务数和有答案的数；`tasks-inline` 照旧 180（只有查询题；今天两者共用 `DEV_SIZE + HOLDOUT_SIZE` = 180，`evals/livesqlbench_server.py:438-447`），`tests/test_livesqlbench_inline.py:312` 跟着改。`fetch` 取全部类别所在库的资料；有管理题的库不在 `DATABASES` 里就停下说明。旧 `evals/manifest.json` 的 60/120 运行照旧可用（它只选查询题）。
   - 管理题的任务说明：库、题面、三份资料路径（同查询题），输出格式写明要的是一组修改语句（按顺序执行），写进 `/app/pred.json` 的 `predicted_sql`，格式和查询题相同（上游 `evaluator.py` 同样读 `predicted_sql` 列表）。不写 `sol_sql`、`test_cases`、`external_knowledge`。**不要求 agent 在库里执行这些修改**：170 合入前 agent 只有只读工具（`lsb_reader` 只读，`src/data_agent/agent.py:187` 的系统提示词），上游 `README_TASK.md` 让 agent 在库上试 SQL 的那句不照搬；不写解题方法（旧 spec U10），只写输出格式。
   - `task.toml`：查询题逐字节不变（`task_type = "query"`，`evals/livesqlbench.py:229`；验收测试钉了它，`tests/acceptance/test_livesqlbench_tasks.py:43`）；管理题 `task_type = "management"`，不为任何题加新键（`evals/harbor_agent.py` 不读 `task_type`，审查 2026-11-29 grep 过）。分类报分不读 `task.toml`（Context 5）。验证阶段的写库角色照旧只在 `[verifier.env]`（`:244-248`）。
   - `preprocess_sql` 照旧在库容器启动时跑（`write_task` 写 `db_init/preprocess.sql`）。`clean_up_sqls` 不执行：HF 字段名是 `clean_up_sqls`（`evals/livesqlbench.py:16`），上游 `evaluation.py:288` 读的是 `clean_up_sql`，在公开数据上从来不跑；上游 Harbor 一侧的 `evaluator.py` 也不跑，判完就删 process 库（`evaluator.py:221-234`）。
3. **判分**（照上游 `LiveSQLBench-CLI/adapters/livesqlbench/template/tests/evaluator.py` 和 `evaluation/src/`，@ `e15cd22`）：
   - 流程：从 `<库>_template` 新建 `<库>_process_1`（我们已有，`evals/livesqlbench_verifier.py:402-480` `PostgresExecute`）→ 跑 `preprocess_sql` → 跑预测的语句（出错记 0）→ 依次 `exec` 每个测试用例 → 全部通过才是 1。`evaluate_management` 先照 `evaluate`（`evals/livesqlbench_verifier.py:320-322`）：payload 没有 `sol_sql` 时不执行任何语句，记 0，diagnostics 写 `gold_answer: "missing"`、`outcome: "no_gold_answer"`（报告当作无分，`evals/report.py:408-415`；Full 答案到前的任务就是这样）。有 `sol_sql`、没有测试用例时照上游：预测执行成功记 1（`evaluation.py:209` 的 `and test_cases`；`evaluator.py:215-219`），diagnostics 记 `test_cases: 0`。超时和执行出错上游只是两个标记，都记 0。
   - 接缝：新加 `evaluate_management(payload, predicted_sql, session, out) -> int`。`session` 提供 `conn`、执行语句和测试用例要的辅助函数（真实现在 `PostgresExecute` 旁边，单元测试用替身）；`main` 按 `payload["category"]` 分派；`evaluate` 签名不变（127 的契约）。`Execute` 今天只返回 `Result`、没有连接（`:448-468`），所以管理题不走它。
   - `exec` 照上游：`"from datetime import date\n" + test_code + "\n__test_case_result__ = test_case(pred_sqls, sol_sqls, db_name, conn, **kwargs)"`，`global_env`（上游那组辅助函数）和 `local_env`（`conn`、`pred_sqls`、`sol_sqls`、`db_name`、`kwargs`）分开（`evaluation.py:56-116`、`:62-101`），stdout 重定向后丢弃。
   - 驱动（已定，spec "主会话已定" 18，不等统计）：管理题的测试用例照上游用 psycopg2。测试用例拿到的不只是 `conn`：辅助函数本身是 psycopg2 代码（`perform_query_on_postgresql_databases` 按 `db_name` 维护一个 psycopg2 连接池，`db_utils.py:16-92`；`execute_queries` 按 `psycopg2.errors.QueryCanceled`、`OperationalError`、`psycopg2.Error` 分类报错，`:306-328`；`performance_compare_by_qep` 捕获 `psycopg2.Error`，`test_utils.py:347`），测试用例也可能自己 `import psycopg2`。改写成 psycopg 3 会改报错类和行为，正是对拍要抓的。所以：`Dockerfile.main` 在 psycopg 3 旁边加 `psycopg2-binary==2.9.9`（上游 `LiveSQLBench-CLI/adapters/livesqlbench/template/environment/requirements.txt:1` 的版本）；查询题判分仍用 psycopg 3，行为不变。上游 `db_utils.py`、`test_utils.py`、`db_config.py`、`logger.py` 里测试用例要的部分原样复制进验证脚本（或随任务放进 `tests/`），`set_global_db_config` 用 `[verifier.env]` 的连接。`check` 的镜像探针（`evals/livesqlbench_server.py:427-435`）加 `import psycopg2`。改 `Dockerfile.main` 会改 `image_version`（`evals/livesqlbench.py:122-128`），所有镜像重建、任务重新生成，写进给主会话的服务器顺序；170 也改镜像，两次各自合入后由主会话各重建一次（spec "主会话已定" 6）。
   - 上游代码复制进来时保留 MIT 头（"Copyright (c) 2024 bird_sql"，根 `LICENSE`）和 Apache-2.0 头（`LiveSQLBench-CLI/`），登记 `NOTICE`。
   - 输出只有 reward 和不含答案的诊断（测试用例的 stdout、断言信息都不写出；上游会打印，`evaluation.py:89`、`:105-115`）。诊断里写公开字段 `category`（`Query`/`Management`，不是答案），供分类报分读（Context 5）。
   - 已知限制（写进 Comments，不在本工单范围）：验证阶段 agent 的 SQL 以 SUPERUSER `lsb_writer` 执行；查询题今天就这样，和上游（root）一致。
4. **对拍**（照工单 136，`evals/livesqlbench_parity.py`）：
   - oracle：每道管理题拿标准 SQL 当预测。通过线照上游 `passed()` 的口径：每道题我们和上游判得一样；我们判 0 的 gold 题，上游也判 0 且原因同类（如 `25001`），开发集逐题给出类别。`passed()`（`:680-687` 今天要求 oracle `right == of`，gold 里有 `25001` 语句时两边都判 0，按今天的写法必然不过）改成这个口径，并有单元测试。`oracle_category`（`:170-182`）加管理题的类别（`predicted_error`、`test_failed`、`test_error`）；上游标记 `"test_passed": ("Test case 1 passed.",)`（`:104`）只认第 1 个测试用例，改成按测试用例序号匹配。
   - 对拍：同一批答案上，上游评测器和我们的验证脚本逐题 reward 一致。上游 `evaluator.py:191-219` 在 try 里出异常（如连库失败）时按未设的标记算出 1，我们记 0（`SetupError`）；这类基础设施失败单独报出，不算不一致。上游一侧现有脚本已经在上游环境镜像里跑上游 `test.sh`+`evaluator.py`（`evals/livesqlbench_parity.py:1-24`、`:264-296`）。`scored_tasks`（`:321-333`）只比验证脚本和 `test.sh`；复制进 `tests/` 的上游辅助文件也要算进去。
   - `dev_set`（`:342-343`）按 `evals/manifest.json` 的 `dev` 判断哪些题号能报；改成按 167 的冲榜清单判断（Lite 270 都算 dev，Full 只出计数）；167 没合入时先照旧。
5. **分类报分**（spec "主会话已定" 18）：报告和 `ablation.md` 分查询、管理、合计三行（合计是榜单口径）。类别从 trial 自己读，不加 CLI 选项：`evals/report.py` 照 `no_gold_answer`（`:408-415`）的做法从 `trial.dir/verifier/diagnostics.json` 读 `category`；读不到的（基础设施错误、没有验证输出、168 之前生成的任务）按题号里的 `_M_` 兜底（Lite、Full 的管理题公开题号都是 `<库>_M_<n>`，审查 2026-11-29 查 HF datasets-server），兜底的数量报出来。`python -m evals report` 没有 `--tasks-dir`（`evals/__main__.py:131-137`），不加，不改 `evals/__main__.py`。data-eng-bench、DAB 的报告不变。172 用同一个读法。按类别配对比较（decisions.md 放开的规矩"没有某类题明显变差"）由主会话用按类别筛过的清单跑 `evals compare`，本工单不做。
6. **Full 的数据准备**（decisions.md 第 5 项第 6 条；spec "主会话已定" 11、18）：
   - 今天的数据准备只认 Lite：`prepare`、`check` 的库清单来自 `DATABASES` = `evals/livesqlbench_databases.json`（`evals/livesqlbench_server.py:380-382`、`:405`，只列 Lite，不许改）；`fetch` 只取查询题所在库的资料（`:101-116`，经 `query_databases` `:91-94`）；`DUMP_FILE_ID`（`:56`）、`EXPECTED_TABLES`/`EXPECTED_COLUMNS` 175/2286（`:59-60`，在 `:370-372` 检查）、`HF_URL`/`hf_url` 都是 Lite 的；Lite 和 Full 的公开文件都叫 `livesqlbench_data.jsonl`，都用 `ROOT/dump/archive` 和一个记下的 sha256（`:186-209`），共用一个 ROOT 会撞文件或 sha 不符。
   - 所以加 `lite`/`full` 两个变体，各有自己的 HF id、revision、dump 文件 id、期望表数列数和 ROOT（Lite 照旧 `../da-benchmarks/livesqlbench`；Full 用 `../da-benchmarks/livesqlbench-full`）。Full 的库清单从它的公开 JSONL 取（所有类别），不读 `evals/livesqlbench_databases.json`；Lite 照旧。`check` 的任务数按变体：Lite 270（Context 2），Full 600。
   - Full 的公开数据（审查 2026-11-29 查到，开工时用 HF API 再核对 revision）：HF 数据集 `birdsql/livesqlbench-base-full-v1`（上游 `README.md:41`、`:88`；`LiveSQLBench-CLI/README.md:54`），revision `e33469b1d1134dac377deda2643c0bda945cdfc9`（HF API，lastModified 2026-06-13），布局和 Lite 相同（`livesqlbench_data.jsonl`、`<db>/<db>_{column_meaning_base.json,kb.jsonl,schema.txt}`），22 个库和 `init-db.sh:15-36` 的 22 个 `*_template` 一致；dump 的 Google Drive id `1V9SFIWebi27JtaDUAScG1xE9ELbYcWLR`（上游 `README.md:172`）；期望 244 张表、2011 列（`README.md:208-213`）。Full 的记录多一个 `normal_query`、没有 `difficulty_tier`；上游的任务说明用 `query`（`adapter.py:413`），我们也用 `query`。
   - 题号前缀：`evals/livesqlbench.py:11-12` 说题号前 32 个字符互不相同（`da-remote pull` 按 `task[:32]` 认 trial）。Full 有两个库的题号做不到（`cold_chain_pharma_compliance`、`labor_certification_applications`：`lsb-` 加库名已有 32 或 36 个字符）。Full 只在 `holdout`，`pull` 对它只取汇总，所以只要求 Full 题号的 32 字符前缀不和任何 `dev` 题号的前缀相同（测试覆盖），并改 `:11-12` 的说明。
   - 答案文件由人放到服务器，位置照 Lite（`../da-benchmarks/` 下；Lite 是 `livesqlbench-answers.jsonl`，`scripts/da-remote:132`）；本工单约定 Full 的文件名（如 `livesqlbench-full-answers.jsonl`），写进 `docs/setup.md` 和最终回复的交接。答案没到时照 Lite 的做法生成"没有标准答案"的任务（`gold_answer = false`），能冒烟、不能判分。
   - 可以先做 Lite，Full 留成同一工单的第二个提交。Full 的 600 个题号补进 167 冲榜清单的 `holdout`。Full 不生成 `tasks-inline`。建之前主会话查服务器磁盘（Full 约 272 MB 数据，`docs/research/2026-11-23-livesqlbench.md:113`）。
   - 给 169：Full 数据到手后，统计 22 个库每个 `db_assets` 目录的总字节数（只出库名和字节数，资料是公开的），写进 Comments；有超过 102400 字节的，主会话在 E3 前决定 169 层里的上限。
7. **不外泄**：Full 是测试集，只看汇总。任何命令打印 Full 的结果时只出计数。
8. **审查**：只改 `evals/`（和 `scripts/da-remote` 的 LSB 几段），一道审查（`eng:code-review main`），不跑 `da-review`（decisions.md 放开的规矩，spec 工单表）。

## Acceptance

- [ ] 统计（`livesqlbench-parity stats`）：单元测试用替身执行器（不连库）测 savepoint 后继续、按语句和按题的分组、SQLSTATE 归类和"只出计数"；主会话在服务器上跑出的计数贴进 Comments。
- [ ] 单元测试（只用公开字段的小样例，不连库、不调模型）：
  - 默认参数时生成的任务和改动前逐字节相同（`tests/acceptance/test_livesqlbench_tasks.py` 全部照旧通过）；
  - 打开管理题时，每道管理题一个任务，说明要一组修改语句写进 `/app/pred.json`，不含 `sol_sql`、`test_cases`、`external_knowledge` 的内容，不要求在库里执行；管理题 `task_type = "management"`，查询题的 `task.toml` 没有新键；
  - 管理题判分（替身 `session`，经 `evaluate_management`）：预测出错记 0；测试用例断言失败记 0；全部通过记 1；没有测试用例且预测执行成功记 1；测试用例里的 `print` 和断言信息不出现在 `diagnostics.json` 和 stdout；`diagnostics.json` 有 `category`；
  - 没有 `sol_sql` 的管理题记 0、`gold_answer: "missing"`，不执行预测；
  - 查询题判分的现有测试照旧，只允许 diagnostics 断言（`tests/test_livesqlbench.py:255`、`:394`）多出 `category` 一个键；验证脚本的 import 白名单测试（`:441-452`）加 `psycopg2`；`Dockerfile.main` 的 `psycopg2-binary==2.9.9` 照上游，不和 `uv.lock` 的 2.9.13 对照（`:455-463` 只查 psycopg、json-repair；宿主单测跑在 2.9.13 上，写进 Comments）；psycopg2 只在管理题路径里延迟 import（宿主会 import 验证脚本，`evals/livesqlbench.py:56`）；
  - oracle：`passed()` 的新口径（两边都判 0 且原因同类时算一致）和 `oracle_category` 的管理题类别；
  - 报告：一个含两类题的假 job 出三行（查询、管理、合计），类别从 `diagnostics.json` 读，读不到时按 `_M_` 兜底并报兜底数；只有一类题时和今天的输出相同；
  - 数据变体：`lite`、`full` 各自的常量和 ROOT 不相同；Full 题号的 32 字符前缀不和 `dev` 的相同；冲榜清单补完后 `dev` 270 个（180 + 90）、`holdout` 600 个、互不重叠。
- [ ] `uv run pytest tests/acceptance -k livesqlbench -q` 通过。
- [ ] 本机用公开 HF 数据生成 Lite 270 道任务（管理题开），Harbor `Task()` 都能加载，贴命令和输出（$0）。
- [ ] 给主会话的服务器顺序写全：`da-remote setup` → `da-remote benchmarks`（重建镜像：`Dockerfile.main` 改了；重新生成 270 道）→ `da-remote check` → `livesqlbench-parity stats` → oracle → 对拍；对拍要求照 Context 4 的 `passed()` 口径。Full 一段另写（答案到手前后各一次），写明：Full 的 `ablate` 用 `--skip-smoke`（冒烟取 `dev[:1]`，是 Lite 题，`evals/ablate.py:1059-1063`）；答案没到时 `ablate` 拒绝 Full 留出题（`:1011-1020`）。
- [ ] `make check` 通过。
- [ ] 167 没合入时，下面四项不做，在最终回复列为"167 合入后补"，其余验收照常，Status 写 `in-review`：清单补题号、清单测试改 270/600、Full 前缀测试、`dev_set` 改读冲榜清单。主会话在 167 合入后在本分支 merge main，按"退回"补这四项。
- 新测试放新文件 `tests/test_lsb_management.py`；类别读取函数不放在 `no_gold_answer` 和 `check_dev_list` 之间；`docs/setup.md` 写自己的小节（和 167 并行，少冲突）。

## Evidence required

`make check` 输出；本机生成与加载的命令和输出；统计的本地测试输出；服务器顺序。主会话跑完后把统计计数、oracle 和对拍的汇总贴进 Comments。

## Stop conditions

- 开工时用 HF API 核对 Full 的公开数据（Context 6），和上面写的不一致：先交 Lite 部分，停下说明。
- 默认参数下做不到现有任务逐字节不变，或要改 `tests/acceptance/`、`evals/__main__.py`、`init-db.sh`。
- 一道审查修复两轮后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 2（退回 1 轮：补 167 合入后的四项，`b960329`、`8875b23`）
- Review rounds: 1 (`eng:code-review`; `da-review` not run, per Context 8)
- Model spend: $0
- Outcome: in-review, with 4 items to add after 167 merges

## Comments

- 2026-11-29（对齐会话建票）：依据 `../../livesqlbench/decisions.md` 第 2–5 项；spec 见 `../spec.md`。
- 2026-11-29（主会话）：驱动、分类报分由本工单定；可改 `scripts/da-remote` 的 LiveSQLBench 几段；Full 公开数据由第一步查证；答案文件位置照 Lite（spec "主会话已定" 8、9、11、12）。
- 2026-11-29（主会话，审查之后）：照审查改（spec "主会话已定" 14、18）：统计做成 `livesqlbench-parity stats`（拿得到写库凭据），每条语句一个 savepoint；驱动定为测试用例用 psycopg2（`psycopg2-binary==2.9.9` 现在就加进 `Dockerfile.main`），不再等统计；类别写进 `diagnostics.json`、`_M_` 兜底，不加 `--tasks-dir`；`lite`/`full` 两个变体各自 ROOT；`task_type` 键不变，只在管理题设 `"management"`；判分接缝 `evaluate_management`；写进上游事实（`clean_up_sqls` 不跑、没有测试用例记 1、`efficiency` 不参与）；oracle 通过线改成上游 `passed()` 口径；`prepare` 生成全部 270；Full 题号前缀冲突的处理；Full 公开数据写进 Context 6，去掉 `未确认`；管理题说明不要求执行写；一道审查。管理题 90 个题号由本工单补进冲榜清单 `dev`。原第 5 行的"主会话已定"头部行挪进 Comments（模板里没有这一行）。
- 2026-11-29（主会话，派工前审查）：照只读子 agent 审查改：没有 `sol_sql` 的管理题照 `evaluate` 记 0（否则 Full 答案到前的任务会判 1）；和 167 并行时不再停下，四项清单相关的验收列为"167 合入后补"，Status 写 `in-review`；现有查询判分测试只允许多 `category` 键，import 白名单加 `psycopg2`，2.9.9 不对 uv.lock；`check` 的 `tasks-inline` 照旧 180；`fetch` 取全部类别的库；上游 try 内异常判 1 的情形单独报；Full 用 `--skip-smoke`、答案没到时 ablate 拒绝 Full 写进服务器顺序；新测试放 `tests/test_lsb_management.py`。
- 2026-11-29（工单 agent，第 1 次）：
  - **Ticket title:** 168 — LSB 冲榜：管理题的生成与判分、对拍、分类报分、Full 的数据准备（spec B）. Branch `worktree-168-lsb-management`.
  - **Full public data, checked with the HF API on 2026-11-29:** it matches Context 6, so the stop condition does not apply.
    - `birdsql/livesqlbench-base-full-v1` sha is `e33469b1d1134dac377deda2643c0bda945cdfc9` (lastModified 2026-06-13).
    - 70 files, laid out like Lite: 22 databases, which are the 22 `*_template` in `init-db.sh`.
    - 600 records: 411 Query and 189 Management.
    - No database name is shared with Lite.
    - The record fields include `normal_query` and have no `difficulty_tier`.
  - **Local real run ($0):**
    - `livesqlbench fetch --data /tmp/lsb168/lite-data` → `data: 55 file(s) fetched`.
    - `LSB_PG_WRITE_PASSWORD=<dummy> livesqlbench tasks --public …/livesqlbench_data.jsonl --answers <empty> --db-assets … --out /tmp/lsb168/lite-tasks --management` →
      - `tasks: 270 … 0 with a gold answer`
      - `tasks: query 180 (0 with a gold answer), management 90 (0 with a gold answer)`
    - Loading all 270 with Harbor `Task()` gives `{'query': 180, 'management': 90}`.
    - No management database is outside `DATABASES`.
    - The 32-character prefixes of the Lite ids are all distinct (the longest id is 19 characters).
  - **Tests:**
    - `uv run pytest tests/acceptance -k livesqlbench -q` → 58 passed.
    - New tests are in `tests/test_lsb_management.py` (49). They cover the stats savepoint loop, grouping and SQLSTATE classes on a stand-in executor, and that only counts are printed.
    - Host tests run on psycopg2 2.9.13 from `uv.lock`. The image pins 2.9.9, as upstream does.
  - **For 169:** the HF API file sizes of Full's `db_assets` per database. None is over 102400 bytes; the largest is exchange_traded_funds at 80533. These are HF figures, not measured on the server.
  - **Review (`eng:code-review main`, one round of fixes):**
    - Fixed:
      - `infra_failed` covered too much. It now applies only when our side had a `SetupError` (new `setup_error` field in the diagnostics) and upstream logged `unexpected_exception`.
      - `same_reason` returned true for categories it did not map. It now returns false for them, and a management `predicted_error` only matches when upstream started no test case.
      - `stats` rejected the ticket's own `--answers` argument. It now accepts it and exits 1 if any management answer has no measured task.
      - `da-remote benchmarks` made Lite depend on Full. Full is now prepared and checked only once its ROOT directory exists.
      - `TRUNCATE <table>` printed the table name. It now prints just `TRUNCATE`.
      - The process database leaked if the clone was made but the connection failed. It is now dropped.
      - Dead fields `Ran.timed_out` and `Variant.root`/`answers` are removed.
    - Not fixed, judgement-call smells:
      - Category strings are repeated in several modules. The verifier must stay standalone, and `task_type` and the `_M_` fallback are separate contracts.
      - The `v or variant()` default is repeated so the Lite constants can be monkeypatched.
      - `Host` and `Harness` overlap. `Harness` needs the upstream fields; `stats` does not.
      - `inspect.getsource` is used to build the probe. It is the only way to keep the savepoint loop both unit-testable on the host and runnable in the repo-less image, and a test now executes the shipped text.
      - `PostgresManagement` uses `PostgresExecute`'s clone and drop methods, to reuse one cloning path.
  - **Where this differs from the ticket:**
    - Full is prepared and checked only once its ROOT exists. The main session checks disk, then runs `da-remote exec -- mkdir -p ../da-benchmarks/livesqlbench-full`.
    - Each ROOT gets a `variant.txt` marker, and `prepare` refuses a ROOT that holds the other variant.
    - `infra_failed` is narrowed as described above.
    - The upstream test-case markers are matched by number (`tests_passed_k_of_n`, `test_passed` only when all pass). A new `active_sql_transaction` marker matches "cannot run inside a transaction block".
  - **Known limitations:**
    - During verification the agent's SQL runs as the SUPERUSER `lsb_writer`, the same as query tasks today and as upstream (root).
    - In parity runs, both evaluators share one database container per group. If roles or other cluster-level state appear (`CREATE ROLE`/`USER` in the stats kinds), or a gold scores 1 on our side and 0 upstream with `execution_error`, suspect that first.
    - Until 167 merges, `dev_set` treats all 90 management ids as holdout. They appear only as counts, `--task` refuses them, and per-task oracle classes arrive with the `dev_set` follow-up.
  - **Server order:**
    - **Lite:**
      1. Push.
      2. `da-remote setup <commit>`
      3. `da-remote benchmarks`. `Dockerfile.main` changed, so the image tag changes, every image is rebuilt and all 270 tasks are regenerated.
      4. `da-remote check`. Expect `tasks: 270 … query 180 …, management 90 …`, `tasks-inline` at 180, and `imports psycopg, psycopg2 and json_repair`.
      5. `da-remote start lsb-stats -- livesqlbench-parity stats --root ../da-benchmarks/livesqlbench --answers ../da-benchmarks/livesqlbench-answers.jsonl`. Paste the counts here.
      6. `livesqlbench-parity run` (oracle and parity). It passes on upstream's `passed()` measure: every case agrees, and every gold our side scores 0 also scores 0 upstream for the same reason (`oracle.other_reason == 0`). `infra_failed` cases are reported separately.
      7. 170 also changes the image, so rebuild once after each of the two merges.
    - **Full, before its answers arrive:**
      1. Check disk (about 272 MB of data, plus the dump and 22 images).
      2. `mkdir` the ROOT.
      3. `da-remote benchmarks` → 600 tasks with `gold_answer = false`.
      4. `da-remote check` shows the `LiveSQLBench Full` lines.
      5. Smoke runs only. `ablate --split holdout` refuses Full.
    - **Full, after a human puts the answers at `../da-benchmarks/livesqlbench-full-answers.jsonl`:**
      1. Rerun `benchmarks`, then `check`.
      2. Run Full's `ablate` with `--skip-smoke`: its smoke test takes `dev[:1]`, which is a Lite task.
      3. Every command prints Full results as counts only.
  - **To do after 167 merges:**
    - Add the 90 management ids to the leaderboard manifest's `dev` and the 600 Full ids to its `holdout`.
    - Change the manifest test to 270 / 600 with no overlap.
    - Add the Full 32-character prefix test against `dev`. Full ids do collide among themselves; Lite ids cannot collide with them because no database name is shared.
    - Make `dev_set` read the leaderboard manifest.
- 2026-11-29（主会话）：退回：167 已合入（#171，`4b76bea`），主会话已在本分支 merge main。补上一条 Comment 末尾"To do after 167 merges"的四项（清单 `dev` 补 90 道管理题、`holdout` 补 Full 600 道；清单测试改 270/600 不重叠；Full 32 字符前缀不和 `dev` 相同的测试；`dev_set` 改读冲榜清单），其余不动；`make check` 过后提交，只跑 `eng:code-review main` 看这几项的 diff。
- 2026-11-29（工单 agent，退回第 1 轮）：
  - **What was done (only the four items):**
    1. `evals/lsb-leaderboard.json`: `dev` grows from 180 to 270. The 90 Lite management ids are appended after the original 180, in public-file order, and the original 180 are unchanged. `holdout` now holds Full's 600 ids in file order.
       - The ids come from the public data files. The Full file was re-downloaded from HF `birdsql/livesqlbench-base-full-v1@e33469b1…` (the pinned `FULL_REVISION`); its sha256 `4e7ae0ee…fc60a` matches the earlier local copy.
    2. 167's manifest test (`tests/test_ablate_layers.py:444`): `dev` is 270, of which 90 contain `_M_`; `holdout` is 600; the two don't overlap; the 32-character prefixes within `dev` are all distinct. That function is the only change in the file.
    3. New `test_no_full_task_shares_its_first_32_characters_with_a_dev_task` in `tests/test_lsb_management.py`.
    4. `dev_set` (`evals/livesqlbench_parity.py:406`) now reads the leaderboard manifest through `report.LEADERBOARD_MANIFEST`. New test `test_parity_takes_its_dev_set_from_the_leaderboard_manifest` failed before the change and passes after.
  - **Checks:**
    - `make check` exit 0: ruff passed; basedpyright 0 errors; pytest 4478 passed, 3 skipped; web 511 passed.
    - A script checked the manifest: `dev` 270 / `holdout` 600, no overlap; `dev` matches the Lite public ids and the `_M_` ids are exactly the 90 Management records; no Full prefix matches a `dev` prefix.
  - **Review (`eng:code-review main`, only this round's diff, one round of fixes):**
    - Fixed:
      - The prefix test had gone into 167's test file. Authority says that file may only change the manifest test, so it moved to `tests/test_lsb_management.py`.
      - `dev_set` and the new tests now share `report.LEADERBOARD_MANIFEST` instead of repeating the path. Importing it causes no cycle.
      - The `dev_set` docstring no longer hardcodes a count or credits 167.
      - `docs/setup.md` (the leaderboard manifest paragraph) said "由工单 168 补"; it now says `dev` 270 / `holdout` 600 and that parity reads it.
    - Not fixed:
      - `dev_set` doesn't use `report`'s validated reader, `task_ids`. That is a nested helper inside `check_dev_list`, and reusing it means a refactor outside this round's scope.
      - The new test's extra disjointness assertion was dropped, because the manifest test already covers it.
  - **Known limitation now resolved:** the earlier "until 167 merges, `dev_set` treats all 90 management ids as holdout" no longer applies.
  - **Spec review, callers checked:**
    - `check_dev_list` still refuses Full ids in a `dev` list.
    - Parity only counts Full tasks.
    - `ablate`'s smoke task `dev[:1]` is still `lsb-alien_1`, so Full still needs `--skip-smoke`.
  - **Server order:** unchanged from the previous Comment. On the server, parity's oracle and comparison now cover all 90 management tasks, and `--task` accepts management ids.
- 2026-11-29（主会话）：PR #173 CI 绿，squash 合并为 `f0e18d5`；done。服务器上的 setup → benchmarks → check → stats → oracle/对拍由主会话派子 agent 接着跑，计数和汇总贴在下面；对拍不过另开修复工单。
- 2026-11-29（主会话，服务器验证，`f0e18d5`，子 agent 经 `da-remote` 跑，$0）：
  - `setup f0e18d5` 过；`benchmarks`：18 个库镜像和 `da-lsb-main` 重建为 `ae9b0990638c`；175 张表 2286 列（同上游）；tasks 270（query 180 / 180 有答案，management 90 / 90 有答案），tasks-inline 180；Full 未准备（ROOT 不存在）。
  - `check`：0 失败；`da-lsb-main:ae9b0990638c imports psycopg, psycopg2 and json_repair`。
  - `stats`（原样）：90 道管理题都有答案、都测到；gold 语句 90 条，不能进事务（25001）0 条 0 题；按语句开头：ALTER TABLE 15、BEGIN 2、CREATE FUNCTION 17、CREATE INDEX 3、CREATE MATERIALIZED VIEW 6、CREATE PROCEDURE 1、CREATE TABLE 11、CREATE TYPE 2、CREATE VIEW 9、DELETE 4、DO 1、SET 2、UPDATE 11、WITH 6（都 0 个 25001）；preprocess 失败 0；测试用例用的上游辅助函数 `execute_queries` 90 题、`pred_query_result` 22 题；`conn` 方法 0；直接提 psycopg2 0 题；调 `performance_compare_by_qep` 0；没有测试用例 0。
  - oracle + 对拍（`livesqlbench-parity run`，`runs/lsb-parity-168`，exit 0）：oracle 264/270 判 1，没判 1 的 6 道（empty_result 5、execution_error 1）上游也判 0 且原因同类，0 道不同类；对拍 gold SQL 270/270 一致；scratch 已删。照 `passed()` 口径通过。
- 2026-11-30（主会话）：上游 issue #14 报告 Full 的管理题 `insider_trading_M_7` 测试用例为空。照上游"没有测试用例记 1"处理即可，判分器不用特殊处理；在对拍和报分里把这类题单独列出个数。
