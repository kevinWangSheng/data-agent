# 185 — LSB 任务网络隔离：只放行模型 API

Status: ready-for-agent
Blocked by: —
Spec: ../spec.md
Claimed by: —
Branch: —

## Goal

`evals livesqlbench tasks` 生成的每个 LSB 任务在 Harbor 里运行时，agent 阶段（以及 setup、verifier 阶段）只能访问模型 API 的主机名、本题的 Postgres 和 trial-write；`evals ablate --benchmark livesqlbench` 自动把模型主机名交给 Harbor；拿不到主机名就拒绝运行，不会悄悄以公网模式跑。

## Authority

- May edit：`evals/livesqlbench.py`（`task_toml`、`compose` 及其常量）、`evals/ablate.py`（拼 Harbor 命令的地方，约 `:653`，以及推导主机名的新函数）、`tests/`（除 `tests/acceptance/`；新测试放新文件，如 `tests/test_lsb_egress.py`）、`docs/setup.md` 的 LSB 一节（写明隔离方式，加几行）。
- Must not edit：`src/`、`evals/harbor_agent.py`、`evals/configs/data-eng-bench-*`、DEB 相关代码（工单 186）、`evals/lsb_submission.py`（工单 187）、`tests/acceptance/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：`da-remote` 的只读命令和 `da-remote exec`，用来在服务器上跑不花钱的 Docker 探针（见 Evidence）；不发起真实的模型运行（ticket agent 没有模型环境变量，真实 trial 由主会话在工单 189 里跑）。
- Spend cap：$0。

## Context

1. 决定：`../decisions.md` 第 2、6、8 项。实测结论和要用的配置片段：`../spec.md` "实测"第 1–5、7 条。
2. 要做的改动（来自实测，改动前先读代码确认）：
   - `task_toml()`（`evals/livesqlbench.py:239`）的 `[environment]` 里加 `network_mode = "no-network"`。不要只设 `[agent]`，那样 setup 阶段仍能上网（spec 实测第 5 条）。
   - `compose()`（`:291`）：main 加 `cap_drop: [NET_RAW]`；加服务 `harbor-docker-egress-control-sidecar`，只写 `networks.default.aliases`，值由 `DB_SERVICE`、`TRIAL_SERVICE` 常量生成。sidecar 的服务名要和 Harbor 的保持一致（`harbor/environments/docker/docker-compose-egress-control.yaml`；在 `harbor/environments/docker/docker.py` 里是 `_EGRESS_CONTROL_SERVICE_NAME`），最好直接从 Harbor 取这个常量，取不到就写成常量并加测试。
   - `ablate`：给 LSB 的 Harbor 命令加 `--allow-agent-host <host>`。`host = urlsplit(base_url).hostname`；`base_url` 先取 `DATA_AGENT_BASE_URL`，没有就取基础 profile 里主角色模型的 `[models.<name>].base_url`，和 `harbor_agent`、`ProfileModels` 的解析方式一致（先读它们怎么解析再照做）。拿不到主机名就退出 2，并说明原因。代码里不能出现 DeepSeek 的名字。
   - Harbor 在基线为 public 时会忽略额外主机，只打警告（spec 实测第 5 条）。所以要加测试：生成的 task.toml 必须是 `no-network`；Harbor 命令必须带上主机名。
3. LSB 别的东西都不动：主机名、`TRIAL_URL`、`layers/lsb/trial-write.toml`、`[verifier.env]`、`livesqlbench readonly`（它用自己的 `--network-alias`）。
4. 已经生成过的任务目录不会自动更新；重新生成由主会话在 189 里做（`da-remote benchmarks`）。
5. `harbor job resume` 是否保留 `--allow-agent-host`：`未确认`。读 `harbor/cli/jobs.py:1547` 附近和 ablate 的 resume 路径（`evals/ablate.py` 约 `:596`）。如果 resume 不保留，在 resume 命令里也加上主机名并配测试；没法确认的写进 Comments。

## Acceptance

- [ ] 单元测试：生成的 task.toml 的 `[environment]` 是 `network_mode = "no-network"`；生成的 compose 里 main 有 `cap_drop: [NET_RAW]`，sidecar 服务的别名正好是 DB 和 trial-write 两个服务名；ablate 拼出的 LSB Harbor 命令（含 resume，如果适用）带 `--allow-agent-host`，值取自 `DATA_AGENT_BASE_URL` 的主机名；没设这个变量时回退到 profile 的 `base_url`；两者都没有时退出 2。
- [ ] 服务器探针（不花模型费用）：用新生成器生成 1 道 Base-Lite 任务（只生成到服务器 `runs/` 下的临时目录，不覆盖正式任务目录），用不调模型的探针 agent 跑 Harbor（可以参考 `runs/egress-spike/` 里的探针 agent）。贴出输出：huggingface.co、github.com 都失败；模型主机能连上（401 也算）；设 SO_MARK 后仍然失败；能解析并连上 `postgresql` 和 `trial-write`；verifier 环境能出 reward（探针不交答案，得 0 也行，只要有 reward.txt）。
- [ ] `make check` 通过。

## Evidence required

单元测试的输出；服务器探针的命令和真实输出；一条给主会话在 189 里跑真实 trial 的完整命令。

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
