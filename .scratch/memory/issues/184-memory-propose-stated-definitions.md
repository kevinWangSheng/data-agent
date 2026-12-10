# 184 — Memory：用户明确给出口径定义时必提议

Status: ready-for-agent
Blocked by: 183
Spec: ../spec.md（"写入"M4、M5）；decisions.md C17
Claimed by: —
Branch: —

## Goal

用户在本轮明确给出口径定义（"For us, a big order is …""X means …"）时，模型调用 `remember` 提一条 `definition`，不需要用户说 remember；普通问数仍不提。改提示词那一节（`MEMORY_PROMPT`，`src/data_agent/agent.py`）和工具说明（`REMEMBER_DESCRIPTION`，`src/data_agent/mcp_server.py`）：把"用户明确给出的定义 / 共享约定"写成必提情形，"门槛高"只约束事实类和推测。

## Authority

- May edit：`src/data_agent/agent.py`（只改 `MEMORY_PROMPT`）、`src/data_agent/mcp_server.py`（只改 `REMEMBER_DESCRIPTION`）、`tests/`（除 `tests/acceptance/`）：单元测试，以及一个新的 `integration` 标记测试文件（如 `tests/test_memory_proposal_rate.py`）。
- Must not edit：`tests/acceptance/`、`tests/fixtures/`、`evals/`、`web/`、`skills/`（规则不放 Skill，M4）、`Makefile`、`pyproject.toml`、`.github/`、`.claude/`、其他工单文件。
- Server access: 主会话执行 `da-remote`（工单 agent 不能 source 模型 env）
- Spend cap: $1（主会话在服务器上跑）

## Context

- 观察（181 Comments，2026-12-10）：deepseek-flash 上同一句"定义 + 提问"，网页那次调了 `remember`，Slack 那次（`20261210T061644Z-08a011`）没调；明说 "Please remember" 时会调。
- 现提示词写 "The bar is high: most runs propose nothing"，没把明确定义单列为必提情形。
- 真实模型测试照 174 的 `tests/acceptance/test_memory_e2e.py`（`server` 夹具、`integration` 标记）的做法写，可复用其辅助函数但不改它。
- 183 会改同一段提示词，基于 183 合并后的 main 开工。

## Acceptance

- [ ] 新 `integration` 测试：10 句不同措辞的明确定义（都不含 remember / save / store 等字样，覆盖 "For us …""X means …""we define …"等），至少 8 次产生 `memory_proposal`（kind `definition`）；5 个普通问数 0 次提议（C17 的通过线）。
- [ ] 主会话在服务器上跑这个测试和 `test_memory_e2e.py`，两者通过。
- [ ] `make check` 通过。

## Evidence required

`make check` 摘要；主会话的服务器测试输出（提议次数）与花费。

## Stop conditions

- 需要改 Authority 以外的文件，或 174 的验收断言、夹具、输入。
- 已有验收测试因本改动变红且不是 Authority 允许的那一处。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 0
- Review rounds: 0
- Model spend: $0
- Outcome: —

## Comments
