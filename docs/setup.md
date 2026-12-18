# 资源与环境准备

开工前一次性准备。依据：ADR-0001 Update、ADR-0006、ADR-0007。2026-10-07 本机检查结果见末尾。

用 Docker Compose 在一台机器上部署（cloud 模式）见 [docs/deploy.md](deploy.md)。

## 现在就要（开工前）

| # | 资源 | 说明 | 状态 |
|---|---|---|---|
| 1 | DeepSeek API key，充值约 $20 | platform.deepseek.com。一期上限暂定 $300、推算约 $250（未实测，见 `docs/plan.md` 第 7 节） | ☑ 人已填（2026-10-15）；工单 03 的真实运行用它跑通（2026-10-16） |
| 2 | Anthropic API key，充值约 $20（可选） | 只用于工单 09 的 5 题 Sonnet 5.5 对照（约 $7）；不跑 Claude 全量 | ☐ |
| 3 | x86_64 Linux 服务器 | Docker、uv、git、git-lfs；Mac 能 SSH 免密登录。台数和大小按工单 09 实测的单题峰值内存定（见 `docs/plan.md` 第 7 节"服务器与并发"）；20 GB 空闲磁盘（题目约 11 MB，DAB 数据约 13 GB，其余是镜像） | ◐ 别名 `da-server`：6 核 / 7 GB / 98 GB，SSH、Docker、uv、git、git-lfs、rsync、env 文件都通，按 plan §7 口径并发 3（`da-remote check`，2026-10-20）。这台不能升配。仓库经只读 deploy key（SSH）clone 到服务器，`da-remote setup → push → start → status → pull` 1 题冒烟跑通（2026-10-20） |
| 4 | Mac 上的 colima 运行中（Docker 运行时；数据在外接盘 sd710） | 开发期跑测试用数据库和单题 | ☑ `m1-kind` 运行中，`docker` context 已切到 `colima-m1-kind`（2026-10-16，`docker info` 通） |
| 5 | 私有 GitHub 仓库作为 remote | 代码从 Mac 同步到服务器靠它；一期跑通前保持私有，之后转公开 | ☑ `github.com/kevinWangSheng/data-agent`（2026-10-12） |

服务器只经 `da-remote` 访问（用法见脚本头注释）：`setup [<commit>]` 拉仓库到指定 commit 并 `uv sync`；`push <name>` 把本机 `runs/<name>/`（如临时 manifest、题目副本）传上去；`start <name> -- <evals 子命令与参数>` 后台跑评测，日志在服务器 `runs/<name>/run.log`，评测的 `--out` 用 `runs/<name>`；`status [<name>]` 看状态、日志末尾和花费；`pull <name>` 取回本机 `runs/<name>/`；`ablate` 的 run 默认只取回汇总（`reports/`、`run.log`、控制文件），逐题 trial 与 Harbor 日志留在服务器（ADR-0004）；只有按服务器仓库的 `evals/manifest.json` 核对、每个 job（含预检的冒烟 job）的题和每个 trial 的题都在 dev 列表里时才整份取回（ADR-0008，供人读轨迹），判断不了的照旧只取汇总（LSB 冲榜运行按运行记录里的清单判断，见下文“LSB 冲榜”一节）。`exec -- <命令> [<参数>]` 在服务器仓库目录下跑一条命令（参数原样传，不经 shell；要管道就 `bash -c`），stdin 关闭，stderr 并进 stdout，输出同样遮掉地址（只遮地址），退出码原样返回（ssh 本身连不上也是 255）；查状态、看日志、一次性检查都用它，不直接 ssh。它不放宽别的规矩：不读 env 文件等密钥，不看留出集逐题细节（ADR-0004）。

开发集运行不再借临时 manifest：`ablate --split dev` 跑真 manifest 的开发集，`--task <题>` 可重复、只跑其中几题（例：`start dev-4 -- ablate --tasks-dir ../da-benchmarks/data-eng-bench/tasks --manifest evals/manifest.json --out runs/dev-4 --budget 5 --split dev --task <题> --trials 1 --config full`）。报告目录里每个配置另有 `diverge/<配置>/`：与 full 的逐题配对分歧和每题过程指标；两个现成 job 也可直接比：`python -m evals diverge --baseline <job> --candidate <job> --manifest evals/manifest.json --out <目录>`（只列开发集题，其他题只计数）。

两个榜单由 `da-remote benchmarks` 备好（可重复跑，已就绪的步骤跳过），全放在服务器仓库旁的 `da-benchmarks/`：

- `data-eng-bench/`（钉 `a3278ad`）：评测用 `--tasks-dir ../da-benchmarks/data-eng-bench/tasks`（路径相对服务器仓库，`start` 在那里跑）。agent 依赖的 wheel 缓存（`~/.cache/data-agent/wheels`，工单 20）不用手动预热：`ablate` 在第一个 Harbor job 前按题目镜像的平台自动填好，日志里是 `wheels:` 开头的行；填不上就在花钱前退出 2。
- `DataAgentBench/`（钉 `6ad9d68`，无许可证，只在服务器 clone）：数据由 DAB 自带的 `download.sh` 从 Hugging Face 取并按 `dataset_manifest.tsv` 校验 sha256（每次 `benchmarks` 都全量校验，13 GB 约 75 秒；日志 `da-benchmarks/download.log`）。DAB 这个 clone 里 git-lfs 的 filter 设成不做事（只改该 clone 的 `.git/config`）：否则 `evals/dab.py` 记 DAB commit 时的 `git diff` 会把 13 GB 数据读进内存过 LFS 过滤，7 GB 的机器扛不住；数据改由 `dab.py` 按清单核对；评测用 `--dab-root ../da-benchmarks/DataAgentBench`。
- 镜像 `python-data:3.12`（DAB 的 Dockerfile，`execute_python` 用）。
- 容器 `da-dab-postgres`（`postgres:17`，127.0.0.1:15432）与 `da-dab-mongo`（`mongo:8`，127.0.0.1:37017，WiredTiger 缓存 0.5 GB）；数据卷 `da-dab-pgdata`、`da-dab-mongodata`，删掉容器和卷即可重来。DAB 装库要调 `psql` 和 `mongorestore`，服务器不装系统包，所以 `da-benchmarks/bin/` 里的同名包装脚本经 `docker exec` 在容器里跑它们（两个容器只读挂载 DAB 目录，路径与宿主机相同）。装库由 `evals/dab.py` 在每次会话开始前做、结束后删（同一时间只装着一个数据集），用时记在 trace 的 `dab_load` 事件里；装失败记 `infra_error`，不起会话。DAB 的工具服务器只连已装好的库：imdb 的 1.6 GB dump 装得比 SDK 等 MCP 服务器启动的约 30 秒久（工单 23）。
- 连接设置（`PG_*`、`MONGO_URI`、`PG_CLIENT` 和 `bin/` 的 PATH）写在服务器 `~/.config/data-agent/dab.env`（600，密码随机生成、不打印）；`start <name> -- dab ...` 会额外读它，并用 `--with-requirements evals/dab-requirements.txt` 跑。删了 `dab.env` 而保留 Postgres 数据卷会对不上密码，要连卷一起删。
- 查询超时（工单 36）：DAB 路径上每条查询（`query_database`、`list_tables`）最多跑 150 秒，和网关同一个 `TIMEOUT_SECONDS`；超时后 agent 收到和网关一样的错误 `Query timed out after 150s`，同一个库的下一条查询照常执行。DAB 每次查询都新开连接，`evals/dab_server.py` 启动时把 DAB 各库模块里的驱动名换成我们的包装（不改 DAB clone）。各库的停止方式：Postgres 在连接参数 `options` 里加 `-c statement_timeout`（保留 DAB 自己的只读选项），由服务端取消；MongoDB 给客户端 `timeoutMS`，pymongo 把它作为每次操作的 `maxTimeMS` 发给服务端；SQLite 和 DuckDB 在本进程里跑，由计时器对本次查询开的连接调 `interrupt()`。`--query-timeout` 只给测试调小。
- 数据库事实（工单 37）：Postgres、DuckDB 库上，`list_tables` 每张表多给 `rows_estimate`（取不到写 `"unknown"`，视图不给），另有 `describe_table(db_name, table)`、`explain_query(db_name, sql)`，超时报错附计划和索引，内容同下面"数据库事实工具"。所有配置都带，不受层开关控制。这些 SQL 都先过 `governed()`，再交给 DAB 的 `QueryDBTool.exec`；SQLite、MongoDB 行为不变，对它们调两个新工具返回可读错误。

数据库事实工具（工单 37，ADR-0003 Update 2026-11-02）：数据库自己报出的事实属于基础工具层，所有配置（含 `baseline`、`no-context`）都有，只做 Postgres 和 DuckDB。取数代码在 `src/data_agent/db_facts.py`，所用 SQL 都是普通 SELECT，经只读网关执行。

- `list_tables`：每张表带行数估计 `~N rows`。Postgres 取 `pg_stat_user_tables.n_live_tup`，为 0 时取 `pg_class.reltuples`，都没有写 `rows unknown`；DuckDB 取 `duckdb_tables().estimated_size`。视图不带。
- `describe_table(table)`：列（类型、可空）、声明的主键和外键（数据库自己的定义文本）、索引定义、行数估计。Postgres 每列再带 `pg_stats` 的 `n_distinct`、`null_frac`；表在 `pg_stats` 里没有统计时写 `Column statistics: none in pg_stats for this table`，不现场扫表。DuckDB 的 `duckdb_indexes()` 只列 `CREATE INDEX` 建的索引，主键背后的索引以主键的形式出现。
- `explain_query(sql)`：SQL 先过网关同一套检查（含行数上限），再在前面加 `EXPLAIN` 执行，不带 `ANALYZE`；在网关的只读连接和超时下跑，照原样返回数据库的计划文本。传入 `EXPLAIN ...` 本身会被网关拦下。
- `query_database` 超时：报错是 `Query timed out after 150s`，空一行后是 `Plan (EXPLAIN, without running the query):` 和计划文本，再是 `Indexes on the tables this query reads (from pg_indexes):`（DuckDB 为 `duckdb_indexes()`），每张涉及的表一行或多行 `表: 索引定义`，没有索引写 `none`（表名用 sqlglot 从 SQL 里取，跳过 CTE 和表函数）。`EXPLAIN` 本身失败时只附 `EXPLAIN failed: 原因`。MCP 框架会在报错前加 `Error executing tool query_database: `。
- `hydrate`（上下文层）在原有输出上，每列加 `, nullable` 或 `, not null`，末尾加 `Keys:`、`Indexes:` 两段，和 `describe_table` 共用取数代码；行数仍是精确的 `count(*)`。

DAB 算分（工单 35）：`uv run --with-requirements evals/dab-requirements.txt python -m evals dab-score OUT --dab-root ../da-benchmarks/DataAgentBench [--baseline OUT_BASE] [--runs N] [--all-queries] [--strict] [--report PATH] [--seed 0] [--n-boot 10000]`。

- 判分用 DAB clone 里的 `common_scaffold/validate/validate.py`（按路径 import，不复制）：空答案判错，否则跑该题目录下的 `validate.py`。某题的验证器报错或返回的不是 `(bool, reason)`，就退出 2 并点名那道题，不当作答错。
- 口径是 DAB 的 Pass@1：每题通过率 = 通过的运行数 ÷ 应有运行数；每个数据集取各题平均；再对数据集取平均。默认只算输出里出现的题，并在 stderr 和报告的 `coverage` 里写明覆盖了 clone 里多少题；这样算出的分数不能和榜单比。`--all-queries` 按榜单规矩把 clone 里每道题都算进来，没跑的题按 0 算（每题应有 `--runs` 次，不给时取输出里跑得最多的那道题的次数）。
- 应有运行：输出里的 `run<k>/` 目录和 submission 条目；给了 `--runs N` 时，再加上每道出现过的题的 run 0..N-1。没有答案的运行（基础设施报错不进 submission）列在 stderr，默认按 0 算；`--strict` 下退出 2、不写报告，重跑后再算。
- 给 `--baseline` 时做配对 bootstrap（候选减 baseline，百分点，95% 百分位区间，区间不含 0 才算显著）：在每个数据集内对题有放回重抽，每次重抽都含所有数据集。两份输出覆盖的 (数据集, 题) 不一致就退出 2，只报不一致的个数。DAB 上的比较是 `no-context` 对 `baseline`（DAB 的工具服务器没有上下文工具）。
- 输出：终端汇总（Pass@1、各数据集、各题通过数），加一份 JSON 报告（默认 `OUT/dab_score.json`）。
- 规定：DAB 只有一套题，没有开发集和留出集之分。逐题结果只用来排查基础设施问题，不能用来改 Skill（ADR-0005）。

`da-remote check` 也报这些就绪项：两个 clone 的 commit、题目数、DAB 数据大小与清单一致（只比大小，快；sha256 由 `benchmarks` 校验）、镜像、`dab.env`、两个数据库从宿主机可连；以及模型账户余额（`python -m evals.balance`，DeepSeek 的 `GET /user/balance`：报数额和 DeepSeek 说的能否付费，key 只进请求头、不打印；CNY 按 7.3 折成美元，偏保守）。

两种花费口径（工单 34）：

- 高峰价花费：事件文件结果事件里的 `cost_usd`，按 `PRICES`（deepseek-flash 的高峰价）算。用途是单次运行的上限 `max_budget_usd`，不随时段变，agent 行为白天夜里一样。报告里的 `cost_usd` 列仍是它。
- 实际价花费：接近账户实际扣费。DeepSeek 闲时（高峰是周一至周五 UTC 01:00–04:00、06:00–10:00，其余都是闲时）每项单价减半。一次运行按事件文件第一条事件的 `ts` 定时段；`cost_basis` 是 `price_table`、模型是 DeepSeek 的闲时运行算 `cost_usd × 0.5`，其他情况（SDK 口径、别的模型、缺 `ts`）算 `cost_usd`。中国法定节假日不单独处理，按高峰算，宁可多算。用途：`evals spend` 的 80% 护栏、`ablate` 开跑前余额检查里的"已花的"、`evals dab` 的 `--budget`，以及报告里的 `billed_cost_usd` 列（开发集和留出集都有；开发集的 `trials.json` 每行也有）。
- `evals spend` 两个合计都打印，并给出闲时、高峰、时段未知的事件文件数。

`ablate` 的预检与快速失败（ADR-0008，工单 27）：

- 每次调用先在 `--out` 下写运行记录 `records/<UTC 时间>.json`：开始时间、benchmark commit（`--tasks-dir` 所在 clone 的 HEAD，有改动带 `-dirty`）、机器标签（环境变量 `DATA_AGENT_MACHINE`；`da-remote start` 设成 SSH 主机别名，env 文件可覆盖；本机跑要自己设，如 `mac-colima`）、代码 commit、模型。`--out` 下已有 job 时，benchmark commit 或机器标签和最近一份记录不同（或 benchmark 有改动、不在 git 里、没设机器标签、没有记录）就停（exit 2），不写新记录、不续跑也不复用；换了 benchmark 或机器就换一个 `--out`。
- 要起第一个 job 前做预检，任何一项不过就退出 2、不起正式 job：余额要够 `--budget` 减去已花的（按实际价花费）；每个配置在 manifest 开发集第 1 题上冒烟 1 次（`smoke/<UTC 时间>/<config>/`，日志 `logs/smoke-<config>.log`），要有 reward、无报错、事件文件有 version 头；再对冒烟结果跑 scrub。续跑已冒烟过的批次加 `--skip-smoke`（余额照查）。没有 job 要跑时不预检。
- 预检里的轻量 readiness（工单 02，`evals/readiness.py`；ADR-0008 Update 2026-11-07）。花费有界：不调模型、不多起 Harbor，只有 1 次 `docker info`（最多 30 秒）、最多 1 次查磁盘，加上读每配置那 1 个已有的冒烟 trial。
  - 阻断（退出 2，一个 job 都不起）：`--agent-kwarg agent_timeout_sec=` 不大于 agent 的 150 秒自停余量；`docker info` 失败或无响应；Docker 内存 < 并发 trial 数 × 1762 MiB；Docker data root 在本机时剩余磁盘 < 并发 trial 数 × 4 GiB（Colima 的 data root 在虚拟机里，不测磁盘）。并发数取 `--n-concurrent`、job config、续跑 job 保存的 `n_concurrent_trials` 里最大的，不超过 job 的 trial 数。
  - 告警（不阻断）：冒烟 trial 截止自停、工具语句超时、全量重派、prompt cache 命中率 < 50%。写进 `OUT/readiness/<UTC 时间>.json`，`ablation.md` 的 "Readiness" 一行列出。冒烟只跑开发集第 1 题，任务特有的长尾看不到。加 `--skip-smoke` 续跑时不冒烟，这四项告警这次不查、也不重读之前的冒烟 trial；`ablation.md` 里只有之前那次预检记下的告警。
- 跑的过程中每 10 秒看一次新完成的 trial：出现 `ApiUsageLimitError`（账户额度或余额用完）或配置错误立即停；连续 `--fail-fast N`（默认 5）个基础设施报错也停。停 Harbor 用它自己的方式（SIGTERM，它会取消 trial、清容器），300 秒不退才 SIGKILL，只对本次启动的那个进程。都是退出 2。`ApiUsageLimitError` 算基础设施报错（`evals report` 不记 0 分）：充值后用同一 `--out` 重跑，这些 trial 会被重跑。
- 续跑边界（工单 03）：同一 `--out` 再跑时，已完成的 job 直接复用；有中断（没有 `result.json`）或基础设施报错 trial 的 job 用 `harbor job resume` 只补缺的。被删的 trial 先把事件文件**移到** `OUT/dropped/<config>/`（有 `result.json` 的另复制一份过去，供 `evals accept` 和 infra 闸门认出它）：不计分，花费仍由 `evals spend`、余额检查和 80% 护栏记一次，替补 trial 跑完也不会重复计。逻辑失败（答错、agent 用完时间）是结果，job 视为完成，不自动重跑。checkout 有改动、代码 commit 或 Skill 版本与 job 里已有结果的 trial 的 version 头不同、benchmark commit 或机器与最近的运行记录不同、`--model`/split/题目/`--agent-kwarg` 与 `OUT/request.json` 不同，都拒绝复用和续跑，换一个 `--out`。已知限制：job 里一个带 `result.json` 的 trial 都没有时（第一批 trial 还没跑完就中断），没有 version 头可比，代码 commit 和 Skill 版本**不查**，会在当前 checkout 上续跑；所以改了代码以后一律换新的 `--out`，不要指望续跑替你拦。

合并分段结果与选配置（工单 04，ADR-0008 Update 2026-11-07）：

- 同一配置分几个 OUT 跑的 job 合起来出报告：`uv run python -m evals report OUT1/jobs/full OUT2/jobs/full --manifest evals/manifest.json --split dev --out <目录>`。合并要求 version 头里的 git commit、Skill 版本、config 一致，各 OUT 最近一份运行记录的 benchmark commit、机器、model 一致，`request.json` 除 `tasks` 外一致（dev 的 request 必须有非空题目列表），合并后每题正好 `--trials`（默认 3）次；任何一条不满足退出 2、不写报告。代码有新提交后跑的 job 和旧 job 的 git commit 不同，合不了：第 1 段要在新 commit 上重跑。
- 开发集报告里的 `gates` 分三部分：`correctness`（成功、失败、trial 数，不设通过线）；`infrastructure`（`passed` 只看 `unresolved`，即没被重跑补齐的 infra 错误数；已补齐的只在 `infra_excluded` 报数量和 `cost_usd`，`interrupted` 只报不判）；`efficiency`（每个全量重派的 trial 一条 warning，有 warning 就 `passed: false`；没有 warning 但有 trial 没有派单记录时为 `null`，即未知）。效率没过要照实写"效率告警"，不写闸门全过。留出集报告只有汇总，没有题名。
- 三配置并排：`uv run python -m evals select <full 报告目录> <baseline 报告目录> <no-verifiers 报告目录> --out <目录>`，写 `selection.json`、`selection.md`。拒绝留出集报告、同一配置给两次，以及 commit、model、benchmark、机器、split、`agent_kwargs`、（带 Skill 的配置之间）Skill 版本、题目或每题 trial 数不一致（退出 2）。显著性另用 `evals compare`。

上榜用的全量（leaderboard-run 工单 01）：`evals board` 只跑一个配置，题目从登记处 `snowflake-labs/data-eng-bench@sha256:de31…c995`（榜单 CI 认的 v1.0）取（Harbor `-d`，不用 `--tasks-dir`），trial 的 `config.task` 带登记处的题名、摘要和 source，job 配置取 `ablate` 的（不覆盖超时和资源，`DB_TYPE=duckdb` 走 `environment.env`），写到 `OUT/job-config.json`，agent 加上 `name: data-agent`、`model_name` 取 `--model`（默认 job 配置里的），这样榜单 CI 的 `matching_agent` 能在 job 配置里找到 trial 的 agent 和模型；不写 `reasoning_effort`（data-agent 不给模型设 effort，提交时 metadata 是 "none"）。

- 例：`da-remote start board-1 -- board --config no-verifiers --out runs/board-1 --budget 20`；`--trials` 默认 3，`--n-concurrent`、`--fail-fast`、`--skip-smoke` 同 `ablate`；`--model` 写进 job 配置，不传 Harbor 的 `-m`（Harbor 0.24.0 在只给 `--config`、不给 `--agent` 时忽略 `-m`）。
- 拆批：`--task <题>` 可重复，每批一个 job `jobs/<batch>/`（全量叫 `all`，其余按题集取哈希，job 名不含题名）。同一个 `--out` 再给同一组题就续跑那一批；和已有批次有重题、或配置/模型/每题次数/代码 commit/Skill 版本不同就拒绝（退出 2）。
- 预检同 `ablate`，另在最前面检查本机有没有 `dbt-bench-base`（登记处 103 题的 Dockerfile 都是 `FROM dbt-bench-base`）；没有就 `docker pull ghcr.io/snowflake-labs/data-eng-bench-base:1.0.0` 再 `docker tag` 成 `dbt-bench-base`，失败就在起 job 前退出 2。题目文件不改。冒烟用 manifest 开发集里第一道在登记处的题。花费护栏、续跑、infra 处理同 `ablate`。
- 每批跑完写报告 `reports/<UTC 时间>/board.json`、`board.md`，合并 `--out` 下所有批次：榜单算法的准确率 ± 标准误和 pass@k；没凑满 103 × k 时列出缺的题（留出集只给个数）；按难度的准确率；花费（每 trial、每次成功）、token、墙钟；infra 排除数；"和 a3278ad 的差异"一节（`dbt-cart-abandonment-recovery` 在 v1.0 上必得 0 分，上限 102/103；97 题保留 DuckDB/Snowflake 兼容提示）和去掉这道题的 102 题准确率。逐题表不列留出集的题。
- `da-remote pull` 对 `board` 的 run 只取回报告、`run.log`（run 还没结束、里面出现留出题名（例如 `--task` 点了留出题）或读不了 manifest 时不取）、控制文件和非留出题的 trial 目录（按服务器仓库 `evals/manifest.json` 的 holdout 判断；没有 `result.json` 的、读不了的都不取）；留出题的 trial、Harbor 日志、job 文件、dropped 和冒烟留在服务器，供人上传时用。

data-eng-bench 的网络隔离（工单 186）：上游任务的网络基线是 public，`main` 自己写了 `network_mode`，所以 Harbor 的 `--allow-agent-host` 对它不生效。题目文件不改，改用运行层的 compose overlay `evals/configs/data-eng-bench-egress.compose.yaml`：起一个用 Harbor 自带 egress sidecar 构建上下文的 sidecar（`da-egress`，allowlist 模式，名单只有 `DA_MODEL_HOST`），`main` 设 `network_mode: service:da-egress` 和 `cap_drop: [NET_RAW]`（否则设 `SO_MARK` 能绕过代理）。

- `ablate`（data-eng-bench）和 `board` 给每个 `harbor run` 加 `--extra-docker-compose <overlay 绝对路径>`，并在自己进程的环境里设 `DA_MODEL_HOST`（主机名取 `DATA_AGENT_BASE_URL`，没有就取 `data-eng-bench.toml` 里主模型的 `base_url`，同 LSB）和 `DA_EGRESS_SIDECAR_CONTEXT`（Harbor 的 sidecar 构建上下文）；冒烟、job、`harbor job resume` 都继承这两个变量。overlay 路径存在 job 的 `config.json` 里，续跑照样带上。拿不到主机名就退出 2，什么都不写；compose 里两个变量是 `${...:?}`，手动跑没设也拒绝启动。
- 手动跑见 `evals/configs/data-eng-bench-duckdb.data-agent.yaml` 头部的示例。
- 这 5 道题 `task.toml` 写了 `allow_internet = true`，`dbt deps` 要访问 `hub.getdbt.com`；隔离后访问不到，预计失败（oracle 也得 0），不放行（决定第 7 项）：`dbt-customer-cltv-forecasting`、`dbt-customer-cross-sell-insights`、`dbt-fix-cac-payback-waterfall`、`dbt-fix-email-attribution`、`dbt-fix-paid-search-attribution`。
- 本改动之前建的 job 没有 overlay，续跑也不会补上：用新的 `--out`。维护者是否接受 overlay `未确认`；榜单 CI 的静态检查（`leaderboard/src/leaderboard/ci/static_analysis.py`）只看超时倍数和资源覆盖，overlay 不碰这两项。已知缺口同 LSB（决定第 8 项）：外部 DNS 能解析，裸 TCP 能在本地建连但收不到数据。

改动验收（ADR-0008，工单 29）：`uv run python -m evals accept --old OUT_OLD/jobs/full --new OUT_NEW/jobs/full --manifest evals/manifest.json --target <题> [--target <题> ...] --regression evals/regression.json [--rerun <补跑 job> ...] [--json]`。

- 两份 job 都要覆盖整个开发集、每题 `--trials`（默认 3）次，新版不能有基础设施报错；job、目标题、回归集、补跑里有任何非开发集题就拒绝（只报个数，ADR-0004），退出 2。
- 回归集文件是开发集题名的 JSON 列表，如 `["dbt-daily-order-summary", "pos-operations"]`；空列表 `[]` 表示还没有回归集。
- 三条过关条件：新版开发集成功次数不少于旧版（点估计不低，相等算过）；目标题成功次数合计严格上升；回归题新版一轮 k/k。低于 k/k 的题列在 `rerun these tasks` 里，在新版上补跑 k 次，补跑 job 用 `--rerun` 加进来再判；补跑成功率 ≤1/3 算退步。补跑 job 的 version 头要和新版一致。
- 旧版复用：两份 job 的每个 trial（基础设施报错的除外）都有 version 头，且除 `git_commit`、`skill_version`、`skills` 外字段都一致（`skills` 是观测用的元数据，不参与复用匹配：它由已比较的 `config`、`layers` 和任务决定，工单 83 之前的版本也没有记录；每个字段每个 trial 都要有，缺了显示为 `(missing)`；`config`、`layers`、`model`、`sdk_version`、`cli_version` 是每次运行都写的，两边都没有也算缺）；各自 `--out` 下最近一份运行记录（`records/`）的 benchmark commit、机器标签一致且都是非空字符串；旧版最早开始的 trial 到新版最晚结束的 trial 不超过 14 天（基础设施报错以外的旧版 trial 都要有 `started_at`、新版 trial 都要有 `finished_at`，缺了就算年龄未知）；旧版那一轮没有基础设施报错（job 里没有，`dropped/<config>/` 里也没有被续跑删掉的；`ablate` 续跑前把每个要删的 trial 的 `result.json` 和事件文件存到那里）。任何一条不满足，判 `rerun-old` 并列出原因；旧版有基础设施报错时前两条不计分。
- 命令不查 `--old` 是不是上一次合入的版本，由调用者保证。ADR-0008 的验收就是 `--trials 3`；别的值只用来试跑（如 k=1 的 `runs/dev-2`）。工单 29 之前的 `--out`（dev-2、dev-3）里，续跑删掉的、没写事件文件的 trial 没在 `dropped/` 留下 `result.json`，这种基础设施报错查不出来。
- 结论：`pass`（退出 0）；`fail`、`rerun-regression`、`rerun-old`（退出 1）。回归题已判退步时，不管旧版能否复用都是 `fail`。

## 配置文件（工单 143）

所有产品入口（`data-agent run`、`data-agent web`、对话、IM）读同一个分层的 `config.toml`（spec "配置文件与分层"，ADR-0011）。类型定义（每一节的键、类型、默认值）在 `src/data_agent/config.py` 的 `SCHEMA`；各节的行为由后续工单接上（`[limits]`、`[sandbox]`、`[sources.*]` 的上限、`[policy]`、`[server]`、`[trace]` 的接线 144（下面一节），`[models]`/`[roles]` 145，评测配置文件 146，`[skills]`/`[mcp]`/`[plugins]` 147，`[prompts]`/`[instructions]` 148）。本工单接上的是 `[layers]`、`[sources.*]`、`[mcp]`、`[im.*]`；`[models.*]`、`[roles]` 见下面的"模型"（145）。

- **位置**：用户级 `~/.data-agent/config.toml`；项目级 `<工作区>/.data-agent/config.toml`（`run` 的工作区是 `--workspace`，`web` 是启动时的当前目录；项目级文件不放密钥，可以进 git）。不放 `~/.config/data-agent/`：那是密钥目录。
- **显式文件**：`--config <路径>` 可写多次，后面的覆盖前面的；这时只读这些文件，不找用户级、项目级。没有 `--config` 时，环境变量 `DATA_AGENT_CONFIG` 指的那一个文件代替用户级和项目级；`--config` 优先于它。
- **优先级**：代码默认值 < 用户级 < 项目级（或显式文件）< 环境变量（`DATA_AGENT_MODEL` 改 `roles.main`，`DATA_AGENT_BASE_URL` 改主模型的 `base_url`）< 命令行参数。按节按键合并：同一个键后面的层整个替换，列表不拼接。
- **`[policy]`**（`network`、`dbt_target`、`disabled_models`）在最上面：第一个写了某个锁定键的文件说了算（用户级先于项目级，第一个显式文件先于后面的），后面的文件改不了；`policy.network = false` 同时把 `sandbox.network` 锁成 false。`config show` 里这些键的来源记 `policy`。
- **相对路径**从写它的那个文件所在目录算（`sources.*.path`、`dbt_project`、`docs`，`mcp.file`，`skills.dirs` 等）；生效配置里都是绝对路径。
- **密钥只写 `${VAR}`**：以 `api_key`、`token`、`password`、`secret` 结尾的键（不分大小写，含 `[mcp.servers.*.env]` 里的变量）值不是 `${变量名}` 就拒绝加载；任何值里出现像 DeepSeek key 的串（`.gitleaks.toml` 的 `deepseek-api-key` 规则）也拒绝。写变量名的键照旧写名字，不算密钥：`[im.<平台>].bot_token_env`、`[sources.<名字>].env`。`${VAR}` 引用的变量没设也拒绝。展开后的值只在运行里用，不进 `config show`、报错、运行目录里写的配置文件。`[mcp.servers.*]` 里的引用照工单 116 的规矩由外部 MCP 那边展开（只认 `DATA_AGENT_MCP_*`，只在 `env`、`headers` 里）。
- **报错**：未知的节或键、类型不对、明文密钥、缺变量，都在开始运行前退出 2，stderr 写 `<文件>: <键>: <原因>`，不带值。
- **看生效配置**：`uv run data-agent config show [--config FILE]... [--workspace DIR] [--im-workspace SCOPE | --channel SCOPE | --user SCOPE]`，每行一个键：`<键> = <TOML 值>  # <来源>`，来源是 `default`、文件路径、`env:<变量>`、`cli` 或 `policy`，有设置存储时还有 `org`、`workspace`、`channel`、`user`（见下面"设置存储"）；密钥显示 `${VAR}` 原文。
- **`version` 事件的 `config`**：最后合并的那个文件名去掉 `.toml`（`product.toml` 记 `product`，`~/.data-agent/config.toml` 记 `config`），没有文件时记 `default`。
- **消融名只在评测入口认**（工单 146 结束过渡期）：`data-agent run --config` 和 `mcp-server --config` 只接配置文件路径；给 `full`、`baseline` 等消融名（且当前目录没有这个名字的文件）时退出 2，提示评测传的是哪两个文件（下面"评测配置文件"一节）。真有一个叫 `full` 的文件照旧能用。
- **三个旧参数去掉了，不做兼容**：
  - `run --data-sources`、`web --data-sources` → `[sources.<名字>]`。`run` 不给 `--duckdb`/`--postgres-env` 时用配置里的数据源（一个就当它跑，几个就都交给 agent）；给了就用给的。
  - `run --mcp-servers`、`web --mcp-servers` → `[mcp]`：`file = "<mcpServers JSON 的路径>"`，或者内联 `[mcp.servers.<名字>]`（字段同 JSON 里的一个 server），两种只能选一种。
  - `web --im` → `[im.slack]`、`[im.telegram]`、`[im.discord]`，键和原来 `--im` 文件里 `[slack]` 等表相同。
- **网页的每次运行**拿到服务器的生效配置：服务器把它写进运行目录 `<runs-dir>/<id>/config/<名字>.toml`（数据源是服务器的数据源，不含连接串；不含 `[im.*]`；`${VAR}` 照原文；`sandbox.network` 写成这次运行定下的联网开关），运行参数用 `--config` 指向它。表单、对话、IM 都走这一处（`Launcher.config_args`）。表单不选消融配置（工单 144）：层开关、上限、effort 都是服务器配置的，请求里还带 `config` 字段返回 422。`create_app(config=None)` 等于代码默认，不读任何文件。

示例（`~/.data-agent/config.toml`，只带 `${VAR}`）：

```toml
[layers]
skill = true
verifiers = true
context = true

[sources.shop]
kind = "duckdb"
path = "shop.duckdb"            # 从本文件所在目录算

[sources.warehouse]
kind = "postgres"
env = "WAREHOUSE_URL"           # 存连接串的环境变量名

[models.my-model]
base_url = "https://llm.example/anthropic"
api_key = "${MY_MODEL_API_KEY}"

[mcp]
file = "mcp-github.json"        # Claude Code / Cursor 的 mcpServers JSON，每个 server 带 allowedTools

[im.slack]
bot_token_env = "DATA_AGENT_SLACK_BOT_TOKEN"
app_token_env = "DATA_AGENT_SLACK_APP_TOKEN"
allowed_users = ["U012ABCDEF"]
```

### 模型：`[models.<名字>]`、`[roles]`（工单 145）

`[models.<名字>]` 描述一个模型，`<名字>` 就是发给端点的模型名（带点的名字加引号：`[models."gpt-4.1"]`）。每个键都可省：

| 键 | 含义 | 省了 |
|---|---|---|
| `base_url` | Anthropic 格式的端点 | `https://api.deepseek.com/anthropic` |
| `api_key` | 只能写 `${VAR}` | 环境变量 `DATA_AGENT_API_KEY`；两个都没有就在运行前退出 2 |
| `input_price`、`cache_read_price`、`output_price` | 美元 / 百万 token：未缓存输入（含写缓存）、读缓存、输出 | 花费"未知"，见下 |
| `context_window` | 上下文窗口，进 `CLAUDE_CODE_MAX_CONTEXT_TOKENS` | `1000000` |
| `compact_window` | 自动压缩窗口，进 `CLAUDE_CODE_AUTO_COMPACT_WINDOW`（CLI 在它减 33000 处压缩） | `400000` |
| `efforts` | 这个模型收的 effort 取值 | 不校验 |

三个价格要么都写，要么都不写；只写一部分，或写了负数、`nan`、`inf`，在运行前退出 2。代码默认有两个模型：`[models.deepseek-flash]`（0.30 / 0.006 / 1.2）和 `[models.deepseek-v4-pro]`（1.32 / 1.32 / 3.96），端点都是 DeepSeek，`efforts = ["low", "high", "max"]`；在自己的文件里写同名表只替换写到的键（比如只加 `api_key`）。

`[roles]` 给每个用途选一个模型（写 `[models.*]` 里的名字；没有这张表的名字也行，就是没价格、用默认端点）：

| 键 | 用在哪 | 省了 |
|---|---|---|
| `main` | 主会话：选项的 `model`、`ANTHROPIC_MODEL`，CLI 的端点和密钥（`ANTHROPIC_BASE_URL`、`ANTHROPIC_AUTH_TOKEN`），上下文和压缩窗口，effort 校验 | `deepseek-flash` |
| `small` | CLI 的后台小模型：`ANTHROPIC_SMALL_FAST_MODEL`、`ANTHROPIC_DEFAULT_HAIKU_MODEL` | 等于 `main` |
| `verifier` | 验证器子 agent：写进每个验证器定义的 `model`（CLI 2.1.330 不让 `CLAUDE_CODE_SUBAGENT_MODEL` 盖过定义里的模型；这个变量仍设成同一个值，给没写模型的子 agent） | 等于 `main` |
| `classify` | `classify_text` 的模型调用，用它自己的 `base_url` 和 `api_key` | 等于 `main` |

- **`small`、`verifier` 只换模型名**：Claude Code CLI 一次会话只连一个端点、用一个密钥，所以这两个角色的模型发到 `main` 的端点；它们的表写了和 `main` 不同的 `base_url` 或 `api_key` 时在运行前退出 2（不悄悄忽略，报错点名键，如 `[models.deepseek-flash].base_url`），省了或写得一样就行。按“写没写”判断，不按值：`main` 用自己的端点时，`small` 的表把 DeepSeek 默认端点照抄出来也算写了另一个端点，同样退出 2；省掉这张表（代码默认的端点）不算。网页、对话、IM 的运行拿到的配置文件只写服务器配置里写了的键，不写代码默认值，所以判断和服务器上一样。`classify` 是我们自己的 MCP server 调的，端点和密钥都按它自己的。
- **`DATA_AGENT_MODEL`、`DATA_AGENT_BASE_URL`** 照旧覆盖主模型（`roles.main` 和它的 `base_url`）。`DATA_AGENT_MODEL` 盖过了配置文件里写的 `[roles].main`（值不同）时，运行开头在 stderr 打一行 `warning:`（点名变量、被盖掉的值和文件），事件文件记一个 `warning` 事件（`variable`、`model`、`overridden`、`file`）；`config show` 在 `roles.main` 那行的来源后标 `(overrides "<原值>" from <文件>)`。没有文件写 `[roles].main`，或命令行又覆盖了它，都不警告。非代码默认的端点（`main`、`classify` 的 `base_url`）和它的主机名跟密钥一样，在事件文件里打码。
- **花费**：运行用到的模型（`main`、`small`、`verifier`、`classify`）都有价格时，花费按价格表算（`result` 事件 `cost_basis: "price_table"`），上限是 `[limits].max_budget_usd`（默认 $1）；几个模型价格不同时每一项取其中最高的，花费只会高估。交给 SDK 的 `max_budget_usd` 是按 CLI 兜底价放大的备用上限（`agent.backstop_usd`）；某项单价高于兜底价时（CLI 自己有价的 Claude 模型）那项按填的价算（输入价再乘 1.25，CLI 对写缓存按输入价的 1.25 倍收），所以 Claude 模型要照它的真实价格填；有一项单价是 0 时不给 SDK 备用上限（没有倍数能兜住免费的那项），只剩价格表的上限。验证器的转录读不到时（事件文件记一条 `source: "spend"` 的 `error`）：有 SDK 备用上限就关掉价格表的上限，运行由 SDK 结束、按它的 `model_usage` 计价；没有备用上限（有一项单价是 0）时，那个验证器的花费没有任何上限能计入，运行在下一条消息处停下：`result` 事件 `subtype: "error_during_execution"`、`terminal_reason: "verifier_spend_unread"`，花费按价格表已计入的算，事件和 stderr 都写明"验证器 X 的花费读不到、这次运行没有别的上限"。所以有价格的运行不会在没有上限的情况下继续跑（工单 165；没填价格的照下一条没有上限）。
- **没填价格的后果**：只要其中一个模型没价格，这次运行就没有任何花费上限（不传 SDK 的 `max_budget_usd`；否则 SDK 按兜底价约 1/30 预算就停）；运行开头在 stderr 写一行 `warning: the model <名字> has no price ...`，事件文件记一条 `warning` 事件（`model` 是名字）；`result` 事件 `cost_basis: "unknown"`、`cost_usd: null`（SDK 自己的数字留在 `sdk_cost_usd`）。`classify_text` 照常可用，回复里写花费未知。
- **effort**：`--effort` 和 `[limits].effort` 的值要在主模型的 `efforts` 里，不在就在运行前退出 2，报错写出模型、取值和可选值；主模型没写 `efforts` 就不校验。

```toml
[models.acme-large]
base_url = "https://llm.example/anthropic"
api_key = "${ACME_API_KEY}"
input_price = 2.0
cache_read_price = 0.2
output_price = 8.0
context_window = 200000
compact_window = 160000
efforts = ["low", "medium", "high"]

[models.acme-small]
input_price = 0.2
cache_read_price = 0.02
output_price = 0.8

[roles]
main = "acme-large"
small = "acme-small"
```

### 评测配置文件（工单 146）

评测也是配置文件（spec "评测配置文件"，decisions.md Q4、Q5、Q8），格式同使用者的 `config.toml`，放在 `evals/profiles/`：

- **基础配置**，每个榜单一份：`data-eng-bench.toml`（dbt，DuckDB；`evals jaffle` 的 build 题也用它）、`livesqlbench.toml`（查数，Postgres；`evals jaffle` 的 query 题也用它）、`dab.toml`（DAB）。写死模型与价格（`[models]`、`[roles]`）、上限（`[limits]`）、`[skills]`（`preload` = 迁移前注入的全部 Skill，`tool = false` 关掉 Skill 工具，`dirs = []`）、`[mcp]`/`[plugins]` 为空、`[policy] network = false`。没有 `${VAR}`：主机上不带模型变量也能读（下面的请求哈希）。
- **层文件**，每个消融一份：`layers/{full,baseline,no-skill,no-verifiers,no-context,full-old-skill}.toml`，只有 `[layers]`；`full-old-skill` 另有 `[skills] tool = false`、`dirs = ["../../../skills-frozen/fa6028eef62b"]`：Skill 工具关时 `[skills].dirs` 里唯一的目录代替内置 `skills/`（`run_config.from_effective`；工单 147 可以改这个键名）。路径相对这个文件，checkout 和 wheel 里都落到 `skills-frozen/`（wheel 把 `evals/profiles` 打进 `data_agent/evals/profiles`，pyproject `force-include`）。
- **`[skills].preload` 里的方言 Skill**（`duckdb-sql`、`postgres-sql`）代表"本次运行每个库的方言 Skill"，按运行的库换（jaffle 的 dbt 题换成 `postgres-sql`），和迁移前的 `skill_names` 一样。不写 `preload` 时照旧按任务类型注入。
- **评测入口**：`ablate`、`board`、Harbor agent（`--ak run_config=<消融名>`）、`jaffle`、`dab` 的 `--config` 仍收 6 个消融名；它们给 `data-agent run` 传两次 `--config`（基础配置，再层文件，后者覆盖前者）和 `--no-dictionary-cache`。`version` 事件的 `config` 是层文件名（消融名），所以结果目录、报告、`evals compare` 照旧。DAB 进程内运行，同样读这两个文件。`lsb-single-shot` 只读 `livesqlbench.toml` 的 `[models]`/`[roles]`（模型、端点、价格），不套层文件，`version` 照旧记 `single-shot`。
- **Harbor 任务容器里**：wheel 里带着这些文件；`install` 在 `/installed-agent/profiles` 建一个指向 venv `site-packages/data_agent/evals/profiles` 的链接，命令写 `--config /installed-agent/profiles/<榜单>.toml --config /installed-agent/profiles/layers/<消融>.toml`。
- **评测的模型**：基础配置写 `[roles].main = "deepseek-flash"`，评测不带模型变量时就跑它；Harbor job 的 `model_name` 经 `DATA_AGENT_MODEL` 进运行，和它不同时照上面的规矩盖过它，trial 的 stderr 和事件文件多一条覆盖 `warning`，这是预期的（记下基础配置的模型被换掉了；主模型和价格照 job 的）。DAB 进程内运行，模型同样从生效配置读（基础配置、层文件，`DATA_AGENT_MODEL` 盖在上面），和 `data-agent run` 一样（工单 165）。
- **`evals/configs/*.yaml`** 只剩 Harbor 的 job 字段：并发、retry、环境、`model_name`（Harbor 的 `-m`），和 agent 的 `benchmark`（跑哪个榜单的题、用哪份基础配置）、`agent_timeout_sec`（trial 时限）；消融是 `run_config`（默认 `full`）。

**`config` 事件**：每次运行的事件文件第二条（`version` 之后）是 `config`：`config` 是生效配置全文（`${VAR}` 照原文，从不写展开后的值）、`sha256` 是它的哈希、`files` 是参与合并的文件（按合并顺序）、`file_hashes` 是本次运行的 Skill 目录（加载的那个和 `[skills].dirs`）、`[instructions].files`、`[plugins].dirs` 下每个文件的 sha256（照 harbor `lock.json`，跳过 `__pycache__`、`*.pyc` 等缓存）。不记每个键的来源（那只在 `config show` 里）。代码里直接构造 `RunConfig` 的运行记代码默认配置。全文照事件文件的规矩先遮掉（密钥、模型端点的主机：`DATA_AGENT_BASE_URL` 是 DeepSeek 时，写着同一主机的 `base_url` 记成 `https://[REDACTED]/...`），`sha256` 是遮掉之后那段文字的哈希，所以和 `EffectiveConfig.sha256` 不一定相等。DAB 的生效配置叠了运行的环境（`DATA_AGENT_MODEL`、`DATA_AGENT_BASE_URL`）和 `--effort`；`lsb-single-shot` 的 trial 也写一条 `config`（`livesqlbench.toml` 叠上 trial 的模型和端点，`file_hashes` 为空）。

**请求哈希**：`evals ablate` 把 `configs_sha256(<榜单>)`（6 个消融各自"基础配置 + 层文件"在主机上读出的 sha256 合起来的哈希）写进 `OUT/request.json` 的 `config_sha256`；同一 `--out` 哈希不同就拒绝续跑（换一个 `--out`）。`evals board` 记它那一个消融的哈希。工单 146 之前写的 `request.json` 没有哈希：照 agent kwargs 的先例照旧能续跑（迁移第一步的快照守门证明运行参数不变），从那次起记上哈希。这个哈希不等于 trial 里 `config` 事件的 `sha256`：trial 的生效配置还叠了它自己的环境（`DATA_AGENT_BASE_URL`）和命令行参数。

### Skill、MCP、插件（工单 147）

产品运行打开 Claude Code 的 Skill 工具（spec "Skill、MCP、插件"）；评测配置文件写 `[skills] tool = false`，行为和迁移前一样（下面"Skill 工具关时"）。

```toml
[skills]
dirs = ["~/my-skills"]                  # 每个目录放 <名字>/SKILL.md；每个目录包成本次运行的一个本地插件
disabled = ["dbt-debugging"]            # 不给 Skill 工具的 Skill：`<插件>:<名字>`，或只写 `<名字>`（关掉每个插件里同名的 Skill）
preload = ["sql-workflow", "duckdb-sql"]  # 全文进系统提示词的 Skill；不写 = 本任务类型的工作流 Skill
tool = true                             # Skill 工具，默认开

[plugins]
dirs = ["~/plugins/acme-tools"]         # 每个目录照原样作为本地插件（.claude-plugin/plugin.json + skills/）
enabled = []                            # 只加载这些名字的插件；空 = dirs 里的全部

[mcp]
claude_code_config = true               # 另挂使用者 Claude Code 的 MCP server（默认 false）

[mcp.servers.cc-notes]                  # 和 Claude Code 里的 server 同名：只能写 allowedTools，用来收窄
allowedTools = ["search"]
```

- **内置 Skill** 是本地插件 `data-agent`（`skills/.claude-plugin/plugin.json`，`"skills": "./"` 让插件根目录就是 `skills/`；不写这个字段 CLI 一个 Skill 都列不出，CLI 2.1.330 实测）。SDK 的 `skills` 是找到的全部 Skill 减去 `disabled`，名字是 `<插件>:<目录名>`（CLI 按目录名列，不看 frontmatter 的 `name`，实测）；`tools` 里有 `Skill`。模型从第一条消息里的 Skill 列表挑，经 Skill 工具读全文。`preload` 的 Skill 仍在 `skills` 里。
- **默认 `preload`**：查数是 `sql-workflow`，dbt 是 `dbt-workflow`；方言 Skill、`dbt-write`、`dbt-debugging` 按需加载。`preload` 和 `disabled` 不能有同一个 Skill；方言 Skill 按运行的库换过之后也不能（Postgres 运行里 `preload = ["duckdb-sql"]` 换成 `postgres-sql`，`disabled` 里有 `postgres-sql` 或 `data-agent:postgres-sql` 时拒绝开始，退出 2，不悄悄跳过）。`preload` 只认内置 Skill 目录里的名字（`run_config.from_effective` 校验），使用者目录里的 Skill 只能按需加载。
- **`[skills].dirs`**：每个目录复制（不是链接）进一个本地插件，插件名是目录名（小写，只留字母、数字、`-`，重名加 `-2`），Skill 名如 `user-skills:acme-sql`。单次运行的插件放在临时目录 `data-agent-plugins-*`，运行结束就删；对话放在 `<对话目录>/plugins/`，每轮开始重新生成、结束后保留（续上的会话里，前几轮读过的 Skill 全文写的是这个路径）。目录里没有 `<名字>/SKILL.md` 时运行拒绝开始。
- **`[plugins].dirs`**：插件名取清单的 `name`，没有清单取目录名；Skill 在 `skills/<名字>/SKILL.md` 和清单 `skills` 字段列的目录下。`enabled` 写了不存在的插件名时拒绝开始。插件里链到插件外的 Skill 目录（或清单 `skills` 指向插件外），Docker 沙箱另把它的真实目录按真实路径只读挂进去，开跑前同样查凭据和 DuckDB 文件。Skill 工具开着时，文件工具（Read、Glob、Grep）可以读挂进沙箱的每个目录（内置 Skill 目录、`[plugins].dirs` 的整个插件目录、`[skills].dirs` 的每个 Skill，Skill 列出的路径和真实路径都算），不能写；凭据文件照旧拒绝；和 docs 目录一样，DuckDB 文件的检查只在 Docker 运行开跑前做。加载的插件（`enabled` 选中的，Skill 工具开不开都算）声明了 MCP server 时运行拒绝开始（退出 2，报出插件名和声明它的文件：插件根目录的 `.mcp.json`，或清单里的 `mcpServers`）；要用这个 server 就从插件里拿掉、写进 `[mcp]`。支持插件自带的 MCP server（定允许列表的规矩、实测 CLI 对它的命名）在后续清单里（decisions.md"主会话定"第 10 条）。插件里的 hooks、agents 交给 CLI 照 Claude Code 的规矩处理（是否加载没有实测，`未确认`），不在只读保证之内。
- **`${CLAUDE_SKILL_DIR}`**：SDK 填宿主路径；预加载的全文也换成宿主路径。Docker 沙箱把每个 Skill 目录按原路径只读挂进容器（142 方案 A：`source` 是真实路径，`target` 是给 SDK 的路径），经 MCP server 的环境变量 `DATA_AGENT_SKILL_MOUNTS` 传过去；所以 `[skills].dirs`、`[plugins].dirs` 的路径不能有逗号（`--mount` 用逗号分字段，加载配置时拒绝）；和 `docs` 目录一样，挂进去的目录里有凭据文件或 DuckDB 文件时 Docker 运行拒绝开跑。colima 只共享家目录，目录要在家目录下。容器里跑沙箱（cloud）时内置 Skill 挂不进去，改成复制进沙箱归工单 163。
- **事件**：模型每调一次 Skill 工具写一条 `skill` 事件（`skill` 是调用的名字，`plugin` 是 `:` 前的插件，没有插件前缀时为 `null`，有 `args` 时带上）；是否加载成功看同一 `tool_use_id` 的 `tool_end`（不在 `skills` 里的被拒，`is_error: true`）。Skill 工具开着时，`version` 事件加 `plugins`（插件路径）和 `skill_tool_skills`（给 Skill 工具的 Skill）。
- **`skill_version`** 不算插件清单（`.claude-plugin/`，decisions.md Q8）；`config` 事件的 `file_hashes` 算（内置 Skill 目录和 `[plugins].dirs` 下的每个文件）。
- **Skill 工具关时**（`tool = false` 或 `[layers] skill = false`，所有评测配置文件）：不给 `Skill` 工具、`skills = []`、不传内置插件和 `[skills].dirs`（`[plugins].dirs` 照样传给 SDK，Skill 用不了，声明了 MCP server 的同上一条拒绝；评测配置文件里它为空，所以评测不传 `plugins`），`preload` 不写时照旧注入任务类型的全部 Skill，Docker 下全文写挂载路径 `/skills`；`tool = false` 时 `[skills].dirs` 里唯一的目录代替内置 `skills/`（`full-old-skill` 用它冻结旧 Skill）。
- **使用者 Claude Code 的 MCP server**（`claude_code_config = true`，spec"已定"1）：读 `$CLAUDE_CONFIG_DIR/.claude.json`，没设这个变量时读 `~/.claude.json`，取顶层 `mcpServers`（user scope）。官方文档（https://code.claude.com/docs/en/mcp ，2026-11-28 读）说 user 和 local scope 都存在 `~/.claude.json`；顶层键名和 `CLAUDE_CONFIG_DIR` 会换这个文件的位置，文档里没写（`未确认`），是 CLI 2.1.330 实测（不设 `strict_mcp_config` 时 CLI 自己就读这两个位置的顶层 `mcpServers`）。不读 local scope（`projects.<路径>.mcpServers`；实测 CLI 在这种运行里也不加载）和项目的 `.mcp.json`。
  - 每个 server 照原样交给 CLI，默认放行全部工具（`mcp__<名字>`）；`[mcp.servers.<同名>]` 只写 `allowedTools` 时收窄到那几个（写了别的字段拒绝）。`[]` 时一个工具都不放行、打警告，这个 server 也不启动（下一条）。`${VAR}` 和 `${VAR:-默认值}` 由 CLI 从它自己的环境展开（照 Claude Code，不限 `DATA_AGENT_MCP_` 前缀；实测 CLI 会展开 `command`、`args`）。名字是 `data` 或含 `__` 的 server 拒绝；`[mcp].file` 里有和 Claude Code 配置同名的 server 时拒绝（退出 2，点名名字和两个文件：合在一起会连一边的 server、放行两边的工具）。
  - 只有 Claude Code 配置里的 server 全部挂上时，运行才不设 `strict_mcp_config`；其他运行照旧设上，包括 `chat.mcp` 没选、或 `allowedTools = []` 收掉了其中某个 server 的运行（这时只挂显式传入的那些）。实测（CLI 2.1.330，`setting_sources=["user"]`）：不设时 CLI 会自己加载使用者 `.claude.json` 的全部 server（和我们传的同名 server 合成一个），没选的那些也会启动、暴露工具；设上时只启动显式传入的 server，`${VAR}` 照样展开（工单 158 退回第 2 轮）。所以 `claude_code_config = false` 的运行和收掉了某个 server 的运行必须设上；不设时 claude.ai 连接器、使用者级插件的 MCP server 会不会一起加载，`未确认`；工作区的 `.mcp.json` 和 `.claude/` 两种情况下都不读。
  - `config show` 在最后列出这些 server 和放行的工具（`# mcp: Claude Code MCP server <名字> (<文件>): allowed tools *`）；`version` 事件的 `external_mcp_servers` 里它们带 `"source": "claude_code"`。事件文件遮掉它们 `env`、`headers` 里的字面值和引用的变量的值。
  - 风险：这些 server 不经 `data-agent mcp-launch`，stdio server 拿到 CLI 的整个环境（含模型密钥）；写工具不经确认就跑。见 README "Limitations"。

### 提示词与业务上下文（工单 148）

产品提示词不带评测的东西；使用者可以放自己的答题规则、业务规则和数据源说明（spec "分节"，decisions.md Q2、Q8、"调研后定"第 3 条）。

- **`[prompts]`**：可覆盖的提示词片段，只认这三个键，别的名字拒绝加载（报出文件和键）：
  - `answer_rule`：查数任务提示的最后一段，写答案的规矩。不写时用产品版（`agent.PRODUCT_ANSWER_RULE`：先给答案、名字和值照数据原样写、几行几列的结果可以用表格、答案后写假设）。
  - `dbt_rule`：dbt 任务提示里命令那一段多加的一句。不写时没有。
  - `task_file_note`：`always`（不写时）或 `with_verifiers`。dbt 运行把任务原文另存成一个只读文件、在任务提示里给出路径；`always` 每次 dbt 运行都这样，`with_verifiers` 只在开验证器层时。
- **评测配置文件的 `[prompts]`**：三份基础配置都写现在的评测答题规则（工单 68 那段，不要表格、不列备选，逐字不变）；`data-eng-bench.toml`（jaffle 的 dbt 题也用它）另写 `dbt_rule`（"要打印 `DB_TYPE` 时单独用一次 sandbox_exec 跑 `echo $DB_TYPE`"）和 `task_file_note = "with_verifiers"`。所以评测的任务提示词和迁移前逐字相同（快照守门）。DAB 的任务提示也取 `dab.toml` 的 `answer_rule`。评测答题规则写进评测配置文件、不进 Skill，不算违反 ADR-0005（decisions.md Q2）。
- **`[instructions].files`**：说明文件的列表（相对路径从写它的配置文件所在目录算）。每个文件的全文按顺序放进系统提示词的 `## Instructions` 一节。`data-agent run` 开跑前检查每个文件都在，缺了就退出码 2，报出配置文件、键和缺的文件。
- **`[sources.<名字>].description`**：一段话，进系统提示词的 `## Data sources` 一节（`` - `shop`: <描述> ``）。只对按名字用的数据源生效（配置里的数据源、`--data-source-name`、网页运行）；只给 `--duckdb` 文件、不给名字的运行没有。
- **`[sources.<名字>].docs`**：一个文档目录，留在原地、不复制进工作区，agent 只读：
  - 系统提示词写出它的绝对路径（`Docs: <路径>`）；
  - 文件工具的守卫让 Read、Glob、Grep 进这个目录，Write、Edit 拒绝；目录里的凭据文件（`.env*`、密钥等，和工作区同一套规则）照样不能读，Grep 要带跳过它们的过滤；
  - Docker 沙箱把它只读挂到 `/docs/<名字>`（名字里路径不能用的字符换成 `-`），提示词一并写出这个路径。目录里有凭据文件或 DuckDB 文件、或路径里有逗号时，Docker 运行拒绝开跑。local 沙箱直接用宿主路径（local 只用在本身就是隔离容器的地方）。
  - Docker 运行还拒绝本次运行自己的 DuckDB 文件（不管叫什么名字）在 docs 目录里。
  - docs 目录和工作区互相包含（含相同）时，任何沙箱后端都拒绝开跑：在工作区里的 docs 能被文件工具和沙箱改掉，就不再只读。CLI 在 dbt 项目里跑、docs 又是项目的 `docs/` 时，要把 docs 放到项目外。
  - 网页 dbt 运行复制 `dbt_project` 时跳过 docs 目录（和指向它的链接），agent 读原处的；`dbt_project` 就是 docs 目录或在它里面时，提交返回 400。
  - 开跑前检查它是一个目录，不是就退出码 2。
  - **全文进提示词**（工单 169）：`docs_in_prompt = true` 且目录里的文件合计不超过 `docs_in_prompt_max_bytes`（默认 102400 字节，至少 1）时，`Docs:` 行之后写一句"Its files follow in full (N files, M bytes)."，再按相对路径排序给出每个文件：标题 `` ### `<名字>` docs: `<相对路径>` ``，空一行，全文原样（只去掉末尾换行，不经 `str.format`）。计数和读取：递归，不进入指向目录的链接，指向目录外的文件链接跳过；凭据文件（和上一条同一套规则，看路径的每一段和链接目标）不读、不计、不写；不是 UTF-8 的文件计入总字节数但不写，列在一句 "Not in this prompt, not UTF-8 text: …" 里。超过上限时照旧只写路径，再加一句 "The directory holds N bytes, more than the M bytes of `docs_in_prompt_max_bytes`, so its files are not in this prompt."。关着（默认）时提示词和以前逐字相同。没有 `docs` 的数据源设了 `docs_in_prompt` 时忽略（不报错：层文件可以只写这个键，`docs` 由别的文件给）。
  - 有文件全文进了提示词时，`data-agent run` 把系统提示词写进事件目录下的 `prompts/<事件文件名去掉 .jsonl>.md`，经 SDK 的 `SystemPromptFile`（CLI 的 `--system-prompt-file`）传，不走命令行参数（Linux 单个参数最多 131072 字节）；其他情况照旧传字符串，不写这个文件。这个文件不以 `.jsonl` 结尾、不在事件目录顶层，事件文件的读取（如 `evals/harbor.py` `events_in`）不会把它当事件文件。
  - 两个键的默认值写在读它们的代码里（`agent.DOCS_IN_PROMPT_MAX_BYTES`），不写时 `config show` 不列它们；网页运行写进运行目录的配置文件照样带上它们（`Launcher.config_args`，表单、对话和 IM 的运行都经过这里）。
  - LSB 冲榜层 `evals/profiles/layers/lsb/docs-in-prompt.toml`（E3）只写 `[sources.database] docs_in_prompt = true`，总是叠在 `lsb/sources.toml` 之后：配置按键合并，`database` 的 `kind`、`env`、`docs`、说明都留着。和 139 的内联不同，这里原样放三份文件，不把列含义的键转小写、不筛知识库的字段。

```toml
[instructions]
files = ["rules/shop.md"]          # 例如"订单金额不含运费"

[sources.shop]
kind = "duckdb"
path = "shop.duckdb"
description = "网店的订单，2019 年起，一行一单。"
docs = "docs/shop"                 # 字段说明、口径文档
```

### 上限、沙箱、数据源、策略、服务器与追踪（工单 144）

产品入口（`data-agent run --config <文件>`、`data-agent web`、对话、IM）的这些值都从生效配置来；不写的键用代码默认值，等于工单 144 之前写死的常量。命令行参数（`--effort`、`--agent-timeout-sec`、`--sandbox`、`--network`、`--dbt-target`、`--trace-tier`）覆盖配置；和 `[policy]` 锁住的值冲突时退出 2 并点名键，不悄悄改成锁定值。

| 键 | 默认 | 作用 |
| --- | --- | --- |
| `limits.max_budget_usd` | `1.0` | 运行的花费上限（> 0）；交给 SDK 的 `max_budget_usd` 是按它放大的备用上限，模型没价格时没有上限（见上面的"模型"） |
| `limits.max_turns.query` / `.dbt` / `.large` | `50` / `200` / `75` | 查数、dbt、大任务的轮数上限（≥ 1） |
| `limits.agent_timeout_sec` | 无 | 运行的截止时间（秒，> 0）；不写不限 |
| `limits.effort` | 无 | 会话的 reasoning effort，要在主模型的 `efforts` 里（见"模型"）；不写用模型自己的 |
| `sandbox.backend` | `docker` | `docker` 或 `local` |
| `sandbox.image` | `data-agent-sandbox` | docker 沙箱镜像 |
| `sandbox.cpus` | `2` | docker 沙箱的 `--cpus`（> 0） |
| `sandbox.memory` | `4g` | docker 沙箱的 `--memory` |
| `sandbox.network` | `run` 关，`web` 开 | 联网开关（WebSearch、WebFetch、沙箱网络，ADR-0010） |
| `sandbox.exec_max_seconds` | `900` | 一次 `sandbox_exec` 最多能要的 `timeout_seconds`（≥ 1）；默认 300，比它短时降到它 |
| `sources.<名字>.schemas.include` / `.exclude` | 无 | agent 的目录、`list_tables`、值字典只看 `include` 里的 schema、不看 `exclude` 里的（不分大小写）；本次运行自己的 `da_run_*` 照常可见 |
| `sources.<名字>.query_timeout_seconds` | `150` | 每条语句的超时（> 0） |
| `sources.<名字>.max_rows` | `10000` | `query_database` 一次最多返回的行数（1 到 10000）；截断时结果末尾写 `[ROW CAP]` |
| `sources.<名字>.docs_in_prompt` | `false` | 开着且 docs 目录不超过上限时，文件全文进系统提示词（见上面 `docs` 一条） |
| `sources.<名字>.docs_in_prompt_max_bytes` | `102400` | docs 全文进提示词的上限（字节，≥ 1）；超过时只写路径 |
| `sources.<名字>.duckdb.memory_limit` / `.max_temp_directory_size` | `2GiB` / `4GiB` | 每个 DuckDB 连接的内存上限和溢写上限 |
| `sources.<名字>.dbt_timeout_seconds` | `900` | 一条 dbt 命令的最长时间（> 0） |
| `sources.<名字>.trial_write_env` | 无 | 打开 `trial_write`（直连）：存写库连接串的环境变量名；和 `--sandbox local` 一起时拒绝开跑（见"试运行写操作"） |
| `sources.<名字>.trial_write_url` | 无 | 打开 `trial_write`（服务）：持有写库凭据的试运行服务地址，`http(s)://主机:端口`，不带用户、口令、查询串；和上一个键二选一 |
| `policy.network` | 无 | `false` 锁住不联网：`web --network`、请求里 `network=true`、`run --network` 都拒绝 |
| `policy.dbt_target` | `scratch` | dbt 写哪里；`--dbt-target` 和它不同就拒绝 |
| `policy.disabled_models` | 无 | `[roles]` 里任何一个模型在这里就拒绝运行，不换别的模型 |
| `server.host` | `127.0.0.1` | `data-agent web` 监听的地址；不是本机回环（`127.0.0.1`、`::1`、`localhost`）时要设 `DATA_AGENT_ADMIN_TOKEN`，没设就退出 2（见 `docs/deploy.md`） |
| `server.port` | `8765` | `web` 的端口（1 到 65535）；`--port` 覆盖 |
| `server.runs_dir` | 无 | `web` 的运行目录；`--runs-dir` 覆盖，两个都没有就退出 2 |
| `server.db_path` | `<runs_dir>/settings.sqlite`（只对 `web`） | 设置存储的 sqlite 文件（工单 158，见"设置存储"）；放在和运行目录同一个持久卷上 |
| `server.org_admins` | 无 | 组织管理员，`<平台>:<用户 id>`（如 `slack:U0ROOT001`）；谁能写哪层由 159 检查 |
| `policy.max_budget_usd` | 无 | 任何一层的 `limits.max_budget_usd` 都不能超过它，超了拒绝（代码默认 1.0 超过它时按它算） |
| `memory.enabled` | `false` | 打开 Memory（部署层的键，见下面"Memory"）；只对服务端发起的网页、Slack 对话生效，要 Docker 沙箱 |
| `trace.tier` | `full` | Langfuse 导出的档位；`--trace-tier` 覆盖 |
| `trace.base_url` | 无 | Langfuse 地址；环境变量 `DATA_AGENT_LANGFUSE_BASE_URL` 有值时用环境变量。公钥、私钥只从环境变量来 |

几处取值的约定：

- **截止余量**：运行在截止时间前停下，余量是它所有数据源 `query_timeout_seconds` 里最长的（不写时 150 秒），保证截止前刚发出的查询也能跑完。
- **`max_rows` 和网关自己的上限**：网关的 10,000 行仍是框架读目录、`classify_text` 分页的大小；`max_rows` 只限 agent 调 `query_database` 拿到的行数。
- **哪个数据源的值**：运行按名字找 `[sources.<名字>]`；`--duckdb`/`--postgres-env` 给的库按位置（文件路径或变量名）找配置里同一个数据源，MCP server 也这样找，所以两边的上限一致。按名字找到的运行，交给 MCP server 的配置文件只留这一个数据源，两个数据源指向同一个库时也不会拿错。直接起 `mcp-server` 时，它的 `--network`、`--dbt-target` 同样按 `[policy]` 检查。
- **值字典缓存**：产品运行把值字典存在 `$XDG_CACHE_HOME/data-agent/dictionaries/`（没设时 `~/.cache/data-agent/dictionaries/`），按数据源存：文件名是数据源名、它在配置里的库（DuckDB 是 `path` 解析后的原文件，Postgres 是连接串的哈希，不存连接串）、schema 过滤和全部表与列的哈希，所以网页 dbt 运行每次复制的库文件也复用同一份，而两份配置里同名、同结构但指向不同文件的数据源（比如两个项目都叫 `shop`）各存一份；`--duckdb` 带 `--data-source-name <名字>` 时按那个数据源在配置里的文件存（不管 `--duckdb` 给的是哪个文件），目录相同就共用；`--duckdb` 不带 `--data-source-name` 的运行没有数据源名，按文件存。目录变了就重建；只有每张表都读到的才存（某张表的语句失败或超时，下次重建）。值字典的语句超时是 10 秒，数据源的 `query_timeout_seconds` 更短时用它。目录没变而数据变了时会复用旧的值字典（已知限制）。**评测**照旧每次重建：每个评测入口都给 `data-agent run` 传 `--no-dictionary-cache`（工单 146，见"评测配置文件"），这种运行不用缓存。`dictionary` 事件里 `cached` 写这次是否复用（评测运行没有这个字段）。

本地网页的后端（工单 77、78）：`uv run data-agent web [--runs-dir runs/web] [--port 8765] [--config FILE]... [--no-network]`，默认只听本机回环（`[server].host` 写非回环地址时要设 `DATA_AGENT_ADMIN_TOKEN`，云端部署见 `docs/deploy.md`）；运行目录、端口、地址从 `[server]` 来，数据源、外部 MCP、IM 从配置文件来（上面几节）。表单不选消融配置，显示服务器配置的摘要（名字、层开关、主模型、effort、上限、联网），`/api/options` 的 `config` 字段就是这份摘要。

- 联网开关（工单 140）：默认开（ADR-0010），网页、对话的每次运行照请求里的 `network` 决定，不传时联网；IM 的回合不传，跟随服务器。`--no-network` 时所有运行都不联网（没有 WebSearch、WebFetch，沙箱容器没有网络）；请求里 `network=true` 返回 409，不会悄悄改成不联网。网页的联网勾选框默认是勾上的，所以这时要先取消勾选再提交。
- `data-agent run --type dbt` 的 `--dbt-target` 默认 `scratch`（工单 140）：dbt 只写本次运行自己的 `da_run_<run id>` schema，profile 生成在工作区外（`--events-dir` 下的 `profiles/`，所以 `--events-dir` 不能在工作区里）。`task` 用项目自己的 profile、写它指向的库，只给评测入口用（`evals/harbor_agent.py`、`evals/jaffle.py` 显式传）。临时 schema 跑完不删；agent 的 `list_tables`、目录和值字典不显示别的运行留下的 `da_run_*`，只显示本次运行自己的那个（和 dbt 自定义 schema 生成的 `<它>_<custom>`）。

- 数据源是配置里的 `[sources.<名字>]`。配置里没有时表单没有数据源，列出运行、读事件照常，提交运行返回 400。写法（相对路径从写它的配置文件所在目录算）：

  ```toml
  [sources.shop]
  kind = "duckdb"
  path = "shop.duckdb"

  [sources.warehouse]
  kind = "postgres"
  env = "WAREHOUSE_URL"          # 存连接串的环境变量名；连接串本身不写进文件
  dbt_project = "warehouse_dbt"  # 可选；dbt 类型的任务要求有
  ```

- **`[sources.<名字>].trial_write…`**（工单 170）：试运行写操作 `trial_write`，默认关；写了 `trial_write_env` 或 `trial_write_url`（二选一）才注册这个工具，见下面"试运行写操作"一节。
- 启动时校验：`kind` 只能是 `duckdb` 或 `postgres`；`duckdb` 要 `path`，`postgres` 要 `env`（必须是变量名，像连接串的拒绝）；`dbt_project` 给了就要存在；未知的表和键都拒绝；配了 `dbt_project` 的 DuckDB 数据源，库文件的路径必须写在 `dbt_project` 里面（按写的路径算，不跟符号链接：项目里的链接或链接目录下的文件都算在里面）；`--runs-dir` 和任何一个 `dbt_project` 互相包含（含相同）时拒绝启动，否则复制项目时会把工作目录复制进自己。提交时再查 DuckDB 文件存在、环境变量已设置。
- 每条运行 `<runs-dir>/<id>/` 放事件文件，`<runs-dir>/<id>/workspace/` 是工作目录：查数运行是空目录，DuckDB 原地只读；dbt 运行复制 `dbt_project`（不含 `target/`、`logs/`；符号链接复制成它指向的内容），DuckDB 文件一起复制，留在原相对位置（`profiles.yml` 用相对路径才会指向副本）。复制会跟进目录链接，所以项目里有指向 `--runs-dir`（或它的上级、下级）的目录链接时，这次提交返回 400，不复制。
- 同时只跑一条，再提交返回 409。取消只对本服务启动、还在跑的那条有效：按记录的进程号发 SIGTERM（运行在自己的进程组里，连同它起的工具进程），10 秒不退再 SIGKILL；返回运行结束时的概况。服务给自己启动的运行写 `<id>/web-run.json`（提交时的概况）；进程退出时组里剩下的进程一并停掉，没写 `result` 事件的记成"已取消"（本服务停的）或"失败"。服务正常退出时同样停掉在跑的那条。已知限制：服务被强杀时没机会记，那条运行一直显示运行中。
- 对话（工单 93，接口见 `tests/acceptance/test_chat_api.py` 开头的契约）：新建对话不选类型和数据源，每一轮把服务器配置里的全部数据源交给 agent（写进这一轮的配置文件 `<runs-dir>/<run_id>/config/<名字>.toml`，数据源只有名字、种类、DuckDB 路径或环境变量名）。对话目录是 `<runs-dir>/conversations/<id>/`：`conversation.json` 索引、各轮共用的 `workspace/`、会话存档 `claude-config/`（不进 `~/.claude`）。一条消息一轮、一个运行目录，运行列表、读事件、三栏运行页照常能看；第二轮起接着上一轮的 session。某轮在跑时再发的消息写进那个子进程的 stdin（插话），不开新一轮；"同时只跑一条"对表单和所有对话一起算，取消、服务退出时停进程的办法同上。命令行和表单跑的单次运行在对话列表里显示成只有一轮、不能追问的对话。已知限制：子进程写完 `result`、还没退出时发的消息仍算插话（返回 202），送不到。

### 试运行写操作（工单 170）

`trial_write` 让 agent 预览一组修改：`statements`（INSERT、UPDATE、DELETE、CREATE、ALTER……）在一个事务里按顺序执行，再执行 `checks`（同一事务里的查询，看得到改动），返回每条语句的命令状态（如 `UPDATE 3`）和每条检查的行（最多 `row_limit`，默认 1000、上限 10000、再受数据源 `max_rows` 限制），然后回滚，库里什么也不留下。每条语句和检查用数据源的 `query_timeout_seconds`。不是只读工具（同一轮里和别的调用串行）；多个数据源时要 `database` 参数，没打开的库报错并列出打开的库。

- **开关**：在 `[sources.<名字>]` 下写一个键（二选一，都写时退出 2）。都不写时工具列表、系统提示词都和以前一样。
  - `trial_write_env = "<变量名>"`（直连）：变量里是一个能写库的 Postgres 连接串。它只走 `--postgres-env` 那条路：进 SDK 子进程和 MCP server 的环境，不进命令行参数、不进 local 沙箱命令保留的变量（变量名的检查同 Postgres URL），事件文件里遮盖它的口令和地址。和 `--sandbox local`（或 `sandbox.backend = "local"`，网页运行同样）一起时拒绝开跑：local 沙箱的命令和 MCP server 是同一个用户，能从 `/proc/<pid>/environ` 读到连接串。单独启动的 `data-agent mcp-server --sandbox local` 同样拒绝。值必须是变量名，写成连接串时拒绝且不回显。用 Docker 沙箱，或用下面的服务。
  - `trial_write_url = "http://<主机>:<端口>"`（服务）：一个持有写库凭据的试运行服务（协议见 `src/data_agent/gateway.py` `ServiceTrialWriter`：`POST /trial`，JSON），地址里不能有用户、口令、查询串或片段。运行这边没有凭据，所以和 local 沙箱一起也可以。LSB 就用这个（见下）。
- **拒绝和报错**（两种后端相同）：
  - 事务控制语句在执行前就整组拒绝，一条都不执行：`BEGIN`、`START TRANSACTION`、`COMMIT`、`END`、`ROLLBACK`、`ABORT`、`SAVEPOINT`、`RELEASE`、`PREPARE TRANSACTION`、`COMMIT/ROLLBACK PREPARED`、`SET TRANSACTION`、`SET SESSION CHARACTERISTICS`。一个列表项里拼了几条语句时，按 Postgres 的词法（sqlglot，跳过引号、`$$`、注释里的分号）拆开逐条判断，再逐条用扩展协议执行（服务器一次只收一条语句，拆漏的会报错而不是执行）；每条执行后再查事务还开着，没开着（漏判的提交）就报错停下。
  - `DO` 块和 `CALL` 的存储过程静态看不出里面有没有提交，照常执行：在事务里提交会被 Postgres 拒绝（"invalid transaction termination"），工具返回这个错误。
  - 不能在事务里执行的语句（SQLSTATE `25001`：`VACUUM`、`CREATE INDEX CONCURRENTLY`、`CREATE DATABASE` 等）返回"cannot run inside a transaction block … so it cannot be previewed"，不重试、不换成自动提交。
  - 超时：每条语句由服务器的 `statement_timeout` 停下；语句自己改掉它（`SET statement_timeout = 0`）也没用，超时后再过 1 秒由工具从客户端取消。
  - 任何一条出错就停下回滚，返回是第几条（`statement 2`，一项拆成几条时 `statement 2, part 1`；检查是 `check 1`）和数据库的错误文字；超时返回 "timed out after Ns"。
  - 回滚不了的：序列的位置（`nextval`、`setval`、serial 和 identity 列）。写库角色缺的权限（如只有超级用户能设的参数）报 permission denied。

### LSB 试运行写操作（工单 170）

- **隔离方式**（工单 170 已定 1 的方案 B，Comments 里服务器计数后定"改 B"）：每道 LSB 任务的 compose 多一个服务 `trial-write`（`evals/livesqlbench.py` `compose`），用 `main` 镜像跑 `evals/livesqlbench_images/trial_write_service.py`，以试运行角色 `lsb_trial` 连本题的库。`lsb_trial` 不是超级用户，是表属主 `root` 的成员（`bootstrap-db-image.sh`），只对 agent 的克隆库有 CONNECT、TEMPORARY、CREATE 和各 schema 的 USAGE、CREATE（`db-entrypoint.sh`，克隆之后；`_template` 不对它开放）；预处理 SQL 以 `postgres` 建的表在克隆库里交给 `root`，和 dump 的表一样能改。它的口令是密钥：宿主变量 `LSB_PG_TRIAL_PASSWORD`，`da-remote benchmarks` 生成一次、追加进 `livesqlbench.env`（不替换）；建库镜像时作为 build secret `lsb_trial_password` 传入（同 `lsb_writer`），任务的 compose 文件里只在 `trial-write` 服务的环境写变量引用 `${LSB_PG_TRIAL_PASSWORD:?…}`，由 Harbor 宿主进程的 compose 替换。`main` 容器只拿到服务地址，没有任何新变量。
- **层**：`evals/profiles/layers/lsb/trial-write.toml`（E1）只写 `[sources.database] trial_write_url = "http://trial-write:8080"`，叠在 `lsb/sources.toml` 之后。地址是生成器的常量（`evals.livesqlbench.TRIAL_URL`），层不用知道库名；开跑前不连库、不要求别的变量。
- **已知限制**：沙箱命令能绕过工具直接调用服务（和工具的能力一样），但改动照样回滚，提交不了。语句以 `lsb_trial` 执行：只有超级用户能做的（服务器计数里 2 道题的 `SET`）返回 permission denied；验证阶段照旧以 `lsb_writer` 在新环境里判分，agent 对库做的什么都不影响判分。
- **改镜像**：`Dockerfile.main` 加 `sqlglot==30.8.0` 和服务脚本，`Dockerfile.db`、`bootstrap-db-image.sh`、`db-entrypoint.sh` 加角色：`image_version` 变了，所有镜像重建、任务重新生成。
- **服务器检查**：`livesqlbench readonly` 另起 `trial-write` 容器（口令按变量名从宿主环境传），在 `main` 里查：`lsb_trial` 不带口令或用上游默认口令连不上；经服务预览一条 UPDATE 后另开连接查不到改动；预览 `CREATE TABLE`、`CREATE FUNCTION`（`public` 里）和对 `root` 的表 `ALTER TABLE` 能成功，之后表不在；`COMMIT`（单独一条、和 UPDATE 拼在一个字符串里）被拒绝且什么都没留下；`main` 的环境、各进程的环境和命令行、`/app` 下的文件里都没有写库口令和试运行口令。`check` 查 `main` 镜像能 import sqlglot、有服务脚本。

### 设置存储（工单 158）

配置里的键分两类（settings spec S7，`config.is_settings_key`）：

- **设置类**：`[roles]`、`[mcp]`、`[skills]`、`[plugins]`、`[limits]`（含 `effort`）、`sandbox.network`、`[instructions]`（含新的 `instructions.text`，一段直接写的说明，接在 `files` 的说明后面进提示词的 `## Instructions`），和新的 `[chat]`：`chat.sources`（这一层开放哪些 `[sources.*]`，不写 = 全部）、`chat.mcp`（开放哪些 `[mcp.servers.*]`，不写 = 全部）。这些按作用域存进数据库，盖过文件。
- **部署层**：其他所有键（`[server]`、`[sources.*]`、`[models.*]`、`[policy]`、`[im.*]`、`[sandbox]` 除 `network`、`[layers]`、`[prompts]`、`[trace]`、`[memory]`），和密钥，只从文件和环境变量来，存储拒绝写。

存储是一个 sqlite 文件（`[server].db_path`，`web` 默认 `<runs_dir>/settings.sqlite`；备份 = 复制这个文件），按作用域各存一份覆盖：`org`；`workspace:<平台>:<id>`；`channel:<平台>:<工作区 id>:<频道 id>`；`user:<平台>:<用户 id>`。

- **启动**：`data-agent web` 在开始监听前打开它：文件不存在就新建，用配置文件里写了的设置类键播种组织层（代码默认和部署层的键不进去）；以后启动不再播种，改文件不会改库。库带版本号（`PRAGMA user_version`），旧版本启动时自动升级；比代码新的版本拒绝启动。组织层里有超出 `[policy]` 的值时启动照常，stderr 打一行 `warning:` 点名键，之后每次运行返回 400，直到改掉（在设置页改，160）。
- **每次运行开始解析一次**：代码默认 < 文件 < 数据库（组织 < 工作区 < 频道，或私聊和网页的 组织 < 工作区 < 个人）< 单次覆盖，`[policy]` 最后：存储或覆盖里的值超出 `[policy]`（`policy.network = false` 时的联网、`disabled_models` 里的模型、超过 `policy.max_budget_usd` 的预算）、`chat.sources`/`chat.mcp` 写了部署里没有的名字，都拒绝并点名键，不悄悄换成允许的值。环境变量（`DATA_AGENT_MODEL`）和命令行参数照旧盖过文件，也盖过数据库。个人层只算行为类（`instructions.*`、`limits.effort`）；个人层写的访问和花费类键存得进，解析时不算。线程里的 Skill 和说明按线程开始时的固定（`Settings.pin`，161 用）。
- **网页、对话、IM 的运行**：服务器每次起运行时解析，写进运行目录的配置文件 `<runs-dir>/<run_id>/config/<名字>.toml`（经 `--config` 交给子进程）；这份文件不带 `server.db_path`，子进程不再读库。只写 `chat.sources`、`chat.mcp` 开放的数据源和 MCP 服务器；表单选了没开放的数据源返回 400。网页登录之前（159）网页运行按组织层解析；IM 的回合也按组织层，频道和工作区的作用域等 161 把工作区 id 带进消息。
- **单独的 `data-agent run`**：只有配置文件**写了** `[server].db_path` 且文件存在时读它的组织层（只读，不新建、不升级、不播种）；没写或文件不在时只读文件。评测的配置文件不写 `[server]`，所以评测不读库。
- **`config show`**：有存储时（`[server].db_path`，没写时 `[server].runs_dir` 下的 `settings.sqlite`）默认显示组织层，来源列标 `org`；`--im-workspace workspace:...`、`--channel channel:...`、`--user user:...` 看那个作用域的链（只给频道时工作区从频道 id 推出）。`--workspace DIR` 仍是找项目级配置的目录。文件和组织层不一致的键在最后列出来：`#   <键>: the files give <文件的值>, the store <库的值>`；生效的是库的值。
- **改动记录**：每次写入记一条：谁（`<平台>:<用户 id>`；播种记 `config:files`）、何时、哪层、哪个键、改前改后；密钥类（名字以 `api_key`、`token`、`password`、`secret` 结尾，或 `Authorization` 等带凭据的头）只记"改过"，不记值。设置的 HTTP 接口和"用文件的值覆盖"按钮是 160 的，存储层的函数是 `Store.use_file`。

### Memory（工单 175–181）

按数据源记住口径和事实，整个部署共用，管理员批准后才生效（`.scratch/memory/spec.md`、ADR-0013；用法概览见 README 的 "Memory"）。

- **开关**：部署配置 `[memory] enabled = true`，默认 `false`（部署层的键，只从文件来，设置页和库改不了；`deploy/config.example.toml` 里打开）。
- **生效条件**（三个同时满足）：`memory.enabled` 打开；是服务端发起的网页对话或 Slack 对话；用 Docker 沙箱。其他入口一律关：`data-agent run` 单次运行、网页上旧的单次运行表单、Telegram、Discord，以及所有评测入口（包括 DAB 直接调用的 `build_options`）。关的时候读取、`remember` 工具、系统提示词里讲提议的那一节都没有，`sdk_env` 带 `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`。每次运行的 `version` 事件里 `memory` 写实际状态和关闭原因（`disabled`、`platform`、`unsafe_location`、`snapshot_failed`，单次运行和评测是 `no_snapshot`）。
- **拒绝启动**：`memory.enabled` 打开时，`data-agent web` 在下面几种情况退出 2 并说明原因：
  - `[sandbox].backend = "local"`：local 沙箱的命令就在服务器上跑，读得到设置库；
  - 运行目录（快照放在这里）或设置库（`[server].db_path`）落在 agent 读得到的目录里（数据源的 docs、内置 Skill 目录、`[skills].dirs`、`[plugins].dirs`，以及这些目录里的链接指向的目录），或这样的目录落在运行目录里（服务器自己的 git 拉取目录除外）；
  - 设置库在某次运行的工作区里。

  这些检查在启动时做，每次运行开始时按这一轮的设置再做一次；运行开始时不满足就只关这一轮的 Memory（`unsafe_location`），不让运行失败。
- **存在哪里**：记忆和待批的建议存在设置库（`[server].db_path`，默认 `<runs_dir>/settings.sqlite`）里，备份就是复制这个文件。每一轮开始时服务端生成这一轮专用的快照 `<runs_dir>/<运行 id>/memory-<随机名>/MEMORY.md`（只含这一轮开放的数据源，按数据源分节，每条记忆一行 `- [<kind> #<id>] <text>`，`#` 后是记忆 id，模型据此给 `remember` 的 `replaces` 传要替换的那条；每节不超过 6 KB、40 行（按带 id 的渲染文本算）；合起来超过 24 KB 或 190 行时按配置里的数据源顺序整节舍弃排在后面的，记进事件），经 `autoMemoryDirectory` 交给 CLI。快照生成失败时这一轮不带记忆跑，不失败。
- **写入**：agent 用 `remember` 工具提议（每次运行最多 3 条）。口径（`definition`、`preference`）只能来自用户在对话里的明确声明，引用消息 id；事实（`table`、`pitfall`）要引用本次运行一次成功的 `query_database` 结果。运行成功结束（有成功的 `result` 和 `answer`）后服务端校验、去重，存成"待批"、"重复"或"拒收（附原因）"；运行出错、取消、超时时候选作废。对话页每轮下面显示提议存了没有。
- **权限**：普通用户在设置页的 Memory 一节只看得到自己能用的数据源（`chat.sources` 给他开放的）的生效记忆文本；待批的建议、证据，以及批准、拒绝、编辑、删除只有组织管理员能做（`[server].org_admins`；local 模式下就是本人）。编辑等于以管理员身份新建一条替换旧条。单次运行里的 `remember` 调用和 `memory_proposal` 事件沿用这次运行的查看权限。
- **数据源的身份是名字**：改名或删除数据源后，旧名字下的记忆成了孤儿，不能批准，也不注入。换数据源就换名字。
- **生效时机**：变更（批准、编辑、删除、关闭开关）只保证对之后新建的对话生效。已有对话的后续轮次（`--resume` 接着上一轮的 session）不保证拿到新的记忆；关闭开关也清不掉已经注入进对话历史的内容。
- **`--resume` 实测**（2026-12-08，服务器，main `d95a94f`，一次观察，不作承诺）：对话 A 第 1 轮的快照为空；随后批准一条新口径；第 2 轮的进程参数带 `--resume`（同一个 session），运行目录里有新生成的快照、含这条口径，回答用上了它，与 DuckDB 直接算的一致。也就是这一次里，续接的轮次也读到了每轮新生成的快照。CLI 什么时候重读 auto memory 是它自己的行为，升级后可能变，所以不当成保证。

密钥只放在仓库外的 `~/.config/data-agent/env`（照 `.env.example` 填，`chmod 600`），`make test-integration` 读取；不放仓库里的 `.env`，不贴进对话或文档。

`make test-integration` 只在本机手动跑（CI 和服务器都不跑）。其中的 Postgres 用例（`tests/test_postgres.py`、`tests/test_eval_jaffle.py`、`tests/test_db_facts.py`、`tests/test_verifier_v2_tools.py` 和接缝 B 的 Postgres 变体，2026-11 共 32 个）要环境变量 `DATA_AGENT_TEST_POSTGRES_URL` 指向一个本机临时库，没设就失败。要跑时用 colima 起一个临时容器：`postgres:17`，只绑 127.0.0.1，随机密码，跑完删容器；每个 worktree 用自己的库名或端口。

## 外部 MCP server（工单 116）

用法、校验规则和风险见 README 的 "External MCP servers"。server 由配置的 `[mcp]` 给出（`file = "<JSON 路径>"` 或内联 `[mcp.servers.<名字>]`，见"配置文件"一节）。JSON 文件放在仓库外，示例里只写 `${DATA_AGENT_MCP_*}` 引用，不写任何真实值。变量的值写进 `~/.config/data-agent/env`，运行前加载：`set -a && . ~/.config/data-agent/env && set +a`。

### MongoDB（stdio，本机 docker）

1. `colima start`，然后 `docker info` 能通。MongoDB MCP 的镜像钉在 `mongodb/mongodb-mcp-server:3.3.0`，用 `docker pull mongodb/mongodb-mcp-server:3.3.0` 预先拉好，这样第一次运行不用等下载。
2. 演示库：起一个只挂在自建 docker 网络上的 mongo 容器，再把 `tests/fixtures/mcp/support_tickets.json` 导进 `support.tickets`：

   ```bash
   docker network create da-mcp-demo
   docker run -d --rm --name da-mcp-mongo --network da-mcp-demo mongo:8.0
   docker exec da-mcp-mongo mongosh --quiet support --eval "db.tickets.insertMany($(cat tests/fixtures/mcp/support_tickets.json))"
   ```

3. 连接串写进 env 文件：`DATA_AGENT_MCP_MONGO_URL=mongodb://da-mcp-mongo:27017/support`。MCP server 也跑在 `da-mcp-demo` 网络上，所以按容器名就能连到 mongo。
4. 配置（例如 `~/.config/data-agent/mcp-mongo.json`）：

   ```json
   {
     "mcpServers": {
       "mongo": {
         "type": "stdio",
         "command": "docker",
         "args": ["run", "--rm", "-i", "--network", "da-mcp-demo",
                  "-e", "MDB_MCP_CONNECTION_STRING", "-e", "MDB_MCP_READ_ONLY", "-e", "MDB_MCP_TELEMETRY",
                  "mongodb/mongodb-mcp-server:3.3.0"],
         "env": {
           "MDB_MCP_CONNECTION_STRING": "${DATA_AGENT_MCP_MONGO_URL}",
           "MDB_MCP_READ_ONLY": "true",
           "MDB_MCP_TELEMETRY": "disabled"
         },
         "allowedTools": ["find", "aggregate", "count", "list-collections", "collection-schema", "list-connections"]
       }
     }
   }
   ```

   - `MDB_MCP_READ_ONLY=true` 时只注册 18 个只读工具；设成 `false` 会多出 `insert-many` 等写入工具。
   - 3.3.0 的查询工具要传 `connectionId`，所以清单里要有 `list-connections`。
   - 这个 server 默认发遥测，`MDB_MCP_TELEMETRY=disabled` 把它关掉。
   - 以上三条都在工单 115 用 MCP 客户端实测过。
   - 用 `DOCKER_HOST` 找 daemon 的机器，要在 `env` 里加 `"DOCKER_HOST": "..."`，因为包装命令不带这个变量。colima 靠 `~/.docker` 下的 context 找 daemon，不需要它。
5. 运行：`uv run data-agent run --type query --config mcp-mongo.toml --duckdb shop.duckdb --workspace work --events-dir events --task "..."`，`mcp-mongo.toml` 里写 `[mcp]` 一行 `file = "~/.config/data-agent/mcp-mongo.json"`。
6. 用完清理：`docker rm -f da-mcp-mongo && docker network rm da-mcp-demo`。

### GitHub（http，只读）

1. 在 GitHub 上建一个只读的 fine-grained personal access token，权限只给公开仓库的读取。把它写进 env 文件：`DATA_AGENT_MCP_GITHUB_TOKEN=...`。
2. 配置（例如 `~/.config/data-agent/mcp-github.json`）：

   ```json
   {
     "mcpServers": {
       "github": {
         "type": "http",
         "url": "https://api.githubcopilot.com/mcp/readonly",
         "headers": {"Authorization": "Bearer ${DATA_AGENT_MCP_GITHUB_TOKEN}"},
         "allowedTools": ["*"]
       }
     }
   }
   ```

   依据是 GitHub 官方文档（2026-11-23 访问）：
   - [`docs/remote-server.md`](https://github.com/github/github-mcp-server/blob/main/docs/remote-server.md)：远程地址是 `https://api.githubcopilot.com/mcp/`，"Add `/readonly` to the end of any URL to restrict the tools in the toolset to only those that enable read access"。也可以改用请求头 `X-MCP-Readonly`、`X-MCP-Toolsets`（例如 `"issues"`）。
   - [README](https://github.com/github/github-mcp-server) 的 "Using a GitHub PAT"：PAT 用请求头 `"Authorization": "Bearer <PAT>"` 传。

   用 `/readonly` 端点时 `["*"]` 也只包括读工具。要更窄，就列出具体工具名（官方示例里有 `issue_read`、`get_file_contents`）。完整工具清单本工单没有核实（未确认）。
3. 运行示例：`uv run data-agent run --type query --config mcp-github.toml --duckdb shop.duckdb --workspace work --events-dir events --task "..."`，`mcp-github.toml` 里写 `[mcp]` 一行 `file = "~/.config/data-agent/mcp-github.json"`。

### 已知限制

- 写入类工具没有调用前确认：列进清单就能直接调用。
- stdio server 跑在宿主机上，不在沙箱里，网络也不受 `--network` 控制。
- 外部工具的入参和输出会进事件文件；打开 trace 导出时还会进用户自己的 Langfuse。
- 凭据进 argv：SDK 0.2.168 把 `mcp_servers` 整个序列化成 CLI 的 `--mcp-config` 参数，所以 http server 展开后的请求头在 CLI 的命令行里，本机能列进程的用户看得到。stdio server 的值不在 argv 里：它们经 CLI 的环境传给包装命令，包装再从配置文件读出自己的 `env`。

## Slack 机器人（工单 131）

用法、权限和已知限制见 README 的 "Slack"。下面是建 Slack app 的步骤。没有注明出处的地方都是在 2026-11-24 读 Slack 官方文档（docs.slack.dev）核对过的，查不到的标了"未确认"。仓库里不写任何真实 token、工作区名或用户 id。

1. **建 app**：打开 <https://api.slack.com/apps>，选 Create New App，选工作区（[App settings quickstart](https://docs.slack.dev/app-management/quickstart-app-settings)）。2026-11-25 的创建页分 "From a template"（AI agent、Starter app）和 "From scratch"（Paste a manifest、Pick features）；选 **Paste a manifest**，贴下面的 YAML，第 2 步的 app-level token 和第 3–6 步的设置就一次配好（字段名照 [App manifest 参考](https://docs.slack.dev/reference/app-manifest)）。不选 AI agent 模板：它带 assistant 的 scope 和事件，本机器人用不到。manifest 生成不了 app-level token，第 2 步的 token 仍要手动生成；之后接着做第 7 步。2026-11-25 真实验收用的就是这份 manifest。

   ```yaml
   display_information:
     name: data-agent
   features:
     app_home:
       home_tab_enabled: false
       messages_tab_enabled: true
       messages_tab_read_only_enabled: false
     bot_user:
       display_name: data-agent
       always_online: true
   oauth_config:
     scopes:
       bot:
         - chat:write
         - im:history
         - channels:history
   settings:
     event_subscriptions:
       bot_events:
         - message.im
         - message.channels
     interactivity:
       is_enabled: true
     socket_mode_enabled: true
     org_deploy_enabled: false
     token_rotation_enabled: false
   ```

   要用私有频道或多人私聊，在 `scopes.bot` 加 `groups:history` / `mpim:history`，在 `bot_events` 加 `message.groups` / `message.mpim`。第 2–6 步是手动配置时的做法，也说明 manifest 每一项的来由。
2. **打开 Socket Mode**：在 app 设置的 Socket Mode 页打开 Enable Socket Mode。打开时设置页会引导你生成 app-level token，也可以在 Basic Information → App-level tokens 里生成，token 以 `xapp-` 开头。给 token 加 scope `connections:write`。这个 scope 的依据是工单 131 读的 [connections:write](https://docs.slack.dev/reference/scopes/connections.write) 页（"Grants permission to generate websocket URIs and connect to Socket Mode"）；Socket Mode 页和 [apps.connections.open](https://docs.slack.dev/reference/methods/apps.connections.open) 页都没提它，后者写的是 "No scopes required"，只要 app-level token。Socket Mode 下，事件和交互都不需要、也不能填 Request URL。Socket Mode 的 app 不能上公开的 Slack Marketplace。（[Using Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode)）
3. **Bot scopes**：在 OAuth & Permissions 的 Bot Token Scopes 里加这些：
   - `chat:write`：发消息、编辑消息（[chat.postMessage](https://docs.slack.dev/reference/methods/chat.postMessage)）。
   - `im:history`：私聊。
   - `channels:history`：公开频道。
   - `groups:history`：私有频道（要用的话再加）。
   - `mpim:history`：多人私聊（要用的话再加）。

   每个 scope 对应的事件见第 4 步。
4. **订阅事件**：在 Event Subscriptions 打开 Enable Events，在 Subscribe to bot events 里加：
   - `message.im`（要 `im:history`）
   - `message.channels`（要 `channels:history`）
   - `message.groups`（要 `groups:history`）
   - `message.mpim`（要 `mpim:history`）

   出处见 [message 事件](https://docs.slack.dev/reference/events/message)和各子页。**不要**订阅 `app_mention`：机器人从 `message.*` 里判断有没有被 @，再订阅一遍，同一条 @ 就会收到两次。`message.*` 里带 `bot_id` 或 `subtype` 的事件（机器人发的、编辑、删除）都丢掉。官方文档写了 bot 发的消息带 `bot_id`（[bot_message](https://docs.slack.dev/reference/events/message/bot_message)），但没写机器人会不会收到自己发的消息（未确认，真实验收时看日志）。
5. **打开私聊**：App Home → Show Tabs，打开 Messages Tab（[App Home](https://docs.slack.dev/surfaces/app-home)）。不打开的话，用户没法私聊机器人。设置页里可能还有一个 "Allow users to send Slash commands and messages from the messages tab" 勾选框，官方文档里没查到（未确认），看到就勾上。
6. **打开交互（按钮）**：Interactivity & Shortcuts 里打开 Interactivity。Socket Mode 下不用填 Request URL（[Handling user interaction](https://docs.slack.dev/interactivity/handling-user-interaction)）。点按钮后要在 3 秒内确认，机器人收到就先确认。
7. **装进工作区，拿 bot token**：Install App → Install to Workspace。装好后在 OAuth & Permissions 页的 OAuth Tokens 下面有 Bot User OAuth Token，以 `xoxb-` 开头（[App Home](https://docs.slack.dev/surfaces/app-home)、[App settings quickstart](https://docs.slack.dev/app-management/quickstart-app-settings)、[Tokens](https://docs.slack.dev/authentication/tokens)）。以后改了 scope 要重新安装（未确认）。
8. **写进 env 文件**：`~/.config/data-agent/env` 里加两行（`chmod 600`）。

   ```bash
   DATA_AGENT_SLACK_BOT_TOKEN=...   # xoxb-...
   DATA_AGENT_SLACK_APP_TOKEN=...   # xapp-...
   ```

   启动前加载：`set -a && . ~/.config/data-agent/env && set +a`。
9. **填允许名单**：自己的 member id 的找法是在 Slack 里打开自己的 profile，点 ⋮，选 Copy member ID（[App Home](https://docs.slack.dev/surfaces/app-home) 里的说法）。把它填进配置文件 `[im.<平台>]` 的 `allowed_users`（格式见 README）。
10. **把机器人拉进频道**：在频道里 `/invite @<机器人名>`。机器人只看得到它在的频道（这一步没查到官方出处，未确认）。

第 8 步只是本仓库自己的约定，没有外部出处。

几点说明：

- Slack bot 没有能用的 typing 提示。旧的 RTM API 有（[Legacy RTM API](https://docs.slack.dev/legacy/legacy-rtm-api)："Granular permission Slack apps cannot use the RTM API"），但新的 app 用不了；[`assistant.threads.setStatus`](https://docs.slack.dev/reference/methods/assistant.threads.setStatus) 只给 AI 类 app 用。所以机器人不显示 typing，进度看状态消息。
- 断线由 slack_sdk 自己重连。bot token 错了，启动时 `auth.test` 就失败，日志里写一行，机器人不起来，网页照常可用。连不上 Socket Mode（例如 app token 错了）时，slack_sdk 每 10 秒重试一次，每次写一行日志。
- Press 是否私聊，按频道 id 以 `D` 开头来判断（未确认，真实验收时核对）。

## Telegram 机器人（工单 132）

用法、权限和已知限制见 README 的 "Telegram"。下面是建 bot 的步骤。引文都是 2026-11-25 读 Telegram 官方文档（core.telegram.org）核对过的，查不到的标了"未确认"。仓库里不写任何真实 token、机器人用户名或用户 id。

1. **建 bot，拿 token**：在 Telegram 里找 @BotFather，发 `/newbot`。它会问名字和用户名，用户名要以 `bot` 结尾，然后给出 token（[Creating a new bot](https://core.telegram.org/bots/features#creating-a-new-bot)："@BotFather will ask you for a name and username, then generate an authentication token for your new bot"）。token 丢了或泄露了，在 BotFather 里发 `/token` 重新生成（同一页）。把它写进 `~/.config/data-agent/env`（`chmod 600`）：

   ```bash
   DATA_AGENT_TELEGRAM_BOT_TOKEN=...
   ```

   启动前加载：`set -a && . ~/.config/data-agent/env && set +a`。变量名是本仓库自己的约定（前缀 `DATA_AGENT_TELEGRAM_`），没有外部出处。
2. **关掉 Group Privacy**（要在群里用时）：默认的隐私模式下，机器人在群里只保证收到给它的命令和回复它消息的消息（[Privacy mode](https://core.telegram.org/bots/features#privacy-mode)："only see relevant messages and commands"），文档没写普通的 `@机器人` 能不能收到。所以在 BotFather 里发 `/setprivacy`，选这个 bot，选 Disable（[Edit settings](https://core.telegram.org/bots/features#edit-settings) 只写了 "/setprivacy – set which messages your bot will receive when added to a group"，选项的名字未确认）；也可以发 `/mybots` → 选 bot → Bot Settings → Group Privacy → Turn off（这条菜单路径官方文档没写，未确认）。另一种做法是把机器人设为群管理员：文档写 "bot admins always receive all messages"（同一节）。
3. **已经在群里的机器人要移出再拉回**：改了隐私模式后，"the bot will need to be re-added to the group for this change to take effect"（[Privacy mode](https://core.telegram.org/bots/features#privacy-mode)）。
4. **填允许名单**：用带 `[im.telegram]` 的配置起 `data-agent web` 后，私聊机器人一次。不在名单里的人私聊它，会收到一条"未授权"的回复，里面有自己的数字用户 id。把这个数字填进配置文件 `[im.<平台>]` 的 `allowed_users`（格式见 README），重启。这一步是本仓库的行为（`src/data_agent/im/adapter.py`），没有外部出处。

几点说明：

- 机器人用长轮询（`getUpdates`），不需要公网地址。启动时先调 `getMe`：token 错了或者这时连不上 Telegram，日志里写一行，机器人不起来（要重启 `data-agent web` 才会再试），网页照常可用。启动之后再断线，aiogram 退避重试 `getUpdates`，每次写一行日志。
- 机器人启动时用 `setMyCommands` 把 `/new` 放进命令菜单。

## Discord 机器人（工单 133）

用法、行为和已知限制见 README 的 "Discord"。下面是建 Discord app 的步骤。没有注明的地方都是 2026-11-25 读 Discord 官方开发者文档（`discord.com/developers/docs/...` 现在跳转到 `docs.discord.com/developers/...`）核对过的，查不到的标了"未确认"。仓库里不写任何真实 token、服务器名或 id。

1. **建应用，拿 bot token**：打开 <https://discord.com/developers/applications>，New Application，填名字后按 Create。新建的应用默认就带一个 bot user。在应用的 Bot 页，Token 下面点 Reset Token 生成 token。token 只显示这一次，之后要看只能重新生成（[Getting started](https://docs.discord.com/developers/quick-start/getting-started)：“Newly-created apps have a bot user enabled by default.”，“You won't be able to view your token again unless you regenerate it”）。侧栏的页名以页面为准（未确认）。
2. **打开 Message Content Intent**：还在 Bot 页，"Privileged Gateway Intents" 一节里打开 Message Content Intent（[Gateway → Privileged Intents](https://docs.discord.com/developers/events/gateway)：“toggle the privileged intents on the **Bot** page under the "Privileged Gateway Intents" section”）。不打开的话，频道消息的内容字段是空的，例外是私聊、@ 了机器人的消息和机器人自己的消息。机器人请求了这个 intent 而设置里没打开时，gateway 用 close code 4014 断开连接，`start` 报错，日志里写一行，网页照常可用。
3. **生成邀请链接**：在应用的 OAuth2 页用 URL 生成器，scope 选 `bot` 和 `applications.commands`（[OAuth2 → Bot Authorization Flow](https://docs.discord.com/developers/topics/oauth2)；[Getting started](https://docs.discord.com/developers/quick-start/getting-started) 的 Guild Install 也是这两个 scope）。权限选这五项：
   - View Channels（`VIEW_CHANNEL`）
   - Send Messages（`SEND_MESSAGES`；它不包括在线程里发消息）
   - Read Message History（`READ_MESSAGE_HISTORY`）
   - Create Public Threads（`CREATE_PUBLIC_THREADS`）
   - Send Messages in Threads（`SEND_MESSAGES_IN_THREADS`）

   权限的出处是 [Permissions](https://docs.discord.com/developers/topics/permissions)。那一页只列 API 的名字，并写明客户端里的叫法可能不同；上面括号前的界面名称未确认。"URL 生成器"这个界面名在文档里也没查到（未确认），以开发者后台的页面为准。
4. **邀请进测试服务器**：在浏览器里打开生成的链接，选 Add to server，选测试服务器，照提示装好（[Getting started → Installing your app](https://docs.discord.com/developers/quick-start/getting-started)）。机器人只能经 OAuth2 加进服务器，不能接受普通邀请（[OAuth2](https://docs.discord.com/developers/topics/oauth2)：“Bots are added to guilds through the OAuth2 API, and cannot accept normal invites.”）。
5. **填允许名单**：在 Discord 的用户设置 → 高级（Advanced）里打开开发者模式（Developer Mode），然后右键自己的头像或名字，选 Copy User ID。把这个数字 id 写成字符串，填进配置文件 `[im.discord]` 的 `allowed_users`（格式见 README）。这一步的菜单路径未确认：Discord 帮助中心的文章（support.discord.com）拒绝了自动抓取，没读到原文。
6. **写进 env 文件**：`~/.config/data-agent/env` 里加一行（`chmod 600`）：

   ```bash
   DATA_AGENT_DISCORD_BOT_TOKEN=...
   ```

   启动前加载：`set -a && . ~/.config/data-agent/env && set +a`。这一步只是本仓库自己的约定，没有外部出处。

几点说明：

- `/new` 是全局斜杠命令。机器人连上以后会对比 Discord 上已有的全局命令，不一样才同步。全局命令同步后多久出现在客户端里，文档没写（未确认）；[Application Commands](https://docs.discord.com/developers/interactions/application-commands) 只写了服务器命令立即生效。
- 线程：Discord 规定从消息建的线程和消息同一个 id，线程名 1–100 字符（[Channel → Start Thread from Message](https://docs.discord.com/developers/resources/channel)）。线程一天没有消息就归档。[Threads](https://docs.discord.com/developers/topics/threads) 写的是 “Sending a message will automatically unarchive the thread, unless the thread has been locked by a moderator.”，还写了归档的线程里不能用应用命令（`/new`）。用户在归档线程里回复的实际表现，在真实验收时看一次。
- 单条消息最长 2000 字符（[Message → Create Message](https://docs.discord.com/developers/resources/message)）。按钮交互要在 3 秒内响应，机器人收到后先 defer（[Receiving and Responding](https://docs.discord.com/developers/interactions/receiving-and-responding)）。
- 断线由 discord.py 自己重连。token 错了，启动时登录就失败（`LoginFailure`），日志里写一行，机器人不起来，网页照常可用。discord.py 的 DEBUG 日志会写请求的方法、URL 和请求体，不写请求头，所以 token（在 `Authorization` 头里）不会进日志；这一点有测试。

## IM 里的设置（settings 工单 161）

机器人按消息所在的作用域取设置（`.scratch/settings/spec.md`）：频道里用"组织 → 工作区 → 频道"，私聊用"组织 → 工作区 → 本人"。工作区是 Slack 工作区、Discord 服务器或一个 Telegram bot；频道是 Slack 频道、Discord 频道或 Telegram 群。设置在网页设置页里改（工单 160），IM 里只有下面几样。下面的链接都要配置 `[server].public_url`，没配时 `!configure` 会说明，回答也不带链接。

- **打开设置页**：Slack 里 `@机器人 !configure`，Telegram、Discord 里用 `/configure`（机器人启动时注册这个命令，和 `/new` 一样）。机器人回一个链接 `<public_url>/settings?scope=<作用域>`，只有发命令的人看得到：Slack 是 ephemeral 消息，Discord 是斜杠命令的 ephemeral 回复，Telegram 是私聊。频道里不留任何消息。Telegram 要用户先私聊过 bot 才能给他发私聊，发不出去时机器人在群里回一句"先私聊我一次"，这句不带链接。
- **临时覆盖**：消息开头写 `model=<名字>`、`effort=<档位>`、`source=<数据源>`、`mcp=<名字>[,<名字>...]`，用空格隔开，后面才是问题，例如 `@机器人 model=deepseek-v4-pro effort=high 上个月多少订单？`。覆盖对整个线程有效，直到再改；`<键>=default` 撤销。只写覆盖、不写问题的消息，机器人只确认，不起运行。模型和 effort 必须在 `[policy]` 允许的范围内，effort 还要是该模型 `efforts` 里有的；数据源和 MCP 只能从本频道已开放的里挑，挑的范围只能收窄。越界时机器人回复"不允许"并说明原因，不会起运行，线程原来的覆盖保持不变。服务器环境里设了 `DATA_AGENT_MODEL` 时，模型由它固定（每次运行都会重新应用这个变量），所以 `model=` 会被拒绝。线程第一次运行时固定 Skill 和说明，之后频道改了说明，这个线程也不变；`/new` 开新会话后重新固定，覆盖也清空。覆盖记在运行的 `config` 事件里。
- **在网页打开**：每次回答结尾带 `<public_url>/runs/<运行 id>`。链接本身不带权限，打开时要登录（工单 162）。
- **频道改动公告**：频道层的设置被改时，不管是谁、从哪里改的，机器人在那个频道发一条"谁把哪个键从什么改成什么"。密钥类的键只写"改过"。
- **是否要 @**：频道设置 `chat.require_mention = false` 后，频道里不 @ 机器人的消息也会起运行。不设时照旧，要 @ 或在机器人的线程里。

**多个 Slack 工作区**：每个工作区一个 bot，各用一套 token，各走一条 Socket Mode 连接（spec S5）。`[im.slack]` 里只留 `allowed_users`，这张名单对所有工作区通用：

```toml
[im.slack]
allowed_users = ["U012ABCDEF"]

[im.slack.workspaces.acme]
team_id = "T0123ACME"
bot_token_env = "DATA_AGENT_SLACK_ACME_BOT_TOKEN"
app_token_env = "DATA_AGENT_SLACK_ACME_APP_TOKEN"
```

每个工作区都要照上面"Slack 机器人"一节装一次 app，拿到自己的两个 token。token 的变量名都要以 `DATA_AGENT_SLACK_` 开头。任何一个变量没设，服务器启动时就会报错，错误里写出这个变量名。用了 `workspaces` 之后，`[im.slack]` 里就不能再写 token 键。已知限制：cloud 模式下 Sign in with Slack 仍然只认 `[im.slack].team_id` 这一个工作区，权限检查用的是第一个工作区的 bot token（这部分在 `cli.web_login`，归登录工单）。

**Slack scope**：`chat.postEphemeral` 要的是 `chat:write`，上面的 manifest 已经有了（[chat.postEphemeral](https://docs.slack.dev/reference/methods/chat.postEphemeral)，2026-11-28 读："Bot token: chat:write"），本工单不需要再加 scope。消息里工作区的 id 取事件自带的 `team` 字段，不用调 API。频道成员和管理员的查询（`users:read`、`channels:read`）是工单 159 网页权限检查用的，不是 IM 这里用的。ephemeral 消息发在频道里，不发进线程：文档写了 "Ephemeral messages in threads are only shown if there is already an active thread"，而顶层的 `@机器人 !configure` 还没有线程。

## 以后才要

| # | 资源 | 用于 |
|---|---|---|
| 6 | Harbor Hub 账号 | 上榜提交（人做），data-eng-bench 提交要 Hub 上的 job 链接 |
| 7 | 服务器上的 PostgreSQL ≥17.5、MongoDB 8（用 Docker 起） | 工单 13 DAB；jaffle-shop（工单 08）在本地用 colima 起。服务器上由 `da-remote benchmarks` 起（工单 21） |
| 8 | DAB 数据（`dataset_manifest.tsv` 36 个文件约 13 GB） | 工单 13；服务器上由 `da-remote benchmarks` 下载并校验（工单 21） |
| 9 | Langfuse 项目（Cloud US 区，或自托管）的一对 API key | 可选的 trace 导出（`.scratch/observability/spec.md`）。三个变量 `DATA_AGENT_LANGFUSE_PUBLIC_KEY`、`DATA_AGENT_LANGFUSE_SECRET_KEY`、`DATA_AGENT_LANGFUSE_BASE_URL` 都设了才导出，缺一个就什么都不发。本机写进 `~/.config/data-agent/env`；服务器上**由人**加进服务器的 env 文件（agent 不读也不写它），Harbor 的 trial 从那里经 `evals/harbor_agent.py` 拿到，只有 `--trace` 且这道题第一个 trial 才传进容器。Cloud 和自托管只差 `BASE_URL`。往 Cloud 只发公开演示数据（jaffle-shop、仓库夹具、公开榜单） |

不需要：GPU、云数仓账号。

## LiveSQLBench（工单 128）

服务器上由 `da-remote benchmarks` 准备，都在 `da-benchmarks/livesqlbench/` 下（`python -m evals livesqlbench prepare`）：

- **公开数据**：HF `birdsql/livesqlbench-base-lite`，钉在 revision `507d7d98f477b9d6a990628ea021bd2501cfd6e2`，放在 `data/`（`livesqlbench_data.jsonl` 和 18 个库各自的 `db_assets` 三个文件）。已在的文件不再下载。
- **dump**：Google Drive 文件 `1QIGQlRKbkqApAOrQXPqFJgUg8rQ7HRRZ`（上游 `LiveSQLBench-CLI/README.md:53`），用 `uv run --with gdown==5.2.0` 下载到 `dump/archive`。上游没有校验和：第一次下载时把 sha256 记进 `dump/archive.sha256`，之后每次比对，对不上就停。解开到 `dumps/`。
- **镜像**：每个库一个 `da-lsb-db-<db>:<版本>`（`postgres:14.12`），加 agent 所在的 `da-lsb-main:<版本>`；版本是 `evals/livesqlbench_images/` 里构建文件的摘要，构建文件一改就是新 tag。只在服务器本地，不推送到任何镜像仓库。建完核对 18 个库的表数和列数之和：175 张表、2286 列（上游根目录 `README.md:204-207`），对不上就停。
- **写库口令**：`~/.config/data-agent/livesqlbench.env`（mode 600），由 `benchmarks` 第一次运行时随机生成，里面只有 `LSB_PG_WRITE_PASSWORD`。它是验证阶段的写库角色 `lsb_writer` 的口令，构建镜像时经 `docker build --secret` 传入。只有 `da-remote start … -- ablate --benchmark livesqlbench …` 、`da-remote start … -- livesqlbench-parity …` 和 `da-remote start … -- lsb-single-shot …` 的运行会 source 它，进 Harbor 宿主进程（对拍是它自己起的验证容器）的环境；任务里写的是 `${LSB_PG_WRITE_PASSWORD}` 模板，Harbor 验证时才解析。agent 用只读角色 `lsb_reader` 连库。这个文件丢了而镜像还在时，`benchmarks` 会停下：删掉 `da-lsb-db-*` 镜像再跑。
- **标准答案**：人申请到以后放在 `da-benchmarks/livesqlbench-answers.jsonl`（每行一道题的 `instance_id`、`sol_sql`、`test_cases`、`external_knowledge`），只放服务器，不进 git。没有这个文件时任务照样生成，`task.toml` 标 `gold_answer = false`，验证脚本写 0 并注明"没有标准答案"：只能冒烟，不算分；`ablate --benchmark livesqlbench --split holdout` 拒绝开跑。放好以后重跑 `da-remote benchmarks` 重新生成任务（工单 136）。
- **任务**：`tasks/`，180 道 `Query` 题，跑法 `ablate --benchmark livesqlbench --tasks-dir ../da-benchmarks/livesqlbench/tasks …`。`da-remote check` 列出数据、镜像、`main` 镜像能否 import 验证脚本要的 `psycopg` 和 `json_repair`、口令文件权限、任务数、有标准答案的题数，以及 `docker_image` 不是当前 `main` 镜像的旧任务数（构建文件改过以后要重跑 `benchmarks`；每次都整份重新生成任务）。
- **验证在独立环境里跑**：`task.toml` 写 `[verifier] environment_mode = "separate"`，并把 `/app/pred.json` 声明成 artifact。Harbor 在 agent 跑完后取回 `pred.json`、停掉 agent 的环境，再起一份新的同样的 compose 环境（新的 `main` 容器和从镜像新起的库），把 `pred.json` 传到原路径后跑验证。写库口令只在 `[verifier.env]`，那时 agent 起的进程都已停掉。`pred.json` 照上游先 `json.loads`，失败再用 `json-repair==0.58.5` 修复（诊断里记 `pred_json: repaired`）。验证脚本自己出错或连不上库、建不了 process 库时不写 `reward.txt`，只写诊断（`outcome: verifier_error` 和错误类名）：Harbor 记 `RewardFileNotFoundError`，trial 没有 reward，`ablate` 的冒烟会停下。正式运行里这样的 trial 按基础设施错误处理（工单 136，人 2026-11-25 定）：`evals/report.py` 的 `verifier_failed` 按诊断的 `outcome: verifier_error` 认出它（只认 `lsb-` 题），报告不计分、要求先重跑；`ablate` 再跑同一个 `--out` 时自己删掉这些 trial（结果和事件文件先留进 `OUT/dropped/`），再 `harbor job resume` 补跑。不用 `-f RewardFileNotFoundError`：Harbor 的 `-f` 只按异常类型删，会连 agent 自己造成的没有 reward（仍算 0）一起删掉重跑。
- **网络隔离**（工单 185）：生成的 `task.toml` 在 `[environment]` 写 `network_mode = "no-network"`（不只写 `[agent]`，安装和验证阶段同样离线），Harbor 0.24 因此起它的 egress sidecar（`harbor-docker-egress-control-sidecar`，透明代理加 nftables），任务的各服务共用它的网络。compose 里 `main` 加 `cap_drop: [NET_RAW]`（否则设 `SO_MARK` 能绕过代理），sidecar 加别名 `postgresql`、`trial-write`（并进同一网络后服务名要靠它解析）。`ablate --benchmark livesqlbench` 给 `harbor run` 加 `--allow-agent-host <主机名>`，只在 agent 阶段放行模型 API：主机名取 `DATA_AGENT_BASE_URL`，没有就取 `livesqlbench.toml` 里主模型（`-m` 或 job 配置的模型）的 `base_url`；都拿不到就退出 2，不开跑。`harbor job resume` 读 job 的 `config.json`，主机名在里面（agent 的 `extra_allowed_hosts`），续跑照样隔离。本改动之前生成的任务和建的 job 没有隔离：重跑 `da-remote benchmarks`，用新的 `--out`。已知缺口（决定第 8 项）：外部 DNS 能解析，裸 TCP 能在本地建连但收不到数据。
- **只读实测**：`da-remote exec -- bash -c 'set -a && . ~/.config/data-agent/livesqlbench.env && set +a && uv run --no-sync python -m evals livesqlbench readonly --task ../da-benchmarks/livesqlbench/tasks/<task>'`：起这道题的库镜像和一个带着任务自己 `[environment] env` 的 `main` 容器，从 `main` 里试只读角色的写操作、不带口令和用 `123123` 连库，再查 `main` 容器的环境里有没有写库口令；只打印 PASS/FAIL。
- **口令不进运行产出**：同样 source 口令文件后跑 `uv run --no-sync python -m evals livesqlbench leaks --dir runs/<run>`，只打印次数。口令只在服务器上，所以只在服务器上数：取回的 `runs/<run>/` 是服务器上那个目录的一部分，服务器上为 0 就盖住了取回的那部分。
- **oracle 与官方对拍**（工单 136）：`da-remote start lsb-parity -- livesqlbench-parity run --root ../da-benchmarks/livesqlbench --out runs/lsb-parity --trials runs/lsb-smoke`（`--trials` 可重复，指向已有运行目录；只读开发集 trial 的 `agent/pred.json`，留出集的只计数）。每个库起一个库容器，每道题先用标准 SQL 当预测（oracle），再用每个开发集 `pred.json`，各跑一次我们的验证（任务自己的 `tests/test.sh`，`main` 镜像）和上游的验证（上游 @ `e15cd22` 的 `template/tests/{test.sh,evaluator.py}` 加 `evaluation/src/`，镜像 `da-lsb-upstream-eval:*` 照上游 `python:3.10-slim` + `postgresql-client` + `requirements.txt` 在服务器上建，上游代码拉到 `da-benchmarks/livesqlbench/upstream/`），比较两边的 reward。上游会把每条查询（含标准 SQL）写进日志，所以两边的输出都写在 `runs/` 以外的 `da-benchmarks/livesqlbench/parity-scratch/`，读成 reward 和标记名后逐题删掉，跑完整个删掉。汇总写 `runs/lsb-parity/reports/parity.json` 并打印：oracle 的对错数和类别（执行出错、结果为空、结果不同）、两批的一致数；开发集逐题列题号和我们这边的诊断（不含 SQL 和结果），留出集只给数目。全对、全一致时退出码 0。任务里的验证脚本和本 checkout 的不一样时拒绝开跑：先重跑 `da-remote benchmarks`。`pull lsb-parity` 只取回 `reports/` 和 `run.log`。
- **官方 baseline 的单次调用对照**（工单 138，spec D2）：`da-remote start lsb-single-shot-3 -- lsb-single-shot --tasks-dir ../da-benchmarks/livesqlbench/tasks --split dev --out runs/lsb-single-shot-3 --budget 3`，开发集 60 题 × 3 次。Harbor job `runs/lsb-single-shot-3/jobs/single-shot`（`evals/configs/livesqlbench.single-shot.yaml`）：agent `evals.lsb_single_shot_agent:SingleShot` 在宿主上跑，从 agent 环境的 `/app/db_assets/` 读三份资料，用上游 `baseline/src/prompt.py` 的提示词（`evals/lsb_baseline.py`）调一次 `deepseek-flash`（推理设置同 agent 运行：adaptive thinking、effort `high`、max_tokens 32000；temperature 0），照上游 `post_process.py` 取 SQL 写 `/app/pred.json`，由任务自己的验证脚本判分。每个 trial 的 token 和花费记在 `agent/events/run-*.jsonl`，`evals spend`、`evals report` 照常读。只接受 `--split dev`；`--task` 只能是清单 `dev` 里的 `lsb-` 题，留出题直接拒绝。`--budget` 按实扣算：开跑前到 80% 就不跑，跑的过程中到 80% 停掉 Harbor（正在跑的 trial 各多一次调用）；同一 `--out` 重跑会续跑。跑完写 `runs/lsb-single-shot-3/reports/<UTC 时间>/report.json`。和 D1 配对：`uv run --no-sync python -m evals compare --baseline runs/lsb-dev-3/jobs/no-verifiers --candidate runs/lsb-single-shot-3/jobs/single-shot --manifest evals/manifest.json --split dev --benchmark livesqlbench --trials 3`。先用 `--task <一道开发集题> --trials 1` 和另一个 `--out` 跑一题看通不通。`pull` 只取回 `reports/` 和 `run.log`。
- **标准 SQL 不进运行产出**：`da-remote exec -- uv run --no-sync python -m evals livesqlbench-parity leaks --answers ../da-benchmarks/livesqlbench-answers.jsonl --dir runs/lsb-parity`，数每条标准 SQL（原样和 soft EX 清洗后，空白归一）出现的次数，只打印次数；和口令一样只在服务器上数。
- **许可证**：仓库根目录 MIT，`LiveSQLBench-CLI/` 是 Apache-2.0，README 和 HF 数据卡写 CC BY / CC BY-SA，写法不一致（取证笔记 `docs/research/2026-11-23-livesqlbench.md`）。所以数据、dump 和镜像都只在服务器上，不重新发布；复制进本仓库的代码见 `NOTICE`。

## LiveSQLBench 管理题与 Full（工单 168）

- **管理题**：`da-remote benchmarks` 的 `prepare` 把 Lite 全部 270 道（180 查询 + 90 管理）写进 `livesqlbench/tasks/`。管理题的题号是 `lsb-<库>_M_<n>`，`task.toml` 的 `task_type = "management"`，任务说明要一组按顺序执行的修改语句，写进 `/app/pred.json` 的 `predicted_sql`（格式同查询题），不要求 agent 在库里执行。单独生成：`livesqlbench tasks … --management`（不加时只有查询题，和以前逐字节相同）。
- **管理题判分**：照上游 `template/tests/evaluator.py`：新建 `<库>_process_1` → 跑 `preprocess_sql` → 跑预测（出错或超时记 0）→ 依次执行每个测试用例，全部通过记 1；没有测试用例时预测执行成功记 1；没有 `sol_sql` 记 0（"没有标准答案"）。测试用例和它调用的上游辅助函数用 psycopg2（`Dockerfile.main` 装 `psycopg2-binary==2.9.9`，照上游 requirements；本机单测跑在 `uv.lock` 的 2.9.13 上）；查询题照旧用 psycopg 3。`clean_up_sqls` 不执行（上游也不执行）。`diagnostics.json` 多一个公开字段 `category`，报告按它分查询、管理、合计三行（读不到时按题号里的 `_M_` 兜底，兜底数写进报告）。已知限制：验证阶段 agent 的 SQL 以 SUPERUSER `lsb_writer` 执行，查询题今天也这样，和上游（root）一致。
- **统计**：`da-remote start lsb-stats -- livesqlbench-parity stats --root ../da-benchmarks/livesqlbench --answers ../da-benchmarks/livesqlbench-answers.jsonl`（`--answers` 可省；给了时另数答案文件里没有对应任务的管理题，不为 0 就退出 1）。每道有标准答案的管理题一个一次性库（`<库>_stats`），在一个最后回滚的事务里逐条跑标准 SQL，每条之前一个 savepoint，出错回滚到 savepoint、记 SQLSTATE 后继续；按语句开头的关键字分组，报不能在事务里跑的（25001）语句数和题数、其他报错按 SQLSTATE 类别的计数，以及测试用例用到的上游辅助函数、连接方法、提到 psycopg2 的题数、调用 `performance_compare_by_qep` 的题数、没有测试用例的题数。只打印计数。
- **对拍**：`livesqlbench-parity run` 覆盖管理题。通过线照上游 `passed()` 的口径：每道题两边 reward 相同；我们判 0 的 gold 题，上游也判 0 且原因同类（语句出错对语句出错、含 25001 时上游也报"cannot run inside a transaction block"，测试用例失败对测试用例失败），开发集逐题列出。两边都没判出分（上游在 try 里出异常时按未设的标记算 1，我们不写 reward）记 `infra_failed`，单独报，不算不一致。
- **Full**：HF `birdsql/livesqlbench-base-full-v1` @ `e33469b1d1134dac377deda2643c0bda945cdfc9`，22 个库（和 Lite 不重名），600 道（411 查询、189 管理），dump 是 Google Drive `1V9SFIWebi27JtaDUAScG1xE9ELbYcWLR`，期望 244 张表、2011 列。ROOT 是 `da-benchmarks/livesqlbench-full`（Lite 和 Full 的文件同名，所以不共用 ROOT；ROOT 里的 `variant.txt` 记着是哪一个，另一个变体的 `prepare` 会拒绝）。Full 约 272 MB 数据，另有 dump 和 22 个镜像：先查服务器磁盘，再手动建 ROOT（`da-remote exec -- mkdir -p ../da-benchmarks/livesqlbench-full`）；ROOT 存在以后 `benchmarks` 才在 Lite 之后准备它，`check` 才多出 `LiveSQLBench Full` 几行（期望 600 道），没有这个目录时两者都跳过 Full，Lite 不受影响。
- **Full 的标准答案**：人放到 `da-benchmarks/livesqlbench-full-answers.jsonl`（格式同 Lite），只放服务器。没放时照样生成 600 道"没有标准答案"的任务，只能冒烟；`ablate --split holdout` 拒绝。放好后重跑 `da-remote benchmarks`。Full 只在留出集，跑 Full 的 `ablate` 用 `--skip-smoke`（冒烟取开发集第一道，是 Lite 题）；任何命令打印 Full 的结果只出计数。

### LSB 冲榜：`ablate --layer`、冲榜层、冲榜清单（工单 167）

- **`--layer <文件>`**（可重复）：在每个 `--config` 的命名配置之上再叠 `evals/profiles/` 下的 `.toml` 文件。叠加顺序：基础配置 `evals/profiles/<榜单>.toml` → 命名配置的层文件（`layers/<消融名>.toml`）→ 各 `--layer`，按给出的顺序，后面的覆盖前面的。传给 Harbor 的是一个 `--ak layers=<JSON 列表>`（列表项是相对 `evals/profiles/` 的路径；`--agent-kwarg layers=…` 被拒绝）；trial 命令多出对应的 `--config /installed-agent/profiles/<路径>`。不给 `--layer` 时 Harbor 命令、trial 命令、`config_sha256` 和 `request.json` 都和以前逐字相同。冒烟也带着这些层。
- **限制**（退出 2）：`--layer` 要在 `evals/profiles/` 下、是文件、以 `.toml` 结尾；文件名（去掉 `.toml`）不能和 6 个消融名（哪个目录下的 `full.toml` 都不行）或别的 `--layer` 重名；设了 `[skills].dirs` 的 `--layer`（如 `lsb/skill.toml`）不能和同样设了它的命名配置（`full-old-skill`）同一次跑。
- **标签规则**：`version` 事件的 `config` 是最后一个配置文件的名字，所以叠了层的运行，`version` 事件和报告的 `run.config` 是最后一个层文件名（如 `sources`），不是消融名。配置名看 job 名（`jobs/<消融名>`、报告目录名）和运行记录的 `layers`。后果：`evals select` 拒绝同一个 OUT 里的两个命名配置（它们的最后一层相同）；`evals report` 合并同一个 OUT 里不同命名配置的 job 时不再能按 `config` 分开，会误合并。所以 E0–E3 每步一个命名配置、各用自己的 `--out`。
- **续跑**：`request.json` 记下 `layers`（给了时）和 `manifest`（`--manifest` 不是 `evals/manifest.json` 时，记相对仓库根的路径）；`config_sha256` 加上每个 `--layer` 的路径和内容。同一个 `--out` 换了层文件内容、换了层、换了清单都被拒绝。`check_conditions` 按 `--benchmark` 的基础配置加本次的层算 `skill_version`。运行记录（`records/*.json`）多了 `layers`（相对 `evals/profiles/`，按顺序）和 `manifest`。
- **数据源层 `evals/profiles/layers/lsb/sources.toml`**：`[sources.database]`，`kind = "postgres"`、`env = "LSB_DATABASE_URL"`、`docs = "/lsb_docs"`，一句通用说明。数据源名固定是 `database`（别的 LSB 层要用它）。叠了它时，Harbor agent 给 trial 加 `--data-source-name database`（取层里 `[sources.*]` 的名字；几个层合起来有多个名字时拒绝），系统提示词的 `## Data sources` 一节写出 `database`、说明和 `Docs: /lsb_docs`。`/lsb_docs` 是生成器 `compose` 把 `db_assets` 再只读挂的一份（`/app/db_assets` 照旧）：docs 目录不能在工作区 `/app` 里。所以要用这个层，任务得用工单 167 之后的生成器重新生成（`da-remote benchmarks`）；镜像不变。docs 目录不存在时 `data-agent run` 退出 2，报错点名层文件、`sources.database.docs` 和缺的目录。
- **Skill 层 `evals/profiles/layers/lsb/skill.toml`**：`[skills] dirs = ["../../livesqlbench/skills"]`、`tool = false`、`preload = ["sql-workflow", "postgres-sql", "livesqlbench"]`。`evals/profiles/livesqlbench/skills/` 代替内置 `skills/`：`livesqlbench/` 是 LSB 规则 Skill（工单 171 写正文）；共用的 `sql-workflow`、`postgres-sql`、`duckdb-sql` 各是一个实体目录，里面每个文件是指向 `skills/<同名>/<文件>` 的文件符号链接。不用目录链接：`skill_version` 用 `rglob`，不进入链接的目录，宿主算出的版本会和 wheel（hatchling 展开链接）里的不同，续跑被拒绝。给共用 Skill 加文件时要在这里补一个链接（`tests/test_ablate_layers.py` 列出缺的）。
- **冲榜清单 `evals/lsb-leaderboard.json`**：格式同 `evals/manifest.json`（`dev`、`holdout`），`ablate --manifest` 直接用。`dev` 是 Lite 全部 270 道：180 道查询题（`evals/manifest.json` 的 60 dev + 120 holdout）加 90 道管理题（工单 168）；`holdout` 是 Full 的 600 道（工单 168）。`livesqlbench-parity` 的开发集也读它。旧 `evals/manifest.json` 不变。
- **`check_dev_list`**（`report`、`diverge`、`ablate --split dev`、`improve`、`lsb-single-shot` 都经过它）：按冲榜清单的**内容**放行，不看传入的是哪个文件：冲榜清单 `dev` 里的 `lsb-` 题不再对 `evals/manifest.json` 的 `holdout` 检查（Lite 全部当开发集）；冲榜清单的 `holdout`（Full）对任何 dev 列表都查；别的题照旧。
- **`da-remote pull`**（只改 ablate 一段）：读 OUT 下全部 `records/*.json`，它们都记了同一个 `manifest`，且它是服务器 checkout 里 `evals/` 下已提交、没有改动的普通文件时，按它的 `dev` 判断能否整份取回；否则（没有记录、有记录没记、记录之间不同、文件不存在、未提交或改过、在 `evals/` 外、是链接）照旧按 `evals/manifest.json`。运行带不进自己的清单。含 Full 题的运行照旧只取汇总。board 一段不变。
- **E0 的命令**（168 合入后，主会话跑）：`ablate --benchmark livesqlbench --tasks-dir <重新生成的任务> --manifest evals/lsb-leaderboard.json --split dev --config no-verifiers --reference no-verifiers --layer evals/profiles/layers/lsb/sources.toml --trials 3 --out runs/lsb-e0 --budget <按 spec>`。E1–E3 在同样的命令上依次多加 `--layer`，各用自己的 `--out`。
- **已知限制**：`evals attribute` 不认 `lsb/skill.toml` 的 Skill 目录（`evals/attribute.py:145-156`，叠了它的每个 trial 会记 "no Skill directory here has"）；`evals export` 按最后一个层文件名分组（`evals/export.py:466-484`），找不到参照组，且它的 `exportable`（`:182-189`）自己减去 `evals/manifest.json` 的 `holdout`，用冲榜清单时拒绝导出 120 道旧留出 Lite 题；`--trace` 的档按旧清单给（`evals/harbor_agent.py` `split_tier(task, MANIFEST)`），旧留出题和管理题是 `structure` 档。

### LSB 提交导出（工单 172）

- **导出**：`python -m evals lsb-submission --job <Harbor job 目录> --out <新目录>`，一次写出 `attempt-1.jsonl.gz`、`attempt-2.jsonl.gz`、`attempt-3.jsonl.gz`。每行一题：`instance_id`（Harbor 题名去掉 `lsb-`）、`pred_sqls`（trial 的 `agent/pred.json` 的 `predicted_sql`，按验证脚本 `read_prediction` 读：原样或修复后；没有或解析不了的是 `[]`，计数）、`agent_trajectory`（`agent/trajectory.json` 的 ATIF，作为 JSON 对象嵌进去；没有或不是 JSON 时为 `null`，计数）、`cost`（美元，标价：trial 每个事件文件的 `evals.spend` `listed` 之和，即模型商 API 标价，官方提交指南的口径；工单 187 起取代实扣）。每行 `cost` 必须等于这一行轨迹的 `final_metrics.total_cost_usd`（误差 1e-6 以内），对不上、轨迹没有这个数或它是 NaN 都失败，只报 trial 数。`--out` 已存在时拒绝。
- **"第 i 次"的分组**：每题去掉基础设施错误的 trial（`evals.report.is_infra_error`），剩下的按 `result.json` 的 `started_at` 排序，第 i 个算第 i 次；每题必须正好 3 个有效 trial，少了或多了都退出非 0，只报题数。每一次是固定的一组 trial（各题的第 i 个），命令没有按题挑选的选项，不能从 3 次里按题挑最好的拼成一份（那是在测试集上挑结果）。`harbor job resume` 重跑过的 trial 开始时间更晚，排到后面的次序里。
- **轨迹审计**（工单 187，写文件之前）：对所有行的轨迹跑 `evals.audit`，有任何命中，或有轨迹扫不了（不是带 steps 列表的对象），都失败、不留输出，只打印"trajectory audit: 命中数 of 总数"和按规则的计数；没命中时同样打印这一行（邮件里"导出前扫描轨迹，外部请求为 0"的依据）。
- **单独审计**：`python -m evals audit-trajectories <路径>...`，路径可以是 Harbor job 目录（trial 的 `agent/trajectory.json` 和事件文件都扫；只有 `result.json`、什么都没留下的 trial 算"读不全"）、提交用的 `.jsonl.gz`、DAB 运行目录（`<dataset>/query<id>/run<k>/events.jsonl`）或包含它们的目录。规则写死在 `evals/audit.py`：tool call 参数里的非本地 http(s) URL（本地只有 `localhost`、`127.0.0.1`、`::1`、`postgresql`、`trial-write`）和网络命令（`curl`、`wget`、`urlopen`、`requests.`、`httpx`、`git clone`、`pip install`、Hugging Face）；observation 里的受保护字段名（`normal_query`、`sol_sql`、带引号的 `test_cases`、`clarification_source`）。只打印 trial 数、读不全的 trial 数、有 tool call 命中和有 observation 命中的 trial 数、每条规则命中的 trial 数，不打印题号和内容。退出码：有命中 1；读不全、什么都没读到或有看不到的目录 2；干净 0。`--show` 逐题打印命中，任何一个 trial 是 holdout（`evals/manifest.json` 或 `evals/lsb-leaderboard.json`）或没有题号时拒绝（退出 2，什么都不打印）。
- **检查**（任何一步失败都不留输出，只报计数）：先写到 `--out` 旁边的临时目录，对它跑 `evals scrub`（`--hostname`、`--home`、`--user` 原样传给 scrub），scrub 查不干净就失败；scrub 之后逐行核对 `instance_id`、`pred_sqls` 和源文件一字不差（SQL 字面量里的 IP 或和用户名相同的词会被 scrub 改掉），不同就失败；设了 `LSB_PG_WRITE_PASSWORD` 时数它在导出文件里出现几次，大于 0 就失败；没设时要显式给 `--no-credential-check`（打印"口令检查已跳过"），否则退出 2。最后压成 gzip（头里不带文件名和时间，同样的导出得到同样的字节），打印压缩前后的字节数。
- **打印**：只有计数、字节数和汇总分：每一次的查询、管理、合计准确率（括号里是题数），3 次的平均、标准差、最低和最高；类别用 `diagnostics.json` 的 `category`，没有时按题号的 `_M_`，打印兜底的 trial 数。有任何 trial 没有标准答案（`diagnostics.json` 的 `gold_answer: "missing"`）时不出分，只打印"未判分 N"，照常导出。
- **服务器上导出 Full**（主会话做；加载口令文件，不用 `da-remote start`，免得覆盖 Full 运行的 `subcommand`）：`da-remote exec -- bash -c 'set -a && . ~/.config/data-agent/livesqlbench.env && set +a && uv run --no-sync python -m evals lsb-submission --job runs/<Full 运行>/jobs/<config> --out runs/<Full 运行>/submission'`。
- **取回**：`da-remote pull-submission <Full 运行>`，只取服务器 `runs/<名字>/submission/` 下的 `*.jsonl.gz`（不取 job 目录、答案、逐题分），只打印文件名和字节数，本机已有同名文件时拒绝。主会话和工单 agent 都不打开这些文件，交给人发邮件。
- **交哪一次**：交 3 次里汇总分（合计准确率）最好的一次；Full 开跑时标准答案还没到（汇总分是"未判分"）就交第 1 次，开跑前定，不看分。邮件和 README 写 3 次的平均、波动和每次分数。
- **邮件标题**：`[livesqlbench-{split}][队名][方法名]`。

## 上游参考仓库

放在仓库外 `~/dev/AI/data-agent-refs/`，按 `docs/research/` 里记录的 commit 检出：harbor、data-eng-bench、SignalPilot、signalpilot-plugin、ktx、DataAgentBench、BIRD-Interact。DAB 无 LICENSE，不复制进本仓库（ADR-0007）。已于 2026-10-14 clone。

## 本机检查（2026-10-07）

- arm64 Mac，10 核，16 GB 内存；内置盘只剩约 5.7 GB（2026-10-15，98%），外接盘 sd710 剩约 650 GB → 只做开发，不跑批量评测。
- 已装：Docker CLI 29.3 + colima（profile `m1-kind`：4 核 / 8 GB / 30 GB，数据在 sd710；没有 Docker Desktop）、uv 0.10.8、Node 24、gh（已登录）、Claude Code 2.1.292、Codex CLI 0.160.1。
- Harbor 已装（`uv tool install harbor`，2026-10-15）；git-lfs、psql 到工单要用时再装。
