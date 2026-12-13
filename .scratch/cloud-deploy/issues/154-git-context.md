# 154 — 上下文从 git：git 地址 → 本地路径（浅克隆、`[server].refresh`、原子切换、失败回退）

Status: done
Blocked by: product-config 143, product-config 147, product-config 148, 151, 152
Spec: ../spec.md（Implementation Decisions"上下文从 git"）；决定：`.scratch/product-config/decisions.md` Q8"git 来源"
Claimed by: claude-code (opus 5.5), 2026-11-28
Branch: worktree-154-git-context

## Goal

`[skills].dirs`、`[instructions].files`、`[sources.*].docs` 的值可以写成 `git+https://…@<分支或提交>#<子目录>`，本工单把这样的值解析成本地路径（Q8）：
- 服务器进程启动时浅克隆到 `<runs_dir>/.cache/git`；运行读这份，不自己克隆。
- 按 `[server].refresh`（如 `"1h"`，不写就不刷新）再拉。刷新先克隆到新目录，再原子切换；正在跑的运行继续用旧目录。
- 拉失败时继续用上一次的内容，并写一条错误日志。
- git 的令牌走 `${VAR}`，经 `GIT_ASKPASS` 传，不进 URL、`.git/config`、日志。

使用这些路径的代码是 product-config 147、148 的，不在本工单。151 里标 `TICKET_154` 的测试全部转绿。

## Authority

- May edit：
  - 新建 `src/data_agent/git_sources.py`，或者 151 契约 5 定的模块名。
  - 143 合入的配置模块：接受 git 值，把 `refresh` 补进 `[server]` 的格式（Q8）。以 143 实际建的文件为准。
  - `src/data_agent/cli.py`、`src/data_agent/web/app.py`：只为服务器启动时拉取、lifespan 里按间隔刷新接线，以及把解析出的路径交给运行。
  - `tests/`（除 `tests/acceptance/`）。
- Must not edit：
  - `tests/acceptance/`。唯一例外：删掉 151 文件里的 `TICKET_154` 标记，以及因此没用了的 import 或定义（AGENTS.md 硬规矩）。
  - 使用这三个键的代码：Skill 打包与加载归 147，说明文件和数据源文档归 148。
  - `src/data_agent/sandbox.py`、`agent.py`、`web/src/`、`evals/`、`skills/`。
  - `Dockerfile`、`deploy/`、`docs/`（文档归 155）。
  - `Makefile`、`pyproject.toml`（不加依赖）、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: none
- Spend cap: $0。测试只用本地 `file://` 仓库，不联网、不调模型。

## Context

行号取自 main `e494e49`。

- **决定**：
  - spec `.scratch/cloud-deploy/spec.md`"上下文从 git"。
  - `.scratch/product-config/decisions.md` Q7"上下文从 git"（照 nao），以及 Q8"主会话定的实现细节"的 git 来源一条。两者不一致时以 Q8 为准。
- **取证**：`docs/research/2026-11-27-config-layering-local-cloud.md` 第 8 条（`:16`）；附录 A nao（`:74`：`NAO_CONTEXT_SOURCE=git`、令牌或 SSH key 从环境变量来、`NAO_REFRESH_SCHEDULE` 定时拉）。
- **上游实现，照着做**：nao 的 `cli/nao_core/context/git.py`（`~/dev/AI/data-agent-refs/nao/`）。
  - 这个文件没有 `@license Enterprise` 头，可以参考。带这个头的 nao 文件不能复制（AGENTS.md 硬规矩）。复制代码就保留版权头并登记 `NOTICE`（Apache-2.0）。
  - 浅克隆：`git clone --branch <分支> --depth 1 --single-branch`（`git.py:76-116`）。
  - 子目录：nao 用 `git sparse-checkout set <子路径>`（`docker/entrypoint.sh:91`、`:111`）。
  - 定时：nao 在 FastAPI lifespan 里用 APScheduler（`apps/backend/fastapi/main.py:75-118`）。这里用 `[server].refresh` 的间隔，不加新依赖，一个后台任务就够。网页已有 lifespan（`src/data_agent/web/app.py:92-100`）。
  - 不照 nao 的两处：
    - nao 刷新时在原目录里 fetch 再 reset（`git.py:118-169`）。这里按 Q8 先克隆到新目录、再原子切换（如换一个符号链接，或换路径指针），旧目录在没有运行用它之后再清理。
    - nao 把令牌拼进 URL（`git.py:40-55`），`git clone` 会把它写进 `.git/config`。这里按 Q8 经 `GIT_ASKPASS`。
- **克隆位置**：`<runs_dir>/.cache/git`（Q8）。`runs_dir` 里隐藏名字的目录不算运行（`src/data_agent/web/runs.py:44-51`），所以不会出现在运行列表里。`[server].runs_dir` 由 144 接线（Q8）。
- **单独的 `data-agent run`**（不经服务器）：Q8 只定了服务器进程统一拉。`run` 碰到 git 值是启动时拉一次，还是报错要求先由服务器拉，由 151 契约 5 定；没定就停下。
- **沙箱看得到的路径**：
  - `DockerSandbox` 把 Skill 目录按 `--mount type=bind,source=<路径>` 挂进沙箱（`src/data_agent/sandbox.py:277-278`）。data-agent 在容器里时，这个源路径按宿主机解析。
  - 克隆目录、原子切换后的路径都要在 152 选定的方案里能挂进沙箱。照 152 的研究笔记 `docs/research/2026-11-27-sandbox-in-container-spike.md`（152 是 Blocked by，合入时笔记已在）。
  - 切换方式如果用符号链接，要确认挂载按解析后的路径挂，沙箱看得到真实目录。
- **验收测试**：151 的 `tests/acceptance/test_cloud_git_sources.py`。契约 5、6（模块名、函数签名、接受 `git+file://`）见 151 的测试 docstring。
- **配置层**：product-config 143 的未知键报错，所以 `refresh` 要加进 143 的类型定义。

## Acceptance

- [ ] `tests/acceptance/test_cloud_git_sources.py` 里标 `TICKET_154` 的测试去掉标记后通过，守门测试仍通过
- [ ] 单元测试（`tests/`，不在 `tests/acceptance/`）覆盖：
  - 地址解析：分支、提交、子目录，以及缺 `@` 或 `#` 的写法。非法写法报错，并点名文件和键。
  - `[server].refresh` 的取值解析，非法值报错。
  - 原子切换：刷新过程中，读旧路径的一方始终看到完整的旧内容。
  - `GIT_ASKPASS`：用一个假令牌值，断言它不在克隆命令的参数、`.git/config`、日志、异常文字里。
- [ ] 普通本地路径的值行为不变（已有测试不改就通过）
- [ ] 解析在配置加载时完成，147、148 的代码拿到的是本地路径、不用改；真实运行里 git 来源的 Skill 目录和说明文件确实被这次运行读到（`decisions.md`"留给下一个会话"第 3 条的处理结果）
- [ ] `make check` 通过

## Evidence required

贴到 Comments：
- `make check` 输出。
- `uv run pytest tests/acceptance/test_cloud_git_sources.py -v`。
- 一次真实运行（$0，本地 `file://` 仓库）。贴命令和输出：
  1. 起 `data-agent web`，`<runs_dir>/.cache/git` 下有克隆；`data-agent config show` 显示解析后的本地路径。
  2. 再提交一次，过了 `refresh` 间隔后切到新目录。
  3. 把仓库移走，看到错误日志，旧内容仍在。

## Stop conditions

- 151 的某个验收测试看起来不对，或要改它才能转绿。
- 143 合入的配置层里，这三个键的值不能在加载时替换成本地路径，要改 143 的契约。
- 要改 147、148 使用这些键的代码，或者 `sandbox.py`。
- 152 的路径方案下，克隆目录或切换后的路径挂不进沙箱。
- 单独 `data-agent run` 碰到 git 值怎么办，151 契约没定。
- 第二轮审查修复后仍不过。
- 不停止、不重启本机的 Docker/colima 守护进程。本工单不需要 Docker。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 5
- Review rounds: 8
- Model spend: $0
- Outcome: launcher.py's two places and the store refusal done, each with a test that failed first; eng:code-review fixes in; make check green. The image check on the server and the stale-seed open point are with the main session.

## Comments

- 2026-11-27（主会话建票）：cloud-deploy 的 git 上下文来源。等 product-config 143、本 spec 的 151 和 152 合入。本工单只把 git 地址解析成本地路径，接入由 147、148 做。克隆位置、拉取方、原子切换、`GIT_ASKPASS` 按 `decisions.md` Q8 定。
- **2026-11-28（工单 agent，claude-code opus 5.5）**
  - **实现**：
    - 新模块 `src/data_agent/git_sources.py`，类 `GitSources(root, environ, token=None, keep_previous=False)`，签名照 151 契约 5。
    - 每次拉取都是：`git init`，再 `fetch --depth 1 <url> <ref>`，再 checkout `FETCH_HEAD`。这样分支、tag、提交 id 都能拉；URL 只出现在命令行里，`.git/config` 里没有 remote。
    - 刷新先拉到新目录，再在内存里换指针，同时把 `<clone>/current` 文件原子替换。给出去的路径都是真实目录，不用符号链接，符合 152 笔记的同名挂载方案。
    - 令牌只经 `GIT_ASKPASS` 传：脚本放在 root 外的临时目录里，令牌放在只设给 git 子进程的环境变量里。另外加了 `-c credential.helper=`、`GIT_TERMINAL_PROMPT=0`，报错文字会把令牌替换掉。
  - **配置层**（`config.py`）：
    - 只有 `skills.dirs`、`instructions.files`、`sources.*.docs` 三个键能写 git 值，写错时报错点名文件和键。其他键写 git 值会被拒绝。
    - 新增 `[server].refresh`（如 `"30s"`、`"1h"`、`"1d"`）和 `[server].git_token`（只能写成 `${VAR}`）。
    - 新函数 `resolve_git` 把 `raw`、`values`、`text` 里的 git 值一起换成本地路径。所以网页每次运行写的配置文件里是本地路径，147、148 的代码不用改。
  - **接线**：
    - `data-agent web`：启动时拉到 `<runs_dir>/.cache/git`，然后清掉上一个进程留下的旧拉取。lifespan 里有一个后台任务，按 `refresh` 再拉，再拉后替换 `launcher.config` 和 `launcher.sources`。旧目录只在没有运行时删除。`launcher.py` 不在 Authority 里，所以替换是在 `app.py` 里做的。
    - `data-agent run`（以及手动启动的 `mcp-server`）：拉一次到 `~/.data-agent/cache/git`，进程退出时删掉自己拉的目录。
    - `config show`：不拉取，只读服务器的 `current` 文件显示本地路径；还没拉过的标 "not pulled yet"。
  - **测试**：
    - `uv run pytest tests/acceptance/test_cloud_git_sources.py -v`：7 passed（6 个 `TICKET_154` 测试加守门测试）。这个文件只删了 xfail 标记和它的定义。
    - 新增 `tests/test_git_sources.py`，65 个测试，覆盖：
      - 地址解析：分支、提交、子目录、缺 `@`、缺 `#`，以及各种非法写法。
      - `refresh` 的取值，包括非法值。
      - 刷新时读旧路径的线程始终看到完整的旧内容。
      - 令牌：用一个假 git 主动调用 askpass，证明令牌确实送到了，而且不在参数、`.git/config`、root 下任何文件、日志、异常文字里。
      - 网页刷新后，新运行拿到新路径。
      - 端到端：一次 `data-agent run` 读到了 git 来源的 Skill 和说明文件（session 停在 SDK 处，$0）。
  - **`make check`**（输出在 `runs/154/make-check.txt`）：ruff/basedpyright 通过；pytest 4044 passed, 3 skipped, 87 xfailed；web 465 passed；exit=0。
  - **真实运行**（$0，本地 `file://` 仓库，`refresh = "5s"`；脚本 `runs/154/evidence.sh`，输出 `runs/154/evidence.txt`）：
    1. 起 `uv run data-agent web --config <R>/config.toml`，`/healthz` 返回 `{"ready":true}`。`<R>/runs/.cache/git/context-main-dd38a4a4f3c9/20261129T012334-d34b726a` 下有克隆，Skill 内容是 v1。`config show` 输出：`skills.dirs = ["<R>/runs/.cache/git/…/20261129T012334-d34b726a/skills"]  # <R>/config.toml (git: ["git+file://<R>/remote/context@main#skills"], pulled by the server)`，`instructions.files` 也一样。
    2. 再提交 v2，过了刷新间隔后切到 `…/20261129T012339-749d134d`，Skill 是 v2。v1 目录已删掉（当时没有运行）。日志：`INFO: data_agent.git_sources: pulled file://<R>/remote/context@main into …/20261129T012339-749d134d`。
    3. 把仓库移走后，`current` 不变，内容仍是 v2。日志：`ERROR: data_agent.git_sources: git fetch of file://<R>/remote/context@main failed: fatal: '<R>/remote/context' does not appear to be a git repository; still using the previous pull`。
  - **审查第 1 轮**（`da-review main`，输出在 `runs/154/da-review-1.txt`）有 3 条，都属实，已在 `b3f22cb` 修好并加了测试：
    - P1：仓库里的符号链接可以指到 checkout 外面，把宿主机文件读进 prompt。现在拒绝。
    - P2：同一个克隆的多个值，刷新时只检查了最后一个路径。现在切换前每个路径都检查。
    - P2：任何以 `git+` 开头的字符串都被当成 git 值。现在只认那三个键。
  - **审查第 2 轮**（`eng:code-review main`，Standards 和 Spec 两个子 agent）。修了的（`469cab7`，带测试）：
    - Spec：服务器重启时如果第一次拉取失败，原来会直接退出。现在改成用上一个服务器留下的拉取，并写 ERROR 日志，符合"拉失败时继续用上一次的内容"。只对服务器这样做；单独的 `run` 不借用别人的拉取，那个目录随时可能被删。
    - Standards：`git()` 找不到子命令时会抛 `StopIteration`，已改成有默认值；`items` 改名为 `as_list`；`forget` 只删本实例自己的拉取。
  - **审查后不修的，以及理由**：
    - `config show` 只看 `[server].runs_dir`。web 用 `--runs-dir` 启动时，它会显示 "not pulled yet"。要修得给 `config show` 加参数，超出本工单的接线范围。记为已知限制。
    - 刷新后如果 `resolve_git` 或 `config_sources` 报错，`current` 文件和 launcher 会不一致。这只会因为路径里有逗号之类发生，而克隆路径是代码自己生成的，实际碰不到。已写错误日志。
    - 没用 sparse-checkout，拉的是完整的单提交树：`#` 后面可以是一个文件，完整检出更简单。只多占一点磁盘。
    - `run` 退出时删掉自己的克隆：避免 `~/.data-agent/cache/git` 无限变大，也避免并发的运行互相删目录。决定里只写了"拉一次、不刷新"。
    - `mcp-server` 手动启动时也会拉（和 `run` 走同一条路径）。由运行启动的 `mcp-server` 拿到的配置文件里已经是本地路径，不会再拉。
    - 网页发起的运行没有单独做端到端测试。现在有两块证据合起来覆盖：launcher 写出的配置文件里是本地路径（有测试），一次运行能读到 git 来源的 Skill 和说明文件（端到端测试）。
    - 几条风格上的建议没改：Feature Envy（`refresh_git` 动 launcher 的状态，因为 `launcher.py` 不在 Authority 里）、clone 键是裸元组、`server_root` 太薄、几个名字。行为都对。
    - `serve_web` 只在有 git 值时才把 `git`/`refresh_seconds` 传给 `create_app`：`tests/test_web_trace.py` 用旧签名替换了 `create_app`，而验收要求已有测试不改就通过。
  - **要你在服务器上跑的（要联网 / 要 Docker，这台机器没跑）**：
    1. 真实 https 仓库加令牌：在 `[server]` 里写 `git_token = "${DATA_AGENT_GIT_TOKEN}"`，再起 `data-agent web --config <cfg>`，`[skills].dirs` 写成 `git+https://github.com/<私有仓库>@main#skills`。看 `<runs_dir>/.cache/git` 下有克隆，再对 `grep -r "$DATA_AGENT_GIT_TOKEN" <runs_dir>/.cache/git` 确认没有输出，同时确认 `~/.git-credentials` 和系统钥匙串里没有存下令牌。
    2. 沙箱挂载：在 152 的同名 bind 部署下（runs_dir 在同名挂载里），用 git 来源的 `[skills].dirs` 跑一次 docker 沙箱运行，确认 `sandbox_exec` 里能看到 `/skills` 下的 git Skill。
- 2026-11-28（主会话）：不修的几条接受；`config show` 只看 `[server].runs_dir` 记为已知限制。主会话把 origin/main（含 163 的 Skill tar 复制）合进本分支（无冲突）后再做服务器核查。
- 2026-11-28（主会话）：服务器核查（`2901107`，含 163，$0）：(1) 公开仓库 `git+https://github.com/octocat/Hello-World@master#README` 作 `instructions.files`，`web` 启动拉到 `<runs_dir>/.cache/git/…`，浅克隆、`.git/config` 没有 remote，`config show` 显示本地路径和"pulled by the server"；设了假的 `git_token`，克隆目录、日志、`~/.git-credentials` 里都没有它（公开仓库没触发 askpass，令牌路径只由单元测试覆盖）。(2) `git+file://` 仓库的 Skill 经 `run_plugins` 和 `DATA_AGENT_SKILL_MOUNTS` 进 Docker 沙箱：只读副本可读、脚本能跑（服务器以 root 跑，副本可写，即"主会话定"第 14 条的已知限制）。发现：单独 `run` 退出删掉拉取目录后，`~/.data-agent/cache/git/<克隆>/` 和指向已删拉取的 `current` 文件留着（`git_sources.py:282-289`），小。
- 2026-11-28（主会话）：PR #165 CI 绿；Codex GitHub app 1 条 P1（Codex 自己复现了）。**退回（第 1 轮）：在原分支 `worktree-154-git-context` 上接着修**：
  1. **P1：拉下来的目录里嵌套的符号链接能指到宿主机**（`src/data_agent/git_sources.py:405` 附近）：检查只 resolve 配置的那个目录本身，`#skills` 下 `skills/demo/host-data.txt` 指向检出目录外也放行；之后 `agent.packaged_skills()` 用 `shutil.copytree(..., symlinks=False)` 把链接解引用、把宿主文件复制进 agent 看得见的插件。恶意的仓库更新可以借此带出宿主的凭据或库文件。接受一个目录前（首次拉取和每次刷新）检查它下面所有符号链接的目标都在检出目录内，越界就拒绝这次拉取（首次拉取报错点名文件；刷新时照旧用上一次的内容、记 ERROR）。配修复前会失败的单元测试（嵌套链接、链接到目录、链接链）。
  2. **单独 `run` 退出后留下的克隆目录和 `current` 文件**（服务器核查发现，`git_sources.py:282-289`）：删掉自己的拉取时，如果这个克隆目录下已没有别的拉取，连同目录和 `current` 一起删；`current` 不能指向已删的拉取。配单元测试。
- 2026-11-28（主会话）：155 的产品镜像里没有 `git`。154、155 后合入的一方在 `Dockerfile` 产品阶段装 `git`（154 的 Authority 照此放宽到 `Dockerfile` 这一行），`docs/deploy.md` 的"见后续"改成 git 来源的写法。
- **2026-11-28（工单 agent，claude-code opus 5.5，退回第 1 轮的修复）**
  - **开工**：先 merge `origin/main`，无冲突（`484edba`）。
  - **退回第 1 条：拉下来的目录里，嵌套的符号链接能指到检出目录外**（`eb74c1c`，后两次提交补全）。
    - `check_paths` 对每个值的路径调用新函数 `link_problem`（`src/data_agent/git_sources.py`）。它照 `copytree(symlinks=False)` 的走法往下走，进目录链接时也跟进去。
    - 拒绝三种链接，报错点名仓库里的文件（如 `skills/demo/host-data.txt is a link out of the repository`）：
      - 指到检出目录外的链接。
      - 链接循环：`resolve` 抛错，或 `stat` 报 `ELOOP`。
      - 复制会无限展开的目录链接：链接指到自己的上级目录，或两个目录互相链接。
    - 首次拉取、每次刷新、服务器重启时沿用旧拉取，三条路径都走这个检查。刷新时被拒的拉取照旧用上一次的内容，并记 ERROR。
    - 测试，修复前都会失败：
      - `test_a_link_out_of_the_repository_below_a_values_path_is_refused`，5 种情形：嵌套文件、链接到目录、链接链、经仓库内目录再链出去、自身循环。
      - `test_a_refresh_bringing_a_nested_link_out_keeps_the_previous_pull`。
      - `test_a_directory_link_a_copy_would_follow_forever_is_refused`，2 种情形：链到上级目录、两个目录互链。
    - 反向测试：
      - `…inside_the_repository…_is_taken`：仓库内的链接放行。
      - `…sibling_directory_is_taken`：链到兄弟目录放行。
      - `…dangling_link…_is_taken`：仓库内的悬空链接放行。
  - **退回第 2 条：单独 `run` 退出后留下克隆目录和 `current` 文件**（`eb74c1c`）。
    - `discard` 删掉自己的拉取后：`current` 指向的拉取已不在，就删掉 `current`；克隆目录空了就用 `rmdir` 删掉。用 `rmdir`，是因为别的进程正往里拉时目录不空，不会被删。
    - `current_pull` 是 `discard` 和 `recorded` 共用的读取函数。首次拉取被拒时，空的克隆目录也一并删掉。
    - 测试：
      - `test_discard_removes_what_it_pulled`：加了"克隆目录和 `current` 都没了"的断言。
      - `test_discard_keeps_another_runs_pull_and_no_current_names_a_removed_one`。
  - **审查 1：`da-review main`**（看到 `eb74c1c`，输出在 `runs/154/da-review-r3.txt`）。1 条 P2，属实，已修（`d837702`）。
    - 问题：服务器重启时，首次拉取在检查同一仓库的后一个值之前就切了 `current`。新提交如果删了后一个值的路径（如 `#notes.md`），启动会直接退出，`current` 里记的上一次拉取也丢了。这段代码是上一轮写的，不是本轮的改动，照样修了。
    - 修法：新增 `GitSources.expect`，由 `cli.pull_git` 在解析前调用。首次拉取先检查同一仓库所有值的路径，再切 `current`。
    - 附带修了一处：报错原来点名的是正在解析的键，现在点名出错那个值的键（新增 `PullError.path` 和 `failed_key`）。
    - 测试：
      - `test_a_restarted_server_whose_new_commit_lacks_a_later_values_path_keeps_the_earlier_pull`。
      - `test_a_first_pull_missing_a_later_values_path_names_that_values_key`。
  - **审查 2：`eng:code-review main`**（Standards、Spec 两个子 agent，看到 `d837702`）。
    - Spec：没有阻断项，两条退回都已实现，没有越出 Authority。
    - Standards，修了的（`8b1d20b`、`0c413ba`，带测试）：
      - 链到上级目录，或两个目录互链，会让 Skill 打包无限递归后崩溃（`agent.py:2000`）。已核实，现在拒绝。
      - 循环检查原来依赖 3.12 的 `resolve` 会抛错，现在另外用 `stat` 的 `ELOOP` 判断。
      - `current` 的读取原来写了两份，已合成 `current_pull`。
      - `link_out` 改名为 `link_problem`；`discard` 也清空 `expected`；docstring 语病。
    - 决定，主会话定：仓库内的悬空链接放行。`[sources.*].docs` 是挂载进沙箱的，不复制（`cli.py:245-253`），拒绝它们会添一条以前没有的限制。指到检出目录外的悬空链接照旧拒绝。
  - **不修的，以及理由**：
    - `failed_key` 有 Feature Envy 的嫌疑：只有 `cli` 知道键和值的对应，`git_sources` 不知道。
    - `resolve` 对已检查过的拉取会再走一遍：只是遍历目录，成本小。
    - `discard` 先读 `current` 再删，中间别的 run 可能写了新的 `current`，被误删。`run` 不读 `current`，影响只是 `config show` 少一行。
    - `rmdir` 和别的进程的 `mkdir` 竞争：Spec 子 agent 核实过，`git init` 会重建上级目录。
    - 指向仓库内 `.git` 的链接放行：`.git/config` 里没有 remote 和令牌，而且这在本轮之前就是这样。
  - **已知限制**：
    - 遍历不再去重已访问的目录：链接扇出很多的仓库，检查的开销和一次复制相当。
    - 循环检查只在 3.12 上跑过，3.13 及以后的 `ELOOP` 分支未确认。
  - **`make check`**（在 `0c413ba` 的代码上，输出在 `runs/154/make-check-r2.txt`）：
    - ruff：All checks passed；格式：567 files already formatted。
    - basedpyright：0 errors。
    - pytest：4080 passed, 3 skipped, 87 xfailed。
    - web：465 passed。
    - exit=0。
  - **`uv run pytest tests/acceptance/test_cloud_git_sources.py -v`**：7 passed。
  - **真实运行**（$0，本地 `file://` 仓库；脚本 `runs/154/evidence-r2.sh`，输出 `runs/154/evidence-r2.txt`，在 `0c413ba` 的代码上）：
    1. 首次拉取成功。
    2. 提交一个嵌套的外链后刷新：`ERROR: … skills/demo/host-data.txt is a link out of the repository; still using the previous pull`，路径不变。
    3. 提交 `skills/demo/up -> ..` 后刷新：`ERROR: … skills/demo/up is a link loop; still using the previous pull`，路径不变。
    4. 换一个空 root 重新首次拉取：`PullError: … skills/demo/up is a link loop`，root 下什么都没留下。
    5. `data-agent run`，第二个键的路径不存在：`<R>/c1.toml: instructions.files: git pull of …: no missing.md in it`，点名对的键。
    6. `data-agent run` 拉取后，在"没有数据源"那一步退出，`~/.data-agent/cache/git` 是空的。另用一个包装脚本打出了运行中的拉取目录：`pulled into: <R>/.data-agent/cache/git/repo-main-…/20261129T022907-d6be5384 exists: True`；退出后为空：`cache at exit (after discard): []`。
- 2026-11-28（主会话）：仓库内的悬空链接放行（指到检出目录外的照旧拒绝），接受。
- 2026-11-28（主会话）：退回第 1 轮核查：CI 绿（`0c413ba`）；Codex 1 条新 P2（P1 是已修的旧意见）。**退回（第 2 轮，最后一轮）：在原分支 `worktree-154-git-context` 上接着修**：
  1. **刷新不查路径的类型**（`src/data_agent/web/app.py:118` 附近、`git_sources.check_paths`）：仓库更新把 `docs` 目录换成普通文件、或把 `instructions.files` 的文件换成目录时，`check_paths()` 只查存在、`resolve_git()`/`config_sources()` 都不查类型，刷新被接受；服务器空闲时 `git.prune()` 删掉上一次能用的检出，之后的运行在 `check_context()` 失败，没有照"拉失败时继续用上一次"。按键查类型（`skills.dirs`、`sources.*.docs` 要目录，`instructions.files` 要文件），首次拉取、刷新、重启沿用旧拉取三条路径都查；刷新时不合格就不发布、保留上一次的检出、记 ERROR。配修复前会失败的单元测试（docs 变文件、说明文件变目录）。
- **2026-11-28（工单 agent，claude-code opus 5.5，退回第 2 轮的修复）**
  - **开工**：先 merge `origin/main`，无冲突（`5223044`）。
  - **退回第 2 条（最后一轮）：刷新不查路径的类型**（`894192e`，审查后 `d7a9d71`）。
    - 每个值的路径现在按键查类型：`skills.dirs`、`sources.*.docs` 必须是目录，`instructions.files` 必须是文件。类型不对时报错，如 `git pull of …: docs is no directory`、`notes.md is no file`。
    - 键对应的类型和 git 键写在一起：`config.GIT_KEY_KINDS`，`GIT_KEYS` 从它推出来。`cli.pull_git` 用 `config.git_kind(key)` 查出类型，调 `GitSources.expect(values, kind)` 登记。
    - `check_paths` 在存在检查和外链检查之后，再查类型。三条路径都走这个检查：
      - 首次拉取。
      - 刷新：不合格就不发布，`current` 不变，记 ERROR "still using the previous pull"。上一次的检出还是 current，所以 `prune` 不会删它。
      - 服务器重启时沿用旧拉取。
    - 没经过 `expect` 直接调 `resolve` 的（151 契约、`config show`）只查存在，行为和以前一样。
    - 测试（新增 5 个，Spec 子 agent 把它们放到修复前的 `src` 上跑过，5 个全失败）：
      - `test_a_first_pull_whose_path_is_the_wrong_type_for_its_key_names_the_key`，2 种情形：docs 变成文件、说明文件变成目录。报错点名对的键。
      - `test_a_web_refresh_whose_path_is_the_wrong_type_keeps_the_previous_pull`，同样 2 种情形。走 `pull_git` 和 `refresh_git`，断言以下几点：
        - `launcher.config` 和 `launcher.sources` 不变。
        - 旧的 docs 和 notes 仍能读到。
        - `current` 不变。
        - 有 ERROR 日志。
      - `test_a_restarted_server_whose_new_commit_has_a_path_of_the_wrong_type_keeps_the_earlier_pull`。
  - **审查 1：`da-review main`**（看到 `894192e`，输出在 `runs/154/da-review-r4.txt`）：没有要处理的问题。
  - **审查 2：`eng:code-review main`**（Standards、Spec 两个子 agent，看到 `894192e`）：
    - Spec：没有阻断项。核实了三件事：
      - 服务器的 `GitSources` 和调用 `expect` 的是同一个实例，刷新能拿到类型。
      - 三条路径都查了类型。
      - `config show` 和 `mcp-server` 不受影响。
    - Standards：没有硬性违规；锁的用法核实过，不会死锁。修了的（`d7a9d71`）：
      - 键到类型的映射原来散在 `cli` 里，靠 `else DIRECTORY` 兜底，以后加 git 键容易漏改。现在移到 `config.GIT_KEY_KINDS`。
      - 类型原来是裸字符串，改成 `Literal["directory", "file"]`。
      - `expect` 的 `kind` 原来可以不传，现在必须传。
      - 测试里 `change: Any` 改成 `Callable[[Repo], None]`。
  - **不修的，以及理由**：
    - 同一个 git 值同时写在 `instructions.files` 和一个目录键下时，两种类型都要满足，永远过不了，报错里只写一种类型：配置本身就自相矛盾，拒绝是对的。
    - `self.kinds`（按值记）和 `self.expected`（按克隆记）存了重叠的信息：两者服务的调用方不同（首次拉取、刷新），合并的收益小。
    - 没有单独测 `skills.dirs` 变成文件：工单只要求 docs 变文件、说明文件变目录。`skills.dirs` 和 docs 走同一个目录类型分支。
  - **`make check`**（在 `d7a9d71` 的代码上，输出在 `runs/154/make-check-r4.txt`）：
    - ruff：All checks passed；格式：567 files already formatted。
    - basedpyright：0 errors。
    - pytest：4085 passed, 3 skipped, 87 xfailed。
    - web：465 passed。
    - exit=0。
  - **`uv run pytest tests/test_git_sources.py tests/acceptance/test_cloud_git_sources.py`**：86 passed（验收文件仍是 7 passed）。
  - **真实运行**（$0，本地 `file://` 仓库，`refresh = "5s"`；脚本 `runs/154/evidence-r3.sh`，输出 `runs/154/evidence-r3.txt`，在 `d7a9d71` 的代码上）：
    1. 起 `data-agent web`，`/healthz` 返回 `{"ready":true}`。`current` 是 `20261129T042701-f5da93d2`，docs 内容是 `# shop v1`。
    2. 提交一次，把 `docs/` 换成普通文件。过了刷新间隔后，`current` 不变，克隆目录下只有那一份拉取，docs 仍是 `# shop v1`。日志：`ERROR: data_agent.git_sources: git pull of file://<R>/remote/context@main: docs is no directory; still using the previous pull`。
    3. 再提交一次，`docs/` 恢复成目录，`notes.md` 换成目录。过了刷新间隔后，`current` 不变，notes 仍是 `notes v1`。日志：`ERROR: … notes.md is no file; still using the previous pull`。
    4. 单独跑 `data-agent run`，首次拉取同一个提交，exit=2：`<R>/config.toml: instructions.files: git pull of file://<R>/remote/context@main: notes.md is no file`。`~/.data-agent/cache/git` 下没留下任何拉取。
- 2026-11-28（主会话）：155（`67f2c3c`）和 158（`90d25e4`）已合入，本分支和 main 在 `cli.py`、`config.py`、`web/app.py` 冲突。**接着做：合并 origin/main、解冲突**（158 的设置存储、按作用域解析、`open_sources` 与本工单的 git 拉取、刷新、`resolve_git` 两边都保留；git 值解析成本地路径后再交给设置解析），并在 `Dockerfile` 产品阶段装 `git`、改 `docs/deploy.md`：第 113 行"见后续"改成 git 来源的写法（地址、令牌变量、`[server].refresh`）、第 217 行"镜像里没有 `git`"删掉。不算退回轮次。
- 2026-11-28 (merge round, not a return round): merged origin/main (155 `67f2c3c`, 158 `90d25e4`), commit `d3018c8`.
  - Conflict resolution:
    - config.py: kept both sides' schema keys (`refresh`, `git_token`, `db_path`, `org_admins`) and both `EffectiveConfig` fields (`git`, `under_env`).
    - web/app.py: create_app takes both `store` and `git`/`refresh_seconds`.
    - cli.py:
      - `run_config` now pulls git before `apply_store`, because 158's `rebuilt` drops the `git` field.
      - The 158 functions (`run_settings_of`, `open_servers`, store opening) are all kept.
      - `config show` is `shown_git` followed by `show_settings`.
  - Problem the conflicts didn't show: the store's org layer is seeded from the files' `skills.dirs` and `instructions.files` as written, so resolution puts the raw git URL back over the pull's path. Reproduced: the run got `org` + `git+file://…`; mismatches were false.
    - Fix inside Authority: `config.with_pulls` swaps in the latest pull's path after the layers apply (the store keeps the value as written; a pull's path goes stale on refresh and prune deletes it).
    - `file_value` returns the git value as written.
    - Wired into `stored_settings` (`data-agent run`) and `show_settings`.
    - Tests: `test_the_layers_over_a_pulled_config_get_its_paths`, `test_config_show_with_a_store_gives_the_servers_pull`, `test_a_run_whose_store_was_seeded_from_its_git_values_reads_their_pull`. The first two failed before the fix (the third was stubbed: run exit 2 `org: instructions.files: no instructions file git+file://…`).
  - Dockerfile: product stage `apt-get install --no-install-recommends git`.
  - docs/deploy.md:
    - Removed the git-sources line from "see later"; new "上下文从 git" section (address syntax, path type per key, pull/refresh/failure behaviour, `${VAR}` token and GIT_ASKPASS, `config show`).
    - Added the git token variable to the secrets table.
    - Removed the "no git in the image" known limitation.
  - make check: ruff All checks passed; 575 files already formatted; basedpyright 0 errors; pytest 4192 passed, 3 skipped, 51 xfailed; web 465 passed; exit=0 (runs/154/make-check-merge.txt). test_cloud_git_sources / test_git_sources / test_settings_* / test_deploy / acceptance test_settings*: 202 passed, 51 xfailed, no XPASS.
  - da-review main (runs/154/da-review-merge.txt), both points confirmed against the code:
    - P1: `Launcher.settings` doesn't apply `with_pulls`, so web runs get the raw git URL and clone their own copy.
    - P2: `Launcher.submit` reads the settings and source before taking `self.lock`; a refresh in between lets prune delete the checkout the run is about to use. Conversation turns already read under the lock.
  - Blocked: both fixes are in web/launcher.py, outside Authority, and this branch never touched it. Proposal:
    - (1) launcher.py:195 becomes `opened(with_pulls(resolve(self.config, self.store, where).config, self.config))`; remove the xfail on `test_a_web_run_with_a_seeded_store_gets_the_pull_paths` (passes once the change is in, checked by monkeypatch).
    - (2) In `submit`, move `with self.lock:` up to cover `self.settings(where)` and `self.check(...)` (neither takes the lock, no deadlock), and add a test.
  - Open point for the main session: a git value set only in a store layer (not in the files) is never pulled by the server; with_pulls leaves it as written. Is that allowed or refused at write time? No contract decides it.
  - Not done this round: eng:code-review; real web run; image built and checked on the server.
- 2026-11-28（主会话）：授权本工单改 `src/data_agent/web/launcher.py` 这两处（主会话扩 Authority）：(1) `Launcher.settings` 套 `with_pulls`，去掉 `test_a_web_run_with_a_seeded_store_gets_the_pull_paths` 的 xfail；(2) `submit` 把 `with self.lock:` 上移盖住读设置和检查，配测试。开放问题由主会话定（`decisions.md`"主会话定"第 15 条）：只在存储层（没在文件里）写的 git 值，写入时拒绝（`Store.set` 和设置 API 报错，点名键：git 来源只能写在部署层的配置文件里）。**接着做以上三条**，再 `eng:code-review main`，然后交回。不算退回轮次。
- **2026-11-28 (ticket agent, claude-code opus 5.5; this round is not a return round)**: did the three items from the main session's last Comment.
  - **Implementation** (`20ba17b`):
    1. `web/launcher.py` `Launcher.settings`: now returns `opened(with_pulls(resolve(self.config, self.store, where).config, self.config))`. The xfail on `test_a_web_run_with_a_seeded_store_gets_the_pull_paths` is removed and the test body is unchanged. Before the fix the run's config file held the raw `git+file://…`.
    2. `Launcher.submit`: `with self.lock:` now covers `settings`, `network_for` and `check`, the same order `Conversations.send` already uses. This closes the gap where a refresh between reading the settings and starting the run could prune the pull the run was about to use.
       - New test `test_a_web_run_reads_its_settings_and_source_under_the_lock`. Before the fix it failed with `('settings', False)`.
       - Nothing inside the block takes the lock again, so it cannot deadlock (checked by the Standards reviewer).
    3. `settings/store.py` `Store.set`: refuses a git value in any scope, naming the key: `<key>: a git source is set only in the deployment's config files, which the server pulls; the settings store takes a local path` (decisions.md 主会话定 item 15).
       - `seed` and `use_file` still store the files' git values as written, and `with_pulls` swaps in the latest pull's path.
       - `sources.*.docs` is not a settings key, so the store already refused it.
       - New test `test_the_store_refuses_a_git_value_naming_its_key`, run for org and `workspace:slack:…` against `skills.dirs` and `instructions.files`. Before the fix it did not raise.
       - The assertion I added last round that wrote a git value with `store.set` is deleted; it was my own test, not an acceptance test.
  - **Review: `eng:code-review main`** (Standards and Spec sub-agents, run on `20ba17b`):
    - Spec: items (1)–(3) are all met and nothing is out of scope.
    - Standards: no hard violations. Fixed in `e4b2376`:
      - The store now checks the key is a settings key before checking for a git value, so a key that isn't a settings key keeps its old error message.
      - The git-value check (`is_git_key` + `is_git_value`) was repeated in the store and in `with_pulls`; both now call one helper, `config.holds_git_value`.
      - The lock test now also covers `network_for`.
  - **Not fixed, and why:**
    - The settings HTTP API (159/160) does not exist yet. The refusal is in `Store.set`, so the API is covered as long as 159/160 write through it.
    - The lock now also covers the sqlite store read, so a slow write can briefly block `cancel` and `watch`. Conversation turns already work this way.
    - `prepare` and `config_args` are not separately tested under the lock (the test stubs `launch`). They run inside the same `with` block, and `launch` is documented as called with the lock held.
  - **Open point for the main session** (existed before this round): `seed` runs only when the store is first created. If an operator later changes a git value's URL or ref in the files, the org layer still holds the old one. The server doesn't pull it, so `with_pulls` passes the raw `git+…` through to the run, and `resolve`'s mismatches note shows it without stopping it.
    - This conflicts with item 15's "服务器只拉文件里的" (the server pulls only what is in the files).
    - Choices: handle it in a follow-up ticket (refuse or replace stale seeded git values at resolve time), or document "after changing a git value, run use_file".
    - The branch in `with_pulls` that keeps an unpulled value as written stays for this case.
  - **`make check`** (code at `e4b2376`, output in `runs/154/make-check-r6.txt`):
    - ruff: All checks passed; format: 575 files already formatted.
    - basedpyright: 0 errors.
    - pytest: 4198 passed, 3 skipped, 50 xfailed.
    - web: 465 passed.
    - exit=0.
    - The run on `20ba17b` (`runs/154/make-check-r5.txt`) had the same result.
  - **`uv run pytest tests/test_git_sources.py tests/acceptance/test_cloud_git_sources.py -q`**: 95 passed.
  - **Not done:** `da-review` was not run this round (it was not in the instructions). No real web run and no image check on the server yet.
- 2026-11-28（主会话）：开放问题由主会话定（`decisions.md`"主会话定"第 15 条补完）：git 值永远以部署层文件为准，存储里播种的 git 值副本在解析时忽略（文件里改了 git 地址或 ref 不需要 `use_file`）。159 已合入（PR #167），本分支在 `cli.py`、`web/app.py` 冲突。**接着做**：(1) 合并 origin/main、解冲突（159 的登录、`Access`、`login`/`access` 参数和 Cookie 与本工单的 `git`/`refresh_seconds` 两边都保留）；(2) 解析时对 git 键忽略存储层的值、用文件的（配修复前会失败的测试：播种后改文件的 git ref，运行拿到新 ref 的拉取路径）。之后 `make check`、`da-review main`。不算退回轮次。
- **2026-11-28 (ticket agent, claude-code opus 5.5; not a return round)**: did the two items from the main session's last Comment.
  - **(1) Merged origin/main (159)** (`335894f`). Two conflicts, both resolved by keeping both sides:
    - `cli.py` `serve_web`: `create_app(... login=login, access=access, **git/refresh_seconds)`.
    - `web/app.py`: both sides' imports (`resolve_git`/`GitSources` and the `Access`/`login` imports); the `create_app` signature has `login`, `access`, `git`, `refresh_seconds`; the docstring covers both.
    - The rest merged on its own. In the merged code, `refresh_loop`/lifespan and 159's `RequireToken`/`add_login` don't touch each other.
  - **(2) Git keys take the files' value** (`667dac6`):
    - `settings/resolve.py` `resolve`: for a git key, a store value that holds a git value (`config.holds_git_value`) is skipped in every layer of the chain. Because `Store.set` refuses git values, any git value in the store is a copy from the seed or `use_file`.
    - The same values are no longer reported as org-layer mismatches, since they are ignored and do not conflict with the files.
    - Updated the `config.with_pulls` docstring to match.
    - Outside the listed Authority: `settings/resolve.py` is not in it. Changed under the instruction "解析时"; the main session should confirm.
    - Tests that failed before the fix:
      - `test_the_files_git_values_win_over_the_seeded_copies_in_the_store`: seeded with `@main`, then the file changed to `@next`; the run should get `next`'s pull path and no mismatch. Before the fix it failed with a `Mismatch(skills.dirs …)`.
      - `test_a_run_reads_the_pull_of_the_files_git_ref_changed_after_the_seed`: `data-agent run` after the seed, with the file changed to `@next`; the prompt should have NEXT-NOTE and not GIT-NOTE. Before the fix: exit 2, `org: instructions.files: no instructions file git+file://…@main#team/notes.md`.
    - Changed an assertion in my own test `test_config_show_with_a_store_gives_the_servers_pull` (not an acceptance test): the source of `skills.dirs` in `config show` went from `org` to the config file path, as decision 15 requires.
  - **make check** (on `667dac6`, `runs/154/make-check-r7.txt`, one run): ruff All checks passed; 578 files already formatted; basedpyright 0 errors; pytest 4270 passed, 3 skipped, 26 xfailed, 0 XPASS; web 465 passed; exit=0.
  - **da-review main** (`runs/154/da-review-r7.txt`): 1 finding.
    - P2 `git_sources.py:127`: `urlsplit` raises a bare `ValueError` on a malformed URL. It skips `git_value`'s file-and-key wrapping, and with a fullwidth `＠` the message repeats the password. Confirmed against the code and reproduced: `ValueError netloc 'u:secretpw＠host' contains invalid characters…` and `Invalid IPv6 URL`.
    - Fixed (`6a213d9`): the parser's error now becomes `GitValueError("not a URL …") from None`, without the original message.
    - Tests: two new cases in `test_a_git_value_written_wrong_is_refused` (fullwidth at sign, unclosed IPv6 bracket) that assert `hunter2` is not in the message. Both failed before the fix.
    - Checks after the fix (`runs/154/check-r7-fix.txt`): ruff and format pass, basedpyright 0 errors, `tests/test_git_sources.py` + `tests/acceptance/test_cloud_git_sources.py` 99 passed. The full `make check` was not run again.
  - **Not done:** `da-review` and `eng:code-review` were not run on the `6a213d9` fix; no real-model run, no real web run, no image check on the server.
- 2026-11-28（主会话）：`settings/resolve.py` 的改动（超出列出的 Authority）接受。
- 2026-11-28（主会话）：服务器镜像核查（`6a213d9`，$0）：`docker build` rc=0；容器里 `id -u` 10001、`/usr/bin/git`、`git version 2.47.3`、`git ls-remote https://github.com/git/git HEAD` 拿到提交号；镜像已删。
- 2026-11-28（主会话）：CI 绿、Codex 当前 head 无新意见（`6a213d9`）；镜像里有 git。PR #165 squash 合并（`e6addd7eb3a2d2a28db61136778d1caf04485b0a`）。Status done。
- 2026-12-13（主会话）：线上真实检查（部署 `059211f`，私有仓库 `kevinWangSheng/data-agent-context-test`，人建的 fine-grained 只读令牌写进服务器密钥文件 `DATA_AGENT_GIT_TOKEN`；`config.toml` 加 `[server].git_token = "${DATA_AGENT_GIT_TOKEN}"` 和 `[instructions].files = ["git+https://github.com/kevinWangSheng/data-agent-context-test@main#team/notes.md"]`，备份 `config.toml.bak-20261213-git`）：
  - 第一次：令牌只有 Metadata、没有 Contents 读权限，启动拉取 403，`data-agent web` 报 `instructions.files: git fetch … failed: … 403` 退出，容器反复重启约 2 分钟；换回备份后恢复。令牌没出现在报错里。首拉失败让整个服务起不来，记进 `.scratch/product-config/decisions.md` 后续。
  - 人补上 Contents: Read-only 后通过：容器 healthy；克隆在 `/srv/data-agent/runs/.cache/git/data-agent-context-test-main-571b3568e1f7/20261213T075036-8def562f/`（`current` 指针文件在旁边）；`.git/config` 里没有 remote 和令牌；容器日志里没有 `github_pat`。
  - Slack #data-agent-test 提问"How many orders are in the demo source?" → run `20261213T075055Z-1651dd`，回答 10，最后一行是说明文件要求的 `context: from private git`；`config` 事件里 `instructions.files` 是解析后的本地路径，`git_token` 记成 `${DATA_AGENT_GIT_TOKEN}` 原文。花费 $0.0039。
  - 检查后 `config.toml` 换回备份（去掉 git 配置），容器 healthy，公网 `/healthz` 200。密钥文件里的令牌留着（7 天后过期）。
