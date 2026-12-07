# Memory 组件第二轮取证：OpenViking、专门训练的记忆模型、2026 年选型扫描

日期：2026-12-07。只读取证，不做决定。接着 `2026-12-06-memory-upstream-and-components.md`。人 2026-12-07 澄清："不自研"指不自己重写一套记忆系统，要调研好用的现成方案，包括 OpenViking 和专门训练模型的方案。
方法：三个只读子 agent（sonnet）各查一个主题，原始笔记附在后面（附录 A–C）；主会话抽查了下面"主会话核实"几条。仓库克隆在 scratchpad，没有执行仓库代码，没有调模型。

## 主会话核实（2026-12-07，`gh api repos/...`）

| 仓库 | 许可证 | star | 最近 push |
|---|---|---|---|
| hindsightai/hindsight（vectorize-io/hindsight 已重定向到这里） | MIT | 65,288 | 2026-12-06 |
| volcengine/OpenViking | AGPL-3.0（仓库级；SDK 等子目录 Apache-2.0 见附录 A） | 43,282 | 2026-12-07 |
| MemTensor/MemOS | Apache-2.0 | 12,589 | 2026-12-07 |
| MemMachine/MemMachine | Apache-2.0 | 3,101 | 2026-12-05 |
| zilliztech/memsearch | MIT | 3,010 | 2026-12-03 |

- Hindsight 有不经抽取、原样写入的模式：bank 配置 `retain_extraction_mode` 可取 `concise`（默认）/ `verbose` / `custom` / `verbatim` / `chunks`，`chunks` 是"store the text, no extraction"（hindsight@75a7b99 `hindsight-clients/python/hindsight_client/hindsight_client.py:994,1019`；`hindsight-integrations/coding-agents/README.md:706`）。这解决了附录 C 里"人批准的文本和入库事实可能不同"的疑问（只对 Hindsight；`verbatim` 与 `chunks` 的确切区别未确认）。
- Hindsight 可以不单独起 Postgres：默认内嵌 PostgreSQL（pg0），`hindsight-embed` 自动管一个本地 daemon（`hindsight-embed/README.md:15`；`hindsight-api-slim/README.md:22,82`），也可指向外部 Postgres（`hindsight-embed/README.md:181`）。

## 汇总

**已核实（含子 agent 查证）**
- OpenViking 不是"专门训练的模型"方案：抽取用通用 VLM，检索用通用 embedding；server AGPL-3.0；没有提议 / 待批准状态，只有事后的 `memory_diff.json`；隔离维度 account / user / peer，没有"连接"；需常驻 HTTP 服务，有 MCP 端点；没有专门的 DeepSeek provider（OpenAI 兼容可能可用，未实测）；LoCoMo 数字是自家博客自报（附录 A）。
- 专门训练的记忆模型分三类（附录 B）：
  - 小模型 + 生产级框架：Hindsight 的 `hs-decide-1-flash`（0.8B）、`hs-rerank-1`、`hs-embed-1`，只做判断 / 排序 / 向量，写记忆文本仍用通用 LLM；
  - RL 论文原型：Memory-R1（无公开权重）、Mem-α、MemReader-4B、mem-agent-4B（许可证或维护有缺口）；
  - 记忆写进权重：MemOS 的 MemT、MemoryLLM/M+，不可逐条审核或删除，和"人批准后生效"冲突。
- 所有候选都没有原生的"提议 → 人批准 → 生效"队列（与第一轮结论一致）。
- DeepSeek 没有 embedding 端点，需要 embedding 的方案要配本地模型（Hindsight 默认本地 embedding）。
- 2026 年变化：Redis agent-memory-server 弃用；Supermemory 自托管是闭源二进制；OpenMemory 改名 LongMemory（TypeScript）；Memori、Second-Me 停更（附录 C）。
- 公开分数基本自报；LoCoMo 有标准答案错误的审计（附录 C 只看了搜索摘要，未核实）。

**推断**
- 我们的记忆是"每个连接几十条短规则，人批准后才生效"。瓶颈在批准流程和条目质量，不在抽取或召回精度。训练模型方案优化的是后者，和需求错位；把记忆写进权重的路线和逐条审批直接冲突。
- 满足"现成、维护活跃、许可宽松、可自托管、能按连接隔离和清空、能原样写入"的，目前只核实到 Hindsight：一个连接一个 bank，`retain_extraction_mode=chunks`，批准后才 `retain`，评测每题新建或 `delete_bank`。待批准状态和界面仍要自己写（任何候选都一样）。
- 备选：EverOS（Apache-2.0，Markdown + SQLite + LanceDB，不需要外部服务，有官方 MCP，版本新）；memsearch（Markdown 为事实来源，偏检索）。
- OpenViking 对我们偏重，而且是 AGPL；需要自己做连接映射和审批，它只剩存储和检索的价值。

**未确认**
- Hindsight：在 DeepSeek 上的实测、显存或内存、`chunks` 模式下 recall 的质量、和 Claude Agent SDK 挂 MCP 的实测。
- EverOS 原样写入；OpenViking 接 DeepSeek；LoCoMo 审计原文。

---

## 附录 A：OpenViking（子 agent 原始笔记）

# OpenViking 调研（2026-12-06/07）

## 0. 名字与仓库
- 正确名字 OpenViking（用户说的 "openvivking"），仓库 https://github.com/volcengine/OpenViking ；官网 openviking.ai，文档 docs.openviking.ai。PyPI 包 `openviking`。
- 注意：它**没有"专门训练的基模"**。记忆抽取用通用 VLM/LLM（可配），向量化用通用 embedding 模型；README 只说"Deploying your own needs ... a model provider with an embedding model and a VLM"（repo@c1e1c88 (volcengine/OpenViking main, 2026-12-07) README.md Quick start）。仓库内有 `openviking/session/train/`，文档称"offline training framework ... is an internal implementation, not a public training API"（docs/en/concepts/08-session.md "Memory Types"）。VikingMem 论文（arXiv 2605.29640，字节方）是同一方向的研究。

## 1. 活跃度（GitHub API / PyPI，2026-12-07 取）
- stars 43282，forks 3636，open issues 1796；创建 2026-01-05，最近 push 2026-12-07T06:04Z（https://api.github.com/repos/volcengine/OpenViking）。
- 最新 release v0.5.8（2026-12-07）；PyPI 最新 0.5.7，68 个版本；python>=3.10（https://pypi.org/pypi/openviking/json）。
- 本地 clone HEAD：c1e1c88 2026-12-07 "fix(observer): show configured embedding models (#8982)"（浅克隆，未统计总提交数）。PR 号已近 9000，迭代极快；也意味着 API/配置变动频繁（docs 里大量"已弃用/不再接受"字样，如 /search/recall 已弃用，08-session.md、16-memory.md）。
- 版本号仍是 0.x。

## 2. 许可证（重要）
- 核心 server（openviking/、openviking_gateway/、openviking_cli/）、前端、VikingBot：**AGPL-3.0**；sdk/（Python/TS/Go）、ov CLI、agent-plugins/、examples/、langchain 适配：Apache-2.0；少量 MIT（LICENSING.md；pyproject.toml:19 license="AGPL-3.0"）。
- 含义（推断）：我们作为**独立进程/服务**调用它，用 Apache-2.0 的 SDK/HTTP/MCP 接入，一般不触发 AGPL 对我们代码的传染；但若 fork 修改 server 并对外提供网络服务，需公开修改。我们开源自托管，风险较低，但"把 server 代码嵌进我们包里"不可取。法律结论为推断，未确认。

## 3. 定位与架构
- "Context Database for AI Agents"：用虚拟文件系统 `viking://` 统一 resources / memories / skills；Agent 用 ls/tree/read/write/grep 导航，人能打开目录检查和编辑（README.md "What is OpenViking"）。
- 目录结构：viking://resources/…、viking://user/{user_id}/memories|resources|skills|peers/…（README.md）。
- L0/L1/L2：L0 .abstract.md（一句话）、L1 .overview.md（概览）、L2 原文；L0/L1 是**目录**级 sidecar，由 VLM 自底向上异步生成（docs/en/concepts/06-extraction.md SemanticQueue）。
- 双层存储：RAGFS（Rust 实现的文件内容层）+ 向量索引（docs/en/concepts/01-architecture.md）。
- 检索：find（直接查询）/ search（结合 session 做意图分析、可 rerank；mode=context 出可注入块）（README、06-retrieval）。
- 语言：server Python（>=3.10），含 Rust crates（RAGFS、ov CLI）、TS/Go SDK、Web Studio（Cargo.toml、sdk/、web-studio/）。

## 4. 存什么 / 如何写入
- 记忆类型：profile、preferences、entities、events、cases、trajectories、experiences，另有默认关闭的 tools、skills，可自定义类型（docs/en/api/16-memory.md；concepts/08-session.md）。soul.md 为静态指令，不被抽取（16-memory.md）。
- **自动抽取**：session.add_message(...) 累积 → `commit()`：同步归档，后台 LLM 生成摘要并抽取记忆（08-session.md "commit"）。抽取是 ExtractLoop，LLM 以 **tool calls** 驱动、按 schema 对既有记忆做 merge/新增/删除，经 MemoryUpdater 写回（docs/en/concepts/01-architecture.md；openviking/session/memory/extract_loop.py:324-327）。`memory.extraction_enabled` 默认 true，可关（docs/en/configuration/01-server.md:739）。
- **显式写入**：REST `POST /api/v1/content/write`、batch_write（api/12-content.md）；MCP 工具 `remember`（提交消息异步抽取）、`write`、`edit`、`forget`（docs/en/guides/06-mcp-integration.md:144-154）。所以"关掉自动抽取、由我们自己决定写什么"可行：关 extraction_enabled，批准后调用 content/write。
- Agent Evolution：experiences/cases/trajectories 流程可从任务轨迹蒸馏可复用经验（08-session.md；api/19-agent-evolution.md，未深读）。

## 5. 提议/审核/pending
- **没有**"提议→人批准→生效"的状态机。grep docs 中 pending/approve/proposal 仅命中无关项（队列 pending、pending_child_changes 等）。
- 最接近的是事后审计：每次 commit 后台写 `memory_diff.json`（adds/updates/deletes 的 before/after + skipped_operations），记录于归档目录，供"auditing and review"（concepts/08-session.md "Memory Diff"）；Studio 可浏览与编辑文件。这是**已生效后的**审计，不是生效前的审批。
- 我们的批准流可这样叠加（推断）：抽取不用它的自动 commit，由我们的 agent 产出提议（存在我们自己的表里），人批准后调用 content/write 或 MCP write。这样 OpenViking 只充当"存储+检索"，不用它的抽取——此时对它的价值大幅缩小（检索与分层摘要仍可用）。

## 6. 隔离与清空
- 维度：account（外层租户）→ user → peer；resources 可账号内共享，memories/sessions 按 user/peer 隔离；ACL、ROOT/ADMIN/USER 角色（docs/en/concepts/11-multi-tenant.md）。**没有"项目/数据库连接"维度**，要自己映射：一个连接=一个 account，或=一个 user，或用 URI 子目录 viking://user/{uid}/memories/<连接>/…（映射方式为推断，未验证）。
- 底层存储会加 account 前缀 /local/{account_id}/…（同上）。
- 清空：Admin API 可建/删 account（api/08-admin.md:22 "Create/delete workspace" 仅 ROOT）；"Authorized identity deletion removes all user data"（08-admin.md:79）；MCP forget 可递归删任意 URI。评测每题从空开始：每题新建临时 account/user 再删（可行，推断；开销未测）。官方评测文档也要求用独立测试 account（benchmark/README.md "Before You Start"）。

## 7. 依赖与模型
- 需要：embedding 模型 + VLM（必需，L0/L1 生成与记忆抽取都靠它）；rerank 可选（docs/en/guides/01-configuration.md）。
- VLM provider：volcengine、openai（OpenAI 兼容）、openai-codex、kimi、glm、litellm（01-configuration.md:862-867）。**无专门 deepseek/anthropic provider**；但 `openai` provider 可设 api_base，`litellm` 支持 deepseek/ 路由（推断 DeepSeek 可用，**未实测**）。其 gateway 文档有 deepseek vendor 选项（gateway/13-configuration.md:273），那是网关代理功能，不等于 VLM 支持。抽取依赖模型 tool-calling 质量（extract_loop.py），DeepSeek 兼容性需实测。
- Embedding provider：openai、azure、volcengine、vikingdb、jina、ollama、gemini、voyage、dashscope、minimax、cohere、litellm、local（GGUF）（01-configuration.md:388）。**可完全本地（ollama/local GGUF）**，满足自托管。
- 向量库 backend：local（默认，内嵌）、cuvs、http、volcengine、vikingdb、opengauss、pgvector（configuration/01-server.md:322）。文件层 agfs.backend：local/memory/s3。默认内嵌，不需外部数据库；单进程内嵌锁（01-configuration.md:1334）。
- 官方评测的模型：Doubao 2.0 Pro（VLM）+ Doubao-embedding-vision（README.md "Proof it works"）。换 DeepSeek 后效果无公开数据。

## 8. 部署形态与接法
- 形态：HTTP 服务（openviking-server，默认 :1933）+ Python/TS/Go SDK + ov CLI + **服务内置 MCP 端点 http://<server>:1933/mcp**（Streamable HTTP）（guides/06-mcp-integration.md）。也提供 Docker/Railway、Web Studio 自托管、火山/BytePlus 托管服务。不是"import 即用的纯库"，要跑一个服务。
- MCP 工具：find、search(mode=context)、read、list、tree、grep、glob、remember、write、edit、forget、add_resource、add_skill、session_history 等（06-mcp-integration.md:135-162）。
- Claude Code：官方插件 openviking-memory，hooks 自动召回+捕获，不需模型调工具（agent-integrations/02-claude-code.md）；MCP 配置 `claude mcp add --transport http`。
- **Claude Agent SDK**：没有专门文档；SDK 的 mcp_servers 支持 HTTP MCP，理论上直接挂 /mcp 并用 header 带 key（推断，未实测）。其 LoCoMo claudecode 评测用 `claude -p` + Anthropic 兼容端点（ANTHROPIC_BASE_URL 指向 Volces ARK）（benchmark/locomo/claudecode/README.md），说明 Claude Code 路径可配兼容端点。更干净的接法：我们自己在 agent 工具里用 Apache-2.0 的 Python SDK（openviking_sdk SyncHTTPClient）调 find/search/content.write，不经 MCP。

## 9. 公开评测与可信度
- 官方博客（2026-05-29，OpenViking 团队自己发布）：LoCoMo 上 OpenClaw 24.20%→82.08%，Hermes 33.38%→82.86%，Claude Code 57.21%→80.32%；tau2-bench retail 70.94→77.81、airline 54.38→66.25；HotpotQA 91.00%（top-20）等（https://blog.openviking.ai/post/openviking-benchmark-results/ ；README.md 同数字）。
- 可信度评估：(1) **自家发布，无第三方复现**（未找到）；(2) 对比对象是各 agent "原生记忆"，不是 mem0/Zep 等专业记忆系统，且 baseline 偏弱（OpenClaw 原生 24%）；(3) 官方自己的 benchmark/README.md 承认 mem0 单轮对比用的 judge 更宽松、"分数不可直接比较"，且"报告未固定所有运行参数"；(4) 使用 Doubao 模型，换模型无数据；(5) 官方评测要求测试 account 隔离，说明写入会污染。VikingMem 论文被称 VLDB 2026 接收（博客原文自述，未核实 arXiv 2605.29640 内容与评测）。结论：可作为"能用"的参考，不能当 SOTA 证据。

## 10. 对我们需求的逐条契合度
| 需求 | 契合 | 依据/说明 |
|---|---|---|
| 不自研（接现成） | 高 | 成熟度、生态、活跃度都高（43k star，日更） |
| 按连接分开存 | 中 | 有 account/user/peer 与目录，无"连接"概念；需自行映射（建议 连接=user 或 account）；映射未验证 |
| agent 提议、人批准后生效 | **低** | 无 pending/审批；仅事后 memory_diff.json。要实现须关自动抽取，自己做提议表，批准后 content/write——等于只用它当存储+检索 |
| 评测每题从空开始/可清空 | 中高 | account/user 删除、forget 递归删；每题建删租户有开销，未测 |
| 自托管 | 高 | 开源，embedding 可本地（ollama/GGUF），向量库默认内嵌；但需要一个常驻服务 + VLM |
| 用 DeepSeek | 中（未验证） | openai 兼容 / litellm provider 理论可用；抽取靠 tool-calling，需实测 |
| Claude Agent SDK 接入 | 中高 | 内置 HTTP MCP / Python SDK；无官方 SDK 文档 |
| 许可证 | 中 | server AGPL-3.0，SDK Apache-2.0；独立服务调用风险低 |
| 体量/复杂度 | 低 | 整个文件系统+队列+多租户+Studio，对"几十条数据库连接记忆"明显过重；0.x 版本变动快 |

## 11. 结论（建议，非决定）
- 若要**"agent 提议+人批准"**为核心，OpenViking 的自动抽取与我们的流程冲突，只剩检索/存储价值，性价比不高；其"记忆即可编辑 Markdown + memory_diff 审计"思路可借鉴。
- 若接受"自动抽取后事后审核/回滚"，它是当前开源里文件化、可审计、多租户最完整的选项之一，但需实测 DeepSeek 抽取质量与评测清空开销。
- 建议下一步（需用户定）：用 DeepSeek 做 VLM + ollama embedding 起一个本地实例，跑 1 个 session commit，看 memory_diff 质量。

## 未确认清单
- DeepSeek 作为 VLM 的实际可用性；Claude Agent SDK 挂 MCP 实测；per-连接映射；评测期每题建删 account 的耗时；第三方独立评测；VikingMem 论文评测细节；总提交数。

## 来源
- 本地克隆 <scratchpad>/memresearch/openviking （repo@c1e1c88 (volcengine/OpenViking main, 2026-12-07)），上文 docs/ 路径均相对 docs/en/ 或仓库根。
- GitHub API、PyPI JSON、官方博客、arXiv API（2026-12-07 访问）。


---

## 附录 B：专门训练的记忆模型（子 agent 原始笔记）

# 调研：用"专门训练的模型"做 agent 记忆（trained-models）

日期：2026-12-06。方法：GitHub 仓库 clone --depth 1（只读，位于 <scratchpad>/memresearch/repos/<name>）、HF API/模型卡、arXiv API、PyPI。星数/日期来自 GitHub/HF API（2026-12-07 取）。"未确认"= 没在一手来源里核实到。

## 0. 结论先行

1. "专门训练的记忆模型"目前分三类，只有第一类贴近生产：
   - A. 小模型 + 配套框架，已可自托管（Hindsight 的 hs-decide/hs-rerank/hs-embed；MemReader-4B；mem-agent-4B）。
   - B. RL 训练的论文原型（Memory-R1、Mem-α、MemAgent），要么没放权重，要么没有可用于生产的框架。
   - C. 把记忆做进模型权重的"参数/潜在记忆"（MemT-1.0、MemoryLLM/M+）。体积大、不可审核、不可逐条删除，与"人批准后生效、按连接隔离、可清空"的方向冲突。
2. 我们的场景（数据 agent 记业务规则/坑/口径）：记忆量小（每个连接几十到几百条短文本），提议由主 agent 自己写（agent 提议，人批准）。这时"抽取模型"几乎没有用武之地，训练模型的收益（省 LLM 调用、延迟）在这个规模下很小。**推断，非证据**。
3. 若一定要接现成组件，且希望带"专门训练的模型"：**Hindsight（MIT）是唯一同时满足"框架生产级 + 有开源训练模型 + 按 bank 隔离/可清空"的**，但它的训练模型只做"判断"（相关性排序、是否新事实、证据够不够），写入文本仍由通用 LLM 完成；且没有原生审批队列，审批要在我们这层做（批准后才调用 retain）。
4. 其余：MemReader-4B 值得关注但还不是产品（没找到官方仓库/论文未发表）；mem-agent 思路最贴近"markdown 文件记忆、人可直接编辑"，但仓库一年没更新、许可证未标注；OpenViking 不是训练模型方案（通用 VLM + embedding），且核心 AGPL-3.0；MemOS 框架本身也是通用 LLM，其"训练模型"是 MemT-1.0（路线 C）。

## 1. 逐项事实

### 1.1 Hindsight（hindsightai，原 Vectorize）——框架 + 开源训练模型
- 仓库：https://github.com/hindsightai/hindsight ，MIT（LICENSE: "MIT License, Copyright (c) 2025 Vectorize AI"），★65287，最后推送 2026-12-06，clone 到 hindsight@75a7b99（2026-12-06）。PyPI hindsight-api 1.3.1，共 86 个发布（https://pypi.org/pypi/hindsight-api/json）。
- 论文：arXiv 2512.12818（2025-12-14）。摘要自报：开源 20B 模型下 LongMemEval/LoCoMo 总体 39%→83.6%（相对 full-context 基线），扩大主干后 LongMemEval 91.4%、LoCoMo 89.61%。README 称结果经 Virginia Tech 与 Washington Post 合作者独立复现，其余厂商分数是自报（hindsight@75a7b99 README.md "Memory Performance & Accuracy"）。独立复现的说法来自其自述，未另行核实。
- 训练模型（README.md:368 "Decision Models" 表；docs/developer/decision-models.mdx）：
  - hs-decide-1-flash：0.8B（HF safetensors 852,985,920 参数），基座 Qwen/Qwen3.5-0.8B，Apache-2.0，2026-10-28 创建，11-27 更新（https://huggingface.co/hindsight-ai/hs-decide-1-flash；API: https://huggingface.co/api/models/hindsight-ai/hs-decide-1-flash）。输出 choice/score/noul 三类带概率的类型化答案，不生成文本；训练到 131,072 token 请求。**训练方法在模型卡中未披露（未确认）。**
  - hs-rerank-1（114M，MIT）、hs-embed-1（112M，384 维，MIT），可在 API 进程内 CPU 运行（decision-models.mdx "Run It Yourself"）。
  - 自托管：vLLM（文档写 vllm==0.32.0，模型卡写 0.34.0，两处不一致）、MLX（Apple 芯片）、Transformers（CPU/任意 GPU）；模型卡 https://huggingface.co/hindsight-ai/hs-decide-1-flash/raw/main/README.md 。显存：按 0.85B bf16 约 1.7GB 权重（**推算**），文档未给数字。
  - 作用范围：recall 排序/剪枝/去重、consolidation 里"重述/闲聊"的分流、reflect 是否够证据、page 刷新是否需要改。写 observation 文本仍是 LLM（blog 2026-11-03-hindsight-models.md："LLM writes, decision model judges"）。关掉它所有操作照常（"It is optional"）。
  - 评测全是 Hindsight 自己的 benchmarks.hindsight.ai（自报）：博客称 consolidation eval 上 LLM 调用少约 40%、pages 刷新 3 次→1 次；7 个 LLM 中 6 个答案更好、5 个更便宜。
- 生产形态：Docker/pip/Helm；PG 存储（内嵌 pg0 或外部 PostgreSQL，另支持 Oracle）；LLM 支持 25+ 提供商含 deepseek、anthropic、ollama/lmstudio/llamacpp（README Quick Start）。Python client hindsight-client。
- 记忆形态：facts / observations（带证据和 proof count，被"refine"而不是覆盖）/ mental models / pages（markdown 风格知识页，可投影到磁盘）。
- 隔离与清空：bank = 严格隔离的记忆库（README "Memory Banks"：no cross-bank leakage）；API/MCP 有 delete_bank、clear_memories、delete_document、delete_directive 等（docs/developer/api/memory-banks.mdx:345）。
- 审核/pending：**未发现原生审批队列**（在 docs 里按 approve/pending/human review 搜索无对应机制，仅找到 Memory Defense）。有"Memory Defense"：按 bank 开启，对每次 retain 扫 45 种密钥/PII 模式并脱敏或拦截（README）。对我们有用：数据库连接串/密码不应进记忆。
- 对我们：能用 retain(bank_id=连接ID, content=人批准后的文本) 做"批准后才写入"；评测每题用新 bank 或 clear_memories。代价：要跑一个 PG + API 服务，retain/consolidation 仍消耗 LLM 调用（DeepSeek 可配）。对"几十条规则"偏重（其文档自己也说 "may be overkill for such applications" 针对简单工作流，见 README Use Cases）。

### 1.2 MemReader（IAAR-Shanghai）——专用"记忆写入管理"小模型
- HF：https://huggingface.co/IAAR-Shanghai/MemReader-4B-thinking ，Apache-2.0，基座 Qwen/Qwen3-4B，4.41B 参数，2026-04-07。
- 方法：SFT + GRPO；模型以 ReAct 风格先评估信息是否有价值/完整/无歧义，再选 add_memory / search_memory / buffer_memory / ignore_memory 四种操作（模型卡）。buffer_memory 即"暂存不完整信息"，概念上最接近 pending，但这是模型内部写入决策，不是人工审批。
- 推理：transformers、OpenAI 兼容服务、vLLM、SGLang（模型卡）；4B bf16 权重约 8.8GB（**由参数量推算**）。
- 评测（模型卡，自报）：LoCoMo overall 81.42%（对比 MemOS(4o-mini) 78.70%）；LongMemEval 83.00%；HaluMem 抽取 F1 98.21%。论文："Manuscript in preparation"（无 arXiv，未发表）。我在 GitHub 搜索没找到官方仓库（rate limit 前的搜索只命中无关同名项目），**官方推理/集成代码未确认**。设计上面向 MemOS 集成（模型卡写明）。
- 判断：原型级。问题域（从长对话抽取）也与我们"agent 自己提议"不同。

### 1.3 mem-agent（driaforall，Dria）
- HF：https://huggingface.co/driaforall/mem-agent ，4.02B，基座 Qwen3-4B-Thinking-2507，GSPO 训练；**HF 元数据无 license 字段（未标注）**；另有 MLX 4/8bit/bf16 版本和第三方 GGUF（QuantFactory、Mungert 等）。2025-08-29 发布，下载量很低（65）。
- 记忆形态：Obsidian 式 markdown 目录（user.md + entities/*.md，[[链接]]）；模型用 python 工具调用做 retrieval / update / clarification / filter（含按用户过滤并混淆信息）。人可直接手改 markdown，不必重启 MCP（模型卡原话）。
- 评测：自建 md-memory-bench，o3 当裁判，总分 0.75（base 0.3929；Qwen3-235B-thinking 0.7857）；子项只有 ~11-12 题量级（分数粒度 0.0909 倍数可推断，**推断**）。自报，样本很小。
- 配套框架：仓库已迁至 https://github.com/andthattoo/mem-agent-mcp ，Apache-2.0，★629，最后提交 2025-11-17（clone@2eabdbe），距 2026-12-06 已约 1 年无更新。MCP server + CLI。
- 隔离/清空：就是目录，删目录即清空；没有审批机制（但人可编辑文件，天然可审）。
- 判断：思路与我们"可读可改的记忆文件"最像，但许可证未标注 + 仓库停滞 + 小样本评测，生产不建议依赖；可作为"markdown 记忆格式 + 小模型"的参考设计。

### 1.4 Memory-R1（论文，ACL 2026）
- arXiv 2508.19828（2025-08-27）：Memory Manager（ADD/UPDATE/DELETE/NOOP）+ Answer Agent，PPO/GRPO，只用 152 个 QA 训练；LoCoMo 训练，零样本迁移到 MSC、LongMemEval；主干 LLaMA-3.1-8B、Qwen-2.5-7B（3B-14B）。
- 代码：https://github.com/yansikuan/memory-r1 ，Apache-2.0，★141，最后提交 2026-11-08（clone@f5ca10a）；README 作者为 Yan Sikuan 等，与论文第一作者姓名一致（**据此判断为官方，未单独核实**）。README 声明 LoCoMo 数据为 CC BY-NC 4.0，含 LoCoMo 派生文件仅限非商业。**权重：HF 搜索 "Memory-R1" 无结果，未发现发布权重（未确认）。**
- 判断：论文原型，需自己训练。

### 1.5 Mem-α（wangyu-ustc）
- arXiv 2509.25911；仓库 https://github.com/wangyu-ustc/Mem-alpha ，Apache-2.0 徽章，最后提交 2025-12-25（clone@9c0e1f6）。RL 训练记忆构造（core/episodic/semantic 三类），训练 30k token，称泛化到 400k+。
- 权重：https://huggingface.co/YuWangX/Memalpha-4B （4.02B），**模型卡是空模板、无 license 字段**。2025-09-26 后无更新。
- 判断：原型。

### 1.6 MemAgent（字节 / 清华 SIA）
- https://github.com/BytedTsinghua-SIA/MemAgent ，Apache-2.0，★1118，最后提交 2026-05-12（clone@ef4219b）；权重 RL-MemoryAgent-7B/14B（Apache-2.0，基座 Qwen2.5-7B/14B-Instruct，2025-06-20），vLLM serve 14B 示例用 tensor_parallel_size 2（README）。
- 这是"长文本分段阅读 + 覆写固定长度记忆"的长上下文方案（RL 训练，DAPO 扩展），声称 3.5M token 任务性能损失 <5.5%（README，自报）。**不是跨会话持久记忆库**，与我们无关。

### 1.7 MemT-1.0（MemTensor，2026-10 至 11）——参数/潜在记忆
- HF：MemT-1.0-Nano（基座 Qwen3.6-35B-A3B，Apache-2.0）、Flash（DeepSeek-V4-Flash 基座，288B/17B 激活，MIT）、Pro（Nemotron-3-Ultra 550B 基座，license 标 "other"）。论文 arXiv 2610.26825（2026-10-19）。
- 方法：在模型里加 Native Memory Block（动态局部记忆矩阵 + 可训练 hyper memory），两阶段（继续预训练 + 后训练，34B token）。记忆以潜在状态存在，可 save_state 成 safetensors（模型卡）。
- 需 trust_remote_code、CUDA 13、PyTorch 2.11、transformers 5.12.1（模型卡）；Nano 也是 35B 总参，需大显存（具体数字未确认）。第三方 GGUF 有 Baidu-Agent-Memory/MemT-1.0-Nano-Strata-GGUF（2026-11-25），推理框架支持情况未确认。
- 模型卡自己写：在 11 个记忆基准上"强文本记忆系统整体仍领先"。
- 判断：潜在记忆不可读、不可逐条审核/删除，与我们的"人批准"直接冲突。不适用。

### 1.8 MemoryLLM / M+（wangyu-ustc）
- https://github.com/wangyu-ustc/MemoryLLM ，MIT，最后提交 2025-07-27；权重 YuWangX/memoryllm-8b(-chat)、mplus-8b（Apache-2.0，2024-2025）。内置记忆池的 8B 模型，测试环境 H100-80GB。潜在记忆，同 1.7 的不适用理由；且 2025 年后基本停更。

### 1.9 A-Mem
- https://github.com/WujiangXu/A-mem ，MIT；论文 arXiv 2502.12110。README：该仓库只为复现论文，实际使用请看 A-mem-sys；2026-10 又给出 FlexA-Mem（arXiv 2610.33274，未读正文）。**不是训练模型**（LLM + 提示词的 Zettelkasten 式链接笔记），不在本主题范围。

### 1.10 MIRIX
- https://github.com/Mirix-AI/MIRIX ，Apache-2.0，PyPI mirix 0.1.7；多 agent 六类记忆（Core/Episodic/Semantic/Procedural/Resource/Knowledge Vault），arXiv 2507.07957。**提示词 + 通用 LLM，非训练模型**。README 自报 LoCoMo/LongMemEval-S 对比。已有数据库迁移需手动（README），说明版本仍早期。

### 1.11 MemOS（MemTensor）
- https://github.com/MemTensor/MemOS ，Apache-2.0，★12589，PyPI MemoryOS 2.0.33，clone@3a16e5f（2026-11-09）。Memory OS：统一 add/search/edit/delete、MemCube 多库隔离、MemScheduler 异步、Memory Feedback（自然语言纠正）。自托管需 Neo4j + Qdrant（README）。
- 自报：LoCoMo 88.83、LongMemEval 89.20，用自家 OmniMemEval 评（README）。
- 框架本身用通用 LLM（环境变量 MEMREADER_GENERAL_MODEL 等）；其"训练模型"路线是 1.7 的 MemT-1.0 和 1.2 的 MemReader（后者来自 IAAR-Shanghai，模型卡称"为 MemOS 集成设计"）。无原生人工审批（在 docs 中搜 approval/pending 仅命中 scheduler 状态和 dream.md，未细读）。

### 1.12 Supermemory
- https://github.com/supermemoryai/supermemory ，MIT，clone@df8f44b（2026-12-06）。README 称 LongMemEval/LoCoMo/ConvoMem #1（自报），并提供自己的 MemoryBench。支持 Ollama（gpt-oss:20b）离线文本记忆；自托管详情分 local/Enterprise（未细读）。
- 文档 apps/docs/overview/comparison.mdx:157 说"我们自建基础设施（a post-trained model 等）"。**训练模型细节、权重、HF 页面均未找到；视为闭源/未确认**。

### 1.13 OpenViking（volcengine / 字节）——用户提到的那个
- https://github.com/volcengine/OpenViking ，**核心 AGPL-3.0**（LICENSING.md：openviking/、openviking_gateway/、openviking_cli/、frontend、VikingBot 等为 AGPL；sdk/、crates/ov_cli、examples、agent-plugins 为 Apache-2.0），★43282，最后推送 2026-12-07（clone@c1e1c88）。
- **不是训练模型方案**：README 称"model provider with an embedding model and a VLM"，评测用 Doubao 2.0 Pro + Doubao-embedding-vision，init 支持 Volcengine/OpenAI/Kimi/GLM/本地 Ollama。
- 记忆形态：viking:// 虚拟文件系统，L0/L1/L2 三层摘要，会话 commit 后抽取为可读可改的 Markdown 记忆；后台任务写 memory_diff.json 用于审计/回看（docs/en/concepts/08-session.md:163）。多租户/账号隔离与 ACL（docs/en/concepts/11-multi-tenant.md）。
- 评测：LoCoMo 24.20%→82.08%（OpenClaw），57.21%→80.32%（Claude Code）等，均是 OpenViking 自己的 benchmark 报告（README Benchmark 小节），自报。
- 审批：没看到 pending/approve 的记忆审批；"可 inspect 和 edit"是事后编辑。
- 对我们：许可证（AGPL）会传染到网络服务形态的组合；如果自己的项目不打算 AGPL，要么只用 Apache-2.0 的 SDK 连一个独立运行的服务（合规要自己判断，**未确认**法律结论）。

## 2. 汇总表

| 项目 | 训练模型/权重 | 许可证 | 大小 | 训练 | 本地推理 | 配套框架 | 评测（自报？） | 对我们 |
|---|---|---|---|---|---|---|---|---|
| Hindsight hs-decide/rerank/embed | 有，HF 开放 | Apache/MIT；框架 MIT | 0.8B/114M/112M | 未披露 | vLLM/MLX/Transformers，CPU 可 | 生产级，活跃，PG | 自家 benchmark，LongMemEval 部分称外部复现 | 可选，唯一贴近 |
| MemReader-4B | 有 | Apache-2.0 | 4.4B | SFT+GRPO | vLLM/SGLang | 官方仓库未确认 | 自报，论文未发表 | 观察 |
| mem-agent | 有 | HF 未标注 | 4.0B | GSPO | MLX/GGUF(第三方) | 一年未更新 | 自建小基准 | 参考设计 |
| Memory-R1 | 未发现 | 代码 Apache-2.0 | 7-8B | PPO/GRPO | - | 研究代码 | 论文，LoCoMo 数据非商用 | 原型 |
| Mem-α | 有，无模型卡 | 未标注 | 4.0B | RL | - | 研究代码 | 论文 | 原型 |
| MemAgent | 有 | Apache-2.0 | 7B/14B | RL | vLLM | 研究代码 | 长上下文 QA | 不相关 |
| MemT-1.0 | 有 | Apache/MIT/other | 36B-554B | 预训练+后训练 | 需大显存、custom code | 无 | 自报，文字记忆系统整体仍领先 | 不适用 |
| MemoryLLM/M+ | 有 | Apache-2.0 | 8B | 预训练 | H100 级 | 研究代码，停更 | 论文 | 不适用 |
| OpenViking | 无 | AGPL-3.0 核心 | - | 无 | 需 VLM+embedding | 活跃，生产向 | 自报 | 非本主题；注意 AGPL |
| MemOS | 间接（MemT/MemReader） | Apache-2.0 | - | - | Neo4j+Qdrant | 活跃 | 自家 OmniMemEval | 已有调研，不展开 |
| Supermemory | 称有，未见权重 | MIT 仓库 | 未确认 | 未确认 | Ollama(文本) | 活跃 | 自报 #1 | 未确认 |
| MIRIX / A-Mem | 无 | Apache / MIT | - | - | - | - | 自报 | 非本主题 |

## 3. 针对"数据 agent 记业务规则/坑/口径"的判断

- 真正可用：**Hindsight**（含可选 hs-* 模型）。理由：生产级框架、MIT、活跃、bank 隔离、清空 API、DeepSeek/Anthropic 可配、Memory Defense 可挡密钥。要接受：自己跑 PG+服务，审批自己做，决策模型对小规模收益有限。接入方式建议：我们的 UI 批准后再 retain；每个 DB 连接一个 bank；评测每题新 bank。
- 可观察、暂不接：MemReader-4B（官方集成与论文未出）。若后续出了正式论文和仓库，可作为"抽取/去重"的本地替代。
- 只是论文原型或不对口：Memory-R1、Mem-α（权重/许可证缺失）、MemAgent（长上下文）、MemT-1.0 与 MemoryLLM/M+（潜在记忆，不可审、不可逐条删）、mem-agent（停滞，许可证空）。
- 一个更关键的推断：我们的记忆是低频、短文本、需人批准的"规则条目"，瓶颈在**批准流程与条目质量**，不是抽取/召回模型的精度；训练模型方案解决的是对话流自动抽取与长历史召回，两者错位。**这是推断**，若要验证需拿真实 DB 规则样本做 recall 对比。

## 4. 未确认清单
- hs-decide-1-flash 的训练方法、数据；显存实测。
- MemReader 官方仓库与论文；MIRIX/Mem-α/MemReader 的 GitHub 星数（GitHub 匿名 API 限流后未补）。
- Supermemory 自研模型的权重/细节；OpenViking 是否有记忆审批；MemOS dream/feedback 的审批语义；AGPL 对我们的具体影响。
- 2026 年其它小模型（DeltaMem 2604.08756、HAGE 2605.10268、Mem-∞ 2612.05645 等）只看到了标题，未读，不下结论。
- 所有基准分数均为各方自报，没有独立第三方复现的一手证据（Hindsight 的"外部复现"仅是其自述）。


---

## 附录 C：2026 选型扫描（子 agent 原始笔记）

# Agent memory 组件选型扫描（landscape-2026）

调研日期 2026-12-06/07。来源：本地 clone 在 <scratchpad>/memresearch/<name>（--depth 1，只读，未执行代码）；GitHub API（license/pushed_at）；官方文档；arXiv 摘要页。标"未确认"=没读到一手证据。

## 0. 先说结论

1. 核对的所有方案里，没有一个原生带"agent 提议 → 人批准 → 才生效"的 pending 队列（在 README/docs 里 grep approve/pending/review 均无相关功能；Hindsight 的 pending 只指后台任务状态）。人审核必须放在我们应用层：agent 提议 → 我们的界面批准 → 才调用组件的写入接口。所以选型重点是：写入 API 干净、按作用域隔离、能整库清空、依赖轻。
2. 写入多经 LLM 抽取（Hindsight retain、EverOS add、MemOS add、MemMachine add 均是），所以"人批准的文本"和最终入库的事实可能不同。是否有绕过抽取的原样写入接口：多数 未确认（EverOS 的 MCP 有 add_memory，docs/mcp.md:60）。
3. Benchmark 绝大多数是厂商自报，且 LoCoMo 本身有问题（见 §3）。不要用榜单分数选型，用我们自己的评测（每题清空）定。
4. DeepSeek：DeepSeek 无 embedding 端点（Hindsight docs/developer/installation.md:388 明说）。凡需要 embedding 的，要本地模型（Hindsight 默认 local BAAI/bge-small-en-v1.5）或另配 embedding 服务。

## 1. 之前查过的，仅记 2026 年变化

- Redis agent-memory-server：仓库 README 开头写明已弃用，V0/ 仅供研究，新项目用 Redis Agent Memory（Redis Iris，托管/自管 K8s）。最后版本 0.15.2。出处：redis/agent-memory-server@843d207 README.md:3-5, 70-ish。→ 排除。
- Graphiti 33k 星、mem0 70k 星、cognee 33k 星、Letta 25.6k、LangMem（pushed 2026-11-16）仍活跃（GitHub API pushed_at），未深挖。
- Vectorize 改名 Hindsight AI，仓库迁到 github.com/hindsightai/hindsight（README.md 顶部公告）。
- OpenMemory(CaviraOSS) 现名 LongMemory（API 重定向显示 CaviraOSS/LongMemory；README 为 TypeScript 引擎）。

## 2. 逐个方案

字段：许可证 / 最近提交·版本 / 部署依赖 / 写入 / 人审 / 隔离 / 清空 / 接入 / benchmark

### Hindsight（hindsightai/hindsight，原 vectorize-io）
- 许可证 MIT（LICENSE；GitHub API）。最近提交 2026-12-06（clone 75a7b99）；PyPI hindsight-api 1.3.1，2026-12-02 上传（pypi.org/pypi/hindsight-api/json）。
- 依赖：需要一个 LLM（HINDSIGHT_API_LLM_PROVIDER，含 deepseek、anthropic、任意 OpenAI 兼容；README.md:Quick Start；docs/developer/models.mdx:174 DeepSeek 段）。存储：Docker 内置嵌入式 Postgres(pg0)，或外部 PostgreSQL。embedding 默认 local（BAAI/bge-small-en-v1.5，configuration.mdx:914-918），可换外部；slim 包可不带本地模型。
- 写入：retain(bank_id, content, context, timestamp)，LLM 抽取事实/实体/时间（README.md Retain 段）。另有 documents 接口、tags。
- 人审：无队列（未确认有任何审批功能）。有 Memory Defense（每 bank 可配的 45 条正则密钥/PII 脱敏或拦截，docs/developer/memory-defense/index.md）。
- 隔离：bank（memory bank）；每 bank 一个 MCP 端点 /mcp/{bank_id}/；租户扩展可按 PostgreSQL schema 隔离（extensions.md:11,32）。→ 一个数据库连接 = 一个 bank，天然对应。
- 清空：delete_bank（mcp-server.md:674 "Permanently delete a memory bank and all its data"）；SDK embedded.banks.delete（sdks/hindsight-all.md:115）；整库 export/import（admin-cli.md:527）。
- 接入：Python 客户端 hindsight-client、嵌入式 hindsight-all（进程内起服务）、REST、内置 MCP、litellm wrapper。
- Benchmark：论文 arXiv:2512.12818（2025-12-14）摘要：20B 开源模型下 LongMemEval/LoCoMo 总体 39%→83.6%；放大后 LongMemEval 91.4%、LoCoMo 89.61%。README 称由 Virginia Tech 和 Washington Post 合作者独立复现，其他系统分数为厂商自报（README.md:Memory Performance）——复现方是合作者，非完全独立；我没找到第三方独立复现（WebSearch 也未找到）。评测库：hindsight-system-evals/，benchmarks.hindsight.ai（未打开）。
- 风险：MIT 且维护最活跃；功能面很大（mental models、reflect、observation），我们只用 retain/recall 会有一堆用不到的东西；服务较重（Postgres + 本地 embedding/reranker 模型下载）。

### EverOS（EverMind-AI/EverOS，v1.8.0，2026-12-07 提交）
- 许可证 Apache-2.0。依赖：Python 3.12+，Markdown + SQLite + LanceDB，本地优先，不要 Mongo/ES/Redis（README Why EverOS）。必须一个 [llm] 抽取模型（OpenAI 兼容 base_url，README Quick Start 例用 OpenRouter）；仅配 llm 时只支持 keyword 搜索；加 [embedding] 才有向量/混合检索、reflection；加 [rerank] 才有 agentic search（README "What works with one key"）。README 推荐的 decider 模型之一是 deepseek/deepseek-v4-flash。
- 写入：POST /api/v2/memory/add（messages）+ flush；Markdown 是真相源，可直接编辑 .md，watcher 同步（README；docs/overview.md:33-34）。
- 人审：无队列；但真相源是 Markdown 文件，天然可 git diff/审查（推断，非其功能）。
- 隔离：user_id / agent_id / app_id / project_id / session_id（README Why EverOS）。
- 清空：POST /api/v2/memory/purge（space/app/project，不可逆，nonce 二次确认，docs/api.md:1639-1653）；/delete、/delete_by_ids；或直接换一个 memory root 目录（--root）。评测每题清空最简单：每题新 root。
- 接入：Python 库 + HTTP 服务；官方 everos-mcp（PyPI，7 个工具：get_profile/add_memory/search_memory/list_memories/record_trajectory/recall_agent_experience/forget_session，docs/mcp.md）。
- Benchmark（厂商自报，README）：LoCoMo 94.61%（用 LoCoMo audit 修正答案重判）、LongMemEval 94.00%、EverMemBench 66.67%。可复现说明 benchmarks/README.md（未跑）。搜索结果提到 LoCoMo audit 指出过 EverMemOS 部分分数超过类别上限（二手，未核实）。
- 风险：1.x 版本新，API 有 v1/v2 迁移；仓库来自 EverMemOS 改名（未确认）；版本迭代快；LLM 抽取质量取决于模型，用 DeepSeek 抽取效果未确认。

### MemMachine（MemMachine/MemMachine，2026-12-04 提交）
- Apache-2.0。依赖：Neo4j（episodic 图）+ PostgreSQL（profile）；向量可选 qdrant/milvus/sqlite-vec（docs/install_guide/configure_wizard.mdx:23）；LLM 任意（OpenAI/Anthropic/Bedrock/Ollama，README Key Features）。DeepSeek 专项：未确认（OpenAI 兼容应可）。
- 写入 memory.add；隔离 org_id/project_id/group_id/agent_id/user_id/session_id（README 示例）；删除：delete_project、delete_memory（server tests test_router.py:319、test_mcp.py:314），partition registry unregister。
- 接入：memmachine-client（PyPI）、REST、原生 MCP（stdio/http）、LangGraph/CrewAI 等。人审：无。
- Benchmark：README 没给数字；evaluation/ 目录存在（未读）。→ 未确认。
- 风险：要起 Neo4j+Postgres，对"自托管、开箱即用"偏重。

### MemOS（MemTensor/MemOS，v2.0.36，Apache-2.0，2026-11-09 release；pushed 2026-12-07）
- 自托管 = docker compose：API + Neo4j + Qdrant（README Self-Host）；Local Plugin 版（DeepSeek Harness/Hermes/OpenClaw）仅 SQLite 但是插件形态，不是库。pyproject 声明 LLM 工厂含 deepseek（AGENTS.md:85）。
- 隔离：user_id + mem_cube（"memory cube"，可组合/隔离，README Key Features）；清空：delete_memory、MCP delete_all_memories(cube_id)（src/memos/api/mcp_serve.py:421）；有 MCP 服务。有 "Memory Feedback & Correction"（自然语言纠正已有记忆）。人审：无。
- Benchmark（自报）：LoCoMo 88.83、LongMemEval 89.20（README Performance，来自自家 OmniMemEval）。
- 风险：中国团队、文档中英混杂；栈重（Neo4j+Qdrant）；版本迭代极快（2.0.36）。

### memU（NevaMind-AI/memU，v0.11.0-beta.3，2026-12-01）
- 定位已转为"个人跨 agent LLM wiki / 编码 agent 技能提取"，快速开始走 memu.so 云；自托管需 embedding key（README Self-hosted）。license：README 与 LICENSE.txt 为 Apache-2.0，GitHub API 报 NOASSERTION。beta。→ 不契合（个人记忆、云优先），排除。

### Memori（MemoriLabs/Memori，v3.3.7，最后提交 2026-09-17）
- Apache-2.0 文本（GitHub 报 NOASSERTION）。主路径是云（需要 MEMORI_API_KEY，README Quickstart）；另有 memori-byodb 文档：自带数据库（SQLite/PostgreSQL/MySQL/Mongo 等）和 OpenAI 兼容 base_url（含 DeepSeek，docs/memori-byodb/index.mdx:20,33）。方式是 wrap LLM client 自动记忆，与"agent 提议+人批准"的显式流不贴。自 9 月无提交，活跃度下降。→ 不推荐。

### Supermemory（supermemoryai/supermemory，MIT，2026-12-06 提交）
- 仓库里 SDK、插件、MCP、app 是 MIT；但自托管服务端是闭源二进制："the downloadable self-hosted server binary is built from a separate, non-public codebase"，免费 lite 许可限 10,000 文档（supermemory.ai/docs/self-hosting/overview）。本地 embedding 默认 bge-base，模型可 OpenAI 兼容端点。旧 v3/v4 API 与 containerTag 2026-12-31 停用（README.md:312）。→ 不满足"开源自托管"，排除。

### LongMemory（原 OpenMemory，CaviraOSS，Apache-2.0，2026-12-05）
- TypeScript 引擎（npm longmemory），SQLite，另有 PyPI longmemory-sdk 调自托管服务（README.md:20,97）。自称"governed project memory"，但我 grep approve/pending 未见审批流（README/docs）。Python 项目通过 HTTP/MCP 接入可行，但是 Node 服务。benchmark 目录存在（未读）→ 未确认。备选，不入前列。

### mcp-memory-service（doobidoo，Apache-2.0，v13.2.2，2026-12-06）
- REST + MCP + OAuth + 知识图谱，ONNX 本地 embedding（README），X-Agent-ID 标签式隔离（标签而非硬隔离）。面向 coding agent 共享记忆，单人维护项目（AUTHORSHIP.md 存在，推断）。人审：无。清空/benchmark：未确认。备选。

### memsearch（zilliztech，MIT，v0.4.27，2026-12-03）
- Markdown 为真相源 + Milvus 影子索引，面向 coding agent 插件，也有 CLI 与 Python API（README）。embedding 必需（具体 provider 未确认）。适合"文件即记忆、人可审"的轻方案，但不是 LLM 抽取型，偏检索。备选兜底。

### Second-Me（mindverse，Apache-2.0）
- 最后推送 2025-09-30，是训练个人模型的项目，非 agent memory 组件。排除。

### Mastra memory
- TypeScript 框架（license 在 GitHub 报 NOASSERTION，需看 LICENSE，未核实）。memory 含 message history、Observational Memory、working memory、semantic recall（mastra.ai/docs/memory/overview）。我们是 Python，不适用。排除。

### LangGraph long-term memory / LangMem
- LangMem MIT，2026-11-16 有推送（GitHub API）；依赖 LangGraph store，之前已查，不重复。

### 云服务（不可自托管，不满足约束，仅记录）
- AWS AgentCore Memory：全托管，short-term events + long-term（docs.aws.amazon.com/bedrock-agentcore/latest/devguide/memory.html）。
- Google Vertex AI Memory Bank：全托管，按 scope 隔离（WebSearch 摘要里的官方页面描述；我直接抓取的 URL 404，细节未确认）。
- OpenAI：未找到官方 API 级"memory 组件"。Agents SDK 的 Sessions 只管短期历史，沙箱 memory 为 beta（均为第三方文章转述，未读官方原文，未确认）。官方 cookbook 有 state-based notes 做法（developers.openai.com/cookbook/examples/agents_sdk/context_personalization，仅见标题）。
- Redis Agent Memory（Iris）：托管/自管 K8s，非开源仓库。

### OpenViking（volcengine/OpenViking）
- 本次另有 agent 专门调研（目录 <scratchpad>/memresearch/openviking 已存在），此处不重复；GitHub API 请求当时超时，未核实。

## 3. 评测与对比（一手优先）
- LongMemEval：arXiv:2410.10813（ICLR 2025），500 题，五项能力；商用助手与长上下文 LLM 在持续对话上掉约 30%。
- Hindsight 论文 arXiv:2512.12818（见上）。
- LoCoMo 审计：dial481/locomo-audit（GitHub，非同行评审但可复现）：1540 题中 99 题（6.4%）金标答案有误，上限 93.57%；LLM 评委会接受 62.81% 故意含糊的错答（WebSearch 摘要，我未打开仓库核实）。EverOS README 自己也说对这 99 题用修正答案重判。含义：LoCoMo 90%+ 的差异基本是噪声/评委宽松。
- 厂商榜：Mem0 自报 LoCoMo 92.5、LongMemEval 94.4；一篇 DEV 博客称 Mem0 开源版独立测得 LongMemEval 32.4%（方法未验证，仅线索）。H-Mem（arXiv:2605.15701）在统一 embedding/reranker/评委下重跑基线，结论 Zep 在其配置下高于 Mem0（来自搜索摘要，未读全文）。
- Redis 的 agent-memory-benchmark（redis/agent-memory-server 仓库内）是跨 provider 共用回答模型的 LongMemEval 框架，可参考做我们自己的对比（未运行）。
- 结论：没有找到可信的第三方统一横评涵盖上述全部系统；建议用我们自己的评测集（每题清空）做 A/B。

## 4. 短名单（自托管、按连接隔离、人批准、每题清空、DeepSeek 兼容）

约束满足度（人批准一律需我们应用层实现，所以不作区分）：

1. Hindsight（首选）。理由：MIT；bank 与"按连接隔离"一一对应；delete_bank / 嵌入式服务便于每题清空；官方支持 deepseek 作为抽取 LLM 且文档直面 DeepSeek 无 embedding 的问题（默认本地 embedding）；内置 per-bank MCP + Python 客户端；论文+自家评测库公开。风险：重（Postgres、本地模型下载、大量用不到的功能）；retain 会经 LLM 重写文本；复现方非完全独立；公司刚改名，治理变化未确认。
2. EverOS。理由：Apache-2.0；Markdown + SQLite + LanceDB，不要外部服务；project_id 隔离；purge 或换 root 目录清空最简单；Markdown 真相源便于人工检查；官方 MCP；README 点名 deepseek 作 decider。风险：版本新（1.x，v1→v2 API 迁移）；embedding/rerank 需另配（DeepSeek 无）；抽取质量在 DeepSeek 上未验证；benchmark 自报且受 LoCoMo 缺陷影响。
3. MemMachine。理由：Apache-2.0；org/project/user 层级隔离与 delete_project；Python 客户端 + 原生 MCP；LLM 无关。风险：Neo4j + Postgres 两个服务；无公开 benchmark 数字（未确认）；DeepSeek 兼容未确认。
4. MemOS。理由：Apache-2.0；mem_cube 隔离、delete_all、MCP、deepseek LLM 工厂。风险：Neo4j + Qdrant，最重；迭代快；自报 benchmark 来自自家 OmniMemEval。
5. memsearch（兜底，文件型）。理由：MIT；Markdown 真相源，人审最直观，清空=删目录+索引；轻。风险：偏检索，没有 LLM 抽取与整合；embedding provider 需确认；主要面向 coding agent 插件。

排除：Redis AMS（弃用）、Supermemory（服务端闭源）、memU（云优先、beta）、Memori（云优先、9 月后无提交）、Second-Me（无关）、Mastra（TS）、各云托管服务（不可自托管）。

## 5. 建议的下一步验证（均为未做）
- 用同一小评测集（我们的数据库问答，每题清空）对 Hindsight / EverOS 各跑一遍：DeepSeek 抽取 + 本地 embedding，比较"批准后的记忆文本与入库事实的偏差"和延迟。
- 确认两者是否有原样写入（跳过 LLM 抽取）的接口，这决定"人批准的文本=入库文本"能否成立。
- 若两者都不能原样写入，再评估只用 Markdown 文件（memsearch 或我们自己的薄存储）作为"批准后写入"层。
