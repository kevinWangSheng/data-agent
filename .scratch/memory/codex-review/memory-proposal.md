# 待审方案：data-agent 的 Memory 写入设计

你是只读审查者（不改文件）。仓库：/Users/shenghuikevin/dev/AI/data-agent。先读 AGENTS.md、docs/research/2026-12-06-memory-upstream-and-components.md、docs/research/2026-12-07-auto-memory-spike.md，以及下文提到的代码（src/data_agent/agent.py 的 sdk_env 与 build_options、src/data_agent/workspace_guard.py、src/data_agent/mcp_server.py、src/data_agent/settings/）。

## 背景（已定或已实测）
- 项目是求职作品集的通用 data agent；agent 用 claude-agent-sdk 0.2.187（内置 Claude Code CLI 2.1.330），模型走 DeepSeek。
- 方向：读取侧直接用 CLI 自带的 auto memory（实测：DeepSeek 下默认开；--settings 的 autoMemoryDirectory 可指定目录、只读指定目录；CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 能关；注入的是 MEMORY.md 全文，上限约 200 行/25KB，放在第一条 user 消息的 system-reminder 里）。产品用自写系统提示词，没有 CLI 的写入规则；workspace_guard 拒绝 agent 读写记忆目录。
- 不自研存储/注入；不接 OpenViking/mem0；不做"开关 Memory 的榜单对比"。评测里 Memory 一律关。
- 记忆会注入之后所有对话（带"MUST follow"措辞），所以写入要经人批准（防 Slack 等入口的人写入错误口径或恶意指令）。

## 方案
1. 触发：门槛高，多数运行不提；每次运行最多 3 条；只在答完后提（先验证再提议）。要提：用户纠正或明说的规则；agent 花力气查清、可复用、有数据证实的非显然事实（如 orders.status=3 表示已退款；customers 的 email 有重复，join 用 customer_id）。不提：具体结果和数字、一次性细节、未证实的猜测、schema/dbt 描述/文档里已有的、个人信息和密钥。
2. 工具（MCP）remember(source, kind, text, evidence, replaces?)：source 必须是本次运行用到的连接之一；kind ∈ definition | table | pitfall | preference；text 一句自足的话 ≤300 字；evidence 给批准人看、不进记忆；replaces 指向被替换的已有条目 id。系统自动记：运行 id、提议人身份（网页/Slack）、时间。
3. 去重和冲突：agent 已看到注入的 MEMORY.md，规则要求不重复提；矛盾时用 replaces；服务端做完全重复的去重。
4. 落地：设置库（sqlite）一张表是唯一事实来源，状态 待批准/生效/拒绝/删除；MEMORY.md 由我们的代码按连接生成，只含生效条目，一行一条（"- [definition] revenue 指扣除退款后的净额 (m12)"）；批准/删除/编辑后重写；只有我们的代码写这个文件（无并发写冲突）；不建正文文件（agent 读不了记忆目录，CLI 只注入 MEMORY.md）。容量约 80–100 条/连接，满了由管理员合并删除。
5. 读到后的用法（提示词）：记忆是参考，数据优先；数据与记忆矛盾时在答案里说明并用 replaces 提修正。
6. 规则放提示词的一小节或 sql-workflow Skill 的一步。
7. 不做后台 LLM 抽取（nao 那种每轮再调一次模型）。
8. 验证：单元测试（参数校验、只有生效条目进 MEMORY.md、删除后重写、guard 没被放宽）；真实模型端到端（对话 1 用户说口径 → 待批准 → 接口批准 → 对话 2 用上；未批准不注入；普通问数运行不产生提议）；评测（init 事件无 memory_paths、不注册 remember）。

还没谈、不在本次审查范围但可以指出冲突：D2 作用域（一次对话可能多个数据源；按连接/工作区/部署）、D4 谁能批准删除、D5 哪些入口开、D6 评测关闭方式。

## 请你回答
逐条找问题：对照实测笔记和代码，有没有事实错误、做不到的地方（引用 文件:行）、安全漏洞（例如通过 evidence/text 的注入、跨连接泄漏、批准人看到的内容不足以判断）、遗漏的失败情况（MEMORY.md 超限截断、连接改名/删除、多个服务进程、git 来源或只读卷、对话中途批准）、过度设计或更简单的替代。每条给：严重程度（高/中/低）、问题、建议改法。最后给结论：可以按此写 spec / 改完这几条后可以 / 方向有问题。用中文。
