# 173 — LSB 冲榜：E4 规则（查询题 6 条、管理题 2 条）写进 LSB Skill

Status: done
Blocked by: 171
Spec: ../spec.md
Claimed by: claude (worktree 173-lsb-e4-rules)
Branch: worktree-173-lsb-e4-rules

## Goal

LSB Skill（`evals/profiles/livesqlbench/skills/livesqlbench/SKILL.md`）加上 E4 的 8 条通用规则：6 条给查询题（答案是 SELECT 结果），2 条给管理题（建表、视图、函数、改数据这类任务）。Skill 从"只管查询题"改成分两节：查询题一节、管理题一节。只动这份 Skill 和它的测试；共用 Skill、层文件、`src/`、基础配置都不变。效果由主会话跑 E4（Lite 270 × 3）量，和 E3 按题配对比较。

## Authority

- May edit：`evals/profiles/livesqlbench/skills/livesqlbench/SKILL.md`；`tests/test_lsb_skill.py`（171 写的这份 Skill 的测试，不在 `tests/acceptance/`；按下面 Acceptance 改，其余测试不动）。
- Must not edit：`skills/`（共用 Skill）、`evals/profiles/livesqlbench/skills/` 下别的 Skill、`evals/profiles/layers/`（含 `lsb/skill.toml` 的提醒句）、`evals/profiles/*.toml`、`src/`、`evals/*.py`、`tests/acceptance/`、`tests/fixtures/product_config/snapshots/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`、`runs/`。
- Server access：none。
- Spend cap：$0。E4 的运行由主会话做。

## Context

1. **规则从哪来**：主会话读了 E3 的失败轨迹（`runs/lsb-e4-query-failures.md`、`runs/lsb-e4-management-failures.md`，在主 checkout，不进 git；只读 "Proposed general rules" 和对应类别那几节）。人 2026-12-02 定：写下面 8 条，不写别的。报告里的例子（库名、表名、列名、题号、数值，比如某个存着的净值列和资产减负债不一致）一个都不进 Skill（ADR-0005；spec "放开与保留的规矩"只放开到 LSB 专用的通用 Skill）。
2. **查询题 6 条**（英文短祈使句，和现有条目同一风格；和现有条目重叠的就改写现有那条，不重复写）：
   - Q1 连接：两张表只通过 schema 声明的外键或共有的引用列连接；不要因为数值看着像就把两张表各自的代理 id 列相等；关系不需要就不加第二个等值键；不要为了数基础实体而连子表。
   - Q2 ID：列出的行的 ID 是存这些行（和它们的筛选条件）的那张表的键列；不要连到另一张表、换成那张表的显示 id。改写现有"ID 取主键"那条（`SKILL.md:16-17`），"关联的 X 取名称列"保留。
   - Q3 公式从基础列算：定义给了公式或指明了来源表，就按它从基础列算；名字相近的、已存好的派生列可能和公式不一致，不用它。并进现有"知识库照原样用"那条（`SKILL.md:24-25`）。
   - Q4 值照原样返回：比率或 `PERCENT_RANK()` 不乘 100，除非题目或知识库说百分比；不对返回的文本做 `TRIM`/`UPPER` 等改写；`json_agg`/`string_agg` 里不加题目没要求的 `ORDER BY`；可能整数除法时用小数字面量（如 `/3.0`）。
   - Q5 窗口函数：`LAG`、`LEAD` 等"上一条/下一条"逻辑按拥有这些行的实体 `PARTITION BY`。
   - Q6 小约定：知识库给的分档按写明的边界原样套，剩下的归 `ELSE`；没写底数的 "log" 是自然对数（`ln`；PostgreSQL 的 `log()` 是以 10 为底）；"最近"按事件时间戳排序，不按代理 id；题目列出一个知识库定义过的"符合条件的"集合时，把那条定义的全部条件都用在列出的行上；浮点保持原生类型，只有最后的两参数 `ROUND` 才转 `numeric`（和现有 `ROUND` 那条合并）。
3. **管理题 2 条**（新的一节，标题写明用于建对象、改数据的任务）：
   - M1 名字：题目给的标识符原样用；输出里保留 schema 的列名，不另起别名或缩写；题目没给名字的新对象（表、视图、函数、列），用它所表示的完整概念的 snake_case 命名，不缩写。
   - M2 JSON：往 JSON 列里加新键时放在顶层，除非题目给了路径。
4. **不写的**（人 2026-12-02 定）："为避免 NULL 不丢实体"（和现有"不加没要求的 `COALESCE`"冲突）；粒度规则；管理题的类型转换规则和"不加没要求的聚合"；现有两条和部分标准答案相反的规则（"排名在过滤前算"、共用 Skill 的"top-N 保留并列"）原样不动。
5. **Skill 的结构变化**：现在第一段写"只管答案是查询结果的任务"（`SKILL.md:8-10`），`description` 也只说 SELECT。改成：第一段说这份 Skill 有两节，查询题一节、建对象和改数据的任务一节；"these rules win over the other Skills"那句和 `COALESCE`、`NULLS LAST` 的冲突说明保留在查询题范围内。`description` 改成两类都覆盖。"Run the final SQL exactly as you will submit it, once" 仍只对查询题说。层里的提醒句（`lsb/skill.toml` 的 `answer_rule` 末尾，"check your final SQL against each rule of the `livesqlbench` Skill"）不改，两类任务都适用。
6. **长度**：171 定 60 行以内，理由是 D4 推断规则埋在长 Skill 里照做率低（171 Context 3）。加 8 条后上限放到 **80 行**（含头部），能压就压：和现有条目重叠的改写现有条目，一条规则一到三行。
7. **为什么不靠测试量效果**：规则有没有用只能靠 E4 运行量（spec "实验"的保留规则：开发集点估计变高、没有某类题明显变差）；本工单不跑付费运行。

## Acceptance

- [ ] Skill 正文不超过 80 行（含头部）；`name` 不变，`description` 覆盖查询题和建对象、改数据的任务。
- [ ] 第一段写明两节各管哪类任务；查询题一节保留"these rules win"和不加没要求的 `COALESCE`、`NULLS LAST`。
- [ ] Context 2 的 Q1–Q6、Context 3 的 M1–M2 都在；171 的每条 P0 规则仍在（Q2、Q3、Q6 改写的那几条，改写后意思还在）。
- [ ] `tests/test_lsb_skill.py` 改动只限这些：长度上限 60 → 80；"第一段只管查询题"改成检查第一段点出两类任务；"没有修改语句的规则"那条改成只检查查询题一节（管理题一节里出现 `CREATE` 等词是对的）；P0 规则的短语表跟着 Q2、Q3、Q6 的改写调整（意思不变）；加 Q1–Q6、M1–M2 各自的短语检查。防泄露测试（库名、题号，`test_the_skill_names_no_database_or_task`）和截停运行的两条测试一字不改，且仍通过。
- [ ] 两条快照验收测试照旧通过（基础配置没动）。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；Skill 全文和行数；截停运行（`tests/test_lsb_skill.py` 那两条）通过的输出；一道审查（`eng:code-review main`，spec "放开与保留的规矩"：只改 LSB 专用 Skill 的工单只做这一道）的结果和不修的理由。

## Stop conditions

- 80 行内写不下：写明哪条压不进去、为什么，交回主会话（不要删 171 的 P0 规则来腾地方）。
- 某条规则写成通用的说法就得带上某个库、表、列或题的内容（ADR-0005）。
- 改测试超出 Acceptance 列的范围才能变绿。
- 一道审查修复两轮后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 1
- Model spend: $0
- Outcome: Skill has 2 sections and the 8 E4 rules, 72 lines; `make check` green; ready for the E4 run (Lite 270 × 3, compared per task with E3)
- Human review minutes: —

## Comments

- 2026-12-02（主会话建票）：依据 E3 失败分析（查询题 254 个失败 trial / 96 题，管理题 88 / 32 题；约 63% 的查询失败是标准答案的问题，规则修不了）。人看过主会话给的 8 条清单（上限约 40–60 个 trial，未用真实运行验证），回复"do the issue flow"。
- **2026-12-02 (ticket agent, branch `worktree-173-lsb-e4-rules`, commits `ab16e36`, `21e30a7`)**
  - **What changed:**
    - The Skill now has a short title paragraph and two sections: `## Query-result tasks` and `## Tasks that create objects or change data`.
    - The first paragraph names both kinds of task. The `description` covers SELECT tasks and tasks that create tables, views or functions or change data.
    - "These rules win", the no-`COALESCE`/`NULLS LAST` sentence and "Run the final SQL exactly…" sit only in the query section.
    - Q2 replaces the old ID rule and keeps the "associated X → name column" part. Q3 is merged into the "knowledge base exactly" rule. The floating-point part of Q6 is merged with the `ROUND` rule.
    - All of 171's P0 rules are still there.
    - No database, table, column, task id or number was added.
  - **Length:** `wc -l SKILL.md` gives 72 lines including the header (limit 80). The full text is at `evals/profiles/livesqlbench/skills/livesqlbench/SKILL.md` in `21e30a7`.
  - **Test changes** (`tests/test_lsb_skill.py`), limited to the Acceptance list:
    - The line limit goes from 60 to 80.
    - The first-paragraph test now checks that both kinds of task are named.
    - The no-modifying-statements test now checks only the query section.
    - New phrase checks for Q1–Q6 and M1–M2.
    - The P0 phrase table did not need changes: the rewrites kept its phrases.
    - The anti-leak test and the two stopped-run tests are unchanged.
  - **Tests were red before the Skill was written:** 10 failed, 17 passed. After the Skill was written: 27 passed.
  - **`make check`** on `21e30a7`: pytest `4645 passed, 3 skipped, 112 deselected`; web `Test Files 38 passed`, `Tests 511 passed`; exit code 0. Log: `runs/173-make-check-2.log` in the worktree. That run includes the snapshot acceptance tests in `tests/acceptance/test_config_snapshot.py`.
    - An earlier run had one failure (the Q2 phrase check) because I edited the files while it was running. The rerun above was on the committed HEAD with nothing being edited.
  - **Stopped runs and anti-leak:** `uv run pytest tests/test_lsb_skill.py -k "stopped or reminder or names_no_database"` gives `3 passed`.
  - **Review** (`eng:code-review main`, one round, Standards and Spec agents on Opus). No hard violations and no missing requirements. Fixed in `21e30a7`:
    - The ID rule no longer starts with "of the listed rows", so the P0 rule is general again. The listed rows are now part of the "table that stores the listed rows" wording.
    - Q3 now says outright not to use the stored derived column.
    - The Q6 phrase check was too weak: `"native type"` also matched the older date rule. It now checks `"floating-point values in their native type"`.
  - **Review points left unfixed, with reasons:**
    - Q4's `/3.0` and Q6's "keep floats native" can conflict. In PostgreSQL `3.0` is a `numeric` literal. The human chose both rules and the ticket gives `/3.0` as the example, so I wrote both as given. Worth watching in E4.
    - The review thought M1 (no new aliases), M2 (JSON keys at the top level) and "no `ORDER BY` inside `json_agg`/`string_agg`" may mainly protect against an exact-match grader. The human approved all 8 rules on 2026-12-02, and the spec allows them for the LSB-only Skill.
    - The E4 phrase test repeats the P0 test's body (3 lines). The ticket asks for an added check, and merging the two tables would go beyond the listed test changes.
    - The phrase checks search the whole Skill, not each section, the same way the existing P0 test does.
    - M1's "In outputs" keeps the ticket's own wording.
    - The module docstring still says only "Ticket 171". Changing it would go beyond the listed test changes.
- 2026-12-02（主会话）：PR #177 CI 绿（两次 check 均 pass），按 spec "放开与保留的规矩" 只做一道审查，squash 合入 `25c83c0`。E4 运行（Lite 270 × 3，和 E3 按题配对）由主会话随后跑，结果记进 HANDOFF。
