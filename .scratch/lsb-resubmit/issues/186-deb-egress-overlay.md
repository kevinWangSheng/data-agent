# 186 — data-eng-bench 运行层网络隔离（overlay）

Status: done
Blocked by: 185
Spec: ../spec.md
Claimed by: claude-opus-5-5 (ticket agent)
Branch: worktree-186-deb-egress-overlay

## Goal

不改上游任务文件，用一个运行层的 compose overlay 让 data-eng-bench 的每个 trial 在 agent 阶段只能访问模型 API 主机；`ablate` 和 `board` 跑 DEB 时自动带上这个 overlay 并设好 `DA_MODEL_HOST`；没有主机名就拒绝启动。

## Authority

- May edit：新建 overlay 文件（放在 `evals/configs/` 下，名字自定）、`evals/configs/data-eng-bench-duckdb.data-agent.yaml`（引用 overlay，或由 ablate/board 传 `--extra-docker-compose`，二选一，选法和理由写进 Comments）、`evals/ablate.py` 和 `evals/board.py` 里 DEB 那一路（复用 185 的主机名推导函数）、`tests/`（除 `tests/acceptance/`，新测试放新文件）、`docs/setup.md` 的 DEB 一节、`evals/configs/livesqlbench.data-agent.yaml` 头部注释（只改注释）。
- Must not edit：上游 DEB 任务文件，`src/`，`evals/harbor_agent.py`，LSB 生成器（185 的范围），`tests/acceptance/`，其他工单的文件。
- Server access：`da-remote` 只读命令和 `da-remote exec`，只跑不花钱的 oracle 或探针。
- Spend cap：$0。

## Context

1. 决定：`../decisions.md` 第 3、6、7 项。实测：`../spec.md` "实测"第 6 条，内容包括 overlay 的写法、oracle 结果、那 5 道 `allow_internet` 题。
2. 上游任务的 compose 给 main 写了 `network_mode: ${NETWORK_MODE:-bridge}`（`~/dev/AI/data-agent-refs/data-eng-bench`，origin/HEAD）。overlay 要把 main 改成 `network_mode: service:<自己的 sidecar>`，并加 `cap_drop: [NET_RAW]`。sidecar 用 Harbor 自带 sidecar 的构建上下文，设 `EGRESS_CONTROL_INITIAL_NETWORK_MODE=allowlist`、`EGRESS_CONTROL_INITIAL_ALLOWED_HOSTS=${DA_MODEL_HOST:?}`。
3. DEB 榜单 CI 的静态检查（`leaderboard/src/leaderboard/ci/static_analysis.py:69-71`）只看超时倍数和资源覆盖。overlay 不能碰这两项。维护者是否接受 overlay `未确认`，在 Comments 里写明。
4. `board` 用 registry 路径 `-d`（`evals/board.py:178`）；overlay 在 `-d` 下是否生效，实测时没有验证（`未确认`），本工单要验证。
6. 185 的遗留（主会话 2026-12-18 加入）：`evals/configs/livesqlbench.data-agent.yaml` 头部的手动 `harbor run` 示例要补上 `--allow-agent-host <模型主机>`，否则照着跑 agent 连不上模型。
5. 那 5 道 `allow_internet = true` 题：不放行任何其他主机（decisions 第 7 项）。在 `docs/setup.md` 里列出这 5 道题，写明隔离后它们预计失败。

## Acceptance

- [ ] 单元测试：DEB 的 Harbor 命令（ablate 和 board 两条路径）带上了 overlay，`DA_MODEL_HOST` 的值是 `DATA_AGENT_BASE_URL` 的主机名；拿不到主机名时退出 2；overlay 文件里 main 是 `service:<sidecar>` 且有 `cap_drop: [NET_RAW]`。
- [ ] 服务器（不花模型费用）：dev 题 `dbt-daily-order-summary` 用 `--path` 和 `-d` 各跑一次 oracle，都得 1.0；探针证明 huggingface、github 失败、SO_MARK 绕过失败、模型主机能连上。贴命令和输出。
- [ ] `evals/configs/livesqlbench.data-agent.yaml` 头部的手动示例带 `--allow-agent-host`。
- [ ] `make check` 通过。

## Evidence required

单元测试输出；服务器上的命令和真实输出。

## Stop conditions

- 实测结论（spec "实测"）在本地或服务器上复现不了，或者需要放行模型主机以外的任何主机：停下交回，不扩大白名单。
- 需要改 `src/`、改上游任务文件，或者需要改 spec 没提到的行为：停下交回。
- 审查修复两轮还不过：停下交回。

## Failure handling

Status `ready-for-human`；Comment 写明试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 1
- Model spend: $0
- Outcome: implemented; server acceptance passed on `--path` and `-d`
- Human review minutes: —

## Comments

**Implementation choice (one of two):** ablate and board pass `--extra-docker-compose <absolute path>` themselves; the job yaml does not reference the overlay.
- A relative path in the yaml would resolve against the directory `harbor` is started from, including the file hash Harbor records for it. An absolute path doesn't have that problem.
- Harbor writes the overlay path into the job's `config.json`, so `harbor job resume` keeps it.
- The header of `data-eng-bench-duckdb.data-agent.yaml` now has a manual example that includes the overlay.

**What changed:**
- **Overlay** `evals/configs/data-eng-bench-egress.compose.yaml`:
  - Adds a sidecar `da-egress` built from Harbor's own egress-control sidecar. It runs in allowlist mode with `${DA_MODEL_HOST:?}` as the only allowed host.
  - The sidecar's build path comes from `${DA_EGRESS_SIDECAR_CONTEXT:?}`, because Harbor's install path differs between machines.
  - `main` gets `network_mode: service:da-egress` and `cap_drop: [NET_RAW]`.
  - The upstream task files are unchanged.
- **ablate (data-eng-bench) and board**:
  - Before writing anything, they work out the hostname (from `DATA_AGENT_BASE_URL`, else the profile's `base_url`, reusing 185's `model_host`). Without one they exit 2.
  - They put `DA_MODEL_HOST` and `DA_EGRESS_SIDECAR_CONTEXT` into their own process environment. The smoke run, the job and `harbor job resume` all inherit them; resume keeps the overlay from `config.json` but not these variables.
- **LSB config header**: the manual example now has `--allow-agent-host <model API hostname>`.
- **docs/setup.md**: a new data-eng-bench network-isolation section, which lists the 5 `allow_internet = true` tasks as expected to fail:
  - dbt-customer-cltv-forecasting
  - dbt-customer-cross-sell-insights
  - dbt-fix-cac-payback-waterfall
  - dbt-fix-email-attribution
  - dbt-fix-paid-search-attribution
  - All 5 are in `evals/registry.json`. One of them is in the holdout split; the list only names it from upstream's `task.toml` and shows no failure detail.
- **Whether the maintainers accept an overlay is unconfirmed.**
  - The DEB CI static check only looks at timeout multipliers and resource overrides.
  - `BoardHarbor` now writes `extra_docker_compose` into the job config. The existing `test_the_leaderboard_ci_finds_the_agent…` test therefore runs the leaderboard CI's job and trial checks with the overlay present, and they pass.

**Unit tests:**
- `tests/test_deb_egress.py` and `tests/test_deb_egress_board.py`, 15 tests. They cover: the overlay structure; the ablate and board Harbor commands carrying the overlay; `DA_MODEL_HOST` set to the hostname of `DATA_AGENT_BASE_URL` for the smoke run, the job and a resume; exit 2 with nothing written when there is no hostname.
- Three existing tests used the model name `deepseek-pro`, which has no endpoint in the profile. They now set `DATA_AGENT_BASE_URL`.
- `make check`: exit 0, 4886 passed, 3 skipped (python), 538 passed (web). Log in `runs/186-egress/make-check.log`.

**Server (no model spend).** The overlay copied to `runs/186-egress/` has the same sha256 as the committed file, `7d298183…fdb0196`. The script is `runs/186-egress/check.sh`, run with `DA_MODEL_HOST=api.deepseek.com`:
- **Oracle** on `dbt-daily-order-summary`:
  - `--path /root/da-benchmarks/data-eng-bench/tasks -i dbt-daily-order-summary --extra-docker-compose …/overlay.yaml` → reward 1.0, 0 exceptions.
  - `-d snowflake-labs/data-eng-bench@v1.0 -i snowflake-labs/dbt-daily-order-summary --extra-docker-compose …` → reward 1.0, 0 exceptions. **This confirms the overlay also applies on the `-d` path.**
- **Probe agent** (`deb_egress_probe.py`), same output on both paths:
  ```
  https://huggingface.co BLOCKED URLError [SSL: UNEXPECTED_EOF_WHILE_READING]
  https://github.com / api.github.com / raw.githubusercontent.com / hub.getdbt.com BLOCKED (same)
  http://huggingface.co BLOCKED RemoteDisconnected
  model host api.deepseek.com REACHED http error 401
  SO_MARK -> huggingface.co FAIL PermissionError [Errno 1] Operation not permitted
  SO_MARK -> github.com FAIL PermissionError [Errno 1] Operation not permitted
  sidecar: mode: controlled egress / allowlist: 1 api.deepseek.com
  ```
- **Without `DA_MODEL_HOST`**, compose refused to start: `required variable DA_MODEL_HOST is missing a value`. The trial ended in a RuntimeError with no reward.

**Reviews:**
- `da-review main` (Codex): no actionable defects.
- `eng:code-review main`, Standards: no hard violations. I fixed one item, the duplicated variable names in `conftest.py` (commit `3d88f67`). Not fixed:
  - The global `os.environ` change is deliberate: it is what makes a resume inherit the variables. Passing `env=` explicitly would mean changing every fake Harbor in the existing tests.
  - The repeated per-benchmark `if` branches, the duplicated test helper, the `DEB_EGRESS_SIDECAR` constant being used only by tests, and the name `isolate_deb` are judgement calls I left as they are.
- `eng:code-review main`, Spec: no blocking gaps. Not fixed, so a decision for the main session:
  1. **Pre-186 jobs.** Enforcing "refuse a job whose `config.json` has no overlay" is behaviour the spec doesn't describe, and the existing tests' `FakeHarbor` doesn't record the overlay, so adding it means wider test changes. If it's wanted, it belongs in a follow-up ticket. 189 uses a new `--out`, so it isn't affected.
  2. **Fixed sidecar image tag** `data-agent-egress-sidecar:local`, taken from the spike. After a Harbor upgrade the old image could be reused, and concurrent trials may build the same tag at once. The server runs above were serial (one trial at a time), so this is untested under concurrency. Remove the old image after upgrading Harbor.
  3. data-agent's own install and run have not been tested through the overlay (the server checks used the oracle and the probe agent). The install is offline, so I expect no breakage. The first real DEB smoke run will confirm it.
- 主会话（2026-12-18）：Spec 审查留下的 1–3 不另开工单，记作已知限制：(1) 186 之前建的 --out 续跑不带 overlay，由文档规则“用新的 --out”约束；189 和之后的重跑都用新目录。(2) 固定 sidecar 镜像 tag：升级 Harbor 后要删旧镜像；并发构建同名 tag 目前未测，等第一次真实 DEB 运行时再看。(3) data-agent 经 overlay 的安装和运行，由第一次真实 DEB smoke 确认。
- 主会话（2026-12-18）：PR #193；CI 绿；Codex GitHub app 在 3d88f67 上无意见。squash 合并为 463c12a，PR 状态 MERGED。
