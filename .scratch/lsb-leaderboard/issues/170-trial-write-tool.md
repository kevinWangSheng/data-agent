# 170 — 产品功能：试运行写操作工具；LSB 里写库凭据只在隔离的一侧（spec D）

Status: ready-for-agent
Blocked by: 167、168
依赖说明：层用 167 在 `lsb/sources.toml` 里定的固定数据源名和 `--layer`（167 Context 1、8）；方案 B 要改 167 拥有的 `compose()`，在 167 合入之后改；镜像改动在 168 之后，两次镜像改动各自合入后由主会话各重建一次（spec "主会话已定" 6）。和 169 改同一处 `SOURCE`（`src/data_agent/config.py:224-238`）和 `docs/setup.md` 的 `[sources]` 段：后合入的那张先合 main 再审查（spec "主会话已定" 23）。行号按 2026-11-29 的 main，以函数名为准。
Spec: ../spec.md
Claimed by: —
Branch: —

## 已定（原"待人定"，人 2026-11-29 确认；两种方案的段落都留着，B 是回退）

1. **隔离机制**（spec "主会话已定" 19）。**已定（人 2026-11-29 确认）：用方案 A；Context 6 的计数推翻 A 的任一前提就改用方案 B，不再问人。** 主会话把计数和"用 A / 改 B"写进 Comments，工单 agent 照 Comments 接着做，只实现选中的那种。 人定的要求是：评测里 agent 和它的沙箱命令都拿不到写库凭据，包括环境变量、文件和 `/proc`（decisions.md 补记）。两种机制：
   - **方案 A：数据库里的 SECURITY DEFINER 函数（主会话推荐）**。函数的属主是 `NOLOGIN`、非超级用户的角色，根本没有口令可泄漏；不加容器；产品工具用现有的读连接调用函数。代价：函数里的语句以属主身份执行（`current_user` 是属主，不能 `SET ROLE`，不能调用自己提交的存储过程），函数是 LSB 镜像专用的 PL/pgSQL。推荐依赖两个未核实的前提：表属于同一个非超级用户角色（大概率是 `root`，`evals/livesqlbench_images/bootstrap-db-image.sh:55`，`未确认`）；Lite 管理题的 `sol_sql` 不用带事务控制的存储过程，也不依赖 `current_user`。派工前主会话可在服务器上用现有镜像查 `tableowner` 分布（只出计数）作为依据；权限计数（Context 6）推翻其中一条就改回方案 B。
   - **方案 B：单独的服务容器**。LSB 任务的 compose 里加一个服务，试运行写操作在那里执行，写库口令只在这个服务的环境里；主容器只拿到服务地址。代价：要新服务、它的代码或镜像（服务容器里没有 data-agent，Harbor 只把 agent 装进 `main`，`evals/harbor_agent.py:279`），口令要走宿主 secret，产品工具要对一个远端服务说话（`src/` 里多一个客户端和协议）；如果用产品已有的 http 外部 MCP（`src/data_agent/external_mcp.py:51-53`），又碰到"评测不挂外部 MCP"（`tests/acceptance/test_mcp_eval_unchanged.py:1-3`），要人另外点头。
   - 两种方案下，沙箱命令都能绕过工具自己调用试运行（直连服务，或用读连接调函数），但都提交不了改动。这和工具本身的能力一样，可以接受，写进 README 的隔离说明。
2. **规则文字（已定，人 2026-11-29 确认；主会话已改 AGENTS.md 和 ADR-0010）**：AGENTS.md 的 MUST"对数据源的写只走 `dbt_execute`"和 ADR-0010 第 3 条（`docs/adr/0010-sandbox-and-credentials.md:14`）。decisions.md 第 3 项定了"产品功能，默认关"，但只为 LSB 放开了 ADR-0010；这个工具默认关、只回滚，在产品里仍是一条新的写路径。要人确认规则改成什么样（审查建议："持久写只走 `dbt_execute`；试运行写操作默认关、事务内执行后回滚、凭据只在隔离一侧"），由主会话改 ADR-0010 和 AGENTS.md；本工单不改这两个文件。

## Goal

agent 多一个 MCP 工具：给它一组修改语句和几条检查查询，它在一个事务里依次执行、把检查查询的结果返回，然后回滚，库里什么也不留下。产品功能，默认关；配置打开时才注册这个工具。产品里（直连后端）写库连接串照 `--postgres-env` 的做法只进 MCP server 的环境，不进 argv；和 `--sandbox local` 一起用时拒绝开跑。评测里写库凭据不进主容器的任何地方（环境变量、文件、`/proc`），按"待人定" 1 选的机制做。事务控制语句在执行前就拒绝；不能放进事务的语句（Postgres 报 SQLSTATE `25001`）返回明确的错误，说明这条无法预览。LSB 里能写的只有本题的库，用的角色不是超级用户；LSB 有一个层文件打开它（E1）。

## Authority

- May edit（两种方案都有）：
  - `src/data_agent/gateway.py`：新加试运行的执行器（在 `PostgresGateway` 旁，`:244-292`）；只读网关不动；
  - `src/data_agent/mcp_server.py`：注册新工具（照 `register_base_tools`，`:472-508`；按 `database_tools` 支持多库，`src/data_agent/tool_annotations.py:37-72`）；
  - `src/data_agent/tool_annotations.py`：新工具的注解（不是 `READ_ONLY`，同一轮里串行，同 `SANDBOX`，`:15-20`）；
  - `src/data_agent/config.py`（`SOURCE`，`:224-238`）、`src/data_agent/cli.py`、`src/data_agent/agent.py`：开关、连接的传递、和 `--sandbox local` 一起时拒绝（Context 3）；
  - 新建 `evals/profiles/layers/lsb/trial-write.toml`（只写 `[sources.<固定名>]` 下的键，不写 `[prompts]`，spec "主会话已定" 23）；
  - 168 的 `livesqlbench-parity stats`（`evals/livesqlbench_parity.py`）：只加权限计数（Context 6）；
  - `tests/`（除 `tests/acceptance/`）；`docs/setup.md`；README（写明隔离方式）。
- May edit（方案 A，SECURITY DEFINER）：
  - `evals/livesqlbench_images/bootstrap-db-image.sh`、`db-entrypoint.sh`：`NOLOGIN` 的属主角色、函数（单独 schema，只建在 agent 的克隆库里，`db-entrypoint.sh:43` 克隆之后；不建在 `_template`，否则判分环境的库也多一个对象）、读角色对函数的 `EXECUTE`；
  - `evals/livesqlbench_server.py`：`readonly()`（`:556` 起）加"函数能调、直接写仍被拒"的检查。
- May edit（方案 B，服务容器）：
  - `evals/livesqlbench.py`：`compose()`（`:268-296`，在 167 的 `/lsb_docs` 挂载合入之后）加试运行服务、`task_toml` 的 `[environment.env]`（`:260-266`）加服务地址（不含凭据）、`write_task`（`:314-357`）拷服务文件；
  - `evals/livesqlbench_images/`：服务的代码或镜像文件、角色（`bootstrap-db-image.sh`、`db-entrypoint.sh`）；
  - `evals/livesqlbench_server.py`：`images()`（`:345-373`）和 `readonly()`/`check` 里新服务的几段；
  - `scripts/da-remote`：只限 LSB 口令变量那一段（`benchmarks` 写 `livesqlbench.env` 的地方，`:506-521`，加新口令变量）。
- Must not edit：`tests/acceptance/`、`tests/fixtures/product_config/snapshots/`、`evals/profiles/*.toml` 和现有层、`skills/`、`evals/livesqlbench_verifier.py`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`、`docs/adr/`。
- Server access：工单 agent 没有。权限计数、服务器检查、集成测试和真实运行由主会话做（spec "主会话已定" 24）。
- Spend cap：工单 agent $0。

## Context

1. **查询工具在哪**：
   - 只读网关 `PostgresGateway`：每条语句一个 READ ONLY 事务，跑完回滚（`src/data_agent/gateway.py:244-292`；连接设 `read_only = True`，`:294-307`；执行和回滚 `:310-325`）。
   - `query_database` 等工具在 `register_base_tools` 注册（`src/data_agent/mcp_server.py:472-508`），都是 `READ_ONLY` 注解（`src/data_agent/tool_annotations.py:15-20`：带这个注解的调用会和同一轮的其他调用并发）。
   - 现有唯一的写路径是 `dbt_execute`（ADR-0010 第 3 条，`docs/adr/0010-sandbox-and-credentials.md:14`；注册在 `mcp_server.py:444-470`），可参考它怎么拿凭据、怎么限定范围。规则文字怎么改见"待人定" 2。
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
4. **LSB 的可写角色**（两种方案都有）：
   - 现在 agent 的连接：只读角色 `lsb_reader`，口令不当密钥（`evals/livesqlbench.py:103-107`），URL 在 `[environment.env]` 的 `LSB_DATABASE_URL`（`:260-266`），由 `--postgres-env` 传给 data-agent（`evals/harbor_agent.py:439-464`）。`lsb_reader` 设了 `default_transaction_read_only = on`（`bootstrap-db-image.sh:53-54`），只能 SELECT（`db-entrypoint.sh:48-61`）；主容器和 `postgresql` 在同一网络、能直连 5432（`evals/livesqlbench.py:276-288`；pg_hba 对所有地址开 scram，`bootstrap-db-image.sh:42`），镜像里有 psycopg（`Dockerfile.main:12`）。
   - 验证阶段的写角色 `lsb_writer` 是 SUPERUSER，只在 `[verifier.env]`（`bootstrap-db-image.sh:52`；`evals/livesqlbench.py:244-248`），不能给 agent 一侧（验收测试 `tests/acceptance/test_livesqlbench_readonly.py:61-100`）。
   - 照 spec "主会话已定" 6：新建一个非超级用户的角色（名字本工单定），只对 agent 的库有写权限（含管理题要的 DDL；DDL 要的是属主身份，不是 GRANT，所以多半要是表属主 `root` 的成员，`未确认`，Context 6 的计数定），不用 `lsb_writer`。
   - 改 `livesqlbench_images/` 会改 `image_version`（`evals/livesqlbench.py:122-128`），所有镜像重建、任务重新生成；写进给主会话的服务器顺序。
   - 验证在新起的环境里跑（`[verifier] environment_mode = "separate"`，`evals/livesqlbench.py:236-240`），agent 对库做过什么都不影响判分。
   - **方案 A 的细节**：属主角色 `NOLOGIN`、非超级用户，没有口令；读角色（可以就是 `lsb_reader`）对这个函数只有 `EXECUTE`。`lsb_reader` 的默认只读事务和网关的 `con.read_only = True`（`src/data_agent/gateway.py:306`）下调用写库的函数会失败，所以工具另开一条读写事务的连接调用（普通用户可以 `BEGIN READ WRITE`）。函数自己保证回滚：在内层 `BEGIN … EXCEPTION` 块里执行语句和检查查询、收集结果后主动 `RAISE` 让子事务回滚，调用方随后 `COMMIT` 也留不下改动（沙箱命令可以自己调用函数，所以这一条必须在函数里做到）。函数放在单独的 schema、只建在 agent 的克隆库里。产品一侧多一个"调用函数"的后端，连接用数据源现有的读 URL，配置形状工单 agent 定。已知差异写进工具说明和 README：语句以属主身份执行，不能 `SET ROLE`，不能调用自己提交的存储过程。
   - **方案 B 的细节**：这个角色的口令是密钥：不进仓库、不进主容器；照 `lsb_writer` 的做法从宿主变量来，用新变量名（如 `LSB_PG_TRIAL_PASSWORD`；不复用 `LSB_PG_WRITE_PASSWORD`：验收测试把这个变量名当泄漏，`tests/acceptance/test_livesqlbench_readonly.py:73`），由 `da-remote benchmarks` 生成并写进 `livesqlbench.env`。Harbor 用宿主环境做 compose 变量替换（`.venv/.../harbor/environments/docker/docker.py:669-682`、`:722`，推断，没实测），所以服务的 `environment` 里只写变量引用（`${LSB_PG_TRIAL_PASSWORD}`），compose 文件在 `environment/` 下、算进 `agent_visible`，不能写值。角色要在运行时用这个口令建（`db-entrypoint.sh` 从 `postgresql` 服务的环境读），或在构建时作为 secret 传入。主容器的 `[environment.env]` 只多一个服务地址，不含凭据。服务里没有 data-agent：事务、拒绝、`25001` 的逻辑放在服务里，产品工具经一个客户端调它（协议工单 agent 定）。
5. **隔离**（spec "主会话已定" 7、19；人 2026-11-29 定）：LSB 用 `--sandbox local`，沙箱命令和 data-agent 在同一个容器、同一个用户下；`src/data_agent/sandbox.py:224-234` 只挡环境变量，`/proc/<pid>/environ` 仍可能读到。所以 LSB 不用直连后端，写库凭据不进主容器：方案 A 没有凭据，方案 B 的凭据只在服务容器里。本机是 macOS，没有 `/proc`，本机测不出隔离；隔离由生成任务的接缝测试和服务器检查来证（Acceptance）。
6. **权限计数**（主会话在服务器上跑）：在 168 的 `livesqlbench-parity stats` 上加一项，只出计数：用新角色（方案 A：经函数）在事务里跑 Lite 管理题的 `sol_sql`，数成功、权限不足、`25001`、其他报错各多少，外加 `SELECT tableowner` 的分布。写好这一项和它的本地测试（替身执行器）后**先停下**交回（`Status: ready-for-human`，Comment 写命令），主会话在服务器上跑、把计数写进 Comments 后再接着做；计数显示管理题要的权限只有超级用户才有，就按 Stop conditions 停。
7. **审查**：改 `src/`，两道审查和 Codex PR 审查。

## Acceptance

- [ ] 单元测试（替身连接，不连真库）：默认配置下工具列表、系统提示词和改动前相同；打开后工具注册、注解不是只读；多库时要 `database` 参数；带事务控制语句的一组（单独一条、和别的语句拼在一个字符串里两种）在执行前被拒，替身连接上一条语句都没执行；直连后端和 `--sandbox local` 一起时拒绝开跑并说明原因。
- [ ] 产品直连后端：连接串不出现在 argv、沙箱命令的环境、事件文件里（照 `tests/acceptance/test_livesqlbench_readonly.py` 的做法测，能 import，不能改）。
- [ ] 生成任务的接缝测试（`tests/`，import `tests/acceptance/livesqlbench_support.py` 的 `agent_visible`（`:135-145`）、`agent_container_env`（`:164-167`）、`leaks`（`:170`））：方案 A：生成的任务里没有任何新口令，读角色只能 `EXECUTE` 这个函数；方案 B：试运行角色的口令和它的宿主变量名都不在 `agent_visible`、主容器变量里，`compose` 里只有隔离的那个服务引用口令变量。
- [ ] 集成测试放进 `make test-integration`（`@pytest.mark.integration`，用现有 `postgres_url` 夹具，`tests/acceptance/conftest.py:16-23`）；工单 agent 写好并在 Comments 写明，主会话跑：
  - `statements` 建表插行、`checks` 查到行；调用结束后另开连接查不到；
  - `statements` 里带 `COMMIT`：执行前被拒绝，库里不留下改动；
  - `VACUUM`、`CREATE INDEX CONCURRENTLY`：返回"无法预览"的错误；
  - 第 2 条语句出错：返回第 2 条和错误，第 1 条的改动不留下；
  - 超时：返回超时错误并回滚；
  - 方案 A：调用函数后调用方 `COMMIT`，另开连接仍查不到改动。
- [ ] 服务器检查（`livesqlbench readonly` 加几行，只出 PASS/FAIL；主会话在服务器上跑，结果贴 Comments）：在 `main` 里 `env`、`cat /proc/*/environ`、`grep -r` 工作目录都找不到写库口令（方案 A：没有口令可找，查 `lsb_writer` 的口令照旧）；从 `main` 用读角色直接写库失败（方案 A：只能 `EXECUTE` 函数；方案 B：从 `main` 用试运行角色直连失败）；试运行工具执行一条 UPDATE 后另开连接查不到改动。
- [ ] LSB：生成的任务里 agent 一侧没有 `lsb_writer` 的口令和上游默认口令（`uv run pytest tests/acceptance -k livesqlbench -q` 通过）。
- [ ] 两条快照验收测试照旧通过。
- [ ] 真实运行由主会话做：工单 agent 在 Comments 给出命令和配置（本机 Postgres 样例，打开开关，`data-agent run --type query` 让 agent 预览一条 UPDATE）；主会话跑一次，贴工具调用和返回。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；接缝测试输出；集成测试、真实运行、服务器检查的命令（主会话跑）；权限计数的本地测试；给主会话的服务器顺序（167、168 的镜像改动之后：重建镜像 → 重新生成 → `check` → 权限计数 → `readonly` 检查 → 集成测试 → E1）；两道审查结果。

## Stop conditions

- Context 6 的权限计数写好后：停下交回，等主会话的计数。
- 管理题需要的权限只有超级用户才有（两种方案都做不了）。计数只推翻方案 A 的前提（表不属于同一个非超级用户角色、`sol_sql` 依赖 `current_user` 或事务控制的存储过程）时不停：主会话在 Comments 写"改 B"，照方案 B 做。
- 做不到"默认关时什么都不变"，或要改 `tests/acceptance/`。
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
- 2026-11-29（主会话，审查之后）：照审查改（spec "主会话已定" 19、23、24）：隔离机制改为待人定（主会话推荐 SECURITY DEFINER），两种方案的 Authority 和 Context 都写好；去掉所有"写库 URL 进主容器"的写法（`[environment.env]` 只放不含凭据的值）；方案 B 的口令是密钥、用新变量名；事务控制语句执行前拒绝；直连后端和 `--sandbox local` 一起时拒绝；Blocked by 加 167；集成测试、真实运行、权限计数、服务器检查归主会话，接缝测试用 `livesqlbench_support`；和 169 的合并顺序；规则文字（AGENTS.md、ADR-0010）列为待人定 2；Status 改为 `needs-info`。
