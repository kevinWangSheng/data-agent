# Memory：上游做法与第三方组件取证

日期：2026-12-06。只读取证：不做决定，不写 spec，没有改代码，没有调模型。没有读 `.env*`、`~/.config/data-agent/`、密钥文件。没核实的地方标"未确认"。

背景（已定，人确认过；plan §3 第 86 行，CONTEXT.md:51-53，plan §10 第 350 行）：
- 产品侧照 SignalPilot 的知识库：agent 提议，人在界面里批准后才生效，按连接分开存。
- 评测侧每题从空开始、题后丢弃。
- 以后讨论接哪个第三方组件，不自研。

## 0. 来源与版本

上游仓库（本机 `~/dev/AI/data-agent-refs/` 或 scratchpad 浅克隆；HEAD 用 `git ls-remote` 在 2026-12-06 核对）：

| 简称 | 仓库@commit | 提交日期 | 说明 |
|---|---|---|---|
| SP | SignalPilot-Labs/SignalPilot@f5eee22 | 2026-09-28 | 与远端 HEAD 相同，公开仓库此后没有新提交 |
| SPP-old | signalpilot-plugin@f7b0c09 | 2026-06-19 | 2026-10-11 笔记用的版本 |
| SPP | signalpilot-plugin@ce74638 | 2026-10-26 | 远端 HEAD，"bump signalpilot-dbt to 2.0.0" |
| nao | getnao/nao@74db64c | 2026-12-06 | 远端 HEAD |
| ktx | Kaelio/ktx@94ac9ac | 2026-12-01 | 远端 HEAD |
| dash | agno-agi/dash@6d86fca | 2026-07-10 | 与远端 HEAD 相同 |
| agno | agno-agi/agno@e297925 | 2026-12-06 | dash 依赖的框架 |
| Wren | Canner/WrenAI@fa2422c | 2026-12-07（UTC） | 远端 HEAD |

第三方组件：
- mem0@cae3d8c、graphiti@736cc2a、langmem@4beb9c3、letta@8816d3a、zep@5e9f35d、anthropic-sdk-python@002aeffc。
- 由两个只读子 agent 克隆并查证，克隆在 scratchpad。我抽查了其中 4 条结论（Letta README、Zep README、mem0 `infer=False`、Graphiti 内嵌后端），都与原文一致。其余标"子 agent 查证"。

本仓库：data-agent@3eee357（main）。

---

## 1. 上游怎么做

### 1.1 SignalPilot 知识库（SP@f5eee22，gateway = `signalpilot/gateway/gateway`）

**已核实事实**

- **存什么**：四类文档（`models/knowledge.py:13-22,42-46`）。
  - `context`：每次都注入的"God Doc"。
  - `decisions`：为什么这样建模、哪些表怎么连、过滤掉什么。
  - `rules`：建模规范和业务规则，比如指标怎么定义。
  - `troubleshooting`：已知错误、修法、数据库怪癖。
  - 旧的六类名字在写入时映射到新四类（`:26-33`）。
  - 文档建议写进去的内容（`docs/docs/product/knowledge-base.mdx:28-45`）：用哪张表、业务术语含义、必须遵守的规则、已知陷阱、团队碰到过的报错和修法；一条一事、事实加理由。
- **作用域**：`org` / `project` / `connection`（`models/knowledge.py:36-39`）。
  - 每个作用域允许的类别有白名单（`:18-22`）：
    - org：context、decisions、rules；
    - project：四类都可以；
    - **connection：只有 context、troubleshooting**。
  - connection 的 `scope_ref` 是连接名，project 的是项目 id，org 没有（`knowledge-base.mdx:146-148`；校验在 `models/knowledge.py:110-117`）。
- **字段**（`models/knowledge.py:55-71`）：`status`（active / pending / archived，`:49-52`）、`proposed_by_agent`、`view_count`、创建和修改人。标题必须是 slug（`:89-96`）。
- **谁写、怎么写**：
  - agent 用 MCP 工具 `propose_knowledge(scope, scope_ref, category, title, body, overwrite)`（`mcp/tools/knowledge.py:315-398`）。同键已存在时返回 `rejected_duplicate`，要 `overwrite=true` 才原地改（`:369-390`）。
  - 人可以在界面里新建或编辑。成员走 `force_pending`（`api/knowledge.py:122-139`），发布、编辑、批准、归档只有管理员能做（`api/knowledge.py:3-5,159-175`）。
- **批准流程**：`POST /knowledge/{id}/approve` 把 pending 改成 active（`api/knowledge.py:167-175`，`store/knowledge.py:535-549`，只有 pending 能批）。
  - **"待批准"只在 cloud 模式成立**：
    - `_AUTO_ACCEPT_CATEGORIES` 包含全部四类，`_REVIEW_REQUIRED_CATEGORIES` 为空（`store/knowledge.py:58-59`）。
    - 只有 `force_pending` 或"agent 写入且 `is_cloud_mode()`"才落成 pending（`:260-271`）；agent 原地改已有文档同理（`:416-425`）。
    - `is_cloud_mode()` 看的是 `SP_DEPLOYMENT_MODE == "cloud"`（`runtime/mode.py:11-12`）。
    - 所以本地或自托管模式下，agent 的提议直接 active。SP benchmark 的 skill 也写着 "auto-accepted"（`benchmark/skills/sql-workflow/SKILL.md:25-27`）。同一文件第 28 行说 conventions / domain-rules 会 "queue for human review"，和 `store/knowledge.py:58-59`（所有类别自动接受）不符，是 skill 文字和代码的又一处不一致。
  - 文档（`knowledge-base.mdx:117-119`）和本仓库 2026-10-11 笔记 §4 都写"人批准前不生效"，没有写 cloud 这个限定。
- **批准前评测**："Evaluate change"把 pending 文档以 overlay 方式加进一次评测（`knowledge-base.mdx:124-127`）。
  - `get_knowledge` 和 `search_knowledge` 在评测模式下把绑定到评测 key 的 pending 文档当结果返回，标 `[status: proposed]`（`mcp/tools/knowledge.py:65-83,147-153,246-252`）。
  - 发起评测的入口在 `api/eval_runs.py:150-181`。
  - 还可以设成每次批准后自动跑全套评测（`docs/docs/evals/running.mdx:11-13`）。
- **怎么注入 agent**：
  - **工具**：`get_knowledge`、`search_knowledge`、`read_knowledge`、`propose_knowledge`、`archive_knowledge`（`mcp/tools/knowledge.py:1`；文档 `knowledge-base.mdx:142-148`）。
  - `get_knowledge(task_description)` 返回以下内容（`mcp/tools/knowledge.py:97-213`），输出上限 200 KB（`:23,86-93`）：
    - org 和最多 50 个 project 的 context 类全文（baseline，`:18-21,100-134`）；
    - 加上按任务描述检索到的最多 5 条 decisions / rules / troubleshooting（`:155-208`）。
  - **Skill**：工作流开头要求先调 `get_knowledge`（`benchmark/signalpilot-plugin/skills/dbt-workflow/SKILL.md:51-60`）。原文是："KB entries INFORM your work but do NOT skip any steps"。sql-workflow 的 Step 0a–0c 规定只在验证成功后才调 `propose_knowledge`（`benchmark/skills/sql-workflow/SKILL.md:9-35`）。
  - **产品聊天**：把这几个工具列入允许的工具（`notebook-server/signalpilot/_server/api/endpoints/standalone_chat_prompt.py:45,56`）。
- **`get_knowledge` 不取 connection 层，与文档不一致**：
  - 文档说 AI 先读 org、project 和当前连接的 Context（`knowledge-base.mdx:111-112`）。
  - 但 `get_knowledge` 的 baseline 只查 org 和 project（`mcp/tools/knowledge.py:102-134`），在 `signalpilot/` 下对 `.py`、`.ts`、`.tsx` grep `scope="connection"` 和 `KnowledgeScope.connection`（不含测试），没有命中，也就是没有别处按连接注入。
  - 任务检索调 `search_knowledge_hybrid` 时没有传 scope / scope_ref（`:164-169`），所以搜的是全组织所有作用域。
  - `search_knowledge` 工具本身支持由 agent 传 scope / scope_ref 过滤（`:220-244`；`store/store_knowledge.py:191-218`）。
- **检索**：Postgres 全文检索、词法匹配、进程内 BM25 三路，用 RRF 融合，不用 embedding，也不调外部模型（`knowledge-base.mdx:150-156`；实现文件 `store/knowledge_search.py:9-10`："No embedding models anywhere"）。`store/store_knowledge.py:203` 的 docstring 还写着 "vector"，是过时的注释。
- **其他**：
  - 版本历史和回滚（`KnowledgeEdit`，`models/knowledge.py:126-134`）。
  - 归档是墓碑，不进检索（`knowledge-base.mdx:158-164`）。
  - 检索热度图，保留 90 天（`models/knowledge.py:145-159`）。
  - 按套餐限制存储容量（`knowledge-base.mdx:136-140`）。
- **评测侧**：
  - SP 自己的 eval 是在线上知识库上跑的，"Manual: Grades the whole set against the live knowledge base"（`docs/docs/evals/running.mdx:11`），不是每题从空开始。
  - benchmark 有单独的 `kb_generator` runner，先让 agent 探索项目、往知识库里提议条目（`benchmark/runners/kb_generator.py:1-37`）。
  - benchmark 的每题工作目录只复制所选 skill（`benchmark/core/workdir.py:110-111`），连接注册在共享的 gateway Postgres 里（`benchmark/core/mcp.py:52-63`）。

**SignalPilot 插件已换形态（SPP@ce74638，2.0.0）**

- SPP-old 里调 `propose_knowledge` 的是 `dbt-knowledgebase` skill（SP 仓库内副本 `signalpilot-plugin/skills/dbt-knowledgebase/SKILL.md:123`）。同名的 `knowledge-base` skill 其实是写 `technical_spec.md` 的（`signalpilot-plugin/skills/knowledge-base/SKILL.md:1-24`），和知识库功能无关。SPP 的 `skills/` 里这两个都没有了，新增了 `context` 和 `recommendations`。
- `skills/context/SKILL.md:6-56`：团队知识是项目仓库里的 **context 文件夹**（git，默认分支是事实来源）：
  - `AGENT.md`：每次对话的简报，约 1,500 词以内；
  - `metrics/<topic>/<metric>.yml`：一个受治理的数字，含 `ai_context`、`sql_hint`、`status`；
  - `metrics/_definitions/`、`skills/<name>/SKILL.md`、`evals/` 等。
  - 原则："context 文件是文档不是证据，数据和模型 SQL 优先"（`:19-25`）。
- `skills/recommendations/SKILL.md:7-66`：答完后由 agent 判断有没有 context 缺口或 dbt 缺口。
  - 用 `make_recommendations` 工具提一条建议；"An admin reviews each suggestion and accepts or rejects it as a whole. Accepted changes reach the repository through a pull request. Nothing changes until a person accepts it."（`:12-15`）
  - 门槛高，"Most runs have no gap"（`:17`）；每次运行最多 3 条（`:125-126`）。
  - 用户纠正的内容，如果是适用于以后问题的规则，算缺口（`:51-52`）。
- `make_recommendations` 在 SP@f5eee22 公开仓库里搜不到。服务端实现在哪里、是否开源，**未确认**。

### 1.2 nao（nao@74db64c，`apps/backend/src`）

**已核实事实**

- **用户记忆**：
  - 两类：`global_rule`、`personal_fact`（`types/memory.ts:8`）。
  - 每轮用户消息发出后，后台由 LLM 抽取（`services/agent.ts:802-804`，`agents/memory/memory-extractor-llm.ts`；抽取提示词 `components/ai/memory-system-prompt.tsx:3-60`）。
  - 有 `supersedes_id` 替换旧条（`types/memory.ts:40-44`）。
  - 写入不经人批准。用户在设置页可以编辑、删除（`queries/memory.ts:82-99`），也可以关掉。
- **作用域**：
  - 存取都按 `userId`（`queries/memory.ts:7-31`）。`projectId` 只用于判断开关：用户开关和项目开关都开着才生效（`:33-49`；`services/memory.ts:26-36`）。
  - 所以是"按用户存、项目可关"，不是按项目或连接分开。2026-10-11 笔记用的 nao@5bde830 里 `queries/memory.ts` 也是同样按 `userId` 存取（`:7-41`），所以那份笔记 §4 写的"用户 × 项目"是当时写错了，不是上游后来改的。
- **注入**：写进系统提示词（`services/agent.ts:933-936`）。
- **context recommendations（BETA）**：
  - 由环境变量 `BETA_CONTEXT_RECOMMENDATIONS_ENABLED` 开启，按计划任务运行（`app.ts:674-679`；频率 daily / weekly / monthly，`types/context-recommendation.ts:15-18`）。
  - 一个审计 agent 从对话信号里找 context 缺口。信号包括 `tool_error`、`repeated_correction`、`downvote_theme`、`coverage_gap`、`friction`（`:35-41`）；根因分 context_missing / wrong / not_retrieved（`:62-66`）；修复目标是 rules / data_model / doc / skill / metric（`:69`）。
  - 建议状态有 `open` / `applied` / `dismissed`（`:12`）。人在界面里 `setStatus` 或 `applyToChanges`（`trpc/context-recommendation.routes.ts:200-225`），应用时改写项目里的 context 文件；改的是关联仓库时，要从建议页开 PR（`services/context-recommendation-apply.service.ts:39,128`）。
  - 上述 memory 和 recommendation 相关文件都没有 `@license Enterprise` 头（`grep -rl "@license Enterprise" apps` 对 recommend / memor 无命中）。仓库主体是 Apache-2.0，带此头的文件除外（`LICENSE-ENTERPRISE:1-2`）。

### 1.3 ktx（ktx@94ac9ac，`packages/cli/src`）

**已核实事实**

- MCP 工具 `memory_ingest`："Ingest free-form markdown knowledge into durable ktx memory. Use this for business rules, metric definitions, schema gotchas, recurring findings…"（`context/mcp/context-tools.ts:80-81`）。
- analytics skill 要求每轮有值得记的东西就调用（`skills/analytics/SKILL.md:25`）。
- 带 `connectionId` 才会写进该连接的语义层，不带就只进 wiki（`:37`）。
- 写入是一个 memory agent 在每次会话的 git worktree 里改 wiki 和语义层，最后 squash-merge 回 main（`context/memory/memory-agent.service.ts:58,196,245-273`）。没有人工批准，冲突时放弃（`:265-267`）。
- 许可证 Apache-2.0（`LICENSE`）。ADR-0003 已决定不运行 ktx。

### 1.4 dash 与 agno（dash@6d86fca，agno@e297925）

**已核实事实**

- dash 有两套知识（`dash/settings.py:26-36`）：
  - `dash_knowledge`：静态、人工维护，含表结构、验证过的查询、业务规则；
  - `dash_learnings`：动态，含错误模式、坑、用户纠正。
  - 都是 agno `Knowledge`，也就是向量库（`scripts/load_knowledge.py:12-38`）。
- 学习模式是 `LearningMode.AGENTIC`（`settings.py:33-36`）：agent 出错或被纠正时自己调 `save_learning`（`dash/instructions.py:132-142`），没有审批。
- agno 的 `LearningMode` 有 ALWAYS / AGENTIC / PROPOSE / HITL 四种（`libs/agno/agno/learn/config.py:36-48`）：
  - `PROPOSE` 只支持 learned_knowledge。做法是 agent 在回复末尾写一段 "Proposed Learning … Save this to the knowledge base? (yes/no)"，用户在下一轮说 yes 后它再调 `save_learning`（`stores/learned_knowledge.py:326-356`）。批准发生在对话里，没有待批准队列，也没有状态字段。
  - `HITL` 标注 "Reserved for future use; unsupported by every store"（`config.py:42`）。
  - 作用域：`namespace` 取 "user" / "global" / 自定义字符串（`stores/learned_knowledge.py:15-19`，`config.py:294`）。
- agno 许可证 Apache-2.0（`LICENSE`）。

### 1.5 Wren AI（Wren@fa2422c，`core/wren/src/wren`）

**已核实事实**

- 许可证按路径分（根 `LICENSE` 的路径表）：`core/**`、`sdk/**`、`skills/**`、`examples/**` 是 Apache-2.0，`docs/**` 是 CC BY 4.0；仓库里预放了 AGPL-3.0 全文，"may, in the future" 用于新模块。`core/wren/pyproject.toml:11` 写的是 Apache-2.0。
- **Wren Memory**：基于 LanceDB 的 schema 记忆和查询记忆（`memory/__init__.py:1-10`）。
  - 存储路径是项目内的 `.wren/memory`（`mcp_server.py:36-38`）。
  - 嵌入在本地跑，用 sentence-transformers 或 onnx（`memory/embeddings.py:5-11`）。
- MCP 写工具 `store_query(nl_query, sql_query, datasource, tags)`："Persist a confirmed NL->SQL pair"，先写 markdown 事实来源 `knowledge/sql/<slug>.md`，再尽力写进 LanceDB 索引（`mcp_server.py:496-527`；格式见 `memory/markdown.py:1-18`）。写入不经审批。
- 业务规则来自 `knowledge/rules/*.md`，以 MCP resource `wren://instructions` 提供（`mcp_server.py:538-544`）。

### 1.6 汇总（上游）

| 系统 | 存什么 | 谁写 | 批准 | 存储 | 注入 | 作用域 |
|---|---|---|---|---|---|---|
| SP 知识库 | context / decisions / rules / troubleshooting | agent 调 `propose_knowledge`，人在界面 | 只在 cloud 模式下 pending，管理员批准；本地直接生效 | Postgres，FTS + BM25，不用 embedding | MCP 工具 + skill 第 0 步；context 类每次全文 | org / project / connection（connection 只收 context、troubleshooting） |
| SPP 2.0 | context 文件夹（AGENT.md、metrics yml、skills、evals） | agent 调 `make_recommendations` | 管理员整条接受，经 PR 生效 | git 仓库 | 读文件（skill `context`） | 仓库 / 项目 |
| nao 记忆 | 用户指令和画像 | 后台 LLM 抽取 | 无，事后可编辑 | 应用数据库 | 系统提示词 | 用户（项目只管开关） |
| nao recommendations（BETA） | rules、语义、文档、skill 的修改建议 | 定时审计 agent | 人 apply 或 dismiss，关联仓库走 PR | 应用数据库 + 项目文件 | 改文件后被读到 | 项目 |
| ktx | wiki 与语义层 | `memory_ingest` + memory agent | 无，自动 squash-merge | git worktree | MCP 工具 | 连接或全局 |
| dash / agno | learnings（错误、坑、纠正） | agent 调 `save_learning` | 无（agno PROPOSE 是在对话里问 yes/no） | 向量库 | 工具检索 | namespace |
| Wren | NL→SQL 对、schema 索引；规则文件 | agent 调 `store_query` | 无 | markdown + LanceDB | MCP 工具和 resource | 项目 |

**推断**

- 上游里只有 SP 有"待批准状态 + 管理员批准"的存储层实现。SPP 2.0 和 nao recommendations 都改成了"建议 → 人接受 → 改文件或开 PR"，事实来源从数据库挪到了 git 文件。所以"照 SP 的知识库"现在对应两种上游形态。
- SP 的"按连接"在类别上收得很窄：指标口径属于 rules，放不进 connection 作用域。我们 CONTEXT 词条的例子（join 键处理、指标口径）在 SP 里分别落在 troubleshooting 和 rules，后者只能放在 org 或 project。

**未确认**

- `make_recommendations` 的服务端实现在哪里、是否开源。
- SP benchmark 题与题之间是否清空知识库：没找到相关代码，也没找到 `kb_generator` 和正式跑分的关系。

---

## 2. 第三方组件候选

查证日期都是 2026-12-06。

### 2.1 Claude Agent SDK / Claude Code 自带的 auto memory

**已核实事实（子 agent 查证；本仓库那几条我自己核对过）**

- claude-agent-sdk 在 PyPI 的 license 字段是 MIT，最新版 0.2.190（2026-12-04）。本机装的是 0.2.187，内置 CLI 2.1.330。CLI 本体（随 SDK wheel 一起打包）的许可证：取 `anthropics/claude-code` 的 `LICENSE.md` 时内容为空，未确认。
- auto memory 默认存在 `~/.claude/projects/<project>/memory/`，`MEMORY.md` 做索引；会话启动时注入前 200 行或 25 KB；由 agent 用普通的 Write / Edit 写入，没有专用工具（https://code.claude.com/docs/en/memory.md 约 480–565 行）。
- **不受 `setting_sources` 控制**。关闭方法有三种：`CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`、设置项 `autoMemoryEnabled: false`、`--bare`。改目录可以用 `autoMemoryDirectory`，或 `CLAUDE_CONFIG_DIR` 加 `CLAUDE_CODE_PROJECT_DIR_NAME`（https://code.claude.com/docs/en/agent-sdk/claude-code-features.md 约 92、98 行；memory.md 约 495–522 行）。
- 子 agent 有 `AgentDefinition.memory`（user / project / local），属于 auto memory（`claude_agent_sdk/types.py:119`；https://code.claude.com/docs/en/sub-agents.md 约 670–699 行）。
- 没有 pending 或批准的概念。能做的只是用 PreToolUse hook 在写入前拦截。
- 不需要额外服务。目录按"项目"划分，不按连接；清空就是删目录。
- **本仓库现状**：
  - `sdk_env` 没有设 `CLAUDE_CODE_DISABLE_AUTO_MEMORY`（`src/data_agent/agent.py:1696-1726`）。
  - `setting_sources=["user"]`（`:2765`）。
  - 只有对话轮次设 `CLAUDE_CONFIG_DIR`（`:2721`）；单次运行和评测不设。
  - `workspace_guard` 只允许在工作区内 Write / Edit（`workspace_guard.py:1-19`）。
  - 本机 `~/.claude/projects/` 下有 58 个运行工作区对应的项目目录，**没有一个**有 `memory/` 子目录（2026-12-06 只看了目录名）。

### 2.2 Anthropic API memory tool（`memory_20250818`）

**已核实事实（子 agent 查证）**

- 这是客户端实现的工具：模型发出 view / create / str_replace / insert / delete / rename 命令，应用自己执行，并把 `/memories` 映射到自己的存储（https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool.md 约 55–60、137–138 行）。
- Python 辅助类 `BetaAbstractMemoryTool`（anthropic-sdk-python@002aeffc `src/anthropic/lib/tools/_beta_builtin_memory_tool.py:57`），另有本地文件实现 `BetaLocalFilesystemMemoryTool`。anthropic 包是 Apache-2.0，当前版本 2.17.0。
- 文档列出的支持模型都是 claude-*。
- DeepSeek 的 Anthropic 兼容文档只列了它自己的 server tool；客户端工具要省略 `type`（https://api-docs.deepseek.com/guides/anthropic_api ，Tool Fields 一节）。带 `type: memory_20250818` 时 DeepSeek 怎么处理，**未确认**。
- claude-agent-sdk 里没有引用这个工具。它属于 Messages API 的 tool runner 路径，在 Agent SDK 里只能按同样的命令集自己实现成 MCP 工具。
- 协议里没有批准的概念，所有写命令都经过应用自己的 handler。

### 2.3 mem0（mem0ai/mem0@cae3d8c）

**已核实事实（子 agent 查证，第 3 条我核对过）**

- Apache-2.0。最近提交 2026-11-27，PyPI `mem0ai` 2.2.1（2026-09-25）。
- 作为库使用要 vector store + embedder + LLM，另加本地 SQLite 历史库：
  - 默认 vector store 是 qdrant，可以用本地 path 内嵌（`mem0/vector_stores/configs.py:9`）；
  - 默认 embedder 是 openai，可选 fastembed、huggingface、ollama（`mem0/embeddings/configs.py:9`）；
  - 默认开 posthog 遥测，可以关（`mem0/memory/telemetry.py:14`）。
- `add` 默认 `infer=True`，会调 LLM 抽取。`infer=False` 时直接存原文，不调 LLM，但仍要调 embedder，并且跳过 system 消息（`mem0/memory/main.py:881-906`）。有 DeepSeek 的 LLM 适配器（`mem0/llms/deepseek.py`），未实测。
- 没有内置的审核或 pending 状态（grep `pending|approv|review` 无命中）。
- 隔离靠 `user_id` / `agent_id` / `run_id` 加 metadata 过滤，是同一个 collection 里的 payload 过滤，不是物理隔离。
- 清空用 `delete_all(...)`、`reset()`（`main.py:1904-1930,2146`）。
- 接法：库内嵌（`Memory` / `AsyncMemory`）；仓库里另有自托管 FastAPI 服务。OpenMemory MCP 已不在仓库里（`docs/docs.json:1524` 重定向到博客）。

### 2.4 Letta（letta-ai/letta@8816d3a）

**已核实事实（README 我核对过）**

- Apache-2.0。主仓库 README 写明当前源码在 `letta-ai/letta-code`（TypeScript / Node），装法是 `npm install -g @letta-ai/letta-code`。
- Python V1 server 在 archive 分支，最后提交 2026-08-13（0.16.8）。PyPI 上的 `letta` 现在是 Letta Code 的封装（子 agent 查证）。
- 需要独立 server，自带 agent 循环。是否有"记忆写入待审"：子 agent 只看到工具调用审批的 schema，没有细读，未确认。

### 2.5 Zep / Graphiti

**已核实事实（Zep README、Graphiti README 我核对过）**

- Zep：`getzep/zep` 的 README 写明 "This repository is **not** Zep's product or service"，只有示例。旧的开源服务端在 `archive-v0.27.2` 分支，最后提交 2024-09-11（子 agent 查证）。产品是 Zep Cloud 托管服务。
- Graphiti：
  - Apache-2.0，最近提交 2026-12-01，PyPI `graphiti-core` 0.32.1（子 agent 查证）。
  - 图库可以用 Neo4j、FalkorDB、Neptune，或内嵌的 Relate（"runs inside your Python process… no separate server"，README:223-232）、falkordblite（README:206-209）。
  - `add_episode` 要 LLM 抽取，还要 embedder 和 reranker，默认 OpenAI。
  - 隔离用 `group_id`，清空用 `delete_by_group_id` / `clear_data`。
  - 没有 pending 状态。
  - 接法：库，另有 FastAPI server 和 MCP server（子 agent 查证）。

### 2.6 LangMem（langchain-ai/langmem@4beb9c3）

**已核实事实（子 agent 查证）**

- MIT。最近提交 2026-11-16，多是依赖更新。PyPI 0.0.30（2025-10-27），GitHub 没有 release。
- 依赖 langgraph、langchain；存储用 LangGraph `BaseStore`。
- 给 agent 用的工具（manage / search）本身不调 LLM；`MemoryManager` 抽取要调 LLM。
- 隔离用 namespace。没有 pending 状态。

### 2.7 其他

**已核实事实（子 agent 查证）**

- cognee：Apache-2.0，2026-12-04，1.6.12；默认后端 sqlite + lancedb + 内嵌图库，cognify 要 LLM。审核、隔离没细查。
- memobase：Apache-2.0，但最近提交 2026-01-11，不满足"仍在维护"。
- basic-memory：AGPL-3.0，许可证不符。
- agno learn（见 1.4）：Apache-2.0，2026-12-06。`PROPOSE` 是在对话里确认，不是待批准队列；learned_knowledge 存在 agno `Knowledge` 里，也就是向量库加 embedder。

### 2.8 推断

- 收进来的候选**都没有**原生的"待批准状态 → 人在界面批准 → 生效"。最接近的是：
  - agno `PROPOSE`：批准在对话里；
  - mem0 `infer=False` 加 metadata 状态（只是推断，未实测）；
  - memory tool 或 hook 在写入前拦截。
- 所以"不自研"和"提议 → 批准"之间存在张力：任何候选都要我们自己写待批准状态、批准接口和界面。
- 带检索能力的候选（mem0、Graphiti、agno、Wren Memory、cognee）都要求 embedder；mem0 `infer=True`、Graphiti、cognee 还要 LLM 调用。SP 的知识库本身号称不用 embedding（见 1.1 的不一致）。
- 本仓库里 auto memory 目前很可能没有写进任何东西：Write 被 `workspace_guard` 限在工作区内，本机运行目录也没有 `memory/`。服务器和 Harbor 容器里是否同样如此，未确认。

### 2.9 未确认

- DeepSeek 端点对 `memory_20250818` 的处理。
- mem0 的 DeepSeek 适配器、qdrant `:memory:` 用法。
- `autoMemoryDirectory` 和 `CLAUDE_CONFIG_DIR` 在 SDK 子进程里的实测效果。
- auto memory 在 `ANTHROPIC_BASE_URL` 指向第三方时默认是否开启。
- 58 个目录的检查只覆盖 `~/.claude` 下的单次运行；对话轮次用自己的 `CLAUDE_CONFIG_DIR`，那些目录没看。
- CHANGELOG 提到的独立 "auto-memory extraction" 过程是否另外调模型。
- Letta archive 的隔离和清空细节；LangGraph 许可证；Zep Cloud SDK 许可证。

---

## 3. 本仓库现状：可接的位置（data-agent@3eee357，只列事实）

- **设置存储**：`src/data_agent/settings/store.py`。
  - 一个 sqlite 文件；作用域 id 是 `org` / `workspace:…` / `channel:…` / `user:…`（`:1-22`），**里面没有"连接"这一层**。
  - schema 靠 `MIGRATIONS` 加 `PRAGMA user_version`，当前到 4（`:63-97`）。
  - 每次写入都记一条 `Change`（谁、何时、前后值；`:74-76,115`），读写接口在 `:298-377`，变更流在 `:583-616`。
- **权限**：`settings/access.py:1-21` 定义各层谁能改，`Identity.org_admin` 在 `:55-60`，`[server].org_admins` 在 `:93`。
- **数据源（连接）的身份**：`[sources.<name>]`，字段有 `kind`、`path`、`env`、`dbt_project`、`description`、`docs`、`docs_in_prompt`… （`config.py:226-240,315`）。ADR-0012 第 1 条把数据源连接归入部署层，只认文件。
- **设置 API 与页面**：
  - API：`web/app.py:588-640`（`GET/PUT /api/settings`、`/history`、`/use-file`，写入前有 `access.can_edit` 检查）。
  - 页面：`web/src/settings-page/SettingsPage.tsx:157-201`，分 Settings、Data sources、Deployment 三块；历史视图在 `:371-401`。
- **系统提示词**：
  - `agent.py:2333-2360` `system_prompt`；
  - `:2296-2330` `context_prompt`：数据源一节逐个列 `name: description` 和 Docs，再加 `## Instructions`；
  - `:2260-2268` `prompt_docs`：按数据源读 docs 全文（ticket 169）；
  - `:2287-2293` `instruction_texts`。
- **Skill 加载**：`agent.py:1826` `load_skills`、`:1849-1874` `injected_skills`、`:1905` `skill_tool`；产品经 SDK 的 Skill 工具和本地插件加载（`:2770-2771`；ADR-0011）。
- **MCP 工具注册**：`mcp_server.py:266` `build_server`。
  - 按条件注册的先例：`CHAT_ENV` 只在对话里注册澄清工具（`:390-391`）；`config.context` 为真时才注册上下文工具（`:392-401`）。
  - 上下文工具的契约和实现在 `context_tools.py:1-17,523-598`（discover → hydrate、dictionary_search）。
- **消融层**：`run_config.py:56-60,88-89,119-131`，`layers` 现在是 skill / verifiers / context。
- **hooks**：`ClaudeAgentOptions(hooks=all_hooks, …)`（`agent.py:2754`）；`workspace_guard` 是 PreToolUse hook（`workspace_guard.py:461-470`）。
- **SDK 环境变量**：`agent.py:1696-1726`（没有 auto memory 相关项）；对话轮次的 `CLAUDE_CONFIG_DIR` 在 `:2721`。
- **事件流**：`events.py:85-97` `EventLog.emit(type, **fields)`，类型不受限，带连续 `seq`，写入前会掩码。
  - 网页按类型渲染在 `web/src/run-view/model.ts:379-492`。
  - 事件 SSE 在 `web/app.py:821-841`。
- **云部署的持久化**：`deploy/docker-compose.yml:54-63` 把 `${DATA_AGENT_DIR:-/srv/data-agent}` 原路径挂进容器，里面有 `config.toml`、`runs/`、`docs/`、`data/`（`deploy/config.example.toml:16,29-31`）；`XDG_CACHE_HOME` 也在这个目录下（compose `:49`）。镜像的 `HOME=/home/data-agent`（`Dockerfile:60-63`）不在卷上。设置 sqlite 的路径是 `[server].db_path`（`settings/store.py:1`），部署示例里放在哪儿没核对。各候选默认把状态写在哪：auto memory 写 `~/.claude/projects/…` 或 `CLAUDE_CONFIG_DIR` 下；mem0 写 `/tmp/qdrant` 和 `~/.mem0/history.db`；Wren 写项目内的 `.wren/memory`。这几个默认路径都在 HOME 或 /tmp，不在 `DATA_AGENT_DIR` 卷上（推断：容器重建会丢，除非改路径）。
- **评测入口**：`evals/harbor_agent.py`（Harbor）、`evals/dab.py`、`evals/ablate.py`、`evals/livesqlbench.py`。每题的状态在哪里建、Memory 应在哪一步清空，**未追踪**。
- **本仓库已有的"提议 → 人批"先例**：`.scratch/skill-improve/spec.md:1-19`。`evals improve` 起草 Skill 修改，初筛通过的开 draft PR，由人决定是否合并。

---

## 4. 候选对比

| 候选 | 许可 | 最近提交 / 版本 | 额外服务 | 原生"提议→批准→生效" | 按连接隔离 | 每题清空 | 接法 | 出处 |
|---|---|---|---|---|---|---|---|---|
| CLI auto memory | SDK MIT；CLI 未确认 | SDK 0.2.190（2026-12-04） | 无（markdown 文件） | 无；可用 hook 拦截 | 按目录，可指定目录（未实测） | 删目录 / 关闭变量 | 内置于 CLI 子进程 | 2.1 |
| memory tool `memory_20250818` | anthropic Apache-2.0 | 2.17.0；仓库 2026-12-03 | 无（存储自选） | 无；写命令经自己的 handler | handler 自己映射 | handler 自己删 | 只能自实现成 MCP 工具；DeepSeek 未确认 | 2.2 |
| mem0 | Apache-2.0 | 2026-11-27 / 2.2.1 | vector store + embedder（`infer=True` 还要 LLM） | 无 | user/agent/run id + metadata 过滤 | `delete_all` / `reset` | 库内嵌或 FastAPI 服务 | 2.3 |
| Graphiti | Apache-2.0 | 2026-12-01 / 0.32.1 | 图库（可内嵌）+ LLM + embedder | 无 | `group_id` | `delete_by_group_id` | 库 / server / MCP | 2.5 |
| agno learn | Apache-2.0 | 2026-12-06 | 向量库 + embedder | PROPOSE：对话里确认，无队列 | namespace | 未查 | 需要 agno Agent 框架 | 1.4 |
| LangMem | MIT | 2026-11-16 / 0.0.30（2025-10） | LangGraph store | 无 | namespace | 内存 store | 库，依赖 LangGraph | 2.6 |
| cognee | Apache-2.0 | 2026-12-04 / 1.6.12 | 内嵌后端 + LLM | 未确认 | dataset | 未细查 | 库 / API / MCP | 2.7 |
| Wren Memory（上游组件） | core Apache-2.0 | 2026-12-07 | LanceDB + 本地 embedding | 无 | 按项目目录 | 删目录 | Wren MCP / 库 | 1.5 |

---

已排除（不满足"许可允许且仍在维护"）：
- Zep：开源服务端 2024-09 停，只剩云服务。
- Letta：Python server 已归档，活跃的是 TypeScript 的 letta-code，必须独立运行。
- memobase：近一年没有提交。
- basic-memory：AGPL-3.0。

## 5. 需要人在对齐时定的问题

1. （新事实：SPP 2.0 已换形态，见 1.1）照 SignalPilot 的哪种形态：SP@f5eee22 的数据库知识库（pending → approve），还是 SPP 2.0 的 context 文件夹加 `make_recommendations`、接受后走 PR？
2. （新事实：SP 本地模式不要批准，见 1.1）本地模式下 agent 的提议是否也要等批准？（SP 只在 cloud 模式下要批准，本地直接生效。）
3. （新事实：SP 的 connection 层只收两类，`get_knowledge` 也不取它）作用域只按连接，还是也要 SP 那样的组织层或项目层？
4. 连接层允许存哪些类别？指标口径能不能放在连接层？（SP 的 connection 作用域不收 rules。）
5. 存什么：SP 四类、nao 的指令和画像、dash 的错误和纠正、Wren 的 NL→SQL 对，取哪些？
6. 怎么给到 agent：系统提示词里常驻（像 SP 的 context 类）、MCP 检索工具、Skill 里的步骤，还是几种组合？常驻部分的大小上限是多少？
7. 检索要不要 embedding？（mem0、Graphiti、agno、Wren 都要 embedder；SP 文档说不用。）
8. "不自研"的边界：候选都没有原生的待批准流程，待批准状态、批准接口和界面算不算可以自己写的部分？
9. 存在哪里：设置存储同一个 sqlite（新表）、单独文件，还是组件自带的存储？云部署时怎么持久化？
10. 谁能批准：org admin、workspace admin，还是由连接决定？（`settings/access.py` 现在没有连接这一层。）
11. （已定"在界面里批准"；新事实：IM 入口已上线，ADR-0012 的设置也能在 IM 里改）在哪里批准：只在网页设置页，还是 Slack 里也能批？
12. 要不要编辑、版本历史、归档、去重或覆盖（SP 有 `overwrite` 和墓碑）？
13. 要不要 SP 的"Evaluate change"，也就是批准前带着这条记忆跑评测？
14. 评测时 Memory 是完全不加载，还是工具在、库是空的？要不要作为一个消融层加进 `layers`？
15. 评测时 agent 发出的提议怎么处理：丢弃，还是只写进事件流供分析？
16. 现有 CLI auto memory 要不要显式关掉（`CLAUDE_CODE_DISABLE_AUTO_MEMORY`），这件事算不算 Memory 这一项的范围？
17. 提议和批准是否进事件流（新事件类型），网页回放要不要显示？
