# 189 — 跑前关卡：Base-Lite 隔离试跑，然后请人批全量

Status: in-progress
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

- Attempts: 0
- Review rounds: 0
- Model spend: $0 (data-agent model calls only, read from run event files; Claude Code / Codex subscription usage is not recorded)
- Outcome: —
- Human review minutes: —

## Comments
