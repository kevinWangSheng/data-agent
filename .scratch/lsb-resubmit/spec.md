# LSB 重新提交：评测网络隔离、导出审计、重跑

日期：2026-12-18。决定见 `decisions.md`（唯一依据），本 spec 只做摘要、排工单。代码事实对照 2026-12-18 的 main（d142fb8）；没对照的标 `未确认`。

## 目标
- LSB 和 data-eng-bench 的 Harbor 评测中，agent 阶段除了模型 API 主机名之外，任何外部网络都访问不到；Postgres、trial-write 和 verifier 正常工作。
- 提交导出有两道关：`cost` 按标价计且等于轨迹的 `total_cost_usd`；轨迹里有外部请求就拒绝导出。
- 扫描已提交的成绩；在 Base-Lite 上试跑通过后，请人批 Base-Full 600 × 3 的全量重跑。

## 实测（2026-12-18，服务器，Base-Lite `lsb-alien_1`、`lsb-alien_M_1`，花费 $0.02）
产物在服务器 `runs/egress-spike/`；探针 agent 的本地副本在 `/private/tmp/claude-501/s/388477966350/scratchpad/spike/probe_agent.py`（临时文件）。
1. **出网拦截**：`[environment] network_mode = "no-network"` 加 `harbor run --allow-agent-host <模型主机>` 后：
   - huggingface.co、github.com、api.github.com、raw.githubusercontent.com、grep.app 都被拦（TLS EOF）；模型主机返回 401（能连上）；
   - 裸 IP 的 TCP 能在本地建立连接但收不到数据；UDP 被拒；
   - sidecar 的 `network-policy show`：`controlled egress`，名单只有模型主机。
2. **漏洞，必须修**：main 有 CAP_NET_RAW 时，`setsockopt(SO_MARK, 114514)` 可以绕过代理（huggingface 返回 200）。main 加 `cap_drop: [NET_RAW]` 后报 PermissionError。LSB 和 DEB 都复测过。
3. **服务名**：sidecar 把 main、postgresql、trial-write 并进同一个网络命名空间后，`postgresql` 和 `trial-write` 解析失败；独立的 verifier 环境同样失败（test.sh 等 10 分钟后报 RewardFileNotFoundError）。在任务 compose 里给 sidecar 服务加别名就能修好：
   ```yaml
     harbor-docker-egress-control-sidecar:
       networks:
         default:
           aliases: [postgresql, trial-write]
   ```
   URL、`TRIAL_URL`、`layers/lsb/trial-write.toml` 都不用改。
4. **真实 trial**（`no-verifiers` 加 sources、docs-in-prompt、trial-write、skill 四层）：查询题 reward 1.0；管理题（加了 `cap_drop`）reward 1.0，用到了 trial_write；verifier 正常出分。sidecar 日志里只有到模型主机的连接，没有被拦的请求。
5. **配置位置**：
   - `[environment] network_mode = "no-network"` 可行：安装阶段同样离线（装的是上传的 wheel），verifier 环境继承它并能出分；
   - 只设 `[agent]` 不可行：setup 阶段仍能访问公网；
   - 基线是 public 时，Harbor 会忽略 `--allow-agent-host`，只打一条 UserWarning（`harbor/trial/network_policy.py` `merge_extra_allowlists`）。
6. **DEB**：上游任务的基线是 public，main 写了 `network_mode: ${NETWORK_MODE:-bridge}`，所以 `--allow-agent-host` 不生效（huggingface 仍返回 200）。用运行层的 compose overlay（`--extra-docker-compose` 或 job 配置的 `environment.extra_docker_compose`）可以隔离：
   - overlay 内容：自带的 sidecar 服务（用 Harbor sidecar 的构建上下文，`EGRESS_CONTROL_INITIAL_NETWORK_MODE=allowlist`，`EGRESS_CONTROL_INITIAL_ALLOWED_HOSTS=${DA_MODEL_HOST:?}`，`NET_ADMIN`/`NET_RAW`，同样的 healthcheck）；main 设 `network_mode: service:<sidecar>` 和 `cap_drop: [NET_RAW]`；
   - 结果：公网被拦，SO_MARK 绕过被拦，dev 题 `dbt-daily-order-summary` 的 oracle 得 1.0；没设 `DA_MODEL_HOST` 时 compose 拒绝启动；上游任务文件不变；
   - 5 道 `allow_internet = true` 题的 `dbt deps` 访问不了 `hub.getdbt.com`（如 `dbt-customer-cltv-forecasting`，oracle 得 0）。按 decisions 第 7 项不扩大白名单；
   - 只验证了 `--path`；`board` 用的 registry `-d` 路径 `未确认`；维护者是否接受 overlay `未确认`（DEB CI 的静态检查只看超时倍数和资源覆盖，`leaderboard/src/leaderboard/ci/static_analysis.py:69-71`）。
7. **未确认**：`harbor job resume` 是否保留 `--allow-agent-host`（CLI 把它写进了 job config，`harbor/cli/jobs.py:1547`，但没实际跑过 resume）；内核不支持时 Harbor 是拒绝运行还是放开运行（读代码是拒绝，`harbor/environments/base.py:826`）。

## 工单

| 工单 | 内容 | 改哪里 | 审查 | 依赖 |
|---|---|---|---|---|
| 185 | LSB 任务隔离：生成的 task.toml 和 compose；ablate 传 `--allow-agent-host`；拿不到主机名就失败 | `evals/livesqlbench.py`、`evals/ablate.py`、测试 | 两道 + Codex PR | 无 |
| 186 | DEB 运行层 overlay；ablate 和 board 给 DEB 运行设 `DA_MODEL_HOST` | `evals/configs/`、`evals/ablate.py`、`evals/board.py`、测试 | 两道 + Codex PR | 185（同改 `ablate.py` 的主机名推导） |
| 187 | 导出：`cost` 用标价；轨迹审计模块和 CLI；导出时有命中就拒绝 | `evals/lsb_submission.py`、新建 `evals/audit.py`、`evals/__main__.py`、测试、`docs/setup.md` 一小节 | 两道 + Codex PR | 无 |
| 188 | 扫描已提交成绩（DEB、DAB、LSB Lite E0–E4），只出汇总 | 不改代码；服务器只读 | — | 187 |
| 189 | 跑前关卡：重新生成任务，在 Base-Lite 上隔离试跑并审计，导出检查，然后请人批全量 | 不改代码；主会话做真实运行 | — | 185、187 |

| 190 | 审计把模型服务端工具（搜索、抓取）算命中 | `evals/audit.py`、测试 | 两道 + Codex PR | 187 |

并行：185 和 187 先派（本地最多 2 个 agent）。186 等 185 合入。188、189 由主会话（或它派的子 agent）执行。
