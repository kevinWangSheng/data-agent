# 第 2 轮：对你第 1 轮意见的回复，加 D2/D4/D5/D6 提案

仓库 /Users/shenghuikevin/dev/AI/data-agent，只读。原方案见 /private/tmp/claude-501/s/980553057339/scratchpad/memory-proposal.md，你上一轮的意见附在最后。约束：项目要求"每个新增控制都要有具体理由，不过度设计"；求职作品集，单人维护。

## 对你 14 条的处理
1 采纳：Memory 只在 Docker 沙箱下可开（local 沙箱下强制关，启动时报清楚）；设置库和记忆快照目录都在 workspace、docs、插件目录、沙箱挂载之外。测试覆盖：沙箱 local + memory 开 → 拒绝启动。
2 采纳，收窄：evidence 改为引用本次运行的消息 id 或 tool_use id（至少一个），服务端校验归属本运行；审批页显示被引用的用户原话或 SQL 及结果节选，并标"用户声明"或"数据查询"；另附一句模型说明。全部按纯文本展示。不做"已验证"标记。
3 采纳"每次运行生成快照"：MEMORY.md 由服务端在运行开始时，从本次运行获准挂载的连接（不是"实际查过的"）的生效条目生成，按连接分节、带连接名。remember 的 source 必须是获准挂载的连接，replaces 必须同连接。
4 采纳：随 3 解决。SQLite 唯一权威；快照放运行目录、原子写；生成失败 → 本次运行不带 Memory（不回退旧文件），记一条事件。
5 采纳，简化：批准在一个事务里检查"建议仍待批准、被替换条目仍生效且同连接"，否则返回冲突。不做多版本：管理员"编辑"= 直接以管理员身份新建一条替换旧条（记前后内容、人、时间）。
6 采纳：按渲染后的 UTF-8 字节限额。每条 text ≤ 200 字符、不允许换行和控制字符；每个连接渲染后 ≤ 6 KB，超了批准失败；一次运行合并后 > 24 KB（挂了很多连接时）→ 按连接顺序截掉后面的连接并记事件（不静默）。
7 采纳：契约写"变更影响之后新建的对话；已有对话（含 --resume 的后续轮次）不保证更新"。验收测新对话；恢复会话的行为实测后写进文档，不作为承诺。
8 采纳最小版：连接名就是身份；改名即新连接，旧条目在设置页显示为"孤儿"可删；目录名由服务端生成（哈希），不拼连接名。
9 采纳：记录 运行发起人（来自认证入口）+ 被引用消息的发送人；本地或令牌模式显示为"本地/令牌"。
10 采纳：kind 分两类语义。definition / preference 是口径，只能来自用户声明；数据与口径不符时 agent 在答案里说明或澄清，不提替换。table / pitfall 是事实，须带数据查询引用、写明表和条件；被数据反例推翻时提替换。
11 采纳：规则写进系统提示词的一节和 remember 的工具说明（不放 Skill）；要求"在最终回答前提议，最终消息仍完整回答问题"。
12 采纳：服务端按 run id 限 3 条；同 (连接, kind, 规范化文本) 与待批准或生效条目重复 → 返回已有条目、不占额度；被拒绝或删除过的可以再提，审批页标"曾被拒绝/删除"。运行以错误、取消、超时结束 → 它的建议作废不进队列。
13 采纳：version 事件记 memory 开关（来自可信配置）；评测验收在默认记忆目录预置独特暗号，确认评测运行答不出、未注册 remember。
14 采纳：存服务端持久目录（[server].db_path 的设置库）；data-agent run 不提议（见 D5）。

## D2 作用域
按连接存，整个部署（组织）共用：同一连接的记忆对所有工作区、频道一样。理由：记的是数据的口径和事实，属于数据源，不属于提问的人。个人记忆（nao 那种）进后续清单。

## D4 谁能看、谁能批
查看：所有登录的人（透明：知道 agent 被告知了什么）。批准、拒绝、删除、编辑：组织管理员（[server].org_admins、管理令牌；本地模式就是本人）。理由：连接的记忆影响全组织，对应现有 S1 表里 org 层的权限（src/data_agent/settings/access.py）。Slack 里批准进后续清单，这次只做网页设置页。

## D5 入口
开：data-agent web 的网页对话和 IM（Slack）对话，且必须是 Docker 沙箱。关：data-agent run 单次运行、所有评测入口。用一个部署级配置键 memory.enabled（默认 false，产品部署示例里打开），频道不能覆盖。

## D6 评测
统一由 memory 开关控制三件事：读取（关时 sdk_env 设 CLAUDE_CODE_DISABLE_AUTO_MEMORY=1）、remember 工具注册、提示词那一节。默认关，评测 profile 不打开。验收见上 13。DEB、DAB、LSB 已有分数：关之前记忆目录本来就空，行为不变，不重跑。

## 请你回答
逐条说同意/不同意（不同意给理由和更简单的替代）；指出我的处理里新引入的问题或事实错误（引用 文件:行）；D2/D4/D5/D6 是否有冲突或漏项。最后一句结论：可以写 spec / 还有哪几条要改。用中文，简短。

---
## 你第 1 轮的意见
**结论：改完下面这些条款后可以写 spec，方向没有问题。** 沿用 CLI 注入、SQLite 保存审批状态、不加检索服务和后台抽取，适合目前规模。主要缺口在审批边界、文件发布一致性和会话生命周期。

本次只读核对了指定笔记及代码，没有修改文件、重跑模型。以下“实测”指已有笔记记录；未测行为单独标明。

1. **高｜“guard 拒绝记忆目录”不能推出“agent 无法绕过审批”。**

   `workspace_guard` 只检查文件工具，写入规则只是限制在 workspace 内；`LocalSandbox` 则直接在宿主机执行命令。笔记已经记录模型通过 `sandbox_exec` 写入记忆目录。这是已有旁路，不是假设。见 [workspace_guard.py:381](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/workspace_guard.py:381)、[sandbox.py:253](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/sandbox.py:253)、[实测笔记:180](/Users/shenghuikevin/dev/AI/data-agent/docs/research/2026-12-07-auto-memory-spike.md:180)。

   **建议：**把“审批保护成立”的部署条件写进 spec：SQLite、记忆目录均在 workspace、docs、插件目录及沙箱挂载范围之外；不可信入口使用隔离沙箱。本地 shell 与服务同权限时，不能承诺审批不可绕过。测试要覆盖 SQLite 和文件两条旁路，不能只检查 guard 没放宽。D5 可以后定，但这个前提不能省。

2. **高｜`evidence` 是模型陈述，不是已经核验的证据；批准人目前缺少判断依据。**

   一段“已查 SQL，确认如此”的文字可以编造，也可以把数据库行里的恶意指令包装成用户规则。`evidence` 不进记忆，并不解决审批误导。现有事件已有 `tool_use_id`、工具输入和结果，可用于追溯，见 [agent.py:2888](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/agent.py:2888)。

   **建议：**保留简短解释，同时绑定本次运行的消息或工具调用引用，由服务端校验引用归属。审批页显示：完整最终文本、连接、原始用户纠正或查询证据、验证时间、被替换条目的前后差异。用户声明与数据验证要分别标识。证据不足的建议可以待审，但不能标为“已验证”。

   `text/evidence` 均按不可信文本展示，禁止原始 HTML、自动加载外链图片；限制长度并处理控制字符。明确不接受修改权限、泄露数据、忽略安全规则之类的记忆。**格式转义只能防展示问题，不能消除语义上的提示注入。**

3. **高｜按连接写文件与多数据源对话之间，缺少读取和信息传播契约。**

   现有服务支持多个命名数据库，而已测的 `autoMemoryDirectory` 是一个目录；“每连接一个文件”没有说明一次会话怎样读多个文件。工具验证 `source` 在本次连接集合内，也不能阻止模型把 B 的事实写进 A，随后向只能访问 A 的人传播。见 [mcp_server.py:313](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/mcp_server.py:313)、[实测笔记:98](/Users/shenghuikevin/dev/AI/data-agent/docs/research/2026-12-07-auto-memory-spike.md:98)。

   **建议：**这是 D2 对当前方案的实际阻塞点。最小版本可以先只支持单连接 Memory；若支持多连接，需要由服务端根据运行权限生成带连接标识的合并快照，并检查证据来源是否允许进入目标连接。`replaces` 也必须同作用域。不能让模型选择目录或任意条目归属。

   另外，“本次用到”要明确是**本次获准挂载**还是**实际查询过**；后者会误伤“用户直接声明口径、无需查询”的场景。

4. **高｜“只有我们的代码写文件，所以没有并发冲突”不成立。**

   设置库明确支持多线程、多进程，通过 `BEGIN IMMEDIATE` 串行数据库写入；这不保护事务外的文件重写。两个服务可以分别读取新旧快照，最后由旧快照覆盖新文件。数据库提交后进程崩溃，也会留下过期文件；反过来先写文件，数据库回滚，则可能注入未生效内容。见 [store.py:18](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/settings/store.py:18)、[store.py:278](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/settings/store.py:278)。

   **建议：**明确 SQLite 是唯一权威，文件是可重建的派生产物。最简单的替代是**每次运行启动时，从一致的数据库快照生成该运行专用 MEMORY.md**，再交给 CLI；这样无需多个服务维护同一个可变文件。文件仍须原子替换，生成失败不能回退到旧目录。

   若坚持共享文件，则必须补跨进程串行发布、版本校验、失败恢复；仅用临时文件加 rename 只能防半写，不能防旧版本覆盖。

5. **高｜`replaces` 和“编辑后重写”缺少审批版本约束。**

   例如两个建议同时替换 m12，先后批准后可能出现两个相互矛盾的生效条目；批准人打开页面后文本被修改，也可能批准了自己没看过的版本。当前设置存储不负责权限判断，权限在上层检查，因此新增表不会自动获得审批保护。见 [store.py:22](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/settings/store.py:22)、[access.py:107](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/settings/access.py:107)。

   **建议：**批准操作绑定建议版本及被替换条目版本，在一个事务里验证“建议仍待批准、目标仍生效且同作用域”，再使旧条目失效、新条目生效；版本变化返回冲突。待批准或被拒绝的替换不能影响旧条目。

   生效条目的编辑同样属于发布操作，必须经有权者确认，并记录前后内容、批准人和时间。D4 的具体角色可以后定，但所有改变生效内容的入口必须走同一审批边界。

6. **中｜“80–100 条、每条 ≤300 字”无法保证不截断。**

   100 条各 300 个常见汉字，仅正文 UTF-8 编码就约 **90 KB**，远超 25 KB；类别、id、标题还会继续增加。官方文档明确限制为前 200 行或 25 KB；现有 spike **没有实测截断边界**。见 [实测笔记:292](/Users/shenghuikevin/dev/AI/data-agent/docs/research/2026-12-07-auto-memory-spike.md:292)、[官方 Memory 文档](https://code.claude.com/docs/en/memory)。

   **建议：**按最终渲染文件检查 UTF-8 字节数和行数，并留余量；“条数”只作为辅助限制。拒绝条目内换行和控制字符。批准、编辑、替换都先计算最终容量，超限不生效，也不能静默截断。多连接合并时，限制针对**合并后的文件**。

7. **中｜批准、删除与已有对话的关系没有定义，不能承诺立即生效。**

   网页第二轮会通过 `--resume` 恢复旧 session，而 spike 的读取验证使用新会话。尚未验证恢复会话会不会重读、如何处理新旧记忆；删除文件也不会自动撤回历史消息、答案或压缩摘要中的内容。见 [conversations.py:181](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/web/conversations.py:181)、[agent.py:2746](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/agent.py:2746)。

   **建议：**最小契约写成“变更影响之后新建的会话；正在运行及已有会话不保证更新”，记录会话采用的记忆版本。分别验证新会话、恢复会话、运行中批准、删除后继续会话。如果要求立即撤销错误或敏感记忆，需要终止或重建受影响会话，单纯重写文件做不到。

8. **中｜连接名称不足以承担长期记忆身份，改名、换库和删除都会出问题。**

   当前连接由 `[sources.<name>]` 命名，字段中没有独立的稳定连接 id。改名会丢失关联；沿用同名连接指向另一个库，会把旧事实带过去。见 [config.py:224](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/config.py:224)。

   **建议：**至少定义名称是不可复用身份，或增加稳定的记忆命名空间。改名需要显式迁移；删除后停止注入、停止批准其待审建议；同名重建或目标数据库更换不能自动继承。不要用凭据作为身份。目录使用服务端生成的安全标识，避免直接拼接连接名。

9. **中｜“网页/Slack”只是入口，不是提议人身份，现有会话 owner 也不总等于规则提出者。**

   现有身份包含平台用户与 workspace；本地或管理员令牌模式可能没有具体用户。运行中追加消息的当前结构只保存 id 和 text，因此不能仅靠 run owner 准确归因每条纠正。见 [access.py:52](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/settings/access.py:52)、[conversations.py:207](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/web/conversations.py:207)。

   **建议：**区分“agent 生成建议”“运行发起者”“原始规则声明者”。身份来自认证入口及消息记录，由服务端传递，不能从模型参数或正文推断。无法识别具体人的情况明确显示为本地/令牌身份；不要伪装成实名审计。

10. **中｜“数据优先”会把业务定义与可观察事实混为一谈。**

    “revenue 定义为扣除退款后的净额”是业务口径；现有表里叫 `revenue` 的字段存毛额，并不能证明该定义错误。相反，“email 不重复”是可被数据反例推翻的事实。把两者都交给“数据优先 + replaces”，容易产生错误修正。

    上游笔记中的“数据和模型 SQL 优先”来自 context 文档原则，不能直接替代本产品的冲突规则，见 [上游笔记:97](/Users/shenghuikevin/dev/AI/data-agent/docs/research/2026-12-06-memory-upstream-and-components.md:97)。

    **建议：**数据事实被反例推翻时提修正；业务口径与字段实现不符时说明映射问题或请求澄清，不自动认定口径错误。事实文本还要保留适用表、条件或时间边界；查到当前重复值，不等于永久证明某列不能作为任何场景的键。

11. **中｜“答完后调用工具”与当前最终答案生命周期不完全匹配。**

    产品将 SDK 成功结束时的 `ResultMessage.result` 作为最终答案。模型先写答案、再调用 `remember`，先前文字可能只是中间输出；如果最后只回复“已提交建议”，最终答案就可能变成这句话。见 [agent.py:3017](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/agent.py:3017)、[agent.py:3659](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/agent.py:3659)。

    **建议：**最小改法是明确为“完成分析验证后、结束运行前提议，最终消息仍完整回答问题”。若必须让建议出现在已交付答案之后，则需要明确的产品展示或运行阶段，不能只靠提示词一句“答完后”。

    必须遵守的写入边界应放系统提示词或工具说明；只放 `sql-workflow` 的某一步，覆盖不到没有加载该 Skill 的路径。见 [agent.py:2346](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/agent.py:2346)。

12. **中｜最多三条、去重和失败处理不能全靠模型自觉。**

    注入文件只有生效条目，模型看不到待批准建议，因此不同运行可能不断重复提交；重试也可能重复写入。完全重复去重若不区分状态，还可能让已删除条目永远无法重新提议。

    **建议：**服务端按可信 run id 限制最多三条新增建议；重试返回已有结果，不重复占额度。定义同作用域、同类别、规范化文本的去重及状态语义：生效/待审返回已有条目，拒绝/删除后的重新提议另有明确规则。暂时不用语义去重或 LLM 冲突检测。

    另补取消、超时、工具调用失败后的行为：未成功提交不得声称“已记住”；如果“先验证”要求整个运行成功，则失败运行的建议不得直接进入可批准队列。

13. **中｜评测关闭验收目前可能出现假阳性。**

    `record_message` 把 SDK init 转成 `status`，只保留 model、tools、mcp_servers、session_id，**本来就不保存 `memory_paths`**。检查现有事件文件没有它，开启时也会通过。当前 `sdk_env` 也尚未显式关闭 auto memory。见 [agent.py:2870](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/agent.py:2870)、[agent.py:1695](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/agent.py:1695)。

    **建议：**验收检查原始 SDK init，或新增可信的开启状态记录；再预置独特标记，确认实际请求未注入。覆盖所有评测入口，并验证 `remember` 未注册。统一能力配置应同时控制读取、工具注册和提示词，默认关闭、产品入口显式启用，避免继承环境造成意外开启。D6 的具体接法可以后定，这个测试缺口应现在修正。

14. **中｜存储路径和写失败的行为需要明确；git 来源本身不要求引入 PR 流程。**

    Git docs 是会刷新、清理的 checkout，不适合存可变记忆；独立 `data-agent run` 对设置库使用的还是只读打开路径。见 [git_sources.py:3](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/git_sources.py:3)、[store.py:670](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/settings/store.py:670)。部署已有持久化数据卷可用，见 [docker-compose.yml:62](/Users/shenghuikevin/dev/AI/data-agent/deploy/docker-compose.yml:62)。

    **建议：**记忆数据库与派生文件放服务拥有的持久化目录，不放 git checkout 或源文档目录。只读卷、磁盘满、数据库锁超时、文件生成失败都必须明确返回失败或禁用状态，不能显示“已生效”后继续注入旧文件。CLI 是否可提议留给 D5，但不能假定复用只读 Store 就能写入。

还有两处文字可以直接收紧：一是“不自研存储”应准确表述为“复用 SQLite 与 CLI，自建最小审批及文件生成逻辑”；二是不需要照搬正文文件的 frontmatter，笔记展示的 MEMORY.md 本身没有 frontmatter，CLI 补字段发生在正文文件，见 [实测笔记:132](/Users/shenghuikevin/dev/AI/data-agent/docs/research/2026-12-07-auto-memory-spike.md:132)。

**最终判断：改完后可以写 spec。** 不需要增加第三方记忆组件、语义检索或后台模型。优先补齐前五项安全与一致性约束，再把容量、会话生效时机和真实关闭验收写清楚；其中多连接读取契约必须与 D2 一起定，不能留到实现时猜。
