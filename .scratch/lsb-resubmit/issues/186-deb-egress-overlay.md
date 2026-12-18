# 186 — data-eng-bench 运行层网络隔离（overlay）

Status: ready-for-agent
Blocked by: 185
Spec: ../spec.md
Claimed by: —
Branch: —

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

- Attempts: 0
- Review rounds: 0
- Model spend: $0 (data-agent model calls only, read from run event files; Claude Code / Codex subscription usage is not recorded)
- Outcome: —
- Human review minutes: —

## Comments
