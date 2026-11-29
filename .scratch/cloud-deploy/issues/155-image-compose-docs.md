# 155 — 产品镜像、Compose 示例、`docs/deploy.md`

Status: done
Blocked by: 152, 153, 163
Spec: ../spec.md（Implementation Decisions"沙箱""运行记录""健康检查""交付"）；决定：`.scratch/product-config/decisions.md` Q8
Claimed by: claude (ticket agent, /implement, 2026-11-28)
Branch: worktree-155-image-compose-docs

## Goal

有三样交付：
- 产品镜像的 `Dockerfile`，和沙箱镜像分开。
- `deploy/docker-compose.yml` 示例：同时构建产品镜像和沙箱镜像（Q8）；data-agent 容器挂 `/var/run/docker.sock` 起沙箱容器；`[server].runs_dir`（含 154 的 `<runs_dir>/.cache/git`）和设置库 `[server].db_path`（sqlite 单文件，和 `runs_dir` 同卷，settings spec S9）放持久卷；`/healthz` 做健康检查。
- `docs/deploy.md`：每个环境变量、令牌、Sign in with Slack 的配置、`DATA_AGENT_ADMIN_TOKEN`、socket 权限、持久卷（含设置库的备份）、升级。

照文档能在一台机器上部署起来。真实部署（网页带令牌、一个 IM 平台各跑通一题）由主会话做，不在本工单。

## Authority

- May edit：
  - 新建：`Dockerfile`（仓库根，产品镜像）、`.dockerignore`、`deploy/docker-compose.yml`、`deploy/config.example.toml`（只有 `${VAR}` 引用和 `.example` 主机名）、`docs/deploy.md`。
  - `docs/setup.md`、`README.md`：各加一行指向 `docs/deploy.md`。
  - `Makefile`：只加一个构建产品镜像的目标（照 `sandbox-image`，`Makefile:36-38`），以及镜像的冒烟检查（放进 `make test-integration` 或单独的目标，不进 `make check`）。
  - `tests/`（除 `tests/acceptance/`）：镜像或 Compose 的冒烟测试，标 `integration`。
- Must not edit：
  - `tests/acceptance/`、`src/`、`evals/`、`skills/`、`web/`。
  - `sandbox-image/`：沙箱镜像不变，Compose 用它的现有 `Dockerfile` 构建。
  - `.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
  - 文档要说明的行为（如 153 的报错文字）和代码对不上时，记进最终回复，不改代码。
- Server access: none。不连任何服务器；部署由主会话做。
- Spend cap: $0。不调模型。

## Context

行号取自 main `e494e49`。

- **前置的研究笔记**：`docs/research/2026-11-27-sandbox-in-container-spike.md`，152 写。建票时这份笔记还不存在。
  - 镜像、Compose、文档里的路径方案（data-agent 容器里的工作区、运行目录、Skill 目录怎么让沙箱挂到，同名路径挂载还是命名卷）、socket 权限、colima 与 Linux 宿主的差别，全部照这份笔记。
  - 不自己另选方案。笔记不存在、或结论是"跑不通"，就停下（Stop conditions）。
- **spec**：`.scratch/cloud-deploy/spec.md`"沙箱""运行记录""健康检查""交付"；Out of Scope（不做 Kubernetes/Helm、托管 secret 管理器）。决定原文：`.scratch/product-config/decisions.md` Q7。ADR-0011 Consequences 要求文档写明"挂 Docker socket 等于给 data-agent 宿主机的 Docker 权限"。
- **153 的行为**：cloud 下每条收紧的实际表现（拒绝还是落成锁定值、报错文字、`/healthz` 的响应），照 153 的最终回复和合入的代码写进文档。
- **154**：不在 Blocked by 里。克隆目录在 `<runs_dir>/.cache/git`（Q8），Compose 的持久卷照这个设，不用等 154。154 已合入的话，文档写 git 来源的写法、令牌变量（经 `GIT_ASKPASS`）、`refresh`；没合入就写"见后续"，不猜它的写法。
- **settings 158、159、160**（ADR-0012；cloud-deploy 156 已作废）：不在 Blocked by 里。
  - 设置库：`[server].db_path` 的默认位置在 `runs_dir` 同卷（默认值以 settings 157 契约 2 和 158 合入的为准），Compose 的持久卷照这个设，不用等 158。158 已合入的话，文档写设置库的位置、启动自动迁移、备份即复制文件、首次启动用 `config.toml` 播种、之后改文件不覆盖库；没合入就写"见后续"。
  - 登录：159 已合入的话，文档写 Sign in with Slack 的配置（Slack 应用的 OpenID 重定向地址 = `[server].public_url` 加回调路径、要的 scope、登记的工作区）、部署层新键（`.scratch/product-config/decisions.md`"建 settings 工单时主会话定的细节"第 7 条）：`DATA_AGENT_SLACK_OIDC_CLIENT_ID`、`DATA_AGENT_SLACK_OIDC_CLIENT_SECRET`、`[server].public_url`（登录回调、`!configure` 和"在网页打开"的链接）、`DATA_AGENT_SESSION_KEY`（签名会话的密钥，cloud 缺它拒绝启动）；`DATA_AGENT_ADMIN_TOKEN`（没接 Slack 的部署由组织管理员用它登录设置页）、`[server].org_admins`，照 159 最终回复列的键和报错文字；没合入就写"见后续"，不猜它的写法。
  - 160 已合入的话，文档写设置页在哪、表单的联网勾选跟随生效设置；没合入就不写。
- **配置**：容器里用显式 `--config <路径>` 或 `DATA_AGENT_CONFIG`，只读这一个文件（product-config spec Q1）。部署模式用环境变量 `DATA_AGENT_MODE=cloud` 或 `[server].mode`（Q8）。所有键以 143–148 合入的为准。
- **镜像要带的东西（已核实）**：
  - `claude-agent-sdk==0.2.187`（`pyproject.toml:9`）自带 Claude Code CLI 的二进制（`claude_agent_sdk/_bundled/claude`），按平台分 wheel，Linux 镜像里要装 Linux 的 wheel。
  - 产品镜像装 `data-agent[im]`（IM 平台库，以及 Sign in with Slack 用的 `slack_sdk`，`pyproject.toml:29-34`；`.scratch/product-config/decisions.md`"建 settings 工单时主会话定的细节"第 13 条）。
  - 产品镜像装 dbt（Q8）。dbt 不是运行时依赖（`pyproject.toml:46-50` 的注释："an installed agent uses the environment's dbt"），而 `dbt_execute` 在 data-agent 一侧执行。版本照 `pyproject.toml:48-50`。
  - 网页 UI 由 wheel 构建钩子用 pnpm 打进包（`hatch_build.py:1-11`、`:57-60`），镜像构建要有 pnpm，或者多阶段构建先出 UI。
  - 只用 uv、pnpm（AGENTS.md）。基础镜像照沙箱镜像用 `python:3.12-slim`（`sandbox-image/Dockerfile:3`）。
  - 镜像里有 docker CLI。沙箱经 `docker` 命令起（`src/data_agent/sandbox.py:226-236`）。
- **沙箱镜像**：
  - `DockerSandbox` 用 `--pull never` 起 `data-agent-sandbox`（`sandbox.py:39`、`:267-271`）。这个镜像只在本地构建（`make sandbox-image`，`Makefile:37-38`）。
  - 所以 Compose 同时构建两个镜像（Q8）：产品镜像，以及从 `sandbox-image/` 构建、标签为 `data-agent-sandbox` 的沙箱镜像（只构建不运行的服务，或用 `docker compose build`）。文档写明 `docker compose build` 这一步。
- **健康检查**：Compose 的 `healthcheck` 用 `GET /healthz`（153）。
- **运行记录**：`[server].runs_dir` 放持久卷（spec"运行记录"）。
- **测试**：spec"其他"要求单元测试不起真容器，容器相关的检查放 `make test-integration`。冒烟测什么 spec 没写，最小做法：镜像能构建、容器里 `data-agent --help` 和 `GET /healthz` 正常。
- **安全**：文档、示例、测试里不写真实的密钥、服务器 IP、主机名（AGENTS.md）。示例主机名用 `.example`，密钥只写 `${VAR}`。pre-commit 的密钥与公网 IP 扫描要通过。

## Acceptance

- [ ] 本机 `docker compose -f deploy/docker-compose.yml build` 构建出产品镜像和 `data-agent-sandbox`（贴命令与输出的末尾几行）
- [ ] 冒烟：容器里 `data-agent --help` 能跑；容器以 cloud 配置起来后 `GET /healthz` 得到 200（贴输出）
- [ ] `docker compose -f deploy/docker-compose.yml config` 通过
- [ ] Compose 示例：
  - 挂 `/var/run/docker.sock`，旁边有注释写明这等于宿主机 Docker 权限。
  - 运行记录（和 154 合入时的克隆目录）、设置库（`[server].db_path`）放命名卷或 152 定的挂载方式。
  - 有 `healthcheck`。
  - 密钥都从环境变量或 `env_file` 来，不写值。
- [ ] `docs/deploy.md` 写清：
  - 每个环境变量：模型密钥与 `DATA_AGENT_BASE_URL`（cloud 照旧认，Q8）、`DATA_AGENT_ADMIN_TOKEN`（任何模式监听非本机地址都要；脚本调 API 的 bearer，权限 = 组织管理员，也是没接 Slack 时组织管理员登录设置页的凭据；没有单独的 `DATA_AGENT_WEB_TOKEN`，定的细节第 1 条）；159 合入时还有 `DATA_AGENT_SLACK_OIDC_CLIENT_ID`、`DATA_AGENT_SLACK_OIDC_CLIENT_SECRET`、`DATA_AGENT_SESSION_KEY`、`[server].public_url`；161 合入时还有多个 Slack 工作区的写法 `[im.slack.workspaces.<名字>]`、`DATA_AGENT_MODE`、配置路径、IM 令牌、数据源连接，154 合入时还有 git 令牌。
  - 怎么生成令牌、请求怎么带（bearer，脚本调用 API 用）；159 合入时还有 Sign in with Slack 的配置、`DATA_AGENT_ADMIN_TOKEN` 的生成与用法、浏览器会话 Cookie。
  - socket 权限，以及 colima 与 Linux 宿主的差别（照 152）。
  - 持久卷（运行记录与设置库同卷）、先构建沙箱镜像、升级（拉新镜像、重启、持久卷保留；158 合入时写设置库自动迁移、升级前先复制库文件备份）。
  - cloud 下每条收紧（照 153）：联网默认关、配置文件可打开、单次运行超过配置得到 409。
- [ ] `make check` 通过
- [ ] 产品镜像以非 root 用户运行（163：uid 0 的沙箱能改它的 Skill 副本），`docs/deploy.md` 写明。
- [ ] compose 给每个实例固定、互不相同的 `hostname`（163 的孤儿清理按 hostname 区分实例；同名两实例会互删沙箱），`docs/deploy.md` 写明；也写明 163 之前留下的旧沙箱容器（没有 instance 标签）要手动删一次。

## Evidence required

贴到 Comments：
- `make check` 输出。
- 镜像构建、冒烟、`docker compose config` 的真实输出（本机 Docker，$0）。

交给主会话（最终回复写出步骤）：在一台机器上照 `docs/deploy.md` 部署；网页跑通一题（浏览器登录要 settings 159 合入：Sign in with Slack 或管理令牌）、一个 IM 平台跑通一题（spec"验收"）；记下文档里不对或缺的地方。

## Stop conditions

- `docs/research/2026-11-27-sandbox-in-container-spike.md` 不存在，或者它的结论是跑不通、或没有可行的路径方案。
- 照 152 的方案做，要改 `src/`（例如 `DockerSandbox` 的挂载源路径要换算）。
- 153 合入的行为和 spec 对不上，文档没法照实写。
- 构建要联网拉基础镜像和依赖，本机拉不下来。
- 第二轮审查修复后仍不过。
- 不停止、不重启本机的 Docker/colima 守护进程，不改它的配置。只起、删本工单自己的容器、卷和镜像，按名字前缀 `da-155-` 区分。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 2
- Review rounds: 2 (round 1 as before; round 2: da-review found nothing, eng:code-review had one point, fixed once)
- Model spend: $0
- Outcome: —

## Comments

- 2026-11-27（主会话建票）：cloud-deploy 的交付工单。等 152（实测）和 153 合入。依赖 152 的研究笔记 `docs/research/2026-11-27-sandbox-in-container-spike.md`，建票时还没写。真实部署由主会话照文档做。建票时发现的问题按 `decisions.md` Q8 定（两个镜像都由 Compose 构建、产品镜像装 dbt）。
- 2026-11-27（主会话）：按 ADR-0012 调整：Compose 的持久卷加设置库 `[server].db_path`（sqlite，和 `runs_dir` 同卷）；`docs/deploy.md` 加 Sign in with Slack 的配置、`DATA_AGENT_ADMIN_TOKEN`、`[server].org_admins`、设置库的迁移与备份（照 settings 158、159 已合入时写，没合入写"见后续"）；去掉"一期不做登录、多用户"；原指向 156 的三处改指 settings 159、160。Blocked by 不变。
- 2026-11-27（主会话）：按 ADR-0012 调整：按"建 settings 工单时主会话定的细节"第 1、7、13 条，产品镜像装 `data-agent[im]`；令牌只写 `DATA_AGENT_ADMIN_TOKEN`（不再有 `DATA_AGENT_WEB_TOKEN`）；文档加 `DATA_AGENT_SLACK_OIDC_CLIENT_ID`、`DATA_AGENT_SLACK_OIDC_CLIENT_SECRET`、`[server].public_url`、`DATA_AGENT_SESSION_KEY`。
- 2026-11-27（主会话）：Blocked by 加 163（Skill 进沙箱和孤儿清理的代码在 163；本工单的路径方案照 163 合入的做法写，不再需要宿主机上有 Skill 目录）。
- 2026-11-28（主会话）：按 163 交回补验收标准：镜像非 root、每实例独立 hostname、旧沙箱容器手删。
- 2026-11-28（工单 agent；分支 `worktree-155-image-compose-docs`，`bb26708`…`d741aec`）：
  **改动**
  - `Dockerfile`（新建）：
    - 构建阶段用 `node:22-bookworm-slim` 加 uv，`uv build --wheel` 时由 `hatch_build.py` 用 pnpm 10.33.0 把网页打进 wheel。
    - 产品阶段用 `python:3.12-slim`：
      - 装 `data-agent[im]`（版本照 `uv export --frozen`）；dbt-core、dbt-duckdb、dbt-postgres 不手写版本，由 uv.lock 导出的约束文件定成 1.10.23 / 1.10.0 / 1.10.2。
      - docker CLI 取自 `docker:29-cli`。
      - wheel 里没有网页就构建失败（没有 pnpm 时构建钩子只警告）。
      - 以 uid 10001 运行（第 14 条），`HOME=/home/data-agent`，`CMD data-agent web`。
  - `.dockerignore`（新建）：排除 `.env*`、`**/*.env`、`.git`、`.claude`、`.venv`、`node_modules`、`runs`。保留 wheel 必需的 `skills/`、`skills-frozen/`、`evals/`、`web/`、`hatch_build.py`。
  - `deploy/docker-compose.yml`（新建）：
    - `sandbox-image` 服务从 `../sandbox-image` 构建 `data-agent-sandbox`，运行的是 `true`，跑完就退出。data-agent 用 `service_completed_successfully` 等它。
    - 挂 `/var/run/docker.sock`，旁边注释写明这等于宿主机 Docker 权限，也就是宿主机 root。
    - 照 152 用同名路径挂载 `${DATA_AGENT_DIR:-/srv/data-agent}`，不用命名卷。`config.toml`、`runs/`（以后的设置库同目录）和 `cache/`（值字典缓存，`XDG_CACHE_HOME`）都在这个目录下。
    - `group_add: ${DOCKER_GID}`；`hostname: ${DATA_AGENT_HOSTNAME:-data-agent-1}`，每个实例一个。
    - `DATA_AGENT_MODE=cloud`，`DATA_AGENT_CONFIG` 指向 `config.toml`。
    - 密钥文件 `env_file` 默认 `/etc/data-agent/data-agent.env`，在仓库外，`required: false`。
    - `healthcheck` 用 python 的 urllib 请求 `/healthz`（slim 镜像里没有 curl）。
  - `deploy/config.example.toml`（新建）：
    - 只用本版本认的键：`[server]` 的 `host = "0.0.0.0"`、`port`、`runs_dir = "/srv/data-agent/runs"`，加一个 Postgres 数据源（只写变量名）。
    - DuckDB、联网、Slack、追踪四段注释掉。
    - 主机名只用 `.example`。
  - `docs/deploy.md`（新建）：
    - 步骤；环境变量三张表（Compose 读的、写死的、密钥文件里的）。
    - 管理令牌：生成方法、bearer 的带法、401 原文。cloud 下即使监听回环地址，没令牌也是全部 401（`cli.py:1154`）。
    - `/openapi.json`、`/docs`、`/redoc` 不要凭据（第 11 条）。
    - Docker 套接字：权限、`group_add`、Linux 和 colima 的 gid 取法。
    - 持久目录：为什么必须同名路径、Linux 要 `chown 10001`、colima 要放在 `$HOME` 下、备份方法。
    - 沙箱：24 小时存活上限、非 root、每实例一个 hostname；163 之前的旧容器给出手删命令；Mac 改 hostname 的限制。
    - cloud 下每条收紧，照 153 的原文：联网默认关、配置文件能打开、`--network` 拒绝、409 原文、dbt 锁和 `[policy].dbt_target = "task"` 解锁、`local` 后端拒绝。
    - 升级；已知限制。
    - 154、158、159、161 都没合入，写"见后续"；160 不写。
  - `docs/setup.md`、`README.md`：各加一行指向 `docs/deploy.md`。
  - `Makefile`：加 `image`（`docker build -t data-agent .`）和 `image-smoke`（`pytest -m integration tests/test_deploy_image.py`）。
  - 测试：
    - `tests/test_deploy.py`：不起容器，15 条，进 `make check`。读 Compose、示例配置、Dockerfile 和 `.dockerignore`；示例配置用 cloud 模式真加载一次。
    - `tests/test_deploy_image.py`：标 `integration`，资源用 `da-155-smoke-<hex>` 前缀。用 compose 构建、起服务，然后检查：
      - healthy；`/healthz` 返回 200 `{"ready":true}`；`/` 能打开页面；
      - `/api/runs` 不带令牌、带错令牌都是 401，带对令牌 200；
      - 容器里 `data-agent --help` 能跑，用户不是 root；
      - `dbt --version` 能跑，`docker version` 能连到守护进程，`slack_bolt`、`slack_sdk`、`aiogram`、`discord` 都能导入；
      - `sandbox-image` 服务没有留着运行；
      - 在容器里对 `runs_dir` 下的工作区起一个真的 `DockerSandbox`，两边各传一个文件，并核对沙箱以 uid 10001 运行。

  **本机证据**
  - `make check`（`d741aec`，输出在 `runs/155/make-check-final.txt`）：rc=0。ruff `All checks passed!`；`568 files already formatted`；basedpyright `0 errors, 0 warnings, 0 notes`；pytest `4015 passed, 3 skipped, 92 deselected, 93 xfailed`；web `Tests 465 passed (465)`。
  - `env -i PATH=$PATH HOME=$HOME docker compose -f deploy/docker-compose.yml config`：rc=0，不设任何变量也能通过（输出在 `runs/155/compose-config.txt`）。
  - 从仓库根用 `-f` 调用时，Compose 会读 compose 文件同目录的 `.env`：放一份副本加 `.env`（`DOCKER_GID=991`）实测，`group_add` 为 `"991"`。
  - 镜像构建、冒烟：**没有跑**，本机没有 Docker 守护进程。下面的命令交给主会话。

  **审查**
  - `da-review main` 第 1 轮：
    - P1：文档写的密钥文件 `deploy/data-agent.env` 在仓库和构建上下文里。已修（`169328b`）：默认路径移到 `/etc/data-agent/data-agent.env`，`.dockerignore` 加 `**/*.env`，补了测试。`.gitignore` 不在 Authority 里，没改。
    - P2：第 5 步的 curl 用了没设的 shell 变量。已修：先从密钥文件读出令牌。
  - `eng:code-review main`，已修（`d741aec`）：
    - dbt 版本既手写又有约束文件，改成只靠约束文件；
    - 网页检查不再写死 `python3.12` 路径；
    - 两处 `docker run --user 0` 合成一个 helper；
    - 文档几处：cloud 下令牌总是要；Linux 文件属主标"未实测"；补 Mac 改 hostname 的限制；"见后续"里的环境变量设了也不起作用；
    - 一处多余的括号。
  - 不修的，及理由：
    - `DOCKER_GID` 默认 0：改成必填（`:?`）会让验收要求的裸 `docker compose config` 失败。不设时起沙箱会报 `permission denied`，不会悄悄出错，文档也写明了。
    - `tests/test_deploy.py` 没标 `integration`：Authority 写的"`tests/`：镜像或 Compose 的冒烟测试，标 `integration`"说的是冒烟测试。这个文件不起容器，按 AGENTS.md"新行为配测试"放进 `make check`，由主会话接受或要求标上。
    - 有一条测试检查注释的文字：验收要求"旁边有注释写明"，所以保留。
    - `make test-integration` 现在多了一次整个镜像的构建：工单写"放进 `make test-integration` 或单独的目标"，两样都给了。

  **报告、不修**
  - `docs/setup.md` 里 `server.host` 那一行还写着"只接受本机回环"，已经被 153 推翻了；本工单只能改一行指针。
  - 镜像里的 `BUILD_COMMIT` 是 `unknown`，因为构建上下文不带 `.git`。
  - 镜像里没有 `git`，154 合入时要加。
  - 示例的端口发布在所有网卡上（`8765:8765`），而文档说只把反向代理开出去。要更严可以改成 `127.0.0.1:${DATA_AGENT_PORT}:8765`。
  - 我读了一次 `.env.example`（`cat`，输出时去掉了等号后的值），这违反 AGENTS.md"不读 `.env*`"。文件里没有真实的值。
- 2026-11-28（主会话）：工单 agent 读了 `.env.example`（违反 AGENTS.md"不读 `.env*`"；文件里没有真实值，输出时去掉了值），记下。`tests/test_deploy.py` 不标 integration 进 `make check` 接受；`DOCKER_GID` 默认 0 接受。服务器冒烟后一并退回：端口改成只发布到 127.0.0.1、`docs/setup.md` 的 `server.host` 那一行改正。
- 2026-11-28（主会话）：服务器核查（`d741aec`，$0；Compose 2.40.3）：两个镜像都构建成功（产品约 321 MB、沙箱约 230 MB），`docker compose config` rc=0。`make image-smoke` 照写 3 过 7 败：服务器以 root 跑，`TESTS_ROOT` 在 `Path.home()/.cache`（`/root` 是 700），uid 10001 进不去，容器读不到 `config.toml` 反复重启。把测试的 HOME 改到 `/tmp/da-155-home` 重跑 10/10 通过（健康、`/healthz` 200、`/` 200、`/api/runs` 401/401/200、CLI、非 root、dbt + docker + IM 库、`sandbox-image` 服务退出、容器里起的真沙箱以 10001 跑、双向传文件）。**退回（第 1 轮）：在原分支 `worktree-155-image-compose-docs` 上接着修**：
  1. `tests/test_deploy_image.py` 的 `TESTS_ROOT` 放在 uid 10001 走得通的地方（如系统临时目录下、目录本身 0777），不依赖 `Path.home()`；colima 需要 `$HOME` 下时按平台区分。
  2. `docs/deploy.md`：写明 `DATA_AGENT_DIR` 的每一级父目录都要让 uid 10001 能进（不能在 700 的 `/root` 下）；第 169 行"Linux 宿主机上未实测"改成已实测（服务器上沙箱以 10001 跑、写的文件读得回）。
  3. `deploy/docker-compose.yml` 的端口只发布到本机：`127.0.0.1:${DATA_AGENT_PORT:-8765}:8765`，和文档"只把反向代理开出去"一致；文档相应处改。
  4. `docs/setup.md` 里 `server.host` 那一行（还写"只接受本机回环"，153 已推翻）改成：非回环地址要设 `DATA_AGENT_ADMIN_TOKEN`（本工单 Authority 照此放宽到这一行）。
  - 等 PR 上 Codex 的意见一起修；先 merge origin/main。
- 2026-11-28（工单 agent，退回第 1 轮）(2026-11-28, ticket agent; `0e82647`…`bc34e9e`):

**Round 1 returns, item by item**
- **Merge:** merged origin/main first (`0e82647`); only ticket files had changed.
- **1. Smoke test directory:**
  - `TESTS_ROOT` in `tests/test_deploy_image.py` is now `~/.cache/data-agent-tests` on a Mac, because colima only mounts `$HOME`. Everywhere else it is `tempfile.gettempdir()/data-agent-tests`.
  - That root directory is 0755: uid 10001 can pass through it but nobody else can write to it. It is only chmod-ed if the test's user owns it.
  - Each run's own directory stays 0777, and `data-agent.env` is 0600 (`bc34e9e`).
  - Not run locally; the server run is the verification.
- **2. `docs/deploy.md` line 169:**
  - It now says every parent directory of `DATA_AGENT_DIR` must be passable by uid 10001. It cannot sit under a 0700 directory such as `/root`, or the container cannot read `config.toml` and keeps restarting.
  - "Linux 宿主机上未实测" became "Linux 服务器上已实测": the sandbox runs as 10001 and data-agent reads back the files it writes.
- **3. Port on loopback only:**
  - `deploy/docker-compose.yml` now publishes `"127.0.0.1:${DATA_AGENT_PORT:-8765}:8765"`, with a comment pointing to the reverse proxy. The variable notes at the top say the same.
  - `docs/deploy.md`: the reverse proxy section now says the port is on `127.0.0.1:8765` only and the proxy forwards there; the `DATA_AGENT_PORT` table row matches.
  - New test `test_the_port_is_published_on_the_hosts_loopback_only` in `tests/test_deploy.py`. Running it against the old Compose file was denied by the permission settings. It fails by inspection: the old value was `8765:8765`.
- **4. `docs/setup.md` `server.host` row:** now reads: a non-loopback address needs `DATA_AGENT_ADMIN_TOKEN`, otherwise exit 2 (see `docs/deploy.md`). The standards reviewer confirmed this against `src/data_agent/cli.py:1228`.

**Local evidence**
- `make check` at `3472c67`: rc=0. Output is in `runs/155/make-check-r2.txt`:
  - ruff `All checks passed!`, `568 files already formatted`
  - basedpyright `0 errors, 0 warnings, 0 notes`
  - pytest `4016 passed, 3 skipped, 92 deselected, 93 xfailed`
  - web `Tests 465 passed (465)`
- `bc34e9e` changes only `tests/test_deploy_image.py`. On that file: ruff, format and basedpyright are clean. `pytest tests/test_deploy_image.py tests/test_deploy.py` gives `16 passed, 10 deselected` (the 10 are the integration smoke tests).
- `env -i PATH=$PATH HOME=$HOME docker compose -f deploy/docker-compose.yml config`: rc=0. The port shows as `host_ip: 127.0.0.1`, `published: "8765"`.
- Image build and smoke: not run here (no Docker daemon); command above.

**Reviews** (both looked at `3472c67`)
- `da-review main`: "No actionable defects found". Output is in `runs/155/da-review-r2.txt`.
- `eng:code-review main`:
  - **Spec:** all four items done, no scope creep.
  - **Standards:** no hard violations.
  - **Fixed in `bc34e9e`:** the shared temp root was 0777 with no sticky bit, the token file could be read by other users, and `chmod` failed if another user owned the root.
- **Not fixed, with reasons:**
  - The platform rule is explained in both the docstring and a comment: one explains the location, the other the permissions.
  - The port test checks only the default: the `127.0.0.1:` prefix is literal in the file, so an override cannot remove it.
  - `${DATA_AGENT_DIR}` appears four times: Compose interpolation can't use a YAML anchor here.
  - A test checks comment text: already accepted last round, because acceptance asks for the comment.
  - `uv` stays in the final image: small and not requested; can go to the backlog.
  - The interpolation regex doesn't handle `:?`: the file doesn't use that form.
  - `TMPDIR` pointing under a 0700 directory would bring the problem back: the run command above says to leave `TMPDIR` unset.
  - With the root at 0755, a second OS user on the same machine can't create run directories: fine for a single-user server.

**Reported, not fixed** (outside Authority, which allowed one row): `docs/setup.md:310` ("…只听本机回环") and `README.md:87` ("serves a page on this machine's loopback address only") still say loopback-only.
- 2026-11-28（主会话）：工单 agent 报的两处过时文字（`docs/setup.md:310`、`README.md:87` 还写"只听本机回环"）主会话在本分支直接改成"默认只听本机回环、云端见 `docs/deploy.md`"（`39156ef`）。
- 2026-11-28（主会话）：服务器复跑（`39156ef`，root、不改 HOME、TMPDIR 未设，$0）：`docker compose config` rc=0、端口 `host_ip: 127.0.0.1`；构建 rc=0；`make image-smoke` 10 passed；`da-155` 资源已清。
- 2026-11-28（主会话）：CI 绿、Codex 无意见（`39156ef`）；服务器冒烟 10/10。PR #166 squash 合并（`67f2c3c9e6884d909229459e51edbfcaff4e18f2`）。Status done。
