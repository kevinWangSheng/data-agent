# 169 — 产品功能：小的 docs 目录全文进系统提示词；删掉 139 的内联任务（spec C）

Status: ready-for-agent
Blocked by: 167、168
依赖说明：不是功能依赖。本工单删 139 的代码要改 167、168 也改的 `evals/livesqlbench.py`、`evals/livesqlbench_server.py`；层文件要用 167 在冲榜数据源层 `lsb/sources.toml` 里写的固定数据源名。和 170 改同一处 `SOURCE`（`src/data_agent/config.py:224-238`）和 `docs/setup.md` 的 `[sources]` 段：后合入的那张先合 main 再审查（spec "主会话已定" 23）。行号按 2026-11-29 的 main，167、168 合入后多半变了，以函数名为准。
Spec: ../spec.md
Claimed by: —
Branch: —

## Goal

数据源可以设成"docs 目录小就整份放进系统提示词"：打开、且目录总大小不超过上限（默认 100 KB）时，文件全文进系统提示词，这时系统提示词写成文件、经 SDK 的 `SystemPromptFile` 传，不走 argv；超过上限或关着时照今天只写路径、照旧传字符串。默认关，所有现有快照不变。LSB 有一个层文件打开它（E3）。之后删掉 139 的 `--inline-assets` 和 `tasks-inline/`。

## Authority

- May edit：
  - `src/data_agent/config.py`：`SOURCE`（`:224-238`）加键；
  - `src/data_agent/agent.py`：`SourceContext`、`source_contexts`、`context_prompt`（`:2160-2220`）；`system_prompt`（`:2220-2246`）和建 `ClaudeAgentOptions` 的那处（`:2595-2610`）：只为"全文放进来时走 `SystemPromptFile`"（Context 3）；
  - `docs/setup.md`："`[sources.<名字>].docs`" 一条（`:252-260`，删掉 `:260` 的"已知限制"）和 `config show` 相关处；
  - 新建 `evals/profiles/layers/lsb/docs-in-prompt.toml`：开关只写在这个 lsb 层里，对 167 在 `lsb/sources.toml` 里写的固定数据源名打开它（spec "主会话已定" 2）；它总是和 `lsb/sources.toml` 一起叠，排在它后面（E3：`--layer evals/profiles/layers/lsb/sources.toml … --layer evals/profiles/layers/lsb/docs-in-prompt.toml`）；只写 `[sources.<固定名>]` 下的新键，不写 `[prompts]`（会整段替换 171 的 `answer_rule`，spec "主会话已定" 23）。配置按叶子合并（`src/data_agent/config.py:906-913`），只写一个键不会替换整张表（推断，测试覆盖）；
  - 删 139：
    - `evals/livesqlbench.py` 的 `asset_sections`（`:169-188`）和 `instruction`、`write_task`、`generate_tasks` 的 `inline_assets` 一路；
    - `evals/livesqlbench_server.py` 的 `--inline-assets`、`INLINE_TASKS_DIR`、`prepare` 里第二次 `generate`、`check` 里内联任务的两行（参考行号 `:13`、`:18-19`、`:67`、`:153-172`、`:389-392`、`:436-450`、`:672`、`:706-711`）；
    - `scripts/da-remote` 的 `benchmarks` 结尾提示里"or …tasks-inline…"那半句（`:534-535`；`:532-533` 不动）；
    - `tests/test_livesqlbench_inline.py`、`tests/test_da_remote.py` 里内联任务的部分（`rg -l "inline_assets|tasks-inline|inline-assets" tests` 只有这两个，`tests/acceptance/` 里没有）；`docs/setup.md` 里内联任务的命令；
    - `NOTICE` 里只为 139 登记的 `asset_sections` 一条（`NOTICE:125` 起）；138 的 `evals/lsb_baseline.py` 一条不动。
  - `tests/`（除 `tests/acceptance/`）。
- Must not edit：`tests/acceptance/`、`tests/fixtures/product_config/snapshots/`、`evals/profiles/*.toml` 和现有 `layers/*.toml`、`skills/`、`evals/livesqlbench_images/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none（服务器上的 `tasks-inline/` 目录由主会话处理，见 Context 6）。
- Spend cap：$0。

## Context

1. **今天的 docs**：`[sources.<名字>].docs` 是一个只读目录；系统提示词的 `## Data sources` 一节只写 `Docs: <路径>`（`src/data_agent/agent.py:2195-2215`）；`docs/setup.md:260` 写着"已知限制：小文件不自动放进提示词"。
2. **配置的形状**（工单 agent 定，记进 Comments 和 `docs/setup.md`）。推荐放在 `[sources.<名字>]` 下，因为 docs 本来就是按数据源给的：
   - `docs_in_prompt`：布尔，默认 `false`；
   - `docs_in_prompt_max_bytes`：整数，默认 102400（100 KB），至少 1。
   - 这个形状要求 LSB 层能写出数据源名：`lsb/sources.toml` 里的数据源名是固定的（spec "主会话已定" 2），所以成立。基础配置和现有层都不加这个开关。`[prompts]` 只认三个键（`docs/setup.md:245`），不放那里。
   - 网页运行是否带上新键：`src/data_agent/web/sources.py:57` `SOURCE_KEYS` 和 `:81-104` `source_leaves` 只把 `kind/path/env/dbt_project/description/docs` 写进网页运行的配置文件（`未确认` 新键会不会传过去）。查清；不带就在 `docs/setup.md` 写明只对 CLI 和配置文件生效（`web/` 不在 Authority 里）。
3. **行为**：
   - 关着：输出和今天逐字相同。
   - 开着、目录里普通文件（递归，不跟随指向目录外的链接）总字节数不超过上限：在 `Docs:` 行后按相对路径排序写出每个文件的路径和全文。凭据文件（`.env*`、密钥等，和文件工具守卫同一套规则，`docs/setup.md:254`）不读、不计、不写；不是 UTF-8 的文件不写，提示词里说明跳过了哪个。
   - 开着但超过上限：照今天只写路径，再加一句"目录有 N 字节，超过上限，没有放进来"。
   - 全文怎么分隔（标题、代码块）参照现有 `## Instructions` 一节的写法（`agent.py:2212-2217`）。
   - **系统提示词的长度**（spec "主会话已定" 20）：SDK 今天用 `--system-prompt <字符串>` 传系统提示词（`.venv/.../claude_agent_sdk/_internal/transport/subprocess_cli.py:527-528`；`agent.py:2602` 传的是 `str`），走 argv，Linux 单个参数最多 131072 字节，超了 CLI 在 exec 时报 `E2BIG`（macOS 上测不出）。docs 到默认上限 102400 字节，加预加载的 `sql-workflow`（9345 字节）、`postgres-sql`（3121 字节）、171 的 LSB Skill，估算约 120 KB，离上限只差约 10 KB。安装的 `claude_agent_sdk` 0.2.187 有 `SystemPromptFile`（`types.py:81`；`subprocess_cli.py:530-532` 传 `--system-prompt-file`，主会话 2026-11-29 核实）；CLI 认不认这个选项 `未确认`：自带 CLI 2.1.330 的 `--help` 没有单列它，只在 `--bare` 的说明里提到 `--system-prompt[-file]`。所以：全文真的放进提示词时，把系统提示词写成一个文件（放在本次运行自己的目录里，如事件目录，路径工单 agent 定，写进 Comments），`system_prompt` 传 `{"type": "file", "path": ...}`；其他情况照旧传字符串（验收的截停接缝 `system_prompt_of` 断言是字符串，`tests/acceptance/product_config_support.py:324-327`；快照记的也是字符串，`:392`）。要测的：本机先用自带 CLI 实测它认 `--system-prompt-file`（不调模型也能看出是否报"unknown option"，命令和输出贴 Comments）；Harbor 容器里装的 CLI 在主会话的真实运行里再看（Acceptance）；本工单的测试读这个文件来查全文。退路（CLI 不认时用，写进 Comments）：不走文件，加一道总长度守门：开着时系统提示词总字节数超过一个安全值（工单 agent 定，如 120000）就照"超过上限"处理，只写路径和说明；测试：上限内最大的 docs 加 LSB 配置的预加载 Skill，传出去的字符串不超过 131072 字节。
   - 和 139 的内联不同：这里原样放文件，不做列含义键转小写、知识库字段筛选（139 照的是官方 baseline，`evals/livesqlbench.py:169-188`）。差别写进 Comments，E3 的结果照实读。
4. **大小**：Lite 最大的库三份资料合计 83097 字节（polar，139 Comments 实测），在默认上限内。Full 的 22 个库的大小 `未确认`：由 168 拿到 Full 数据后统计，写进 168 的 Comments；有超过上限的，主会话在 E3 前决定层里的 `docs_in_prompt_max_bytes`（超过上限的库照"超过上限"处理，只写路径）。
5. **快照**：默认关，所有快照不动（`uv run pytest tests/acceptance/test_config_snapshot.py tests/acceptance/test_config_eval_isolation.py -q`）。`config show` 可能多显示两个默认值，看 `tests/acceptance/test_config_cli.py` 等验收测试是否钉了它的输出；钉了就停下。
6. **删 139**（decisions.md 第 2 项"139 的 `--inline-assets` / `tasks-inline/` 之后删掉"）。读代码后定：在本工单删，单独一个提交。依据：
   - LSB 快照不读生成的任务（`tests/acceptance/product_config_support.py:763-780` 用固定的 `LSB_TASK`），所以删除不挪快照；
   - 默认生成的任务在 139 时已证明和开关关着时逐字节相同（139 Comments 的 1980 个文件对比），删掉开关不改 `tasks/` 的任何字节；
   - `lsb-dev-inline-3` 没跑过（`../../livesqlbench/spec.md` "D1 结果"：D2、D3 暂停），没有结果依赖 `tasks-inline/`；
   - 风险只在合并冲突：167、168 改同一批函数，所以本工单在它们合入后开工。
   - 删完后 `da-remote check` 不能因为服务器上还留着 `tasks-inline/` 报错（删掉这项检查即可，不删服务器目录）。
7. **审查**：改 `src/`，两道审查（`da-review main`，再 `eng:code-review main`）和 Codex PR 审查（AGENTS.md 工作流程第 5、7 步）。

## Acceptance

- [ ] 单元测试：
  - 不设新键时 `context_prompt` 输出和改动前逐字相同；
  - 打开、目录 3 个小文件：全文按相对路径顺序出现在 `Docs:` 之后；
  - 打开、总大小正好等于上限：全文进；多 1 字节：只有路径和超过上限的说明；
  - 目录里有 `.env`：不读、不计、不出现在提示词；非 UTF-8 文件：跳过并说明；
  - 配置检查：`docs_in_prompt_max_bytes = 0` 拒绝加载并报出文件和键；没有 `docs` 却设了 `docs_in_prompt = true` 时的行为写明并测（拒绝或忽略，工单 agent 定）；
  - 全文放进来时 `ClaudeAgentOptions.system_prompt` 是 `SystemPromptFile`，文件内容就是完整的系统提示词；一份超过 131072 字节的提示词（上限内最大的 docs 加 LSB 配置的预加载 Skill，或调高上限）照样走文件；关着或超过上限只写路径时仍是字符串，和今天逐字相同；
  - 只叠 `lsb/sources.toml` + `lsb/docs-in-prompt.toml` 时，合并结果里 `[sources.<固定名>]` 的 `env`、`docs` 还在。
- [ ] 两条快照验收测试照旧通过；`uv run pytest tests/acceptance -q` 通过。
- [ ] 工单 agent 贴一次 `data-agent config show --config <带 docs_in_prompt 的配置>` 的输出，和一个单元测试打印出的系统提示词里 `## Data sources` 一节（全文放进来的那种）。真实运行由主会话做（工单 agent 在 Comments 给出命令：本机 DuckDB 样例，`data-agent run --type query --config <带 docs_in_prompt 的配置>`；再在服务器上用 LSB 的一道题叠 E3 的层跑一次，看容器里的 CLI 认 `--system-prompt-file`），主会话贴事件文件里的 `config` 事件（事件文件有没有记系统提示词全文 `未确认`，没记就贴提示词文件的字节数）。
- [ ] 删 139 后：`rg -n "inline_assets|tasks-inline|inline-assets" evals scripts tests docs/setup.md` 没有残留；默认生成的任务和删之前逐字节相同（本机公开 HF 数据，`diff -r`；生成时 `LSB_PG_WRITE_PASSWORD` 给一个假值，`[verifier.env]` 只写变量引用不写值，`evals/livesqlbench.py:248`，答案用空文件，删前删后同一个假值；`write_password()` 没设就退出，`evals/livesqlbench_server.py:146-150`）。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；`config show` 输出和单元测试打印的 `## Data sources` 一节；给主会话的真实运行命令；删 139 前后生成任务的 `diff -r` 结果；两道审查的结果和不修的理由。

## Stop conditions

- 要改 `tests/acceptance/` 才能过（含 `config show` 输出被钉死）。
- 本机实测 CLI 不认 `--system-prompt-file`：改用 Context 3 的长度守门退路，在 Comments 写明；两条都走不通就停下。
- 任何快照挪了。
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
- 2026-11-29（主会话，审查之后）：照审查改（spec "主会话已定" 20、23、24）：全文放进提示词时系统提示词走 SDK 的 `SystemPromptFile`（已核实 SDK 0.2.187 和自带 CLI 支持），避开 argv 的 131072 字节上限；Full 的 docs 大小由 168 统计；真实运行归主会话；删 139 的对拍给假口令；和 170 的合并顺序；层不写 `[prompts]`；行号以函数名为准；网页运行是否带新键要查。
