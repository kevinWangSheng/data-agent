# 148 — 提示词与业务上下文：`[prompts]`（产品版答题规则）、`[instructions]`、`[sources.*].docs`/`description`、`DB_TYPE` 与任务文件提示挪进评测配置

Status: done
Blocked by: 143、146
Spec: ../spec.md（"分节（Q2）"的 `[prompts]` 一条、`[instructions]`、`[sources.<名字>]` 的 `description`/`docs`）
Claimed by: claude (148 worktree session, 2026-11-28)
Branch: worktree-148-prompts-and-context

## Goal

产品提示词不再带评测的东西，使用者能放自己的业务上下文：`[prompts]` 可覆盖提示词片段，至少 `answer_rule`；产品默认用产品版答题规则（允许表格、可以写假设）；所有评测配置文件（DAB、LiveSQLBench、jaffle 用的）保留现在的答题规则（`decisions.md` Q8）。`DB_TYPE` 那句只写进 `evals/profiles/data-eng-bench.toml`。任务文件提示产品运行总是加，评测配置文件照现在的条件（只在验证器开时）。`[instructions].files` 的内容进系统提示词；`[sources.<名字>].description` 进提示词，`docs` 留在工作区外、agent 只读（见 Context"`docs` 放哪"）。141 的快照守门组（评测运行参数）照旧逐项相同；`TICKET_148` 验收测试全部转绿（只删标记）。

## Authority

- May edit：
  - `src/data_agent/config.py`：只补 `[prompts]`、`[instructions]`、`[sources.*].description`/`docs` 的校验，不改 143 的加载与合并。
  - `src/data_agent/agent.py`：只改提示词部分：`SYSTEM_PROMPT`（`agent.py:147-153`）后的追加段、`ANSWER_RULE`（`:212-218`）和用它的 `QUERY_PROMPT`（`:249-264`，`CHARTS_QUERY_PROMPT` `:266`）、`DBT_PROMPT` 的 `DB_TYPE` 那句（`:294-295`）、`TASK_FILE_NOTE`（`:307-314`）与 `run` 里加它的条件（`:2301`）、`system_prompt`（`:1360-1383`）里说明文件与数据源描述的段；`run`、`saved_task`（`:335-344`）里任务文件在不开验证器时也要存（产品运行）。不改 Skill 段（147）。
  - `evals/dab.py`：`TASK_PROMPT`（`dab.py:103-126`，用 `ANSWER_RULE` `:125`）改从配置文件的 `[prompts].answer_rule` 取。
  - `evals/profiles/*.toml`：加 `[prompts]`（`dab.toml`、`livesqlbench.toml` 和 jaffle 用的配置写现在的 `ANSWER_RULE`；`data-eng-bench.toml` 写 `DB_TYPE` 那句；以及保持评测行为不变所需的其他片段）。
  - `src/data_agent/web/sources.py`（`DataSource` `:37-47`）：`docs`、`description` 随数据源走。
  - `src/data_agent/workspace_guard.py`：读放行 `[sources.*].docs` 目录（只读，写照旧拒绝）。
  - `src/data_agent/sandbox.py`：Docker 后端把 `docs` 目录只读挂进沙箱（本机模式；容器里的复制由 cloud-deploy 163 统一处理）。
  - `src/data_agent/web/launcher.py`、`src/data_agent/cli.py`：只为把 `docs` 路径交给运行；不复制 `docs`。
  - `tests/acceptance/` 里 141 标了 `TICKET_148` 的文件（`test_config_prompts.py` 等，清单见 141 最终回复）：**只删** `TICKET_148` 标记，以及因此没用的定义和 import。
  - `tests/`（除 `tests/acceptance/`）；`docs/setup.md`（`[prompts]`、`[instructions]`、`[sources.*].description`/`docs`）。
- Must not edit：`tests/acceptance/` 里除 `TICKET_148` 标记以外的一切；`tests/fixtures/product_config/`；`skills/`（ADR-0005：榜单的答题格式不进 Skill）；`agent.py` 的 Skill/MCP/插件（147）、模型设置（145）、上限（144）；`evals/` 里除 `dab.py` 的提示词和 `evals/profiles/` 以外的文件；`web/src/`；其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none。
- Spend cap：工单 agent $0（不能 source 模型的 env 文件）。

## Context

行号以 main `e494e49` 为准；140 合入后 `web/launcher.py` 的行号会移动。

- **审计条目**（`docs/research/2026-11-27-product-config-audit.md`）：
  - 2.3 DAB 判分驱动的 `ANSWER_RULE`（不要表格、不列备选，`agent.py:212-218`；来由见注释 `:207-211`，ADR-0005 Update 2026-11-14）在每个查询提示里（`QUERY_PROMPT` `:263`），对话也有（对话走 `CHARTS_QUERY_PROMPT`，`:266`）；DAB 自己的任务提示词也用它（`dab.py:53`、`:125`）。
  - 2.4 产品 dbt 提示里有 data-eng-bench 的 "`echo $DB_TYPE`"（`agent.py:294-295`，工单 100）。Harbor 命令自己也查 `DB_TYPE`（`harbor_agent.py:385-387`）。
  - 2.5 任务文件提示只在开验证器时加（`agent.py:2301`，`saved_task` 只在 `verified` 时跑，`:2230`），"保持和旧运行可比"（注释 `:307-308`）。
  - 5.1 系统提示是常量，没有说明文件或追加入口（`agent.py:147-153`、`:1360-1383`）。
  - 5.2 查数运行的工作区是空目录（`launcher.py:411-413`）；数据源条目没有文档目录或描述字段（`web/sources.py:33` `KEYS`）。
- **ADR-0005 与 `[prompts]`**：`decisions.md` Q2 定评测配置文件的 `[prompts]` 写榜单官方答题格式不算违反 ADR-0005（复现官方提示、不在 Skill 里、产品默认不受影响）。
- **评测不变**：141 的快照守门组含任务提示词全文。LiveSQLBench 和 jaffle 的查数题今天也经 `QUERY_PROMPT` 拿到 `ANSWER_RULE`；Q8 定所有评测配置文件都保留现在的答题规则，只有产品用新版。
- **`docs` 挂进 Docker 沙箱**：只读挂载时注意 `check_databases_outside`/`check_no_credentials`（`agent.py:2100-2121`）和工作区守卫（`workspace_guard`）对新文件的处理。
- **并行工单**：147 改 `system_prompt` 的 Skill 段、145 改模型设置、144 改上限，都在 `agent.py`；后合入的一方 rebase。
- **`docs` 放哪**（人 2026-11-27 定，`decisions.md`"调研后定"第 3 条，取证 `docs/research/2026-11-27-context-docs-and-snapshot-guards.md`）：`docs` 留在工作区外，不复制进工作区（CLI 的 `--workspace` 是使用者自己的目录）。agent 只读：系统提示词写出每个数据源的 `docs` 路径；`workspace_guard` 放行读、拒绝写；Docker 沙箱只读挂载；小文件可直接进提示词。CLI 和网页运行一样做。141 退回后会按这个改 `test_config_prompts.py` 的那条测试。
- **jaffle 共用 `data-eng-bench.toml`**（146 交回）：jaffle 的 dbt 题用 `evals/profiles/data-eng-bench.toml`，查数题用 `livesqlbench.toml`。`DB_TYPE` 那句写进 `data-eng-bench.toml` 会连带进 jaffle 的 Postgres 题；照 141 的快照守门，jaffle 的提示词要逐字不变，必要时给 jaffle 单独的配置文件。

## Acceptance

- [ ] `TICKET_148` 标记全部删掉；`git diff main -- tests/acceptance tests/fixtures` 只有这些删除行。
- [ ] `uv run pytest tests/acceptance/test_config_prompts.py -v` 全部 PASSED，0 个 xfail。
- [ ] 141 的快照守门组和评测隔离组照旧通过；其他已合入的验收测试照旧通过。
- [ ] 验收测试没钉的行为有新单元测试：`[prompts]` 的未知片段名报错；`[instructions].files` 缺文件报错点名文件；`docs` 目录里的凭据文件（`workspace_guard.credential_files` 认得的）不进工作区。
- [ ] 产品版答题规则的文字写在一处常量；每份评测配置文件里的答题规则与现在的 `ANSWER_RULE` 逐字相同。
- [ ] `docs/setup.md` 写了 `[prompts]`、`[instructions]`、`[sources.*].description`/`docs`。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；`test_config_prompts.py` 的 `-v` 输出；`git diff main -- tests/acceptance | grep '^[-+]' | grep -v '^[-+][-+]'`。不调模型的真实运行（$0）：一次产品查数运行截停前的任务提示词和系统提示词（带一个说明文件、一个数据源描述）。

交给主会话（写出命令）：一份带 `[instructions].files`（一条业务规则，例如"订单金额不含运费"）和 `[sources.shop].description` 的配置跑一次查数，确认答案照了那条规则；一次 dbt 运行确认任务提示里没有 `DB_TYPE`、有任务文件提示。

## Stop conditions

- 写了评测配置文件的 `[prompts]` 后快照守门组仍失败（评测的任务提示词变了）。
- 要改 Skill 文本或 Authority 以外的文件才能做到。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 2
- Model spend: $0
- Outcome: 已实现，在 `worktree-148-prompts-and-context` 上提交 `3062e5a`、`ab8093b`、`7a93f8a`、`02fb00d`，等主会话 push、开 PR。
- Human review minutes: —

## Comments

- 2026-11-27（主会话建票）：审计第 2.3–2.5、5.1、5.2 节。
- 2026-11-27（主会话）：按 `decisions.md` Q8 改票：所有评测配置文件（含 LiveSQLBench、jaffle）保留现在的答题规则；去掉对应的停止条件。
- 2026-11-27（主会话）：按调研后的决定改 Authority 和 Context：`docs` 留在工作区外只读，Authority 加 `workspace_guard.py`、`sandbox.py`，去掉 `prepare_workspace` 复制。
- 2026-11-27（主会话）：按 141 退回第 1 轮后的契约复核补 Context：Goal 和 Context 里"复制或只读挂进工作区"的旧写法改成"调研后定"第 3 条（留在工作区外、只读）。
- 2026-11-28（主会话）：按 146 交回补 Context：jaffle 共用 data-eng-bench.toml 对 `DB_TYPE` 那句的影响。
- **2026-11-28 实现**
  - `[prompts]` 加了三个键：
    - `answer_rule`：查数提示最后一段。不写时用 `agent.PRODUCT_ANSWER_RULE`：先给答案，名字和值照数据原样写，可以用表格，答案后写假设。
    - `dbt_rule`：dbt 提示命令段里多加的一句。
    - `task_file_note`：`always`（默认）或 `with_verifiers`。
    - 其他键名照 143 的 schema 报 "unknown key"，并指出文件和键。
  - 三份评测配置文件都写了现在的 `ANSWER_RULE`，逐字相同，有测试钉住。`data-eng-bench.toml` 另写了 `DB_TYPE` 那句（`dbt_rule`）和 `task_file_note = "with_verifiers"`。jaffle 的 dbt 题本来就用这份，所以不需要给它单独的配置。DAB 的 `TASK_PROMPT` 改从 `dab.toml` 取规则。
  - `[instructions].files` 的全文进系统提示的 `## Instructions` 一节。数据源的 `description` 和 `docs` 绝对路径进 `## Data sources` 一节，Docker 沙箱时另写 `/docs/<名字>`。没有内容时两节都不出现，所以评测提示词不变。
  - 文件是否存在由 `config.check_context` 检查，在 `data-agent run` 时调用，失败退出码 2 并指出文件。不放在加载阶段，是因为 154 以后可能把这两个键改成 git 地址。
  - `workspace_guard` 加了 `read_dirs`：Read、Glob、Grep 能进 docs 目录，凭据文件规则和工作区相同；Write、Edit 拒绝。
  - Docker 沙箱把 docs 只读挂到 `/docs/<名字>`，名字由 `sandbox.docs_mounts` 生成。新增 `mcp-server --docs MOUNT DIR` 参数，由 run 传入。
  - 以下情况拒绝开跑：
    - docs 里有凭据文件，或有名字像 DuckDB 的文件；
    - docs 里有本次运行自己的库文件，不管叫什么名字；
    - docs 路径里有逗号。
  - `DataSource` 带上 `description`（取原文，不展开 `${VAR}`）和 `docs`。
  - "凭据文件不进工作区"这一条，按现在的方案（docs 不复制）理解为：文件工具读不到 docs 里的凭据文件，Docker 运行遇到这类文件就拒绝挂载。
- **第 3 步，$0 真实运行**
  - 脚本 `/tmp/da148/evidence.py`：一次产品查数运行，带一个说明文件、一个数据源描述和一个 docs 目录。会话在 SDK 客户端处截停，不调模型，退出码 2 是截停造成的。截停前的提示词如下：
    ```
    ## Data sources
    - `shop`: The web shop's orders since 2019, one row per order.
      Docs: /private/tmp/da148/ev/docs
    ## Instructions
    The user's instructions for this work. Follow them.
    Order amounts exclude shipping: use amount - shipping.
    …（任务提示结尾）
    End with a final message that gives the answer first. Write names and values exactly as they appear in the data. Show several rows or values as a table when that is easier to read. After the answer, state the assumptions you made, …
    ```
  - `make check`：exit 0；basedpyright 0 errors；3789 passed、48 xfailed；web 454 passed。输出存在 `/tmp/da148/check4.txt`。
  - `pytest tests/acceptance/test_config_prompts.py -v`：6 个 PASSED，0 个 xfail。和快照守门组、评测隔离组一起跑是 35 passed。
  - `git diff main -- tests/acceptance | grep '^[-+]' | grep -v '^[-+][-+]'`：只有 `TICKET_148 = pytest.mark.xfail(...)` 那 5 行和 `pytestmark = TICKET_148`。
- **审查**
  - `da-review` 第 1 轮提了 3 条，都属实，已修（`ab8093b`）：
    - docs 里有本次运行的库文件时，即使文件不叫 `.duckdb` 也要拒绝；
    - docs 和工作区互相包含时拒绝；
    - 网页 dbt 复制项目时跳过 docs 目录。
  - `eng:code-review` 第 2 轮，已修（`7a93f8a`）：
    - Spec 审查发现 docs 是 `dbt_project` 的上级时，复制出来是空项目。改成只跳过 docs 目录本身；`dbt_project` 就是 docs 目录或在它里面时，提交返回 400。
    - `source_contexts` 每次运行只算一次。
    - `prompt_value` 改名为 `config_value`。
    - `--docs` 的报错按原因分开写。
    - 去掉了 `docs and …` 这种写法。
  - 没修的，附理由：
    - 三份配置文件里各有一份答题规则：配置文件之间不能共用一段，测试已经钉住三份都和旧规则逐字相同。
    - `SourceContext` 和 `DataSource` 字段重复：前者是运行时展开后的值，后者是写进配置文件的原文，用途不同。
    - `task_file_note` 没在 schema 里写默认值：写了会改变所有运行的默认配置全文和哈希，和 `answer_rule` 一样保持不写。
    - 小文件不自动放进提示词："调研后定"第 3 条写的是"可"，作为已知限制写进了 setup.md。
- **待人定**
  - docs 和工作区互相包含时，任何后端都拒绝开跑。这会拒掉 `--workspace <dbt 项目>` 配 `docs = <项目>/docs`，可能是最常见的 CLI 用法。
  - 另一种做法是守卫在工作区里也拒绝写 docs。但 Docker 工作区挂载是可写的，沙箱 shell 仍然能改，所以那样做 docs 就不再只读。
- **已知限制**
  - Glob 用指向 docs 的绝对 `pattern`、不带 `path` 时仍会被拒，只有 `path=<docs>` 的写法能用。
- **对评测的影响**
  - 评测配置文件的文字变了，`configs_sha256` 跟着变，`evals ablate` 会拒绝在已有的 `--out` 上续跑。下次跑要换新的 `--out`。
- **并行工单**
  - 写完时 main 上只多了一个工单状态提交（`3d65364`），没有代码冲突。145、147 后合入的一方要 rebase：`system_prompt`、`build_options`、`run` 都改了。
- 2026-11-28（主会话）：交回的"待人定"由主会话定（`decisions.md`"主会话定"第 6 条）：docs 和工作区互相包含时照旧拒绝（"调研后定"第 3 条：docs 留在工作区外、只读；Docker 工作区挂载可写，包在里面就做不到只读）；报错要写明"把 docs 移到工作区外"，合并前核对报错文字。
- 2026-11-28（主会话）：合并前真实运行（服务器 `02fb00d`，约 $0.028）：查数运行系统提示词有 `## Data sources`（描述、docs 路径和沙箱里的 `/docs/shop`）和 `## Instructions`（业务口径：只算 completed 订单），答案 1459.75 照口径算（全部订单 2139.25）；agent 在沙箱 `ls -R /docs/shop` 可读，Read/Glob(path=…) 可读 docs；另起 `DockerSandbox` 直接查：`touch /docs/shop/x`、追加写都报 Read-only file system，`/workspace` 可写。`--workspace` 包住 docs 时退出 2、不起会话，报错"…contain one another; the docs stay read-only only outside the workspace, so move them out of it"。dbt 运行提示词里 `DB_TYPE` 0 次，有"The task above is also saved, read-only, at …"，验证器 PASS，`customer_ltv` 12 行、合计与夹具一致。
- 2026-11-28（主会话）：CI 绿、Codex 无意见（`02fb00d`）；真实运行见上一条。PR #156 squash 合并（`4e0f51281800c2b66b395be394ee506298fd2a90`）。Status done。
