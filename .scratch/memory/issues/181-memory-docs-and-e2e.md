# 181 — Memory：文档、部署示例、真实模型端到端验收、Slack 手动演示

Status: ready-for-agent
Blocked by: 178, 179, 180
Spec: ../spec.md（"验收"；Testing Decisions"真实模型端到端"；"读取"M18；"评测"M27）；ADR-0013
Claimed by: —
Branch: —

## Goal

- **文档**：
  - `README.md`：Memory 是什么、怎么打开；评测一律强制关。成绩表注明 DEB、DAB、LSB 的已有分数不重跑、原样保留，依据是"以后的评测都强制关闭"（M27）。
  - `docs/setup.md`：`[memory].enabled`、生效条件（网页或 Slack 对话 + Docker）、local 拒绝启动、权限、生效时机（M18）。
  - `docs/deploy.md`：部署时打开 Memory；设置库和快照的位置（M24）。
  - `deploy/config.example.toml`：打开 `[memory] enabled = true`（M23）。
- **真实模型端到端**：主会话在服务器上跑 174 的 `test_memory_e2e.py`，转绿后删掉 `TICKET_181` 标记。
- **`--resume` 实测**：是否重读记忆，实测结果写进文档，不作承诺（M18）。
- **Slack 手动演示步骤**：写进最终回复，由主会话部署后照做（M28）。

## Authority

- May edit：
  - `README.md`、`docs/setup.md`、`docs/deploy.md`、`deploy/config.example.toml`；
  - `tests/acceptance/test_memory_e2e.py`：唯一例外，只删 `TICKET_181` 标记，以及因此没用了的 import 或定义。
- Must not edit：`src/`、`evals/`、`web/`、`skills/`、`tests/acceptance/` 里除本工单标记以外的一切（174 的 `test_memory_*.py`、`memory_support.py` 和所有已有验收文件）；`tests/fixtures/`、`Makefile`、`pyproject.toml`（不加依赖，要加就停下）、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。文档里不写密钥和服务器 IP。
- Server access: `da-remote check`、`da-remote exec`、`da-remote start`。由主会话执行，因为工单 agent 不能 source 模型的 env 文件。
- Spend cap: $3 of model calls（e2e、`--resume` 实测、Slack 演示；按小规模运行处理）

## Context

- **决定**：decisions.md M18、M23、M24、M27、M28；spec"验收"。
- **e2e 的写法**：`test_memory_e2e.py` 由 174 写（`integration` 标记，`make test-integration` 跑，`pyproject.toml:108-110`、`Makefile:30-31`）。
- **README 的结构**：成绩在 `README.md:15` 的 `## Results` 表，限制在 `## Limitations`（`:533`）。
- **部署示例现状**：`deploy/config.example.toml` 没有 `[memory]`；设置库和运行目录在同一个绑定卷上（`deploy/docker-compose.yml:63`）。
- **生效时机**（M18）：只保证对之后新建的对话生效；关闭开关也清不掉已注入对话历史的内容。
- **Slack 演示**（M28）：在 Slack 里声明一条口径 → 运行结束 → 网页设置页批准 → Slack 开新线程问，用上它。

## Acceptance

- [ ] `test_memory_e2e.py` 在服务器上去掉标记后通过（主会话跑）；`git diff main -- tests/acceptance` 只有删标记的行
- [ ] README、`docs/setup.md`、`docs/deploy.md`、部署示例写了 Goal 列的内容；README 注明已有分数不重跑
- [ ] `--resume` 的实测结果写进 `docs/setup.md`
- [ ] `make check` 通过

## Evidence required

贴到 Comments：
- `make check` 输出。
- 主会话：服务器上（`da-remote`）`make test-integration` 里 `test_memory_e2e.py` 的输出，以及花费（从事件文件读）。
- 主会话：`--resume` 实测的命令和结果；Slack 演示的截图或消息原文。

## Stop conditions

- e2e 失败、原因在 175–179 的实现里：退回对应工单，不在本工单修代码。
- 花费到 $3。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 0
- Review rounds: 0
- Model spend: $0 (data-agent model calls only, read from run event files; Claude Code / Codex subscription usage is not recorded)
- Outcome: — (accepted | returned)
- Human review minutes: — (filled by the human at merge, optional)

## Comments

### 2026-12-08 主会话：给本工单的实测结果（服务器，main `d95a94f`，子 agent）

- **e2e**（`uv run --no-sync pytest -m integration tests/acceptance/test_memory_e2e.py --runxfail -v`，env 在服务器命令内 source）：`1 failed, 3 passed in 180.92s`。通过：口径提议 → 批准 → 新对话用上（"20 big orders … using the saved definition"）；普通问数不提议；单次运行读不到预置记忆。失败：取消的运行那条，原因在 174 的断言（见 174 退回第 2 轮），不是 175–179 的实现。花费 $0.025。
- **`--resume` 实测**（M18）：对话 A 第 1 轮快照为空；随后批准一条新口径（"jade order = amount ≥ 77"）；第 2 轮进程参数带 `--resume 3851fa73-…`（同一会话），运行目录有新快照 `memory-2c07fe12/MEMORY.md` 含该条，回答"11 … I used the stored definition"，与 DuckDB 直算一致。结论：这次实测中续接的轮次也拿到每轮新生成的快照并用上新批准的记忆；只是一次观察，不作承诺。花费约 $0.013。
- 附带：网页服务端起的轮次默认带 `--network`（`sandbox.network` 默认开），不是评测入口。
