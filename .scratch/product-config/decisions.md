# product-config：对齐会话已定的决定

写 spec 之前的对齐记录（2026-11-27，人逐条确认）。依据：`docs/research/2026-11-27-product-config-audit.md`、`docs/research/2026-11-27-config-layering-local-cloud.md`。spec 写成后以 spec 为准。

## 方向（已定）

1. 产品与评测分开。产品打开 Claude Code 的默认能力：Skill、使用者的 MCP 配置、本地插件。禁用 Bash（ADR-0010）、不读本仓库 `.claude/`（ADR-0001）保留。
2. 不写死：审计查出的写死、临时、为评测而设的东西统一改成可配置。
3. `full` = 全部启用、按需加载、少数常驻（`preload`）。agent 不读或不照做 Skill 是我们的问题，之后按轨迹调；接受这个风险。
4. 跑榜照使用者的方式配置，走同一套配置机制，不走专门代码路径。
5. 分层：代码默认值 < 配置文件 < 环境变量（只放密钥、部署模式、配置文件路径）< 命令行参数；最上面是运维锁定；加 `data-agent config show`。
6. 一期云端只做"能用 Docker 部署到服务器给 IM bot 和网页用"：部署模式开关、cloud 下默认收紧、监听地址可配、上下文可从 git 拉。登录、多用户、管理界面加数据库不做。改 `docs/plan.md:38`、`:349`。
7. 产品默认从 `no-verifiers` 改回 `full`（推翻 2026-11-08）。
8. 使用者自己的 MCP 服务器可带写库凭据：产品允许，文档写明不在只读保证之内；评测一律不加载。
9. 迁移：6 个配置改成评测配置文件后，先在小样本上验证新旧跑法一致再切换。

## 先行工单

- 140 产品路径三处安全默认（CLI dbt 默认 `scratch`、服务器级联网开关、隐藏别的运行的 `da_run_*`），不等 spec。

## Q1 配置文件放哪（已定）

- 一个文件 `config.toml`，把现有 `--data-sources`（TOML）、`--mcp-servers`（JSON）、`--im`（TOML）并成其中的节；旧的三个参数去掉，不做兼容。
- 用户级 `~/.data-agent/config.toml`；项目级 `<工作区>/.data-agent/config.toml`（不含密钥，可进 git）；不加 local 层。不放 `~/.config/data-agent/`（密钥目录，coding agent 不能读）。
- 显式 `--config <路径>` 或 `DATA_AGENT_CONFIG` 时只读这一个文件，不找用户级、项目级（云端挂载、评测配置文件都用这种）；否则 代码默认值 < 用户级 < 项目级 合并；命令行参数最后覆盖。
- 合并：按节按键合并，同一个键后面的层整个替换，列表不拼接。
- `--config` 改成配置文件路径；现有 6 个消融配置名变成 `evals/profiles/*.toml`（Q4）。
- 密钥只写 `${VAR}` 引用；出现明文密钥拒绝加载。

## Q2 配置文件分节（已定）

- 节：`[layers]`（skills/verifiers/context，默认全开）、`[models.<名字>]`（base_url、`api_key = "${VAR}"`、单价、context_window、compact_window、effort 取值）、`[roles]`（main/small/classify/verifier，只填 main 时都用它）、`[limits]`（花费、轮数、agent 超时、effort）、`[sandbox]`（后端、镜像、CPU、内存、network、sandbox_exec 最长时间）、`[sources.<名字>]`（现有字段 + description、docs、schemas.include/exclude、查询超时、行数上限、DuckDB 内存/溢写、dbt 超时）、`[skills]`（dirs、disabled、preload）、`[instructions]`（files）、`[mcp]`（servers 内联或 file；claude_code_config）、`[plugins]`（dirs、enabled）、`[prompts]`（answer_rule 等片段；评测配置文件写评测版）、`[im.<平台>]`、`[trace]`、`[server]`（host、port、runs_dir、mode）、`[policy]`（disabled_models、network、dbt_target，覆盖不了）。
- 有类型，未知键报错；`data-agent config show` 打印每个键的值和来源；内部调参常量不开放。
- `[prompts]` 在评测配置文件里写榜单的官方答题格式，不算违反 ADR-0005（复现官方提示、不在 Skill 里、产品默认不受影响）。
- 模型没填价格：没有实扣上限，`classify_text` 照常可用，花费记"未知"。

## Q3 Skill 按需加载（已定）

- 内置 `skills/` 打包成本地插件 `data-agent`（Skill 名 `data-agent:sql-workflow` 等），照 SignalPilot 产品版。
- 使用者 `[skills].dirs` 每个目录运行时包成本地插件；本地、云端、对话（各自的 `CLAUDE_CONFIG_DIR`）同一条路，不依赖 `~/.claude`。
- SDK `skills` = 发现的全部减 `disabled`，模型见名字和描述，经 Skill 工具按需读全文；`preload` 的全文照旧进系统提示词。
- 默认常驻只有工作流 Skill（`sql-workflow`、`dbt-workflow`）；方言 Skill、`dbt-write`、`dbt-debugging` 按需；dbt-workflow 第 2 步"先加载辅助 Skill"随之改。
- Skill 脚本路径：`${CLAUDE_SKILL_DIR}` 由 SDK 填宿主路径，沙箱看不到；Skill 目录按原路径挂进沙箱或统一写挂载路径，先实测再定。
- Skill 工具每次调用记进事件文件，供按轨迹调照做率。
- 评测配置文件写死 Skill 列表和 `preload`，Skill 版本照旧记哈希。
- 本块第一张工单是实测：DeepSeek 经 Anthropic 兼容接口能否调 Skill 工具、本地插件里的 Skill 能否被发现、脚本路径；任一不行就停下回对齐。

## Q4 评测配置文件（已定）

- 每个榜单一份基础配置文件，格式同使用者的 `config.toml`：`evals/profiles/data-eng-bench.toml`、`dab.toml`、`livesqlbench.toml`。写死模型、上限、`network = false`、沙箱、Skill 列表和 `preload`、不加载使用者的 MCP 和插件、该榜单官方的 `[prompts]`；现在分散在 `evals/configs/*.yaml`、`evals/dab.py` 里的值收进来。
- 消融 = 基础配置 + 层开关覆盖，名字不变（`full`、`baseline`、`no-skill`、`no-verifiers`、`no-context`、`full-old-skill`），结果目录、报告、`evals compare` 照旧用这些名字，历史结果能对上。
- 层开关写成 `evals/profiles/layers/*.toml`（只有 `[layers]` 几行，`full-old-skill` 另指 `skills-frozen/`），评测入口叠加在基础配置上。
- `data-agent run --config` 只接配置文件路径；消融名只有评测入口认。

## Q5 迁移判定（已定）

- 第一步只换机制不换行为：评测配置文件完全复现现在的行为（现有 Skill 全文进提示词、Skill 工具关、上限与提示词片段不变）。判定：每个榜单几道样本题，新旧方式各生成一次完整运行参数做快照测试，系统提示词全文、工具清单（允许/禁止）、MCP 服务器、Skill 版本哈希、轮数与花费上限、传给 CLI 的环境变量逐项完全相同；$0。另每个榜单真跑 1 题冒烟。
- 第二步评测改用产品新默认（按需加载、只常驻工作流 Skill），当作一次普通 Skill 改动：先在开发集上量、和第一步配对比较，再定跑榜用哪种；不和第一步混在一起。

## Q6 记录生效配置（已定）

- 事件文件开头一条配置事件：合并后生效的完整配置、它的 sha256、参与合并的文件列表；密钥只记 `${VAR}` 引用，不写解析后的值；照 harbor `lock.json` 记 Skill、说明文件、插件目录里每个文件的哈希。
- 每个键的来源只在 `config show` 里显示，事件文件不记。
- `ablate` 的 `check_request`（`evals/ablate.py:413`）加生效配置哈希：同一 `--out` 哈希不同就拒绝续跑。
- 网页运行详情显示配置哈希和配置文件名，可展开看完整配置。

## Q7 云端模式（已定）

`[server].mode = "cloud"` 时：
- 网页：不登录，但要访问令牌 `DATA_AGENT_WEB_TOKEN`（bearer）；没设令牌就拒绝监听非本机地址（照 ktx）。
- IM：照旧用允许用户名单，名单为空拒绝启动。
- 密钥：配置引用的环境变量缺一个就拒绝启动。
- 联网：默认关，可配置打开（本地模式照 ADR-0010 默认开）。
- dbt：强制临时 schema（`policy.dbt_target = "scratch"`）。
- 模型端点：不能在单次运行里覆盖，只用配置文件里的。
- 沙箱：Docker 后端，Compose 挂 Docker socket 由 data-agent 起沙箱容器；沙箱不挂凭据、默认不联网；不许 `local` 后端；文档写明挂 socket 等于宿主机 Docker 权限。
- 上下文从 git：`[skills].dirs`、`[instructions].files`、`[sources.*].docs` 可写 git 地址加分支或提交，启动拉一次，按 `refresh` 间隔再拉（照 nao）。
- `runs_dir` 放持久卷；加 `/healthz`；交付镜像和 `docker-compose.yml` 示例，文档写清每个环境变量。
- 本块第一张工单是实测：容器里挂 Docker socket 起沙箱、工作区路径能否挂进沙箱（容器内外路径不同）；跑不通就停下回对齐。

## Q8 建票时发现的问题（2026-11-27）

### 人定的 5 个

1. 已合入的验收测试钉住旧接口（24 个 `tests/acceptance/` 文件用 `--config <消融名>`、`--data-sources`、`--mcp-servers`、`--im`、`load_config`、`CONFIG_NAMES`）：授权 141 把它们改成新接口，只改调用方式、断言意思不变；和已定决定直接冲突的断言（如 `test_web_api.py:354-357` 表单能选 `baseline`）按新决定改；141 逐条列出，人审后合并。
2. dbt-workflow 第 2 步改写、以及任何 Skill 文本改动，推到迁移第二步，和"评测改用产品新默认"一起在开发集上量；插件清单文件不计入 Skill 版本哈希。
3. 云端网页令牌：新增前端工单 156。打开网页先输一次令牌，服务器回 HttpOnly Cookie；接口接受 Cookie 或 bearer 请求头。前端工单由 Opus 审（不用 Codex）。
4. 云端联网：默认关，配置文件可打开；单次运行不能超过配置（配置关了联网，请求联网拒绝 409，同 140）。表单的联网勾选默认值跟服务器配置走（放进 156）。
5. 云端认环境变量 `DATA_AGENT_BASE_URL`（部署层）；"不能改端点"只针对单次运行，现在单次运行本来就改不了，不单写测试。

### 主会话定的实现细节

- `--config` 可写多次，后面覆盖前面（照 harbor）；显式 `--config` 优先于 `DATA_AGENT_CONFIG`。评测入口传"基础配置 + 层文件"两次 `--config`。
- 过渡：143 期间 `--config` 同时接受路径和旧消融名（`data-agent run`、`mcp-server`）；146 把评测入口都改完后删掉旧名。
- `config` 事件是第二条（在 `version` 之后）；`version.config` 照旧写配置名：评测写层名，产品写配置文件名（无文件时 `default`）。
- 快照比较覆盖任务提示词（`ANSWER_RULE`、`DB_TYPE`、`TASK_FILE_NOTE` 在任务提示里，`agent.py:2292-2302`）。
- `[layers]` 的键用 `skill`（单数，和 `RunConfig`、`version.layers` 一致）、`verifiers`、`context`。`[skills].tool`（默认 true）补进 Q2 清单。
- 已有的 `bot_token_env`、`[sources.*].env = "WAREHOUSE_URL"` 写的是变量名，保留；"只写 `${VAR}`"指值本身是密钥的键。
- 迁移第一步：所有评测配置文件（含 LiveSQLBench、jaffle）保留现在的答题规则；只有产品用新版。
- `lsb-single-shot` 只从 `livesqlbench.toml` 读 `[models]`/`[roles]`（模型、价格），不套层文件。
- Harbor 容器里的配置文件：146 自选打进 wheel 或在 `install` 时上传。
- 模型没填价格：不传 SDK 的 `max_budget_usd`，开头给一条警告。
- `[server]`：host、port、runs_dir 归 144（`data-agent web` 读它们，`--runs-dir`/`--port` 作为覆盖保留）；mode 归 153；refresh 由 154 补进配置格式。`[trace]`（base_url、tier；密钥仍是环境变量）归 144。
- `[policy]` 和命令行参数冲突：报错拒绝，不悄悄改成锁定值。
- `max_turns.large` 保留在 `[limits]`（DAB 用）；150 不删。
- 云端：IM 名单为空、缺 `${VAR}` 在所有模式都拒绝，写守门测试；153 加 Blocked by 146；`/healthz` 返回 `{"ready": true}`，两种模式都有；部署模式环境变量 `DATA_AGENT_MODE`；运行子进程的环境去掉 `DATA_AGENT_WEB_TOKEN`；任何模式监听非本机地址都要令牌。
- git 来源：克隆放 `<runs_dir>/.cache/git`；服务器进程统一拉，运行读这份；刷新先克隆到新目录再原子切换，正在跑的运行用旧目录；令牌经 `GIT_ASKPASS`，不进 URL、`.git/config`；154 只负责"git 地址 → 本地路径"，接入由 147、148 用；154 加 Blocked by 152（克隆出的 Skill 目录要能挂进沙箱）。
- 镜像：Compose 同时构建产品镜像和沙箱镜像（`DockerSandbox` 用 `--pull never`）；产品镜像装 dbt。

### 改票后主会话再定的（2026-11-27）

- 单独用 `data-agent run`、配置里有 git 地址：启动时拉一次到 `~/.data-agent/cache/git`，不定时刷新。
- 网页 Cookie：值是签过名的会话值，不是令牌原文；cloud 默认带 `Secure`（local 不登录、不发 Cookie，见下面 settings 细节 12）。
- 151 的监听地址测试标 `TICKET_153`（153 已依赖 144），151 不加依赖。
- `NewRun.tsx` 的合并顺序：144、149 先，156 最后。
- 146 加 Blocked by 144（146 删 `CONFIG_NAMES`，网页 `app.py:113`、`launcher.py:256` 由 144 先改掉）。

### 留给下一个会话（派工前审票时处理）

1. 141 合入后到 143/146 合入前，被改成新接口的旧验收测试是 XFAIL，这段时间它们守的行为没人守；派工前定是否接受，或让 143 尽快跟上。
2. 144 写了"非本机 host 在 153 加令牌前拒绝"——起草 agent 的保守解读，审票时确认。
3. git 地址由 154 转成本地路径，147、148 不依赖 154，也没写遇到 git 地址怎么办；154 合入后再补接入。
4. 141 自己提、人审：快照里 MCP 服务器的 `--config` 参数（名字→路径）怎么比；LiveSQLBench、jaffle 的快照怎么在没有 Postgres 时生成。

**处理结果（2026-11-27，人确认"按推荐"）**：
- 第 1 条：接受这段空窗；143 在 141 合入后立刻派。
- 第 2 条：确认。144 遇到非本机 `host` 报错拒绝，153 加令牌时放开。
- 第 3 条：154 把 git 值在配置加载时替换成本地路径，147、148 拿到的就是本地路径，不用另外接；154 补一条端到端验收（git 来源的 Skill 目录和说明文件在一次运行里真被读到），不另开工单。
- 第 4 条：照原样，由 141 提出方案。
- 验收测试工单（141、151、157）的合并门（人 2026-11-27 定）：不再等人审。CI 绿、两道审查处理完，再由一个上下文干净的子 agent 把契约逐项对照 spec 核过、没有偏差，主会话就合并；契约清单抄进工单 Comments，人之后再看。主会话只做编排，执行和验证都交给工单 agent 或子 agent。

## 设置界面 + Slack 权限（2026-11-27 续，人逐条确认；提案见 `proposal-settings-ui.md`）

- S1 频道层谁能改：按设置的风险分。模型、数据源、MCP 连接、Skill 与插件、联网、上限（访问和花费类）只有 Slack 工作区 Owner/Admin 能改；频道说明、effort、是否要 @ 才回复（行为类）频道成员能改；部署的人可在 `[policy]` 把行为类也收紧到只有管理员。频道里任何设置被改，bot 在频道发一条"谁改了什么"，同时记审计。不用 Slack 的"频道管理者"角色（企业版才有，API 可得性未确认），先只分工作区管理员和频道成员两档。
- S2 一条消息用哪套设置：频道里 = 工作区 + 频道（个人层不参与，同频道同口径）；一对一私聊 = 工作区 + 个人；`[policy]` 对所有层生效。频道里用本人连接器做本人任务（Claude in Slack 的例外）排在后面（见"后续"）。
- 不再分一期、二期（人 2026-11-27）：只有"现在做"和"排在后面"。排在后面的记进下面的"后续"清单，之后按依赖排进工单。
- S3 界面里新增数据源连接：要做，排在后面。先做的版本里设置页只选用部署层登记的连接，显示名字、类型、是否只读，不显示连接串和密码，并提示新增找部署管理员。排到时照 SignalPilot/Dify：环境变量里的主密钥加密存进数据库，加测试连接、只读校验（ADR-0010）、密钥轮换、删除清理。

- S4 单条消息或线程里的临时覆盖（照上游：Claude in Slack、Cursor、Dust、Codex、Devin 都允许）：现在做。频道或线程里任何人都能用。模型和 effort 可选 `[policy]` 允许范围内的任何值，对整个线程生效直到再换（照 Claude in Slack）；数据源和 MCP 连接只能从本频道已开放的里挑，不能借一条消息新开访问（S1 不变）；Skill 和说明在线程开始时固定。越界的值 bot 回复说明不允许，不悄悄替换；用了什么覆盖记进运行事件。

- S5 多个 Slack 工作区：照 Claude in Slack 分层、照 Onyx 接入。设置的数据结构现在就是 组织 → 工作区 → 频道 → 个人，每条设置带工作区 id；默认一个组织、可多个工作区。每个工作区一套 Bot token + App token，走 Socket Mode，不做 Slack OAuth 分发安装。token 现在在部署层（配置文件列工作区、只写 token 的环境变量名，同现有 IM 配置）；设置页里添加工作区和 S3 共用加密存储，排在后面。网页 Slack 登录后只看、只改自己所在工作区；组织层由部署的人或组织管理员改，组织管理员是配置文件里列出的 Slack 用户 id（Slack 普通工作区没有组织管理员角色；主会话补的细节）。

- S6 Telegram、Discord：套进同一结构。工作区 = Discord 服务器 / Telegram 每个 bot 一个隐含工作区；频道 = Discord 频道 / Telegram 群；私聊 = 个人层。工作区和访问类设置由组织管理员改（配置文件列出的用户 id）；S4 临时覆盖频道里任何人可用；谁能用 bot 照现有允许名单（照 Hermes、OpenClaw）。网页登录先做 Sign in with Slack；没接 Slack 的部署，组织管理员用部署层的管理令牌登录设置页（原 156 的令牌，只给管理员）。

- S7 文件和数据库怎么共处：部署层只认文件和环境变量（密钥、`[server]`、IM token、沙箱、数据源连接、可选模型列表、`[policy]`），界面可看不可改；设置类的键以数据库为准。首次启动用 `config.toml` 的设置类键播种数据库，之后改文件不悄悄覆盖。设置页和 `config show` 标每个值来自哪一层（代码默认 / 文件 / 数据库 / 锁定）；文件的设置类键和数据库不一致时设置页提示，并给管理员"用文件的值覆盖"按钮（避开 Open WebUI 的旧值陷阱）。每次运行开始读一次生效设置，保存不需重启。评测不碰数据库，只读 `evals/profiles/`。

- S8 会话：一个线程一次会话（不变），`/new` 开新会话。bot 每次回复带"在网页打开"链接，打开这次运行的详情页（过程、SQL、结果、花费）。谁能看：频道会话 = 该频道成员（Slack `conversations.members`）；私聊 = 本人；组织管理员都能看。网页上只看不接着聊（照 Claude in Slack），接着问回到线程；网页自己的对话页照旧。链接不带权限，打开要登录并按上面检查。Telegram、Discord 的会话先只有组织管理员能在网页看。

- S9 存储、审计、角色同步：sqlite 单文件放持久卷（和 `runs_dir` 同卷），带版本号的迁移、启动自动升级，备份即复制文件；运行记录照旧是文件。存：组织、工作区（token 的环境变量名）、按作用域的设置覆盖（字段与 `config.toml` 分节同一套有类型定义）、会话索引（线程 → 运行、所属频道）、改动记录。改动记录：谁（平台用户 id）、何时、哪层、哪个键、改前改后（密钥类只记"改过"）；设置页可按层看历史；频道层改动同时在频道公告。Slack 角色和频道成员每次请求查 `users.info`、`conversations.members`，缓存 5 分钟，不另存角色表。

### 建 settings 工单时主会话定的细节（2026-11-27；都在 S1–S9 范围内，人可在审票时推翻）

1. 令牌合并成一个：`DATA_AGENT_ADMIN_TOKEN` 既是没接 Slack 的部署里组织管理员登录设置页的凭据，也是脚本调 API 的 bearer（权限 = 组织管理员）；`DATA_AGENT_WEB_TOKEN` 不再单独存在（153 照改）。
2. 设置的 HTTP API（后端，带权限检查）归 160；160 的审查分两半：后端文件走 `da-review` + `eng:code-review`，前端文件走 Opus（AGENTS.md 前端规则）。
3. 会话索引由 161 写（IM 知道线程和频道）；`im/threads.json` 照旧是 IM 自己的线程映射，索引只记 线程 → 运行 id、所属频道；162 加 Blocked by 158、161。
4. 运行列表（`/api/runs`、`/api/conversations`）和详情页用同一条可见性规则（S8）。
5. 网页里发起的运行：所有者 = 登录的人；本人和组织管理员可看；设置用 组织 + 本人所在工作区 + 个人（同私聊，S2）。
6. 多 Slack 工作区的配置形状：`[im.slack.workspaces.<名字>]`，各写 token 的环境变量名；161 实现，158 在 161 之前用一个默认工作区。
7. 部署层新键：`DATA_AGENT_SLACK_OIDC_CLIENT_ID`、`DATA_AGENT_SLACK_OIDC_CLIENT_SECRET`、`[server].public_url`（登录回调、`!configure` 和"在网页打开"的链接）、`DATA_AGENT_SESSION_KEY`（签名会话的密钥，cloud 缺它拒绝启动）。
8. "是否要 @ 才回复"归 161，默认值保持现有触发规则（`tests/acceptance/test_im_triggers.py` 钉住的行为）。
9. 临时覆盖的生效范围：模型、effort、数据源、MCP 一律对整个线程生效，直到再换。
10. 覆盖记进 146 的 `config` 事件（覆盖是生效配置的一部分），不另加事件；161 不改 `agent.py`。
11. 单独的 `data-agent run`：配了 `[server].db_path` 且文件存在时读组织层，否则只读文件；`config show` 默认显示组织层，`--workspace`、`--channel`、`--user` 选看某个作用域。
12. local 模式不登录、不发 Cookie；Q8 里"local 不带 Secure"作废。
13. 159 加 Blocked by 158。Sign in with Slack 用 `im` extra 里已有的 `slack_sdk`；云端镜像装 `data-agent[im]`（155 照写）；不新增依赖。
14. Telegram 私信发不出（用户没先和 bot 私聊过）时，在群里回一句提示"先私聊 bot 一次"，不带链接。

15. 网页发起的运行，所有者由 162 在发起时记进会话索引。
16. 单独的 `data-agent run` 只在配置里**明确写了** `[server].db_path` 时读数据库，不从 `runs_dir` 推默认路径（细化第 11 条）。
17. 157 契约里剩下的细节（覆盖语法、Cookie 名与有效期与 SameSite、路由路径、403 还是 404）由 157 提、人审 157 时定。
18. 会话索引里没有的运行（命令行发起的、这次改动之前的）：只有组织管理员能在网页看。

### 后续（排在后面，要做）

- 界面里新增数据源连接（S3）。
- 频道里用本人自己的连接器和凭据做本人任务（S2 的例外）。
- 在设置页里添加 Slack 工作区（token 加密存储，和 S3 一起）。
- Discord OAuth、Telegram Login Widget 登录网页。
- 用平台自带的管理员角色（Discord Manage Server、Telegram 群管理员）决定谁能改设置。
- 陌生人私聊的配对码批准（照 Hermes、OpenClaw）。
- Telegram、Discord 的会话按平台成员身份在网页上看（等它们的网页登录做好）。
- Postgres 存储（照 nao 用 `DB_URI` 切换）。
- Slack 里加粗夹行内代码显示字面 `**`：`im/slack.py` `convert_text` 先按 `INLINE_CODE` 切段再跑 `BOLD`，成对的 `**` 被拆开（2026-12-12 部署后检查发现，161 Comments）。
- git 上下文来源第一次拉取就失败时（令牌缺 Contents 读权限、地址写错、仓库不可达），`data-agent web` 启动报错退出，容器反复重启，整个服务不可用（2026-12-13 线上实测，154 的检查里停了约 2 分钟）。154 只定了"拉失败时继续用上一次的内容"，没定"没有上一次"的情况。要定：首拉失败是拒绝启动，还是带着错误日志照常起、这几个键当作没配（运行时报明错误）。人 2026-12-13 定记进 backlog。

## 调研后定（2026-11-27，人确认"按证据支持的方式"）

起因：152 实测的两个阻塞点、141 合并前审查（上下文干净的 Opus 子 agent）和 Codex 的意见、141 在 `python:3.12-slim` 容器里的快照失败。人要求先调研"是我们的原因还是这种模式行不通、别人怎么做"再定。取证：`docs/research/2026-11-27-sandbox-skill-mount-and-orphans.md`、`docs/research/2026-11-27-context-docs-and-snapshot-guards.md`。四件都是我们的实现选择，模式本身可行。

1. **沙箱里的 Skill**：Docker 后端每次运行用 tar 流把 Skill（内置和 `[skills].dirs`）复制进沙箱里与 agent 侧相同的路径，不再 bind mount；tar 头写 uid 0 或去掉写权限，保证只读。镜像仍自包含。归新工单 cloud-deploy 163（等 147、152；155 等 163）。改用挂载的条件：运行中 Skill 必须实时更新，或 `[skills].dirs` 很大。
2. **孤儿沙箱清理**：owner 标签加实例 id 和开机 id，每个实例只清自己的；容器设存活上限兜底。同在 163。长期无人值守的 cloud 部署再考虑 Ryuk 式旁车。
3. **`[sources.*].docs`**：留在工作区外，agent 只读（提示词给路径、`workspace_guard` 放行读拒绝写、Docker 沙箱只读挂载、小文件可进提示词）；CLI 和网页一样，不复制进工作区。148 的 Authority 随之调整，141 的 `test_config_prompts.py` 那条改成钉这个行为。
4. **快照守门**：用途只是证明迁移第一步新旧机制一致；146 合入后完成任务，之后的重录归主会话（迁移第二步或有意的 Skill 改动），审 diff、记进工单；146 合入前不合入改 `skills/` 的提交。两处实现缺陷直接修：路径替换认路径边界；Skill 哈希照 Harbor 先过滤（`__pycache__`、`*.pyc`、gitignore）再算内容哈希，快照记真实指纹。

**主会话照审查意见直接定的**（规则已定，不另问）：契约第 5 项不钉"多余的 `config` 字段静默忽略"（Q8"拒绝、不悄悄改"），旧表单删掉这个字段、删掉那条测试；每次运行写的配置文件里不能有展开后的密钥；143 不接 `--dbt-target`/`--network`；144、146 保留守门依赖的接口；146 保留 `load_config(EffectiveConfig)`；147 补"列出 Claude Code MCP 服务器和工具"的单元测试。

## 145 实测后定（2026-11-28，人确认）

起因：145 自己加了三条 spec 没写的规则；服务器实测发现 env 文件的 `DATA_AGENT_MODEL` 悄悄盖过 `[roles].main`。

1. 几个角色的模型价格不同时，花费每一项取其中最高价（只会高估，上限不会被突破）。
2. 模型有一项单价是 0 时，不给 SDK 备用上限，只剩价格表的上限（SDK 用自己的兜底价会提前停）。
3. `small`/`verifier` 写了和 `main` 不同的端点或密钥时拒绝（退出码 2，点名键），不悄悄忽略。
4. `DATA_AGENT_MODEL` 盖过了文件里设的 `[roles].main` 时，运行打一条警告（stderr 加 `warning` 事件），`config show` 也标出来；优先级不变。

## 主会话定（2026-11-28，照"主会话只编排、推不出的选择记下供人事后看"；人可推翻）

1. **SDK 备用上限的算法**（145 退回第 2 轮，Codex P2）：每项单价的比例取 max(兜底价, 本模型价) ÷ 本模型价，输入一侧先乘缓存写入系数 1.25。和 145 验收第 4 条"按兜底价与该模型价之比的最大值放大"字面不同，只在所有单价都不低于兜底价（Claude 模型）时有差别；保住"备用上限不先于预算停下"的本意，DeepSeek 默认值和所有验收断言不变。
2. **`config show` 选看工作区作用域的参数叫 `--im-workspace`**（157 交回第 1 条）：`--workspace DIR` 保留 143 的意思（找项目级配置的目录，141 已钉）；工作区按 S5 可以是 Slack 工作区、Discord 服务器或一个 Telegram bot，名字不写死 Slack。158 照这个名字做。
3. **覆盖记进 `config` 事件**（157 交回第 2 条）：161 加 Blocked by 146；157 在退回时补一条读真实 `config` 事件的验收测试（标 `TICKET_161`，事件格式照 141 的 `test_config_event.py`），现有"断言每回合 `--config` 文件内容"的替代断言保留。
4. **157 提的契约细节照提议定**（定的细节第 17 条）：路由 `/auth/slack/login`、`/auth/slack/callback`、`/auth/token`、`GET /api/me`、`/api/settings`（含 `/history`、`/use-file`）；OIDC `state` 不对 400、没登记的工作区 403；Cookie `data_agent_session`，`HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=604800`；覆盖语法 `model= / effort= / source= / mcp=a,b` 放消息开头、空格分隔、`=default` 撤销、只有覆盖没有正文的消息只确认不起回合；看不到的运行 403；新键 `chat.sources`、`chat.mcp`、`chat.require_mention`、`instructions.text`、`[server].db_path`、`[server].org_admins`、`[server].public_url`、`[policy].max_budget_usd`、`[policy].behavior_admins_only`、`[im.slack].team_id`。
5. **157 的反向检查缺口**：160–162 组没有参考实现可做反向检查，接受；合并前的上下文干净复核专门查这三组有没有恒真或误报的守门。
6. **docs 和工作区互相包含时拒绝开跑**（148 交回）：照"调研后定"第 3 条（docs 留在工作区外、只读）；Docker 工作区挂载可写，docs 包在工作区里就保证不了只读。报错写明把 docs 移到工作区外。
7. **147 交回的几处**（2026-11-28 按 158 第 2 轮实测改：`strict_mcp_config` 只在这次运行挂了 Claude Code 配置文件里**全部**服务器时关，`chat.mcp` 或 `allowedTools = []` 留下任何一个没挂就开；CLI 2.1.330 实测不开 strict 时没传的服务器也会起来。改成总是开要改 141 后的验收测试 `test_config_skills.py:240`，归对齐会话。全挂时 claude.ai 连接器、用户插件的 MCP 服务器会不会也被加载，未确认，进后续清单）：原写法——`strict_mcp_config` 只在挂了用户的 Claude Code 服务器时关（spec 写"产品运行不再设"；关着时 CLI 会自己读 `~/.claude.json` 起用户的服务器，`claude_code_config = false` 时不该起），其他时候照旧开；`[skills].dirs` 在 `tool = false` 时替换内置 Skill（146 的含义，评测冻结旧 Skill 要用）保留，写进 setup.md 作已知限制；`cli.py`、`docs/setup.md` 超出 Authority 的改动接受。
8. **后续（排在后面）**：`[skills].preload` 能写用户自己的 Skill（现在只认内置）；Skill 文本的迁移第二步（`dbt-workflow` 的"loaded below this one"、`dbt-write` 的"Loaded at Step 2"，`sql-workflow` 没提示加载方言 Skill），改 `skills/` 时由主会话重录快照、审 diff。
9. **"交给运行"的检验方式**（157 第 2 轮）：设置作用到运行，用运行自己的启动参数重跑 `data-agent run`、在 SDK 客户端处看会话（MCP 服务器、数据服务器的参数和配置文件、提示词）来查；所以 158/161 要在运行的参数和配置里落实，不只在网页或 IM 进程里。频道关掉的数据源也不写进数据服务器的 `--config` 文件（纵深防御；spec S1/S4 只说频道挑数据源、消息不能新开访问）。
10. **插件自带的 MCP 服务器**（147 退回第 1 轮，Codex P2）：先拒绝声明了 MCP 服务器的插件（插件里的 `.mcp.json` 或清单的 `mcpServers`），退出 2、点名插件和文件。理由：挂了 Claude Code 服务器时 `strict_mcp_config` 关着，插件的 stdio 服务器可能被 CLI 起来、拿到 CLI 的整个环境，且它的工具不在允许列表里（`dontAsk` 下会被拒，用不了）。"支持插件的 MCP 服务器（定允许列表规矩、实测 CLI 的命名）"进后续清单。
11. **153 交回的理解**：cloud 下 `web --network` 也拒（联网只能在配置文件里开，Q7）；文件写 `[policy].dbt_target = "task"` 解开 cloud 的 dbt 锁（Q7"默认锁定"）；cloud 下 `mcp-server --sandbox local` 也拒；`/openapi.json`、`/docs`、`/redoc` 不要凭据（只有路由形状），要不要关归 159。
12. **文件工具可读 Skill 和插件目录**（147 退回第 2 轮，Codex）：Skill 工具开时，`workspace_guard` 的 `read_dirs` 加上每个 Skill 挂载（Skill 写的路径和真实路径）和启用的插件目录；只读，凭据文件照旧拒绝。Skill 要读自己的文件；本地运行不对这些目录查 DuckDB 文件，同 148 的 docs。
13. **158 自定的规则**：环境变量和命令行的值高于存储（同高于文件）；`run` 只在明确写了 `[server].db_path` 时读库，`config show` 另会退到 `<runs_dir>/settings.sqlite`；播种的改动记录用户记作 `config:files`；组织层存的值违反 `[policy]` 时 `web` 启动只警告、每次运行 400（可在 160 的界面改）；存的 `sandbox.network` 盖过文件、不盖 `--no-network` 和 `[policy]`；消息里的 `chat.sources`/`chat.mcp` 覆盖只能收窄；存的 `roles.*` 必须是登记过的 `[models.*]`；IM 回合在 161 之前只按组织层解析。
14. **uid 0 下的 Skill 副本**（163）：data-agent 以 root 运行时沙箱也是 root，能改它那份 Skill 副本（只是这次运行自己的，不碰宿主）；记为已知限制，产品镜像以非 root 运行（155）。不拒绝 uid 0（会把本机 Linux 的 root 用户也拒掉）。沙箱容器存活上限 24 小时。
15. **git 值只能写在文件里**（154 合并 158 后）：`skills.dirs`、`instructions.files`、`sources.*.docs` 的 git 值只认部署层的配置文件（服务器只拉文件里的）；设置存储（任何作用域）写 git 值时拒绝，点名键。存储里按原样存的文件值由 `with_pulls` 换成最新拉取的路径；解析时 git 键一律用文件的值，存储里播种的副本忽略（改了文件里的 git 地址或 ref 不需要 `use_file`）。
16. **159 与 162 之间的暴露**：159 合入后、162 合入前，登录的 Slack 工作区成员能看到、取消、插话到所有运行。先合 159；162 合入前 cloud 部署不接 Slack（160 实测：cloud 配了 `[im.slack]` 就强制 Slack 登录，所以连 Slack bot 也不能接）（`docs/deploy.md` 写明，归 160），162 合入后删掉这句。
17. **159 自定的规则**：组织管理员（`[server].org_admins`、管理令牌、local 模式）能改组织层、所有工作区层和频道层，不能改别人的个人层；不在频道里的工作区管理员也能改该频道的行为类键；Discord、Telegram 频道的行为类键只有组织管理员能改，本人可改自己的个人层；登录来源工作区和要改的作用域不一致直接拒绝；被删的 Slack 用户算非管理员，Slack 出错一律拒绝且不缓存；登录和会话 Cookie 只在 cloud 模式开；管理令牌换的会话存令牌的密钥指纹，换令牌旧会话失效；配置里不再登记的工作区的会话失效；`chat.require_mention` 由 159 先加进 schema（bool、无默认、行为类），161 接着用。
18. **161 自定的规则**：1. **`model=` is refused when `DATA_AGENT_MODEL` is set.** The run re-applies that variable over its config file, so the override would be dropped without notice. 2. **Overrides may not contain `$`.** 3. **Announcements poll the change records** (`changes_after` on 158's store, slightly outside the Authority wording). This is what lets changes written outside the settings page get announced, and it needs no hook in `web/app.py`. 4. **`/new` clears the thread's overrides and pins it again.** 5. **With `workspaces`, `[im.slack]` may not have its own token keys.** `configs["slack"]` carries the first workspace's tokens. 后续：多 Slack 工作区时 Sign in with Slack 认每个工作区的 `team_id`、权限检查用对应工作区的 bot token（`cli.web_login`）。
19. **160 实现者自定**：1. A new `GET /auth/methods` route; nothing told the page whether Slack sign-in exists. 2. Writer labels in the history when no single person writes: `local:web` (local mode) and `admin:token` (the admin token). 3. Read rule: anyone signed in reads the org layer; a workspace and its channels are readable by people signed in from that workspace; a personal layer by its owner; org admins read everything. Otherwise 403. 4. `PUT` with `value: null` takes the layer's value away (Reset). 5. Extra fields: `type`, `choices` and `resettable` on each key, `errors` on the layer, `open` on each source. 6. Mismatches are returned only for the org layer. 7. The settings page lists all data sources with an `open` flag, against the ticket's "只列开放的": an editor needs the full set to change `chat.sources`. The run form lists only open sources. 8. `/api/options` has no MCP list; the form doesn't pick MCP servers. 9. The token form shows only when the server has no Slack sign-in. 10. Clearing a list that has items saves `[]` (opens nothing); taking the value away is Reset.
20. **160 退回第 1 轮的实现者自定**：1. Keys go over the settings API as TOML-quoted dotted keys, checked strictly both ways; any other form gets 422. 2. List settings are edited one item per line, kept exactly as written. 3. One change at a time per settings page. 4. The return address is used only when the page loads at `/`, instead of being cleared when `/api/me` succeeds. 5. A git-valued key shows its git value as written, not the pull's path.
21. **162 自定的规则**：1. Cancelling needs only view permission. Whoever can see an IM run can stop it from the web, the same as in the thread. I first refused IM cancels, but eng:code-review pointed out that with one run at a time, a stuck IM turn would then block the web form. 2. Someone else's web conversation is 403 for viewing, sending and cancelling. 3. When a store exists, an empty conversation not made on the web is treated as a chat platform's: posting to it is 403. Side effect: an empty web conversation made before 162 can't be posted to.
22. **后续（排在后面）**：设置存储按运行时的规则检查 MCP 服务器名（今天收下 `bad__name`、带点的名字）；运行页收到 403 时的前端提示；`cli.py` `open_servers` 报"no MCP server … in <file>"时名字用 `repr`（空名或空白名现在显示成空）。
    - 21 补（162 退回第 1 轮）：有登录（cloud）时，不是网页建的对话不论有没有轮都只读；local 模式和只用管理令牌不接 Slack 的部署不做这项检查；已进索引的 IM 轮任何模式都只读。
