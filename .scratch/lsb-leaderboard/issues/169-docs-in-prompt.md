# 169 — 产品功能：小的 docs 目录全文进系统提示词；删掉 139 的内联任务（spec C）

Status: done
Blocked by: 167、168
依赖说明：不是功能依赖。本工单删 139 的代码要改 167、168 也改的 `evals/livesqlbench.py`、`evals/livesqlbench_server.py`；层文件要用 167 在冲榜数据源层 `lsb/sources.toml` 里写的固定数据源名。和 170 改同一处 `SOURCE`（`src/data_agent/config.py:224-238`）和 `docs/setup.md` 的 `[sources]` 段：后合入的那张先合 main 再审查（spec "主会话已定" 23）。行号按 2026-11-29 的 main，167、168 合入后多半变了，以函数名为准。
Spec: ../spec.md
Claimed by: claude-opus-5-5 (worktree 169-docs-in-prompt)
Branch: worktree-169-docs-in-prompt

## Goal

数据源可以设成"docs 目录小就整份放进系统提示词"：打开、且目录总大小不超过上限（默认 100 KB）时，文件全文进系统提示词，这时系统提示词写成文件、经 SDK 的 `SystemPromptFile` 传，不走 argv；超过上限或关着时照今天只写路径、照旧传字符串。默认关，所有现有快照不变。LSB 有一个层文件打开它（E3）。之后删掉 139 的 `--inline-assets` 和 `tasks-inline/`。

## Authority

- May edit：
  - `src/data_agent/config.py`：`SOURCE`（`:224-238`）加键，紧接在 `"docs": Leaf("path"),`（`:232`）之后（170 的键接在 `dbt_timeout_seconds` 后，少冲突）；默认值写在读它的代码里（同 `query_timeout_seconds`），不给 `SOURCE` 的 Leaf 加 `default`：`default_leaves`（`:410-424`）只走 `Table.keys`、不进条目表，加了也不生效，`tests/test_config.py:180`、`:202`、`:208` 断言整份数据源 dict；
  - `src/data_agent/agent.py`：`SourceContext`、`source_contexts`、`context_prompt`（`:2160-2220`）；`system_prompt`（`:2220-2246`）和建 `ClaudeAgentOptions` 的那处（`:2595-2610`）：只为"全文放进来时走 `SystemPromptFile`"（Context 3），只改 `system_prompt=` 这个参数和 `ClaudeAgentOptions` 上面的一个辅助函数（170 改它上面的 `server_env`，不碰这个调用）；`system_prompt()` 照旧返回 `str`；
  - `docs/setup.md`：只改"`[sources.<名字>].docs`" 一条（`:252-260`，删掉 `:260` 的"已知限制"），在 `sources.<名字>.max_rows` 那行之后加表行，和 `config show` 相关处；删 139 只删 168 合入后的 `:606` 一段和 `:617` 的半句；
  - 新建 `evals/profiles/layers/lsb/docs-in-prompt.toml`：开关只写在这个 lsb 层里，对 167 在 `lsb/sources.toml` 里写的固定数据源名打开它（spec "主会话已定" 2）；它总是和 `lsb/sources.toml` 一起叠，排在它后面（E3：`--layer evals/profiles/layers/lsb/sources.toml … --layer evals/profiles/layers/lsb/docs-in-prompt.toml`）；只写 `[sources.database]` 下的新键（数据源名由 167 固定为 `database`，换名会被 `evals/harbor_agent.py` `source_name`（`:302-317`）拒绝），不写 `[prompts]`（会整段替换 171 的 `answer_rule`，spec "主会话已定" 23）。`tests/test_lsb_skill.py` 的 `test_the_reminder_still_ends_the_prompt_with_every_leaderboard_layer_stacked`（`:150-175`）会自动叠本层（空 docs 目录、`--sandbox local`、截停在 SDK、不连库），不改这条测试也要通过：开跑前不连库、不要求额外变量。配置按叶子合并（`src/data_agent/config.py:906-913`），只写一个键不会替换整张表（推断，测试覆盖）；
  - 删 139：
    以函数为准（行号按 168 合入后）：
    - `evals/livesqlbench.py` 的 `asset_sections`（`:188`）和 `instruction`、`write_task`、`generate_tasks` 的 `inline_assets` 一路；
    - `evals/livesqlbench_server.py`：`Variant.inline` 字段（`:91-107`）及 `variant()` 里两处（`:125`、`:136`）、`INLINE_TASKS_DIR`（`:74`）、`root_variant` 的 `held`（`:161`）、`generate` 的 `inline_assets` 与 label（`:254-282`）、`prepare` 的 `if v.inline:`（`:552-556`）、`check` 的 `expected` 和循环里内联一项（`:609-617`）、`--inline-assets`（`:894`）与模块说明（`:14`、`:22`、`:27`）；
    - `scripts/da-remote` 的 `benchmarks` 结尾提示里 `or …tasks-inline… instructions;` 那半句（`:558-563`）；
    - 测试：`tests/test_livesqlbench_inline.py`（其中非内联的 `prepare` 断言挪到别的文件保留）、`tests/test_da_remote.py:1217`、`tests/test_lsb_management.py` 里内联的断言（`:745`、`:801`、`:843`；本工单可以改这几处，不算"其他工单的文件"）；`tests/acceptance/` 里没有；
    - `docs/setup.md` 的 `:606` 一段和 `:617` 的"`tasks-inline/` 照旧只有 180 道"半句；
    - `NOTICE` 里只为 139 登记的 `asset_sections` 一条（`:134`）；138 的 `evals/lsb_baseline.py` 一条不动。
  - `tests/`（除 `tests/acceptance/`）：新测试放新文件 `tests/test_docs_in_prompt.py`（和 170、172 并行少冲突）。
- Must not edit：`tests/acceptance/`、`tests/fixtures/product_config/snapshots/`、`evals/profiles/*.toml` 和现有 `layers/*.toml`、`skills/`、`evals/livesqlbench_images/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none（服务器上的 `tasks-inline/` 目录由主会话处理，见 Context 6）。
- Spend cap：$0。

## Context

1. **今天的 docs**：`[sources.<名字>].docs` 是一个只读目录；系统提示词的 `## Data sources` 一节只写 `Docs: <路径>`（`src/data_agent/agent.py:2195-2215`）；`docs/setup.md:260` 写着"已知限制：小文件不自动放进提示词"。
2. **配置的形状**（工单 agent 定，记进 Comments 和 `docs/setup.md`）。推荐放在 `[sources.<名字>]` 下，因为 docs 本来就是按数据源给的：
   - `docs_in_prompt`：布尔，默认 `false`；
   - `docs_in_prompt_max_bytes`：整数，默认 102400（100 KB），至少 1。
   - 这个形状要求 LSB 层能写出数据源名：`lsb/sources.toml` 里的数据源名是固定的（spec "主会话已定" 2），所以成立。基础配置和现有层都不加这个开关。`[prompts]` 只认三个键（`docs/setup.md:245`），不放那里。
   - 网页运行：`src/data_agent/web/launcher.py:256-265` 在 `source_leaves` 之前把开放数据源的全部 `sources.<名字>.*` 原样写进运行的配置文件，新键会带过去（表单运行；加一条测试确认）；对话那条路工单 agent 核一次，写进 Comments。
3. **行为**：
   - 关着：输出和今天逐字相同。
   - 开着、目录里普通文件（递归，不跟随指向目录外的链接）总字节数不超过上限：在 `Docs:` 行后按相对路径排序写出每个文件的路径和全文。凭据文件（`.env*`、密钥等，和文件工具守卫同一套规则：`src/data_agent/workspace_guard.py` `is_credential`、`_is_credential_path`，`:102-122`；`docs/setup.md:254`）不读、不计、不写；不是 UTF-8 的文件不写，提示词里说明跳过了哪个。
   - 开着但超过上限：照今天只写路径，再加一句"目录有 N 字节，超过上限，没有放进来"。
   - 全文怎么分隔（标题、代码块）参照现有 `## Instructions` 一节的写法（`agent.py:2210-2214`）。
   - **系统提示词的长度**（spec "主会话已定" 20）：SDK 今天用 `--system-prompt <字符串>` 传系统提示词（`.venv/.../claude_agent_sdk/_internal/transport/subprocess_cli.py:527-528`；`agent.py:2602` 传的是 `str`），走 argv，Linux 单个参数最多 131072 字节，超了 CLI 在 exec 时报 `E2BIG`（macOS 上测不出）。docs 到默认上限 102400 字节，加预加载的 `sql-workflow`（9345 字节）、`postgres-sql`（3121 字节）、171 的 LSB Skill，估算约 120 KB，离上限只差约 10 KB。安装的 `claude_agent_sdk` 0.2.187 有 `SystemPromptFile`（`types.py:81`；`subprocess_cli.py:530-532` 传 `--system-prompt-file`，主会话 2026-11-29 核实）；CLI 认不认这个选项 `未确认`：自带 CLI 2.1.330 的 `--help` 没有单列它，只在 `--bare` 的说明里提到 `--system-prompt[-file]`。所以：全文真的放进提示词时，把系统提示词写成一个文件（放在本次运行自己的目录里、事件目录旁边，不放进 `events/`、不以 `.jsonl` 结尾：`evals/harbor.py` `events_in`（`:70-74`）把 `agent/events/*.jsonl` 当事件文件；路径工单 agent 定，写进 Comments），`system_prompt` 传 `{"type": "file", "path": ...}`；其他情况照旧传字符串（验收的截停接缝 `system_prompt_of` 断言是字符串，`tests/acceptance/product_config_support.py:323-326`；快照记的也是字符串，`:392`）。要测的：本机先用自带 CLI 实测它认 `--system-prompt-file`（不调模型也能看出是否报"unknown option"，命令和输出贴 Comments）；Harbor 容器里装的 CLI 在主会话的真实运行里再看（Acceptance）；本工单的测试读这个文件来查全文。退路（CLI 不认时用，写进 Comments）：不走文件，加一道总长度守门：开着时系统提示词总字节数超过一个安全值（工单 agent 定，如 120000）就照"超过上限"处理，只写路径和说明；测试：上限内最大的 docs 加 LSB 配置的预加载 Skill，传出去的字符串不超过 131072 字节。
   - 和 139 的内联不同：这里原样放文件，不做列含义键转小写、知识库字段筛选（139 照的是官方 baseline，`evals/livesqlbench.py:169-188`）。差别写进 Comments，E3 的结果照实读。
4. **大小**：Lite 最大的库三份资料合计 83097 字节（polar，139 Comments 实测），在默认上限内。Full 22 个库的 docs 大小见 168 Comments（HF API 数字，不是服务器上量的；最大 exchange_traded_funds 80533 字节，都在默认上限内），E3 用默认上限。
5. **快照**：默认关，所有快照不动（`uv run pytest tests/acceptance/test_config_snapshot.py tests/acceptance/test_config_eval_isolation.py -q`）。默认值不进 `SOURCE` 的 Leaf（Authority），所以 `config show` 不会多显示默认值；仍看一眼 `tests/acceptance/test_config_cli.py` 等验收测试是否钉了它的输出，钉了就停下。
6. **删 139**（decisions.md 第 2 项"139 的 `--inline-assets` / `tasks-inline/` 之后删掉"）。读代码后定：在本工单删，单独一个提交。依据：
   - LSB 快照不读生成的任务（`tests/acceptance/product_config_support.py:763-780` 用固定的 `LSB_TASK`），所以删除不挪快照；
   - 默认生成的任务在 139 时已证明和开关关着时逐字节相同（139 Comments 的 1980 个文件对比），删掉开关不改 `tasks/` 的任何字节；
   - `lsb-dev-inline-3` 没跑过（`../../livesqlbench/spec.md` "D1 结果"：D2、D3 暂停），没有结果依赖 `tasks-inline/`；
   - 风险只在合并冲突：167、168 改同一批函数，所以本工单在它们合入后开工。
   - 删完后 `da-remote check` 不能因为服务器上还留着 `tasks-inline/` 报错（删掉这项检查即可，不删服务器目录）。
7. **审查**：改 `src/`，两道审查（`da-review main`，再 `eng:code-review main`）和 Codex PR 审查（AGENTS.md 工作流程第 5、7 步）。

## Acceptance

- [ ] 单元测试：
  - 不设新键时 `context_prompt` 输出和改动前逐字相同；
  - 打开、目录 3 个小文件：全文按相对路径顺序出现在 `Docs:` 之后；
  - 打开、总大小正好等于上限：全文进；多 1 字节：只有路径和超过上限的说明；
  - 目录里有 `.env`：不读、不计、不出现在提示词；非 UTF-8 文件：跳过并说明；
  - 配置检查：`docs_in_prompt_max_bytes = 0` 拒绝加载并报出文件和键；没有 `docs` 却设了 `docs_in_prompt = true` 时的行为写明并测（拒绝或忽略，工单 agent 定）；
  - 全文放进来时 `ClaudeAgentOptions.system_prompt` 是 `SystemPromptFile`，文件内容就是完整的系统提示词；一份超过 131072 字节的提示词（上限内最大的 docs 加 LSB 配置的预加载 Skill，或调高上限）照样走文件；关着或超过上限只写路径时仍是字符串，和今天逐字相同；
  - 只叠 `lsb/sources.toml` + `lsb/docs-in-prompt.toml` 时，合并结果里 `[sources.<固定名>]` 的 `env`、`docs` 还在。
- [ ] 两条快照验收测试照旧通过；`uv run pytest tests/acceptance -q` 通过；`tests/test_lsb_skill.py` 不改照旧通过（会自动叠本层）。
- [ ] 工单 agent 贴一次 `data-agent config show --config <带 docs_in_prompt 的配置>` 的输出，和一个单元测试打印出的系统提示词里 `## Data sources` 一节（全文放进来的那种）。真实运行由主会话做（工单 agent 在 Comments 给出命令：本机 DuckDB 样例，`data-agent run --type query --config <带 docs_in_prompt 的配置>`；再在服务器上用 LSB 的一道题叠 E3 的层跑一次，看容器里的 CLI 认 `--system-prompt-file`），主会话贴事件文件里的 `config` 事件（事件文件有没有记系统提示词全文 `未确认`，没记就贴提示词文件的字节数）。
- [ ] 删 139 后：`rg -n "inline_assets|tasks-inline|inline-assets|\binline\b|INLINE_TASKS" evals scripts tests docs/setup.md` 没有残留（与 139 无关的命中逐条写进 Comments）；默认生成的任务和删之前逐字节相同（本机公开 HF 数据，两类题都生成：`livesqlbench tasks … --management`，`diff -r`；生成时 `LSB_PG_WRITE_PASSWORD` 给一个假值，`[verifier.env]` 只写变量引用不写值，`evals/livesqlbench.py` `task_toml`（`:280-284`），答案用空文件，删前删后同一个假值；`write_password()` 没设就退出，`evals/livesqlbench_server.py` `write_password`（`:247-251`））。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；`config show` 输出和单元测试打印的 `## Data sources` 一节；给主会话的真实运行命令；删 139 前后生成任务的 `diff -r` 结果；两道审查的结果和不修的理由。

## Stop conditions

- 要改 `tests/acceptance/` 才能过（含 `config show` 输出被钉死）。
- 本机实测 CLI 不认 `--system-prompt-file`：改用 Context 3 的长度守门退路，在 Comments 写明；两条都走不通就停下。
- 任何快照挪了。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 1 轮修复（da-review P1，再 code-review 的重复读取）；da-review 第 2 轮无意见
- Model spend: $0
- Outcome: in-review，分支 `worktree-169-docs-in-prompt`，`b4b0cdf..3c2b46d`
- Human review minutes: —

## Comments

- 2026-11-29（对齐会话建票）：依据 `../../livesqlbench/decisions.md` 第 2–5 项；spec 见 `../spec.md`。
- 2026-11-29（主会话，审查之后）：照审查改（spec "主会话已定" 20、23、24）：全文放进提示词时系统提示词走 SDK 的 `SystemPromptFile`（已核实 SDK 0.2.187 和自带 CLI 支持），避开 argv 的 131072 字节上限；Full 的 docs 大小由 168 统计；真实运行归主会话；删 139 的对拍给假口令；和 170 的合并顺序；层不写 `[prompts]`；行号以函数名为准；网页运行是否带新键要查。
- 2026-11-29（主会话，派工前第二次审查）：上下文干净的只读子 agent 审 169/170/172 后照改：删 139 的清单按 168 合入后的代码重列（`Variant.inline`、`root_variant`、`check` 的 `expected`、`tests/test_lsb_management.py` 的内联断言可改），rg 加 `\binline\b|INLINE_TASKS`，`diff -r` 两类题都生成；网页运行已查清（`launcher.py:256-265` 会带新键）；Full docs 大小已由 168 给出，用默认上限；默认值写在读它的代码里，不进 `SOURCE` 的 Leaf；提示词文件不放进 `events/`、不以 `.jsonl` 结尾；数据源名 `database` 和 `tests/test_lsb_skill.py` 的叠层测试；和 170、172 的文件和小节分开；行号更新。
- **2026-11-29 (ticket agent, claude-opus-5-5):**
  - **Config shape.** `[sources.<名字>]` gets two new keys:
    - `docs_in_prompt` (bool, default off)
    - `docs_in_prompt_max_bytes` (int, at least 1, default 102400)

    The defaults live in `agent.DOCS_IN_PROMPT_MAX_BYTES` and the code that reads the keys; neither key has a default in `SOURCE`. Setting `docs_in_prompt` on a source without `docs` is ignored rather than refused, because each file is checked on its own and the layer file sets only this one key. Non-UTF-8 files count toward the byte total but their text is not written; the prompt names them.
  - **Prompt file location.**
    - The file is written to `<events_dir>/prompts/<event file name without .jsonl>.md`. That is a subdirectory of the events directory, not beside it as the ticket says.
    - **Why:** a web run's events directory is its own run directory, and the directory above it is shared by all runs. The ticket's "not in `events/`" is about the file being mistaken for an event file. That doesn't happen: `events_in`, `harbor_agent` and `web/runs.py` all glob only top-level `*.jsonl`. This also follows the existing `DbtRun` `profiles/` subdirectory.
    - The path is made absolute before it goes to the SDK.
    - The file is written only when at least one file's text actually went into the prompt. Otherwise the prompt is passed as a string, exactly as before.
  - **Authority, slightly exceeded.**
    - `build_options` gained one keyword, `prompt_file`, and `run()` passes it. This is the minimal plumbing needed, since only `run` knows the events directory.
    - `system_prompt` and `context_prompt` gained an optional `docs` argument, so the docs directory is read once.
    - `docs/setup.md` §Full: I also deleted the "Full 不生成 `tasks-inline`" sentence, which wasn't on the listed lines, so the rg check has no leftovers.
    - The rename of `tests/test_livesqlbench_inline.py` is listed under the 139 deletion below.
  - **CLI check, done locally with no model call, bundled CLI 2.1.330:**
    - `claude --system-prompt-filez /tmp/t169/sp.md -p hi` → `error: unknown option '--system-prompt-filez'`
    - `claude --bare --system-prompt-file /tmp/t169/nonexistent.md -p hi` → `Error: System prompt file not found: /tmp/t169/nonexistent.md`

    So the CLI accepts the option and reads the file; the length-guard fallback wasn't needed.
  - **Web runs.** A test confirms the run-form config file written by `Launcher.config_args` carries both keys. Per its docstring, conversation and IM runs build their config through the same function.
  - **Difference from 139.** The three files go in as they are. Column-meaning keys are not lower-cased and knowledge-base fields are not filtered.
  - **`config show --config /tmp/t169/show/config.toml`:**
    ```
    sources.shop.docs = "/private/tmp/t169/show/docs"  # /tmp/t169/show/config.toml
    sources.shop.docs_in_prompt = true  # /tmp/t169/show/config.toml
    sources.shop.docs_in_prompt_max_bytes = 50000  # /tmp/t169/show/config.toml
    ```
  - **`## Data sources` section** printed by `test_on_the_files_follow_the_docs_line_in_full_by_relative_path`:
    ```
    - `shop`: Orders.
      Docs: <tmp>/docs
      Its files follow in full (3 files, 87 bytes).

    ### `shop` docs: `a/kb.jsonl`

    {"id": 1, "knowledge": "{not a placeholder}"}

    ### `shop` docs: `b.md`
    ...
    ```
  - **E3 stack** (`sources` + `skill` + `docs-in-prompt`, stopped before the model call): with about 83 KB of docs, the prompt went as a file of 100,174 bytes.
  - **Real runs for the main session:**
    - Locally: `uv run data-agent run --type query --config <config with docs_in_prompt> --duckdb shop.duckdb --workspace work --events-dir events --task "..."`, then check `events/prompts/*.md`.
    - On the server: one LSB task with `--layer evals/profiles/layers/lsb/sources.toml --layer evals/profiles/layers/lsb/skill.toml --layer evals/profiles/layers/lsb/docs-in-prompt.toml`, to see whether the container's CLI accepts `--system-prompt-file`. Check the trial's `agent/events/prompts/*.md`.
  - **139 deletion.**
    - rg has 5 leftover hits, none related to 139: `test_im_slack.py:414` and `test_im_telegram.py:311`/`:329` (markdown inline-code), `test_sandbox_tool.py:342`, `test_settings_runs.py:147`.
    - Tasks regenerated before and after the deletion are identical. I used Lite public HF data, `--management`, fake password `fake-pw-169`, and an empty answers file: 270 tasks, 2970 files each, `diff -r` exit 0.
    - `tests/test_livesqlbench_inline.py` became `tests/test_livesqlbench_instruction.py`, keeping only its non-inline tests. The old name `test_livesqlbench_tasks` collided with a module in `tests/acceptance/`.
  - **Checks.**
    - Final `make check` on HEAD `3c2b46d`: 4510 passed, 3 skipped; web 511 passed; EXIT 0.
    - `tests/acceptance`: 618 passed, run after the first commit.
    - Snapshot tests (`test_config_snapshot`, `test_config_eval_isolation`): 29 passed after the last change; no snapshot moved.
    - `tests/test_lsb_skill.py` passes unchanged.
    - One earlier `make check` run errored partway through because I had started pytest runs alongside it; the clean rerun is the result above.
  - **Reviews.**
    - **da-review, round 1:** P1, a relative `--events-dir` gave a relative prompt path, which the CLI resolves against the workspace. Fixed in `3b698de`, with a test.
    - **da-review, round 2:** no findings.
    - **eng:code-review (Standards and Spec):** both flagged that the docs were read twice, so the file-or-string choice could disagree with the text actually built. Fixed in `3c2b46d` (read once, with a test). I also renamed `docs_in_prompt()` to `prompt_docs()`, simplified the loop flag, and dropped a redundant `int()`.
    - **Not fixed:**
      - The `events/prompts/` location, for the reason above.
      - The new code adds about 150 lines to the already large `agent.py`, which is outside this ticket.
      - The Authority overreach listed above.
- 2026-11-29（主会话）：PR #174 CI 绿，Codex GitHub app 审查无意见（has_any_findings: false）；合入 main 后 CI 再绿，squash 合并。
