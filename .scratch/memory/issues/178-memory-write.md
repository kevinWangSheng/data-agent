# 178 — Memory 写入：`remember` 工具、提示词那一节、`memory_proposal` 事件、消息 id 与发送人、运行成功后服务端入库

Status: ready-for-agent
Blocked by: 177
Spec: ../spec.md（"写入"M4–M10、M14；"读取"M20；"作用域与权限"M22 最后一条；Testing Decisions"写入"）；ADR-0013 决定 2
Claimed by: —
Branch: —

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

- Attempts: 0
- Review rounds: 0
- Model spend: $0 (data-agent model calls only, read from run event files; Claude Code / Codex subscription usage is not recorded)
- Outcome: — (accepted | returned)
- Human review minutes: — (filled by the human at merge, optional)

## Comments
