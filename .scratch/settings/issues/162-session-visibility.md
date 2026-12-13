# 162 — 会话查看权限：运行详情页和运行列表按 S8 检查

Status: done
Blocked by: 158, 159, 161
Spec: ../spec.md（Implementation Decisions"会话查看（S8）"）
Claimed by: Claude Code (Opus 5.5) 2026-11-28
Branch: worktree-162-session-visibility

## Goal

运行详情页（`GET /api/runs/{run_id}/events`，JSON 和 SSE 两种）按身份检查：
- 频道会话：该频道成员可看（Slack `conversations.members`，经 159 的缓存）；
- 私聊会话：本人可看；
- 组织管理员都能看；
- Telegram、Discord 的会话先只有组织管理员能看；
- 网页里发起的运行（表单、网页对话）：所有者 = 登录的人，本人和组织管理员可看（定的细节第 5 条）。

运行列表（`GET /api/runs`、`GET /api/conversations`）用同一条规则，只列出能看的（定的细节第 4 条）。

网页只看不接着聊：IM 会话在网页上不能发消息（接着问回到线程）；网页自己的对话页照旧。链接不带权限，打开要登录并按上面检查。local 模式（只监听本机）不登录，照旧都能看。

157 里标 `TICKET_162` 的测试全部转绿。

## Authority

- May edit：
  - `src/data_agent/web/app.py`：`read_events`、`list_runs`、`list_conversations`、`conversation_row`（及契约要求的其他运行接口）的查看检查；IM 会话的网页对话拒绝发消息。`create_app` 只往后加带默认值的参数。
  - `src/data_agent/web/runs.py`、`web/conversations.py`、`web/launcher.py`：读会话索引（运行 → 所属频道或本人）；网页发起的运行起跑时把所有者（登录的人）记进会话索引。
  - 158 的模块：只加会话索引的查询函数和"网页运行的所有者"的写入（若 158、161 没提供），不改表结构以外的东西；要改表结构就停下。
  - `tests/acceptance/`：唯一例外，删掉 157 文件里的 `TICKET_162` 标记，以及因此没用了的 import 或定义（AGENTS.md 硬规矩）。
  - `tests/`（除 `tests/acceptance/`）：单元测试。
- Must not edit：
  - `tests/acceptance/` 里除 `TICKET_162` 标记以外的一切；`tests/fixtures/`。
  - 159 的身份与权限模块（只调用）；`src/data_agent/im/`（161）；`web/src/`（160；前端被拒时的显示若要改，记进最终回复，另开工单）。
  - `pyproject.toml`、`evals/`、`skills/`、`docs/`、`Dockerfile`、`deploy/`。
  - `Makefile`、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: none
- Spend cap: $0。不调模型、不连真的 Slack；真实查看由主会话在部署后做。

## Context

行号取自 main `30a18e9`。140（in-review）、153、158、159 会移动这些行，认领时按符号名在当前 main 上核对。

- **决定**：spec"会话查看（S8）"；ADR-0012 决定 6；`decisions.md` S8 原文；`decisions.md`"建 settings 工单时主会话定的细节"第 3、4、5 条；"后续"清单（Telegram、Discord 的会话按平台成员身份在网页上看，排在后面）。
- **验收测试**：157 的 `test_settings_sessions.py` 里标 `TICKET_162` 的；契约 9（被拒时 403 还是 404）见 157 的测试 docstring 和人审结论。
- **现状**：
  - `read_events`（`src/data_agent/web/app.py:120-138`）：运行不存在时 404，JSON 或 SSE（`stream`，`app.py:227`）。检查放在读事件之前，SSE 的检查在开流之前做一次。
  - `GET /api/runs`（`app.py:116-118`，`RunsDir.summaries`，`web/runs.py:108-120`）、`GET /api/conversations`（`app.py:164-167`）和 `GET /api/conversations/{conversation}`（`app.py:169-174`）今天列出全部；改成按同一条规则过滤（定的细节第 4 条）。
  - 运行属于哪个频道或哪个人：158 建的会话索引，IM 回合由 161 写（线程 → 运行 id、所属频道或本人；定的细节第 3 条）；网页发起的运行由本工单在起跑时记所有者。IM 线程映射 `<runs_dir>/im/threads.json`（`im/adapter.py:96-97`）照旧，不用它做检查。
  - 网页对话的发消息接口 `POST /api/conversations/{conversation}/messages`（`app.py:181-190`）。IM 会话在网页上是否以对话出现、怎么拒绝，照契约。
- **身份**：159 的会话 Cookie 与权限函数（频道成员查询带 5 分钟缓存）；不另写成员查询。
- 只用 uv。

## Acceptance

- [ ] 157 里标 `TICKET_162` 的测试去掉标记后通过；`git diff main -- tests/acceptance tests/fixtures` 只有这些删除行
- [ ] local 模式不变：已有的 `tests/acceptance/test_web_api.py`、`test_chat_api.py`、`test_im_*.py` 不改就通过
- [ ] 单元测试：索引里查不到的运行（命令行、旧运行）的处理；SSE 在开流前检查；被拒的响应里没有运行内容；网页运行的所有者被记下
- [ ] `make check` 通过
- [ ] 删掉 `docs/deploy.md` 里"162 合入前 cloud 部署不要接 Slack"那段（160 写的；`decisions.md`"主会话定"第 16 条），本工单 Authority 照此放宽到这一段。

## Evidence required

贴到 Comments：
- `make check` 输出。
- `uv run pytest tests/acceptance/test_settings_sessions.py -v`。

交给主会话（部署后，最终回复写出步骤）：
1. 在 Slack 频道问一题，点"在网页打开"，频道成员登录后看到运行详情。
2. 用不在该频道的账号打开同一链接，被拒。
3. 组织管理员打开一个私聊会话的运行，看到详情。

## Stop conditions

- 157 的某个验收测试看起来不对，或要改它才能转绿。
- 会话索引没有记所属频道或本人，要改 158 的表结构，或 161 没写索引。
- 159 的权限函数缺"能不能看这个频道"的查询，要改 159 的代码。
- 要改 `web/src/` 才能让验收测试转绿。
- 第二轮审查修复后仍不过。
- 不停止、不重启本机的 Docker/colima 守护进程。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 2
- Review rounds: 2（第 1 轮：da-review 1 次修复、eng:code-review 1 次修复；退回第 1 轮：一轮修复 `d4c7788` + `198f018`；合入 160 后 da-review 复审无问题）
- Model spend: $0
- Outcome: —

## Comments

- 2026-11-27（主会话建票）：会话查看权限。工单表写 Blocked by 159；会话索引在 158，所属频道由 161 写进索引，二者都不在 Blocked by 里，建票时列为待人确认的问题。改动在后端，照常跑 `da-review` 和 `eng:code-review`。
- 2026-11-27（主会话）：按"建 settings 工单时主会话定的细节"第 3、4、5 条改票：Blocked by 改为 158、159、161；运行列表用同一条可见性规则；网页发起的运行所有者 = 登录的人（本工单在起跑时记进索引）；IM 回合的索引由 161 写。
- 2026-11-28（主会话）：按 160 交回补验收标准：删 `docs/deploy.md` 的"162 之前"一段。
- 2026-11-29 (implementing agent, ticket 162):
  - **Commits**:
    - `d2a5639`: implementation
    - `5da1451`: da-review fix
    - `c722c1c`: eng:code-review fix
  - **What it does**:
    - One rule for viewing a run, `Viewing` in `src/data_agent/web/runs.py`:
      - Organisation admins (`Access.is_org_admin`) see every run.
      - A Slack channel's run: people signed in from that workspace who are members of the channel (159's `Access.is_member`).
      - A direct chat's run and a web run: their owner.
      - Telegram and Discord runs, and runs not in the index: organisation admins only (detail 18).
    - The rule covers:
      - run events, JSON and SSE (the SSE check happens before the stream opens);
      - `GET /api/runs`;
      - `GET /api/conversations`, which also drops individual turns the person may not see, because a turn's text is run content;
      - `GET /api/conversations/{id}`;
      - both cancel routes.
    - A refusal is 403 with no run content. An id that doesn't exist is still 404.
    - Web runs record their owner (detail 15):
      - A run from the form, a conversation made on the web, and each of its turns go into the session index under the thread `web:<id>:`, before the run's process starts.
      - The identity is the signed-in person, or owner None for the admin token or local mode.
      - Only the web routes pass an owner, so IM turns are still recorded only by 161.
    - A chat platform's conversation is read-only on the web: posting a message to it is 403 for everyone.
    - The 158 and 159 modules, `create_app`'s signature, `im/`, `web/src/` and `docs/` are unchanged.
  - **Rules I chose** (for the human to overturn if needed):
    1. Cancelling needs only view permission. Whoever can see an IM run can stop it from the web, the same as in the thread. I first refused IM cancels, but eng:code-review pointed out that with one run at a time, a stuck IM turn would then block the web form.
    2. Someone else's web conversation is 403 for viewing, sending and cancelling.
    3. When a store exists, an empty conversation not made on the web is treated as a chat platform's: posting to it is 403. Side effect: an empty web conversation made before 162 can't be posted to.
  - **`make check`** (output saved to `/tmp/claude-162/check2.txt`, after the last fix): exit 0.
    - ruff and format: pass.
    - basedpyright: `0 errors, 0 warnings, 0 notes`.
    - pytest: `4357 passed, 3 skipped, 92 deselected, 6 xfailed in 786.16s`.
    - web: `Test Files 32 passed (32)`, `Tests 465 passed (465)`.
  - **`uv run pytest tests/acceptance/test_settings_sessions.py -v`**: 3 PASSED.
    - `test_a_run_s_events_are_shown_only_to_who_may_see_it`
    - `test_the_lists_hold_only_what_the_person_may_see`
    - `test_a_chat_platform_s_conversation_is_read_only_on_the_web`
    - `git diff main -- tests/acceptance tests/fixtures` shows only the deleted `TICKET_162` definition and its 3 decorators.
  - **Running it for real**: not done here (Spend cap $0, no real Slack). The deploy steps are below.
  - **da-review**: 1 finding, P2, fixed. An IM conversation whose first message was refused had no turn in the index, so an admin could post into it from the web. Fixed in `5da1451` with a test that failed before the fix.
  - **eng:code-review, Spec axis**:
    - Scope creep in refusing cancel on IM runs. Fixed by rule 1.
    - The empty-conversation rule. Kept, as rule 3.
    - 404 vs 403 reveals whether an id exists. Not fixed: contract decision 4 only asks for 403 on unseen runs, and ids are a timestamp plus a random part.
    - No route leaking run content was found, and no Authority violation.
  - **eng:code-review, Standards axis** (all judgement calls, no hard violations):
    - The duplicated list filter, now one `Viewing.visible`: fixed.
    - The unclear `made_elsewhere` condition, now `Viewing.made_on_web`: fixed.
    - The broken docstring line in `launcher.py`: fixed.
    - Move the rule into `Access.can_view`: not fixed, 159's module is call-only in this ticket's Authority. A later ticket could merge it with `can_edit`.
    - Give the web/IM origin its own type instead of the `web:` thread prefix: not fixed. It follows the index's existing thread format, and a new type means a 158 schema or contract change.
    - Turn `Identity` into the store's owner/workspace arguments in one place (two call sites): not fixed, small and local.
  - **Not done, for the main session**:
    - The acceptance item "delete the '162 合入前' paragraph in `docs/deploy.md`". It exists only on 160's unmerged branch (`grep -c "162 合入前" docs/deploy.md` on this branch gives 0), so it can't be deleted here. Whichever of 160 and 162 merges second deletes it during the rebase.
    - On the front end (`web/src/`, 160's area), a 403 run page probably needs its own message. Needs a separate ticket.
    - The `web/` in this ticket is only the backend `src/data_agent/web/`. `web/src/` is unchanged, so the frontend Opus review isn't needed.
  **部署后的真实检查（交主会话）**：
  1. In a Slack channel, ask a question and click "在网页打开". Sign in as a member of that channel; the run details should show.
  2. Open the same link with an account that isn't in that channel; it should be refused with 403.
  3. As an organisation admin, open a direct chat's run; the details should show.
  4. Optionally: in the web conversation list, a non-admin sees only their own web conversations and channels they're in.
- 2026-11-29（主会话）：自定规则 1–3 接受（`decisions.md`"主会话定"第 21 条）。`docs/deploy.md` 的"162 合入前"那段只在 160 分支上：160、162 后合入的一方在合并时删掉。403 时运行页的前端提示进后续清单。
- 2026-11-29（主会话）：PR #170 CI 绿；Codex 1 条 P2（性能）。**退回（第 1 轮）：在原分支 `worktree-162-session-visibility` 上接着修**：
  1. **列表可见性按运行逐个查，平方级**（`src/data_agent/web/runs.py:76`）：非管理员时两个列表端点对每个运行调 `Store.run_entry()` → `session_of_run()` → `session()`，后者 `SELECT run_id FROM session_runs WHERE thread = ? ORDER BY rowid` 因 `thread` 没有索引而全表扫描，还为拿属主和作用域把整个会话的运行历史读出来；N 个运行就是 N 次全表扫描，对话页定时刷新列表时反复发生。改成一次批量 join 取所需的运行与会话元数据（不读 `Session.runs`），并给 `session_runs(thread)` 加索引（新迁移）。授权本工单改 `src/data_agent/settings/store.py`：加批量查询方法和这条迁移，不改已有方法的行为。配测试（批量结果与逐个查一致；迁移从旧版本升级）。
  - 先 merge origin/main。
Warning: no stdin data received in 3s, proceeding without it. If piping from a slow command, redirect stdin explicitly: < /dev/null to skip, or wait longer.
Warning: this sign-in ends between 2026-12-04 and 2026-12-07 (in 5 days at the earliest). Renewing it does not move those dates. Run claude auth login before then, or use claude setup-token for unattended jobs.
Waiting for `make check` to finish.

Still waiting on `make check` (the previous run took about 13 min).

`make check` is running (about 13 min). I'll commit when it passes.

Still waiting on `make check`.

Final `make check` is running; I'll commit and write up once it finishes.

第 1 轮退回已修完，提交在分支 `worktree-162-session-visibility` 上，`make check` 通过。两道审查都只看了 `98adc4f`，之后的两个修复提交没有审查过。下面是要抄进工单的内容。

## 抄进工单

**Status:** `in-review`

**Ledger**
- Attempts: 2
- Review rounds: 2 (round 1: da-review 1 fix, eng:code-review 1 fix; returned round 1: one fix round, `d4c7788` + `198f018`)
- Model spend: $0
- Outcome: —

**Comment**

- 2026-11-29（工单 agent，退回第 1 轮）：
  - **提交**：
    - `cdf3953`：merge origin/main，没有冲突。
    - `98adc4f`：退回的那条修复，批量查索引并给 `session_runs(thread)` 加索引。
    - `d4c7788`：审查结果的修复。
    - `198f018`：把只读规则收窄，保证 local 模式不变。
  - **退回那条怎么修的**（`98adc4f`）：
    - `Store.run_entries(run_ids)`：运行表和会话表 join 一次查完，每 500 个 id 一条语句，不读 `Session.runs`。
    - 迁移 4：`CREATE INDEX session_runs_by_thread ON session_runs (thread)`，`SCHEMA_VERSION` 改为 4。
    - `Viewing.entries` 改调 `run_entries`，两个列表端点对非管理员都只查一次索引。
  - **`store.py` 的改动范围**：
    - 加了两个批量方法：`run_entries`，和 `d4c7788` 加的 `thread_entries`。
    - 加了一个共用的 `entry_of`，"作用域是频道才算频道"这条规则只写一处。
    - `run_entry`、`session`、`session_of_run` 仍走原来的查询；`run_entry` 改为经 `entry_of` 拼结果，行为不变，有测试比对批量结果和逐个查的结果。
  - **测试**（都先确认修复前失败）：
    - `tests/test_settings_store.py`：
      - 批量结果和逐个查一致，包括 4 万个 id、不存在的 id 和空列表；
      - 50 个运行只发一条 SELECT；
      - 迁移从版本 3 升级，运行保留，索引已建；
      - `thread_entries` 不读 `session_runs`。
    - `tests/test_web_visibility.py`：
      - 运行列表只调一次 `run_entries`，不调 `run_entry`；
      - 会话列表只调一次 `thread_entries`，不调 `session`。
  - **真实运行**（`uv run python /tmp/claude-162/bench.py`，5000 个运行）：
    - 输出：`N=5000: run_entry x500 0.071s; run_entries x5000 0.008s; equal=True`
    - 查询计划：`SEARCH session_runs USING INDEX session_runs_by_thread (thread=?)`
  - **`make check`**（`/tmp/claude-162/check5.txt`，最终提交 `198f018` 的代码）：exit 0。
    - basedpyright：`0 errors, 0 warnings, 0 notes`。
    - pytest：`4367 passed, 3 skipped, 92 deselected, 6 xfailed`。
    - web：`Test Files 32 passed`，`Tests 465 passed`。
  - **`uv run pytest tests/acceptance/test_settings_sessions.py -v`**：3 PASSED。`git diff main...HEAD --stat -- tests/acceptance tests/fixtures` 只有 `test_settings_sessions.py` 的 7 行删除。
  - **da-review（审的是 `98adc4f`）**，3 条都修了（`d4c7788`），各配一个修复前失败的测试：
    - **P1**：取消对话的响应返回整条对话，没有按轮过滤，会带出看不到的旧轮内容。修复前失败：`['…a240a4', '…508329'] != ['…508329']`。现在响应经 `shown` 过滤。
    - **P2**：IM 对话里的轮都还没进索引时（索引之前的对话，或 adapter 发出到 `record_run` 之间），管理员能从网页发消息。修复前失败：`201 == 403`。现在有登录时，凡不是网页建的对话一律只读（规则 3 的范围放宽，见下）。
    - **P2**：Slack 出错时不缓存，一次列表请求对同一频道的每个运行都问一次 Slack。修复前失败：`6 == 1`。现在 `Viewing.visible` 在一次请求内按（频道，所属人）只判断一次，下一次请求照常重试。
  - **规则 3 的范围变了**（给主会话决定接受还是推翻）：
    - 有登录（cloud）时，不是网页建的对话不论有没有轮都不能发消息；之前只限空对话。
    - 副作用：162 之前在 cloud 上建的网页对话，有轮的也不能再发消息。
    - local 模式也开 store（`cli.py:1527` 的 `web_store`），`d4c7788` 会让 local 里 162 之前的对话变只读。`198f018` 把这项检查限定在有登录时，配了 local 模式的测试（修复前 403）。
    - 只用 admin token、不接 Slack 登录的部署也不做这项检查。
    - 已进索引的 IM 轮在任何模式下仍只读。
  - **eng:code-review，Spec 轴**（审的是 `98adc4f`）：
    - (a) 没有缺项。`docs/deploy.md` 那段仍按之前的约定，由 160、162 中后合入的一方删掉。
    - (b) 没有越权，`store.py` 只加了批量方法和迁移。
    - (c)1：非管理员看会话列表时，仍对每个空的网页对话调一次 `store.session`。已修（`d4c7788`）：`Store.thread_entries` 加 `Viewing.conversation_entries`，一次读完，不读运行。
    - (c)3：`allows` 对每个频道运行调一次 `is_member`。后来的 Slack 修复做了按请求的记忆，正好覆盖这条。
  - **eng:code-review，Standards 轴**（审的是 `98adc4f`，没有硬性违规，都是判断题）：
    1. 判断是否频道的逻辑写了两遍：已修，抽成 `entry_of`。
    2. 空对话逐个查（同 Spec (c)1）：已修。
    3. 一次请求会重复检查是不是管理员、重复读索引：不修。现在每步都是批量读或从内存判断，代价小。
    4. `Viewing` 里解析 `Identity` 字符串，用 `web:` 前缀判断来源：不修。159 的模块本工单只能调用；来源单独成类型要改 158 的表结构或契约。
    5. `web/runs.py` 同时管读运行目录和访问规则：不修。拆出 `web/viewing.py` 是纯结构调整，可另开工单。
    6. `made_on_web`、`Viewing.entries` 基本只是转发：不修，它们给调用方起了表达意图的名字。
    7. 所有者参数沿 launcher 和 conversations 一路传下去：不修，审查自己也说可以接受。
    8. 版本断言从 `== 3` 放宽到 `>= 3`：这是让版本 3 的迁移测试在版本 4 下继续有效，版本 4 由新测试钉住。检查 SQL 文本里没有 `ORDER BY rowid` 那句：不修，它和"只发一条 SELECT"的断言一起，证明没读整个会话的运行。
    9. 存储里的作用域格式坏了会让整个列表报错：本分支之前 `run_entry` 就是这样，不修。起跑失败后索引里留着条目：docstring 已写明。
  - **审查覆盖范围**：两道审查都在 `98adc4f` 上跑。`d4c7788` 和 `198f018` 改了三处权限路径（取消响应的过滤、只读规则、按请求的记忆），都没有审查过；PR 上的 Codex 是第一次看到它们。
  - **给主会话**：
    - `SCHEMA_VERSION` 现在是 4，别的分支如果也加迁移，合并时要重新编号。
    - 部署后的真实检查步骤和上一条 Comment 一样（频道成员看得到、非成员被拒、管理员能看私聊），另外可以试：频道成员取消对话时，响应里只有他能看的轮。

- 2026-11-29（主会话）：规则 3 的范围变化（有登录时非网页建的对话一律只读；local 模式不变）接受（`decisions.md`"主会话定"第 21 条补）。160 已合入（PR #169）。**接着做：合并 origin/main、解冲突**（160 的设置 API、登录页、`/api/options` 与本工单的可见性规则两边都保留），并删掉 `docs/deploy.md` 里"162 合入前 cloud 部署不要接 Slack 登录"那一段（本工单验收标准）。不算退回轮次。
- 2026-11-29（工单 agent，合入 160 之后）：
  - **提交**：
    - `1fc5894`：merge origin/main（`b83470c`，含 160 的 PR #169）。
      - 没有冲突，git 自动合并。
      - `src/data_agent/web/app.py` 里两边的行为都在：
        - `submit` 同时传 160 的 `where=where_of(person)` 和 162 的 `owner=person`；
        - `send` 用 160 的 `where_of(person)` 定设置，前面先过 162 的 `check_conversation(..., sending=True)`；
        - `/api/runs`、`/api/runs/{id}/events`、`/api/runs/{id}/cancel`、`/api/conversations*` 都还经过 `Viewing`、`check_run`、`shown`。
    - `426da4a`：删掉 `docs/deploy.md` 里"**162 合入前 cloud 部署不要接 Slack 登录**"那一段（2 行），验收项完成。
  - **160 的 `/api/options` 和设置 API 不受 S8 管，没加规则也没加测试**：
    - S8 的原文（spec"会话查看（S8）"）只管会话，也就是运行详情页和运行、会话列表。
    - `/api/options`（`app.py:789`）不带运行 id，只读本人作用域的生效设置（`where_of(identity)`），返回数据源名、任务类型、配置摘要和 `network_default`，不含任何运行或会话内容。
    - `/api/settings`、`/api/settings/history`、`/api/settings/use-file` 管的是设置的层，谁能读、谁能改由 S1、S5 决定（160 的 `may_read`、`check`），也不含运行内容。
    - 应用里所有带运行或会话内容的路由，都已在 162 的检查之下。
  - **`make check`**（`/tmp/claude-162/check6.txt`，跑在合并后的代码上）：exit 0。
    - ruff：`All checks passed!`。
    - basedpyright：`0 errors, 0 warnings, 0 notes`。
    - pytest：`4386 passed, 3 skipped, 92 deselected, 1 warning in 782.24s`，没有 xfailed，也没有 XPASS（`grep -c XPASS` 得 0）。
    - web：`Test Files 38 passed (38)`，`Tests 511 passed (511)`。
  - **`uv run pytest tests/acceptance/test_settings_*.py tests/test_web_settings.py -q -rxX`**：`109 passed`。
    - 8 个 `test_settings_*.py` 里已经没有 xfail 标记，只有 docstring 里还提到。
    - `git diff main...HEAD --stat -- tests/acceptance tests/fixtures` 只有 `test_settings_sessions.py` 的 7 行删除。
  - **da-review main**（`/tmp/claude-162/review3.txt`，审的是 `426da4a`，范围包括 `d4c7788`、`198f018` 和合并部分）：
    - 结论原文：`No actionable regressions were found against the specified merge base and ticket requirements.`
    - Codex 自己在内存里跑了检查，结果 PASS：迁移、`run_entries` / `thread_entries` 批量查询（含超过 1200 个 id）、所有者和管理员的可见性。
    - `da-review` 不能传自定义提示词，所以"重点看哪几处"没法交给它，它审的是对 main 的全部 diff。
  - **eng:code-review**：这一步没有重跑。合并没有冲突，这轮的代码改动只有 deploy.md 删的那一段。
  - **给主会话**：
    - `SCHEMA_VERSION` 是 4，别的分支加迁移时要重新编号。
    - 部署后的真实检查照前一条 Comment 做：频道成员看得到、非成员被拒（403）、管理员能看私聊、取消对话的响应里只有本人能看的轮。
    - 160 合入后，cloud 部署可以接 Slack 登录了。
- 2026-11-29（主会话）：CI 绿、Codex 当前 head 无新意见（`426da4a`）。PR #170 squash 合并（`5c98b3425efc6f0b5865119342f7e92535e6ece7`）。Status done。部署后的真实检查见上。
- 2026-12-12（主会话）：部署后的真实检查（服务器升级到 `059211f`，cloud，quick tunnel；子 agent 用人自己的 Chrome 经 playwright-cdp 扩展模式登录）（只有一个身份）：
  - 本人的运行和对话看得到：`/api/runs` 200（9 条，含当天 Slack 两条）；`/api/conversations` 200，含 Slack 线程对话 `20261212T102318Z-867dbc`，两轮 `sender` 都是 `slack:U0BRNRCA82J`；详情和事件流 200。
  - IM 对话在网页只读：向它发消息 403 `this conversation is a chat platform's: the web only shows it; reply in its thread`。
  - 私聊（`D0CLVL84JPN`，run `20261212T103217Z-e551ae`）的对话出现在本人列表里；但管理员与私聊主人是同一人，"管理员看别人私聊"没验到。
  - 取消：网页新建对话 `20261212T103417Z-59fd77`，发消息 201，4 s 后取消 200，响应只有本轮 `{turn:1, sender:slack:U0BRNRCA82J, status:cancelled}`。
  - 待人（第二个 Slack 账号）：频道成员能看、非成员 403、管理员看别人私聊、取消响应只含本人能看的轮。
- 2026-12-12（主会话）：两个真实身份的部署后检查（子 agent；ADMIN = `U0BRNRCA82J` 用 Chrome Default，MEMBER = `U0CS353AYU9` 用 Chrome Profile 1，都经 playwright 扩展模式；两人都在 `allowed_users`）：
  - a 频道成员可见，通过：MEMBER 在 #data-agent-test 提问，run `20261212T203816Z-25d77c`，对话 `20261212T203816Z-bd1bf9`；ADMIN 的 `/api/conversations` 里有它。MEMBER 能看 ADMIN 早先在该频道的对话 `20261212T102318Z-867dbc`（这些轮在 MEMBER 入群之前，成员资格是查看时判断的）。
  - b 非成员被拒，MEMBER 一侧通过：公开频道 `#da-visibility-nonmember`（`C0CRW3QFGKX`，只有 ADMIN 和机器人），ADMIN 提问得 run `20261212T205544Z-ddf785`、对话 `20261212T205544Z-69e4e9`；MEMBER 的列表里没有，`GET /api/runs/…/events`、`POST …/cancel`、`GET /api/conversations/…`、`POST …/cancel` 都是 403 `you may not see this run`（已有运行回 403，`app.py:1001-1004`；不存在的 id 回 404）；日志里没有 `conversations.members` 的 warning，所以是"不是成员"拒的。先试的私有频道 `#da-visibility-private`（`C0CS51ZCFKN`）机器人不回应：应用没订阅 `message.groups`，这是 `docs/setup.md:520` 写明的默认（私有频道要另加 `groups:history`、`message.groups`），不是缺陷。
  - c 私聊，MEMBER 一侧通过：MEMBER 私聊机器人，run `20261212T204132Z-ee77a1`、对话 `20261212T204132Z-3d307c`，本人看得到；网页往里发消息 403（平台对话只读）。
  - d 别人的私聊，通过：MEMBER 读 ADMIN 的私聊 run `20261212T103217Z-e551ae`、对话 `20261212T103217Z-2150d8` 都是 403，列表里没有。
  - e 取消时只显示能看的轮：现有设计下造不出来。同一对话的所有轮记在同一个线程条目下，可见性按线程的 owner 和 scope 判断，不按每一轮的发送人（`launcher.py:450-456`、`store.py:462,558-569,220-223`），所以同一对话里各轮的可见性相同。
  - 未验：ADMIN 一侧看 b 的 run 和 c 的私聊。ADMIN 浏览器里的 Playwright 扩展中途报 `No SW`（Slack 页面报 "Service worker went to a bad state"）断开了；重连后补 3 个 GET。代码上组织管理员直接放行（`app.py:985`、`runs.py:115-116`）。花费约 $0.012。
- 2026-12-13（主会话）：补 ADMIN 一侧（扩展重连后，ADMIN 浏览器，`/api/me` 回 `org_admin:true`）：`GET /api/runs/20261212T205544Z-ddf785/events`（b，非成员频道）200；`GET /api/runs/20261212T204132Z-ee77a1/events`（c，MEMBER 私聊）200；`GET /api/conversations/20261212T204132Z-3d307c` 200；`GET /api/conversations` 列表里有 `3d307c` 和 `69e4e9`。组织管理员能看全部，通过。测试频道 `C0CS51ZCFKN`、`C0CRW3QFGKX` 已归档，多余标签页已关。
