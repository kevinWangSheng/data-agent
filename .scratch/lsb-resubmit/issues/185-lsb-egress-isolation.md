# 185 — LSB 任务网络隔离：只放行模型 API

Status: done
Blocked by: —
Spec: ../spec.md
Claimed by: claude-opus-5-5 (worktree 185-lsb-egress-isolation)
Branch: worktree-185-lsb-egress-isolation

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

- Attempts: 1
- Review rounds: 1
- Model spend: $0
- Outcome: implemented; server probe passed; resume checked on the server
- Human review minutes: —

## Comments

- Commits: 224f9e4 (implementation), 4fcaa18 (review fixes).
- make check (after 4fcaa18): basedpyright 0 errors; pytest 4871 passed, 3 skipped; web 538 passed.
  tests/test_lsb_egress.py: 14 passed.
- Server probe ($0, probe agent with no model; files in server runs/egress-185/):
  - Generator: lsb-alien_1 written by a copy of evals/livesqlbench.py at 224f9e4 (that file is
    unchanged in 4fcaa18), gold_answer=false, into a temporary directory.
  - Against the official task, only environment/docker-compose.yaml and task.toml differ
    (tests/task_payload.json differs only because the probe task has no answers).
  - Command: da-remote exec -- bash -c 'set -a && . ~/.config/data-agent/livesqlbench.env && set +a && cd runs/egress-185 && MODEL_HOST=api.deepseek.com PYTHONPATH=.:../.. uv run --no-sync harbor run --config probe.yaml --path tasks -i lsb-alien_1 -o jobs --job-name probe -y --allow-agent-host api.deepseek.com'
    exit 0, 1m46s, reward 0.0 (1 trial), no exception.
  - setup phase: huggingface.co, github.com, api.github.com, raw.githubusercontent.com all BLOCKED
    (SSL UNEXPECTED_EOF).
  - agent phase: the same four BLOCKED; "model host HTTPERROR(reached) 401".
  - SO_MARK -> huggingface.co / github.com: PermissionError [Errno 1]. CapEff 00000000a80405fb
    (NET_RAW bit absent).
  - postgresql and trial-write both resolve, TCP OK; "pg reader OK, tables: 11";
    "trial-write POST /trial -> ok".
  - sidecar `network-policy show`: "mode: controlled egress", allowlist holds only the model host.
  - verifier: reward.txt = 0, diagnostics outcome "no_gold_answer", pred_json "ok".
  - job config.json: agents extra_allowed_hosts [["<model host>"]].
- Resume (spec 实测 7, now checked): on the same job I removed result.json and ran `harbor job resume -p jobs/probe`
  (same env): exit 0; the new trial again has public hosts BLOCKED, model host 401, SO_MARK
  PermissionError, both services resolve, sidecar allowlist = model host only, reward.txt = 0.
  Cause in the code: resume reloads config.json (harbor/cli/jobs.py `resume`,
  `JobConfig.model_validate_json`), and AgentConfig.extra_allowed_hosts is always serialized
  (harbor/models/trial/config.py:125). So the resume command needs no flag; a unit test checks
  the JobConfig round trip.
- Reviews: da-review main: "No actionable regressions". eng:code-review main (Standards + Spec
  subagents): no blocking findings. Both reviewed 224f9e4 only.
  Fixed in 4fcaa18: job_model parses the YAML with yaml.safe_load instead of a regex; tests reuse
  test_eval_ablate's autouse fixtures instead of a copy; tests use model names taken from the
  profile, not hardcoded DeepSeek names; return annotations; BASE_URL_ENV imported.
  Not fixed, with reasons:
  - model_host repeats ProfileModels.load's fold: that module imports Harbor at top level and
    ablate keeps Harbor imports lazy; both call the same load_effective_config.
  - model_host is called twice (an early exit-2 preflight, then in harbor_run_args): it keeps
    harbor_run_args self-contained for the smoke run and the job; the cost is one TOML read.
  - `--ae` takes precedence over the host environment in Harbor's _get_env: ablate never passes
    --ae, so this cannot happen today.
  - A layer file setting [models]: no layer file does today; the ticket asks for the base profile.
  - The `profiles=` keyword argument exists only for tests: it keeps them off the real profile.
- Known follow-ups (out of Authority):
  - The manual `harbor run` example in the header of evals/configs/livesqlbench.data-agent.yaml
    now needs `--allow-agent-host <host>`, or the agent cannot reach the model.
  - Tasks generated, and jobs created, before this change have no isolation: regenerate the tasks
    (da-remote benchmarks) and use a new --out.
  - lsb-single-shot calls the model from the host (its config header), so the change does not
    affect it.
  - The management task (lsb-alien_M_1) has not been probed with this generator; 189's trial is
    its first check.
- 主会话（2026-12-18）：push，PR #191；CI 绿；Codex GitHub app（手动 `@codex review`）在 4fcaa18 上无意见（has_any_findings=false）。squash 合并为 8a8b3cb，PR 状态 MERGED。
- 已知后续：`evals/configs/livesqlbench.data-agent.yaml` 头部的手动 harbor run 示例缺 `--allow-agent-host`，并入 186 验收。
