# data-agent

[English](README.md) · [中文博客](https://kevinwangsheng.github.io/my-blog/notes/data-agent/)

一个开源、可自托管的 data agent。给它一个业务问题或一个 dbt 任务，它会探索数据库，通过只读网关编写并执行 SQL，任务需要时修改 dbt 项目，最后给出答案并写明所做的假设。

它是基于 Claude Agent SDK 的命令行 agent，可以跑在任何提供 Anthropic 兼容接口的模型上。下文所有数据都用 `deepseek-flash` 测得。

**在线版：<https://kevinwangsheng.github.io/data-agent/>**。它逐步回放真实运行，并展示评测结果。在线版只读，不能发起运行。

![Web UI demo: step-by-step run replay with sandbox_exec and dbt_execute panels, plus multi-turn chat with a network toggle](docs/assets/demo.gif)

[![视频（60 秒）：提问后拿到结果表和图表、dbt 验证闭环从 FAIL 到 PASS、Slack 与 Memory、评测页面](docs/assets/video-poster.jpg)](https://github.com/kevinWangSheng/data-agent/releases/tag/showcase-video-2026-12)

上面的 60 秒视频是 [showcase-video-2026-12 release](https://github.com/kevinWangSheng/data-agent/releases/tag/showcase-video-2026-12) 里的 `main.mp4`。

## 结果

| 榜单 | 分数 | 运行次数 | API 费用 | 提交 |
|---|---|---|---|---|
| [data-eng-bench](https://github.com/Snowflake-Labs/data-eng-bench)（103 个 dbt 任务） | 准确率 64.1% ± 1.6，pass@3 0.748 | 103 个任务 × 3 | $15.16 | [PR #20](https://github.com/Snowflake-Labs/data-eng-bench/pull/20)，未合并 |
| [DataAgentBench](https://github.com/ucbepic/DataAgentBench)（54 个查询，12 个数据集） | Pass@1 0.7421（盲跑），使用榜单官方提示 | 54 个查询 × 5 | $5.16 | 已上榜（[PR #150](https://github.com/ucbepic/DataAgentBench/pull/150)） |
| [LiveSQLBench](https://livesqlbench.ai) Base-Full v1（600 个任务：411 个 SELECT，189 个管理题） | 40.7% ± 0.8（3 次运行的均值：39.8 / 41.5 / 40.7） | 600 个任务 × 3 | $29.62 | 第 2 次运行（41.5）已于 2026-12-06 提交，等待上榜 |

三项分数都是本地运行，用各榜单自己的脚本评分（LiveSQLBench 用的是其官方评分器的移植版）。DataAgentBench 的维护者重新评了提交的运行，并在 2026-12-01 把它加进榜单；另外两份提交还在等维护者处理。下文把一个任务跑一次称为一次 trial。

这些分数是在 [Memory](#memory) 出现之前测的，之后没有重跑。它们仍按原样报告，因为现在所有评测入口都强制关闭 Memory：之后的评测运行既不读取、也不提出记忆。（之前那些运行期间，CLI 自己的 memory 目录是否为空没有核查，所以不以此为论据。）

- **data-eng-bench**：用 `no-verifiers` 配置运行（见下文）。按难度分：easy 100%（3 个任务），medium 70.9%，hard 57.8%，very hard 45.8%。309 次 trial 及其轨迹都公开在 Harbor Hub 上。
- **DataAgentBench**：开启 Skills 运行，用的是榜单自己的工具服务器（它的数据库工具和一个 Python 沙箱），而不是下文介绍的工具。提交的分数是盲跑结果，跑的时候还没看过任何 DataAgentBench 的结果。之后又做了两轮通用改动，改动前看过这个榜单的失败案例和其他提交的说明，两轮分别得到 0.7588 和 0.7639。按榜单的定义，这两轮属于调过的 prompt，所以只在这里和[评测报告](docs/report.md)中报告，没有提交。费用是提交那份配置的费用。270 条轨迹在 [release](https://github.com/kevinWangSheng/data-agent/releases/tag/dab-submission-2026-11-13) 里。
- **LiveSQLBench**：只用 `deepseek-flash`，在 commit `25c83c0` 上。配置先在 Base-Lite 上定好（开发集，见[下文](#消融实验说明了什么)），然后在 Base-Full 上跑了 3 次，每次全部 600 个任务；Base-Full 上只看汇总分数。每次运行的任务正确率：总体 39.8 / 41.5 / 40.7，SELECT 35.3 / 36.5 / 36.0，管理题 49.7 / 52.4 / 50.8；均值 40.7% ± 0.8（sd）。最好的一次，第 2 次运行（41.5），于 2026-12-06 以团队 "shenghui"、方法 "sh-da" 提交到榜单；目前还没上榜，所以应该拿均值做比较。费用是 1,800 次 trial 共计 $29.62（每次 trial 约 $0.016，大部分按 DeepSeek 的错峰半价计；按标价约每次 $0.032）。作为参照，2026-11-23 官方榜单的第 4、5 名分别是 42.83 和 41.33（榜单标注为 "Base"，是指 Base-Lite 还是 Base-Full 未经确认）。
- **你自己的 Postgres 和 dbt 项目**：在 dbt Labs 的 `jaffle_shop` 上配本地 Postgres，7 个用例（3 个问题、2 个 dbt 改动、2 个必须拒绝的直接写库请求）在 commit `71a5bcc` 上 7/7 通过，花费 $0.14（`python -m evals jaffle`；详见[评测报告](docs/report.md#postgres-and-dbt-outside-the-benchmarks)）。

https://github.com/user-attachments/assets/32e872e4-cc93-454d-af8f-e36649b6ae9e

## 快速上手

你需要 Python 3.12、[uv](https://docs.astral.sh/uv/)、Docker，以及一个以 Anthropic API 格式提供服务的模型的 API key。默认端点是 DeepSeek 的。agent 在每次运行专属的 Docker 容器里执行 shell 命令和代码（`--sandbox docker`，默认值），镜像用 `make sandbox-image` 构建一次即可；没有 Docker 时，运行会以退出码 2 停止。

```bash
git clone https://github.com/kevinWangSheng/data-agent && cd data-agent
uv sync
export DATA_AGENT_API_KEY=...        # optional: DATA_AGENT_BASE_URL, DATA_AGENT_MODEL
make sandbox-image                   # the container image sandbox_exec runs in

# Build the small sample database (a shop with deliberately dirty keys and enum values).
uv run python -c "import duckdb; duckdb.connect('shop.duckdb').execute(open('tests/fixtures/shop.sql').read())"

mkdir -p work events
uv run data-agent run --type query --config no-verifiers \
  --duckdb shop.duckdb --workspace work --events-dir events \
  --task "Which customer tier has the highest total amount of completed orders, and how much is it?"
```

这次运行在 2026-11-15 的输出（22 秒，13 轮，$0.007）：

```text
**Gold — 710.00**

Assumptions:
- Tier values "Gold", "GOLD" and "gold_tier" are the same tier; "Silver"/"silver" likewise.
- Order statuses "completed", "Completed" and "COMPLETE" all count as completed orders.
- Amounts are summed per order from the order-level table, so no item-level duplication inflates the total.
```

要用你自己的数据，把 `--duckdb FILE` 换成 `--postgres-env VAR`，其中 `VAR` 是一个存着 Postgres URL 的环境变量的名字。做 dbt 任务时，用 `--type dbt`，并把 `--workspace` 指向 dbt 项目。容器会挂载 workspace，所以 DuckDB 文件必须放在 workspace 之外（放在里面的话，运行会拒绝）。dbt 只写入本次运行专属的 schema（`da_run_<run id>`，即默认的 `--dbt-target scratch`），从不写项目的生产 schema；`--dbt-target task` 使用项目自己的 profile，写到它指向的位置，榜单运行就是这样做的。agent 看到的表清单、catalog 和值字典会略去其他运行的 `da_run_*` schema（每次运行结束后它们会保留），只显示本次运行自己的，包括自定义 schema 的变体。`events/` 里每次运行有一个 JSONL 文件，记录每次工具调用、每条 SQL 语句、token 数和费用。`data-agent run` 默认离线，除非加 `--network`：这会给 agent WebSearch、WebFetch，以及一个能联网的容器。

### Web UI

`data-agent web` 默认在本机回环地址上提供一个页面（带管理员 token 的云端部署见 [docs/deploy.md](docs/deploy.md)）。你在页面上提交任务，然后实时逐步看运行过程。你也可以取消运行，或从运行列表打开任何一次以前的运行。本地 UI 还有一个对话视图，支持多轮追问、agent 需要输入时提出澄清问题，以及在运行中途引导方向。在 `PATH` 上有 [pnpm](https://pnpm.io/) 的环境里构建的 wheel 会带上构建好的页面，所以从它安装不需要 Node。从源码 checkout 使用时，先构建一次页面：

```bash
pnpm --dir web install && pnpm --dir web build:local

cat > config.toml <<'EOF'
[server]
runs_dir = "runs-web"   # relative to this file; --runs-dir overrides it

[sources.shop]
kind = "duckdb"
path = "shop.duckdb"
EOF

mkdir -p runs-web
uv run data-agent web --config config.toml   # http://127.0.0.1:8765
```

表单只按名字列出数据源。Postgres 数据源写的是存放其 URL 的环境变量名（`kind = "postgres"`，`env = "VAR"`），所以 URL 只留在服务器的环境里。用于 dbt 任务的数据源再加上 `dbt_project = "DIR"`。每次 dbt 运行都在该项目的一份独立副本上工作。没有 `[sources.*]` 表时，页面仍能列出和回放运行，但不能发起运行。用 `data-agent run --events-dir runs-web/<name>` 发起的运行也会出现在列表里。同一时间只跑一个运行。表单不选消融配置：每次运行都用服务器的配置，除非配置关掉某一层，否则所有层都开着，表单会显示配置摘要（层、模型、effort、上限、网络）。配置中的 `[limits]`、`[sandbox]`、`[sources.<name>]` 上限、`[policy]`、`[server]` 和 `[trace]` 各个键及其默认值列在 [docs/setup.md](docs/setup.md#上限沙箱数据源策略服务器与追踪工单-144) 里。

从页面发起的运行默认联网，UI 里有一个开关可以关掉网络。`data-agent web --no-network` 对整个服务器关闭网络：从页面发起的运行、对话和 IM 机器人都拿不到网络，请求联网的请求会被拒绝（HTTP 409；取消勾选开关即可）。联网时，agent 能用 WebSearch 和 WebFetch，它的容器也能访问网络（比如 `pip install` 一个包）。这样它查询过的数据就可能通过它的代码或网络请求离开本机。从页面发起的运行总是使用 Docker 沙箱，dbt 运行只写入它自己的 schema（`da_run_<run id>`），从不写项目的生产 schema。

要用 Docker Compose 在服务器上运行（云端模式：需要管理员 token，默认不联网），见 [docs/deploy.md](docs/deploy.md)。

https://github.com/user-attachments/assets/c6967a61-5ecd-4408-aa6f-8506abfef808

### Slack

配置文件里有 `[im.slack]` 表时，`data-agent web` 进程还会启动一个 Slack 机器人。机器人使用 Socket Mode，所以不需要公网地址。在允许名单上的人可以直接给它发消息，或在频道里 @ 它。它在消息的 thread 里回答，在这个 thread 里回复就是继续同一个对话。这些对话就是 Web UI 自己的对话：它们显示在 Web UI 的对话列表里，也可以在那里回放。Slack 相关的库是一个可选 extra：

```bash
uv sync --extra im          # an installed wheel: the extra data-agent[im]

cat >> config.toml <<'EOF'

[im.slack]
bot_token_env = "DATA_AGENT_SLACK_BOT_TOKEN"   # the bot token (xoxb-...)
app_token_env = "DATA_AGENT_SLACK_APP_TOKEN"   # the app-level token for Socket Mode (xapp-...)
allowed_users = ["U012ABCDEF"]                 # Slack member ids
EOF

uv run data-agent web --config config.toml
```

- **配置里只写变量名。** 每个变量名必须以 `DATA_AGENT_SLACK_` 开头，token 的值只放在环境里。变量缺失、`allowed_users` 列表为空，或变量名用了别的前缀，服务器都会拒绝启动，报错里会写明是哪个平台。运行启动时不带这些变量，所以任何运行和事件文件里都不会出现 Slack token。
- **允许名单。** 只有名单上的用户能发起一轮对话、引导、停止或按按钮。其他人直接给机器人发消息时，机器人会告诉他自己的 member id，方便他申请加入名单。在频道里，机器人会忽略这些人。机器人在它被邀请进的每个频道里都会回答，谁能看到回答由频道自己的成员决定。
- **一轮对话。** 每轮对话发一条状态消息，随着步骤推进大约每两秒更新一次，并带一个 Stop 按钮。在 thread 里输入 `stop` 也能停止这一轮。澄清问题把选项列成编号的行，每个编号对应一个按钮；你也可以直接输入回答。答案以单独的消息发出，按段落拆分。表格转成代码块，最多 20 行，并给出总行数。
- **错误。** 运行失败时，机器人会说明原因（模型调用、预算或轮数上限），并给出运行 id。如果机器人连不上 Slack，它只写一行日志；Web UI 照常工作。

已知限制：

- 恰好在一轮结束时发的消息会被算作引导，但永远到不了那一轮。Web UI 也有同样的限制。
- 频道里的回答，频道的每个成员都能看到。
- 每个问题都要花模型费用，而且没有按对话设置的花费上限。
- Slack 里不画图。机器人会说明一个回答里有几张图，你可以在 Web UI 里看。
- 用 Socket Mode 的应用不能上架公开的 Slack Marketplace。

Slack 应用的设置（scopes、events、tokens）见 [docs/setup.md](docs/setup.md#slack-机器人工单-131)。

### Telegram

配置文件里有 `[im.telegram]` 表时，`data-agent web` 还会在同一个进程里启动一个 Telegram 机器人。它用长轮询，所以同样不需要公网地址；和 Slack 机器人一样，它和 Web UI 共用对话。Telegram 聊天没有 thread，所以每个聊天只有一个当前对话：聊天里的每条消息都接着这个对话，直到有人发 `/new`。同一个 extra 也会安装 Telegram 库（aiogram）：

```bash
uv sync --extra im

cat >> config.toml <<'EOF'

[im.telegram]
bot_token_env = "DATA_AGENT_TELEGRAM_BOT_TOKEN"   # the token @BotFather gave
allowed_users = [123456789]                       # Telegram user ids (numbers)
EOF

uv run data-agent web --config config.toml
```

一份配置可以同时有 `[im.slack]` 和 `[im.telegram]` 两个表，这时两个机器人都会运行。

- **配置里只写变量名。** 变量名必须以 `DATA_AGENT_TELEGRAM_` 开头；token 只放在环境里，运行启动时不带它。
- **允许名单**里写的是数字 user id。其他人私聊机器人时，机器人会告诉他自己的 id；在群里，机器人会忽略这些人。
- **`/new`** 在当前聊天里开始一个新对话。跟在它后面的文字，比如 `/new revenue by month?`，就是新对话的第一个问题。机器人会把 `/new` 列在 Telegram 的命令菜单里。在群里要发 `/new@its_username`：群里单发 `/new` 并没有提到机器人，机器人会忽略它。
- **`/start`** 是有人打开机器人时 Telegram 自动发送的，它不会发起问题，也不会得到回复，对不在允许名单上的人也一样：他们发任何别的消息后才会看到自己的 user id。
- **在群里**，机器人只回答提到它（`@its_username`）或回复它某条消息的消息，别的都不回：因为没有 thread，每次追问都要 @ 它或回复它。在私聊里，它回答每一条消息。
- **一轮对话**和 Slack 上一样：一条状态消息大约每秒更新一次，带 Stop 按钮；可以在聊天里输入 `stop`；澄清问题用编号按钮；答案按段落拆成多条消息，每条最多 4,000 个字符。

已知限制：

- 不支持论坛话题（Forum topics）。话题里的消息会被当成群里的普通消息处理，机器人的回复发到群里，不在话题里。
- 关掉 Group Privacy 后（设置步骤要求这样做），机器人会收到所在群的每条消息，但只回答提到它或回复它的消息。
- 每个问题都要花模型费用，而且没有按对话设置的花费上限。
- Telegram 里不画图；机器人会说明一个回答里有几张图。

创建机器人和关掉 Group Privacy 的步骤见 [docs/setup.md](docs/setup.md#telegram-机器人工单-132)。

### Discord

同一份配置文件还可以启动一个 Discord 机器人，单独运行或和其他机器人一起运行都可以：加一个 `[im.discord]` 表。机器人连接 Discord 的 gateway，所以同样不需要公网地址。它用同一个 extra（`uv sync --extra im`），和 Slack 一样，它的对话就是 Web UI 自己的对话。

```toml
[im.discord]
bot_token_env = "DATA_AGENT_DISCORD_BOT_TOKEN"   # the bot token from the Developer Portal
allowed_users = ["123456789012345678"]           # Discord user ids, written as strings
```

- **在服务器频道里**，@ 机器人（`@data-agent how many orders last month?`）。它会从你的消息建一个 thread，在里面回答。这个 thread 里的消息都进同一个对话，不用再 @ 它。在论坛帖子里（帖子本身就是 thread），它直接在帖子里回答。回复机器人的某条消息并开启 ping，也算 @ 它；`@everyone`、`@here` 和角色提及不算。
- **在私信里**，每条消息都进这个聊天的当前对话。`/new` 斜杠命令结束当前对话，下一条消息开始新对话。在机器人的某个 thread 里用 `/new`，同样结束那个 thread 的对话，下一条消息开始新对话。
- **允许名单、一轮对话、错误。** 这些和 Slack 上一样（见上文）。状态消息带 Stop 按钮，大约每两秒更新一次。澄清问题每个选项一个按钮。不在名单上的人发私信时，机器人会告诉他自己的 user id。在频道里，机器人会忽略这些人，也不建 thread。机器人写的任何内容都不会通知别人：回答里的 `@everyone` 只是普通文本。
- 文件里只写变量名，以 `DATA_AGENT_DISCORD_` 开头。运行启动时不带它，所以任何运行和事件文件里都不会出现 Discord token。

已知限制：

- 机器人建的 thread，所有能看到所在频道的人都能看到。
- 每个问题都要花模型费用，而且没有按对话设置的花费上限。
- 在已被 Discord 归档的 thread 里（一天没有消息后）回复，目前还未确认是否可行。Discord 文档说，除非管理员锁定了 thread，发消息会取消归档。文档还说在那里不能用 `/new`。等实测来确认。
- 如果机器人建不了 thread（没有权限，或频道不支持 thread），它会在频道里以回复你消息的方式回答。这时在频道里每次新的 @ 都会开始一个新对话。
- Discord 里不画图，和 Slack 一样。

Discord 应用的设置（intent、scopes、权限、token）见 [docs/setup.md](docs/setup.md#discord-机器人工单-133)。

### Memory

Memory 让 agent 跨对话保留它对某个数据源的了解：用户说过的定义（"大订单是指金额至少 100 的订单"）、数据源用户们共同的约定、哪张表放什么，或者在数据里发现的坑。Memory 按数据源划分，由整个部署共享。只有组织管理员批准后才会存下来。

1. 在对话中，agent 可以用它的 `remember` 工具提出一条记忆，并引用用户的消息或本次运行的某次查询作为证据。大多数运行不会提出任何记忆。
2. 运行顺利结束时，服务器检查每条提议（证据、数据源、每次运行最多 3 条、不重复），并存为待批准。失败、被取消或超时的运行会丢弃它的提议。对话页面在每轮对话下面显示是否存下了提议。
3. 组织管理员在设置页的 Memory 部分批准、拒绝、编辑或删除记忆，每条待批准的提议都会显示其证据。其他人只能看到自己有权使用的数据源的生效记忆。
4. 之后的每轮对话开始时，会拿到它可用的数据源已批准记忆的快照，通过 Claude Code 的 auto memory 交给 agent（每个数据源上限 6 KB、40 行）。

在服务器的配置文件里打开它：

```toml
[memory]
enabled = true
```

它只作用于服务器发起的对话（Web 对话页面和 Slack），而且只在用 Docker 沙箱时可用：设置 `[sandbox].backend = "local"` 时服务器拒绝启动。单独的 `data-agent run`、Web UI 的单次运行表单、Telegram、Discord 以及所有评测入口都关闭 Memory。改动只承诺作用于改动之后开始的对话；关掉 Memory 不会移除某个对话之前几轮已经读到的内容。详见 [docs/setup.md](docs/setup.md#memory工单-175181)。

https://github.com/user-attachments/assets/c1e403c9-2d32-4861-93f0-6b09a71001e1

### 在 Langfuse 里看追踪（可选）

每次运行还可以作为一条 trace 导出到 [Langfuse](https://langfuse.com/)。trace 把每次模型请求（token、费用、首 token 时间）、工具调用和 verifier 子 agent 显示成一棵树。三个变量都要设置；缺任何一个，都不会导出，不会开端口，也不会发请求：

```bash
export DATA_AGENT_LANGFUSE_PUBLIC_KEY=pk-lf-...
export DATA_AGENT_LANGFUSE_SECRET_KEY=sk-lf-...
export DATA_AGENT_LANGFUSE_BASE_URL=https://us.cloud.langfuse.com
uv run data-agent run ...                          # the event file gets a `trace` event with the link
uv run data-agent trace-check runs/x/run-....jsonl # the trace's structure as Langfuse received it
```

Langfuse Cloud 和自托管的 Langfuse 只差在 `DATA_AGENT_LANGFUSE_BASE_URL`；要自己托管，见 Langfuse 的 [Docker Compose 指南](https://langfuse.com/self-hosting/deployment/docker-compose)。Claude Code CLI 的 span 先发到运行进程内 `127.0.0.1` 上的一个中继，由它加上 key 再转发：CLI 从来看不到这些 key。

有两档（`data-agent run --trace-tier`）：

- `full`（默认值，Web UI 也用它）：记录所有内容（prompt、SQL、工具输出、查询结果、答案），但不包括凭据、模型端点和能识别机器的信息（`user.id`、`host.*`、`os.*`）。CLI 不导出工具输入和模型文本，所以运行会从自己的事件里补上：每个工具 span 带上那次调用的输入（`query_database` 的 SQL），模型的每条消息都是运行 span 下的一个 `assistant.message`（verifier 的消息会在 `parent` 里注明）。只把用公开演示数据（jaffle-shop、本仓库的 fixtures、公开榜单）的运行发到 Langfuse Cloud。
- `structure`：只记录白名单里的结构字段（span 名、耗时、token 数、工具名和模型名），id 匿名化。

运行的 span 带费用；它的 token 总数放在 metadata 里（`usage_total`），这样 Langfuse 对每次模型请求的 token 只算一次。

评测命令（`evals ablate`、`evals board`、`evals dab`、`evals jaffle`）只有加 `--trace` 才导出，而且只导出每个任务的第一次 trial。data-eng-bench 按任务在 `evals/manifest.json` 里的划分选档：dev 任务用 `full`，其余用 `structure`。DataAgentBench 没有留出集划分，用 `full`；jaffle-shop 不在 manifest 里，用 `structure`。

### 外部 MCP server

配置文件（`data-agent run --config` 或 `data-agent web --config`）里的 `[mcp]` 表能让 agent 用上你已经在用的 MCP server 的工具，比如 MongoDB 或 GitHub 的。可以指定一个文件，`[mcp] file = "FILE"`，其中 `FILE` 是放在仓库之外的 Claude Code / Cursor `mcpServers` JSON；也可以用同样的字段把 server 直接写成 `[mcp.servers.<name>]` 表；两者只能选一种。在常见格式之外加了一项：每个 server 要在 `allowedTools` 里列出 agent 可以调用的工具。

```json
{
  "mcpServers": {
    "github": {
      "type": "http",
      "url": "https://api.githubcopilot.com/mcp/readonly",
      "headers": {"Authorization": "Bearer ${DATA_AGENT_MCP_GITHUB_TOKEN}"},
      "allowedTools": ["*"]
    }
  }
}
```

- 传输方式：`stdio`（不写 `type` 时的默认值）和 `http`。用 `sse`、OAuth、未知类型或未知字段的 server 会被拒绝。有问题的 server 会让运行在会话开始前停止，退出码为 2，报错里写明是哪个 server。
- `allowedTools`：`["find", "aggregate"]` 允许这两个工具，`["*"]` 允许该 server 的所有工具。没有这个列表或列表为空的 server 不会挂载，运行会打印一条警告。不在列表上的工具会被拒绝。"只读"之类的工具注解不起任何作用。
- 凭据：在 `env` 或 `headers` 的值里写 `${DATA_AGENT_MCP_<NAME>}`，并在环境里设置这个变量。`data-agent` 只展开带这个前缀的变量，而且只在这两个地方展开。变量未设置、用了别的前缀，或在其他地方写 `${...}`，都会让运行停止。server 名 `data` 是保留名。名字只能用字母、数字、`-` 和 `_`，不能包含 `__`，也不能以 `_` 开头或结尾。事件文件会在所有出现的地方遮蔽每个被引用变量的值，所以只用这种方式引用密钥。`"true"` 这类普通设置直接写成字面值。
- 每个 stdio server 都通过 `data-agent mcp-launch` 启动。它从一个干净的环境开始（`PATH`、`HOME`、`LANG` 和其他几个基础变量），再加上 server 自己的 `env`。server 永远看不到模型 key、数据库 URL 或 Langfuse key。如果你的 Docker 需要 `DOCKER_HOST`，把它加到 server 的 `env` 里。
- 运行的 `version` 事件记录每个已挂载 server 的名字和允许列表，不记录文件里的其他内容。评测入口从不挂载外部 server。

完整的 MongoDB 和 GitHub 设置见 [`docs/setup.md`](docs/setup.md#外部-mcp-server工单-116)。

设置 `[mcp] claude_code_config = true` 后，你自己的 Claude Code MCP 配置里的 server（`~/.claude.json` 或 `$CLAUDE_CONFIG_DIR/.claude.json` 顶层的 `mcpServers`）也会加入，按原样交给 Claude Code CLI：除非有同名的 `[mcp.servers.<same name>]` 表给出 `allowedTools`，否则所有工具都允许；`${VAR}` 由 CLI 从它的完整环境里展开，和 Claude Code 的做法一样。`data-agent config show` 和 `version` 事件会列出这些 server 及其允许的工具。它们不受上面这些规则约束，也不在只读保证之内：见"局限"。

使用 `[mcp]` server 要自己承担的风险：

- 允许列表上的写工具（比如 MongoDB 的 `insert-many`）运行前不会询问。不要把写工具放进列表，或者用 server 自己的只读模式。
- stdio server 跑在本机，在沙箱之外。`--network` 限制不了它们的网络访问。
- 外部工具的输入和输出会写进事件文件。开启 trace 导出时，它们也会发到你的 Langfuse。

## 工作原理

![Architecture: a task goes to the main agent; Skills, context tools and a verifier are switchable layers; the database is reached only through data tools and a read-only gateway; the dbt project is the only write path; every run writes an event log](docs/assets/architecture.svg)

一个主 agent 跑一个任务。它上面有三层，每一层都是运行配置里的一个开关，所以每一层都可以关掉并单独测量：

- **Skills。** [`skills/`](skills/) 里的六个 `SKILL.md` 文件描述某类任务该怎么做：探索到什么程度、什么时候开始写、交付前检查什么。dbt 任务加载一个八步的 dbt 工作流，以及配套的编写和调试指南；查询任务加载一个 SQL 工作流。两者都会拿到对应数据库方言的指南。它们改编自 SignalPilot 的插件，之后又根据开发集（专门留出的 30 个榜单任务）上的失败做了修改。产品运行按需加载它们：`skills/` 是本地插件 `data-agent`，系统 prompt 里只放该任务类型的工作流 Skill，其他 Skill 由模型通过 Claude Code 的 Skill 工具去读。你自己的 Skill 目录（`[skills].dirs`）和插件（`[plugins].dirs`）也以同样方式加载（[`docs/setup.md`](docs/setup.md)）。评测会关掉 Skill 工具，并像以前一样预先加载该任务类型的所有 Skill。
- **上下文工具。** `discover` 返回引用和简短摘要，`hydrate` 展开一个引用，`dictionary_search` 从运行开始时建好的索引里查真实的列值。agent 从来不会被塞进整个 schema。
- **Verifier。** 在 dbt 运行中，一个只读子 agent 对照任务检查改过的模型。能算出来的事实来自工具，而不是它的判断：运行开始以来改了什么、列是否符合 contract、空值和重复键，以及按键和 verifier 自己写的参考查询做比较。何时派出它、主 agent 能否停止，由 harness 的 hook 决定。

https://github.com/user-attachments/assets/18a2d5fe-d88d-4d58-b137-aacefd147289

在这些层下面，每种配置都有以下部分（DataAgentBench 运行把数据工具换成了榜单自己的）：

- **只读网关。** 数据工具的每条 SQL 语句都会先被解析；DDL、DML 和危险函数会被拒绝，连接本身也是只读的。唯一的例外是 `trial_write`（默认关闭，见下文），它在一个总会回滚的事务里执行改动。
- **沙箱与 dbt_execute。** shell 命令和代码通过 `sandbox_exec` 在一个隔离环境里运行，那里没有数据库凭据，也没有数据库文件：每次运行一个 Docker 容器，或者用榜单自己的任务容器。查询结果以 CSV 文件的形式送到那里。agent 持久修改数据的唯一途径，是编辑 dbt 项目并用 `dbt_execute` 运行它，这是唯一持有连接 profile 的工具（ADR-0010）。
- **试运行写操作。** 数据源打开这个功能时，`trial_write` 可以预览一组改动：语句和若干检查查询在同一个事务里执行，返回检查查询的结果行，然后回滚事务。事务控制语句在执行任何东西之前就会被拒绝。写库凭据始终留在隔离的一侧：在产品运行中，它只进入 MCP server 的环境（从不进入 argv、事件文件或沙箱命令；用本地沙箱时，由于沙箱能从 `/proc` 读到它，运行会被拒绝）；在 LiveSQLBench 中，它只存在于该任务一个单独的试运行写服务容器里，agent 的容器只拿到它的地址。沙箱命令可以自己调用这个服务，但每次试运行在那里也都会回滚。
- **基础工具。** `list_tables`、`describe_table`、`query_database` 和 `explain_query`；对于需要按语义给行打标签的问题，`classify_text` 用一次模型调用打标签，`query_labels` 查询结果。输出有上限，并会说明略去了什么。
- **防护与预算。** agent 所在机器上没有 Bash。文件工具被限制在 workspace 内，并碰不到凭据文件。榜单和评测运行从不联网。每次运行有轮数上限、美元预算和一个可选的截止时间；在查询运行中，agent 能看到自己的轮数上限，快用完时会收到提醒。预算按一张价格表计算，目前表里有两个 DeepSeek 模型。
- **事件日志。** 每次运行一个只追加的 JSONL 文件，是唯一的记录。分数、费用、失败归因和上榜轨迹都从它推导出来。

## 消融实验说明了什么

在 30 个 data-eng-bench 留出任务上（与开发集分开），每个任务 3 次 trial，每次关掉一层：

| 配置 | 准确率 |
|---|---|
| full（所有层开启） | 66.7% ± 1.6 |
| no-verifiers | 71.1% ± 1.9 |
| no-skill | 64.4% ± 2.5 |
| no-context | 57.8% ± 2.2 |
| baseline（所有层关闭） | 65.6% ± 2.7 |

在这个样本量下，成对差异没有一个显著（任务级 bootstrap，95% 区间）。最大的是 full 比 no-context 高 8.9 个百分点。所以数据说明不了哪一层有用，我也不声称哪一层有用。

数据能支持的是：

- verifier 层让每个成功任务的费用大约翻倍（在开发集上，$0.147 对比不开它时的 $0.072），而且在任何一次测量中都没有提高准确率。因此推荐配置是 `no-verifiers`，data-eng-bench 的提交也是用它跑的。
- 在 DataAgentBench 上，三次完整运行里开启 Skills 的分数都高于 baseline，但差距在缩小：第一次 +4.09 个百分点（区间 +1.18 到 +6.88），第二次 +3.70（−1.51 到 +9.07），第三次 +0.25（−6.93 到 +7.62）；只有第一次显著。verifier 和上下文工具在那里不起作用。

留出任务是事先抽样的，开发过程中从没用过它们的逐题失败。Skills 只根据开发集上的失败修改。

在 LiveSQLBench 上，各层在 Base-Lite（270 个任务 × 3，即开发集）上逐个加入，每一步都和上一步比较（按任务配对 bootstrap，95% 区间）：

| 步骤 | 总体 | SELECT | 管理题 | 对比上一步 |
|---|---|---|---|---|
| E0 带文档的数据源 | 49.9 | 41.7 | 66.3 | |
| E1 + 试运行写操作 | 50.4 | 41.1 | 68.9 | +0.5 [−1.9, +2.8] |
| E2 + LiveSQLBench Skill | 56.9 | 51.5 | 67.8 | +6.5 [+3.5, +9.9] |
| E3 + 文档放进 prompt | 57.8 | 53.0 | 67.4 | +0.9 [−1.4, +3.1] |
| E4 + 更多 Skill 规则 | 58.4 | 53.5 | 68.1 | +0.6 [−1.4, +2.7] |

只有 E2 显著。保留一步的标准是点估计更高、且没有哪一类明显变差，所以 E1、E3 和 E4 在没有证据表明它们有用的情况下也留下了。Skill 规则是根据 Base-Lite 上的失败轨迹写的；都是通用规则，没有针对具体任务的内容。E4 是在 Base-Full 上跑的配置。Base-Full 上没有跑 baseline，所以各层在那里贡献了多少没有测量。

## 复现评测

评测代码在 [`evals/`](evals/) 里：抽样、通过 [Harbor](https://github.com/laude-institute/harbor)（榜单的容器 harness）批量运行、用各榜单自己的指标评分、配对 bootstrap 比较、花费跟踪，以及在上传前从轨迹里清除 key 和地址。

```bash
uv run python -m evals --help
uv run python -m evals board --help    # one config on the registry's data-eng-bench, for the leaderboard
uv run python -m evals ablate --help   # several configs on a split
uv run python -m evals dab --help      # DataAgentBench queries
```

上面的运行用的是一台 6 核、8 GB 内存、装了 Docker 的 Linux 服务器，data-eng-bench 同时跑三个 trial（DataAgentBench 并行跑四个数据集）。data-eng-bench 和 DataAgentBench 的正式评测运行合计约 $106 API 费用。完整的结果、费用和失败归因见[评测报告](docs/report.md)；逐次运行的记录，包括出过的问题，见 [`docs/adr/0008-change-acceptance.md`](docs/adr/0008-change-acceptance.md)。LiveSQLBench 的运行（Base-Lite E0–E4 和 Base-Full）约 $82，单独计算；加上更早的只含 SELECT 的尝试和一次诊断用的重跑，LiveSQLBench 合计约 $102.4。

LiveSQLBench 用同一个 `ablate`，任务列表是 `evals/lsb-leaderboard.json`（`dev` 是 Base-Lite，`holdout` 是 Base-Full），每一步用 `evals/profiles/layers/lsb/` 里的一个 `--layer` 文件。构建任务需要标准答案，榜单按申请发放；设置见 [docs/setup.md](docs/setup.md#livesqlbench-管理题与-full工单-168)。

```bash
L=evals/profiles/layers/lsb
# E4 on Base-Lite. E0–E2 drop layers from the end; E3 is these four layers on commit ce7656f
uv run python -m evals ablate --benchmark livesqlbench --tasks-dir <Lite tasks> \
  --manifest evals/lsb-leaderboard.json --split dev --config no-verifiers --reference no-verifiers \
  --layer $L/sources.toml --layer $L/trial-write.toml --layer $L/skill.toml \
  --layer $L/docs-in-prompt.toml --trials 3 --out runs/lsb-e4 --budget <USD>
# Base-Full: the same with --tasks-dir <Full tasks> --split holdout --skip-smoke; then
uv run python -m evals lsb-submission --job runs/<run>/jobs/<config> --out <new dir>
```

## 局限

- 只用一个模型测量。换一个模型，数字以及哪些层值得其成本都可能不同。
- 消融规模太小，分不出各层的作用（见上文）。
- LiveSQLBench：提交的 Base-Full 分数是 3 次运行中最好的一次；旁边同时报告了均值（40.7）。Base-Full 上没有跑 baseline。Base-Lite 是开发集，所以它的分数偏乐观：那里是 58.4，而 Base-Full 上是 40.7，后者用的是不同的数据库。
- 上下文工具在 dbt 任务上很少被调用，所以它们在那里测出的效果说明不了多少。
- 盲跑之后的两轮 DataAgentBench 改动是在看过该榜单的失败之后做的。它们不含针对某个查询或数据集的内容，但 0.7588 和 0.7639 不是盲跑分数；0.7421 才是，提交的也是它。
- 有两道 DataAgentBench 题要求 agent 的文本分类结果和数据集自带的标签完全一致；它们在每次运行中都失败了。
- 数据源支持 DuckDB、Postgres 和 dbt 项目。Web UI 是给单机单用户用的：它没有登录。
- Memory 只按数据源划分：没有个人记忆，不能在 Slack 里批准，没有语义搜索。数据源按名字识别，所以给数据源改名会让它的记忆失去归属。快照的每一行不带记忆 id，所以 agent 目前还不能提议替换某一条具体的记忆。
- 你的 Claude Code MCP server（`claude_code_config = true`）和你自己的插件不在只读保证之内：它们的工具能写到哪里，就能写到哪里；除非你收窄，否则 Claude Code server 的每个工具都被允许；它的 stdio 进程以 CLI 的完整环境启动，包括模型 key（没有 `mcp-launch` 包装）。
- 外部 MCP server（`[mcp]`）的写工具运行前没有确认。它们的 stdio 进程跑在宿主机上，网络访问不受 `--network` 控制。http server 展开后的 headers 作为 `--mcp-config` 参数的一部分传给 Claude Code CLI，所以本机上能列出进程的其他用户可以看到它们。stdio server 的值不会进入任何 argv：它们通过 CLI 的环境传给包装器。CLI 启动 server 时包装器会重新读文件，所以运行期间对文件的修改会在那时生效。

## 怎么做出来的

代码由 coding agent 在固定流程下编写：一个工单、一个 agent、一个 git worktree；先写测试；真实运行一次并记录输出；然后由两个不同的模型审查，合并前再在 pull request 上做第三道审查。spec、验收测试和每次大型评测运行都由人决定。仓库保留了完整记录：

- [`docs/plan.md`](docs/plan.md)：计划和开发流程（第 6 节）。
- [`docs/adr/`](docs/adr/)：决策记录，包括后来推翻的决策。
- [`.scratch/`](.scratch/)：每份 spec 和工单，附审查意见和运行输出。
- 186 个已合并的 pull request，`tests/` 里有 3,174 个测试函数（只算 Python，不含 `web/` 的测试）。pytest 把它们收集为 4,978 个用例，其中 `make check` 运行未标记 `integration` 的 4,860 个（2026-12-13 统计）。

这些文档是中文的。

## 许可证

Apache-2.0。部分内容来自三个 Apache-2.0 项目：

- [SignalPilot](https://github.com/SignalPilot-Labs/SignalPilot) 及其插件：SQL 网关引擎（复制）、Skills 和 verifier prompt（改编），以及较早的 verifier 工具。
- [ktx](https://github.com/Kaelio/ktx)：数据字典的采样设置，以及上下文工具背后的思路。
- [data-eng-bench](https://github.com/Snowflake-Labs/data-eng-bench)：评分函数和 Harbor 任务配置。

[`NOTICE`](NOTICE) 列出了每个复制的文件及其改动。
