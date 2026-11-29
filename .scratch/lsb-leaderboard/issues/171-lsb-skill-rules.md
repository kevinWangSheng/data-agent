# 171 — LSB 冲榜：LSB Skill 正文和交答案前的提醒（spec E）

Status: ready-for-agent
Blocked by: 167
Spec: ../spec.md
Claimed by: —
Branch: —

## Goal

167 建的 LSB Skill 有了正文：60 行以内，只写通用的 SQL 做法规则，来自 P0 结果；LSB Skill 层在任务提示的最后加一句"交答案前对照这份 Skill 再查一遍"。只动 LSB 的 Skill 和层文件，共用 Skill、基础配置、DEB/DAB 都不变。效果由主会话在 E2 量。

## Authority

- May edit：167 建的 LSB Skill 文件（`evals/profiles/livesqlbench/skills/<LSB Skill>/SKILL.md`，名字以 167 合入的为准）；`evals/profiles/layers/lsb/skill.toml` 的 `[prompts]`；`tests/`（除 `tests/acceptance/`）里这个层和 Skill 的测试。
- Must not edit：`skills/`（共用 Skill）、`src/`、`evals/profiles/*.toml`、其他层文件、`evals/*.py`、`tests/acceptance/`、`tests/fixtures/product_config/snapshots/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none。
- Spend cap：$0。E2 的运行由主会话做。

## Context

1. **规则的来源**：`../../livesqlbench/decisions.md` "P0 结果" 一节的"子 agent 提的通用规则"。逐条改写成短的祈使句，可以合并，不加新的：
   - 只按题目给的键排序，不加次排序键，不自行改排序方向；
   - 问"ID"取主键，问"关联的 X"取名称列；
   - 知识库定义的每个条件和公式照原样用，不缩放，不换成名字相近的列；
   - 按定义的粒度先算再汇总；排名在过滤前算；
   - 不加题目没要求的过滤、去重、`COALESCE`、`NULLS LAST`；
   - 只输出问到的列，日期类保持原生类型；
   - 两参数 `ROUND` 先转 `numeric`；交答案前把最终 SQL 原样执行一次；
   - 结果整列相同、几乎全表或空结果时，回头重读定义。
2. **不能写的**（decisions.md "保留的规矩"，ADR-0005 只放开到"LSB 专用的通用 Skill"）：库名、表名、题号、题面原文、按题的说明；判分规则（去 `DISTINCT`/`ROUND`、列序、`conditions.order`）也不写，这是 `../../livesqlbench/spec.md` "D5 候选" 第 3 条定的"不做"。不用标准答案调 Skill。
3. **为什么要短、要提醒**：D4 量到现有 Skill 一条最明确的规则照做率只有 33%，推断是两份 Skill 合计约 220 行、规则埋在中间、交答案时没有再提醒（`../../livesqlbench/spec.md` "D4 补充：Skill 规则的照做率"）。现在 `skills/sql-workflow/SKILL.md` 160 行、`skills/postgres-sql/SKILL.md` 61 行。和它们重复的规则不再写；冲突的（如 `sql-workflow` §2、§8.1 的 `RANK()` 保留并列）在 LSB Skill 里写明"本类任务以这里为准"，不改共用 Skill。
4. **提醒放哪**：`[prompts]` 只认 `answer_rule`、`dbt_rule`、`task_file_note` 三个键（`docs/setup.md:244-247`）；`answer_rule` 是查数任务提示的最后一段（`src/data_agent/agent.py:284-297` `QUERY_PROMPT`，`:2130-2134`）。层文件里的 `answer_rule` 会整段替换基础配置的那段（`evals/profiles/livesqlbench.toml` 的 `[prompts]`），所以照抄基础配置那段的原文，在末尾加一句提醒（"写 `/app/pred.json` 之前，对照 LSB Skill 的清单逐条检查最终 SQL"之类），原文一字不改。
5. 167 的叠加顺序：基础配置 → 命名层 → `--layer` 的文件（`lsb/sources.toml`、本层等）。本层排在基础配置之后，所以这里的 `answer_rule` 生效。

## Acceptance

- [ ] LSB Skill 正文不超过 60 行（含头部）；有合法的 `name`、`description` 头。
- [ ] 测试：Skill 文件不含 `evals/livesqlbench_databases.json` 里的任何库名、`evals/manifest.json` 里任何 `lsb-` 题号的实例号（只用这两个公开文件，不读答案）。
- [ ] 测试：叠上 `lsb/skill.toml` 跑一次截停在 SDK 客户端的 `data-agent run --type query`（同 167 的做法）：系统提示词含 LSB Skill 全文；任务提示最后一段是基础配置的 `answer_rule` 原文加提醒那一句。
- [ ] 两条快照验收测试照旧通过（基础配置没动）。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；Skill 全文；截停运行打印的任务提示最后一段；一道审查（`eng:code-review main`）的结果和不修的理由。

## Stop conditions

- 写出 60 行内的版本必须删掉 P0 的某条规则（写明删了哪条、为什么，交回主会话）。
- 提醒要改 `src/` 才能放进去。
- 一道审查修复两轮后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 0
- Review rounds: 0
- Model spend: $0
- Outcome: —
- Human review minutes: —

## Comments

- 2026-11-29（对齐会话建票）：依据 `../../livesqlbench/decisions.md` 第 2–5 项；spec 见 `../spec.md`。
