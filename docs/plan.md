# 大致规划

写于 2026-10-11。这是当前的工作方向，不是规则：每一条都可以随讨论或实测结果修改，改了就直接更新本文件。已讨论过的部分标"已讨论"，其余是待讨论的默认想法。

## 1. 产品与业务（已讨论，2026-10-11）

依据：HANDOFF §3，上游取证 `docs/research/2026-10-11-upstream-product-shape.md`。

- **定位**：开源、可自托管的通用 data agent，对标 SignalPilot，项目主体是 agent 的行为。
- **用户与场景**：分析师或数据工程师给出业务问题或数据任务，agent 探索数据源、必要时澄清、执行、自检、交付。
- **任务类型**：目前两类——dbt 分析工程、跨库查数。原来的"SQL 与 CRUD 管理操作"先不做：上游五个项目都默认只读、写操作都被隔离，和我们的只读网关 + dbt 写入一致。
- **形态**：agent 本体是命令行工具（ADR-0001），外面加网页界面（见第 2 节）。Slack、对外 MCP 暂不做。
- **数据源**：Postgres、DuckDB、dbt 项目；MongoDB 只在 DAB 评测里用（ADR-0005）。"文档"暂时指项目里已有的文件（dbt yml、README、榜单自带的库说明），用文件工具读；Notion/Confluence 之类的连接器以后再说。上游多数也是把这些先同步成文件再让 agent 搜。
- **一期大致算完成**：沿用 HANDOFF §3 的验收线——DAB 与 data-eng-bench 超过基线，消融能拆出各层贡献，能接任意 Postgres + dbt 跑。具体怎么测放到第 4 节。
  - 结果（2026-11-23 核对）：DAB 过（+4.09，区间不含 0）；data-eng-bench 未达成（留出集 no-verifiers − baseline +5.6，区间 −3.3 到 +15.6）；消融未达成（5 个差值都不显著）；Postgres + dbt 过（jaffle-shop 7/7，71a5bcc）。未达成的两条照实报告，不再开优化轮（§10 一期收尾）。

## 2. 求职呈现（已讨论，2026-10-11）

- **做一个网页界面**，模仿上游，不追求轻量，合适就行。大致两块，照 SignalPilot 的"对话 + 评测"划分：
  - 运行页：提问后实时看到 agent 的过程（工具调用、SQL、验证结果、澄清提问），最后给答案、表格或图。
  - 评测页：基线与各层消融的分数、成本；点进单题可回放轨迹和失败归因。
- **暂定模仿 SignalPilot**（`signalpilot/web/app/chats/`、`app/evals/`，聊天组件用 `@assistant-ui/react`）：它是总对标，同时有对话和评测两块，它的对话 agent 也跑在 Claude Agent SDK 上（`notebook-server/signalpilot/_server/ai/standalone_chat_tools.py`）。澄清交互和图表可以参考 nao（`apps/frontend/src/components/chat-messages/`）。整体不 fork：两者都绑着各自的后端。真正动手做界面时再核一次、定下来。
- **时机**：agent 和评测跑通后再做界面。但 agent 一开始就把运行过程输出成结构化事件，让界面、评测回放、trace 共用（带到第 3 节）。
- **界面以外**：README（一句话说清楚 + 运行页动图）、榜单提交链接、消融与失败归因报告；博客可选。trace 以自己的事件文件为准，在界面里回放；另接 Langfuse 作为可选的 trace 看板（见第 5 节）。

### 网页界面的基础决定（2026-11-15，grilling Q1–Q29，人逐条确认）

依据：`docs/research/2026-11-01-upstream-web-ui.md`、同日对 SignalPilot@f5eee22 组件依赖的核查。和上面 2026-10-11 的内容不一致的地方，以这里为准。

- **读者与目的**
  - 一期做网页界面。主要读者是从 README 点进来、不安装的面试官或同行；自己部署的人保证基本能用。
  - 看完要带走三件事，按优先级：agent 怎么干活（Skill、按引用取上下文、SQL 和结果、答案）；验证者 FAIL → 修 → 再验 → PASS 的闭环（展示时要有一条 full 配置的运行）；评测体系（分数带区间、花费、不显著照实显示，开发集可逐题下钻）。
  - 只读网关、守卫、预算不单独做页面，在过程里出现时显示。
- **范围**
  - 三个页面：运行页（提交和回放是同一页）、历史列表、评测页。
  - 实时显示和回放用同一个渲染器：按序号读事件；回放可按原始时间播放，带倍速。
  - 基本使用包含：一条命令本地启动；界面上填任务、选类型、数据源和配置后提交；实时看过程，拿到答案和结果表；历史列表；取消运行、看花费。
  - 不做：登录、多用户、权限（只监听本机地址）；界面上增删改连接（连接从启动时的配置读，密钥不经过浏览器）；产品内澄清、Memory、多轮追问；答案里的图表；公网部署加固。澄清在界面第一版做完后单独讨论。（Memory 见 ADR-0013）
    - 2026-11-27 改：一期做 Docker 部署（给 IM bot 和网页用，`[server].mode = "cloud"`），仍不做登录、多用户、管理界面加数据库（ADR-0011、`.scratch/cloud-deploy/spec.md`）。
    - 2026-11-27 再改：做设置界面 + 数据库 + 平台身份（Sign in with Slack、按 Slack 角色和频道成员的权限），不再分一期二期（ADR-0012、`.scratch/settings/spec.md`）。
    - 2026-11-17 改：澄清、多轮追问、运行中插话移到 §10 第 24 项对话界面（`.scratch/chat-ui/spec.md`）；Memory、答案里的图表仍不做。（Memory 见 ADR-0013）
  - 评测页覆盖 data-eng-bench 开发集（逐题下钻）、留出集消融（只有汇总，ADR-0004）、DAB（按数据集汇总和两个配置对比，逐题轨迹链接到 release，不进站点）。
- **在线版**
  - 纯静态站点，只含回放和评测页，没有后端，访客不能真跑；提交框显示为不可用并说明本地怎么启动。
  - 内容：精选运行 3–5 条（README 快速上手那条查数运行、一条带验证闭环的 full dbt 运行、一条失败运行配失败归因，可加一条网关拦写操作的）；开发集统一评估的 270 个 trial；留出集和全量只放汇总。失败归因只显示已有的，不为界面补做。
  - 第一屏就是一条可播放的真实运行，带两个榜单分数的摘要和评测页入口；不做宣传式落地页。
- **UI/UX 硬约束**（布局和视觉由样板定）
  - 运行页必须显示：任务原文、类型、配置、模型、状态、用时、轮数、花费；每一步的工具名、输入、结果，SQL 高亮，查询结果表格，被拒绝的调用有明显标记，思考默认收起；验证者每次派出是可展开的子过程，逐项结论和完整报告；最终答案和结果表不用滚到底。
  - 长运行（实际有 142 次工具调用、61 条 SQL）要能在一两屏内看出经过，并能直接跳到验证、报错、SQL。
  - 只做英文。深色、浅色都支持，默认跟随系统。桌面为主，按 1280 宽以上设计；手机上只保证首屏和评测汇总能读。
  - 像工具不像聊天软件：信息密度偏高，SQL 和数据用等宽字体，状态用颜色加文字。不照搬 SignalPilot 的外观。
- **样板**
  - 三个独立的 Opus 子 agent 各做一版运行页回放和第一屏，方向分别是：A 分阶段时间线、B 三栏追踪查看器、C 摘要优先。用定下来的技术栈，读同一组过了 scrub 的真实事件文件。
  - 样板代码用完即弃，不进 main，不走工单流程。人选定（可以混选）后照常 `/to-spec`、拆工单。
  - **选定 B（2026-11-15，人看过三个样板后定）**：运行页用三栏布局。左栏是大纲和缩略时间轴，可直接跳到验证、报错、SQL；中栏是选中步骤或验证派出的详情，验证报告解析成逐项表格；右栏是答案、结果表、验证结论和花费。B 的三个已知缺点留到 spec 定：首屏不自动播放；没选中步骤时中栏和左栏重复显示阶段列表；第一次验证之前的步骤只归成一个阶段。
  - **Q30–Q37（2026-11-15，人确认）**，全文在 `.scratch/web-ui/spec.md`：
    - 在线版第一屏自动回放短的查数运行；其他运行从链接打开时默认显示全部。
    - 没选中步骤时中栏显示关键时刻（验证结论、拒绝、报错、最终答案）。
    - 第一次验证之前的步骤细分成了解环境、探索数据、写并运行 dbt、自查；由前端推出，不加事件。
    - 事件补 4 样：检查的名字、最终答案和它依据的查询、拒绝的种类、验证派出关联到工具调用。其余不补；旧事件文件按样板的做法显示。
    - 测试接缝三处：前端的运行视图模型（vitest，真实事件文件）、后端接口（FastAPI 测试客户端，假子进程）、导出命令（命令行）。
    - 在线版放 `data-agent` 仓库自己的 GitHub Pages（`https://kevinwangsheng.github.io/data-agent/`，和博客 `my-blog` 不冲突）；da-server 不对外提供网页。
    - 精选运行就是 3 条，不加"网关拦写操作"那条。
    - 评测页三块：两个榜单的总分、消融条形图、开发集 270 个 trial 的表格。
  - **Q38–Q41（2026-11-15，人确认）**：
    - `data-agent web` 读一个数据源配置文件（名字、种类、可选的 dbt 项目目录）；连接串不进文件、不进浏览器。
    - 每次运行有自己的工作目录；dbt 运行先复制 dbt 项目目录（DuckDB 连库文件一起复制），原目录不动。
    - 同时只跑一条，再提交会被拒绝。
    - 在线版的数据打成压缩包放 release，Pages 构建时下载；不进 git。
  - 样板暴露的事件数据缺口（补哪些见上一条）：
    - 没有事件记录加载了哪个 Skill。
    - `verifier_end.checks` 只有检查编号，没有名字。
    - 没有标记哪段文本是最终答案，也没有标记答案依据的是哪条查询。
    - 运行的成败只能从评分器结果得到（`result.subtype` 在失败的运行里也是 success）；失败的 `dbt run` 不算 `is_error`。
    - 被守卫拒绝的调用没有 `tool_timing` 事件；拒绝的种类只能从文字分辨。
    - `verifier_dispatch` 没有关联到对应的 Agent 工具调用；验证者自己的思考和文本没有记录；`sql` 事件没有 `parent`。

## 3. agent 设计（已讨论，2026-10-11）

依据：`docs/research/2026-10-11-upstream-agent-design.md`；之前已定的 ADR-0002（验证工具）、ADR-0003（上下文工具契约）、ADR-0005（FM1–FM4）和 CONTEXT 词条不变。大体照 SignalPilot 做：

- **主循环**：一个主 agent，一次 `query()`，先加载工作流 skill——dbt 任务用 dbt-workflow（8 步），查数任务用 sql-workflow + 方言 skill。最大轮数暂按 SP：dbt 200、查数 50（大库 75）。验证者用 SDK 的 `agents=` 定义（内容照抄 SP 的 md），这样每次运行按配置开关各层，方便消融。
- **先抄的 skills**：dbt-workflow、dbt-write、dbt-debugging、sql-workflow、duckdb-sql、sqlite-sql、verifier、value-verifier，外加自补的 postgres-sql。其余（snapshots、versioning、testing、domain-*、write-report）等失败归因说明需要时再加。
- **验证**：照 dbt-workflow 第 8 步——结构、数值两个只读验证者并行，逐项给"通过 / 失败 / 需更多信息 / 不适用"；主 agent 先复现失败再做最小修改，改过的模型重审；全部通过或不适用为止，受最大轮数约束。只用于 dbt 任务；查数任务用 sql-workflow 自带的验证步骤。
- **澄清**：产品里用 nao 的工具形式（一个问题 + 2–5 个可点选项，问完本轮结束等回答），规则照 SP"先探索、只在歧义会改变答案时问；不问就在答案里写明假设"。跑榜时移除该工具。
- **Memory**：照 SP 的知识库——agent 用 `remember` 工具提议、组织管理员在设置页批准后才生效，按连接存、整个部署共用。注入用 Claude Code CLI 自带的 auto memory（服务端每次运行生成快照），不接第三方组件。评测一律强制关，避免题与题、次与次之间串信息（见 ADR-0013）。
- **事件流**：照 SP 聊天，每次运行一份只追加、带序号的事件日志；事件类型取与 agent 过程有关的一部分（状态、文本增量、工具开始/完成、SQL、澄清请求、错误、结果含花费与 token），验证者的开始结束用 hooks 记。界面按序号续读，评测回放和 Harbor 轨迹都从这份日志转出。
- **失败 → 改 Skill**：照 SP 赛后自诊断，只看开发集失败题；agent 写报告（FM1–FM4 分类、引用出问题的 skill 原文、给具体修改），建议必须通用、不针对单题；人审后再提交。不做全自动改写。

## 4. 评测设计（已讨论，2026-10-12）

依据：`docs/research/2026-10-12-upstream-eval-design.md`；ADR-0004（开发集/留出集、6 个消融配置、主指标）、ADR-0005（DAB 接入）、CONTEXT 的 Baseline 定义不变。

- **算分**：照 data-eng-bench 榜单代码（`leaderboard/src/leaderboard/core/metrics.py`）——准确率 ± 按题标准误，外加 pass@k；出错的运行记 0。DAB 用它自带的统计脚本。本地数字和榜上同一算法。
- **超过基线**：留出集上按题配对做 bootstrap，差值 95% 区间不含 0 才算超过；每一层的消融贡献也这样报，未显著或负贡献照实写。上游没人做显著性检验，这是按学术惯例补的。
- **防看答案**：data-eng-bench 由 Harbor 在 agent 跑完后才拷入测试；我们照官方配置关掉网页搜索与抓取（题和答案在 GitHub 公开）。
- **成本**：每次运行记未缓存输入、缓存输入、输出 token 和美元花费（取自 SDK `ResultMessage`），经 Harbor `populate_context_post_run` 回填；报告给逐题明细和总量。
- **接任意 Postgres + dbt**：dbt 官方 `jaffle-shop` + 本地 Postgres，约 5 个用例，格式照 SP `e2e-eval/eval-set/eval.json`（查数核数值带容差；改 dbt 核模型重建、行数、粒度、列），再加 1–2 个越权反例确认只读网关能拦住。
- **DAB 基线**：和最终配置一样每题 5 次；预算不够怎么削减放到第 7 节。DAB 自带 ReAct 的榜上分数只作榜单对照。
- LiveSQLBench（二期）不做 CRUD，只跑 180 道 SELECT 题。

## 5. 技术栈（已讨论，2026-10-12）

依据：上游各仓库的 `pyproject.toml` / `package.json` / Dockerfile 与 PyPI、npm 当前版本（2026-10-12）。模型与配置方式见 ADR-0001 Update，不变。

- **agent 本体**：Python 3.12（SP 网关、Harbor 要求 ≥3.12；data-eng-bench 镜像是 `python:3.12-slim`）；uv 管依赖，锁文件进 git；`claude-agent-sdk` 锁精确版本（SP 锁 `==0.2.157`，当前 0.2.165）；官方 `mcp` Python SDK 2.x，stdio 方式运行（SP 用 `mcp>=2.2,<3`）；只读网关照搬 SP `engine/`（sqlglot）；数据库驱动 `duckdb`、`psycopg` 3。
- **检查与测试**：ruff、pytest + pytest-asyncio、basedpyright（SP notebook 在用）。
- **界面**（2026-11-15 改，人确认；原为照 SP 用 Next.js 16 和 `@assistant-ui/react`）：
  - 前端：Vite + React 19 + TypeScript 的单页应用，客户端路由，Tailwind 4、recharts、vitest，pnpm 管依赖。同一份构建产物既放静态托管，也由本地后端当静态文件发出，使用者本地不用装 Node。
    - 不用 Next.js：不需要服务端渲染；静态导出不支持没有 `generateStaticParams()` 的动态路由（官方文档 `nextjs.org/docs/app/guides/static-exports` 的 Unsupported Features，2026-11-15 核实），而本地新跑出来的运行 id 构建时不知道。先例：nao 的前端是 Vite 加客户端路由。
    - 不用 `@assistant-ui/react`：它面向多轮对话线程，这一版一次运行一个任务；SignalPilot 只声明了依赖，源码里没用。
  - 后端：FastAPI + uvicorn，`data-agent web` 子命令启动，只监听本机地址。接口四类：列出运行、按序号读事件并持续推送（SSE）、提交运行、取消运行。提交时启动现有的 `data-agent run` 子进程，不在后端进程里调 agent；取消就是结束它自己启动的子进程。
  - 过程时间线自己写，不复制 SignalPilot 的 `lib/chat-run-steps/`、`run-timeline/`、`tool-cards/`（69 个文件约 12,600 行，绑着它的 35 种事件、`ChatUiContext`、遥测、API 客户端、仪表盘和 artifact 系统）；折叠事件的做法参考 `fold-steps.ts`。可以复制的小件：`chat-code.tsx`、`pretty-sql.ts`、`Markdown.tsx`、`replay-controls.tsx`，以及 `turns.tsx`、`badges.tsx` 里的单个组件，登记进 `NOTICE`。配色那层 CSS 变量不带过来。
  - 事件只加一处：版本头之后写一条任务事件（任务原文、任务类型、数据源的名字，不带连接串）。已有的评测运行导出时从题目目录的说明文件补。文本继续整块写入，不改成逐字增量。
  - 在线版数据由一个导出命令生成：输入运行目录和评测报告，输出索引、每个运行一份压缩的事件文件、评测汇总；导出时强制 scrub，留出集的运行拒绝导出，两条都有单元测试。前端通过一个数据源接口读事件：在线版读静态文件，本地版读后端。数据目录不进 main。
- **数据存储**：
  - 运行事件：每次运行一个 JSONL 文件，是唯一的原始记录（上榜轨迹、失败归因、回放、成本都从它来；Harbor 容器里只能靠文件带出记录）。
  - 应用状态：这一版不用 SQLite（2026-11-15 改）。运行索引直接扫描事件目录，从每份文件的头和 `result` 事件里取；运行多到扫描变慢时再加。Memory 不进这一版。（Memory 见 ADR-0013）
  - Postgres 只当被查询的数据源（jaffle-shop、DAB），不存应用状态。
  - trace 看板：Langfuse 作为可选导出，同一份事件多写一份，开关控制、不开不影响功能。不用 LangSmith：它只有企业版能自托管，和"开源可自托管"不符。Langfuse 自托管要 6 个容器，放 Linux 服务器上，和界面一起做。SDK 能否直接导出 OpenTelemetry 未确认，做的时候再核。
- **评测**：Harbor（`uv tool install harbor`，当前 0.24.0）跑 data-eng-bench；DAB 用自写的小 runner，从本地 clone 按路径 import 它的脚手架（DAB 无许可证，不复制进仓库）；统计只用 numpy，算分复用 data-eng-bench 的 `metrics.py`。
- **dbt 版本**：data-eng-bench 镜像固定 `dbt-core>=1.8,<1.11`、`dbt-duckdb==1.10.0`、`duckdb==1.2.2`（`base-image/Dockerfile:19-21`）。Harbor 里把 agent 装进独立虚拟环境，dbt 用镜像自带的；本地开发和 jaffle-shop 也锁 dbt 1.10.x，与评测一致。
- **形态与许可**：一期是命令行 + 网页，不做 Slack；仓库 Apache-2.0，从 SP 复制的文件保留原版权头并在 `NOTICE` 注明。
- **运行环境**：Mac 做开发与单元测试，批量评测和 DAB 在 x86_64 Linux 服务器上跑（见 `docs/setup.md`）。

## 6. coding agent 开发环境与开发模式（已讨论，2026-10-14；替换 2026-10-12 版）

这一节讲给 coding agent（Claude Code 写代码、Codex 审查）干活用的环境和流程，不是给人用的工具准备。依据：`docs/research/2026-10-13-coding-agent-env.md`（上游仓库与 Claude Code / Codex 官方文档）、`~/dev/AI/report/agentic-software-delivery-research/report.md`（交付流程研究）。全部"先写下，再统一配置"，配置时逐项实测。

### 开发模式

照报告里"以工单和依赖图为控制面"的一类做（round-4 机制比较 §4），借三个案例的具体做法：Stripe Minions 的固定流水线（确定性步骤与 agent 步骤交替）、Simon Willison 的"先跑测试 → 红绿 TDD → 真实运行并留证据"、StrongDM 的外部行为验证（agent 改不到验收标准）。

- **控制面**：工单放 `.scratch/<feature>/issues/`，带"Blocked by"依赖；状态 `ready-for-agent → in-progress → in-review → done`，一个工单一个 agent，开工前先认领。工单文件只在主 checkout 里改（绝对路径），工单分支不提交 `.scratch/*/issues/`，所有会话看到同一份状态；工单 agent 只在认领时改工单，之后的 Comments、Ledger、状态由主会话从它的最终回复抄进去（2026-10-16），工单状态由主会话在 main 上提交（2026-10-16 改）。派工的是人或主会话：挑可开工的工单，`claude -p -w NN-<slug> --permission-mode auto "/implement <工单绝对路径>"`；之后到交回为止都由 agent 自己跑，包括调 Codex 审查。同时跑几个 agent 不设上限，只要工单之间不互相依赖（2026-10-15 再次确认）；第 9 节第 7 项试跑只开 1 个。
- **交接契约**：工单模板补齐报告列的 7 项（`report.md:63`）：目标、权限（可改哪些目录、能否连服务器）、上下文链接、证据要求、当前状态、停止条件、失败处理。
- **隔离**：一个工单一个 worktree。worktree 只隔离代码，每个 worktree 还要有自己的 DuckDB 文件、Postgres 库或端口、`runs/` 目录（Armin Ronacher：共享状态要另外分开）。
- **每个工单的流水线**：
  1. 确定性：建 worktree、装依赖，先跑测试拿基线。
  2. agent：在 spec 约定的测试接缝上 TDD 实现（`/implement`）。
  3. 确定性：`make check` 与 pre-commit。
  4. agent：真实运行一次（跑 CLI、单题、截图），命令与真实输出贴进工单 Comments。
  5. agent：先提交到工单分支（两道审查都只看已提交的 diff），再做两道审查。先 Codex（`da-review`，换模型找 bug，只读）；再由 Claude 开新上下文跑 `eng:code-review`（Standards、Spec 两个子 agent 并行，Spec 对照本工单验收标准；照 mattpocock `/code-review`）。第二道补的是 `codex review --base` 不能带提示词、不对照 spec 的缺口；它和写代码的同为 Claude，独立性靠 Codex 那一道补，`/retro` 发现漏审再改（2026-10-15 定）。AGENTS.md 点名 `eng:code-review`，不用内置的 `code-review`；`/implement` 原文的审查和提交顺序以本节为准。每条结果修（修完提交）或在工单写明不修的理由；修复最多 2 轮，不过就转给人。
  6. 主会话：把工单 agent 最终回复里的 Comments、Ledger、Status 抄进工单；push 分支、`gh pr create --fill`。
  7. 主会话：CI 绿后逐条核实 Codex GitHub app 在 PR 上的意见（每次 push 自动审查）。属实的写"退回：原因"、Status 改回 `ready-for-agent`，在原 worktree 里 `claude -p` 接着修，不推倒重来；每个 PR 最多退回 2 轮，之后的意见记成已知限制或写进后续工单。处理完 `gh pr merge --squash`，工单 `done`，删 worktree 和分支；PR 历史即"用 agent 开发"的公开记录（2026-10-16 改，原为人在网页上合并）。
- **强制程度**：先靠 skill（`/implement` + 新工单模板）约束步骤，只有提交前检查是硬卡；`/retro` 发现哪一步常被跳过，再把那一步改成脚本。
- **外部行为验证**：验收的测试接缝在 `/to-spec` 时由人确认；每个 feature 的第一张工单写出这些验收测试，人审后合并进 main，之后的实现工单在 Authority 里列为不可改（2026-10-15 定，免得实现 agent 自己出题自己答）；留出集只经 `da-remote` 返回汇总分数，agent 拿不到失败细节。
- **人的边界**：spec 的测试接缝、工单拆分、何时开始开发、上榜提交、超出花费上限。工单 agent 不合并、不 push；主会话按第 6、7 步 push 与合并（2026-10-16 改）。
- **反馈**：每批工单后 `/retro`；机械性规则改成检查，需要判断的写进 `CODING_STANDARDS.md`。
- **每个工单记小账**：工单末尾记尝试次数、审查轮数、花费、接受/退回、人审查用时，最后汇总成"用 agent 开发"的数据。花费只记 data agent 调用模型的花费（从事件文件读）；Claude Code、Codex 走订阅、agent 读不到，不记；人审用时由人在合并时填，可空（2026-10-15 定）。

### 不用宿主机沙箱（2026-10-15）

原来用 Claude Code 沙箱禁读密钥。实测它挡住了正常开发：装工具写不进系统目录、Codex 起不来只能靠一条精确命令例外、Docker 要排除在沙箱外而 `docker run -v ~/.ssh:...` 照样能读到密钥（官方文档："An excluded command runs with your full access"）。去掉沙箱和密钥遮罩（`da-claude`）后，安装、Codex、网络都实测可用。现在防泄密靠：密钥在仓库外、deny 规则提醒、pre-commit gitleaks 拦提交、CI。编排器和 agent 容器不做；同时开的会话多到人管不过来、或要无人值守跑时再议。

### 环境

- **说明文件**：`AGENTS.md` 是短主文件（约 100–150 行）：检查命令、目录地图、硬规矩（照 ktx 的 MUST / MUST NOT 与 git 安全）、指针；细节放 `docs/` 和子目录 `AGENTS.md`。`CLAUDE.md` 保持 `@AGENTS.md` 导入（官方做法）。
- **自检回路**：
  - 快：`make check` = ruff check + ruff format --check + basedpyright + 单元测试，不联网不调模型，约 1 分钟内，每次改完都跑；按改动面挑最小检查集，慢命令输出存文件再反复看（ktx `AGENTS.md:146-168`）。
  - 小样本：一个很小的 DuckDB 文件测只读网关和 MCP 工具，进 git。
  - 主循环不做测试替身，用真模型的集成测试（pytest 标记，默认跳过，手动跑），`make test-integration` 从 `~/.config/data-agent/env` 读密钥。变量名用 `DATA_AGENT_*`，不用 `ANTHROPIC_*`，免得把本机 Claude Code 也指到 DeepSeek。
  - 我们的 agent 启动时 `env` 只传给它自己的子进程，`setting_sources=["user"]` 不读本仓库的 `.claude/` 设置（照 SP `claude_agent_options.py:185-209`）；不影响本机正在用的 Claude Code。
  - 评测在服务器上跑（第 4、7 节）。
- **权限与防泄密**：
  - 提交进 git 的 `.claude/settings.json`：deny 读写 `.env*`、`~/.config/data-agent`、`~/.ssh`、`~/.aws` 等；deny `git reset --hard`、`git clean`、`git push --force`，以及直接执行的 `ssh` / `scp` / `rsync`。只是提醒，不是边界（2026-10-15 实测 `/usr/bin/ssh -V` 能绕过 `Bash(ssh *)`）；真正拦住公开泄露的是 gitleaks。
  - 密钥文件放仓库外 `~/.config/data-agent/env`，永远不会被提交。
  - Codex 审查用 `da-review`（`-s read-only`），由 agent 在流水线第 5 步自己调。
  - 转公开前再扫一遍历史里的密钥与 IP。
- **hooks**：
  - pre-commit（照 ktx）：行尾空格、yaml/json/toml、拦大文件、ruff、gitleaks；Claude 和 Codex 都绕不过。
  - Claude PostToolUse：改完 `.py` 自动 `ruff format` + `ruff check --fix`（只处理那个文件）。
  - 先不加 Stop hook；agent 常不跑检查就收工时再加。
- **审查模型**：Codex 用 `gpt-6-astra`（官方最强档，已核实是官方 id），高推理；本机默认 `gpt-6.1-sol` 接近 Astra、成本更低，可作复核或备选。
- **开发期 MCP**：先不配；需要查外部文档时照 ktx 用 Context7。
- **目录**：`src/data_agent/`、`skills/`、`evals/`、`tests/`，以后加 `web/`；`runs/`、`.claude/worktrees/` 不进 git；只提交汇总报告。
- **远程仓库与 CI**：私有仓库 `github.com/kevinWangSheng/data-agent`（2026-10-12），以后转公开；GitHub Actions 在 push 时跑 `make check`。
- **编码规范**：`CODING_STANDARDS.md` 只放需要判断的规则（类型注解写全、新逻辑配测试、Skill 不含针对榜单的内容、不绕过只读网关、上游复制的文件保留版权头）。

### 环境配置剩余项（2026-10-15）

上面已配好并实测的不再列。做完一项删一项。

- [ ] `da-remote`：源码放 `scripts/`，装到 `~/.local/bin/`，子命令只有开始评测、查状态、拉结果，输出把 IP 换成 `<server>`。等服务器就绪（`docs/setup.md` #3）再写、再实测。
- [x] 流水线端到端试跑一次：用工单 01 跑通认领 → 实现 → `make check` → 提交 → 两道审查 → Ledger，CI 在 push 后为绿。

## 7. 运行与评测环境（已讨论，2026-10-12）

机器与账号见 `docs/setup.md`。这里只记花费。

- **上限**：一期模型花费暂定 $300，只用 DeepSeek（默认 `deepseek-flash`）。工单 09 用 5 题实测单次成本后重算，再决定上限和模型。
- **Claude**：不跑全量。103×3 次推算约 $400，承受不起。最多用 Sonnet 5.5 跑工单 09 的 5 题对照（约 $7）；实测后如果确实便宜，再单独讨论。
- **推算**（工单 09 实测，2026-10-16）：一期约 1,700 次运行（留出集 540、全量 309、DAB 最终 270、DAB 基线 270、开发集迭代约 300）。data-eng-bench 开发集 5 题、`full` 配置、`deepseek-flash`：每次约 78 万输入 token（93% 命中缓存）+ 1.2 万输出，按价目表 $0.035–0.038/次，平均 $0.036；1,700 次约 $61。但 5 次里 4 次是被下面的 `max_budget_usd` 截停的（36–48 轮），这只是截停时的成本下限；放开后单次多少未测，旧估算 $0.15/次（合计约 $250）仍可当上限用。单价取自 ADR-0001 Update（2026-10-05）。
- **护栏**：每次运行设 SDK `max_budget_usd`（flash 先设 $1）；累计花到上限的 80% 就停下来找人。**问题**（工单 09 实测）：SDK 按 Claude 单价算这个上限，同样的 token 它记约 $1，按 DeepSeek 价目表只要约 $0.035，约 30 倍，所以 flash 跑约 40 轮就停，远没到 200 轮。上限怎么改（按 SDK 口径调大，还是按价目表自己截停）待定。已解决：按价目表自己截停（`agent.py` 的 `Spend`），SDK 的上限按两边单价比放大，只当兜底（`sdk_budget_usd`）。
- **超支时的降级顺序**：DAB 基线每题 5→3 次 → 留出集每题 3→2 次 → 去掉"全开旧版 Skill"配置 → 留出集 30→20 题。上榜要的 data-eng-bench 103×3 与 DAB 54×5 不降。
- 批量评测尽量放在 DeepSeek 闲时半价时段跑。时段已于 2026-11-01 在官方价格页（`api-docs.deepseek.com/quick_start/pricing`）核实：
  - 高峰时段：周一至周五 UTC 01:00–04:00、06:00–10:00，即北京时间 09:00–12:00、14:00–18:00。中国法定节假日除外。
  - 其余时间都是闲时，周末和法定节假日全天都是闲时。
  - 闲时价格是高峰的一半。flash 高峰价：未命中输入 $0.3、缓存命中 $0.006、输出 $1.2（每百万 token），与 `PRICES` 一致。
  - 同一页写明：经 Claude Code 调用的服务端 Search / Fetch 从 2026-11-01 起按次计费。我们跑评测时关掉了 WebSearch / WebFetch，不受影响。

运行时还要注意的（依据 data-eng-bench@a3278ad、harbor@dc933be）：

- **上榜轨迹是公开的**（`leaderboard/SUBMIT.md:45` "Trials must be publicly readable"）。上传 Harbor Hub 前，从轨迹和事件文件里清掉 API key、私有端点地址、服务器 IP 与主机名；写一个清理脚本，上传前强制跑，并在单元测试里覆盖。
- **报错按 0 分算**（`SUBMIT.md:41`），而 Harbor 默认不重试（`src/harbor/models/job/config.py:293-295`）。只对模型接口的临时错误（限流、5xx、断连）开重试；超时、拒答不重试，照 Harbor 默认的排除列表（`:303-315`）。本地消融把"基础设施报错"和"agent 失败"分开统计，前者重跑，不进分数。
- **服务器与并发**（2026-10-16 改）：每题 `task.toml` 写 2 核 / 8000 MB、agent 超时 4000 秒；官方配置并发 4（`configs/data-eng-bench-duckdb.claude-code.yaml`）。Harbor 的 Docker 环境默认把 `memory_mb` 写成 `mem_limit`（`harbor/src/harbor/environments/docker/__init__.py:56-57`），是上限不是预留，7 GB 的机器也能起容器，只有真用超了才失败。题目数据很小（全部约 103 题共 11 MB）；报错的 trial 按 0 分计（`SUBMIT.md`），所以并发要按实测定。
  - 实测（工单 09，Mac colima 4 核 / 7.7 GB，并发 2，5 题各 1 次）：单题容器峰值内存 373–772 MB（`docker stats` 每 3 秒采样）；用时：装 agent 62–135 秒、agent 90–363 秒（平均约 3.5 分钟）、验证 1–23 秒，一个 trial 约 5 分钟。这些 run 大多被 `max_budget_usd` 截停（见上），放开后 agent 用时会更长，未测。
  - 做法：不加资源。每台机器的并发 ≈ (内存 − 1 GB) ÷ 单题峰值（按 0.8 GB 算），并且不超过 核数 ÷ 2（每题 2 核上限）。服务器 6 核 / 7 GB：内存允许约 7，按核数取 3；Mac 取 2。
  - 一台不够快就加机器，大小不限：每台跑一部分题、各自是一个 Harbor job，提交时 `lb submit` 接多个 job 链接（`SUBMIT.md`）。不改 `task.toml` 的资源（上榜规则禁止）。工单 12 的留出集也按题拆。
  - 量级：全量约 103 题 × 3 次 ≈ 309 次；按实测每次约 5 分钟，服务器并发 3 约 9 小时；预算上限放开后单次变长，按比例加。
  - DAB（工单 13）另算：要起 Postgres、MongoDB 和约 5 GB 数据，用量未测，放一台机器上。
  - DeepSeek：工单 09 并发 2 跑了 9 次，没遇到限流或 5xx；更高并发下的限流额度未测，服务器上第一批并发 3 时看 Harbor 的 `ApiRateLimitError` 计数。
  - 网络：本地容器里从 astral.sh / GitHub 下载 uv 出过 2 次 TLS 握手失败，从 PyPI 取依赖超时 1 次，都发生在装 agent 时，trial 记为报错。适配器已改成在本机下载 uv 的 Linux 发行包（固定版本、核对 sha256）再上传进容器，并加大 uv 的重试与超时；装 agent 的网络错误不在重试列表里，出现时按"基础设施报错"重跑。
- **每次运行记版本**：事件文件开头写 git commit、Skill 版本、配置名（基线/全开/关某层）、模型名、SDK 版本。"新旧 Skill 对比"和复现全靠它。
- **结果怎么拿回来**：`runs/` 只留在服务器，用 `~/.ssh/config` 的主机别名 rsync 回 Mac 做失败归因；只把汇总报告提交进 git。
- **trace 看板**：Langfuse/LangSmith 的选择见第 5 节，不变。补一点：评测容器里不往 Langfuse 发（容器只靠文件带出记录），只在本地运行和网页界面里接。

## 8. 实施计划（最后做）

前面几节定了以后，用 `/to-spec`、`/to-tickets` 写 spec 与工单。spec 与 14 张工单在 `.scratch/phase1/`（2026-10-15）。2026-10-05 的旧草稿已删除（git 历史 `f0ccd77` 可查）。

- 没有截止时间，每天推进；开发主要由多个 agent 并行完成。拆工单时尽量让工单之间少依赖、能并行，每个工单在独立分支（或 worktree）上做。

## 9. 初始化推进顺序（2026-10-15）

第 6 节剩余项与第 8 节按下面顺序一项一项做，做完一项再开下一项。

每一项的规矩：

1. 先看证据（仓库文件、上游、命令输出），给出决定和依据；只有不可逆或对外的事才停下来问。
2. 改文件，只改这一项需要的。
3. 验证：贴命令和真实输出；没验证的标 `未确认`。
4. 收尾：在本节勾掉这一项、删掉第 6 节对应的剩余项，单独一个本地提交，不 push。

顺序：

- [x] 1. 审查第二道复核：做法 `acdaac7`；顺序改为先提交再审，并定下工单状态位置、验收测试工单、合并方式、Ledger 口径（2026-10-15，AGENTS.md 与 `docs/agents/` 同步）。
- [x] 2. ~~Codex 按路径禁读~~：不做，理由见第 6 节 Codex 一条（2026-10-15）。
- [x] 3. 本机工具：去掉宿主机沙箱后 agent 自己能装；Harbor 已装（`uv tool`，2026-10-15）；git-lfs、psql 到工单要用时由 agent 用 brew 装。
- [x] 4. 人：`~/.config/data-agent/env` 填 key、`chmod 600`（2026-10-15 人已填并自测；agent 按规则不读该目录，未独立核实）。
- [x] 5. 第 8 节：`/to-spec` 写一期 spec，人确认验收的测试接缝；分几次讨论。
- [x] 6. 第 8 节：`/to-tickets` 拆工单与依赖图，改掉 `docs/setup.md` 与第 7 节的旧工单编号。
- [x] 7. 用工单 01 端到端试跑流水线（依赖 4、6）：PR #1 squash 合并、CI 绿（2026-10-15）。
- [x] 8. `da-remote`（2026-11-01 补勾：之后已有 setup / start / status / pull，服务器评测已在用）：`check` 子命令已写并实测（`7b9ebcd`，2026-10-16）；服务器 6 核 / 7 GB、不能升配，仓库未 clone。**延后**：开发在 Mac 上；8 GB 是容器上限不是预留，台数与并发等工单 09 实测单题峰值内存再定（第 7 节"服务器与并发"）；工单 12 全量、13 DAB 前补 start-eval / status / pull-results。

## 10. 一期剩余推进顺序（2026-11-01）

依据：工单 30 的诊断、ADR-0008 Update 2026-11-01、spec 的 Out of Scope。

推进规则：
- 按依赖推进，前置都完成的项立即开始，可以并行。
- 大规模评测开跑前，先和人确认范围与花费。
  - 大规模指跑全部题目、超过 30 道题或花费大额，例如留出集消融、全量、DAB 正式评测。
- 小额运行默认放行，跑完汇报结果和花费。小额运行包括单题真实运行、初筛、冒烟测试。开发集 30 题的统一评估（原"合并验收"）开跑前要人确认（2026-11-04 改）；分段后，第 1 段已在 2026-11-06 批准，第 2 段开跑前要人确认。
- 评测生命周期（ADR-0008 Update 2026-11-07，eval-readiness 02–04）：
  - 每次 `ablate` 预检带轻量 readiness：阻断只拦整批都会撞上的环境问题（超时设置、Docker 内存、Docker 磁盘），告警只读每配置 1 个已付费的冒烟 trial。不加模型调用、不加 Harbor 运行、不逐题逐 trial 探测；它不是性能审计。
  - 中断和基础设施报错的 trial 续跑重跑、不计分、花费记一次；逻辑失败照常计分、不自动重跑。
  - 报告分开正确性、基础设施（只按未解决的 infra 错误判）、效率三道闸门；效率告警不能写成闸门全过。
  - 第 1、2 段只在同一运行契约（commit、Skill、benchmark、model、机器、split、`agent_kwargs`；合并后覆盖整个开发集、每题 3 次）下合并；代码或评测行为变了，第 1 段作废重跑。
- ADR-0008 的止损线：2026-11-06 起为 ¥600（原 ¥300，2026-11-03 提到 ¥420，2026-11-04 提到 ¥500；见 ADR-0008 各 Update）。
- spec、工单这类"怎么构建"的内容，先讨论再落文件。

括号里写的是依赖。

1. 第一层：没有前置，不花钱。
   - 1 修复一：验证者以题目原文为准（工单 32）。
   - 2 花费估算口径修正。现在的估算约为实际的 2 倍，开跑前检查会因此多要求余额。
   - 3 核实 DeepSeek 闲时时段。
   - 4 定 DAB 小规模试跑的范围。已定（2026-11-01）：
     - 17 个数据集各跑 query1，`no-context` 与 baseline 各 1 次，共 34 次。
     - 目的：确认装载、运行、算分都能跑通，量出单次花费、用时和内存。
     - DAB 的"最终版"就是 `no-context`，只开 Skill 层，因为 DAB 的工具服务器里没有上下文工具。
     - DAB 结果不能用来改 Skill，因为 DAB 没有开发集和留出集之分。
   - 4b DAB 算分（工单 35）：用 DAB 自带的 validate.py 算 Pass@1，再做配对比较。这一项是遗漏，2026-11-01 发现。
   - 5 讨论网页界面，写 spec 和工单。
   - 6 更新过期文档。
2. 第二层：
   - 7 修复二：没有 YML 时用题目输出列当契约（工单 33）（1）。
   - 8 修复一初筛（1、3）。
   - 9 DAB 小规模试跑（2、3、4、4b）。
   - 10 网页界面实现（5）。
3. 第三层：
   - 11 修复二初筛（7）。
   - 12 修复 DAB 试跑暴露的问题。只有试跑出了问题才有这一项（9）。2026-11-02 试跑发现 imdb 上的慢查询：
     - 工单 36：DAB 路径加 150 秒查询超时，可以直接派；
     - 工单 37：数据库报出的事实（行数估计、类型、约束、索引、执行计划）进基础工具层，所有配置和 DAB 都有；2026-11-02 triage 完，ready-for-agent（ADR-0003 Update 2026-11-02）。
4. 第四层：
   - 13 合并验收：开发集 30 题，每题 3 次，对照 dev-3（8、11）。
     - 同时建回归集。
     - 同时完成最终消融前的检查：full 不低于 baseline。
   - 14 不过关：最多再改一轮（13）。
   - 13b 工单 37 合入后，在新 main 上重跑合并验收：开发集 30 题 × 3（full），对照 dev-3；基础工具变了，13 的结果不代表合入后的 agent（12、13）。
   - 14b accept-2 后的最后一轮修复（ADR-0008 Update 2026-11-04，13b）。工单 38–47：
     - 确定性修复：38 运行时依赖 `pytz`、39 表目录缓存、40 守卫与工作目录（含 dbt 解析和 validate 超时）。
     - 改变行为：41 输出上限（含 scan 摘要，39）、42 `dictionary_search` 预建字典（39）。
     - 验证层 v2（ADR-0009，spec 在 `.scratch/verifier-v2/spec.md`）：44 验收测试（人审后合入）→ 45 快照和 4 个工具（44、39）→ 46 harness 钩子（45）→ 47 提示词、Skill 第 8 步和配置，跑初筛（46）。
     - 诊断：43 同一轮 MCP 调用为什么串行（只查原因）。
     - 基础修复（ADR-0008 Update 2026-11-05，取证见 `docs/research/2026-11-05-foundation-latency-audit.md`）：51 计时与分位数、52 v2 工具缓存、53 dbt 固定开销、55 守卫与提示（可并行）；54 截止时间（51）；56 并发与 DuckDB 资源（服务器只读检查）。47 特批第 3 轮退回删主 agent 例行自查；47 的过线初筛在 51、52 和这次退回合入后跑。
     - 统一评估前的例外一轮（ADR-0008 Update 2026-11-06）：59 派单事件、60 项目宏不算依赖未知、61 DAB Mongo 关服务端 JS、62 `dab-score` 单题区间、63 验证器规则与报告、64 争议收场与硬拦，65 评测按配置合并多个 job、66 提示词矛盾与过时注释、67 闸门指标统计（66、67 等 59、64），其余可并行；初筛并进 14c 第 1 段。
   - 14c 开发集统一评估：full、no-verifiers、baseline 各 30 题 × 3，分两段在同一提交上跑（ADR-0008 Update 2026-11-06 的补充）。59–67 全部合入后先跑第 1 段（70 个 trial，代替原来的初筛和冒烟），过闸门、由人确认后跑第 2 段；两段按配置合并计分（工单 65）。61 只需在第 18 项前完成。止损线 ¥600。
     - 第 1 段已跑（2026-11-07，b7c6071）：正确性和基础设施线过，验证器墙钟线过；pos-operations 重派那条效率线没过，记为效率告警，不是闸门全过；按 04 的规则重算，full 共 10 个 trial 有全量重派告警，不只 pos（ADR-0008 Update 2026-11-07）。
     - 之后合入了 eval-readiness 01–04（只改 `evals/`、`tests/`，`src/`、`skills/` 没变）。第 2 段开跑前由人定：在 b7c6071 上跑、和第 1 段合并；或者在新的固定 commit 上先重跑第 1 段（第 1 段实际花了约 ¥47）。另外要定第 2 段 baseline 的题目范围、充值和止损线。
     - 两段合并后用 `evals report` 按配置出报告，`evals select` 并排比三组，选产品默认配置。
     - 第 2 段已跑（2026-11-08，b7c6071，190 个 trial，实际价约 ¥80，累计约 ¥541）。合并后 full 66.7%、baseline 65.6%、no-verifiers 67.8%（各 30 题 × 3），配对差都不显著；每次成功的实付价 full $0.147、baseline $0.061、no-verifiers $0.072（`selection.md` 的"每次成功"列是按价目表算的，是实付价的 2 倍）。最终消融前检查（full 不低于 baseline）过。人定产品默认配置为 no-verifiers（2026-11-08）。
5. 第五层：
   - 15 算正式评测的总花费，并和人确认（2、9、13、13b、14c 之后的统一评估）。16、17、18 每一项开跑前都要人确认，不因前一项跑完自动开始。
     - 已确认（2026-11-08，ADR-0004、ADR-0008 Update 2026-11-08）：正式评测单独批 ¥700，估算约 ¥490；16、18 在 b7c6071 上跑，17 在 leaderboard-run 01 合入后的 commit 上跑、只在闲时跑、按题拆批；修复排到 DAB 跑完之后。正式评测由人另开的运行会话执行，编排会话只做准备。
6. 第六层：
   - 16 留出集消融（15）：~~6 个配置~~ 改为 5 个配置（full、baseline、no-skill、no-verifiers、no-context）× 30 题 × 3 次，共 450 个 trial，`--budget 42`；另报 no-verifiers 对 baseline（ADR-0004 Update 2026-11-08）。一次性的组件归因实验：开发集三配置的选择做完、人确认确实需要归因证据后才跑，不因某条效率告警自动开跑；只出汇总（ADR-0004、ADR-0008 Update 2026-11-07）。
     - 已完成（2026-11-11，b7c6071，实付 $36.22）：5 个配置差值都不显著；结果见 ADR-0008 Update 2026-11-12。
   - 17 data-eng-bench 全量：用登记处数据集全新跑 103 题 × 3，只跑 no-verifiers，共 309 个 trial，`--budget 18`；用 `evals board` 在 aa70175 上跑（工单 leaderboard-run 01，PR #73，2026-11-09 合入；`src/`、`skills/` 和 b7c6071 一致），分 3 批、同一个 `--out`；1 题真实冒烟已过，trial 带榜单 CI 要的来源、摘要和 agent 名。接受登记处 v1.0 和 a3278ad 的差异（人定 2026-11-09）。b7c6071 上 `ablate` 跑出来的 trial 上不了榜（ADR-0004 Update 2026-11-08）（16，以及 leaderboard-run 01）。
     - 已完成（2026-11-12，改在 ea740b5 上跑，`src/`、`skills/` 不变）：103 × 3 准确率 64.1% ± 1.6，实付 $15.16；见 ADR-0008 Update 2026-11-12。
   - 18 DAB 正式评测：baseline 与最终版（no-context），只跑榜单的 54 题 × 5 次，共 540 个 trial；开跑前先在 b7c6071 上小试跑 34 个 trial 测单价（15，以及 12）。
     - 已完成（2026-11-13，b7c6071，实付 $10.88，含小试跑 $0.88）：Pass@1 no-context 0.7421、baseline 0.7012，差值 +4.09 分（95% 区间 +1.18 到 +6.88，显著）；0 个 infra 错误；见 ADR-0008 Update 2026-11-13。
   - 18b DAB 修复一轮后重跑（18；ADR-0005 Update 2026-11-14 的一次例外）：工单 68 答案写法、69 轮数预算可见、70 语义分类工具，三张可并行；合入后小范围验证（约 21 次），过线并经人确认后在同一提交上全量重跑 540 次，新旧结果并排报告。
7. 第七层：
   - 19 清理轨迹，然后由人上榜提交（17、18）。data-eng-bench 现在可交；DAB 等 18b 重跑完再交。
     - 已完成（2026-11-15）：18b 全量重跑完（no-context 0.7588，baseline 0.7218，见 ADR-0008 Update 2026-11-15）；人让编排会话代交，DAB 是 ucbepic/DataAgentBench PR #144，data-eng-bench 是 Snowflake-Labs/data-eng-bench PR #20，都在等对方处理。
   - 20 报告：消融、基线对比、花费、失败归因（16、17、18）。
     - 第一版已完成（2026-11-15，英文，`docs/report.md`，README 链接过去）；中文版待人定。
   - 21 README 与动图（20，最好也等 10）。
     - README 第一版已完成（2026-11-15，英文，架构图是 `docs/assets/architecture.svg`）；动图等网页界面，中文版待人定。
     - 2026-11-17 改：动图等第 24 项对话界面做完再录。
     - 动图已完成（2026-11-21，PR #112，`docs/assets/demo.gif`，README 第一屏）。
   - 22 仓库转公开（19、21）。仓库已经是公开的（2026-11-14 核实），README 已有（2026-11-15）。
   - 23 博客，可选（20）。视频等第 24 项做完再录（2026-11-17）。
     - 2026-12-13 人改定：博客必做。简历和个人在线简历都链接到本项目的博客文章，视频放在博客里。博客的内容另行讨论。
     - 博客（2026-12-13 人定）：在 `my-blog`（Astro，GitHub Pages，中文）写 1 篇中文长文，作为简历上的项目链接。读者是看简历的面试官和技术负责人，目标是 10 分钟看完。结构：① 一句话加主视频；② 能做什么（查数、dbt、Slack、Memory，配短片 ②③）；③ 2–3 个关键设计取舍（验证者闭环配短片 ①、只读网关和凭据隔离、记忆的写入策略，配 `architecture.svg`）；④ 怎么证明（三个榜单分数含 DAB 上榜、消融不显著照实写、失败归因，配短片 ④）；⑤ 怎么用 coding agent 做出来（工单、worktree、两道换模型审查、真实运行验收）；⑥ 链接（GitHub、在线回放、报告）。某一节写长了就拆成 `parent` 附属页，主文只留结论。视频文件放博客的 `public/`。
       - 做法（人定）：文字和视频并行，视频做完再嵌入。Opus 子 agent 写初稿，每个数字和结论注明来源文件和行号，主会话逐条核对，发布前删掉这些注明。写博客前先把 LiveSQLBench 补进 `docs/report.md`（这是遗漏，目前只有 README 里有 LSB）。push 到 `my-blog` 就是公开发布，所以先在本地 `astro dev` 渲染给人看，人确认后再 push。
     - 中文版（2026-12-13 人定）：README 出一份中文版 `README.zh-CN.md`，两份开头互相链接，再链接中文博客，因为不确定读者会从哪里进来。报告 `docs/report.md` 只保留英文。以后改 README 时，中文版在同一个提交里一起改。
     - 视频（2026-12-13 与人逐项讨论后定）：
       - 数量：1 个主视频（≤60 秒，给面试官看）和 4 个功能短片（每个 15–30 秒）：① 验证闭环（dbt：FAIL → 修 → PASS）、② Slack + Memory（提问拿答案；提议口径 → 网页批准 → 新对话用上）、③ 部署与设置（Docker 部署、Sign in with Slack、设置页）、④ 评测（两个榜单的分数、消融图、逐题下钻）。不做只读网关拦写那段；架构讲解动画放进博客讨论。制作成本低，不拿成本当理由删减。
       - 主视频镜头：0–4s 片头 → 4–20s 对话页查数（过程加速，最后出答案、结果表和图表）→ 20–32s dbt 验证闭环 → 32–42s Slack 和 Memory → 42–54s 评测页和榜单分数 → 54–60s 片尾卡（GitHub、`docker compose up`、在线回放）。前 20 秒必须单独看也成立。
       - 形式：中文字幕（2026-12-13 人改定，原定英文；读者从中文简历和中文博客进来），不配音；画面全部来自真实运行，可以加片头、转场和框选标注。
       - 素材：在服务器当前部署版本上跑新的真实运行（查数带图表、dbt 带 FAIL → PASS、Slack 加 Memory），不用榜单题目，具体用哪个库、哪道题开工时定。网页部分用 Playwright 脚本录回放（1920×1080）。Slack 部分先试用 `playwright-cdp --extension` 自动录，录不了就由人用 macOS 录屏，主会话先写好操作步骤。
       - 剪辑：用 Remotion 把字幕、标注、转场写成代码，一条命令渲染出主视频和 4 个短片。开工前核实 Remotion 的许可证条款。代码放单独目录（如 `video/`），原始录屏和渲染产物不进 git。
       - 执行：由 GPT-6.3 Astra 用 `codex exec` 做（人定）。Astra 只输出文字（官方模型页写 Output modalities: text），视频靠写代码渲染出来；它能读视频（`video_read`），Codex CLI 里能不能直接看本地 mp4 未确认。档位用 `high`：本机 `codex-cli 0.177.4` 和官方配置文档里都没有 persistent mode 的开关；开工时先试 `xhigh`，能用就改成它。验收标准写进任务说明，让 Astra 用 ffmpeg 抽帧、`view_image` 自查字幕、标注和帧间运动。主会话负责任务说明、安排服务器上的真实运行和最后验收。`AGENTS.md` 里"前端工单不用 Codex"那条只管 `web/` 工单的审查，不适用于视频。
       - 放置：不上 YouTube。成片 mp4 放 GitHub（主视频放 release；短片内嵌进 README 对应段落，单个 ≤10 MB）和博客；简历和个人在线简历通过博客链接过来。
     - 求职材料（2026-12-13 人定）：本项目只做到"简历素材"（项目描述、要点、数字和链接），不生成简历。完整简历之后由人单独做，因为单靠这一个项目还撑不起一份完整简历。
       - 内容（人定）：先把整个项目的素材全量提取出来，不在这一步挑亮点。PSAR 亮点和面试追问之后做简历时再统一提取。素材包括：项目定位和技术栈；全部功能；设计决策和取舍（ADR）；评测方法和全部数字（含不显著的结果）；踩坑和根因；开发流程；链接。每个数字和结论都注明出处。参照 `~/dev/AI/resume-generator/highlight-writing-guide.md` 和 `~/dev/resume/CLAUDE.md` 的要求留够细节（问题背景、取舍、量化结果）。放在 `~/dev/resume/records/agent/data-agent.md`：只在本机，不进公开仓库（`resume-generator` 是公开的）。
   - 24 对话界面：多轮追问、澄清、运行中插话；本地版主入口，在线版加一段录好的对话回放（10）。spec `.scratch/chat-ui/spec.md`，2026-11-17 已对齐。
     - 已完成：工单 88–96 全部合入（见各工单 Comments）。
     - 2026-11-17 晚人改定：对话只做查数，不选类型和数据源，agent 自己选库；dbt 仍走现有提交表单。
     - 工单 88–96（`.scratch/chat-ui/issues/`）：88 验收测试（人审后合入）→ 89 多数据源、90 多轮续接、94 对话视图模型可并行 → 91 澄清、92 插话（都等 90）→ 93 对话后端（等 89–92，端到端在这里转绿）→ 95 对话页面（等 93、94）→ 96 在线版对话回放（等 95）。

   - 25 agent 工具补全：shell 和代码放进沙箱（`sandbox_exec`）、写只走 `dbt_execute`、`network` 开关（产品开、跑榜和评测关）、去掉内置 Bash 和命令守卫。ADR-0010，spec `.scratch/agent-tools/spec.md`（2026-11-17 人逐条确认 6 点）。和第 24 项并行，不等对话界面。
     - 工单 97–101：97 沙箱、98 网络开关可并行 → 99 `dbt_execute`（97）→ 100 去守卫、改提示词和 Skill、改规则（97–99；跑分验收在这里）→ 101 前端显示（100）。
   - 26 DAB 同模型差距（ADR-0005 Update 2026-11-21 第二次例外）：spec `.scratch/dab-gap/spec.md`，工单 104 effort 选项、105 `sql-workflow` 通用分析规则、106 `classify_text` 未定与续跑，互不依赖；验证分四步（effort 对比 → 弱题验证 → 全量 540 次 → 新开 DAB 提交 PR）。
     - 已完成（2026-11-22）：三张都合入（PR #113–#115），第 1 步留默认 effort，第 2 步过线；全量重跑在 69a7e2b 上跑完，no-context 0.7639、baseline 0.7614（第 18b 项是 0.7588、0.7218），见 ADR-0008 Update 2026-11-22。提交包 `runs/f19c-dab/` 做好但不提交：人定两次例外都算 Tuned，榜上只留盲跑，#144 换成盲跑 0.7421、标否（ADR-0005 Update 2026-11-22）。
   - 27 上下文与 DAB 工具服务器（2026-11-22）：工单 109 诊断 "Prompt is too long"（CLI 按 200k 窗口本地拦截、服务器用户设置关了自动压缩，`docs/research/2026-11-22-prompt-too-long.md`）→ 110 修复（1M 窗口、367k 自动压缩、`--settings` 打开压缩）；107 让每个 DAB trial 留工具服务器的 stderr 和启动计时。
     - 已完成（2026-11-22）：110 PR #118（agnews q3、stockmarket q2 各 5 次，0 次被拦，单次请求最大 197,059 token；压缩探针 1 次压缩；约 $2.17）；107 PR #119（服务器单 trial 留下启动计时）。110 之后没有跑全量。

一期收尾（2026-11-23）：
- 不再开新一轮"读 trace 再修"：剩下的失败大头是题面和评分器不一致（ADR-0005 不允许针对题目写 Skill）和模型波动，前几轮修复的准确率变化都在波动范围内。重新考虑的条件：读到占比大的新通用失败类型，或 DAB 改为可以提交新结果。
- 全量只在里程碑跑一次（人 2026-11-23 定）：修复按 ADR-0008 只做单元测试、单题真实运行或目标题 × 3 初筛；开发集统一评估、DAB 全量、data-eng-bench 全量在新提交或报告定稿时跑，先经人批准。
- 2026-11-23 对照验收线：dbt 侧未显著超过裸基线、消融读不出方向、jaffle-shop 证据过期；不重跑全量、不开新优化轮。下一批（开发集配对分析、jaffle 重跑、110 dbt 初筛、收尾文档）见 `HANDOFF.md`"剩下的事"。
- 2026-11-23 下一批的结果：
  - 开发集配对分析（b7c6071，30 题 × 3 × 3 配置，$0）：对 baseline，full 4 胜 5 负 21 平，no-verifiers 4 胜 4 负 22 平；改已有项目的 7 题领先（16、17 对 14 / 21），建新模型的 23 题持平（44、44 对 45 / 69）。两个配置都系统性输的只有 2 题（6.7%，不到 10%），机制不同：rfm 用 customers 内连接丢了 5 个客户；tier-migration 题面歧义（distinct 还是行数）。结论：不开通用修复轮，dbt 照实收尾。报告 Development set 一节。
  - jaffle-shop（71a5bcc，full）：7/7，$0.137。写进 README Results 和报告。
  - 110 在 dbt 上初筛（71a5bcc，no-verifiers，开发集轨迹最长的 3 题 × 3，`evals board`，实付 $1.68，含冒烟和一次镜像构建竞争的重跑）：5/9，b7c6071 是 6/9，都在波动内；9 次都 completed，单价持平。b7c6071 的 270 次没有一次被拦，新跑的平均请求不到 74k，远低于 367k 压缩点，所以 110 在 dbt 上不起作用；压缩是否发生未确认（transcript 在容器里）。写进报告 Limitations。
- 2026-11-23 核对剩余事项（人定）：旧 release `dab-submission-2026-11-15` 保留不删（#144、README、报告都不引用它）；本机集成测试缺 Postgres 不算待办（集成测试设计为本机手动跑，要跑时起临时库，见 `docs/setup.md`）；对话页面 e2e 澄清用例偶发失败只记限制。还没做、待人定的：录视频（第 23 项，24 已完成）、博客（可选）、报告和 README 中文版、求职材料，见 `HANDOFF.md`"下一步"。
- 2026-11-23 根目录 `.playwright-mcp/`（浏览器工具的调试日志、页面快照和截图，未跟踪）已删，加进 `.gitignore`（人定）。
- 2026-11-23 项目终点讨论（人定）：不再分一期二期，要做的内容统一排序。
  - 做：可观测性（Langfuse，spec `.scratch/observability/spec.md`，工单 111–114）→ 外部 MCP 接入（spec `.scratch/mcp/spec.md`，工单 115–117；对外暴露 MCP 不做）→ 答案图表（spec `.scratch/charts/spec.md`，工单 118–120）→ IM 入口（spec `.scratch/im/spec.md`，工单 121–124）→ 小范围自动改写 Skill（spec `.scratch/skill-improve/spec.md`，工单 125–126）→ LiveSQLBench（spec `.scratch/livesqlbench/spec.md`，工单 127–129；Base-Lite 180 道 SELECT，开发 60 / 留出 120，留出集 2×2 消融，全量要人批）。前三项可并行，改 agent 行为的做完再跑大评测。
  - 放后面：视频、博客、中文版、求职材料最后做。（Memory 原排在这里；2026-12-08 改为做：注入用 CLI 自带的 auto memory，不接第三方组件，评测一律强制关，见 ADR-0013。）
  - 不做：澄清层消融、平台类（登录多用户、中文界面等；公网部署 2026-11-27 改为一期做 Docker 部署，ADR-0011）、CRUD、micro-VM、C 区补跑（第二个模型可再单独讨论）。
  - 取证：`docs/research/2026-11-23-*.md`（observability、otel-spike、langfuse-usage-mapping、sdk-upgrade-0.2.187、external-mcp、livesqlbench）。

关键路径：1 → 7 → 11 → 13 → 13b → 15 → 16 → 17 → 19 / 20。界面这条线（5 → 10）不花模型钱，可以和评测并行。

Memory 和产品内澄清都依赖界面，是否放进一期，在讨论第 5 项时一起定。2026-11-17 定：澄清、多轮追问、运行中插话放进第 24 项对话界面；Memory 不做（见 ADR-0013）。Langfuse、澄清层消融、LiveSQLBench、MongoDB 产品连接器不在一期。
