# Memory：CLI 自带的 auto memory 负责注入，写入经人批准

日期：2026-12-08。来源：
- 人在对齐会话里定了方向，并审过方案（`.scratch/memory/decisions.md`，条目 M1–M30）。
- 方案原文：`.scratch/memory/design-draft.md`，人原话"没有问题"。
- 和 Codex 讨论四轮，第 4 轮回复"确认：可以写 spec"（`.scratch/memory/codex-review/`）。
- 依据：`docs/research/2026-12-06-memory-upstream-and-components.md`、`docs/research/2026-12-07-memory-components-round2.md`、`docs/research/2026-12-07-auto-memory-spike.md`。

本 ADR 取代以下旧说法：
- `docs/plan.md` 里"不做 Memory""Memory 放后面"和"评测里每题从空开始、题后丢弃"的说法（`:38`、`:41`、`:86`、`:118`、`:350`、`:356`）；
- `CONTEXT.md` 的 Memory 词条里关于评测的口径。

## 背景

- 2026 年 JD 的 agent 能力项里有"长期记忆"，本项目没有（`HANDOFF.md:155`）。
- 实测（spike §0）：模型走 DeepSeek 时，SDK 内置 CLI 的 auto memory 默认开着，产品的 `data-agent run` 也会读。它会把 MEMORY.md 全文注入第一条 user 消息，前面带"MUST follow"的措辞。
  - `--settings` 的 `autoMemoryDirectory` 能指定目录，并且只读这个目录。
  - `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` 能关掉。
- 现状：`sdk_env` 没有设关闭变量（`src/data_agent/agent.py:1695-1728`），所以评测和单次运行今天都可能读到机器上的记忆目录。
- 现有的第三方记忆组件都没有原生的"提议 → 人批准 → 生效"队列（取证两轮的结论）。

## 决定

1. **注入**：用 CLI 自带的 auto memory，不自研存储和检索，不接第三方记忆服务（M2）。
   - 每次运行开始时，服务端从设置库生成这次运行专用的 MEMORY.md。快照只含本次获准挂载的连接、生效且不是孤儿的条目，按连接分节，写进运行目录，经 `autoMemoryDirectory` 交给 CLI（M15）。
   - 生成失败就显式关闭并记事件（M16）。
   - 渲染后有容量上限，超出时整节舍弃并记事件（M17）。
2. **写入**：agent 调 MCP 工具 `remember` 提出候选（M4–M6）。
   - 运行进程把候选写成 `memory_proposal` 事件（M7）。
   - 运行成功结束后，服务端校验候选并存进设置库的建议表（M8、M9）。
   - 组织管理员批准后才生效。批准在一个事务里检查冲突和容量（M11–M13、M22）。
   - 按连接存，整个部署共用（M21）。
3. **评测一律强制关**：所有评测入口都关，包括 DAB 直接调用的 `build_options`。读取、工具、提示词那一节由同一个开关控制（M26）。
   - 不做"开 / 关 Memory"的榜单对比（M3）。
   - 已有分数不重跑，原样保留并注明（M27）。
4. **生效条件**：部署配置 `memory.enabled`，并且是服务端发起的网页或 Slack 对话，并且只在 Docker 沙箱下（M23）。
   - local 沙箱下打开就拒绝启动。设置库和快照放在工作区、docs、插件目录和沙箱挂载范围之外（M24）。
   - CLI 单次运行和网页的单次运行表单关闭（M25）。

## 理由

- **复用而不是自造**：人否定自研存储（原话见 decisions.md 2026-12-07）。项目约束是"agent 循环/记忆/上下文管理用第三方 SDK，不自造"（`HANDOFF.md:157`）。
  - auto memory 已经在我们用的 SDK 里，实测可以指定目录、可以关掉（spike §0 第 2、4 条），不加服务，也不加依赖。
  - 我们自己只写候选校验、批准事务和快照渲染。这是任何候选组件都要自己写的部分（round2"汇总"）。
- **写入要经人批准**：记忆会注入之后的每次对话，措辞带"MUST follow"（spike §6）。Slack 入口里任何能 @ bot 的人都可能写进错误口径或恶意指令。
- **每次运行生成快照**：设置库是唯一权威，快照可以随时重建。这样不需要多个进程维护同一个可变文件（Codex 第 1 轮第 4 条）。
- **入库放在运行成功之后、由服务端做**：MCP server 是独立的 stdio 子进程（`agent.py:2627-2654`）。`EventLog` 独占创建文件、在进程内编序号（`src/data_agent/events.py:85-97`），没有多进程追加的协议。网页的运行拿到的配置不含设置库路径（`src/data_agent/web/launcher.py:244`、`:254`）。读 `result` 的地方都把它当成最后一条事件（`src/data_agent/web/runs.py:262`、`src/data_agent/web/app.py:1085-1086`）。
- **只在 Docker 下开**：实测里，local 沙箱下模型用 `sandbox_exec` 跑 shell，绕过了只管文件工具的 `workspace_guard`，写进了记忆目录（spike §5.5）。Docker 沙箱只挂工作区和只读 docs，Skill 目录是复制进容器的（`src/data_agent/sandbox.py:396-425`）。
- **评测强制关**：避免题与题、次与次之间串信息，也避免读到机器上已有的记忆目录。人认为"测试 memory 的影响"做不好，所以不做对比。

## 被否的方案

- **自研检索和存储**：人否定（decisions.md 2026-12-07 原话），也违反 `HANDOFF.md:157`。
- **OpenViking**：
  - 服务端 AGPL-3.0，要常驻 HTTP 服务；
  - 没有"提议 / 待批准"状态，只有事后的 `memory_diff.json`；
  - 隔离维度是 account / user / peer，没有"连接"；
  - 接 DeepSeek 没有实测（round2 `:22`、`:36`）。
  - 用它还得自己做连接映射和审批，它只剩存储和检索的价值。
- **mem0**：
  - 需要 vector store 加 embedder（`infer=True` 时还要 LLM），而 DeepSeek 没有 embedding 端点；
  - 没有原生的批准流程（2026-12-06 笔记 §4 对比表、round2"汇总"）。
- **git 里的 context 文件 + PR**（SignalPilot 插件 2.0、nao 的 recommendations 走 PR，2026-12-06 笔记 §1.1、§1.2）：
  - 项目的 git 来源是服务器会刷新、清理的 checkout，不适合放可变的记忆（Codex 第 1 轮第 14 条，`src/data_agent/git_sources.py:1-14`）；
- **写入直接生效**（SignalPilot 本地模式就是这样，2026-12-06 笔记 §1.1）：理由见上面"写入要经人批准"。
- **后台 LLM 抽取**（nao 每轮用户消息之后再调一次模型，2026-12-06 笔记 §1.2）：
  - 每轮多一次模型调用（`codex-review/memory-proposal.md` 第 7 条："不做后台 LLM 抽取"）；
  - 抽出的文本不经人批准就生效，和决定 2 冲突（nao 的写入不经批准，2026-12-06 笔记 §1.2）。

## 后果

- 新 spec `.scratch/memory/spec.md`，工单 174–181。
- `sdk_env` 和 `build_options` 会多一个开关，关闭时设 `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`。因此评测入口录下的快照（`tests/fixtures/product_config/snapshots/*.json`）的 `env` 会多出 Memory 开关的键，按 `tests/acceptance/product_config_support.py:20-31` 由主会话重录（spec C1）。
- 设置库加记忆表和建议表，迁移到第 5 版（现在是 `SCHEMA_VERSION = 4`，`src/data_agent/settings/store.py:53`）。
- 首条消息和追加消息带上可信的 id 和发送人（M10）。今天首条消息的 id 只在运行进程里生成（`agent.py:1109`），追加消息只有 `id`、`text`（`src/data_agent/web/conversations.py:212`），都没有发送人。
- 后续清单（M30）：个人记忆、在 Slack 里批准、稳定的连接 id 和改名迁移、语义检索和去重、开关 Memory 的评测对比。
- `docs/plan.md` 的相关旧说法改指本 ADR；`CONTEXT.md` 的 Memory 词条改成本 ADR 的口径。
