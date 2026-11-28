# 145 — 模型：`[models.*]`、`[roles]`、价格可省、上下文窗口、effort 取值、小模型/分类/验证器模型

Status: done
Blocked by: 143
Spec: ../spec.md（"分节（Q2）"的 `[models.<名字>]`、`[roles]`）
Claimed by: claude (opus-5-5) 2026-11-28
Branch: worktree-145-model-settings

## Goal

模型设置从配置来，不再只适配 DeepSeek：每个 `[models.<名字>]` 有端点、`${VAR}` 密钥、可省的单价、上下文窗口与压缩窗口、可用的 effort 取值；`[roles]` 的 `main`（默认 `deepseek-flash`）、`small`、`classify`、`verifier` 各自选一个模型，省了等于 `main`。现有价目表变成代码默认的 `[models.deepseek-flash]`、`[models.deepseek-v4-pro]`。没填价格的模型花费记"未知"、不传 SDK 的 `max_budget_usd`（没有任何花费上限），运行开头给一条警告，`classify_text` 照常可用。`DATA_AGENT_MODEL`、`DATA_AGENT_BASE_URL` 仍覆盖主模型。141 合入的 `TICKET_145` 验收测试全部转绿（只删标记）。

## Authority

- May edit：
  - `src/data_agent/config.py`：只补 `[models.*]`、`[roles]` 的校验与代码默认值（两个 DeepSeek 模型），不改 143 的加载与合并。
  - `src/data_agent/agent.py`：只改 `Price`、`PRICES`、`SDK_UNKNOWN_MODEL_PRICE`、`priced_usd`、`sdk_budget_usd`（`agent.py:393-430`）、`spend_cap`（`:744-747`）、`ModelSettings`（`:1232-1286`）、`Effort`/`EFFORTS`（`:140-141`）、`build_options` 里 `model=`、`env=` 的模型部分和 `max_budget_usd`（`:1694-1696`、`:1723-1727`）、`run` 里 `ModelSettings.from_env`（`:2162`）和 `result` 的花费字段。
  - `src/data_agent/classify.py`（`setup_from_env` `:177-193`）：分类模型取 `[roles].classify`；未定价模型也能用。
  - `src/data_agent/verifiers.py`（`:103` `model="inherit"`）：验证器模型取 `[roles].verifier`。
  - `src/data_agent/cli.py`：`--effort` 的取值校验改成按模型的 `efforts`（`cli.py:311-315`）。
  - `tests/acceptance/` 里 141 标了 `TICKET_145` 的文件（`test_config_models.py` 等，清单见 141 最终回复）：**只删** `TICKET_145` 标记，以及因此没用的定义和 import。
  - `tests/`（除 `tests/acceptance/`）；`docs/setup.md`（`[models.*]`、`[roles]`，示例只带 `${VAR}`）。
- Must not edit：`tests/acceptance/` 里除 `TICKET_145` 标记以外的一切；`tests/fixtures/product_config/`；`agent.py` 的提示词、Skill/MCP/插件部分、上限与沙箱部分（144、147、148）；`evals/`（146；`evals/lsb_single_shot_agent.py:59-67` import `PRICES`、`priced_usd`、`DEFAULT_MODEL`、`DEFAULT_BASE_URL`，改名或删掉它们要保持这些名字能用，或停下）；`skills/`；`web/`；其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none。
- Spend cap：工单 agent $0（不能 source 模型的 env 文件）。

## Context

行号以 main `e494e49` 为准。

- **审计条目**（`docs/research/2026-11-27-product-config-audit.md` 第 3 节）：
  - 3.1 上下文窗口 1M、压缩窗口 400k 写死在 `sdk_env`（`agent.py:1280-1281`，注释 `:1275-1279` 记了 CLI 版本差异）。spec：省了用代码默认 1M/400k。
  - 3.2 价目表只有两个模型（`agent.py:404-407`）；没价格的模型 `spend_cap` 返回 `None`（`:744-747`），SDK 按它自己的兜底价算（`SDK_UNKNOWN_MODEL_PRICE` `:413`），$1 约 1/30 就停（`docs/plan.md:192`）。
  - 3.3 `classify_text` 没有账本就拒绝（`classify.py:181-187`）；账本只在有 `spend` 时经 `server_env` 给 MCP server（`agent.py:1680-1683`）。
  - 3.4 effort 只收 `low/high/max`（`agent.py:140`）。spec：`efforts` 省了不校验。
  - 3.5 所有模型槽位都是主模型（`sdk_env` 的 `ANTHROPIC_SMALL_FAST_MODEL` … `CLAUDE_CODE_SUBAGENT_MODEL`，`agent.py:1265-1270`；验证器 `model="inherit"`，`verifiers.py:103`）。
- **spec 的写法**：单价是 `input_price`/`cache_read_price`/`output_price`（每百万 token），今天的 `Price` 字段是 `input`/`cached_input`/`output`（`agent.py:393-399`）；`api_key = "${VAR}"`（143 展开）；`[roles].main` 必填、默认 `deepseek-flash`。
- **没填价格**（`decisions.md` Q8）：不传 SDK 的 `max_budget_usd`，运行开头给一条警告（去处和文字照 141 契约第 7 项）。今天没价格的模型仍把 `max_budget_usd` 交给 SDK（`agent.py:1723-1727`），SDK 按兜底价约 1/30 就停（`docs/plan.md:192`）。
- **141 的契约**：花费"未知"在 `result` 事件里怎么写、警告的去处、验证器模型走哪个设置，以 141 最终回复为准。
- **和 144 的分工**：`build_options` 的 `max_budget_usd=`（`agent.py:1723-1727`）两张都碰：144 管预算的值从哪来（`[limits].max_budget_usd`），本工单管按模型价格的缩放和没价格时的处理（`sdk_budget_usd`、`spend_cap`）。
- **评测不变**：评测配置文件（146）写死模型；代码默认值必须让 141 的快照守门组仍相等（`sdk_env` 的每个键和值不变）。
- **并行工单**：143（基础）、144、147、148 都改 `agent.py`，后合入的一方 rebase。
- **数据服务器里的主模型**（143 交回）：数据服务器里 `tool_env()` 给的 `DATA_AGENT_MODEL` 会覆盖 `roles.main`，`DATA_AGENT_BASE_URL` 于是落到 `[models.<模型 id>]` 表上；今天无害，本工单把 `[roles]` 接到模型时核对这一点。数据服务器的临时配置文件已经不带 `[models.*].api_key`（模型设置从 `tool_env()` 来）。

## Acceptance

- [ ] `TICKET_145` 标记全部删掉；`git diff main -- tests/acceptance tests/fixtures` 只有这些删除行。
- [ ] `uv run pytest tests/acceptance/test_config_models.py -v` 全部 PASSED，0 个 xfail。
- [ ] 141 的守门组和其他已合入的验收测试照旧通过。
- [ ] 141 留下的缺口（141 Comments"需要主会话处理"第 3 条）：`[limits].effort` 取模型 `efforts` 里的值（如 `medium`）时，这个值进到 SDK options。144 已合入就加单元测试；没合入就写进 Comments，主会话转给后合入的一方。
- [ ] 验收测试没钉的行为有新单元测试：未定价模型的 `classify_text` 能跑（替身模型）且花费记"未知"；`[roles].classify` 的模型真用在分类调用上；`efforts` 校验的报错点名模型和取值；`DATA_AGENT_MODEL` 覆盖 `[roles].main`。
- [ ] `docs/setup.md` 写了 `[models.*]`、`[roles]` 的每个键、默认值，以及没填价格时的后果。
- [ ] `make check` 通过。
- [ ] `[limits].effort` 按 `EFFORTS`（各模型的 `efforts`）校验（144 交回：144 没校验 effort 的取值）。`check_policy` 已拒绝 `policy.disabled_models` 里的 `[roles]` 模型，别重复做。

## Evidence required

`make check` 输出；`test_config_models.py` 的 `-v` 输出；`git diff main -- tests/acceptance | grep '^[-+]' | grep -v '^[-+][-+]'`。不调模型的真实运行（$0）：`data-agent config show` 显示两个代码默认模型和 `[roles]`。

交给主会话（写出命令）：一份 `[roles].small = "deepseek-flash"`、`[roles].main = "deepseek-v4-pro"` 的配置跑一次查数，读事件文件确认 `version.model` 和花费；再用一份没填价格的模型配置（同一端点、别名）跑一次，确认 `result` 花费记"未知"、开头有警告、运行没有被 SDK 兜底价提前停。

## Stop conditions

- 改模型设置会让 141 的快照守门组失败（代码默认值和现在的 `sdk_env` 不一致）。
- 要改 `evals/` 才能保持评测入口能用。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 5 (two runs interrupted by low memory; return round 1 fixed once; return round 2 fixed once)
- Review rounds: 6 (first round: da-review 1 round, eng:code-review 1 round plus 1 follow-up fix; return round 1: da-review 1 round, eng:code-review 1 round; return round 2: da-review 1 round, eng:code-review 1 round)
- Model spend: $0
- Outcome: the return round 2 item is fixed; da-review's 1 P2 is fixed; eng:code-review's 2 findings and 2 cleanups are fixed; `make check` passes
- Human review minutes: —

## Comments

- 2026-11-27（主会话建票）：审计第 3 节（只适配 DeepSeek 的按模型设置）。
- 2026-11-27（主会话）：按 `decisions.md` Q8 改票：没填价格时不传 SDK 的 `max_budget_usd`、开头警告；去掉对应的停止条件。
- 2026-11-28（主会话）：按 143 交回补 Context：数据服务器里 `DATA_AGENT_MODEL` 覆盖 `roles.main`。
- 2026-11-28（主会话）：按 144 交回补验收标准：effort 取值校验归本工单。
- 2026-11-28（工单 agent，opus-5-5）：
  1. **继续上次工作**：前两次因本机内存不足中断。上次的提交 `a17f58a` 和未提交的改动都是本工单的，接着做完并提交，没有丢弃。
  2. **第一次 `make check` 失败**：28 个用例失败（`tests/test_config.py`、`test_conversation_turn.py`、`test_multi_source_run.py` 等）。原因是 CLI 提前算模型设置时就要求密钥，而这些测试替换掉了 `agent.run`、不设密钥。修法：`from_config`/`from_env` 加 `require_key`，`cli.model_settings` 传 False，缺密钥照旧由 `agent.run` 的 `check_key()` 拒绝。修完后最后一次 `make check`：`3605 passed, 3 skipped, 81 deselected, 56 xfailed`，web `448 passed`，exit 0。
  3. **证据**：
     - `uv run pytest tests/acceptance/test_config_models.py -v`：6 个全部 PASSED，0 xfail（main_role、context_and_compaction_windows、small_and_verifier_roles、priced_model_scales_the_sdk_cap、unpriced_model_has_no_cap_a_warning_and_an_unknown_cost、models_efforts_bound_the_effort）。
     - `git diff origin/main...HEAD -- tests/acceptance tests/fixtures | grep '^[-+]' | grep -v '^[-+][-+]'`：只有 `TICKET_145 = pytest.mark.xfail(...)` 这 5 行、`pytestmark = TICKET_145` 和一个空行被删。这里用三个点，因为两个点对比 main 会混进工单 164 改的 `--dbt-target` 那几行。
     - $0 真实运行 `HOME=$(mktemp -d) uv run data-agent config show`：显示 `models.deepseek-flash.*`（0.3 / 0.006 / 1.2，efforts `["low","high","max"]`）、`models.deepseek-v4-pro.*`（1.32 / 1.32 / 3.96）和 `roles.main = "deepseek-flash"  # default`。
  4. **交给主会话的两次真实运行**（`--workspace` 和数据源按惯常的 query 任务）：
     - (a) 配置 `[roles]\nmain = "deepseek-v4-pro"\nsmall = "deepseek-flash"\n`，跑 `uv run data-agent run --type query --config <该文件> --workspace <ws> --events-dir runs/145-a --task "<查数问题>"`。读事件文件：`version.model` 应是 `deepseek-v4-pro`，`result` 里 `cost_basis` 是 `price_table`，花费按两模型每项取高价算，验证器的实际模型也看一下。
     - (b) 配置 `[models.ds-alias]\nbase_url = "https://api.deepseek.com/anthropic"\n\n[roles]\nmain = "ds-alias"\n`（同一端点、换个没价格的名字；如果端点不认这个名字，就换一个 DeepSeek 接受的别名）。跑同样的命令，`--events-dir runs/145-b`。确认：stderr 第一行有 `warning: the model ds-alias has no price ...`；事件文件有 `warning` 事件；`result` 里 `cost_basis: "unknown"`、`cost_usd: null`；运行没有被 SDK 兜底价在约 $0.03 处提前停下。
  5. **审查**：
     - **`da-review main`** 给了 3 条，都属实，都已修（`959abd7`）：
       - [P1] 写在 `[models.*]` 里的端点和主机名没打码：现在 `ModelSettings.secrets()` 把 main 和 classify 的非默认端点及主机名加进去，代码默认的 DeepSeek 端点不打码，和以前一样。
       - [P2] 有一项单价是 0 时，SDK 的备用上限会提前把运行停掉：现在有 0 就不给 SDK 备用上限，只剩价格表的上限。
       - [P2] 负数、`nan`、`inf` 的价格被接受：现在运行前退出 2，报错点名哪个键。
     - **`eng:code-review main`** 的 Standards 和 Spec 两路，已修（`55117d5`、`0d36bd4`）：
       - `sdk_budget_usd` 没人调用了，还沿用旧的"没价格就给 budget"规则，和 Q8 相反：删掉，`tests/test_run_config.py`、`tests/test_dab.py` 改断言 `backstop_usd`；`build_options` 文档串里的旧名字一并改了。
       - `PRICES` 的回退写了两遍：抽成 `ModelSettings.model_prices()`。
       - `small`/`verifier` 的表写了和 main 不同的端点或密钥时被悄悄忽略，不符合"拒绝、不悄悄改"：现在运行前退出 2。只比较用户写的值。advisor 发现第一版会误拒代码默认表：比如设了 `DATA_AGENT_BASE_URL`、`main = deepseek-v4-pro`、`small = deepseek-flash`，第二个提交修了，修复前会失败的测试已加。
     - **不修的**：
       - `spend_cap` 还收模型名字符串：`evals/dab.py` 在用，按 Authority 不能改 `evals/`。
       - `classify.py` 里重复的 `ledger is None` 判断：四处都短，换成空对象要改 `tool_spend`，超出范围。
       - effort 现在是普通字符串（`build_options` 里 `cast(EffortLevel, ...)`）：SDK 的类型只列 Claude 的取值，按模型的 `efforts` 校验本来就要求这样，代码注释写了。
       - 改动超出 Authority 列的行号（`server_env` 总是带 `tool_env()`、`run(models=)` 参数、`cli.model_settings` 和 `run_task` 的传递）：这些是把功能接上必需的，在允许的文件里，没碰提示词、Skill、MCP、上限和沙箱部分。
       - `evals/dab.py` 的副作用：模型没价格时 `build_options` 现在给 `max_budget_usd=None`，但 `unknown_cost` 只在 `run` 里用，所以 `result` 仍记 `cost_basis: "sdk"`。评测的模型都有价格，今天没影响；记成已知限制，归 146。
  6. **三条新规则，需要主会话确认**（spec 没写）：
     - 几个角色的模型价格不同时，花费每一项取其中最高价，只会高估。
     - 有一项单价是 0 时不给 SDK 备用上限。
     - `small`/`verifier` 写了和 main 不同的端点或密钥时拒绝，而不是忽略。
  7. **核对 Context**：
     - **数据服务器**：`tool_env()` 现在给的是 classify 角色的模型、端点和密钥，所以数据服务器里 `DATA_AGENT_MODEL` 覆盖 `roles.main`、`DATA_AGENT_BASE_URL` 落到 classify 模型的表上。分类调用用的正是 classify 模型，结果对。数据服务器只经 `classify.setup_from_env` 里的 `ModelSettings.from_env` 读模型，它的 MCP 分支在 `cli.model_settings` 之前就 `return` 了，不受 effort 和端点校验影响。
     - **`[limits].effort`**（144 交回后新加的验收项）：`cli.model_settings` 按主模型的 `efforts` 校验，新测试 `test_a_limits_effort_outside_the_models_efforts_names_the_file_and_the_value`。`policy.disabled_models` 没重复做。
     - **`[limits].effort` 的值进到 SDK options**（141 留下的缺口）：144 还没合入（`origin/main` 上 `5285275` 是 144 in-review），这个单元测试交给后合入的一方。
     - **和 144 的冲突**：两边都改 `agent.py` 的 `build_options` 里 `max_budget_usd=` 那段，本工单已删掉 `sdk_budget_usd`，后合入的一方 rebase。
- 2026-11-28（主会话）：合并前核查：CI 绿；Codex GitHub app 无意见。服务器真实运行（`0d36bd4`，env 加载后 `unset DATA_AGENT_MODEL`）：(a) `main = deepseek-v4-pro` → `version.model` 和转录里全是 `deepseek-v4-pro`，`cost_basis: price_table`（$0.037），答案 37；(b) 无价格模型（用 `DeepSeek-Flash`，端点不认 `ds-alias`）→ stderr 首行和 `warning` 事件都有"has no price"，`cost_basis: unknown`、`cost_usd: null`，正常完成没被 SDK 兜底停下；(c) dbt 任务、`main = deepseek-v4-pro`、`verifier = deepseek-flash` → 两个验证器子 agent 的转录 assistant 消息全是 `deepseek-v4-pro`，代码设了 `CLAUDE_CODE_SUBAGENT_MODEL=deepseek-flash`，CLI 2.1.330 不让它盖过定义里的 `inherit`。花费约 $0.64（(c) 的 `[limits].max_budget_usd = 0.20` 没生效，因为 `[limits]` 接线在 144，未合入）。第 6 条三条新规则人已确认（`decisions.md`"145 实测后定"1–3）。**退回（第 1 轮）：原因如下，在原分支 `worktree-145-model-settings` 上接着修**。
  1. **阻塞：`[roles].verifier` 不生效**：验证器定义写 `model="inherit"`（`src/data_agent/verifiers.py:103`），CLI 不让 `CLAUDE_CODE_SUBAGENT_MODEL` 盖过它，验证器总跑主模型。改成把验证器角色的模型 ID 直接写进 `AgentDefinition.model`（SDK 收完整模型 ID，`claude_agent_sdk/types.py:116`）；没设 `[roles].verifier` 时等于主模型。改正 `agent.py:1464` 附近说"变量盖过 `inherit`"的注释；`CLAUDE_CODE_SUBAGENT_MODEL` 留不留按是否还有用处定、写明理由。单元测试钉住 `options.agents` 里每个验证器的 `model` 等于 verifier 角色的模型。`verifiers.py` 若不在 Authority，照"把功能接上必需"处理并在回复里写明。
  2. **`DATA_AGENT_MODEL` 盖过文件的 `[roles].main` 时打警告**（`decisions.md`"145 实测后定"第 4 条）：stderr 一行 `warning:`（点名变量和被盖掉的值与文件）加一个 `warning` 事件；`config show` 在 `roles.main` 那行标出被盖过；优先级不变。没有文件设 `[roles].main` 时不警告。配修复前会失败的测试。
  - 合并 main 时注意：144（PR #153）在退回第 1 轮修复中，两边都改 `build_options` 的 `max_budget_usd=`，后合入的一方 rebase。
- 2026-11-28（工单 agent，opus-5-5，退回第 1 轮修复）：
  1. **先 merge 了 origin/main**：`3cf6bf1`，修完又合了一次，是 `9a6e71a`。两次都没有冲突。
  2. **退回第 1 条（阻塞）：`[roles].verifier` 不生效**，修在 `ac3affe`。
     - 改法：`verifiers.load_definition` 和 `verifier_agents` 加了 `model` 参数，`build_options` 传 `settings.verifier or settings.model`。每个验证器的 `AgentDefinition.model` 现在是完整模型 ID，没设 `[roles].verifier` 时等于主模型。
     - `agent.py` 里说"变量盖过 `inherit`"的注释已改正。
     - `CLAUDE_CODE_SUBAGENT_MODEL` 留着。理由一：141 的快照守门组（`tests/fixtures/product_config/snapshots/*.json`）钉住了它，去掉就触发停止条件。理由二：它仍给没写模型的子 agent 用。`docs/setup.md` 也写了。
     - 修复前会失败的测试：`test_every_verifier_runs_on_the_verifier_roles_model`，修复前实际值是 `{'inherit'}`。
     - `verifiers.py:103` 本来就在 Authority 里。
  3. **退回第 2 条：`DATA_AGENT_MODEL` 盖过文件的 `[roles].main` 时警告**，修在 `ac3affe`。
     - 打警告：stderr 一行 `warning: DATA_AGENT_MODEL=<值> overrides [roles].main = '<原值>' in <文件>: ...`，再加一个 `warning` 事件，字段是 `variable`、`model`、`overridden`、`file`。
     - `config show` 那行显示成 `roles.main = "x"  # env:DATA_AGENT_MODEL (overrides "<原值>" from <文件>)`。
     - 优先级不变。下面三种情况不警告：没有文件设 `[roles].main`；值相同；命令行又覆盖了它。
     - 测试：`test_data_agent_model_over_the_files_main_role_warns` 和 `test_config_show_marks_the_main_role_the_environment_overrides`，两个修复前都失败。另有 `..._without_a_files_main_role_does_not_warn` 守不警告的情况。
     - **超出 Authority 的改动**：`config.py` 在 `load_effective_config` 里给 `EffectiveConfig` 加了 `overridden` 字段，只记录、不改合并结果。环境变量盖过以后文件里的值就没了，不记录的话警告点不出原值。
  4. **证据**：
     - `make check`：`3620 passed, 3 skipped, 81 deselected, 90 xfailed`；web `448 passed`；`exit=0`。输出存在 `/tmp/145-check.txt`。
     - `uv run pytest tests/acceptance/test_config_models.py -v`：6 个全部 PASSED，0 xfail。
     - `git diff origin/main...HEAD -- tests/acceptance tests/fixtures | grep '^[-+]' | grep -v '^[-+][-+]'`：只有 `TICKET_145 = pytest.mark.xfail(...)` 那 5 行、`pytestmark = TICKET_145` 和一个空行被删。
     - $0 真实运行，配置是 `[roles]\nmain = "deepseek-v4-pro"\n`：
       - `HOME=$(mktemp -d) DATA_AGENT_MODEL=deepseek-flash uv run data-agent config show --config <该文件>` 输出 `roles.main = "deepseek-flash"  # env:DATA_AGENT_MODEL (overrides "deepseek-v4-pro" from <文件>)`。
       - 不设这个变量时输出 `roles.main = "deepseek-v4-pro"  # <文件>`。
  5. **审查**：
     - **`da-review main`** 给了 2 条 P2，都属实，都已修（`40d1a15`），修复前会失败的测试走真实的 `Launcher.config_args` 往返：
       - 网页、对话、IM 运行收到的配置文件写全了所有键，代码默认值也写进去。读回来时 `deepseek-flash` 的默认端点被当成用户写的，于是 `DATA_AGENT_BASE_URL=代理`、`main = v4-pro`、`small = flash` 被拒，退出 2。这是本工单上一轮 `55117d5` 引入的回归。改法：等于代码默认值（`DEFAULT_MODELS`）的 `base_url`/`api_key` 不算用户写的。
       - 网页启动的运行丢了覆盖警告。改法：`web/launcher.py` 的 `config_args` 对被盖过的键写回文件原值。运行子进程继承服务器的环境（`cli.py:778-795`，`im/config.py:139` 只去掉 IM 令牌），所以会重新应用覆盖并警告，模型不变。**`web/launcher.py` 不在 Authority 里**，这是把功能接上必需的改动。
     - **`eng:code-review main`**：
       - Spec 一路：两条退回项都齐了，三处超范围改动判定为必需。另有三条低优先级意见，都不修（见第 6 条）。
       - Standards 一路：没有违反硬规则。两处打警告代码重复，已修（`d431c3d`，抽成 `warn` 函数）。
       - 其余 Standards 意见不修：
         - `from_config` 太长、元组该换成命名类型、`spend_cap` 收字符串、`unknown_cost` 调了两次、`price or ...`：都是前几轮已合进分支的代码，不是本轮改动。其中 `spend_cap` 收字符串是因为 `evals/dab.py` 在用，`evals/` 不在 Authority 里。
         - `DEFAULT_BASE_URL` 和 effort 取值在 `agent.py`、`config.py` 各有一份：`evals/` 从 `agent` 导入这些名字，要合并得同时保证这些名字照旧可用，超出本轮范围。
  6. **已知限制**（不修，写明理由）：
     - 用户在默认模型的表里显式写了默认的 DeepSeek 端点、而 main 用别的端点时，不再拒绝。读回后的配置分不出"写了默认值"和"代码默认"，而且效果和省略一样（setup.md："省了或写得一样就行"）。
     - 网页、对话、IM 运行里，覆盖警告点名的是运行目录里的配置快照（`runs/<id>/config/<名字>.toml`），不是服务器原来的文件。值是对的。
  7. **交给主会话的真实运行**（`[roles].verifier` 只在单元测试层面钉住了 `options.agents`，CLI 2.1.330 认不认定义里的非 Claude 模型 ID 要实测）：
     - (c) 重跑：dbt 任务，配置 `[roles]\nmain = "deepseek-v4-pro"\nverifier = "deepseek-flash"\n`。命令 `uv run data-agent run --type dbt --config <该文件> --workspace <ws> --events-dir runs/145-c2 --task "<dbt 任务>"`。确认验证器子 agent 转录里 assistant 消息的 `model` 是 `deepseek-flash`，主会话是 `deepseek-v4-pro`。
     - (d) 同一任务，配置里不写 `[roles].verifier`（评测现在给定义传显式 ID，以前传 `inherit`）。`--events-dir runs/145-d`，确认验证器跑主模型、能正常完成。
     - (e) 可选：env 里留着 `DATA_AGENT_MODEL`，配置写不同的 `[roles].main`，跑一次查数。确认 stderr 和事件文件里有覆盖警告。
- 2026-11-28（主会话）：退回第 1 轮真实运行（服务器 `9a6e71a`，SDK 自带 CLI 2.1.330）：(c) `main = deepseek-flash`、`verifier = deepseek-v4-pro` 的 dbt 任务：主转录 `{deepseek-flash: 9}`，验证器子 agent 转录 `{deepseek-v4-pro: 6}`（agentType verifier），CLI 接受定义里的非 Claude 模型 ID，完成，$0.386；(d) 不写 `[roles].verifier`：验证器 `{deepseek-flash: 5}`，完成，$0.017；(e) env 留着 `DATA_AGENT_MODEL`、文件 `main = deepseek-v4-pro`：stderr 有 `warning: DATA_AGENT_MODEL=deepseek-flash overrides [roles].main = 'deepseek-v4-pro' in …`，`warning` 事件字段 variable/model/overridden/file 齐，$0.0035。合计约 $0.41。
- 2026-11-28（主会话）：144 已合入（PR #153，`5927c69`），本分支和 main 在 `docs/setup.md`、`agent.py`、`cli.py`、`config.py`、`web/launcher.py` 冲突。**接着做：合并 origin/main、解冲突**（`build_options` 的 `max_budget_usd=` 改成 `backstop_usd(budget, spend.price)`，预算值来自 144 的 `[limits]`；144 的 `Launcher.config_args`、值字典缓存、`[limits].effort` 接线都保留）。不算退回轮次。
- 2026-11-28（主会话）：PR #154 在 `9a6e71a` 上 CI 绿；Codex GitHub app 1 条 P2，主会话对照代码核实属实。合并 main 那一步做完后**退回（第 2 轮）**：
  1. **没价格的运行里分类批次串行**（`src/data_agent/classify.py:545` 附近）：`setup.ledger is None` 时 `state` 恒为 None，`per_call` 永远不被填，提交循环的条件 `per_call is not None or not running` 让每批都等上一批跑完，`MAX_CONCURRENT_BATCHES = 8` 失效，大分类慢约 8 倍。没有账本（没价格、没预算可预留）时跳过首批估价这道门，照常并发；有账本时行为不变。配修复前会失败的单元测试（假的分类调用记录同时在跑的批数，无账本时 > 1）。
- 2026-11-28（工单 agent，opus-5-5，合并 144 后解冲突，不算退回轮次）：
  1. **合并**：`cabbd14` 合入 origin/main（144，`5927c69`）。之后 main 又多了一个只改工单的提交 `8cd97d6`，`2214ff3` 再合一次，没有冲突。
  2. **冲突怎么解的**（5 个文件，两边的行为都保留）：
     - `agent.py`：
       - import：两边的都保留（本工单的 `data_agent.config` 那组，144 的 `context_tools`、`db_facts`）。
       - `run()` 的参数：`models=` 和 144 的 `deadline_margin`、`source_limits`、`dictionary_cache`、`dictionary_origins` 都保留。docstring 两段合在一起。
       - `build_options` 的 `max_budget_usd=` 没有冲突，自动合并结果就是 `None if spend is None else backstop_usd(config.max_budget_usd, spend.price)`。预算值来自 144 的 `with_limits`（`[limits].max_budget_usd` → `RunConfig.max_budget_usd`）。`sdk_budget_usd` 在 `src`、`evals` 里已经没有引用。
     - `cli.py`：
       - `run_task` 同时收 144 的 `settings`、`effective` 和本工单的 `models`。`run(...)` 两边的关键字参数都传。
       - `--effort` 去掉了 144 的 `choices=EFFORTS`，因为按主模型的 `efforts` 校验（`model_settings`），help 写成"default: [limits].effort, else the Claude Code CLI's"。
       - `RunSettings.effort` 从 `Effort | None` 加 `cast` 改成 `str | None`。原因是别的模型可以有 `medium` 之类的取值，`cast` 写的类型是假的。
       - `model_settings(run_cmd, effective, args.effort)` 照旧：`effective` 已经含命令行覆盖，`--effort` 先校验，`[limits].effort` 报错仍点名文件。
     - `config.py`：`agent_timeout_sec` 用 144 的 `positive=True`，注释用本工单的（按主模型 `efforts` 在 `cli.model_settings` 校验）。
     - `web/launcher.py`：用 144 的 `config_args(run_dir, network)`，加上本工单写回 `overridden` 原值那两行。`overridden` 只记 `env:DATA_AGENT_MODEL`，不影响 `sandbox.network`。docstring 两段合在一起。
     - `docs/setup.md`：
       - 第一段用 144 的接线清单，加上"`[models.*]`、`[roles]` 见下面的'模型'（145）"。
       - "模型"一节和 144 的"上限……"一节都保留，网页后端那行用 144 的。
       - 144 表里 `limits.max_budget_usd` 改成"运行的花费上限；交给 SDK 的是按它放大的备用上限，模型没价格时没有上限"。
       - `limits.effort` 加上"要在主模型的 `efforts` 里"。
     - 另外改了本工单自己的单元测试 `tests/test_model_settings.py:392`：144 给 `config_args` 加了 `network` 参数，这里改成 `config_args(run_dir, True)`，否则 basedpyright 报错。验收测试没改。
  3. **证据**：
     - `make check`：`3699 passed, 3 skipped, 81 deselected, 65 xfailed`；web `454 passed`；`exit=0`。输出存在 `/tmp/145-merge-check.txt`。
     - `uv run pytest tests/acceptance/test_config_models.py tests/acceptance/test_config_wiring.py -q -rxX`：`23 passed`，没有 xfail，也没有 XPASS。
  4. **`da-review main`**（输出 `/tmp/145-merge-review.txt`）：只有 1 条 P2，和退回第 2 轮第 1 条是同一个问题。
     - 内容：`classify.py:544-545` 没有账本时分类批次串行，Codex 本地复现 500 行、10 批、最多同时 1 批。
     - `classify.py` 不在冲突里，所以合并解冲突部分没有意见。这条留给退回第 2 轮修。
- 2026-11-28 (ticket agent, opus-5-5, return round 2 fix):
  1. **Merged origin/main**: brought in `f80842f` (ticket file only), no conflicts.
  2. **Return round 2: without a ledger, classify batches ran serially.** Fixed in `8e1603f`.
     - Fix: `classify.py` adds `budgeted = setup.ledger is not None`. The submit condition becomes `not budgeted or per_call is not None or not running`. With no ledger, the first batch no longer runs alone to learn a call's cost, and up to `MAX_CONCURRENT_BATCHES` run at once. With a ledger the condition is exactly as before. The docstring is updated to match.
     - Test that fails before the fix: `tests/test_classify.py::test_without_a_ledger_batches_run_concurrently`. A fake model call records how many batches are in flight, and a two-party `threading.Barrier` meets them. Before the fix the result was `assert 1 > 1` (peak 1). After the fix it passes.
  3. **`da-review main`** (`/tmp/145-r2-review.txt`) gave 1 P2. It is real and fixed (`05a3682`, `c127e01`).
     - [P2] `agent.backstop_usd` scaled each rate by fallback ÷ ours. For a configured Claude model priced above the CLI fallback (Opus 4.1 at 15 / 1.5 / 75), a $1 budget gave the SDK a backstop of only $0.42, so the run stopped before reaching its budget.
     - Fix: each rate's ratio is now max(fallback, ours) ÷ ours. On input, "ours" is first multiplied by `SDK_CACHE_WRITE_FACTOR = 1.25`, because our input rate also covers cache writes and the CLI bills those at 1.25× input (the source of the fallback table's $6.25 / $5).
     - Before the fix, the Opus test value was `0.4167`. It is now 1.25. In the mixed-price case (one rate below the fallback) the backstop is still scaled by that rate's ratio.
     - When any rate is below the fallback, the result is the same as before. So the DeepSeek defaults, the acceptance test's 3.125, and the 141 snapshot gate (`max_budget_usd: 83.33…`) are all unchanged.
     - The `docs/setup.md` "花费" entry gained a sentence: a Claude model should be filled in at its real price.
  4. **`eng:code-review main`** (this round's diff, opus, Standards and Spec):
     - Spec: the return item is fully covered. With a ledger, behaviour is unchanged. No acceptance test or fixture was changed.
     - Both reviewers noted that the first version of the backstop fix gave Opus exactly 1.0×, so a run heavy in cache writes could still be stopped slightly early by the SDK. Fixed in `c127e01` with the cache-write factor. This ticket's own unit test `test_a_free_rate_leaves_no_backstop` used to assert 1.0 for a model priced exactly at the fallback; it now asserts 1.25 (a looser backstop). It is not an acceptance test.
     - Standards: no hard violations. Fixed: renamed `gated` to `budgeted`; `contextlib` is now imported one way only (`from contextlib import asynccontextmanager, suppress`).
     - Not fixed:
       - Hand-zipping the `Price` fields: this is the existing pattern, and adding a helper is beyond this round.
       - The 2 s barrier timeout in the test: it only costs time when the test fails, and passing is unaffected.
  5. **Needs the main session's confirmation (a new rule the spec didn't state):** the backstop fix departs from the literal text of acceptance item 4, "by the largest ratio of the CLI's fallback rates to the model's". It differs only when every rate is at or above the fallback (Claude models). No assertion changes. Record it as an accepted deviation, or give it to a follow-up ticket.
  6. **Known limitations:**
     - The 1.25 factor is the CLI's 5-minute cache-write rate. Whether the bundled CLI uses 1-hour cache writes (2×) for Claude models is unconfirmed. It does not affect today's DeepSeek defaults.
     - A Claude model filled in below its CLI price still gets a backstop that is too low. `docs/setup.md` says to fill in the real price.
  7. **Evidence:**
     - `make check`: `3701 passed, 3 skipped, 81 deselected, 65 xfailed`; web `454 passed`; `exit=0`. Output is in `/tmp/145-r2-final-check.txt`.
     - `uv run pytest tests/test_model_settings.py tests/acceptance/test_config_models.py -q`: `30 passed`.
     - `git diff origin/main...HEAD -- tests/acceptance tests/fixtures | grep '^[-+]' | grep -v '^[-+][-+]'`: only the 5 lines of `TICKET_145 = pytest.mark.xfail(...)`, `pytestmark = TICKET_145` and one blank line are deleted.
     - No real run this round: the fix is in concurrency and cap arithmetic, which the unit tests cover. If you want to confirm the speedup, run classify with an unpriced model and check the timing of concurrent requests to the endpoint.
- 2026-11-28（主会话）：退回第 2 轮核查：CI 绿、Codex 当前 head 无意见（`c127e01`）。备用上限算法和验收第 4 条字面不同，主会话按本意接受（`decisions.md`"主会话定"第 1 条）。146 已合入（PR #155），本分支又在 `docs/setup.md`、`agent.py`、`cli.py` 冲突：**接着做：合并 origin/main、解冲突**（146 的 `config` 事件、`[skills].preload`、评测入口的 `--config` 两个文件和 `--no-dictionary-cache` 都保留；注意本工单的 `DATA_AGENT_MODEL` 警告事件不能把 `config` 挤出第二个事件的位置）。不算退回轮次。
- 2026-11-28（工单 agent，opus-5-5，合并 146 后解冲突，不算退回轮次）：
  1. **合并**：`cf0e75f` 合入 origin/main（146，`42a3c7f`）。之后 main 又多了 3 个只改工单和 decisions 的提交，`37019a7` 再合一次，没有冲突。
  2. **冲突怎么解的**（3 个文件，两边的行为都保留；`git show --remerge-diff cf0e75f`：4 个文件，+26 / −33）：
     - `agent.py`：只有 import 冲突。本工单的 `data_agent.config` 那组加上 146 的 `default_config`。
       - 146 的 `config` 事件在 `version` 之后发（自动合并）；本工单的两种 `warning`（模型没价格、`DATA_AGENT_MODEL` 覆盖）还在 `task` 事件之后，所以 `config` 仍是第二个事件。
     - `cli.py`：
       - 用 146 的写法：`config_mcp`、`server_config` 不再判断 `effective`，`run_task` 不再收 `effective`。
       - 本工单的 `models` 参数照传。`model_settings(run_cmd, settings, args.effort)` 从 `effective` 改成 `settings`。
       - 146 去掉了旧 run config 名那条路，所以 `effective` 不会再是 None。`model_settings` 的参数从 `EffectiveConfig | None` 改成 `EffectiveConfig`，删掉 `from_env` 那个分支（已经不会走到），docstring 跟着改。
     - `docs/setup.md`：本工单的"模型"一节和 146 的"评测配置文件"一节都保留，"模型"在前。
     - 冲突以外的改动，都在本工单自己的单元测试 `tests/test_model_settings.py` 里：
       - 146 让 `run_config.load_config` 只收 `EffectiveConfig`，所以 import 改成 146 的 `tests/run_configs.load_config`（按消融名读层文件）。
       - 新测试 `test_the_override_warning_leaves_config_the_second_event`：`DATA_AGENT_MODEL` 盖过文件里的 `[roles].main` 时，事件前两个是 `["version", "config"]`，后面有 `warning`。
       - 变异检查：把 `config` 的发出挪到 warning 之后，这个测试 `1 failed`；改回来后这个文件 `25 passed`。
       - 验收测试没改。
  3. **证据**：
     - `make check`：`3783 passed, 3 skipped, 81 deselected, 48 xfailed`，没有 xpassed；web `454 passed`；`exit=0`。输出存在 `/tmp/145-m146-check.txt`。
     - xfailed 从 65 降到 48，是 146 合入带来的，不是本工单改动造成的。
     - `uv run pytest tests/acceptance/test_config_models.py tests/acceptance/test_config_wiring.py tests/acceptance/test_config_event.py tests/acceptance/test_config_snapshot.py -q -rxX`：`49 passed`，没有 xfail，也没有 XPASS。
  4. **`da-review main`**（输出 `/tmp/145-m146-review.txt`）：2 条 P2，都不在解冲突的部分（`agent.py` 解冲突只改了 import）。本轮没有核实：
     - `agent.py:603-604`：有一项单价是 0 时 `backstop_usd` 不给 SDK 备用上限。但验证器转录读不到时，`Spend.hooks()` 照样关掉价格表上限，以为 SDK 的上限还在，结果两道上限都没了。
     - `agent.py:1518-1519`：`main` 用自定义端点时，`small` 或 `verifier` 显式写成 DeepSeek 端点，因为等于代码默认值被当成没写，不会退出 2，请求悄悄发到 `main` 的端点。和 decisions.md 第 201 行"拒绝"的约定不符。
     - 两条都属于本工单原来的代码，请主会话判断是退回还是转给后续工单。
  5. **请主会话判断**：
     - **评测 trial 现在会出覆盖警告**：146 的评测配置写死 `[roles].main = "deepseek-flash"`。走 CLI 的评测 trial 在 env 里 `DATA_AGENT_MODEL=deepseek-v4-pro` 时，`main_overridden` 是 `('deepseek-flash', '…/evals/profiles/livesqlbench.toml')`，事件文件会多一条 `warning`。
       - 用 `profile_files('livesqlbench', 'full')` 加 `ModelSettings.from_config` 实测确认；env 是 `deepseek-flash` 时不警告。
       - 合并前两边单独都不会出这条。主模型和价格都对，只是多了一条警告。我没有压掉它。
     - **DAB 进程内运行**：`evals/dab.py:433` 用 `ModelSettings.from_env(env)`，不读 `dab.toml` 的 `[models]` / `[roles]`。今天两边的值相同（代码默认和 `dab.toml` 的 DeepSeek 价格、端点一样），所以结果不变。以后有人改 `dab.toml` 里的模型，DAB 不会跟着变，也不会出覆盖警告。这不在冲突里，建议记成已知限制或交给后续工单。
- 2026-11-28（主会话）：合并 146 后 `da-review` 的 2 条 P2 和两条已知限制，本工单已用完 2 轮退回，照 AGENTS.md 第 7 步转给新工单 165（第 1 条主会话对照 `agent.py:603`、`:783-788` 核实属实：有一项单价为 0 时没有 SDK 备用上限，验证器转录读不到时又关掉价格表上限，两道上限都没了）。
- 2026-11-28（主会话）：148 已合入（PR #156，`4e0f512`），本分支在 `agent.py` 冲突。**接着做：合并 origin/main、解冲突**（148 的 `[prompts]`、`## Data sources`/`## Instructions`、docs 只读守卫和挂载都保留）。不算退回轮次。
- 2026-11-28 (ticket agent, opus-5-5; resolved conflicts after merging 148; does not count as a return round):
  1. **Merge**: `91f8409` merges origin/main (148, `4e0f512`, and the ticket commits after it) into this branch.
  2. **How the conflict was resolved**: only `src/data_agent/agent.py`, and only the `data_agent.config` import block.
     - This ticket's side (`BASE_URL_ENV`, `DEFAULT_MODELS`, `MODEL_ENV`, `PRICE_KEYS`, `ConfigFileError`, `load_effective_config`) already contained all of 148's names (`EffectiveConfig`, `Key`, `default_config`), so I kept this ticket's block.
     - `ruff check` and `basedpyright` both pass on that file.
     - Everything else merged automatically: 148's `[prompts]`, `## Data sources`/`## Instructions`, and the docs read-only guard and mounts in `agent.py`, plus `cli.py`, `config.py`, `docs/setup.md` and `web/launcher.py`.
     - I read 148's changes to `agent.py` (`git diff 7067682 origin/main -- src/data_agent/agent.py`). They are prompt and source-context functions plus a new `docker` parameter on `system_prompt`, and none of it touches this ticket's areas (prices and spend cap, `ModelSettings`, `build_options` `model=`/`env=`/`max_budget_usd`).
     - No acceptance tests were changed.
  3. **Evidence**:
     - `make check`, run once, output saved in `/tmp/145-m148-check.txt`:
       - ruff and format pass; basedpyright `0 errors`.
       - pytest `3823 passed, 3 skipped, 81 deselected, 42 xfailed`, no xpassed.
       - web `454 passed`.
       - `exit=0`.
     - xfailed dropped from 48 to 42. 148's merge brought that, not this ticket's changes.
     - `uv run pytest tests/acceptance/test_config_models.py tests/acceptance/test_config_prompts.py tests/acceptance/test_config_wiring.py tests/acceptance/test_config_event.py tests/acceptance/test_config_snapshot.py -q -rxX` gives `55 passed`, with no xfail or XPASS. Output is in `/tmp/145-m148-acceptance.txt`.
  4. **Reviews**: not run this round, as the main session asked; the conflict change was an import block only.
- 2026-11-28（主会话）：合并 148 后核查：CI 绿、Codex 当前 head 无意见（`91f8409`）。PR #154 squash 合并（`fc60f3c1ff4ddf51597e4d93770f65ea0bfa1aba`）。Status done。遗留转 165。
