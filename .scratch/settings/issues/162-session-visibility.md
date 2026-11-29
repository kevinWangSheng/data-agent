# 162 — 会话查看权限：运行详情页和运行列表按 S8 检查

Status: in-progress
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

- Attempts: 1
- Review rounds: 2 (da-review 1 fix, eng:code-review 1 fix)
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
