# Memory

日期：2026-12-08。决定见 `docs/adr/0013-memory.md` 和对齐记录 `.scratch/memory/decisions.md`（条目 M1–M30，照 `design-draft.md`，人 2026-12-08 审过："没有问题"）。取证：
- `docs/research/2026-12-06-memory-upstream-and-components.md`
- `docs/research/2026-12-07-memory-components-round2.md`
- `docs/research/2026-12-07-auto-memory-spike.md`（下称 spike）

依赖已合入的设置库（`.scratch/settings/spec.md`，工单 157–162）和对话界面。

本文的代码行号都取自 main `6cf623d`，并且都打开文件核对过。

## Problem Statement

- 项目缺"长期记忆"这一 agent 能力项（`HANDOFF.md:155`，M1）。
- agent 每次对话都从零探索同一个数据源。用户纠正过的口径（如"revenue 指扣除退款后的净额"）、查过的坑（如"customers.email 有重复，用 customer_id 连"），下一次对话都不记得。
- 另一方面，SDK 内置 CLI 的 auto memory 今天在 DeepSeek 端点下默认开着，产品的单次运行也会读（spike §0 第 1 条、§3.2）。`sdk_env` 没有关闭它（`src/data_agent/agent.py:1695-1728`）。所以评测和单次运行可能读到机器上的记忆目录，而且没有人批准过里面的内容。

## Solution

- 注入用 CLI 自带的 auto memory（M2）。每次运行开始时，服务端从设置库生成这次运行专用的 MEMORY.md（M15）。
- 写入时，agent 调 MCP 工具 `remember` 提出候选（M4–M6）。运行成功结束后，服务端校验候选并存进建议表（M7–M9）。组织管理员批准后才生效（M11–M13、M22）。
- 按连接存，整个部署共用（M21）。
- 生效需要三个条件同时满足：`memory.enabled`、服务端发起的网页或 Slack 对话、Docker 沙箱。其余运行（CLI 单次运行、网页单次运行表单、所有评测入口）一律强制关闭，关闭时读取、工具、提示词那一节一起关（M23–M26）。
- 不做"开 / 关 Memory"的榜单对比（M3）。已有分数不重跑，原样保留并注明（M27）。

## Implementation Decisions

### 现状（核对过的代码事实）

- **auto memory**：
  - `sdk_env`（`agent.py:1695-1728`）没有 `CLAUDE_CODE_DISABLE_AUTO_MEMORY`。
  - `build_options` 传给 CLI 的 `settings` 只有 `{"autoCompactEnabled": true}`（`agent.py:2769`）。
  - 对话轮次设了自己的 `CLAUDE_CONFIG_DIR`（`agent.py:2721`）；单次运行和评测不设。
  - spike 实测了三件事：`autoMemoryDirectory` 走 `--settings` 有效，并且只读这个目录（§4）；关闭变量有效（§3.3）；注入的是 MEMORY.md 全文，放在第一条 user 消息里（§6）。
- **系统提示词**：`system_prompt`（`agent.py:2333-2360`）按开关往后接各节，例如 `chat` 时接 `CLARIFICATION_PROMPT`（`:2356-2357`），里面没有写入记忆的规则（spike §6）。
- **文件工具的 guard**：
  - `workspace_guard` 对 Write / Edit 只放行工作区（`src/data_agent/workspace_guard.py:381-385`）。
  - Read 另外放行 `readable`、Claude Code 存工具输出的 `tool-results/` 和 `read_dirs`（`:371-380`、`:336-344`）。
  - guard 挂在文件工具上（`agent.py:2657-2671`），不管 `sandbox_exec`。
- **沙箱**：
  - Docker 沙箱只挂工作区（`src/data_agent/sandbox.py:396`）和只读的 docs（`:398-401`），Skill 目录是复制进容器的（`:404-425`）。
  - 网页的运行固定用 Docker：`SANDBOX = "docker"`（`src/data_agent/web/launcher.py:63-65`），表单在 `:333`，对话在 `src/data_agent/web/conversations.py:191`。
  - cloud 模式已经拒绝 local 沙箱（`src/data_agent/cli.py:612-630`）。
  - `data-agent run` 的 `--sandbox` 默认取 `[sandbox].backend`，没有就用 docker（`cli.py:1090-1094`）。
- **事件**：
  - `EventLog` 以 `"x"` 模式独占创建文件，序号在进程内维护（`src/data_agent/events.py:85-97`）。
  - `record_message`（`agent.py:2858-2925`）的行为：
    - 把 SDK 的 init 消息记成 `status`，只留 model、tools、mcp_servers、session_id（`:2870-2879`）；
    - `tool_start` 带 `tool_use_id` 和 `input`（`:2888-2896`）；
    - 查询会多记一条 `sql` 事件，带 `tool_use_id` 和所查连接 `database`（`:2904-2911`）；
    - `tool_end` 带 `is_error` 和 `content`（`:2912-2925`）。
  - `run` 依次写这些事件：
    - `version`（`agent.py:3442-3464`）；
    - `task`（`:3472-3478`）；
    - 只在有最终回答时写 `answer`（`:3659-3663`；`final_answer` 在 `:3017-3025`）；
    - 最后写 `result`（`:3687-3695`）。
  - DAB 自己写 `version` 事件（`evals/dab.py:483-504`）。
- **事件文件的结尾**：
  - 运行列表把最后一行的 `result` 当作结束（`src/data_agent/web/runs.py:262`）。`subtype == "success"` 且不是 `is_error` 才算成功（`:272`）。
  - SSE 遇到 `result` 就关闭（`src/data_agent/web/app.py:1085-1086`）。
  - `has_result` 读的是最后一行（`runs.py:180-184`）。
- **MCP server**：
  - 它是运行起的 stdio 子进程（`agent.py:2627-2654`）。
  - 工具按开关注册，例如 `clarification` 只在 `CHAT_ENV` 为 `1` 时注册（`src/data_agent/mcp_server.py:390-391`、`:405-419`）。
  - 有沙箱或开了图表时，每个成功的查询结果带一个 `[result id: query_N; ...]`，模型看得到（`src/data_agent/sandbox.py:594-610`，`mcp_server.py:378-382`）。
- **消息 id 与发送人**：
  - 首条消息的 uuid 在运行进程里生成（`agent.py:1109`），`task` 事件里没有它（`:3472-3478`）。
  - 追加消息在服务端得到 `{"id", "text"}`（`conversations.py:212`）。运行进程用这个 id 作 uuid 发出，模型读到时写 `steer_delivered`（`agent.py:1162-1165`）。
  - 对话索引的轮次只有 `turn`、`run_id`、`message`、`steers`（`conversations.py:201-203`），没有发送人。
  - IM 的 `send_turn` 调 `Conversations.send` 时不带发送人（`src/data_agent/im/adapter.py:503-517`）。`ConversationsLike.send(conversation, text)`（`adapter.py:188-197`）的替身在已有验收测试里只收 `conversation, text, network`（`tests/acceptance/im_support.py:227`），所以不带作用域的那条调用不能加新参数。
- **网页运行怎么起**：
  - 表单是 `Launcher.submit`，不带 `--chat`（`launcher.py:284-341`）；对话的轮次带 `--chat`（`conversations.py:183-197`）。
  - 每次运行开始时解析一次设置（`launcher.py:191-211`）。
  - 交给运行的配置文件里没有 `[server].db_path`（`launcher.py:244`、`:254`）。
  - 进程退出后由 `watch` → `finish` 收尾（`launcher.py:468-486`）。只在没有 `result` 时才记 `failure` / `cancelled`（`:481-483`）。
  - 起运行时去掉管理令牌和登录相关的变量（`cli.py:1592-1603`、`:1680-1689`）。
- **设置库**：
  - sqlite，`SCHEMA_VERSION = 4`，按 `MIGRATIONS` 升级（`src/data_agent/settings/store.py:53`、`:64-96`）。
  - 写入在 `BEGIN IMMEDIATE` 事务里（`store.py:278-290`）。
  - 默认路径 `<runs_dir>/settings.sqlite`（`cli.py:923-929`），网页启动时打开（`cli.py:1636-1657`）。
  - `data-agent run` 只在配置写了 `db_path` 时只读打开（`cli.py:898-908`）。
- **身份与权限**：
  - `Identity(user, workspace, org_admin)`，管理令牌和 local 模式是 `ADMIN`（`src/data_agent/settings/access.py:52-70`）。
  - `Access.is_org_admin`（`access.py:102-105`）。
  - 运行的查看权限是 `Viewing`（`runs.py:57-67`），事件接口经 `check_run`（`app.py:821-841`）。
- **配置**：
  - 设置类键只有 `SETTINGS_KEYS` 列的那些（`src/data_agent/config.py:484-493`），其余都是部署层键，只认文件和环境变量。
  - 连接由 `[sources.<name>]` 命名（`config.py:315`），没有独立的 id。
- **评测入口**：
  - harbor（`evals/harbor_agent.py:1-13`）、jaffle（`evals/jaffle.py:360-379`）、LiveSQLBench（`evals/configs/livesqlbench.data-agent.yaml:36` 用 `evals.harbor_agent:DataAgent`）都经 `data-agent run`。
  - LiveSQLBench 的单次调用基线（`evals/configs/livesqlbench.single-shot.yaml:37`）直接用 `anthropic` SDK 调一次模型（`evals/lsb_single_shot_agent.py:55`、`:218-227`），不起 CLI，和 auto memory 无关。
  - DAB 直接调 `build_options`（`evals/dab.py:528-542`）。
  - `evals/attribute.py:625`、`evals/improve.py:1055` 直接用 `settings.sdk_env()` 起会话。
- **录下的快照**：`tests/fixtures/product_config/snapshots/*.json` 含完整的 `env`，逐键比较（`tests/acceptance/product_config_support.py:408`、`:630-631`）。重录的规矩见同一文件 `:20-31`：主会话重录，审 diff，记进工单。

### 开关与生效条件（M23–M26）

- **部署层键 `[memory].enabled`**：
  - 默认 false。
  - 不进 `SETTINGS_KEYS`，所以只认文件和环境变量，设置页可看不可改。
  - 产品部署示例里打开（M23）。
- **一个开关管三件事**（M26）：读取（`autoMemoryDirectory`）、`remember` 工具的注册、系统提示词里写入规则那一节。
  - 关闭时：传给 SDK 的 `CLAUDE_CODE_DISABLE_AUTO_MEMORY` 为 `1`，不注册工具，没有那一节。
  - 打开时：不设关闭变量，`settings` 带 `autoMemoryDirectory` 指向本次快照目录，注册工具，有那一节。快照目录的参数一律叫 `memory_dir`，避开 `build_options` 已有的 `snapshot`（验证者用的工作区快照，`agent.py:2561`、`:2584`）。
- **只在三个条件同时满足时打开**（M23）：`memory.enabled` 为 true；是服务端发起的网页对话或 Slack 对话（服务端起的、带 `--chat` 的轮次；Telegram、Discord 关闭，C6）；用 Docker 沙箱。
- **关闭的情况**（M25、M26；默认关闭见 C2）：
  - CLI 的 `data-agent run` 单次运行（没有服务端给的快照）；
  - 网页的单次运行表单（`Launcher.submit`）；
  - 所有评测入口，包括 DAB 直接调用的 `build_options`。
- **local 沙箱下打开 Memory 时拒绝启动**（M24），落点见 C8。
- **`version` 事件**记下本次 Memory 的实际状态和关闭原因（M28；DAB 的 `version` 也记）。原因的取值由 174 提议。
- **设置库和快照目录**都在工作区、docs、插件目录和沙箱挂载范围之外（M24）。
  - 默认位置已经满足：设置库在 `<runs_dir>/settings.sqlite`，快照在运行目录 `<runs_dir>/<id>/` 下、工作区 `<runs_dir>/<id>/workspace/` 之外。Docker 只挂工作区和只读 docs、把 Skill 目录复制进容器（`sandbox.py:396-425`）。
  - 配置把它们放进这些目录时，打开了 Memory 就拒绝启动（C5）；启动时和每次运行开始时都检查（C10）。

### 写入（M4–M14）

- **什么时候提**（M4）：门槛高，多数运行一条都不提。在最终回答之前提，最终回答仍要完整回答问题。规则写进系统提示词的一节和 `remember` 的工具说明，不放 Skill。
- **工具** `remember(source, kind, text, evidence_refs, replaces?)`（M5）：
  - `source`：必须是本次运行获准挂载的连接。
  - `kind`：
    - 口径类 `definition`、`preference`：只能来自用户明确声明。`preference` 只收这个连接共享的使用约定，不收个人偏好。数据和口径不符时，agent 在答案里说明或澄清，不提替换。
    - 事实类 `table`、`pitfall`：必须引用一次成功的数据查询，且那次查询的连接等于 `source`；要写明表、条件和查询时间。被数据反例推翻时，提一条替换。
  - `text`：不超过 200 字符，不能有换行或控制字符。
  - `evidence_refs`：本次运行的消息 id 或工具调用 id。服务端校验它们属于本次运行。引用形状见 C4，查询引用的解析见 C9。用户的话说不清指哪个连接时，不提议。
  - `replaces`：被替换的条目必须属于同一连接，且仍在生效。
- **工具的返回**（M6）：只返回结构化候选，告诉模型"候选已接收；运行成功结束后由服务端校验并保存，现在未保存、未生效"。参数错误立即返回工具失败。
- **事件**（M7）：运行进程收到 `remember` 成功的工具结果时，写一条 `memory_proposal` 事件。MCP server 不写事件文件，事件流仍只有运行进程一个写入者（理由见 `events.py:85-97`）。
- **运行结束后入库**（M8）：
  - 运行成功结束后，服务端从事件文件读出候选并校验：证据引用、连接、每次运行最多 3 条、按"连接 + kind + 规范化文本"去重。去重和额度检查在一个事务里原子执行。
  - 结果写进设置库的建议表，状态为"已保存待批"、"重复"或"拒收（附原因）"。
  - 接缝在 `Launcher.finish` 之后（`launcher.py:474-486`）。
  - "运行成功"的口径见 C3。
- **失败与通知**（M9）：
  - 运行出错、被取消或超时，候选作废、不入库。
  - 不往已结束的事件文件追加内容。
  - 网页在运行结束后查建议表，显示"提议已保存 / 未保存"。
- **消息 id 与发送人**（M10）：
  - 首条消息和追加消息都要有可信的 id，由服务端生成并记下发送人：网页是登录的人；Slack 是消息的平台用户；本地或令牌模式按 M14 显示。
  - 这些 id 以可引用的形式提供给模型。
  - `Conversations.send`、`ConversationsLike.send` 只能往后加带默认值的参数。
  - 网页的发送人复用 `Conversations.send` 已有的 `owner`（`conversations.py:122`；`app.py:903` 已传登录的人；新轮次经 `start_turn` 传到 `Launcher.launch`，`launcher.py:354-360`）。追加消息走 `steer`（`conversations.py:147`），今天不带 `owner`，要把它带下去。
  - Slack 的发送人走 `ScopedConversations.send`（`adapter.py:200-211`）新加的带默认值的参数；不带作用域的 `ConversationsLike.send` 不动。
  - 对话索引的轮次和追加消息记下发送人。
- **批准**（M11）：在一个事务里检查三件事：建议仍待批准；被替换的条目仍生效且属于同一连接；批准后这个连接的容量不超限。不满足就返回冲突。
- **编辑**（M12）：待批准的建议不能修改。管理员"编辑"一条记忆，等于以管理员身份新建一条替换旧条，记下前后内容、操作人和时间。
- **再提**（M13）：被拒绝或删除过的内容可以再提，审批页标"曾被拒绝 / 删除"。
- **审计**（M14）：记下运行发起人（来自认证入口）和被引用消息的发送人；本地或令牌模式显示为"本地 / 令牌"。

### 读取（M15–M20）

- **快照**（M15）：
  - 每次运行开始时，服务端从设置库生成这次运行专用的 MEMORY.md。只包含本次获准挂载的连接（`Launcher.open_sources`，`launcher.py:213-217`），只含生效、非孤儿的条目，按连接分节。
  - 原子写到运行目录，再用 `autoMemoryDirectory` 交给 CLI。
  - 快照目录名由服务端生成，不拼接连接名（M19）。
- **生成失败**（M16）：本次运行显式设关闭变量，不带记忆跑，并记一条事件。
- **容量**（M17）：
  - 每个连接渲染后不超过 6 KB，且不超过 40 行。在批准事务里检查（M11）。
  - 合并后超过 24 KB 或 190 行（含标题）时，按固定的连接顺序整节舍弃排在后面的连接，并记事件写明舍弃了哪些。
- **生效时机**（M18）：
  - 变更只保证对之后新建的对话生效。
  - 已有对话（包括 `--resume` 的后续轮次）不保证更新。
  - 关闭开关也清不掉已经注入进对话历史的内容。
  - `--resume` 是否重读记忆，实测后写进文档，不作承诺。
- **连接身份**（M19）：
  - 连接名就是身份，不能复用，换数据源必须换名字。
  - 改名或删除后留下的旧条目是孤儿：不能批准，也不注入。
- **读到后怎么用**（M20）：记忆是参考。事实被数据推翻时提修正；口径和字段实现不符时，说明映射问题或请求澄清。这条写进系统提示词的同一节。

### 作用域与权限（M21、M22）

- 按连接存，整个部署（组织）共用（M21）。
- 普通用户只能看到自己有权使用的连接的生效记忆文本（M22）。"有权使用"按 C7 算：`chat.sources` 给这个人开放的连接，和 `/api/options` 同一规则（`app.py:789-812`）。
- 待批准的建议、证据视图，以及批准、拒绝、删除、编辑，只有组织管理员能做。复用 `Access.is_org_admin`（`access.py:102-105`）；本地模式就是本人（`ADMIN`，`access.py:69-70`）。
- 单次运行里的 `remember` 调用和 `memory_proposal` 事件，沿用原运行的查看权限（`Viewing`），不额外过滤，也不改造运行记录的权限（M22、M29）。

### 评测（M26、M27）

- 评测入口强制关闭，并有测试钉住（M26）。确定性断言有四条：传给 SDK 的关闭变量为 `1`；没有 `remember` 工具；没有提示词那一节；`version` 事件记下实际状态和关闭原因。
- 在默认记忆目录预置暗号、评测运行答不出，这只是端到端的补充（M28）。
- DEB、DAB、LSB 的已有分数不重跑，在 README 的成绩处注明（M27）。依据是"以后的评测都强制关闭"。"历史运行时记忆目录是空的"没有核实，不拿它当依据。

## 工单

| # | 工单 | Blocked by |
|---|---|---|
| 174 | 验收测试（人审后合入）：开关与生效条件、评测强制关、存储与批准、快照、写入、网页接口、真实模型端到端 | — |
| 175 | 开关与生效条件：`[memory].enabled`、一个开关管读取 / 工具 / 提示词、所有评测入口强制关（含 DAB）、local 拒绝启动、`version` 记实际状态和原因 | 174 |
| 176 | 设置库的记忆表与建议表：迁移、候选校验、入库（额度与去重原子）、批准事务、编辑 / 删除 / 拒绝、孤儿、容量、快照渲染 | 174 |
| 177 | 读取接线：对话和 Slack 轮次开始时生成快照、交给运行；生成失败显式关闭；舍弃记事件 | 175、176 |
| 178 | 写入：`remember` 工具、提示词那一节、`memory_proposal` 事件、消息 id 与发送人、运行成功后服务端入库 | 177 |
| 179 | 网页后端接口：生效记忆的查看（按授权连接）、审批（组织管理员）、单次运行的提议状态 | 176、177 |
| 180 | 设置页的 Memory 部分（前端，不用 Codex） | 179 |
| 181 | 文档、部署示例、真实模型端到端验收、Slack 手动演示 | 178、179、180 |

依赖说明：
- 175 和 176 互不依赖，174 合入后可以并行。
- 177 要用 175 的开关和 176 的快照渲染。
- 178 改 `launcher.py` 的收尾，和 177 改同一文件的运行开始部分。178 的端到端也要读取那半边，所以排在 177 之后。
- 179 只读写 176 的表，可以和 177、178 并行。

## Testing Decisions

### 验收测试接缝

每组测在哪个函数或接口上，按转绿的工单分 `TICKET_NN` 标记。

- **开关与评测强制关（`TICKET_175`）**：
  - 接缝是 `build_options` 返回的 `ClaudeAgentOptions`，检查四样：`env` 里的 `CLAUDE_CODE_DISABLE_AUTO_MEMORY`；`settings` 里的 `autoMemoryDirectory`；MCP server 的参数和环境（`remember` 是否注册）；`system_prompt` 里有没有那一节。
  - 各评测入口照 141 快照组的驱动方式（`product_config_support.py`）截下 options 和 `version` 事件：harbor 的 `data-agent run` 命令行（进程内）、DAB 的 `run_query`、jaffle、LiveSQLBench。断言关闭变量为 `1`、没有工具、没有那一节，`version` 记了状态和原因。
  - 单次运行走整条 `data-agent run`，断言关闭。
  - 打开的情形：给 `build_options` 一个 `memory_dir`，断言不设关闭变量，`autoMemoryDirectory` 指向它。
  - local 拒绝启动：`data-agent web --config F`（`memory.enabled = true` 且 `[sandbox].backend = "local"`），截下 `uvicorn.run`（照 151 / 157 的做法），断言退出码 2、stderr 点名键、`uvicorn.run` 没被调用。`data-agent run` 带了 `memory_dir` 又用 `--sandbox local`，同样拒绝。
  - 目录位置（C5、C10）：`memory.enabled = true` 时，设置库（`[server].db_path`）或快照目录落在工作区、docs、插件目录或沙箱挂载范围内，`data-agent web` 同样拒绝启动；运行开始时的同一检查不过，本轮关闭并带原因（177）。
- **存储与批准（`TICKET_176`）**：接缝是 176 的存储模块函数（名字由 174 提议）。
  - 参数校验：连接、kind、长度、换行与控制字符、证据引用属于本运行、查询证据的连接等于 `source`、成功的查询。
  - 两个进程（或线程）同时为同一运行入库：合计不超过 3 条，同一"连接 + kind + 规范化文本"只有一条，其余标"重复"。
  - 批准事务：建议已不是待批、被替换的条目已失效或属于别的连接、批准后超容量，三种都返回冲突，库不变。
  - 编辑是新建替换，记前后内容、人和时间。拒绝和删除过的内容可以再提，并带"曾被拒绝 / 删除"标记。孤儿不能批准。
  - 容量按渲染后的 UTF-8 字节数和行数算。
  - 快照渲染：只含生效、非孤儿、给定的连接，按连接分节；合并超限时按固定顺序整节舍弃，并给出舍弃名单。
- **读取接线（`TICKET_177`）**：用 `create_app` 建 `TestClient`，替身 `start_run` 记下参数（照 `tests/acceptance/test_web_api.py`），配置 `memory.enabled = true`。
  - 网页对话的一轮：运行目录里有快照，内容只有已批准、非孤儿、本轮开放的连接；参数把它交给运行。
  - 表单起的运行：没有快照，参数是关闭的。
  - `memory.enabled = false`：对话的轮次也关闭。
  - 设置库读不出时：参数是关闭的，并带上关闭原因，由运行记进事件。
  - Slack 轮次：经 `Adapter` 和替身平台驱动（照 `settings_support.py` 的 `FakePlatform` 一类），同样有快照。
- **写入（`TICKET_178`）**：
  - MCP 工具：经 `data_server` 带开关注册后调用。参数错误返回工具错误；正确参数返回结构化候选和 M6 的那句话；关闭时没有这个工具。
  - `record_message`：`remember` 成功的 `tool_end` 之后有一条 `memory_proposal`，失败的没有。
  - 发送人：网页复用 `Conversations.send` 的 `owner`，Slack 经 `ScopedConversations.send` 的新参数；对话索引和交给运行的消息带上服务端生成的 id 和发送人。模型看得到可引用的 id（形状由 174 提议）。
  - `remember` 的查询引用（C9）：`query_database` 结果里的 `query_N` 解析成连接；`sandbox_exec` 等其他工具输出里同样的字样不认；解析不到返回工具失败。
  - 收尾入库：替身 `start_run` 起一个写好事件文件的假运行。成功结束后，建议表里的状态对；出错、取消、超时结束的不入库；入库前后事件文件的字节不变。
- **网页接口（`TICKET_179`）**：`TestClient` 加 157 的登录替身。
  - 普通用户只看到授权连接的生效文本；看待批建议、看证据、批准、拒绝、删除、编辑都得 403，库不变。
  - 组织管理员能做全部操作；冲突返回 409。
  - 单次运行的提议状态接口沿用 `check_run` 的权限。
- **守门（现在就成立，不标记）**：
  - Docker 沙箱的挂载参数（`sandbox.py:396-425`）不含默认位置的设置库和运行目录（工作区以外的部分）。
  - `workspace_guard` 拒绝 Read / Write / Edit / Glob / Grep 运行目录里工作区之外的快照路径（`workspace_guard.py:371-396`）。
  - 网页起的运行用 Docker（`launcher.py:65`）。
- **真实模型端到端（`integration`，`TICKET_181`）**：
  - 对话 1 里用户声明一条口径 → 运行成功后进入待批 → 管理员批准 → 新的对话 2 用上了它。
  - 未批准的不注入。
  - 普通问数运行不产生提议。
  - 运行失败时候选作废。
  - 评测入口预置暗号，答不出（补充）。
  - `--resume` 是否重读记忆：只记录，不断言。

### 174 提议、人审的契约

照 157 的做法：最终回复里逐项列出，写进测试文件的 docstring。

1. 模块和函数名：记忆存储、候选校验、入库、批准、编辑、删除、拒绝、渲染。
2. 表名和迁移版本（第 5 版）。
3. `[memory].enabled` 的写法。
4. 开关怎么从服务端到达运行，包括快照目录（参数名 `memory_dir`）、关闭原因和舍弃名单的传法，满足"事件只有运行进程一个写入者"。
5. `version` 事件里 Memory 状态和关闭原因的字段与取值。
6. `memory_proposal` 事件的字段。
7. M6 那句话的原文。
8. 消息 id 的形状和给模型看的方式；查询证据引用 `query_N`，在 MCP server 内解析（C4、C9）。
9. "规范化文本"的规则。
10. 固定的连接顺序（建议：`[sources.*]` 在配置里的顺序，同 `launcher.py:213-217`）。
11. 网页接口的路径和形状，冲突码 409。

### 其他

- 单元测试不联网、不调模型。
- 真实模型的端到端由主会话在服务器上跑（`da-remote`，181）。
- 175 合入时，评测入口快照的 `env` 会多出 Memory 开关的键（关闭变量；契约 4 若用环境变量给 MCP server 传工具开关，还有那一个，照 `CHAT_ENV` 关闭时也显式设空的做法，`agent.py:2708-2710`）。工单 agent 不重录；主会话按 `product_config_support.py:20-31` 在 175 的分支上重录，审 diff（只多这些键，args、提示词、工具不变）并记进工单（C1）。
- 需要 Docker 的隔离检查（`sandbox_exec` 读不到设置库、改不了快照）由主会话在服务器上跑，归 177 的 Evidence。
- **对定稿条目 M28 的调整**：M28 列的"Docker 隔离"单元测试，改成两部分：挂载参数的守门测试（上面"守门"第一条，断言 Docker 的挂载参数不含设置库和运行目录里工作区之外的部分），加 177 在服务器上的手动验证。原因：单元测试不起 Docker（`make check` 不联网、不依赖 Docker 守护进程），真起容器的检查只能由主会话经 `da-remote` 跑。

## 验收

- 174–181 合入。
- 按部署文档部署（`memory.enabled = true`、Docker 沙箱），然后：
  - 网页对话 1 声明一条口径，运行结束后页面显示"提议已保存"；
  - 管理员在设置页批准；
  - 新的对话 2 用上了它；
  - 普通用户看不到别的连接的记忆，打不开审批。
- 评测入口的 `version` 事件显示 Memory 关闭及原因。
- Slack 里演示一遍：提议 → 网页批准 → 新线程里用上（M28）。

## 主会话定的契约细节（C1–C10）

写 spec 时发现、design-draft 没写到的 10 处，主会话 2026-12-08 照推荐定了（`decisions.md`"主会话定"一节，人可以推翻）。它们不改方向，本 spec 和工单都照这些写。

- **C1 评测快照重录**：在 175 的分支上，照 `product_config_support.py:20-31` 的现有规矩重录。只允许 `env` 多出 Memory 开关相关的键，args、提示词、工具都不能变。这不算改验收测试。
- **C2 默认关闭**：`sdk_env` 默认就带 `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`，只有产品对话满足生效条件时才显式打开。`evals/attribute.py:625`、`evals/improve.py:1055` 因此自动覆盖。
- **C3 "运行成功"**：有 `result` 事件且成功（`subtype == "success"`，不是 `is_error`），并且有 `answer` 事件（`agent.py:3659-3663`）。
- **C4 证据引用**：数据证据引用查询结果的 `query_N`（`sandbox.py:594-610`），解析方式见 C9；用户声明引用消息 id。
- **C5 目录位置**：设置库或快照目录落在工作区、docs、插件目录或沙箱挂载范围内时，打开了 Memory 就拒绝启动。
- **C6 Telegram、Discord**：这两个平台的对话里 Memory 关闭（人 2026-12-06 定 IM 只做 Slack）。
- **C7 用户能看到的连接**：`chat.sources` 给这个人开放的连接，和 `/api/options` 同一规则（`app.py:789-812`）。
- **C8 拒绝 local 的位置**：网页的运行固定用 Docker（`launcher.py:63-65`），所以只在两处拒绝：
  - `data-agent web`：`memory.enabled` 打开且 `[sandbox].backend = "local"` 时拒绝启动（照 `check_mode`，`cli.py:612-630`）；
  - `data-agent run`：带了快照又用 `--sandbox local` 时拒绝。
- **C9 查询引用在 MCP server 内解析**：`query_N` 由 MCP server 进程里的 `QueryResults` 编号（`sandbox.py:582-597`，在 `mcp_server.py:379` 创建），所以 `remember` 就在这个进程里把 `query_N` 解析成连接，写进结构化候选。
  - 只认 `query_database` 的结果；`sandbox_exec` 等其他工具输出里出现同样的字样不认。
  - 解析不到（例如结果过长、id 那一行被截掉）就返回工具失败。
  - 服务端入库时只复核引用属于本次运行的事件。
  - 已知限制：跨轮次撞号（`--resume` 后引用上一轮的 `query_1`）不处理。理由：批准人在证据视图里看得到实际的 SQL 和结果节选。
- **C10 目录检查的时机**：C5 的检查在 `data-agent web` 启动时和每次运行开始时都做；运行开始时不过，本轮显式关闭并带原因，由运行记进事件。

## Out of Scope（进后续清单，M30）

- 个人记忆。
- 在 Slack 里批准。
- 稳定的连接 id 和改名迁移。
- 语义检索和去重。
- "开 / 关 Memory"的评测对比。
