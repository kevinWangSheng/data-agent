# data-agent

开源、可自托管的通用 data agent：分析师或工程师给出业务问题或数据任务，agent 探索多个数据源、必要时向人澄清、执行、自检、交付。本文件只是词汇表。

## Language

### 评测

**Baseline（基线）**:
同一份代码、同一模型、同一套工具，把全部 agent 层关闭后在本地复跑得到的分数；验收只与它比。
_Avoid_: 榜上基线、Claude Code 基线、公开分数

**Leaderboard reference（榜单对照）**:
公开榜单上他人提交的分数，只作横向对照，不进验收。
_Avoid_: 基线

**Official hints（官方提示）**:
基准随数据集发布的数据库说明补充文件，公开可用、对所有提交者相同；区别于提交者自己为某题写的提示。
_Avoid_: 调过的 prompt、作者提示

**Ablation（消融）**:
在同一批题、同一模型、同一套工具与预算下，每次只关掉一个 agent 层再跑，用"全开的分数减去关掉某层的分数"表示该层的贡献；只报每层的单独差值，不报层与层的交互。
_Avoid_: 条件边际差值、A/B 测试

**Development set（开发集）**:
只用于失败归因和修改 Skill 的那批题；在上面看过失败原因，所以它的分数不能用来证明任何东西。
_Avoid_: 训练集、快速子集

**Evaluation holdout（留出集）**:
开发期从不查看失败细节的那批题，按难度分层预先抽定；消融与 Skill 新旧版本比较都只在它上面报告。
_Avoid_: 测试集、全量

**Regression set（回归集）**:
开发集里已经稳定做对（两轮共 6/6）的题；改动不能让它们退步。只增不减（ADR-0008）。
_Avoid_: 冒烟集、基线题

**Smoke test（冒烟测试）**:
所有修复工单合入后、开发集统一评估之前，在固定 commit 上跑一遍：回归集每题 1 次，加上之前挂住过的题。只用来决定能不能开跑统一评估，不作正式的回归判定（ADR-0008 Update 2026-11-04）。
_Avoid_: 预检（ADR-0008 里每个配置先跑 1 题的开跑前检查）、冒烟集（不是一组固定题）、回归集

**Deterministic pass rate（判定通过率）**:
主指标：每题由基准自带的判定脚本给出通过/不通过，同一题多次运行取平均，再按题聚合。成本、澄清效率是辅助指标。
_Avoid_: 准确率、LLM 打分

### Agent 层

**Skill**:
某类任务的做事方法（探索到什么程度、何时动手、何时停、验证什么），以 SKILL.md 形式进 git、只在开发期由人修改。
_Avoid_: 业务逻辑、表知识、自改进

**Memory**:
agent 在运行时按数据源（连接）提议的笔记（如 join 键处理、指标口径），组织管理员批准后才生效，整个部署共用；每次运行开始时生成快照，经 CLI 自带的 auto memory 注入。只加速探索、不跳过步骤、不修改 Skill。评测一律强制关（ADR-0013）。
_Avoid_: 长期记忆、知识库、自改进

**Failure attribution loop（失败归因循环）**:
开发期循环：跑评测 → 按失败类型归因 → 修改 Skill → 再跑；消融时比较的是 Skill 的不同版本。
_Avoid_: 自改进、在线学习

**Failure mode（失败类型）**:
失败归因循环里给每道失败题贴的唯一标签，四选一：FM1 没动手、FM2 计划错、FM3 计划对但取错数据（库/表/列/字段）、FM4 计划和数据都对但实现错（公式、join、解析）。只看对最终答案有贡献的步骤。
_Avoid_: 错误码、bug 类型

**Trace（轨迹）**:
一次运行中 agent 每一步工具调用与结果的完整记录，用基准自带的格式落盘；失败归因只读它。
_Avoid_: 日志、监控

**Clarification（澄清）**:
agent 用 `ask_user` 工具向人提一个问题；它与查 schema、跑 SQL、提交并列，是有代价的普通工具，一次只解一个歧义。
_Avoid_: 多轮对话、交互模式

**Action budget（行动预算）**:
每个任务给 agent 的总代价额度，探索、澄清、提交各自扣减；无人回答的环境下移除 `ask_user`，预算不变。
_Avoid_: 轮数上限、ask 预算

### 数据访问

**Read-only gateway（只读网关）**:
查数工具的 SQL 先解析为 AST，DDL/DML 与危险函数一律拦截，再用只读连接执行。它是查数工具，不是安全边界：边界是沙箱拿不到写库凭据（ADR-0010）。
_Avoid_: 写门、审批门、写模式

**dbt write（dbt 写入）**:
agent 唯一的持久"写"方式：修改 dbt 项目文件后经 `dbt_execute` 物化（产品里写到每次运行的临时 schema）；验证只读地核结果。试运行写操作默认关，在事务内执行后回滚，写库凭据只在隔离的一侧（ADR-0010）。
_Avoid_: CRUD、DML

**Sandbox（沙箱）**:
`sandbox_exec` 执行 shell 和代码的隔离环境，每次运行一个：产品里是 Docker 容器（只挂 workspace，`--network` 开时联网），跑 data-eng-bench 时是 Harbor 的任务容器本身（`local` 后端）。没有数据库凭据，也看不到库文件；查询结果通过 `data_files` 写成 `data/<id>.csv` 传入。
_Avoid_: Bash、命令守卫、VM

**dbt_execute**:
连库执行 dbt 的唯一入口：参数结构化（run、test、build、seed、snapshot、compile、`docs generate`），不经过 shell，只有它拿得到 profile。`--dbt-target scratch` 写到 `da_run_<运行编号>` 临时 schema，`task` 照题目自带的 profile 写。
_Avoid_: dbt run 命令、Bash 里的 dbt

### 上下文

**Discover→hydrate（先引用后展开）**:
上下文工具的分层契约：搜索只返回引用与短摘要，agent 再按需读取单个对象的全文；从不整库塞入上下文。
_Avoid_: schema dump、全量注入

**Dictionary search（取值查询）**:
按关键词查某列的真实取值样本，用于对齐脏键与枚举值。
_Avoid_: 样例数据、profile
