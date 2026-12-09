# 部署（Docker Compose）

在一台机器上用 Docker Compose 部署 data-agent：一个产品镜像（`Dockerfile`）跑 `data-agent web`（网页、API、IM 机器人），每次运行的代码在另一个沙箱镜像（`sandbox-image/Dockerfile`）起的容器里执行。示例文件：`deploy/docker-compose.yml`、`deploy/config.example.toml`。依据：`.scratch/cloud-deploy/spec.md`、ADR-0011、路径方案的实测 `docs/research/2026-11-27-sandbox-in-container-spike.md`（工单 152）。

部署模式是 `cloud`（Compose 里设 `DATA_AGENT_MODE=cloud`）。cloud 下的收紧见下面"cloud 下的收紧"。

## 要什么

- 一台 Linux 机器（x86_64 或 arm64），至少 2 个 vCPU：沙箱容器固定 `--cpus 2 --memory 4g`（`memory` 只是上限），1 个 vCPU 时 Docker 会拒绝 `--cpus 2`（未实测）。可在配置的 `[sandbox]` 里改 `cpus`、`memory`。
- Docker Engine 和 Compose v2（`env_file` 的 `required: false` 要 Compose 2.24 以上）。
- 构建要联网：拉基础镜像（`node:22-bookworm-slim`、`python:3.12-slim`、`ghcr.io/astral-sh/uv`、`docker:29-cli`）和 Python、npm 依赖。
- 模型的 API key（`DATA_AGENT_API_KEY`），要接 IM 时再加 IM 平台的令牌。

Mac 上用 colima 也能跑，差别见"Docker 套接字"和"持久目录"两节。

## 步骤

下面用默认的宿主机目录 `/srv/data-agent`。换目录就设 `DATA_AGENT_DIR`，并把 `config.toml` 里的路径一起改掉（配置里的路径不能写 `${VAR}`）。

1. 建宿主机目录，交给镜像里的用户（uid 10001）：

   ```bash
   sudo mkdir -p /srv/data-agent/runs
   sudo cp deploy/config.example.toml /srv/data-agent/config.toml   # 再按需改数据源
   sudo chown -R 10001:10001 /srv/data-agent
   ```

   不先建好，Docker 会以 root 建出这个目录，data-agent 写不进去。

2. 查 Docker 套接字的组，写进 `deploy/.env`（Compose 自动读，里面不放密钥）：

   ```bash
   echo "DOCKER_GID=$(stat -c %g /var/run/docker.sock)" >> deploy/.env
   ```

3. 建密钥文件 `/etc/data-agent/data-agent.env`（放在仓库外，git 和镜像构建都碰不到；只有部署用户可读；变量见"环境变量"）：

   ```bash
   sudo install -d -m 700 -o "$USER" /etc/data-agent
   umask 077
   cat > /etc/data-agent/data-agent.env <<EOF
   DATA_AGENT_API_KEY=<模型的 API key>
   DATA_AGENT_ADMIN_TOKEN=$(openssl rand -hex 32)
   DATA_AGENT_WAREHOUSE_URL=postgresql://<用户>:<密码>@db.example:5432/<库>
   EOF
   ```

4. 构建两个镜像，再起服务：

   ```bash
   docker compose -f deploy/docker-compose.yml build   # 产品镜像 data-agent 和沙箱镜像 data-agent-sandbox
   docker compose -f deploy/docker-compose.yml up -d
   docker compose -f deploy/docker-compose.yml ps      # data-agent 变成 healthy；sandbox-image 构建完就退出（Exited (0)）
   curl http://127.0.0.1:8765/healthz                  # {"ready":true}
   ```

   `sandbox-image` 这个服务只负责构建 `data-agent-sandbox`，起来就退出；data-agent 等它成功退出才启动。沙箱容器用 `--pull never` 起，所以这个镜像必须在本机的 Docker 里。

5. 用管理令牌试一次 API：

   ```bash
   TOKEN=$(sed -n 's/^DATA_AGENT_ADMIN_TOKEN=//p' /etc/data-agent/data-agent.env)
   curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/api/runs
   ```

Compose 只把端口发布在宿主机的本机回环上（`127.0.0.1:8765`），别的机器连不到。公网访问时在同一台机器上放一个带 TLS 的反向代理（data-agent 自己不做 TLS），转发到 `http://127.0.0.1:8765`，只把代理的端口开出去。

## 环境变量

### Compose 读的（`deploy/.env` 或 shell，都不是密钥）

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `DATA_AGENT_DIR` | `/srv/data-agent` | 宿主机目录，以同一路径挂进容器；放 `config.toml`、`runs/`、`cache/` |
| `DOCKER_GID` | `0` | 宿主机 `/var/run/docker.sock` 的组 id；不设时多半没有权限，起沙箱报 `permission denied` |
| `DATA_AGENT_HOSTNAME` | `data-agent-1` | 容器的 hostname；每个实例必须不同（见"沙箱"） |
| `DATA_AGENT_PORT` | `8765` | 宿主机上发布的端口，只发布在 `127.0.0.1` 上 |
| `DATA_AGENT_IMAGE` | `data-agent` | 产品镜像的名字 |
| `DATA_AGENT_ENV_FILE` | `/etc/data-agent/data-agent.env` | 密钥文件，放在仓库外；文件不存在时 Compose 照常起，缺的变量由 data-agent 自己报 |

### Compose 写死的（`environment:`）

| 变量 | 值 | 作用 |
| --- | --- | --- |
| `DATA_AGENT_MODE` | `cloud` | 部署模式；配置文件写了 `[server].mode` 时以文件为准 |
| `DATA_AGENT_CONFIG` | `$DATA_AGENT_DIR/config.toml` | 只读这一个配置文件（不再读 `~/.data-agent/config.toml` 和项目级文件） |
| `XDG_CACHE_HOME` | `$DATA_AGENT_DIR/cache` | 值字典缓存，放在持久目录里，重启后复用 |

### 密钥文件里的（`/etc/data-agent/data-agent.env`）

| 变量 | 必须 | 作用 |
| --- | --- | --- |
| `DATA_AGENT_API_KEY` | 是 | 模型的 API key（没在 `[models.<名字>].api_key` 里另写 `${VAR}` 时用它） |
| `DATA_AGENT_BASE_URL` | 否 | 模型端点，盖过 `[models.<名字>].base_url`；cloud 照样认（部署层的键）。单次运行（网页表单、命令行）改不了端点 |
| `DATA_AGENT_MODEL` | 否 | 主模型，盖过文件的 `[roles].main`；盖过时运行打一条警告 |
| `DATA_AGENT_ADMIN_TOKEN` | cloud 下是 | 见"管理令牌" |
| `DATA_AGENT_SESSION_KEY` | cloud 下是 | 签网页会话 Cookie 的密钥（一长串随机字符，`openssl rand -hex 32`）；见"网页登录" |
| `DATA_AGENT_SLACK_OIDC_CLIENT_ID`、`DATA_AGENT_SLACK_OIDC_CLIENT_SECRET` | cloud 且配了 `[im.slack]` 时 | Slack 应用的 OpenID Connect client（Basic Information > App Credentials）；见"网页登录" |
| 数据源的连接串，如 `DATA_AGENT_WAREHOUSE_URL` | 用 Postgres 数据源时 | 变量名由 `[sources.<名字>].env` 指定，任意名字；连接串只在环境里 |
| `DATA_AGENT_SLACK_BOT_TOKEN`、`DATA_AGENT_SLACK_APP_TOKEN` | 配了 `[im.slack]` 时 | Slack 的 bot token（`xoxb-`）和 Socket Mode 的 app token（`xapp-`）；名字由 `bot_token_env`、`app_token_env` 指定，必须以 `DATA_AGENT_SLACK_` 开头 |
| `DATA_AGENT_TELEGRAM_BOT_TOKEN` | 配了 `[im.telegram]` 时 | 名字必须以 `DATA_AGENT_TELEGRAM_` 开头 |
| git 令牌，如 `DATA_AGENT_GIT_TOKEN` | 从私有仓库拉上下文时 | 变量名由 `[server].git_token = "${VAR}"` 指定；见"上下文从 git" |
| `DATA_AGENT_DISCORD_BOT_TOKEN` | 配了 `[im.discord]` 时 | 名字必须以 `DATA_AGENT_DISCORD_` 开头 |
| `DATA_AGENT_MCP_*` | 外部 MCP 的 `env`、`headers` 引用时 | 只有这个前缀的变量能在 MCP 的配置里展开 |
| `DATA_AGENT_LANGFUSE_PUBLIC_KEY`、`DATA_AGENT_LANGFUSE_SECRET_KEY`、`DATA_AGENT_LANGFUSE_BASE_URL` | 否 | 三个都设才导出追踪到 Langfuse；地址也可写 `[trace].base_url` |

规则：

- 配置文件里只写变量名或 `${VAR}` 引用，不写值；配置引用的 `${VAR}` 缺一个，data-agent 拒绝启动并点名缺哪个。
- 运行的子进程拿不到 `DATA_AGENT_ADMIN_TOKEN`、`DATA_AGENT_SESSION_KEY`、两个 `DATA_AGENT_SLACK_OIDC_*`，也拿不到 IM 令牌；沙箱容器拿不到 data-agent 容器的任何环境变量。

设置库 `[server].db_path`（settings 158）和多个 Slack 工作区 `[im.slack.workspaces.<名字>]`（settings 161）的写法见 `docs/setup.md` 的"设置存储"和"IM 里的设置"。

## 上下文从 git

`[skills].dirs`、`[instructions].files`、`[sources.<名字>].docs` 的值可以写成 git 地址，不用把 Skill、说明文件、数据源文档放进持久目录：

```toml
[skills]
dirs = ["git+https://github.com/acme/analytics-context@main#skills"]

[instructions]
files = ["git+https://github.com/acme/analytics-context@v1.2#AGENTS.md"]

[sources.warehouse]
docs = "git+https://github.com/acme/analytics-context@main#docs/warehouse"

[server]
refresh = "1h"                          # 多久再拉一次；不写就只在启动时拉
git_token = "${DATA_AGENT_GIT_TOKEN}"   # 私有仓库才要；公开仓库不写
```

- 写法 `git+<地址>[@<分支、标签或提交>][#<仓库里的路径>]`。地址只认 `https://` 和 `file://`；不写 `@` 用默认分支，不写 `#` 用仓库根目录。`[skills].dirs` 和 `docs` 要指向目录，`[instructions].files` 要指向文件，不对就拒绝启动并点名键。
- `data-agent web` 启动时浅克隆（只拉一个提交）到 `<runs_dir>/.cache/git`；拉不下来时沿用上次启动留下的那份；一份都没有就退出码 2，点名键和仓库。
- 按 `[server].refresh` 再拉（整数加 `s`、`m`、`h`、`d`，如 `"30m"`）：先拉到新目录再切过去，正在跑的运行继续读旧的；拉失败时继续用上一次的内容，日志里有一条 `ERROR`。
- 令牌只能写成 `${VAR}` 引用，值放密钥文件。令牌经 `GIT_ASKPASS` 交给 git，不进地址、`.git/config`、日志和报错；地址里带密码会被拒绝。GitHub 用 fine-grained token，只给这个仓库的 Contents 只读权限。
- `data-agent config show` 显示服务器当前那份拉取的本地路径，后面注明原来的 git 地址。

## 管理令牌

`DATA_AGENT_ADMIN_TOKEN` 是脚本调 API 的 bearer 令牌，权限等于组织管理员。没有单独的网页令牌。cloud 下每个 `/api` 请求都要它：没设时，监听本机回环地址照样能启动，但所有 `/api` 请求都是 401。任何模式下，`[server].host` 不是本机回环地址（`127.0.0.1`、`::1`、`localhost`）时没设它就退出码 2：

```text
data-agent web: error: [server].host 0.0.0.0: listening on an address other than the loopback one (127.0.0.1, ::1, localhost) needs DATA_AGENT_ADMIN_TOKEN set; every /api request then carries it as a bearer token
```

- 生成：`openssl rand -hex 32`，写进密钥文件。只含空白也算没设。
- 每个 `/api` 请求带 `Authorization: Bearer <令牌>`。不带或带错得到 401，响应头 `WWW-Authenticate: Bearer`，正文：

  ```json
  {"detail":"this server needs Authorization: Bearer <DATA_AGENT_ADMIN_TOKEN> on every /api request"}
  ```

  401 在处理请求体之前返回，带错令牌的 `POST /api/runs` 不会起运行。
- 换令牌：改密钥文件，再 `docker compose -f deploy/docker-compose.yml up -d`（重建容器）。
- 不要令牌的：`GET /healthz`（只返回 `{"ready":true}`）、页面本身（`/`），以及 FastAPI 自带的 `/openapi.json`、`/docs`、`/redoc`（只有路由的形状，没有数据；要不要关由 settings 159 定）。
- 浏览器：页面的接口和事件流也在 `/api` 下，而浏览器发不了 bearer 请求头。cloud 下浏览器先登录（见"网页登录"），之后由会话 Cookie 代替请求头；local 模式但监听非本机地址时没有登录页，只能用 curl 等带请求头的客户端调用（页面会这样提示）。

## 网页登录

只在 cloud 模式开（local 模式不登录、不发 Cookie）。打开页面时接口回 401，页面换成登录页：

- 配了 `[im.slack]`：登录页只有 **Sign in with Slack** 按钮，用 Slack 账号登录，按 Slack 的角色决定能改哪些设置（S1）。
- 没配 Slack：登录页是管理令牌输入框，输入 `DATA_AGENT_ADMIN_TOKEN` 登录，身份是组织管理员。令牌不对时页面显示 `wrong token`。
- 登录成功回到原来打开的页面（包括 `!configure` 给的频道设置链接）。会话 Cookie 是 `data_agent_session`，有效 7 天。换了管理令牌，只有用管理令牌登录的会话失效，Slack 登录的会话不受影响；要让所有会话都失效（包括 Slack 登录的），换 `DATA_AGENT_SESSION_KEY`。

Cookie 总是带 `Secure`，所以 **cloud 必须经 https 访问**（见"步骤"的反向代理）。没接 Slack 时不强制填 `[server].public_url`，但如果用 http 访问，浏览器会悄悄丢掉 Cookie，令牌登录看起来成功、下一次请求仍是 401。

| 名字 | 用途 | 缺了或不对时（退出码 2 的原文） |
|---|---|---|
| `DATA_AGENT_SESSION_KEY` | 签网页会话的密钥；cloud 必填 | `cloud mode needs DATA_AGENT_SESSION_KEY set: the key web sessions are signed with (a long random string)` |
| `DATA_AGENT_SLACK_OIDC_CLIENT_ID` | Slack 应用的 OpenID client id；cloud 且有 `[im.slack]` 时必填 | `Sign in with Slack needs DATA_AGENT_SLACK_OIDC_CLIENT_ID set: the Slack app's OpenID Connect client (Basic Information > App Credentials)` |
| `DATA_AGENT_SLACK_OIDC_CLIENT_SECRET` | 同上，client secret | 同上，点名这个变量 |
| `[server].public_url` | 浏览器访问服务器的 https 地址；回调地址是 `<public_url>/auth/slack/callback`；只在接了 Slack 登录时必填 | `[server].public_url: Sign in with Slack needs the https address browsers reach this server at (its callback is <public_url>/auth/slack/callback)` |
| `[im.slack].team_id` | 允许登录的 Slack 工作区（`T...`）；cloud 且有 `[im.slack]` 时必填 | `[im.slack].team_id: cloud mode signs people in with Slack and needs the team id of the workspace (T...) whose people may sign in` |
| `[server].org_admins` | 组织管理员的平台用户 id 列表（`["slack:U0ROOT001"]`）：能改组织层、所有工作区层和频道层 | — |
| `[policy].behavior_admins_only` | 设为 `true` 时，频道的行为类键（频道说明、effort、是否要 @）只有工作区管理员（和组织管理员）能改，频道成员不能 | — |
| 没装 `im` extra 却配了 Slack 登录 | — | `Sign in with Slack needs slack_sdk: install data-agent with its im extra (data-agent[im])` |

Slack 应用（api.slack.com/apps）要配：

- **OAuth & Permissions > Redirect URLs**：`<public_url>/auth/slack/callback`，如 `https://data-agent.example/auth/slack/callback`。
- OpenID 的 `openid`、`profile` 不用在应用里配：登录时由授权地址的 `scope` 参数申请（Slack 文档 Sign in with Slack 的 App setup 只要求配 Redirect URL）。
- **Bot token scope**（查角色和频道成员）：`users:read`、`channels:read`，私有频道还要 `groups:read`。改了 scope 要重新安装应用。

## 设置页

页头的 **Settings** 打开设置页（`/settings?scope=<作用域 id>`）：按层（组织、工作区、频道、个人）看和改设置类的键，每个值标来源（代码默认 / 配置文件 / 数据库的哪一层 / 被 `[policy]` 锁定）。被锁定的键灰显不可改，当前身份不能改的键只读；部署层的键（数据源连接、模型列表、`[server]`、`[policy]` 等）只显示不可改，数据源只显示名字、类型、是否只读，新增数据源要改服务器的配置文件。配置文件和库里组织层的值不一致时页面提示，组织管理员可以点"用文件的值"覆盖。每层下面是改动历史（密钥类只记"改过"）。local 模式不登录，打开就是组织管理员。

## Docker 套接字

Compose 把宿主机的 `/var/run/docker.sock` 挂进 data-agent 容器，data-agent 经它给每次运行起一个沙箱容器（ADR-0011）。

**挂套接字等于把宿主机的 Docker 交给 data-agent 容器，也就等于宿主机的 root 权限**：容器里的进程能起任意容器、挂宿主机的任意路径。所以：

- 只在专门跑 data-agent 的机器上这样部署，不和别的服务共用。
- data-agent 容器以非 root 用户（uid 10001）运行，用 `group_add`（`DOCKER_GID`）拿到套接字的组权限，不用 root。
- 沙箱容器本身不挂套接字、不带凭据、默认没有网络（`--network none`，连 DNS 都没有）。

组 id 按宿主机取：

- **Linux**：`stat -c %g /var/run/docker.sock`，通常是 `docker` 组的 gid，各机器不同。
- **colima（Mac）**：套接字在 colima 的 VM 里，要在 VM 里看：`docker run --rm -v /var/run/docker.sock:/s python:3.12-slim stat -c %g /s`（152 实测是 991）。
- rootless Docker 的套接字在 `$XDG_RUNTIME_DIR/docker.sock`，没有实测。

## 持久目录

data-agent 容器把宿主机目录 `DATA_AGENT_DIR` 以**同一路径**挂进来（`/srv/data-agent:/srv/data-agent`），不用命名卷。原因（152 实测）：data-agent 经套接字发出的 `docker run --mount type=bind,source=<路径>` 由宿主机的 Docker 解析，所以沙箱要挂的目录必须在宿主机上就是这个路径。容器里的路径和宿主机不同、或者放在命名卷里，起沙箱都会失败（`bind source path does not exist`）。

目录里放：

| 路径 | 内容 |
| --- | --- |
| `config.toml` | 配置文件（从 `deploy/config.example.toml` 复制） |
| `runs/` | `[server].runs_dir`：每次运行的事件记录和工作区 `runs/<id>/workspace/`（沙箱挂的就是它）、对话、Memory 每轮的快照 `runs/<id>/memory-<随机名>/`；设置库 `runs/settings.sqlite`（`[server].db_path` 的默认，Memory 的记忆和待批建议也在里面）也在这个目录下，同一个挂载 |
| `cache/` | 值字典缓存 |
| 数据源的文件 | DuckDB 文件、`dbt_project`、`[sources.*].docs`（沙箱只读挂 docs，所以 docs 也必须在这个目录下） |

规则：

- `runs_dir` 不能是 `DATA_AGENT_DIR` 本身，也不能和任何 `dbt_project`、docs 目录互相包含（启动时拒绝；复制 dbt 项目时会把运行目录复制进自己）。数据源的目录和 `runs/` 并列。
- 只在 data-agent 一侧读的文件（DuckDB 文件、模型配置）不受同路径的限制，放在这里只是为了一起持久保存。
- **Linux**：目录要让 uid 10001 可写（`chown -R 10001:10001 /srv/data-agent`），而且它的每一级父目录都要让 uid 10001 能进（有 `x` 权限）。不能放在 `0700` 的目录下，比如 `/root`：容器读不到 `config.toml`，会反复重启。沙箱以同一个 uid 运行，它在工作区里写的文件也属于 10001，data-agent 读得回（Linux 服务器上已实测）。
- **colima（Mac）**：colima 只把 `$HOME` 以同一路径共享进 VM，`DATA_AGENT_DIR` 要放在 `$HOME` 下（如 `$HOME/data-agent`），配置里的路径跟着改。virtiofs 会映射所有权，不用 `chown`。

备份：停服务后复制整个目录，`docker compose -f deploy/docker-compose.yml stop`，`cp -a /srv/data-agent <备份位置>`，再 `start`。设置库（`runs/settings.sqlite`，Memory 的记忆也在里面）随整个目录一起备份；只备份它就复制这个文件。启动时的自动升级、首次启动用 `config.toml` 播种见 `docs/setup.md` 的"设置存储"。

## Memory

示例配置 `deploy/config.example.toml` 打开了 Memory（`[memory] enabled = true`）：网页对话和 Slack 对话里，agent 可以提议记住某个数据源的口径或事实，组织管理员在设置页的 Memory 一节批准后，之后新建的对话会用上。键、生效条件、权限和生效时机见 `docs/setup.md` 的"Memory"一节。不要就删掉这两行（默认关）。

- **只用 Docker 沙箱**：cloud 模式本来就拒绝 local 沙箱；local 模式下 `memory.enabled` 和 `[sandbox].backend = "local"` 一起时也拒绝启动。
- **位置**：设置库（记忆存在这里）和快照都在 `runs/` 下（上面"持久目录"），沙箱只挂这次运行的工作区 `runs/<id>/workspace/` 和数据源的 docs，碰不到它们。所以 docs、Skill、插件目录要放在 `runs/` 外面（和 `runs/` 并列；服务器自己从 git 拉到 `runs/.cache/git` 的除外），`runs/` 也不能放进它们里面，设置库不能放进某次运行的工作区；不满足时 `data-agent web` 拒绝启动并点名是哪个目录。
- **备份**：记忆随设置库一起备份（复制 `runs/settings.sqlite`，见"持久目录"）；快照每轮重新生成，不用备份。

## 沙箱

- 沙箱镜像 `data-agent-sandbox` 由 Compose 构建（`sandbox-image/Dockerfile`），`docker compose build` 时一起构建。也可以单独 `make sandbox-image`。
- 每次运行一个沙箱容器，名字以 `data-agent-sandbox-` 开头，运行结束时删掉；最多活 24 小时，到时自己退出删除（兜底没人清的容器）。
- Skill 在起容器时用 tar 复制进沙箱、只读；宿主机上不需要 Skill 目录。沙箱以 data-agent 的用户（10001）运行。data-agent 以 root 运行时沙箱也是 root，能改它那份 Skill 副本（只是这次运行自己的），所以镜像以非 root 运行；不要用 `user: root` 覆盖。
- **每个实例一个 hostname**：沙箱容器带起它的实例的 hostname（标签 `data-agent.sandbox.instance`）和开机 id，每个实例只清理自己留下的孤儿沙箱。同一个 Docker 上跑两个 hostname 相同的实例，会互相删掉对方正在用的沙箱。Compose 固定了 `hostname`；第二个实例要设不同的 `DATA_AGENT_HOSTNAME`（以及不同的 `DATA_AGENT_DIR`、`DATA_AGENT_PORT` 和 `-p` 项目名）。
- **163 之前的旧沙箱容器**要手动删一次：它们没有 instance 标签，现在的版本不会清理它们。先列出来，确认 instance 一栏为空的就是：

  ```bash
  docker ps -a --filter label=data-agent.sandbox.run \
    --format '{{.ID}}  {{.Names}}  instance={{.Label "data-agent.sandbox.instance"}}  {{.Status}}'
  docker rm -f <上面 instance 为空的 ID>
  ```

- 联网时沙箱走 Docker 默认的 bridge 网络，不在 Compose 的网络里，连不到 Compose 里的其他服务（未实测）。

## cloud 下的收紧

照 cloud-deploy 153 合入的行为（括号里是真实的报错或响应）：

- **联网默认关**：网页、对话、IM 的运行都没有 WebSearch、WebFetch，沙箱没有网络。配置文件写 `[sandbox].network = true` 可以打开；`data-agent web --network` 和 `run --network` 在 cloud 下都拒绝，只能在文件里开（`server.mode = "cloud" holds sandbox.network at false: a single run cannot change it on the command line; set it in a config file`）。
- **单次运行不能超过配置**：联网关着时，网页或 API 请求 `network: true` 得到 409（`this server's runs have no network (no WebSearch or WebFetch, no network in the sandbox): it was started with --no-network or its config turns the network off ([sandbox].network; off in cloud mode unless a config file sets it true); send the request without it`）。不会悄悄改成不联网。网页表单和对话页的联网勾选框默认值跟随登录的人所在作用域的生效设置（`/api/options` 的 `network_default`）：联网关着时默认不勾。
- **dbt 只写临时 schema**：`policy.dbt_target` 锁成 `scratch`，每次运行写自己的 `da_run_<run id>`；命令行 `--dbt-target task` 拒绝。配置文件写 `[policy].dbt_target = "task"` 会解开这把锁（只给评测用，部署不要写）。
- **沙箱只能是 Docker**：`[sandbox].backend = "local"`、`run --sandbox local`、`mcp-server --sandbox local` 都拒绝（`sandbox.backend = "local" is refused in cloud mode ...: cloud runs the sandbox backend in docker only`）。
- **启动检查**：监听非本机地址没设 `DATA_AGENT_ADMIN_TOKEN`、配置引用的 `${VAR}` 缺一个、IM 的 `allowed_users` 为空，都拒绝启动并说明原因。`DATA_AGENT_MODE` 取值不对：`environment: DATA_AGENT_MODE: must be one of local, cloud`。
- **模型端点**：单次运行（表单、命令行）改不了端点，只用配置文件和 `DATA_AGENT_BASE_URL`。

## 升级

```bash
git pull                                              # 或换到要部署的提交
docker compose -f deploy/docker-compose.yml build     # 两个镜像都重建
docker compose -f deploy/docker-compose.yml up -d     # 重建并重启 data-agent；持久目录不动
docker image prune                                    # 可选：删掉旧镜像留下的无标签层
```

- 持久目录（运行记录、缓存、配置）留在宿主机上，升级不碰它。升级前先按"持久目录"的办法备份。
- 正在跑的运行会随旧容器停掉；升级前在页面或 `/api/runs` 确认没有在跑的运行。
- 设置库在新版本启动时自动升级（比代码新的版本拒绝启动），升级前先备份 `runs/settings.sqlite`。

## 已知限制

- 镜像里的 `BUILD_COMMIT` 是 `unknown`：构建上下文不带 `.git`，运行的 `version` 事件里没有提交号。
- data-agent 不做 TLS，公网访问要自己放反向代理。
- 实例的 hostname 改了（比如不用 Compose、直接在一台 Mac 上跑，而 Mac 改了名字），旧名字下留下的孤儿沙箱只靠 24 小时的存活上限删掉。Compose 固定了 `hostname`，不受影响。
- 没有多机部署、Kubernetes / Helm、托管 secret 管理器（spec Out of Scope）；密钥只从环境变量来。
