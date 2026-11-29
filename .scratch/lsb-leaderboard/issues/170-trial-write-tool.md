# 170 — 产品功能：试运行写操作工具；LSB 任务给工具服务器一个可写连接（spec D）

Status: needs-info
Blocked by: 168；人定 `--sandbox local` 下写库 URL 可被沙箱读到是否接受（HANDOFF 2026-11-29 LSB 冲榜交接）
主会话已定（spec "主会话已定" 6、7）：新建非超级用户角色、只对本题的库有写权限，不用 `lsb_writer`；`--sandbox local` 下的 `/proc` 暴露接受为已知限制。
Spec: ../spec.md
Claimed by: —
Branch: —

## Goal

agent 多一个 MCP 工具：给它一组修改语句和几条检查查询，它在一个事务里依次执行、把检查查询的结果返回，然后回滚，库里什么也不留下。产品功能，默认关；配置打开时才注册这个工具。写库连接串只交给工具服务器，不进沙箱命令、不进命令行。不能放进事务的语句（Postgres 报 SQLSTATE `25001`）返回明确的错误，说明这条无法预览。LSB 任务给它一个只能写本题库的角色；LSB 有一个层文件打开它（E1）。

## Authority

- May edit：
  - `src/data_agent/gateway.py`：新加试运行的执行器（在 `PostgresGateway` 旁，`:244-292`）；只读网关不动；
  - `src/data_agent/mcp_server.py`：注册新工具（照 `register_base_tools`，`:472-508`；按 `database_tools` 支持多库，`src/data_agent/tool_annotations.py:37-72`）；
  - `src/data_agent/tool_annotations.py`：新工具的注解（不是 `READ_ONLY`，同一轮里串行，同 `SANDBOX`，`:15-20`）；
  - `src/data_agent/config.py`（`SOURCE`，`:224-238`）、`src/data_agent/cli.py`、`src/data_agent/agent.py`：开关和连接串变量的传递（Context 3）；
  - `evals/livesqlbench.py`：只限 `task_toml` 的 `[environment.env]`（`:260-266`）加写连接串变量；
  - `evals/livesqlbench_images/`：按 Context 4 加角色（`bootstrap-db-image.sh`、`db-entrypoint.sh`）；
  - 新建 `evals/profiles/layers/lsb/trial-write.toml`；
  - `tests/`（除 `tests/acceptance/`）；`docs/setup.md`；README 的 Limitations（Context 5 的已知限制）。
- Must not edit：`tests/acceptance/`、`tests/fixtures/product_config/snapshots/`、`evals/profiles/*.toml` 和现有层、`skills/`、`evals/livesqlbench_verifier.py`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`、`docs/adr/`。
- Server access：工单 agent 没有。角色权限的核实（Context 4）和真实运行由主会话在服务器上做。
- Spend cap：工单 agent $0。

## Context

1. **查询工具在哪**：
   - 只读网关 `PostgresGateway`：每条语句一个 READ ONLY 事务，跑完回滚（`src/data_agent/gateway.py:244-292`；连接设 `read_only = True`，`:294-307`；执行和回滚 `:310-330`）。
   - `query_database` 等工具在 `register_base_tools` 注册（`src/data_agent/mcp_server.py:472-508`），都是 `READ_ONLY` 注解（`src/data_agent/tool_annotations.py:15-20`：带这个注解的调用会和同一轮的其他调用并发）。
   - 现有唯一的写路径是 `dbt_execute`（ADR-0010 第 3 条，`docs/adr/0010-sandbox-and-credentials.md:15`；注册在 `mcp_server.py:444-470`），可参考它怎么拿凭据、怎么限定范围。
2. **工具的行为**（名字工单 agent 定，如 `trial_write`）：
   - 参数：`statements`（按顺序执行的修改语句列表）、`checks`（检查查询列表），`row_limit` 同 `query_database`。
   - 一个连接、一个事务：依次执行 `statements`，再依次执行 `checks`，收集每条检查的结果，最后 `ROLLBACK`。任何一条出错就回滚，返回是第几条、错误信息（不含连接串）。
   - 提交的语句里有 `COMMIT`、`ROLLBACK`、`BEGIN`、`END`、`SAVEPOINT` 相关语句、`SET TRANSACTION` 等改变事务状态的，或者执行后连接已不在同一个事务里（`psycopg` 的 `info.transaction_status`），都要拒绝并回滚，不能让改动留下。
   - SQLSTATE `25001`（`VACUUM`、`CREATE INDEX CONCURRENTLY`、`CREATE DATABASE` 等）：返回"这条语句不能在事务里执行，无法预览"，不重试、不换成自动提交。
   - 已知不能回滚的：序列的 `nextval`；写进工具说明。
   - 语句超时用数据源的 `query_timeout_seconds`（同只读网关）。
3. **开关和连接串**（形状工单 agent 定，记进 Comments 和 `docs/setup.md`）。要求：
   - 默认关：没设时不注册工具、工具列表和提示词都不变，所有快照不动；
   - 层文件能打开它，且不用知道库名（E1 是一个静态层；167 的冲榜数据源层 `lsb/sources.toml` 里的数据源名是固定的（spec "主会话已定" 2），本层和它一起叠、排在它后面，可以放在 `[sources.<名字>]` 下，如 `trial_write_env = "<变量名>"`，同 `env` 只写变量名，`config.py:228-229`）；
   - 连接串只走 `database_env` 这条路：它只进 SDK 子进程和 MCP server 的环境（`src/data_agent/agent.py:2575`、`:2600`），并先查变量名不会被沙箱命令保留（`agent.py:3209-3228`；`src/data_agent/sandbox.py:224-234` `reaches_local_commands`），不进 argv（`cli.py:178-201` 的 `--postgres-env` 同样做法）；事件文件里的遮盖同 `url_secrets`（`agent.py:3241-3243`）。
4. **LSB 任务的可写连接**：
   - 现在 agent 的连接：只读角色 `lsb_reader`，口令不当密钥（`evals/livesqlbench.py:103-107`），URL 在 `[environment.env]` 的 `LSB_DATABASE_URL`（`:260-266`），由 `--postgres-env` 传给 data-agent（`evals/harbor_agent.py:439-464`）。`lsb_reader` 设了 `default_transaction_read_only = on`（`evals/livesqlbench_images/bootstrap-db-image.sh:53-54`），只能 SELECT（`db-entrypoint.sh:48-61`）。
   - 验证阶段的写角色 `lsb_writer` 是 SUPERUSER，只在 `[verifier.env]`（`bootstrap-db-image.sh:52`；`evals/livesqlbench.py:244-248`），不能给 agent 一侧（验收测试 `tests/acceptance/test_livesqlbench_readonly.py:61-100`）。
   - 照 spec "主会话已定" 6：在镜像里新建一个非超级用户的角色（名字本工单定，如 `lsb_trial`），只能连 agent 的库、只对这个库有写权限（含管理题要的 DDL），不用 `lsb_writer`；口令和只读角色一样不当密钥（库是每个 trial 一份、判分在新起的环境里）；URL 放 `[environment.env]` 的另一个变量。表的属主是谁、管理题的语句要哪些权限 `未确认`：交一个只出计数的检查（同 168 第一步：用这个角色在事务里跑 Lite 管理题的 `sol_sql`，数成功、权限不足、`25001` 各多少），主会话在服务器上跑。
   - 改 `livesqlbench_images/` 会改 `image_version`（`evals/livesqlbench.py:122-128`），所有镜像重建、任务重新生成；写进给主会话的服务器顺序。
   - 验证在新起的环境里跑（`[verifier] environment_mode = "separate"`，`evals/livesqlbench.py:236-240`），agent 对库做过什么都不影响判分。
5. **已知限制**（spec "主会话已定" 7，已接受）：LSB 用 `--sandbox local`，沙箱命令和 data-agent 在同一个容器、同一个用户下；沙箱命令拿不到这个变量（`src/data_agent/sandbox.py:224-234`），但可能从 `/proc/<pid>/environ` 读到。接受的理由：评测容器和库都是一次性的，判分从模板复制新库，agent 直接写库不影响判分；产品里这个功能默认关，Docker 沙箱下凭据只在工具服务器。照 ADR-0010 `:31` 的写法写进 README Limitations，不为它加防护。在 Comments 写明是否实测到（例如本机 local 沙箱里 `cat /proc/<MCP server 的 pid>/environ` 能不能读到）。
6. **审查**：改 `src/`，两道审查和 Codex PR 审查。

## Acceptance

- [ ] 单元测试（替身连接，不连真库）：默认配置下工具列表、系统提示词和改动前相同；打开后工具注册、注解不是只读；多库时要 `database` 参数。
- [ ] 集成测试（本机临时 Postgres，若 `make check` 没有 Postgres 就放进 `make test-integration`，写明）：
  - `statements` 建表插行、`checks` 查到行；调用结束后另开连接查不到；
  - `statements` 里带 `COMMIT`（单独一条、和别的语句拼在一个字符串里两种）：被拒绝，库里不留下改动；
  - `VACUUM`、`CREATE INDEX CONCURRENTLY`：返回"无法预览"的错误；
  - 第 2 条语句出错：返回第 2 条和错误，第 1 条的改动不留下；
  - 超时：返回超时错误并回滚。
- [ ] 连接串不出现在 argv、沙箱命令的环境、事件文件里（照 `tests/acceptance/test_livesqlbench_readonly.py` 的做法测，能 import，不能改）。
- [ ] LSB：生成的任务里 agent 一侧没有 `lsb_writer` 的口令和上游默认口令（`uv run pytest tests/acceptance -k livesqlbench -q` 通过）。
- [ ] 两条快照验收测试照旧通过。
- [ ] 真实运行一次（本机 Postgres 样例，打开开关，`data-agent run --type query` 让 agent 预览一条 UPDATE），贴工具调用和返回。
- [ ] `make check` 通过。

## Evidence required

`make check` 与集成测试输出；真实运行的命令与输出；权限检查脚本的本地测试；给主会话的服务器顺序（重建镜像 → 重新生成 → `check` → 权限检查 → E1）；两道审查结果。

## Stop conditions

- 做不到"默认关时什么都不变"，或要改 `tests/acceptance/`。
- 管理题需要的权限只有超级用户才有。
- 第二轮审查修复后仍不过。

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
