# 170 — 产品功能：试运行写操作工具；LSB 里写库凭据只在隔离的一侧（spec D）

Status: done
Blocked by: 167、168
依赖说明：层用 167 在 `lsb/sources.toml` 里定的固定数据源名和 `--layer`（167 Context 1、8）；方案 B 要改 167 拥有的 `compose()`，在 167 合入之后改；镜像改动在 168 之后，两次镜像改动各自合入后由主会话各重建一次（spec "主会话已定" 6）。和 169 改同一处 `SOURCE`（`src/data_agent/config.py:224-238`）和 `docs/setup.md` 的 `[sources]` 段：后合入的那张先合 main 再审查（spec "主会话已定" 23）。行号按 2026-11-29 的 main，以函数名为准。
Spec: ../spec.md
Claimed by: claude (worktree 170-trial-write-tool)
Branch: worktree-170-trial-write-tool

## 已定（原"待人定"，人 2026-11-29 确认；两种方案的段落都留着，B 是回退）

1. **隔离机制**（spec "主会话已定" 19）。**已定（人 2026-11-29 确认）：用方案 A；Context 6 的计数推翻 A 的任一前提就改用方案 B，不再问人。** 主会话把计数和"用 A / 改 B"写进 Comments，工单 agent 照 Comments 接着做，只实现选中的那种。 人定的要求是：评测里 agent 和它的沙箱命令都拿不到写库凭据，包括环境变量、文件和 `/proc`（decisions.md 补记）。两种机制：
   - **方案 A：数据库里的 SECURITY DEFINER 函数（已选）**。函数的属主是 `NOLOGIN`、非超级用户的角色，根本没有口令可泄漏；不加容器；产品工具用现有的读连接调用函数。代价：函数里的语句以属主身份执行（`current_user` 是属主，不能 `SET ROLE`，不能调用自己提交的存储过程），函数是 LSB 镜像专用的 PL/pgSQL。A 依赖两个前提，由 Context 6 的权限计数核实：表属于同一个非超级用户角色（大概率是 `root`，`evals/livesqlbench_images/bootstrap-db-image.sh:55`，`未确认`）；Lite 管理题的 `sol_sql` 不用带事务控制的存储过程，也不依赖 `current_user`。计数按 Context 6 的线推翻其中一条就改用方案 B。
   - **方案 B：单独的服务容器**。LSB 任务的 compose 里加一个服务，试运行写操作在那里执行，写库口令只在这个服务的环境里；主容器只拿到服务地址。代价：要新服务、它的代码或镜像（服务容器里没有 data-agent，Harbor 只把 agent 装进 `main`，`未确认`），口令要走宿主 secret，产品工具要对一个远端服务说话（`src/` 里多一个客户端和协议）；如果用产品已有的 http 外部 MCP（`src/data_agent/external_mcp.py:51-53`），又碰到"评测不挂外部 MCP"（`tests/acceptance/test_mcp_eval_unchanged.py:1-3`），要人另外点头。
   - 两种方案下，沙箱命令都能绕过工具自己调用试运行（直连服务，或用读连接调函数），但都提交不了改动。这和工具本身的能力一样，可以接受，写进 README 的隔离说明。
2. **规则文字（已定，人 2026-11-29 确认）**：AGENTS.md、ADR-0010 已改（`19f55f6`；`docs/adr/0010-sandbox-and-credentials.md:39-41`），`CODING_STANDARDS.md`、`CONTEXT.md` 由主会话派工前同步改：持久写只走 `dbt_execute`；试运行写操作默认关，事务内执行后回滚，写库凭据只在隔离的一侧。本工单照此做，不改这几个文件。

## Goal

agent 多一个 MCP 工具：给它一组修改语句和几条检查查询，它在一个事务里依次执行、把检查查询的结果返回，然后回滚，库里什么也不留下。产品功能，默认关；配置打开时才注册这个工具。产品里（直连后端）写库连接串照 `--postgres-env` 的做法只进 MCP server 的环境，不进 argv；和 `--sandbox local` 一起用时拒绝开跑。评测里写库凭据不进主容器的任何地方（环境变量、文件、`/proc`），按"已定" 1 的机制做（方案 A；计数推翻前提时 Comments 写"改 B"）。事务控制语句在执行前就拒绝；不能放进事务的语句（Postgres 报 SQLSTATE `25001`）返回明确的错误，说明这条无法预览。LSB 里能写的只有本题的库，用的角色不是超级用户；LSB 有一个层文件打开它（E1）。

## Authority

- May edit（两种方案都有）：
  - `src/data_agent/gateway.py`：新加试运行的执行器（在 `PostgresGateway` 旁，`:244-292`）；只读网关不动；
  - `src/data_agent/mcp_server.py`：注册新工具（照 `register_base_tools`，`:472-508`；按 `database_tools` 支持多库，`src/data_agent/tool_annotations.py:37-72`）；
  - `src/data_agent/tool_annotations.py`：新工具的注解（不是 `READ_ONLY`，同一轮里串行，同 `SANDBOX`，`:15-20`）；
  - `src/data_agent/config.py`（`SOURCE`，`:224-238`；本工单的新键接在 `dbt_timeout_seconds`（`:237`）之后，169 的键接在 `docs` 后，少冲突）、`src/data_agent/cli.py`、`src/data_agent/agent.py`（不改 `ClaudeAgentOptions(...)` 调用内部，`:2595-2610`；环境经它上面的 `database_env`/`server_env` 传，`:2575`）：开关、连接的传递、和 `--sandbox local` 一起时拒绝（Context 3）；
  - 新建 `evals/profiles/layers/lsb/trial-write.toml`（只写 `[sources.database]` 下的新键，不写 `[prompts]`，spec "主会话已定" 23；数据源名由 167 固定为 `database`，换名会被 `evals/harbor_agent.py` `source_name`（`:302-317`）拒绝）。`tests/test_lsb_skill.py` 的 `test_the_reminder_still_ends_the_prompt_with_every_leaderboard_layer_stacked`（`:150-175`）会自动叠本层（空 docs 目录、`--sandbox local`、截停在 SDK、不连库），不改这条测试也要通过：开跑前不连库、不要求额外变量；
  - 168 的 `livesqlbench-parity stats`（`evals/livesqlbench_parity.py`）：只加权限计数（Context 6）；
  - `tests/`（除 `tests/acceptance/`）：新测试放新文件 `tests/test_trial_write.py`（单元）、`tests/test_trial_write_postgres.py`（集成）、`tests/test_lsb_trial_write.py`（任务接缝和计数），和 169、172 并行少冲突；
  - `docs/setup.md`：数据源键表之后（`:293` 后，离 169 删的 `:260` 远）加一条 `[sources.<名字>].trial_write…`，表里的行加在末尾，另写自己的小节 `### LSB 试运行写操作（工单 170）`；
  - README：写明隔离方式；"Read-only gateway"、"Sandbox and dbt_execute" 两条（`README.md:410-417`）照新规则同步改。
- May edit（方案 A，SECURITY DEFINER）：
  - `evals/livesqlbench_images/bootstrap-db-image.sh`、`db-entrypoint.sh`：`NOLOGIN` 的属主角色、函数（单独 schema，只建在 agent 的克隆库里，`db-entrypoint.sh:43` 克隆之后；不建在 `_template`，否则判分环境的库也多一个对象）、读角色对函数的 `EXECUTE`；
  - 新建 `evals/livesqlbench_images/trial-write.sql`（函数的 SQL 单独成文件），`Dockerfile.db` 加一行 COPY（`:16-19` 旁）；`db-entrypoint.sh` 和集成测试执行这同一份；
  - `evals/livesqlbench_server.py`：`readonly()`（168 合入后 `:735` 起）加"函数能调、直接写仍被拒"的检查。
- May edit（方案 B，服务容器）：
  - `evals/livesqlbench.py`：`compose()`（168 合入后 `:304` 起，含 167 的 `/lsb_docs` 挂载）加试运行服务、`task_toml` 的 `[environment.env]`（168 `:297-299`）加服务地址（不含凭据）、`write_task`（168 `:354` 起）拷服务文件；
  - `evals/livesqlbench_images/`：服务的代码或镜像文件、角色（`bootstrap-db-image.sh`、`db-entrypoint.sh`）；
  - `evals/livesqlbench_server.py`：`images()`（168 `:478` 起）和 `readonly()`/`check` 里新服务的几段；
  - `scripts/da-remote`：只限 LSB 口令变量那一段（`benchmarks` 写 `livesqlbench.env` 的地方，168 `:514-531`，加新口令变量）。
- Must not edit：`tests/acceptance/`、`tests/fixtures/product_config/snapshots/`、`evals/profiles/*.toml` 和现有层、`skills/`、`evals/livesqlbench_verifier.py`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`、`docs/adr/`。
- Server access：工单 agent 没有。权限计数、服务器检查、集成测试和真实运行由主会话做（spec "主会话已定" 24）。
- Spend cap：工单 agent $0。

## Context

1. **查询工具在哪**：
   - 只读网关 `PostgresGateway`：每条语句一个 READ ONLY 事务，跑完回滚（`src/data_agent/gateway.py:244-292`；连接设 `read_only = True`，`:294-307`；执行和回滚 `:310-325`）。
   - `query_database` 等工具在 `register_base_tools` 注册（`src/data_agent/mcp_server.py:472-508`），都是 `READ_ONLY` 注解（`src/data_agent/tool_annotations.py:15-20`：带这个注解的调用会和同一轮的其他调用并发）。
   - 现有唯一的写路径是 `dbt_execute`（ADR-0010 第 3 条，`docs/adr/0010-sandbox-and-credentials.md:14`；注册在 `mcp_server.py:444-470`），可参考它怎么拿凭据、怎么限定范围。规则文字见"已定" 2。
2. **工具的行为**（名字工单 agent 定，如 `trial_write`）：
   - 参数：`statements`（按顺序执行的修改语句列表）、`checks`（检查查询列表），`row_limit` 同 `query_database`。
   - 一个连接、一个事务：依次执行 `statements`，再依次执行 `checks`，收集每条检查的结果，最后 `ROLLBACK`。任何一条出错就回滚，返回是第几条、错误信息（不含连接串）。
   - **执行前拒绝事务控制语句**：每条语句先解析（同 `gateway.check` 用的 sqlglot），有 `COMMIT`、`ROLLBACK`、`BEGIN`、`START TRANSACTION`、`END`、`SAVEPOINT`、`RELEASE`、`SET TRANSACTION`、`PREPARE TRANSACTION` 等改变事务状态的，整组不执行，返回原因。`COMMIT` 一执行改动就已经提交，事后回滚不掉，所以不能靠执行后检查。一个字符串里拼了多条的，拆开逐条判断，或照 psycopg 3 扩展协议不收多语句（`未确认`，测）。`DO`、`CALL` 里静态看不出的情况怎么处理由工单 agent 定，写进工具说明。执行后再查 `info.transaction_status` 只当兜底。方案 A 里 PL/pgSQL 的 `EXECUTE` 本身也不收事务控制语句，写明即可。
   - SQLSTATE `25001`（`VACUUM`、`CREATE INDEX CONCURRENTLY`、`CREATE DATABASE` 等）：返回"这条语句不能在事务里执行，无法预览"，不重试、不换成自动提交。方案 A 里这类语句在函数里报的 SQLSTATE 以实测为准，返回同样的说明。
   - 已知不能回滚的：序列的 `nextval`；写进工具说明。
   - 语句超时用数据源的 `query_timeout_seconds`（同只读网关）。
3. **开关和产品的直连后端**（形状工单 agent 定，记进 Comments 和 `docs/setup.md`）。要求：
   - 默认关：没设时不注册工具、工具列表和提示词都不变，所有快照不动；
   - 层文件能打开它，且不用知道库名（E1 是一个静态层；167 的冲榜数据源层 `lsb/sources.toml` 里的数据源名是固定的（spec "主会话已定" 2），本层和它一起叠、排在它后面，放在 `[sources.<名字>]` 下）；
   - 直连后端（产品用）：在 `[sources.<名字>]` 下写一个变量名（如 `trial_write_env = "<变量名>"`，同 `env` 只写变量名，`config.py:228-229`），连接串只走 `database_env` 这条路：它只进 SDK 子进程和 MCP server 的环境（`src/data_agent/agent.py:2575`、`:2600`），并先查变量名不会被沙箱命令保留（`agent.py:3209-3228`；`src/data_agent/sandbox.py:224-234` `reaches_local_commands`），不进 argv（`cli.py:178-201` 的 `--postgres-env` 同样做法）；事件文件里的遮盖同 `url_secrets`（`agent.py:3241-3243`）。LSB 不走直连后端（Context 5）。
   - 直连后端和 `--sandbox local` 一起用时拒绝开跑（`ConfigError`，说明写库凭据会被 local 沙箱从 `/proc` 读到，`sandbox.py:224-234` 只过滤环境变量）。人在 decisions.md 补记定的隔离要求没有限定只管评测，所以不留"写成已知限制"这条路。
   - 网页表单运行：`src/data_agent/web/launcher.py:256-265` 把开放数据源的全部 `sources.<名字>.*` 原样写进运行的配置，`trial_write…` 键也会带过去，所以和 `--sandbox local` 一起时的拒绝在网页运行里同样生效；加一条测试确认，对话那条路核一次写进 Comments。
4. **LSB 的可写角色**（两种方案都有）：
   - 现在 agent 的连接：只读角色 `lsb_reader`，口令不当密钥（`evals/livesqlbench.py` `READER_ROLE`/`READER_PASSWORD`，168 `:110-111`），URL 在 `task_toml` 的 `[environment.env]` 的 `LSB_DATABASE_URL`（168 `:297-299`），由 `--postgres-env` 传给 data-agent（`evals/harbor_agent.py` `_query_command`，`:486-516`）。`lsb_reader` 设了 `default_transaction_read_only = on`（`bootstrap-db-image.sh:53-54`），只能 SELECT（`db-entrypoint.sh:48-61`）；主容器和 `postgresql` 在同一网络、能直连 5432（`evals/livesqlbench.py` `compose`，168 `:304` 起；pg_hba 对所有地址开 scram，`bootstrap-db-image.sh:42`），镜像里有 psycopg 和 psycopg2（168 `Dockerfile.main:14-15`）。
   - 验证阶段的写角色 `lsb_writer` 是 SUPERUSER，只在 `[verifier.env]`（`bootstrap-db-image.sh:52`；`evals/livesqlbench.py` `task_toml`，168 `:280-284`），不能给 agent 一侧（验收测试 `tests/acceptance/test_livesqlbench_readonly.py:61-100`）。
   - 照 spec "主会话已定" 6：新建一个非超级用户的角色（名字本工单定），只对 agent 的库有写权限（含管理题要的 DDL；DDL 要的是属主身份，不是 GRANT，所以多半要是表属主 `root` 的成员，`未确认`，Context 6 的计数定），不用 `lsb_writer`。
   - 改 `livesqlbench_images/` 会改 `image_version`（`evals/livesqlbench.py`，168 `:127-133`），所有镜像重建、任务重新生成；写进给主会话的服务器顺序。
   - 验证在新起的环境里跑（`[verifier] environment_mode = "separate"`，`evals/livesqlbench.py` `task_toml`，168 `:272-276`），agent 对库做过什么都不影响判分。
   - **方案 A 的细节**：属主角色 `NOLOGIN`、非超级用户，没有口令；读角色（可以就是 `lsb_reader`）对这个函数只有 `EXECUTE`：函数建好后 `REVOKE EXECUTE … FROM PUBLIC`，再只 `GRANT EXECUTE` 给读角色；函数所在 schema 要单独 `GRANT USAGE` 给读角色（`db-entrypoint.sh:50-64` 的循环在 schema 建好之前跑，不会授它）。函数 SQL 放 `evals/livesqlbench_images/trial-write.sql`，`db-entrypoint.sh` 克隆后执行它。`lsb_reader` 的默认只读事务和网关的 `con.read_only = True`（`src/data_agent/gateway.py:306`）下调用写库的函数会失败，所以工具另开一条读写事务的连接调用（普通用户可以 `BEGIN READ WRITE`）。函数自己保证回滚：在内层 `BEGIN … EXCEPTION` 块里执行语句和检查查询、收集结果后主动 `RAISE` 让子事务回滚，调用方随后 `COMMIT` 也留不下改动（沙箱命令可以自己调用函数，所以这一条必须在函数里做到）。函数放在单独的 schema、只建在 agent 的克隆库里。产品一侧多一个"调用函数"的后端，连接用数据源现有的读 URL，配置形状工单 agent 定。已知差异写进工具说明和 README：语句以属主身份执行，不能 `SET ROLE`，不能调用自己提交的存储过程。
   - **方案 B 的细节**：这个角色的口令是密钥：不进仓库、不进主容器；照 `lsb_writer` 的做法从宿主变量来，用新变量名（如 `LSB_PG_TRIAL_PASSWORD`；不复用 `LSB_PG_WRITE_PASSWORD`：验收测试把这个变量名当泄漏，`tests/acceptance/test_livesqlbench_readonly.py:73`），由 `da-remote benchmarks` 生成并写进 `livesqlbench.env`。Harbor 用宿主环境做 compose 变量替换（`.venv/.../harbor/environments/docker/docker.py:669-682`、`:722`，推断，没实测），所以服务的 `environment` 里只写变量引用（`${LSB_PG_TRIAL_PASSWORD}`），compose 文件在 `environment/` 下、算进 `agent_visible`，不能写值。角色要在运行时用这个口令建（`db-entrypoint.sh` 从 `postgresql` 服务的环境读），或在构建时作为 secret 传入。主容器的 `[environment.env]` 只多一个服务地址，不含凭据。服务里没有 data-agent：事务、拒绝、`25001` 的逻辑放在服务里，产品工具经一个客户端调它（协议工单 agent 定）。
5. **隔离**（spec "主会话已定" 7、19；人 2026-11-29 定）：LSB 用 `--sandbox local`，沙箱命令和 data-agent 在同一个容器、同一个用户下；`src/data_agent/sandbox.py:224-234` 只挡环境变量，`/proc/<pid>/environ` 仍可能读到。所以 LSB 不用直连后端，写库凭据不进主容器：方案 A 没有凭据，方案 B 的凭据只在服务容器里。本机是 macOS，没有 `/proc`，本机测不出隔离；隔离由生成任务的接缝测试和服务器检查来证（Acceptance）。
6. **权限计数**（主会话在服务器上跑）：不建函数、不改镜像。在 168 的 stats 探针（`evals/livesqlbench_parity.py` `STATS_DRIVER` `:860` 起、`stats_probe` `:920`；它以超级用户在 `<库>_template` 克隆出的一次性 `<库>_stats` 上跑）里加一项，只出计数：跑完 `preprocess_sql` 后在事务内 `SET ROLE root`（表属主；方案 A 的函数属主就是它或它的成员），每条 `sol_sql` 前 `SAVEPOINT`，数成功、权限不足（`42501`）、`25001`、其他报错；另静态数 `sol_sql` 里出现 `current_user`/`session_user`/`SET ROLE`/`CALL`/事务控制语句的题数，外加 `tableowner` 分布。写好这一项和替身执行器的测试后提交并**先停下**（`Status: ready-for-human`，Comment 写命令）；主会话 push 本工单分支、`da-remote setup <该 commit>` 后在服务器上跑，把计数和"用 A / 改 B"写进 Comments，Status 改回 `ready-for-agent` 再派工接着做。
   - **改 B 的线**（主会话定）：90 道 Lite 管理题里 ≥5 道在属主角色下有语句报权限不足，或 ≥5 道依赖 `current_user`/`session_user`/`SET ROLE`/`CALL`，就改 B；低于这条线照 A 做，受影响的语句由工具返回权限不足，写进已知限制。
7. **审查**：改 `src/`，两道审查和 Codex PR 审查。

## Acceptance

- [ ] 单元测试（替身连接，不连真库）：默认配置下工具列表、系统提示词和改动前相同；打开后工具注册、注解不是只读；多库时要 `database` 参数；带事务控制语句的一组（单独一条、和别的语句拼在一个字符串里两种）在执行前被拒，替身连接上一条语句都没执行；直连后端和 `--sandbox local` 一起时拒绝开跑并说明原因。
- [ ] 产品直连后端：连接串不出现在 argv、沙箱命令的环境、事件文件里（照 `tests/acceptance/test_livesqlbench_readonly.py` 的做法测，能 import，不能改）。
- [ ] 生成任务的接缝测试（`tests/`，import `tests/acceptance/livesqlbench_support.py` 的 `agent_visible`（`:135-145`）、`agent_container_env`（`:164-167`）、`leaks`（`:170`））：方案 A：生成的任务里没有任何新口令和新变量名（"读角色对函数只有 `EXECUTE`、直接写仍被拒"放进 `readonly` 的服务器检查和集成测试）；方案 B：试运行角色的口令和它的宿主变量名都不在 `agent_visible`、主容器变量里，`compose` 里只有隔离的那个服务引用口令变量。
- [ ] 集成测试放进 `make test-integration`（`@pytest.mark.integration`，放 `tests/test_trial_write_postgres.py`，照 `tests/test_postgres.py:244-249` 的 `postgres_url` 夹具或从它 import；方案 A 执行 `evals/livesqlbench_images/trial-write.sql` 建函数）；工单 agent 写好并在 Comments 写明，主会话跑：
  - `statements` 建表插行、`checks` 查到行；调用结束后另开连接查不到；
  - `statements` 里带 `COMMIT`：执行前被拒绝，库里不留下改动；
  - `VACUUM`、`CREATE INDEX CONCURRENTLY`：返回"无法预览"的错误；
  - 第 2 条语句出错：返回第 2 条和错误，第 1 条的改动不留下；
  - 超时：返回超时错误并回滚；
  - 方案 A：调用函数后调用方 `COMMIT`，另开连接仍查不到改动；读角色直接写被拒、`PUBLIC` 不能 `EXECUTE`。
- [ ] 服务器检查（`livesqlbench readonly` 加几行，只出 PASS/FAIL；主会话在服务器上跑，结果贴 Comments）：在 `main` 里 `env`、`cat /proc/*/environ`、`grep -r` 工作目录都找不到写库口令（方案 A：没有口令可找，查 `lsb_writer` 的口令照旧）；从 `main` 用读角色直接写库失败（方案 A：只能 `EXECUTE` 函数；方案 B：从 `main` 用试运行角色直连失败）；试运行工具执行一条 UPDATE 后另开连接查不到改动。
- [ ] LSB：生成的任务里 agent 一侧没有 `lsb_writer` 的口令和上游默认口令（`uv run pytest tests/acceptance -k livesqlbench -q` 通过）。
- [ ] 两条快照验收测试照旧通过；`tests/test_lsb_skill.py` 不改照旧通过（会自动叠本层）。
- [ ] 真实运行由主会话做：工单 agent 在 Comments 给出命令和配置（本机 Postgres 样例，打开开关，`data-agent run --type query` 让 agent 预览一条 UPDATE）；主会话跑一次，贴工具调用和返回。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；接缝测试输出；集成测试、真实运行、服务器检查的命令（主会话跑）；权限计数的本地测试；给主会话的服务器顺序（权限计数先在本工单分支上跑，不依赖镜像改动；之后本工单的镜像改动：重建镜像 → 重新生成 → `check` → `readonly` 检查 → 集成测试 → E1）；两道审查结果。

## Stop conditions

- Context 6 的权限计数写好后：停下交回，等主会话的计数。
- 多数管理题要的权限只有超级用户才有（两种方案都做不了）。只有个别语句要超级用户权限时不停：工具对它返回权限不足，写进已知限制。计数只推翻方案 A 的前提（Context 6 的线）时不停：主会话在 Comments 写"改 B"，照方案 B 做。
- 做不到"默认关时什么都不变"，或要改 `tests/acceptance/`。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 2 (the first did the Context 6 count; this one did plan B in the same worktree. The previous session was interrupted with plan B half-written; this one checked those uncommitted changes and finished them.)
- Review rounds: 2 for this dispatch (Codex round 1 + eng:code-review round 2, both fixed). The Context 6 count's own 2 rounds are counted separately.
- Model spend: $0
- Outcome: plan B done (`e7fd3cd`, `30d776b`, `9fb750b`). Waiting on the main session's server checks, integration tests and real run.
- Human review minutes: —

## Comments

- 2026-11-29（对齐会话建票）：依据 `../../livesqlbench/decisions.md` 第 2–5 项；spec 见 `../spec.md`。
- 2026-11-29（主会话，审查之后）：照审查改（spec "主会话已定" 19、23、24）：隔离机制改为待人定（主会话推荐 SECURITY DEFINER），两种方案的 Authority 和 Context 都写好；去掉所有"写库 URL 进主容器"的写法（`[environment.env]` 只放不含凭据的值）；方案 B 的口令是密钥、用新变量名；事务控制语句执行前拒绝；直连后端和 `--sandbox local` 一起时拒绝；Blocked by 加 167；集成测试、真实运行、权限计数、服务器检查归主会话，接缝测试用 `livesqlbench_support`；和 169 的合并顺序；规则文字（AGENTS.md、ADR-0010）列为待人定 2；Status 改为 `needs-info`。
- 2026-11-29（主会话）：人确认方案 A 和规则文字（decisions.md "工单审查后主会话定"）；Status `ready-for-agent`。
- 2026-11-29（主会话，派工前第二次审查）：上下文干净的只读子 agent 审 169/170/172 后照改：权限计数改为在 168 的 stats 探针里 `SET ROLE root` 逐条 savepoint 计数，不建函数、不改镜像，改 B 的线定为 90 道里 ≥5 道（Context 6）；去掉"待人定"的过时说法；集成测试夹具改照 `tests/test_postgres.py`，函数 SQL 单独成 `trial-write.sql`（Authority 加它和 `Dockerfile.db` 一行）；方案 A 的接缝测试只查文件，权限放服务器检查和集成测试，补 `REVOKE … FROM PUBLIC` 和 schema `USAGE`；数据源名 `database` 和 `tests/test_lsb_skill.py` 的叠层测试；网页表单运行同样带 `trial_write…` 键；和 169、172 的文件和小节分开；README 两条同步改；行号按 168 分支更新。
- 2026-11-29（工单 agent，Context 6 权限计数）：
  - **做了什么**：在 168 的 `livesqlbench-parity stats` 探针里加了属主角色计数，只出计数（`evals/livesqlbench_parity.py` 的 `owner_pass`、`owner_summary`、`gold_uses`）。
    - 做法：每次在模板克隆出的新库上跑 preprocess，然后在开事务前给会话 `SET ROLE root`，再跑 `transaction_counts`，每条语句前一个 savepoint，最后整体回滚。
    - 两遍：`owner` 照镜像现有授权跑；`owner_schema_create` 先给 root 每个 schema 的 USAGE 和 CREATE 再跑。
    - 报出的数：每遍的 ok / 42501 / 25001 / other 语句数和题数；42501 按语句种类分；没测成的题数和原因（只有 SQLSTATE 或异常类名）；`role_lost`，即标准 SQL 自己离开了 root 角色的题数。
    - 另外静态数 `sol_sql` 里出现 `current_user`/`session_user`/`SET ROLE`/`CALL` 的题数（`gate_uses_tasks`），以及加上 `current_role`/`RESET ROLE`/`SET SESSION AUTHORIZATION` 后的题数，还有 `tableowner` 分布。
  - **`make check`**：通过，输出存在 `runs/make-check-170-r2.log`：ruff All checks passed；basedpyright 0 errors；pytest 4531 passed, 3 skipped, 92 deselected；web 测试全过。
  - **单元测试**：`uv run pytest tests/test_lsb_trial_write.py tests/test_lsb_management.py -q` → 81 passed。用替身连接执行真实下发的探针脚本，不连库、不调模型。
  - **请主会话跑**：push 本分支，`da-remote setup 186f857`，然后：
    `da-remote start lsb-stats -- livesqlbench-parity stats --root ../da-benchmarks/livesqlbench --answers ../da-benchmarks/livesqlbench-answers.jsonl`
    - 不依赖镜像改动。
    - 现在每道题要克隆库、跑 3 遍，探针超时是 `CASE_TIMEOUT_SEC × 3`。
  - **读数时要注意的三点**（审查提出，没改代码，由主会话定）：
    1. 改 B 那条线"≥5 道在属主角色下有语句报权限不足"，按字面对应 `owner` 这一遍的 `tasks with 42501`。`owner_schema_create` 是附加信息：如果只有它低于 5，那等于问"方案 A 加 schema 授权还算不算 A"，这要主会话定。
    2. `role_lost` 的题在离开角色之后的语句是以超级用户身份跑的，那些语句的 42501 没被数到。建议把 `role_lost` 题数也算进这条线。
    3. `table owners` 的表数是按题累加的，同一个库被 N 道题共用就重复算 N 次。看属主是谁没问题，但这个数不是去重后的表数。
  - **审查**：
    - 第 1 轮 `da-review main`，3 条 P2 全修（f5d9c66），每条都加了修复前会失败的测试，已核实修复前 7 个失败：
      - 标准 SQL 里的角色变化会被最后的 ROLLBACK 撤销：现在每条语句跑完都读一次角色。
      - 去注释时把引号里的内容也当成了代码：现在按引号识别，跳过 literal 和带引号的名字里的 `--`、`/*`。
      - 漏数了 PL/pgSQL 块里的 `CALL`。
    - 第 2 轮 `eng:code-review main`（上下文干净的 Opus 子 agent），修了这些（186f857）：
      - Standards 1：删掉为旧格式探针输出留的兼容写法，`probe_task` 直接读字段；168 测试里替身探针的输出补上两个新键。
      - Spec 3：补上裸 `USER` 和 E-string 的识别。
      - Spec 4：`after()` 挪出 try。
      - Spec 5：超时随遍数放大。
    - 第 2 轮没改的：
      - Spec 1、2、6：见上面"读数时要注意的三点"。
      - Standards 2（两个测试文件里 `Rows`/`Refused` 替身重复）：工单要求新测试放新文件，和 169、172 并行时少冲突，所以不合并。
    - 两轮修复用满。
- 2026-11-29（主会话，服务器计数开跑前定读法，照 Context 6 的线字面）：服务器 `setup 186f857`，`da-remote start lsb-stats-170 -- livesqlbench-parity stats …`。读法：(1) 线一用 `owner` 这一遍的 `tasks with 42501`，再加 `role_lost` 题数（离开角色后的语句没被数到，往保守算）；`owner_schema_create` 只作参考，不进线。(2) 线二用 `gate_uses_tasks`（工单点名的四个：`current_user`/`session_user`/`SET ROLE`/`CALL`）；扩展计数只作参考。(3) 任一 ≥5 → 改 B；都 <5 → 用 A，受影响语句写进已知限制。`table owners` 只看属主是谁（按题累加，不是去重表数）。若不是所有表都属于同一个非超级用户角色，即 A 的另一前提被推翻，同样改 B。
- 2026-11-30（主会话，服务器计数结果，`lsb-stats-170` at `186f857`，exit 0，$0）：
  - `owner`（以 `root` 照现有授权）：90 题都测到，0 道离开角色；语句 ok 36、42501 54、25001 0、other 0；**有 42501 的题 54 道**。按语句：CREATE FUNCTION 17、CREATE TABLE 10、CREATE VIEW 9、CREATE MATERIALIZED VIEW 6、CREATE INDEX 3、ALTER TABLE 2、CREATE TYPE 2、SET 2、BEGIN 1、CREATE PROCEDURE 1、DO 1。
  - `owner_schema_create`（参考，先给 root 各 schema 的 USAGE+CREATE）：ok 88、42501 2（都是 SET，2 道）。
  - `table owners`：`root` 875 表/90 题，`lsb_writer`（SUPERUSER）5 表/5 题。
  - `gold uses`：CALL 1、事务控制 3；用 `current_user`/`session_user`/`SET ROLE`/`CALL` 的题 1（扩展后也是 1）。
  - **结论：改 B。** 照开跑前定的读法：线一 54 ≥ 5；另外"表属于同一个非超级用户角色"的前提也不成立（5 张表属 `lsb_writer`）。线二 1 < 5。只实现方案 B，方案 A 不做。参考：加 schema CREATE 授权后只剩 2 道（SET），这一数不进线。
  - Status 改回 `ready-for-agent`，原 worktree 接着做。
- 2026-11-30 (ticket agent, plan B):
  - **What was built**
    - **Tool:** `trial_write(statements, checks, row_limit[, database])`, registered only when a source sets one of two keys (pick one):
      - `trial_write_env` (direct): the name of a variable holding a write URL.
      - `trial_write_url` (service): an http(s) address with no user, password or query.
    - **Refused before anything runs:** transaction control is checked with sqlglot. Several statements in one string are split and judged one by one. Each part runs over the extended protocol, so a missed split fails instead of running. After each statement the tool checks the transaction is still open, as a fallback.
    - **Other errors:**
      - `25001` returns "cannot be previewed".
      - A failure returns which statement it was (`statement 2` / `statement 2, part 1` / `check 1`) and rolls back.
      - `DO` and `CALL` run as given; a commit inside them fails with "invalid transaction termination". The tool description says so.
    - **Timeout:** the source's `query_timeout_seconds`. A client-side cancel 1 s after the timeout means `SET statement_timeout = 0` can't lift it.
    - **Known limits** (in the description and docs): sequence positions (`nextval`, `setval`) are not rolled back; superuser-only statements return permission denied.
    - **Direct backend:**
      - The URL goes only to the SDK and MCP server environments, through the `database_env` path. The variable name is checked against what local sandbox commands keep, and the URL is masked in the event file.
      - It is refused with `--sandbox local` in `run`, in web form and chat runs, and in a standalone `mcp-server` (one or several databases).
      - The value must be a variable name; a connection string is refused without being echoed.
    - **LSB side:**
      - `compose()` adds a `trial-write` service running `trial_write_service.py` from the `main` image.
      - The new role `lsb_trial`: not a superuser, a member of `root`. It can reach only the agent's clone (CONNECT, TEMPORARY, CREATE, plus USAGE and CREATE on its schemas). Tables the preprocess SQL created as `postgres` are handed to `root`.
      - The password comes from the host variable `LSB_PG_TRIAL_PASSWORD`. `da-remote benchmarks` appends it to `livesqlbench.env` (never replaces it), and the database images take it as the build secret `lsb_trial_password`.
      - The compose file holds only the reference `${LSB_PG_TRIAL_PASSWORD:?…}`, in the `trial-write` service alone.
    - **Layer:** `layers/lsb/trial-write.toml` sets only `[sources.database] trial_write_url = "http://trial-write:8080"`.
  - **Implementation choices**
    - The address goes in the layer, not `[environment.env]`, so `main` gets no new variable at all.
    - The service copies `split_sql`, `transaction_control`, `trial_plan`, `watched_execute`, `failure_text` and `reason` word for word; a test compares them, their constants, and both `run_trial`s on one table of cases.
  - **Chat path checked:** `Launcher.config_args` (`src/data_agent/web/launcher.py:233-235`) is where the form, chat and IM runs all get their config. It copies each open source's whole `[sources.<名字>]` table, so chat turns carry `trial_write…` and the local-sandbox refusal applies there too.
  - **`make check`:** passes (`runs/make-check-170-b4.log`): ruff clean, basedpyright 0 errors, pytest 4637 passed / 3 skipped, web 38 files / 511 tests passed.
  - **Unit and seam tests:**
    - `uv run pytest tests/test_trial_write.py tests/test_lsb_trial_write.py -q` → 101 passed.
    - These cover the Acceptance items: default-off tool list, annotation, multi-database, the two transaction-control forms, the local-sandbox refusal, and the direct URL never reaching argv, sandbox environments or events.
    - Seam tests import `agent_visible`, `agent_container_env` and `leaks`.
    - One test runs the real LSB trial command with the layer stacked, then that run's own MCP server command, and asserts the service client is used.
    - New fix tests were each shown to fail before their fix.
  - **Integration tests:** `tests/test_trial_write_postgres.py`, 10 cases × 2 backends: create-and-gone, COMMIT refused, VACUUM and CONCURRENTLY, second statement fails, timeout, timeout can't be lifted, DO commit fails. They passed locally on a throwaway Postgres **17**: `DATA_AGENT_TEST_POSTGRES_URL=postgresql://tester@127.0.0.1:55470/shop uv run pytest tests/test_trial_write_postgres.py -m integration -q` → 20 passed. The image is 14.12, so the main session should run it once on the server.
  - **Local real runs (no model):**
    - The service as its own process, driven with curl: the preview check saw `shipped 2`, the table still had `new 2` afterwards, `UPDATE …; COMMIT` returned 422 refused, `VACUUM` returned "cannot be previewed".
    - `data-agent mcp-server` over stdio, for both the direct and service configs: `Statement 1: UPDATE 2`, the check saw `shipped 2`, COMMIT was refused, and `query_database` afterwards saw `new 2 / paid 1`.
    - With the keys unset, the tool list has no `trial_write`.
  - **Real model run, for the main session:**
    - Config:
      ```
      [sources.shop]
      kind = "postgres"
      env = "SHOP_URL"
      trial_write_env = "SHOP_WRITE_URL"
      ```
    - Command: `data-agent run --type query --config <that file> --postgres-env SHOP_URL --sandbox docker --task "Preview what UPDATE orders SET status='shipped' WHERE status='new' would change, using trial_write, without keeping it."`
    - Afterwards, query the table to confirm it is unchanged. With `--sandbox local` it must be refused.
  - **Server order (main session):**
    1. `da-remote setup 9fb750b`.
    2. `da-remote benchmarks` (appends `LSB_PG_TRIAL_PASSWORD`).
    3. `image_version` has changed: rebuild every image with `livesqlbench prepare`, then regenerate the tasks.
    4. `livesqlbench check`.
    5. `livesqlbench readonly` on one task. It starts a `trial-write` container and checks from `main`:
       - `lsb_trial` can't connect with no password or `123123`;
       - a previewed UPDATE is gone afterwards;
       - CREATE TABLE, CREATE FUNCTION and ALTER TABLE preview and are gone afterwards;
       - COMMIT (alone, and in one string with an UPDATE) is refused;
       - neither password is in `main`'s environment, `/proc/*/environ`, `cmdline`, or files under `/app`.
    6. Integration tests on the server.
    7. **Run one real Harbor LSB task first:** `readonly` starts the service container by hand and doesn't exercise the compose `${…:?}` substitution, healthcheck or `depends_on`.
    8. E1.
  - **Reviews:**
    - Round 1, `da-review main` (Codex):
      - P1 (standalone `mcp-server --sandbox local` didn't refuse the direct backend): fixed in `30d776b`.
      - P2 (`trial_write_env` not checked to be a variable name, so a pasted URL could be echoed): fixed in `30d776b`.
    - Round 2, `eng:code-review main`:
      - **Standards:** no hard violations.
        - Fixed in `9fb750b`: the word-for-word docstrings now name exactly what the test compares (1), and `MAX_ROWS` is in the guard (2).
        - Not fixed:
          - Duplicate sets in parity (3): the probe scans differently.
          - Unused defaults (4): they match `PostgresGateway`'s signature.
          - `TRIAL_WRITE` vs `SANDBOX` (5): a separate name keeps the intent.
          - Tuple return (6): small.
          - No annotations in the probe script strings (7): they follow the existing script.
      - **Spec:** no blocking findings, no edits outside Authority.
        - Not fixed:
          - (1) and (2) `readonly` doesn't exercise compose or the product client: handled by step 7 of the server order.
          - (4) `SET transaction_read_only/isolation` is not refused: it can't commit, and the transaction-state check is the fallback.
          - (5) The `--postgres-env` error text changed to "use another variable name": needed now that the check covers both variables.
      - Fix rounds used up.
  - **Known limits:**
    - A sandbox command can call the service directly, but everything is rolled back.
    - Statements run as `lsb_trial`, so superuser-only ones (the server count's 2 tasks with `SET`) return permission denied.
    - `livesqlbench leaks` counts only the write password, not the trial password: `leaks` is outside plan B's Authority.
- 2026-11-30（主会话，服务器验证，子 agent 经 `da-remote`，`07a34f0`，花费 $0.0085）：
  - `setup 07a34f0` 过；`benchmarks` exit 0：写库口令保留、`LSB_PG_TRIAL_PASSWORD` 新写入；18 个库镜像和 `da-lsb-main` 重建为 `48dd1fa3812a`；175 表 2286 列（同上游）；tasks 270（query 180 / management 90，都有答案）。
  - `check`：全 ok（`da-lsb-main:48dd1fa3812a` 带 sqlglot 和 trial-write 服务）。
  - `readonly --task lsb-alien_M_1`：26/26 PASS（只读角色拒写；5 个角色无口令/`123123` 都连不上；试运行 UPDATE、CREATE TABLE/FUNCTION、ALTER TABLE 预览后不留；COMMIT 单独和同串都拒；`main` 的环境、`/proc`、cmdline、`/app` 文件里没有两个口令）。
  - 集成测试（一次性 `postgres:14.12`）：`tests/test_trial_write_postgres.py -m integration` 20 passed。
  - 一道真实 Harbor 题 `lsb-alien_M_1`（dev 管理题；`ablate … --layer lsb/sources.toml --layer lsb/skill.toml --layer lsb/trial-write.toml --trials 1 --skip-smoke --budget 2`，`runs/lsb-170-trial1`）：`postgresql`、`trial-write` 都 healthy 后 `main` 才起（compose 替换、healthcheck、depends_on 都生效）；reward 1.0、1/1、exit 0；工具调用 7 次无报错，其中 `trial_write` 1 次；`main` 变量名只有 `LSB_DATABASE_URL` 和镜像自带的；`main` 的 inspect、`/proc` 里两个口令都 0 次，`leaks` 0，运行目录里 trial 口令 0 个文件；`trial-write` 容器有口令（照设计）。
  - 注意：子 agent 为查 `/app` 曾在该题运行中把 trial 口令经一次短暂 `docker exec -e` 传进 `main`（验证手法问题，不是产品泄漏）；奖励与此无关，之后的口令检查不要这样做。另：主 checkout 和 `~/.local/bin` 的 `da-remote` 还没有 trial 口令那一步，合并后再用新版本。
- 2026-11-30（主会话）：PR #176 CI 绿，Codex GitHub app 审查无意见（has_any_findings: false），服务器验证全过；squash 合并。
