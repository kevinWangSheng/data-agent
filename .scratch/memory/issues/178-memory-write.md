# 178 — Memory 写入：`remember` 工具、提示词那一节、`memory_proposal` 事件、消息 id 与发送人、运行成功后服务端入库

Status: in-review
Blocked by: 177
Spec: ../spec.md（"写入"M4–M10、M14；"读取"M20；"作用域与权限"M22 最后一条；Testing Decisions"写入"）；ADR-0013 决定 2
Claimed by: claude-opus-5-5 (ticket agent)
Branch: worktree-178-memory-write

## Goal

- **工具**：MCP server 在 Memory 打开时注册 `remember(source, kind, text, evidence_refs, replaces?)`（M5）。
  - 参数错误立即返回工具失败。
  - 查询引用（C9）：在 MCP server 进程内把 `query_N` 解析成连接，写进结构化候选；只认 `query_database` 的结果，`sandbox_exec` 等其他工具输出里的同样字样不认；解析不到返回工具失败。
  - 成功时返回结构化候选，加上 M6 那句话（原文见契约 7）。
  - 关闭时不注册。
- **提示词那一节**（M4、M20）：Memory 打开时系统提示词多一节，写什么时候提（门槛高、在最终回答之前提、最终回答仍完整），以及读到记忆后怎么用。同样的写入规则写进工具说明。不放 Skill。
- **事件**（M7）：运行进程在 `remember` 成功的工具结果之后写一条 `memory_proposal`（字段见契约 6）。MCP server 不写事件文件。
- **消息 id 与发送人**（M10、M14）：
  - 首条消息和追加消息由服务端生成 id 并记下发送人：网页是登录的人，Slack 是消息的平台用户，本地或令牌模式记"本地 / 令牌"。
  - 网页复用 `Conversations.send` 已有的 `owner`（`conversations.py:122`；`app.py:903` 已传登录的人；新轮次经 `start_turn` 到 `Launcher.launch`，`launcher.py:354-360`）。追加消息走 `steer`（`conversations.py:147`），今天不带 `owner`，要带下去。
  - Slack 走 `ScopedConversations.send`（`adapter.py:200-211`）新加的带默认值的参数。
  - 对话索引记发送人。
  - id 以可引用的形式给模型（契约 8）。
- **收尾入库**（M8、M9）：
  - 运行成功结束后（C3：`result` 成功并且有 `answer` 事件），服务端从事件文件读出候选和证据，调 176 的入库函数，写进建议表。
  - 出错、取消、超时的运行，候选作废。
  - 不往事件文件追加任何内容。

174 里标 `TICKET_178` 的测试全部转绿。

## Authority

- May edit：
  - `src/data_agent/mcp_server.py`：`remember` 工具的注册与参数校验（照 `clarification` 按开关注册的做法，`:390-391`、`:405-419`），以及 `query_N` 到连接的解析（C9）。
  - `src/data_agent/sandbox.py`：只在 `QueryResults`（`:582-597`）需要按 id 查连接时加读取方法。
  - `src/data_agent/agent.py`：
    - `system_prompt`（`:2333-2360`）加那一节；
    - `record_message`（`:2858-2925`）加 `memory_proposal`；
    - 首条消息的 id（`SteeredTurn.prompt_id`，`:1109`）改用服务端给的；
    - 给模型看的引用形式。
  - `src/data_agent/cli.py`：`run` 接收首条消息的 id 和发送人（契约 8）。
  - `src/data_agent/web/conversations.py`：
    - `send` / `start_turn` / `steer`（`:113-217`）：复用已有的 `owner` 作发送人（`steer` 要把它带下去），生成 id；
    - 对话索引记发送人（`:201-203`、`:212`）。
    - 新参数带默认值。
  - `src/data_agent/web/launcher.py`：`finish` 之后的入库（`:468-486`）。
  - `src/data_agent/web/app.py`：一般不用改，登录的人已经作 `owner` 传给 `Conversations.send`（`:903`）。
  - `src/data_agent/im/adapter.py`：`ScopedConversations.send`（`:200-211`）加带默认值的发送人参数；`send_turn`（`:489-534`）把消息的平台用户经它传下去。
  - `tests/acceptance/`：唯一例外，删 174 文件里的 `TICKET_178` 标记，以及因此没用了的 import 或定义。
  - `tests/`（除 `tests/acceptance/`）：单元测试。
- Must not edit：
  - `tests/acceptance/` 里除本工单标记以外的一切（174 的 `test_memory_*.py`、`memory_support.py` 和所有已有验收文件）；`tests/fixtures/`；
  - `src/data_agent/settings/`（176；要改它的接口就停下）、`evals/`、`web/`、`skills/`（规则不放 Skill，M4）；
  - `Makefile`、`pyproject.toml`（不加依赖，要加就停下）、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: `da-remote check`、`da-remote exec`、`da-remote start`。由主会话执行，因为工单 agent 不能 source 模型的 env 文件。
- Spend cap: $1 of model calls（部署后两次网页对话；由主会话执行，工单 agent 不调模型）

## Context

行号取自 main `6cf623d`，175–177 会移动这些行。

- **决定**：decisions.md M4–M10、M14、M20、M22、M29；spec"写入"。
- **验收测试**：174 的 `test_memory_write.py`；契约 6、7、8。
- **单一写入者**：
  - `EventLog` 独占创建文件、进程内编序号（`events.py:85-97`），MCP server 是独立的 stdio 子进程（`agent.py:2627-2654`），所以事件由运行进程在 `record_message` 里写。
  - 工具的结果在 `tool_end` 里，带 `tool_use_id`、`is_error`、`content`（`agent.py:2912-2925`）。
- **事件文件的结尾**：`result` 是最后一条（`agent.py:3687-3695`）。运行列表（`runs.py:262`）、SSE（`app.py:1085-1086`）、`has_result`（`runs.py:180-184`）都靠它，所以收尾入库不能写事件文件（M9）。
- **"运行成功"**：
  - `runs.py:272` 看 `result` 的 `subtype` 和 `is_error`；
  - `agent.py:3701-3707` 还排除 api_error；
  - `answer` 只在有最终回答时写（`agent.py:3659-3663`）。
  - 口径定为 C3：`result` 成功并且有 `answer` 事件。
- **消息 id 现状**：
  - 首条的 uuid 在运行进程里生成（`agent.py:1109`、`:1043`），`task` 事件里没有它（`:3472-3478`）；
  - 追加消息由服务端生成 `{"id", "text"}`（`conversations.py:212`），运行写 `steer_delivered`（`agent.py:1162-1165`）；
  - IM 不带发送人（`adapter.py:503-517`）。
  - `ConversationsLike.send(conversation, text)`（`adapter.py:188-197`）的替身只收 `conversation, text, network`（`tests/acceptance/im_support.py:227`），所以不带作用域的那条调用不能多传参数；发送人走带作用域的那条（`ScopedConversations`），新参数带默认值。
- **查询证据**：`sql` 事件带 `tool_use_id` 和 `database`（`agent.py:2904-2911`）。产品运行里模型看得到 `[result id: query_N]`（`sandbox.py:594-610`）。数据证据引用 `query_N`，用户声明引用消息 id（C4）。`query_N` 由 MCP server 进程里的 `QueryResults` 编号（`sandbox.py:582-597`），所以在那里解析成连接（C9）；跨轮次撞号是已知限制。
- **查看权限**：运行内的 `remember` 调用和 `memory_proposal` 不过滤，沿用 `Viewing`（`runs.py:57-67`，M22、M29）。
- 只用 uv。每个 worktree 用自己的 `runs/` 和库文件。

## Acceptance

- [ ] 174 里标 `TICKET_178` 的测试去掉标记后通过；`git diff main -- tests/acceptance tests/fixtures` 只有这些删除行
- [ ] 单元测试：关闭时没有 `remember`、没有那一节（评测入口的快照不变）
- [ ] 单元测试：`remember` 失败的工具结果不产生 `memory_proposal`
- [ ] 单元测试（C9）：引用 `query_database` 的 `query_N` 时候选带上解析出的连接；引用不存在的 id，或只在 `sandbox_exec` 输出里出现的字样，返回工具失败
- [ ] 单元测试：入库前后事件文件的字节一样；取消、出错、超时（`terminal_reason: "deadline"`）的运行不入库
- [ ] 单元测试：网页、Slack、本地模式三种发送人都记对；`ConversationsLike.send` 的现有调用照旧能用
- [ ] `make check` 通过

## Evidence required

贴到 Comments：
- `make check` 输出。
- `uv run pytest tests/acceptance/test_memory_write.py -v`。
- `git diff main -- tests/acceptance | grep '^[-+]' | grep -v '^[-+][-+]'`。

交给主会话（最终回复写出步骤）：
- 服务器上 `da-remote` 部署（`memory.enabled = true`）。
- 网页对话 1 声明一条口径，确认事件里有 `memory_proposal`、最终回答完整，库里建议表的状态是"已保存待批"。
- 再问一个普通问数的问题，确认没有提议。
- 花费小。

## Stop conditions

- 174 的某个验收测试看起来不对，或者要改它才能转绿。
- 人推翻了 C3、C4 或 C9。
- 要让 MCP server 写事件文件，或要在 `result` 之后写事件，才能做到。
- 要改已有验收测试钉住的签名。
- 第二轮审查修复后仍不过。
- 不停止、不重启本机的 Docker / colima 守护进程。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 1 (da-review: 1 fix; eng:code-review: 2 fixes, the rest with reasons above)
- Model spend: $0 (the ticket agent called no model)
- Outcome: —

---

## Comments

### 2026-12-08 工单 agent 最终回复（主会话抄入）

**What was built**
- **Tool:** `remember` is served only when Memory is on.
  - Arguments are checked immediately: source, kind, text, evidence, and `replaces` must be a valid id.
  - `query_N` is resolved to its data source inside the MCP server. Only `query_database` results count (C9); the same text in `sandbox_exec` output does not.
  - The reply is the candidate plus the fixed "not saved yet" sentence (contract 7).
- **Prompt and tool description:** with Memory on, the system prompt gets a "Memory" section (M4, M20), and the tool description carries the same rules.
- **Event:** the run writes `memory_proposal` only after a successful `remember` result (M7).
- **Message ids and senders:**
  - The server makes an id for every message, first and steered, and records the sender: the signed-in user on the web, `slack:<user id>` from Slack, `local` in local or token mode.
  - Both are written to the conversation index and passed to the run with `--message-id` / `--sender`.
  - With Memory on, the model sees `[message id: …]` before each message.
- **Storing:** after `Launcher.finish`, a turn that had Memory on and ended well (C3: successful `result` plus an `answer`) has its candidates stored with `memory.ingest`. The event file is only read, never written.

**Evidence**
- `make check`: `All checks passed!`; `4830 passed, 3 skipped, 116 deselected, 4 xfailed`.
- `uv run pytest tests/acceptance/test_memory_write.py -v`: `24 passed in 14.31s`.
- `git diff main -- tests/acceptance | grep '^[-+]' | grep -v '^[-+][-+]'` shows only these deleted lines (nothing under `tests/fixtures`):
  ```
  -TICKET_178 = pytest.mark.xfail(
  -    strict=True, raises=AssertionError, reason="ticket 178: writing Memory is not built yet"
  -)
  -pytestmark = TICKET_178
  -
  ```
- **Real run (step 3, no model):** `uv run python runs/178/real_server.py runs/178/real` starts `data-agent mcp-server --config … --duckdb …` over stdio with `DATA_AGENT_MEMORY=1`, on a one-source config. Output:
  ```
  remember listed: True
  query_database: [result id: query_1; give it to display_chart as query_id to chart it]
  remember table query_1: isError=False: {"candidate": {"source": "shop", "kind": "table", ..., "queries": {"query_1": "shop"}}, ...
  remember table query_9: isError=True: Error executing tool remember: query_9 is no query_database result of this run
  remember definition 949a6b3b: isError=False: {"candidate": {... "evidence_refs": ["949a6b3b-..."], "queries": {}}, ...
  ```
- **No clean baseline:** the first full-suite run happened while I was already editing the same tree. The only clean baseline is the acceptance file before the change: 24 xfailed.

**Edits beyond what the ticket's Authority lists (each needed to make the contract hold)**
1. **`cli.py`, `mcp-server` branch:** passes `source_name=name` to `build_server`. A one-source server keys its database as `""`, so without this every `remember` call in a one-source deployment would fail on the source name. I checked the real path: `Task.data_source` is the source name (`cli.py:577`), and `server_config` points that source's path at the run's file, so the server finds the same name.
2. **`sandbox.py`:** besides the read method `source_of`, `QueryResults.add` now takes an optional `source` so it can record where each result came from.
3. **`conversations.py`:** the conversation row returned by the API keeps steers as `{id, text}`, because `tests/acceptance/test_chat_api.py:371` pins that shape. The index keeps `{id, text, sender}` (contract 8).
4. **`tests/test_web_shutdown.py:262`:** this unit test pinned the steer stdin line to `{id, text}`. Contract 8 requires `sender` on that line, so the test now expects `"sender": "local"`.

**Reviews**
- **`da-review main`:** one P2. `replaces=0/-1/2**63` passed the tool and was only rejected at ingest. Fixed with a test written to fail first (`2f1ac02`).
- **`eng:code-review main`, Standards:** no hard violations.
  - Fixed: the duplicated event-file reader in the launcher now uses `runs.read_from`, and the source-naming expression is simpler (`5fe91d0`).
  - Not fixed: the rules in `check_remember` repeat `settings.memory.check_candidate`. The inputs differ (live query results in the server vs. events at ingest), and Authority forbids editing `settings/`.
  - Not fixed: the prompt and the tool description repeat the same rules. M4 requires the rules in both places.
  - Not fixed: the remaining smells (data clumps, the `--memory-dir` flag check, `QueryResults.source_of`) are judgement calls. Each fix would add a type or indirection for one caller.
- **`eng:code-review main`, Spec:** no blocking defects.
  - The `cli.py` edit outside Authority is item 1 above.
  - `ended_well` also requires `result` to be the last event. That matches how `runs.has_result` already reads it, so I left it.
  - Following the advisor's check, I also changed both texts to say evidence must be this turn's ids, and added a test for the sender on the Slack button-press path (`7a970f8`).

**Known limitations, for later tickets**
- **`replaces`:** snapshot lines (`- [kind] text`) carry no memory id, so the model has no way to know which id to pass. The prompt doesn't offer `replaces`, but the tool description still does. Rendering ids into the snapshot would belong to 176/177.
- **IM without a config:** the unscoped `ConversationsLike.send` cannot carry a sender (the spec forbids changing it), so those turns are recorded as `local`. Memory is off in that mode anyway.
- **API widening:** the conversation row now also shows each turn's `message_id` and `sender`.
- **Fake ids:** the tool only checks a message id's shape; a made-up UUID is accepted by the tool and rejected at ingest.

### 2026-12-08 主会话：退回（第 1 轮）

退回：原因——服务器真实运行（`7a970f8`，`[memory] enabled = true`、docker、真实模型）里，模型以 `source: "shop"` 调 `remember` 成功（`is_error: false`，候选带 `queries: {"query_11": "shop"}`，`evidence_refs` 含本轮服务端消息 id），但事件文件里没有 `memory_proposal`，`memory_proposals` 表为空。根因（真实事件文件与本地复现）：真实栈里 MCP 工具返回的纯字符串结果到 SDK 时被包成 `{"result": "<工具字符串>"}`；`agent.py` 的 `proposed()`（约 3049–3067 行）对它 `json.loads` 后在顶层找 `candidate`，找不到就返回 None，于是不写事件、收尾也没东西入库。本地：`proposed(REMEMBER_TOOL, inner)` 得到候选，`{"result": inner}` 得到 None。单元测试只用了裸形状。

修法：照真实形状解析（先确认真实 SDK 消息里 `ToolResultBlock.content` 的确切形状——可能是 `{"result": ...}` 字符串，也可能是 content block 列表——用真实记录的形状写测试，修前失败）。同时核对 `query_N` 解析、`record_message` 里其他读工具结果的地方是否有同样问题。修完由主会话在服务器重跑真实检查（对话 1 产生 `memory_proposal` 且入库 pending；批准后新对话用上）。

### 2026-12-08 工单 agent 最终回复（退回第 1 轮后）

**What went wrong and the fix**
- **Shape actually delivered:** the real CLI hands a string MCP tool's successful result to the run as the string `{"result":"<the tool's string>"}`. I checked this against the `tool_end` events of MCP tools under the main checkout's `runs/`, grouped by shape and `is_error`:
  - successful, wrapped string: 178,601
  - successful, plain string (older runs): 1,136
  - error, always plain string: 7,358
  - Example from `runs/v18t-no-context-agnews/.../events.jsonl`: `"content": "{\"result\":\"Result \`var_1\`:\\n[...]\"}"`.
- **Fix (`e365d69`):** `proposed()` (`src/data_agent/agent.py:3062-3069`) now unwraps `{"result": <str>}` before looking for `candidate`. It still reads a plain string or a list of text blocks.
- **Test:** `test_a_fact_from_a_one_database_run_is_stored_pending` takes a new parameter, `as-the-cli-delivers`. It runs the real MCP server's `query_database` and `remember` outputs in the wrapped shape through `record_message` and `memory.ingest`, and expects a `pending` row. Before the fix it failed with `ValueError: not enough values to unpack (expected 1, got 0)` because no proposal was written. In `49c50ba` the review turned it from a copied test into a parameter.

**Other readers of tool results checked**
- **`rejected_by` (gateway rejection):** only reads error results, which are always plain. No change needed.
- **`query_N` → data source:** resolved inside the MCP server by `QueryResults.source_of`, which never sees the CLI's wrapping. No change needed.
- **Ingest, `settings/memory.py` `run_facts`: affected, not fixed (outside Authority).**
  - `RESULT_ID` reads only the last line of a `query_database` result. That stops an id written inside a cell from counting. In the wrapped shape the newlines are escaped, so the whole result is one line and that protection is gone.
  - In the normal case ingest still resolves correctly; the new test shows this.
  - Repro `runs/178/planted.py`: a cell holds `[result id: query_7]` and the real id is `query_2`. Plain gives `{'query_2': {'shop'}}`; wrapped gives `{'query_7': {'shop'}}`.
  - Impact: a correct candidate citing `query_2` is rejected at ingest. `query_7` is the one recorded instead, but C9 still stops `remember` at call time unless `query_7` is a real result of this run.
  - Proposed fix: unwrap `{"result": …}` in `memory.text_of`, or before `run_facts` reads it. This belongs to 176's code, so the main session decides: an exception to this ticket's Authority, or a later ticket.

**Evidence**
- **`make check`** (HEAD `49c50ba`, `runs/178/check-r3.txt`): `All checks passed!`; basedpyright `0 errors`; `4848 passed, 3 skipped, 116 deselected`; web tests `511 passed`; `EXIT 0`.
- **Earlier `make check`** on `e365d69` (`runs/178/check-r2.txt`): `1 failed, 4847 passed`.
  - The failure was `tests/test_lsb_trial_write.py::test_prepare_needs_the_trial_password` with `ssl.SSLEOFError: UNEXPECTED_EOF_WHILE_READING`.
  - That test makes a real HTTPS request inside a check meant to be offline. This branch does not touch it, the file passed alone (`46 passed`), and it passed on the rerun above.
- **`uv run pytest tests/acceptance/test_memory_write.py -v`:** `24 passed in 14.56s`.
- **`git diff main -- tests/acceptance tests/fixtures | grep '^[-+]' | grep -v '^[-+][-+]'`:** only the marker deletions:
  ```
  -TICKET_178 = pytest.mark.xfail(
  -    strict=True, raises=AssertionError, reason="ticket 178: writing Memory is not built yet"
  -)
  -pytestmark = TICKET_178
  -
  ```
- **Step 3 (real run):** nothing went through the real CLI or model this round, because ticket agents cannot load the model env. The test's shape is built by hand from the recorded events above.

**Reviews**
- **`da-review main`:** no findings. Codex also checked by itself that `proposed()` reads all four shapes: plain, wrapped, and each inside a text block.
- **`eng:code-review main`, Standards:** no hard violations.
  - Fixed in `49c50ba`: the new test was a copy of the one-database test and is now a parameter of it. The `delivered: Any` argument is now `to_content: ToContent | None`, and the unclear `shape` name is now `content_of`.
  - Not changed: the `cast` at `agent.py:3067`. basedpyright needs it.
- **`eng:code-review main`, Spec:** the fix is correct and there is no scope creep. Its one finding is the ingest single-line issue above, not fixed because it is outside Authority.

**For the main session (server rerun)**
1. Deploy `49c50ba` with `da-remote` and `[memory] enabled = true`.
2. Web conversation 1 states a definition. Check that the event file has a `memory_proposal`, the final answer is complete, and the `memory_proposals` table has a row with status `pending`.
3. Approve it, then start a new conversation and check it uses the memory.
4. Ask an ordinary data question and check that no proposal is made.

### 2026-12-08 主会话：真实运行（退回修复后，服务器 `49c50ba`，花费约 $0.021）

- 对话 1（声明口径并提问）：`version.memory.enabled = true`；`remember` 首次 `source: "DuckDB"` 被拒，重试 `shop` 成功；事件 `memory_proposal`（seq 70，在 `answer`、`result` 之前），`evidence_refs` 为本轮服务端消息 id `f3fdc5da-…`；答案完整（Revenue 1459.75）；运行结束后 `memory_proposals` 行 1 为 `pending`，`senders ["local"]`，在 `result` 后 6 秒内已入库。
- 对话 2（普通问数"How many orders"）：无 `remember`、无 `memory_proposal`，表里仍只有 1 行。
- 批准（`memory.approve`）后新对话 3 只问"What was revenue?"：快照 `MEMORY.md` 含该口径，答案按存的口径回答（$1,459.75）。该运行另提一条 `pitfall`（首次 251 字符被拒，缩短后成功，入库 pending）。
- 清理：按核实过的 PID 停 web 进程，临时目录已删。
- 首轮真实运行（`7a970f8`）的失败与根因见"退回（第 1 轮）"。
