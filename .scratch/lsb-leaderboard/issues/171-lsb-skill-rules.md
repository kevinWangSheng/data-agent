# 171 — LSB 冲榜：LSB Skill 正文和交答案前的提醒（spec E）

Status: done
Blocked by: 167
Spec: ../spec.md
Claimed by: claude (ticket agent, worktree 171-lsb-skill-rules)
Branch: worktree-171-lsb-skill-rules

## Goal

167 建的 LSB Skill 有了正文：60 行以内，只写通用的 SQL 做法规则，来自 P0 结果，P0 的每条规则都在这份 Skill 里（不靠共用 Skill）；只管答案是查询结果（SELECT）的任务；LSB Skill 层在任务提示的最后加一句静态的英文提醒"交答案前对照这份 Skill 再查一遍"。只动 LSB 的 Skill 和层文件，共用 Skill、基础配置、DEB/DAB 都不变。效果由主会话在 E2 量。

## Authority

- May edit：167 建的 LSB Skill 文件（`evals/profiles/livesqlbench/skills/<LSB Skill>/SKILL.md`，名字以 167 合入的为准）；`evals/profiles/layers/lsb/skill.toml` 的 `[prompts]`；`tests/`（除 `tests/acceptance/`）里这个层和 Skill 的测试。
- Must not edit：`skills/`（共用 Skill）、`src/`、`evals/profiles/*.toml`、其他层文件、`evals/*.py`、`tests/acceptance/`、`tests/fixtures/product_config/snapshots/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none。
- Spend cap：$0。E2 的运行由主会话做。

## Context

1. **规则的来源**：`../../livesqlbench/decisions.md` "P0 结果" 一节的"子 agent 提的通用规则"。逐条改写成短的祈使句（英文，和基础配置、任务说明一致），可以合并；除了下面最后一条，不加新的：
   - 只按题目给的键排序，不加次排序键，不自行改排序方向；
   - 问"ID"取主键，问"关联的 X"取名称列；
   - 知识库定义的每个条件和公式照原样用，不缩放，不换成名字相近的列；
   - 按定义的粒度先算再汇总；排名在过滤前算；
   - 不加题目没要求的过滤、去重、`COALESCE`、`NULLS LAST`；
   - 只输出问到的列，日期类保持原生类型；
   - 两参数 `ROUND` 先转 `numeric`；交答案前把最终 SQL 原样执行一次；
   - 结果整列相同、几乎全表或空结果时，回头重读定义；
   - （唯一加的一条，spec "主会话已定" 21）算"距今多少天、多少年、年龄"时，题目没给参照日期就用当前日期作锚点，整年用 `EXTRACT(YEAR FROM AGE(CURRENT_DATE, d))`。证据：P0 的 `general_rule` 里有 5 条 medium/high（1 条 high、4 条 medium）是这条，对应 P0 类别"年龄按整年 4（4）"（`runs/lsb-p0/group-*.json`，主会话 2026-11-29 核对）；decisions.md 的规则清单漏了它。只限这一类：P0 里"过去 N 个月"这类窗口有一条 low 的相反说法（锚到数据最新的时间），不写。
2. **不能写的**（decisions.md "保留的规矩"，ADR-0005 只放开到"LSB 专用的通用 Skill"）：库名、表名、题号、题面原文、按题的说明；判分规则（去 `DISTINCT`/`ROUND`、列序、`conditions.order`）也不写，这是 `../../livesqlbench/spec.md` "D5 候选" 第 3 条定的"不做"。不用标准答案调 Skill。
3. **为什么要短、要提醒**：D4 量到现有 Skill 一条最明确的规则照做率只有 33%，推断是两份 Skill 合计约 220 行、规则埋在中间、交答案时没有再提醒（`../../livesqlbench/spec.md` "D4 补充：Skill 规则的照做率"）。现在 `skills/sql-workflow/SKILL.md` 160 行、`skills/postgres-sql/SKILL.md` 61 行。P0 的每条规则都在 LSB Skill 里出现，共用 Skill 已有的也写，压成清单里的一行：提醒指向的是这份清单，规则埋在长 Skill 里正是 D4 推断的问题。重复的如两参数 `ROUND` 先转 `numeric`（`skills/postgres-sql/SKILL.md:15`，和 P0 一致，不是冲突）。和共用 Skill 冲突的是两条：`skills/postgres-sql/SKILL.md:19` 的 `COALESCE(SUM(col), 0)`、`:23` 的"`ORDER BY col DESC` 加 `NULLS LAST`"；在 LSB Skill 里写明"本类任务以这里为准：不加题目没要求的 `COALESCE` 和 `NULLS LAST`"，共用 Skill 不改。`sql-workflow` §2、§8.1 的 `RANK()` 保留并列不算冲突（`../../livesqlbench/spec.md` "D4 补充"已撤回"§8.1 和本榜冲突"的推断；§8.1 的"不加次排序键"和 P0 一致，`skills/sql-workflow/SKILL.md:141`），不写 top-N 用哪种写法。
4. **提醒放哪**（spec "主会话已定" 21）：先做成一句静态提醒，放在层的 `answer_rule` 末尾；它在开跑时就给出，不是写答案的那一刻。运行中的提醒今天只有 `TurnBudget` 按剩余轮数给的那几次，触发点和文字都是代码常量（`src/data_agent/agent.py:2254-2283`），所以"写 `pred.json` 时再提醒"要改 `src/`，不在本工单：E2 看效果，不够再另开 `src/` 工单。`[prompts]` 只认 `answer_rule`、`dbt_rule`、`task_file_note` 三个键（`docs/setup.md:245-248`；`src/data_agent/config.py:339-349`）；`answer_rule` 是查数任务提示的最后一段（`src/data_agent/agent.py:284-297` `QUERY_PROMPT`，`:2130-2134`）。层文件里的 `answer_rule` 会整段替换基础配置的那段（`evals/profiles/livesqlbench.toml` 的 `[prompts]`；配置按键合并，后面的文件整段替换同一个键，`src/data_agent/config.py:4-5`），所以层里照抄基础配置那段的原文，在末尾加一句英文提醒，点出 Skill 的名字（167 定的名字），例如 "Before writing `/app/pred.json`, check your final SQL against each rule of the `livesqlbench` Skill."，原文一字不改。测试里不写死原文，运行时从 `evals/profiles/livesqlbench.toml` 读。
5. 167 的叠加顺序：基础配置 → 命名层 → `--layer` 的文件（`lsb/sources.toml`、本层等）。本层排在基础配置之后，所以这里的 `answer_rule` 生效。排在本层之后的 169、170 的层不写 `[prompts]`（spec "主会话已定" 23），测试防住（Acceptance）。
6. **只管查询题**：LSB 的管理题也走 `--type query`（`evals/harbor_agent.py:439-464`），会读到这份 Skill 和这句提醒。Skill 开头写明"以下规则用于答案是查询结果（SELECT）的任务"；"交答案前把最终 SQL 原样执行一次"只对 SELECT 说（管理题的连接只读，`evals/livesqlbench_images/bootstrap-db-image.sh:53-54`）；提醒那句不写查询以外的要求。管理题的规则不写，留给 E4（decisions.md 第 3 项第 4 条）。

## Acceptance

- [ ] LSB Skill 正文不超过 60 行（含头部）；有合法的 `name`、`description` 头；第一段写明只管查询题，不含针对修改语句的规则；Context 1 的每条规则（含最后一条）都在。
- [ ] 测试：Skill 文件里不出现下列名字（不分大小写，按整词匹配，`_` 算词内字符，避免 news、fake、credit 这类常见词误报）：`evals/livesqlbench_databases.json` 的库名；`evals/livesqlbench_images/init-db.sh` 里 `*_template` 去掉后缀后的库名（含 Full 的库）；`evals/manifest.json` 和 167 冲榜清单 `dev` 里所有 `lsb-` 题号去掉前缀后的实例号（含 168 补的管理题题号）。只读这些公开文件，不读答案。P0 `general_rule` 原文里带着的某个库的知识库缩写和术语（如 PER、JDI、MJT、"content farms"）名单抓不到，由 `eng:code-review` 对照 Context 2 查。
- [ ] 测试：叠上 `lsb/skill.toml` 跑一次截停在 SDK 客户端的 `data-agent run --type query`（同 167 的做法）：系统提示词含 LSB Skill 全文；任务提示最后一段是基础配置的 `answer_rule` 原文（测试运行时从 `evals/profiles/livesqlbench.toml` 读）加提醒那一句。
- [ ] 测试：按 E3 的顺序叠 `no-verifiers` → `lsb/sources.toml` → `lsb/skill.toml`（169、170 的层已合入的也叠上），任务提示的最后一段仍以提醒那句结尾。
- [ ] 两条快照验收测试照旧通过（基础配置没动）。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；Skill 全文；截停运行打印的任务提示最后一段；一道审查（`eng:code-review main`）的结果和不修的理由。

## Stop conditions

- 写出 60 行内的版本必须删掉 P0 的某条规则（写明删了哪条、为什么，交回主会话）。
- 静态的那句提醒要改 `src/` 才能放进去（写答案时的动态提醒不在本工单，Context 4）。
- 一道审查修复两轮后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 1
- Model spend: $0
- Outcome: Skill body + static reminder implemented and reviewed; effect to be measured in E2
- Human review minutes: —

## Comments

- 2026-11-29（对齐会话建票）：依据 `../../livesqlbench/decisions.md` 第 2–5 项；spec 见 `../spec.md`。
- 2026-11-29（主会话，审查之后）：照审查改（spec "主会话已定" 21）：P0 每条规则都写进 LSB Skill，重复的也写；去掉 `RANK()` 冲突的错例（D4 补充已撤回），写明真正的冲突 `COALESCE`、`NULLS LAST`，`ROUND` 是重复不是冲突；加 P0 有证据的"当前日期作锚点算天数、整年"一条；Skill 只管 SELECT；防泄露测试加 Full 库名和管理题题号、按整词匹配；提醒先用层里的一句静态英文，E2 不够再开 `src/` 工单；测试运行时读基础配置的 `answer_rule`，并防后面的层替换它。
- 2026-11-29 (ticket agent): Skill body (40 lines) and the layer's answer_rule + reminder written; tests in tests/test_lsb_skill.py.
  - make check: passed (ruff, format, basedpyright 0 errors; pytest 4449 passed, 3 skipped, 92 deselected in 15:00; web 38 files / 511 tests passed). Snapshot acceptance tests: `uv run pytest tests/acceptance -q -k snapshot` → 27 passed (base config unchanged). After the review fixes (Skill text and test file only): `uv run pytest tests/test_lsb_skill.py tests/test_ablate_layers.py -q` → 63 passed; ruff and basedpyright clean.
  - Stopped run (`data-agent run --type query` on no-verifiers + lsb/sources.toml + lsb/skill.toml, stopped at the SDK client): the system prompt holds the whole Skill; the last paragraph of the task prompt is:
    "End with a final message that gives the answer first. The answer holds only what the task asks for: no rows, columns or entities it did not ask about. Put each value right after its name, with no other column between them. Write names and text exactly as they appear in the data; do not shorten them or add an ellipsis. After the answer, state your assumptions in short sentences: no tables, no alternative answers or alternative methods. Before writing `/app/pred.json`, check your final SQL against each rule of the `livesqlbench` Skill."
  - No real model run (Spend cap $0; E2 is the main session's).
  - da-review main (Codex): no actionable defects. Its sandbox could not make temp dirs, so pytest errored there; it ran the static checks directly and they passed.
  - eng:code-review main: no hard violations, no missing requirements; Context 2 checked (no knowledge-base terms such as PER/JDI/MJT/"content farms", no scoring rules). Fixed: the weak "win" phrase check → "these rules win"; precedence sentence narrowed to this task type; dropped wording not in P0 ("unless the task ranks only the filtered rows", "(an entity related to the row)", "and read its result", "the task and"); removed a debug print; commented the forward-guard test.
  - Not fixed, with reasons: (1) the answer rule is copied into the layer — required, since a layer replaces the key whole; the test catches drift. (2) the later-layer guard tests are empty until 169/170 merge — kept as guards for spec "主会话已定" 23. (3) test functions lack `-> None` — same as existing repo tests. (4) "do not format them as text" kept as the plain meaning of "keep native type". (5) the reminder also reaches management tasks — the Skill's first paragraph limits it to SELECT tasks.
  - Branch: worktree-171-lsb-skill-rules (c41af0c, fe8a1a5).
- 2026-11-29（主会话）：PR #172 CI 绿，squash 合并为 `57bed56`；done。
