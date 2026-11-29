# 169 — 产品功能：小的 docs 目录全文进系统提示词；删掉 139 的内联任务（spec C）

Status: ready-for-agent
Blocked by: 167、168
依赖说明：不是功能依赖。本工单删 139 的代码要改 167、168 也改的 `evals/livesqlbench.py`、`evals/livesqlbench_server.py`；层文件要用 167 在冲榜数据源层 `lsb/sources.toml` 里写的固定数据源名。
Spec: ../spec.md
Claimed by: —
Branch: —

## Goal

数据源可以设成"docs 目录小就整份放进系统提示词"：打开、且目录总大小不超过上限（默认 100 KB）时，文件全文进系统提示词；超过上限或关着时照今天只写路径。默认关，所有现有快照不变。LSB 有一个层文件打开它（E3）。之后删掉 139 的 `--inline-assets` 和 `tasks-inline/`。

## Authority

- May edit：
  - `src/data_agent/config.py`：`SOURCE`（`:224-238`）加键；
  - `src/data_agent/agent.py`：`SourceContext`、`source_contexts`、`context_prompt`（`:2160-2220`）；
  - `docs/setup.md`："`[sources.<名字>].docs`" 一条（`:252-260`，删掉 `:260` 的"已知限制"）和 `config show` 相关处；
  - 新建 `evals/profiles/layers/lsb/docs-in-prompt.toml`：开关只写在这个 lsb 层里，对 167 在 `lsb/sources.toml` 里写的固定数据源名打开它（spec "主会话已定" 2）；它总是和 `lsb/sources.toml` 一起叠，排在它后面（E3：`--layer evals/profiles/layers/lsb/sources.toml … --layer evals/profiles/layers/lsb/docs-in-prompt.toml`）；
  - 删 139：
    - `evals/livesqlbench.py` 的 `asset_sections`（`:169-188`）和 `instruction`、`write_task`、`generate_tasks` 的 `inline_assets` 一路；
    - `evals/livesqlbench_server.py` 的 `--inline-assets`、`INLINE_TASKS_DIR`、`prepare` 里第二次 `generate`、`check` 里内联任务的两行（`:11-19`、`:67`、`:153-172`、`:387-391`、`:436-452`、`:672`、`:706-711`）；
    - `scripts/da-remote` 的 `benchmarks` 结尾提示（`:533-536`）；
    - `tests/test_livesqlbench_inline.py` 和其他测试里内联任务的部分；`docs/setup.md` 里内联任务的命令；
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
   - 这个形状要求 LSB 层能写出数据源名：`lsb/sources.toml` 里的数据源名是固定的（spec "主会话已定" 2），所以成立。基础配置和现有层都不加这个开关。`[prompts]` 只认三个键（`docs/setup.md:244`），不放那里。
3. **行为**：
   - 关着：输出和今天逐字相同。
   - 开着、目录里普通文件（递归，不跟随指向目录外的链接）总字节数不超过上限：在 `Docs:` 行后按相对路径排序写出每个文件的路径和全文。凭据文件（`.env*`、密钥等，和文件工具守卫同一套规则，`docs/setup.md:254`）不读、不计、不写；不是 UTF-8 的文件不写，提示词里说明跳过了哪个。
   - 开着但超过上限：照今天只写路径，再加一句"目录有 N 字节，超过上限，没有放进来"。
   - 全文怎么分隔（标题、代码块）参照现有 `## Instructions` 一节的写法（`agent.py:2212-2217`）。
   - 和 139 的内联不同：这里原样放文件，不做列含义键转小写、知识库字段筛选（139 照的是官方 baseline，`evals/livesqlbench.py:169-188`）。差别写进 Comments，E3 的结果照实读。
4. **大小**：LSB 最大的库三份资料合计 83097 字节（polar，139 Comments 实测），在默认上限内。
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
  - 配置检查：`docs_in_prompt_max_bytes = 0` 拒绝加载并报出文件和键；没有 `docs` 却设了 `docs_in_prompt = true` 时的行为写明并测（拒绝或忽略，工单 agent 定）。
- [ ] 两条快照验收测试照旧通过；`uv run pytest tests/acceptance -q` 通过。
- [ ] 真实运行一次（本机 DuckDB 样例，`data-agent run --type query --config <带 docs_in_prompt 的配置>`），贴事件文件里 `config` 事件和系统提示词中 `## Data sources` 一节。
- [ ] 删 139 后：`rg -n "inline_assets|tasks-inline|inline-assets" evals scripts tests docs/setup.md` 没有残留；默认生成的任务和删之前逐字节相同（本机公开 HF 数据，`diff -r`）。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；真实运行的命令与输出；删 139 前后生成任务的 `diff -r` 结果；两道审查的结果和不修的理由。

## Stop conditions

- 要改 `tests/acceptance/` 才能过（含 `config show` 输出被钉死）。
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
