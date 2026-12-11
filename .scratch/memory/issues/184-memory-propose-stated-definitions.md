# 184 — Memory：用户明确给出口径定义时必提议

Status: done
Blocked by: 183
Spec: ../spec.md（"写入"M4、M5）；decisions.md C17
Claimed by: claude (ticket agent)
Branch: worktree-184-memory-propose-stated-definitions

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

- Attempts: 1
- Review rounds: 1
- Model spend: $0.1236（主会话服务器运行）
- Outcome: accepted

## Comments

### 2026-12-10 ticket agent (branch worktree-184-memory-propose-stated-definitions; commits b9043dd, d9ab6d8, ad9bc95)
- Changes: `MEMORY_PROMPT` and `REMEMBER_DESCRIPTION` make a stated definition or convention a must-propose (no "remember" needed, even when the question uses it; one per definition; not when memory already holds it; the model's own reading of a term is not a stated definition). "The bar is high" now applies only to `table`/`pitfall`. Unit test in `tests/test_memory_writing.py`. New `tests/test_memory_proposal_rate.py`: 10 definitions with ≥ 8 proposed, 5 plain questions with 0 proposals, counting only turns that ended in success with an answer.
- `make check`: `0 errors, 0 warnings, 0 notes`; `4857 passed, 3 skipped, 118 deselected in 1005.29s`; web `Tests 538 passed`.
- Real run (step 3): not done. The ticket agent cannot load the model environment; the main session runs it on the server with:
  `uv run --no-sync pytest -m integration tests/test_memory_proposal_rate.py tests/acceptance/test_memory_e2e.py -v -s -rA`
  Each turn prints a `[184] <run_id> <ended> answered=… proposals=[…] :: <sentence>` line, plus totals `definitions proposed: N/10` and `plain questions proposing: N/5`.
- da-review (Codex): 1 finding [P2]: failed turns could pass both tests. Fixed in d9ab6d8.
- eng:code-review:
  - Fixed in ad9bc95: the prompt example matched a test sentence (now the generic "For us, X is …"); the risk of re-proposing a definition memory already holds; test rows read by position (now a `Turn` NamedTuple); unclear names.
  - Not fixed:
    - The rule is worded in two places. The ticket requires both: the system prompt and the tool description are read separately.
    - `turn()` repeats the e2e helpers. `answered()` aborts on a failed turn; here a failed definition turn must count as a miss.
    - The plain-question test requires each turn to answer. An unanswered turn proves nothing about proposals.
    - Exact-phrase assertions follow that test file's existing style.
  - Risk to watch: sentences 8 (H1) and 9 (core region) could be filed as `preference` and count as misses; 2 misses are allowed.
- For the main session: the failed Slack sentence named no data source, and `REMEMBER_DESCRIPTION` still says to propose nothing in that case. If production has more than one source, that rule may be the cause. Production source count unconfirmed.

### 2026-12-11 主会话：服务器真实运行（`ad9bc95`，子 agent）

`uv run --no-sync pytest -m integration tests/test_memory_proposal_rate.py tests/acceptance/test_memory_e2e.py -v -s -rA`（env 在服务器命令内 source）：`6 passed, 1 deselected in 477.98s`，exit 0。`[184] definitions proposed: 9/10`（唯一漏的是 H1 那句，run `20261211T052158Z-0dcbcd`）；`[184] plain questions proposing: 0/5`。花费 $0.1236。日志在服务器 `runs/v184-ad9bc95/pytest-main.log`。
- 主会话：工单 agent 担心"没说哪个连接就不提"才是 Slack 那次漏提的原因；181 的演示部署只有一个数据源 `demo`，所以这条不是原因，不改。

### 2026-12-11 主会话

PR #190 合入（CI 绿、Codex GitHub app 无意见）。
