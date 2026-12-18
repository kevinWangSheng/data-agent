# 189 — 跑前关卡：Base-Lite 隔离试跑，然后请人批全量

Status: in-review
Blocked by: 185, 187
Spec: ../spec.md
Claimed by: orchestrator subagent (opus)
Branch: — (main checkout, no code changes)

## Goal

全量重跑之前，证明整条流程在隔离下是通的：重新生成任务后，Base-Lite 小样本在隔离下能跑完；审计结果为 0；导出时 `cost` 和轨迹一致。全部通过后，主会话请人批 Base-Full 600 × 3 的全量重跑。

## Authority

- 由主会话派一个子 agent（在主 checkout，不用 -w worktree）执行：真实运行需要模型环境变量，ticket agent 拿不到。不改代码。
- Server access：`da-remote benchmarks`、`da-remote start`、`da-remote pull`、`da-remote exec`。
- Spend cap：Base-Lite 不超过 30 道题 × 1 个 trial（小规模运行，已预授权）。全量需要人单独批准。

## Context

1. 在当前 main（已合入 185、187）上用 `da-remote benchmarks` 重新生成 LSB 任务，Lite 和 Full 都要。
2. 试跑：从固定的 worktree 跑 Base-Lite 的若干道查询题和管理题，配置和全量一样（`no-verifiers` 加 sources、docs-in-prompt、trial-write、skill 四层），由 ablate 自动带 `--allow-agent-host`。
3. 关卡（全部通过才继续）：
   - a. 每个 trial 都正常结束（infra 错误为 0），verifier 能出分；
   - b. 对这次运行跑 187 的审计 CLI，tool call 命中数和 observation 命中数都是 0；
   - c. 对这次的 job 跑一次 `lsb-submission` 导出到临时目录，成功，并且 `cost` 和轨迹的 `total_cost_usd` 一致；
   - d. 在一个 trial 的 sidecar 日志里，只有到模型主机的连接。
4. 通过后请人批全量重跑，说明规模、预估费用、commit、隔离方式。全量跑完：导出、审计、取回；README 和 report 改成新成绩（decisions 第 4 项）；主会话起草重新提交的邮件（写明 decisions 第 2 项的出网说明和第 5 项的成本口径），由人发送。

## Acceptance

- [ ] 关卡 a–d 的命令和真实输出都贴进 Comments。
- [ ] 请人批全量（这一步要等人回复）。

## Stop conditions

任何一道关卡不过：停下，带着证据回到对齐，不要自己调白名单或配置。

## Failure handling

Status `ready-for-human`，写明哪道关卡没过，附证据。

## Ledger

- Attempts: 1
- Review rounds: 0
- Model spend: listed $0.5346 / billed $0.2673, from run event files (`evals spend`).
  - `lsb-189-trial`: listed $0.5240 / billed $0.2620 over 29 event files (28 trials plus the smoke trial, all off-peak).
  - `lsb-189-sidecar`: listed $0.0106 / billed $0.0053 over 1 event file.
  - 30 trials in total, which is the 30×1 cap.
- Outcome: Base-Lite isolated trial on `41b78b2`: 28 dev tasks (18 query, 10 management), plus the smoke trial and one extra trial to capture the sidecar log.
  - 0 exceptions, and every trial has a reward.
  - Audit: 0 not read whole, 0 tool-call hits, 0 observation hits.
  - Listed cost equals the trajectory `total_cost_usd` in all 28 trials (max abs diff 0.0).
  - The sidecar allowed only the model host during the agent phase, and the only outbound connection was to the model host.
  - Listed cost per trial: $0.0183 on average (query $0.0209, management $0.0137).
- Human review minutes: —

## Comments

- **Step 1, server checkout and task regeneration:**
  - `da-remote setup 41b78b2` → "setup: /root/data-agent at 41b78b2 lsb-resubmit: 187 done (PR #192); 188/189 claimed". The server was at `059211f` before this.
  - `da-remote benchmarks`, exit 0:
    - Lite: "tasks: 270 … 270 with a gold answer; query 180, management 90".
    - Full: "tasks: 600 … 600 with a gold answer; query 411, management 189".
    - My first attempt was cut off by the local 10-minute script limit; the second run completed as quoted.
  - Checks with `da-remote exec` (grep counts):
    - livesqlbench: tasks=270 no-network=270 cap_drop_NET_RAW=270 alias_files=270.
    - livesqlbench-full: tasks=600 no-network=600 cap_drop_NET_RAW=600 alias_files=600.
    - `lsb-alien_1` and `lsb-alien_M_1`, printed in full: `[environment] network_mode = "no-network"`; `main` has `cap_drop: [NET_RAW]`; the sidecar has `aliases: [postgresql, trial-write]`.
- **Step 2, trial run:**
  - Command:
    ```
    da-remote start lsb-189-trial -- ablate --benchmark livesqlbench \
      --tasks-dir ../da-benchmarks/livesqlbench/tasks --manifest evals/lsb-leaderboard.json --split dev \
      --task lsb-alien_1 --task lsb-archeology_2 --task lsb-credit_1 --task lsb-cross_db_1 \
      --task lsb-crypto_2 --task lsb-cybermarket_3 --task lsb-disaster_4 --task lsb-fake_2 \
      --task lsb-gaming_1 --task lsb-insider_1 --task lsb-mental_6 --task lsb-museum_6 \
      --task lsb-news_3 --task lsb-polar_10 --task lsb-robot_3 --task lsb-solar_10 \
      --task lsb-vaccine_1 --task lsb-virtual_1 \
      --task lsb-alien_M_1 --task lsb-archeology_M_1 --task lsb-cross_db_M_1 --task lsb-polar_M_1 \
      --task lsb-gaming_M_1 --task lsb-credit_M_1 --task lsb-cybermarket_M_1 --task lsb-museum_M_1 \
      --task lsb-solar_M_1 --task lsb-mental_M_1 \
      --config no-verifiers --reference no-verifiers \
      --layer evals/profiles/layers/lsb/sources.toml --layer evals/profiles/layers/lsb/trial-write.toml \
      --layer evals/profiles/layers/lsb/skill.toml --layer evals/profiles/layers/lsb/docs-in-prompt.toml \
      --trials 1 --out runs/lsb-189-trial --budget 2
    ```
  - Output:
    - "smoke: no-verifiers ok (reward 1, $0.0113)"
    - "da-remote: evals exited 0 at 2026-12-18T13:55:17Z"
    - "Readiness: clean"
    - Accuracy 67.9% over 28 trials: query 66.7% (18), management 70.0% (10).
    - 246 tool calls, including `trial_write` 10 and `sandbox_exec` 14; 0 timeouts.
  - The job's `config.json` has `extra_allowed_hosts [['api.deepseek.com']]`. Ablate added `--allow-agent-host` itself; the command above does not pass it.
- **Gate a, pass:**
  - Script over the job's `result.json` files: "trials 28 exceptions 0 with reward 28 reward sum 19.0".
  - All 28 trials have `verifier/reward.txt` and `diagnostics.json`.
  - The `trial.log` of `lsb-alien_M_1` has "docker compose cp failed; retrying …" lines. These are Harbor's fallbacks for copying files in and out of the containers; the trial still got `pred.json` and a reward.
- **Gate b, pass:** `uv run --no-sync python -m evals audit-trajectories runs/lsb-189-trial/jobs/no-verifiers`
  - "28 trial(s), 0 not read whole"
  - "tool-call hits in 0 trial(s), observation hits in 0 trial(s)"
  - "trials by rule: none", exit 0
  - The same audit on `runs/lsb-189-sidecar`: 1 trial, 0/0/0, exit 0.
- **Gate c, the literal command fails by design; both substitutes pass:**
  - Literal: `lsb-submission --job runs/lsb-189-trial/jobs/no-verifiers --out /tmp/g189-export`, with the password env file sourced → "28 task(s) have fewer and 0 more than 3 valid trials … rerun them first", exit 1. `attempts()` requires exactly 3 valid trials per task.
  - Substitute 1, the 28 real trials: a server script using the module's own `cost`, `trajectory` and `trajectory_cost` → "trials 28 no total_cost_usd 0 mismatches(>1e-6) 0 max abs diff 0.0".
  - Substitute 2, synthetic: each trial directory copied 3 times into `/tmp` (84 directories), then the same command with the credential sourced, exit 0:
    - "28 task(s) x 3 attempt(s)"
    - "trajectory audit: 0 of 84 trial(s) hit"
    - "scrub: changed 0 file(s) of 3"
    - 3 files of 28 lines each (gzip 272657 bytes each)
    - "pred.json: missing 0, repaired 0, unparsable 0"
    - The cost check inside the export passed.
  - The synthetic copy and its export have been deleted.
- **Gate d, pass (captured live):**
  - Sidecar logs are not kept in the trial directory, and the main run's containers were already gone.
  - So I ran one more trial (30 of 30) while a watcher on the server recorded `docker exec <sidecar> network-policy show` every ~3 s and `docker logs -f` of each sidecar.
  - Command: `da-remote start lsb-189-sidecar -- ablate … --task lsb-alien_M_2 … (same four layers) --trials 1 --skip-smoke --out runs/lsb-189-sidecar --budget 1` → exit 0, reward 1.0, `trial_write` used once.
  - Agent-side sidecar, policy over time:
    - 13:59:40: "allow-all". The sidecar was still starting; its log says "ready: initial egress policy is no-network" at 13:59:42, and `main` only starts after that health check.
    - 13:59:44: controlled egress, empty allowlist (everything denied).
    - 14:00:35 (agent phase): controlled egress, allowlist contains only `api.deepseek.com`.
    - 14:01:03: controlled egress, empty allowlist again.
  - Its log has exactly one proxied connection: "<-> api.deepseek.com:443" (in 343210 B, out 39076 B).
  - Verifier sidecar: "initial egress policy is no-network"; every sample is "deny all", and its log has no connections.
- **Spend:**
  - `evals spend --budget 2 runs/lsb-189-trial` → "billed $0.2620 (cost_usd $0.5240) over 29 event file(s) (29 off-peak)".
  - `evals spend --budget 1 runs/lsb-189-sidecar` → "billed $0.0053 (cost_usd $0.0106) over 1 event file(s)".
- **Inputs for the Base-Full 600×3 estimate:**
  - Listed cost per trial: query $0.0209, management $0.0137.
  - Applied to Full's mix (411 query, 189 management) × 3, that is about $33.5 listed.
  - Billed was 50% of listed here only because every trial ran off-peak. A long run that crosses into peak hours would bill closer to listed.
  - These averages come from Lite tasks; Full uses different databases, so its cost per trial may differ.
- **Note:** the server sometimes refused SSH ("Connection closed … port 22"), probably because other sessions were connecting at the same time. Retries worked.
- 主会话（2026-12-18）：关卡 c 按实质判定为通过。按字面跑的命令失败，是因为 lsb-submission 要求每题 3 个 trial，1 个 trial 的试跑本来就过不了；关卡要验证的是“导出成功并且 cost 和轨迹一致”，这一点用模块自己的函数在 28 个真实 trial 上核过（差 0），三倍复制后的导出也成功了，导出前的检查都跑了。a–d 全部通过，等人批 Base-Full 600×3 全量。
