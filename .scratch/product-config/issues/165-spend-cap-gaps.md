# 165 — 花费上限的两个缺口与模型设置的遗留（145 之后）

Status: done
Blocked by: 145
Spec: ../spec.md
Claimed by: claude (opus 5.5, ticket agent)
Branch: worktree-165-spend-cap-gaps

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

- Attempts: 2
- Review rounds: 2 (round 1: da-review 3 fixed, eng:code-review 3 fixed / 1 not fixed; round 2: da-review 1 fixed, eng:code-review 0 fixed / 6 not fixed with reasons)
- Model spend: $0 (no model calls)
- Outcome: in-review (return round 1 fixed)
- Human review minutes: —

## Comments

- 2026-11-28（主会话建票）：145 合并 146 后 `da-review` 的 2 条 P2 与 145 交回的两条已知限制。
- 2026-11-28（工单 agent；分支 `worktree-165-spend-cap-gaps`，`54adc90`…`96fddce`）：
  **超出 Authority 与各条做法**
  - `src/data_agent/web/launcher.py` (one line, commit `aa79164`) is not in the ticket's Authority list. The endpoint check now judges only by whether the user wrote the value. But the config file each web run gets used to write every key, code defaults included, so they looked user-written. Without this change, any web/IM run with `main` on a custom endpoint and `small = "deepseek-flash"` (no table) would have exited 2. The run file now holds only keys the user wrote, via a new `EffectiveConfig.written()`; the run's effective config is unchanged. It is in its own commit, so it can be dropped as a unit (item 2 goes with it).
  - I checked the settings acceptance tests 157 merged into main (still xfail) that read these run files. They only assert values the server config or a per-turn override set, so they are unaffected. One condition for 158: its per-turn overrides must enter with a non-default source (for example through command-line overrides) or they won't be written into the file.
  - Ticket 153's branch doesn't touch the code that writes this file.
  - `evals/dab.py` goes beyond "only the model source": the spend cap, masking and rerun check now also use the configured models. This came from Codex findings (below).

  **What each item does**
  1. **Spend cap:** when a model has a free rate (so no SDK backup cap) and a verifier transcript can't be read, the price-table cap now stays on, counting the spend it can read. With an SDK backup cap, behaviour is unchanged. The error message is true in both cases.
     - Known limit: the unreadable verifier's own spend is not counted, so a run of cheap main calls and costly verifiers whose transcripts keep failing can pass the budget. The spec reviewer called this partial; it is written in `setup.md`. You can overrule it with "stop the run after a failed transcript". Unpriced models still have no cap at all, by decision Q8.
  2. **Written default endpoint:** judged only by where the value came from, so a `small`/`verifier` table that writes out the DeepSeek default endpoint now exits 2 and names the key. Leaving the table out still works.
  3. **Eval override warning:** I kept `[roles].main` in the eval configs and documented the warning as expected in `setup.md`. Reasons: `evals/profiles/` is outside Authority; keeping it leaves the snapshots and 146's request hash unchanged; and the warning is true, since it says the job's model replaced the config's. The 141 snapshot guard doesn't compare `warning` events either way.
  4. **DAB model source:** DAB now reads its models from the effective config, as `data-agent run` does. The snapshot and isolation guards pass. Unlike `data-agent run`, DAB prints no override warning when `DATA_AGENT_MODEL` replaces `[roles].main`.
- **Baseline:** `make check` exit 0 (3823 passed, 3 skipped, 42 xfailed; web 465 passed).
- **Red before each fix:**
  - Item 1: `AssertionError: assert 'price-table cap stays on' in '... the price-table cap is off for the rest of the run, which ends through the SDK (its cap still on) ...'`. It failed on the message first; with the cap off, the stop assertions after it would fail too.
  - Item 2: `test_a_written_default_endpoint_of_a_small_or_verifier_model_is_refused[small]` and `[verifier]` both gave `Failed: DID NOT RAISE ConfigError`. The two "omitted" tests passed before and after.
  - Item 4: `assert 'deepseek-flash' == 'acme-large'`.
  - Codex fixes: `assert None == 3.125` (the SDK cap DAB passes for a configured priced model).
- **Real run, $0** (temp `HOME`, placeholder key, missing workspace so no model call):
  - Command: `data-agent run --type query --task x --config <f> --workspace <missing>`.
  - Key written (`main = acme-large` on its own endpoint, `[models.deepseek-flash].base_url` = DeepSeek default, `small = deepseek-flash`): exit 2, `error: [roles].small = 'deepseek-flash': [models.deepseek-flash].base_url is not the main model's (acme-large); ...`.
  - Table omitted: gets past the model check, then `error: workspace directory not found`.
  - Real runs for items 1 and 4 fall to the main session.
- **Review: `da-review main`** — all 3 findings fixed in `d88723e`:
  - P1: DAB's cap was built from the model name, so a configured model's price was ignored.
  - P1: the configured model's key was missing from DAB's masking.
  - P2: the rerun check expected the code default's model.
  - Side effect: resolving the models in `run_query` now skips the key check so the order of errors stays the same. `tests/test_dab.py`'s rerun "model" case now builds its config with the environment, as `evals dab` does; its assertions are unchanged.
- **Review: `eng:code-review main`, Standards:** no hard violations.
  - Fixed in `96fddce`: the backstop decision is computed once (`cap_on`); `mains` moved out of the loop; `secrets_of` must be given the models.
  - Not fixed: models are resolved twice in DAB (once in `run_query` without the key check, once per run). This is deliberate, so the key error still comes after the budget check.
- **Review: `eng:code-review main`, Spec:** the item 1 limit and the launcher Authority exception are both above. Its note that `config show` now exits 2 is wrong: `config show` doesn't run this check, as the real run showed.
- **Final:** `make check` exit 0 (3829 passed, 3 skipped, 42 xfailed; basedpyright 0 errors; web 465 passed).
- **Merge order:** main has moved since this branch started (157 merged). As you said, 153 and 147 also change `agent.py`/`cli.py`; whichever merges later rebases.
- 2026-11-28（主会话）：`web/launcher.py` 一行（运行文件只写用户写的键）接受；DAB 不打覆盖警告记为已知限制。第 1 条和验收标准（花费超过预算时运行停下）不符，等 PR 上 Codex 意见一起退回。
- 2026-11-28（主会话）：PR #161 CI 绿；Codex GitHub app 1 条 P1（`web/launcher.py` 超出 Authority）：不是代码缺陷，主会话已接受这处例外（上一条 Comment），不修。**退回（第 1 轮）：在原分支 `worktree-165-spend-cap-gaps` 上接着修**：
  1. **第 1 条没达到验收标准**（"两件同时发生，花费超过预算时运行停下"）：现在转录读不到时价格表上限仍开，但不计那个验证器自己的花费，主调用便宜、验证器贵且转录一直读不到时会超出预算。改成：**没有 SDK 备用上限、又有验证器转录读不到时，停下运行**（`terminal_reason` 写明原因，事件和 stderr 说清"验证器 X 的花费读不到、这次运行没有别的上限"）；有 SDK 备用上限时行为不变。配修复前会失败的单元测试；`docs/setup.md` 的已知限制改成这一行为。
  - 先 merge origin/main（153 已合入）。
- 2026-11-28 (ticket agent, return round 1; branch `worktree-165-spend-cap-gaps`, `2a22d64`…`15fdad8`):
  - **merge:** merged `origin/main` (153 included) with no conflicts (`2a22d64`).
  - **Return item 1** (`22afeaa`): when there is no SDK backup cap and a verifier's transcript can't be read, the run stops at its next message.
    - `result` has `subtype: "error_during_execution"` and `terminal_reason: "verifier_spend_unread"`. Cost is priced from what the price table counted.
    - The `source: "spend"` error event and the stderr line (`error: …`, via `outcome.errors`) both say "the spend of verifier <id> cannot be read and this run has no other cap (no SDK cap: the model has a free rate)".
    - With an SDK backup cap, behaviour is unchanged (the price-table cap goes off and the run ends through the SDK).
    - `docs/setup.md` "花费": the old known limit is replaced by this behaviour.
    - In IM this shows as the generic "The run failed (verifier_spend_unread)." `im/progress.py` is outside Authority, so it gets no specific sentence.
  - **Red before the fix:** `test_transcript_failure_without_an_sdk_backstop_stops_the_run` gave `AssertionError: assert 'verifier v7' in "...so the price-table cap stays on, counting the spend it can read: this verifier's is not counted"`. It now passes, with spend under budget and the run still stopped.
  - **Real run:** not done (it would need a free-rate model plus an unreadable transcript); the unit test above is the evidence. The real run falls to the main session.
  - **`da-review main`**, one finding, fixed in `15fdad8`:
    - P2: with a priced `main` and an unpriced verifier, DAB had no cap but recorded `cost_basis: "price_table"` at the main model's price, which the batch budget guard would count.
    - Fix: `evals/dab.py`'s `sdk_result` applies `unknown_cost` when there is no cap, the same as `data-agent run` (decisions.md Q8). It covers the normal end and the database-load failure.
    - Red: `test_a_run_with_an_unpriced_role_records_its_cost_as_unknown[ran]` and `[load-failed]` both gave `assert (0.0, 'sd[REDACTED]') == (None, 'unknown')`.
    - Beyond "只改模型设置的来源" for the same reason as round 1's Codex fixes. The Spec reviewer called this acceptable.
  - **`eng:code-review main`, Standards:** no hard violations. Smells, none fixed:
    - `sdk_result` duplicates the Q8 rule at `agent.py:3164`. A shared helper would mean editing `agent.run`, which is outside Authority (only `backstop_usd`, `Spend`, `build_options`), and the rule is two lines.
    - `transcript_failed` plus `unread` encode three states. `transcript_failed` is still needed for the SDK-cap path and `unmetered`, and merging them would be a refactor beyond the return.
    - `Spend.backstop` delegation, the name `mains`, and resolving the models twice in DAB are round-1 code and were already explained then.
  - **`eng:code-review main`, Spec:** the return requirement is met. Not fixed:
    - The stopped result's `cost_usd` leaves out the unread verifier's spend but is still labelled `price_table`. It is a lower bound, the error event and `errors` say which verifier is missing, and `setup.md` documents it. Marking it `unknown` would throw away the counted spend and stop every eval batch with `SpendUnknown`. The undercount is at most one verifier per stopped run.
    - `unread` could print "None" if `agent_id` is missing. The hook only runs for verifier `agent_type`s, so this is cosmetic.
    - The item-3 note sits in `setup.md` under "评测配置文件". That was round 1, and item 3 required writing the choice down.
  - **Final:** `make check` exit 0 (3917 passed, 3 skipped, 101 xfailed; basedpyright 0 errors; web 465 passed). Output is in `runs/165/check-r2b.txt`.
- 2026-11-28（主会话）：退回第 1 轮核查：Codex 当前 head 无新意见（P1 是已接受的 Authority 例外）。147 合入后 `tests/test_dab.py` 一处 import 冲突，主会话合并 origin/main 解掉（合成 `layer_path, load_config, tool_off_config`）；ruff、format、basedpyright 通过，`test_dab.py`、`test_skill_plugins.py`、`test_model_settings.py`、`test_config_models.py`、`test_config_skills.py`、`test_config_snapshot.py` 247 passed；全量交 CI。
- 2026-11-28（主会话）：CI 绿（`592e471`）。PR #161 squash 合并（`e64ca7e935662f63ce64d6faca343c032546d29d`）。Status done。
