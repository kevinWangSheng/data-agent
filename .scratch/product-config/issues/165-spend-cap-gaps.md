# 165 — 花费上限的两个缺口与模型设置的遗留（145 之后）

Status: ready-for-agent
Blocked by: 145
Spec: ../spec.md
Claimed by: —
Branch: —

## Goal

任何运行都至少有一道花费上限；`small`/`verifier` 显式写的端点和 `main` 不同时照约定拒绝；评测入口的模型设置和覆盖警告行为写清楚。来源：145 合并 146 后 `da-review` 的 2 条 P2（145 已用完 2 轮退回，AGENTS.md 第 7 步）和 145 交回的两条已知限制。

## Authority

- May edit：`src/data_agent/agent.py`（`backstop_usd`、`Spend`、`build_options` 里模型角色的校验）、`src/data_agent/config.py`（只为区分"用户写了"和"代码默认"）、`evals/dab.py`（只改模型设置的来源）、`docs/setup.md`（"模型""花费"两节）、`tests/`（除 `tests/acceptance/`）。
- Must not edit：`tests/acceptance/`、`tests/fixtures/product_config/`、`skills/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none（真实运行由主会话做）。
- Spend cap：工单 agent $0。

## Context

1. **两道上限同时没了**（主会话已核实）：模型有一项单价为 0 时 `backstop_usd` 返回 None，不给 SDK 备用上限（`agent.py:603`，`decisions.md`"145 实测后定"第 2 条）；验证器转录读不到时 `Spend.hooks` 设 `transcript_failed`、关掉价格表上限，报错文字假定"SDK 的上限还在"（`agent.py:783-788`）。两件同时发生时运行没有上限。改法由本工单定，约束：保住"145 实测后定"第 2 条的本意（价格为 0 时 SDK 兜底价会提前停），且任何时候至少一道上限有效（例如转录读不到且没有 SDK 上限时，按已知的主会话花费加保守估计继续限，或停下运行并说明）。
2. **显式写成默认端点不被拒**：`main` 用自定义端点时，`small` 或 `verifier` 的表显式写 DeepSeek 默认端点，因为等于代码默认值被当成"没写"，不退出 2，请求悄悄发到 `main` 的端点（`agent.py:1518-1519`）。违背"145 实测后定"第 3 条。145 交回时记成已知限制（读回的配置分不出"写了默认值"和"代码默认"）；本工单让加载器保留"用户写了"这一事实（143 的 `EffectiveConfig` 已有每个值的来源），按来源判断。
3. **评测 trial 的覆盖警告**：146 的评测配置写死 `[roles].main = "deepseek-flash"`；env 里 `DATA_AGENT_MODEL` 是别的模型时，走 CLI 的评测 trial 多一条覆盖 `warning`。主模型和价格都对。本工单定：评测配置不写 `[roles].main`（模型由 job 的 `model_name` 定，146 已说明它经 `DATA_AGENT_MODEL` 进运行），或保留并写明这条警告是预期的；不改 141 的快照守门（守门不比 `warning` 事件则可改配置，比则保留并写明）。
4. **DAB 不读 `dab.toml` 的模型**：`evals/dab.py:433` 用 `ModelSettings.from_env(env)`；今天值相同，以后改 `dab.toml` 的模型 DAB 不跟着变。改成从生效配置读（同 CLI），快照守门照旧通过。

## Acceptance

- [ ] 单价为 0、验证器转录读不到时仍有一道上限生效（单元测试：两件同时发生，花费超过预算时运行停下）。
- [ ] `main` 用自定义端点、`small`/`verifier` 显式写默认端点时退出 2 并点名键；省略时照旧不报错（单元测试各一条，修复前前一条会失败）。
- [ ] 第 3、4 条按 Context 处理，写明选择；141 的快照与隔离守门照旧通过。
- [ ] `make check` 通过。

## Evidence required

- 每条的单元测试和修复前失败的输出；`make check` 结果；第 3 条的选择与理由。

## Stop conditions

- 要改验收测试或快照才能过：停下交回。

## Failure handling

照 AGENTS.md 工作流程。

## Ledger

- Attempts:
- Review rounds:
- Model spend:
- Outcome:
- Human review minutes:

## Comments

- 2026-11-28（主会话建票）：145 合并 146 后 `da-review` 的 2 条 P2 与 145 交回的两条已知限制。
