# LiveSQLBench 冲榜：Base-Full v1

日期：2026-11-29。决定全部来自 `../livesqlbench/decisions.md`（人 2026-11-29 确认，是唯一依据）；本 spec 只做摘要、排工单，并记下主会话 2026-11-29 对实现方式的决定（"主会话已定"一节）。历史背景见 `../livesqlbench/spec.md`。本 spec 里的代码事实都对照过 2026-11-29 的 main（文件:行）；没对照的标 `未确认`。

## 目标

- 在 LiveSQLBench 官网榜单 Base-Full v1（600 题：411 查询、189 管理）上交一次成绩。只用 DeepSeek 模型。
- 开发集：Base-Lite 全部 270 题（180 查询、90 管理；答案和测试用例已在服务器）。逐题轨迹可读。
- 测试集：Base-Full 600 题。只跑定稿配置、只看汇总分（查询、管理、合计）。
- Full 和 Lite 没有相同的题、库名也都不同（decisions.md "前提"）。Full 的答案人已发邮件申请。

## 已定的五项（摘要，原文见 `../livesqlbench/decisions.md`）

1. **提分方向**（decisions.md "第 1 项定"）：起点 Lite 约 27%（查询约 41%、管理 0），目标 40% 以上；优先级 P0 读失败（已做）→ P1 管理题 → P2 LSB 规则 Skill + 资料进提示词 → P3 多候选投票 → P4 v4-pro；不做 verifier、effort max、上下文工具层、针对判分缺陷改写法。P0 的规则（decisions.md "P0 结果"）交给工单 171 的 Skill。
2. **一份 LSB 配置的四层**：基础配置 `evals/profiles/livesqlbench.toml`（模型、轮数上限、答案格式、不联网、`no-verifiers`）；数据源层：冲榜专用层 `evals/profiles/layers/lsb/sources.toml`（固定数据源名，`docs = "/lsb_docs"`，"主会话已定" 2；decisions.md 原写的是每道题的项目级配置 `/app/.data-agent/config.toml`、`docs = "/app/db_assets"`，已改，见"冲突" 1、2）；LSB 专用 Skill 放 `evals/profiles/livesqlbench/skills/`，用 `[skills].dirs` 引用，预加载，60 行内，交答案前再提醒；变体层 `evals/profiles/layers/lsb/*.toml`，`ablate` 接受任意层文件、可叠加。这一项的第 2、3 层和现有代码、验收测试有冲突（下文"冲突" 1–3），主会话照"不改意图、只换实现"改了实现方式（第 2 层改成冲榜专用层 `lsb/sources.toml`），见"主会话已定" 2–4。资料进提示词做成产品功能（默认关，docs 目录总大小在上限内全文进系统提示词，默认上限 100 KB），之后删掉 139 的 `--inline-assets`。新配置项默认关，DEB、DAB 快照不变。
3. **管理题**：生成器加入管理题（Lite 90、Full 189），要的是一组修改语句，写进 `pred.json`；判分照上游 `template/tests/evaluator.py` 跑测试用例，照工单 136 对拍；agent 用"试运行写操作"工具（事务里执行再回滚，产品功能，默认关，LSB 打开，写库凭据只在工具服务器里）；不能放进事务的语句直接告诉 agent 无法预览，第一步先统计这类语句的比例；管理题的 Skill 规则等 Lite 跑一轮、读失败轨迹后再写；报分分查询、管理、合计。
4. **实验顺序和预算**：见下文"实验"。
5. **Full 的跑法和提交**：Full 600 × 3 跑一次，定稿配置、固定 worktree、只看汇总分；交 3 次里最好的一次，邮件和 README 写 3 次的平均、波动和每次分数；导出脚本（工单 172）生成提交 JSONL，导出前用 `evals/scrub.py` 遮密钥和服务器地址；邮件由人发，主会话起草；verified 以后再申请；Full 的数据准备并进工单 168。

## 工单

| 工单 | 内容 | 改哪里 | 审查 | 依赖 |
|---|---|---|---|---|
| 167（A） | `ablate` 叠加任意层文件；LSB 冲榜专用的数据源层 `lsb/sources.toml`；LSB Skill 目录（占位 Skill）；LSB 冲榜清单 `evals/lsb-leaderboard.json`（先放 180 道查询题）、`check_dev_list` 按清单内容放行、按运行清单的 `pull`（只改 ablate 一段）；现有快照不动 | `evals/`（含 `evals/report.py` 的 `check_dev_list`；加 `scripts/da-remote` 的 `pull` ablate 一段） | 一道（`eng:code-review`） | 无 |
| 168（B） | 管理题生成与判分（测试用例用 psycopg2）、对拍脚本、分类报分；Lite/Full 两个数据变体；不能进事务语句的统计（`livesqlbench-parity stats`） | `evals/`（含 `evals/livesqlbench_images/Dockerfile.main`；加 `scripts/da-remote` 的 LSB 几段） | 一道 | 无；管理题 90 个题号补进 167 清单的 `dev`、Full 600 个补进 `holdout`（167 合入后） |
| 169（C） | `docs_in_prompt`（打开且放进了全文时系统提示词走文件，不走 argv）；删掉 139 的内联任务 | `src/`、`evals/` | 两道（`da-review` + `eng:code-review`）+ Codex PR | 167、168 合入后开工（改同一批函数）；和 170 改同一处 `SOURCE`，后合入的先合 main |
| 170（D） | 试运行写操作工具；LSB 里写库凭据只在隔离的一侧（机制待人定，"主会话已定" 19） | `src/`、`evals/` | 两道 + Codex PR | 167、168（机制已定：SECURITY DEFINER，第 19 条） |
| 171（E） | LSB Skill 正文（P0 规则）和交答案前的提醒 | LSB Skill 与层文件 | 一道 | 167 |
| 172（F） | 提交 JSONL 导出（gzip）；`da-remote` 只取提交文件的子命令 | `evals/`（加 `scripts/da-remote` 的一个新子命令） | 一道 | 168 |

顺序（decisions.md 第 4 项）：167、168 并行；再 169、170（170 等 167、168；隔离机制已定，第 19 条）；171 等 167。

## 实验（decisions.md 第 4 项）

在 Lite 270 × 3 上逐步叠加，每步和上一步按题配对（`evals compare`，和 `../livesqlbench/spec.md` "判定口径" 同一口径）。各步都是静态层文件，用 `--layer` 叠在 `no-verifiers` 上；数据源层 `lsb/sources.toml` 每步都叠，里面的数据源名固定，所以别的层也不用知道库名。

| 步 | 加什么 | 前提 |
|---|---|---|
| E0 | 基线：`no-verifiers` + `--layer evals/profiles/layers/lsb/sources.toml`，270 题（含管理题），清单用 167 的 LSB 冲榜清单（命令见 167 Context 8） | 167、168 合入；E0 前人充值 |
| E1 | 再加 `--layer` 170 的层（`lsb/trial-write.toml`） | 170 |
| E2 | 再加 `--layer evals/profiles/layers/lsb/skill.toml`（171 的正文） | 171 |
| E3 | 再加 `--layer evals/profiles/layers/lsb/docs-in-prompt.toml`（169） | 169 |
| E4 | 管理题规则：读 E1–E3 的管理题失败轨迹后写 | E3；另开工单 |
| E5 | 可选：v4-pro 先 1 题量单价；多候选投票看结果再定 | 人定 |

- 保留规则（decisions.md 放开的规矩）：开发集点估计变高、没有某类题明显变差就保留；最后用 Full 一次验证。
- 实验运行由主会话做（服务器上 `da-remote start`，从固定 worktree 跑）；工单 agent 不跑付费运行。
- 预算（第 4 项）：每步约 $9.5（实扣约 $0.012/trial × 810），E0–E4 约 $48，Full 600 × 3 约 $21，合计约 $70。总额 ¥500（主会话已定 1；"放开的规矩"里的 ¥300 作废）。用到 80% 停下报告；单步超估算 30% 停下报告。

## 放开与保留的规矩（只对 LSB 冲榜这条线）

放开（decisions.md）：
- ADR-0005：可以写 LSB 专用的通用 Skill；仍不写按题说明。
- ADR-0004：Lite 全部当开发集，逐题轨迹可读（落到一份新清单和按运行清单的 `da-remote pull`，见"主会话已定" 5）。
- ADR-0010：管理题可以写每道题自己的一次性数据库。
- 全量要先批准、只在里程碑跑：改成总预算内主会话自己安排运行。
- "显著"才算改进：改成上面的保留规则。
- 两道审查 + Codex PR 审查：只改 `evals/`、LSB 专用 Skill 和配置的工单只做一道审查（`eng:code-review`）；改 `src/` 的照旧。
- 快照守门：改了就重录，主会话看 diff。预计现有快照都不动；若 167 不得不改动 `livesqlbench-full.json`，工单 agent 停下交回，由主会话用录制命令重录（`tests/acceptance/product_config_support.py:20-31`）并看 diff（"主会话已定" 17）。
- 对齐会话和执行会话分开：对齐会话讨论完直接派工。

保留：
- 不用标准答案调 Skill，不写按题说明，不做单题专用工具。
- Full 只当测试集。
- 不改 DEB、DAB 的配置和共用 Skill（`skills/sql-workflow` 等）；它们的成绩不重跑。
- 跑分从固定 worktree 跑，不中途换代码版本。
- 密钥、服务器 IP、答案不进仓库。
- 所有工单不改 `tests/acceptance/`（AGENTS.md MUST NOT）。

## 快照

- LSB 的快照是 `tests/fixtures/product_config/snapshots/livesqlbench-full.json`，由 `tests/acceptance/product_config_support.py:763-780` `livesqlbench_entry` 驱动：它跑 `evals/harbor_agent.py` 的 `_query_command`（`:439-464`），任务文本是固定的 `LSB_TASK`，不读生成的任务。
- 所以会挪动 LSB 快照的只有：改 `evals/profiles/livesqlbench.toml` 或 `layers/full.toml`；改 `_query_command` / `_config_args`（`:398-408`）对 `full` 层的输出；`src/` 在默认配置下改了提示词、工具列表或 MCP 环境。生成器（`evals/livesqlbench.py`）的改动不挪快照。
- 按"主会话已定" 2，数据源条目在冲榜专用层 `lsb/sources.toml` 里，只在冲榜运行用 `--layer` 叠加；`--data-source-name` 也只在叠了这个层（或显式选项）时才传。所以现有 `SNAPSHOT_CASES`（基础配置 + `full` 层）的命令不变，LSB 快照应当不动；做不到条件传入时，工单停下交回，主会话重录 `livesqlbench-full.json` 并看 diff。DEB、DAB、jaffle 的快照不动。169、170 的新配置项默认关，不该挪任何快照。哪张工单挪了快照，就停下在 Comments 写明原因，主会话重录并看 diff；工单 agent 不重录（"主会话已定" 17）。

## 代码核对中发现的冲突（2026-11-29，文件:行）

下面几条是 decisions.md 的写法和现有代码或验收测试对不上的地方。主会话 2026-11-29 已逐条定了实现方式，见下一节。

1. **每道题的 `/app/.data-agent/config.toml` 不会被读，按库名写的 `[sources.<库名>]` 也对不上。** 评测入口总是给两个 `--config`（`evals/harbor_agent.py:398-408`）；给了 `--config` 时 `config_files` 只用这些文件，用户级和项目级的都不读（`src/data_agent/config.py:872-886`）。两条验收测试钉死了这一点：
   - `tests/acceptance/test_config_snapshot.py:144-158`：LSB 的 trial 正好两个 `--config`，第二个是 `profiles/layers/<层>.toml`，`version` 事件的 `config` 是层名；
   - `tests/acceptance/test_config_eval_isolation.py:1-16`：工作区里的项目级 `.data-agent/config.toml` 不影响评测入口。
   - 另外，系统提示词按数据源的名字找 `description` 和 `docs`（`src/data_agent/agent.py:2170-2183` `source_contexts`；`docs/setup.md:251`："只对按名字用的数据源生效"）。LSB 的命令只给 `--postgres-env LSB_DATABASE_URL`、不给 `--data-source-name`（`evals/harbor_agent.py:439-464`），这时数据源的名字就是变量名 `LSB_DATABASE_URL`（`agent.py:1409-1418` `data_source_name`）。按 `env` 找数据源（`src/data_agent/cli.py:327-338` `located_source`）只用于上限（`cli.py:340-351`），不给提示词。
2. **docs 目录在工作区里会被拒绝。** LSB 的工作区是 `/app`（`evals/harbor_agent.py:286`），资料挂在 `/app/db_assets`（`evals/livesqlbench.py:268-296` `compose`）。`check_docs_outside`（`src/data_agent/agent.py:3064-3078`）在任何沙箱下都会拒绝 docs 和工作区互相包含（调用在 `:3195`，在 `if sandbox == "docker"` 之前）。
3. **`[skills].dirs` 会替换内置 Skill。** Skill 工具关着（LSB 基础配置 `tool = false`，`evals/profiles/livesqlbench.toml`）时，`[skills].dirs` 只能有一个目录，它代替内置 `skills/`，`preload` 里的每个 Skill 都要在这个目录里（`src/data_agent/run_config.py:97-128`）。所以只放一个 LSB Skill 的目录会让 `sql-workflow`、`postgres-sql` 找不到，方言 Skill 的替换（`agent.py:1828-1852` `injected_skills`）也要在同一个目录里。
4. **Lite 全部当开发集和现有清单冲突。** `evals/manifest.json` 里 LSB 是 60 dev / 120 holdout；验收测试 `tests/acceptance/test_livesqlbench_split.py:115-125` 钉死了这个数。`da-remote pull` 对 ablate 运行只在每个 job 的题都在服务器 `evals/manifest.json` 的 `dev` 里时才取回 trial，否则只取汇总（`scripts/da-remote:705-713`、`:871-891`）。所以旧留出集 120 题、清单里没有的 90 道管理题，在一次运行里出现就整次只取汇总，读不到逐题轨迹；Full 的题号不在 `dev` 里，ablate 运行同样只取汇总（board 运行另一套规则，按 `holdout` 判断，`:719-757`，LSB 不用 board）。
5. **管理题现在被跳过。** `generate_tasks` 只为 `Query` 写任务（`evals/livesqlbench.py:151-152`、`:360-411`），验收测试 `tests/acceptance/test_livesqlbench_tasks.py:59-68` 钉死了"管理题没有任务"；划分也只算查询题（`:459-487`）。168 只能加可选参数，默认行为不变。
6. **上游的测试用例要 psycopg2。** 上游在 `exec` 里给测试用例一个 psycopg2 连接和一组辅助函数（`evaluation/src/evaluation.py:56-116`；`db_utils.py:4-6` import psycopg2）；我们的验证脚本用 psycopg 3（`evals/livesqlbench_images/Dockerfile.main:12`）。换镜像里的包会改 `image_version`（`evals/livesqlbench.py:122-128`），所有库镜像都要重建、任务都要重新生成。
7. **写库角色只有一个超级用户。** `lsb_writer` 是 SUPERUSER，只在验证阶段经 `[verifier.env]` 给出（`evals/livesqlbench_images/bootstrap-db-image.sh:52`，`evals/livesqlbench.py:244-248`）；agent 的只读角色设了 `default_transaction_read_only`（`bootstrap-db-image.sh:53-54`）。试运行工具要另一个角色；在镜像里加角色同样改 `image_version`。

## 主会话已定（2026-11-29，"不改意图、只换实现"）

1. **预算**：总额 ¥500（decisions.md 第 4 项晚于"放开的规矩"里的 ¥300，以第 4 项为准）；¥300 作废。
2. **数据源条目放冲榜专用层**（冲突 1；2026-11-29 第二次修改，取代"放基础配置"）：不写每题的项目级配置，也不放进基础配置。新建 `evals/profiles/layers/lsb/sources.toml`，写 `[sources.<固定名，如 database>]`：`kind = "postgres"`、`env = "LSB_DATABASE_URL"`、`docs = "/lsb_docs"`（绝对路径，第 3 条的挂载点）；`description` 写一句通用说明或不写（各库差异靠 docs）。只在冲榜运行时用 `--layer` 叠加，所以第三个 `--config` 只在这类运行出现；现有 `SNAPSHOT_CASES`（基础配置 + `full` 层）不受影响，`test_config_snapshot.py:155` 和隔离测试都不动。`_query_command`（`evals/harbor_agent.py:439-464`）只在叠了这个层（或显式选项）时才加 `--data-source-name <固定名>`（它和 `--postgres-env` 可以一起给，`src/data_agent/cli.py:455-458`），这样现有 LSB 快照也不动；做不到条件传入就停下交回，主会话重录 `livesqlbench-full.json` 并看 diff（第 17 条）。不用"装包时替换链接"的绕法。叠加顺序：基础配置 → 命名层（`full`/`no-verifiers`）→ `--layer` 的文件（167 Context 2）。按第 2 项的意图：数据源用产品的 `[sources.*]` 声明。归 167。
3. **docs 挂载**（冲突 2）：`compose` 把 `db_assets` 再只读挂一份到 `/app` 外的 `/lsb_docs`，`/app/db_assets` 和任务说明不变；只改生成器的 `compose`（`evals/livesqlbench.py:268-296`），镜像 tag 不变，任务要重新生成。归 167。
4. **LSB Skill 目录**（冲突 3）：`evals/profiles/livesqlbench/skills/` 下放 LSB 规则 Skill，用链接引用共用的 `sql-workflow`、`postgres-sql`（方言替换要用的其他方言 Skill 一样）。链接只做到文件一级，见第 15 条。
5. **开发集口径**（冲突 4）：新建一份 LSB 冲榜清单（Lite 270 全部 `dev`，Full 600 全部 `holdout`）；`da-remote pull` 按运行自己的清单判断；旧 `evals/manifest.json` 和钉它的验收测试不动。归 167（Authority 含 `scripts/da-remote` 里 `pull` 的 ablate 一段、`evals/report.py` 的 `check_dev_list`，第 13 条）；题号的分工见第 14 条。
6. **写库角色**：新建非超级用户角色，只对本题的库有写权限，不用 `lsb_writer`。归 170。改镜像会让所有镜像重建；168 也改镜像（加 psycopg2，第 18 条），各自合入后由主会话各重建一次。
7. **写库凭据隔离**（人 2026-11-29 定）：`--sandbox local` 下沙箱命令可能从 `/proc` 读到同容器进程的环境变量（`src/data_agent/sandbox.py:224-234` 只管环境变量），所以写库凭据（URL、口令）不进主容器的任何地方。机制已定（人 2026-11-29）：SECURITY DEFINER 函数，计数推翻前提就改服务容器，见第 19 条。
8. **驱动**（冲突 6）、**10 导出细节**、**12 分类报分**：由各工单（168、172、168）定，记进 Comments。驱动和分类报分的做法已由第 18 条定；导出的几处由第 22 条定。
9. **168 改 `scripts/da-remote`**：可以改 LiveSQLBench 的那几段（准备 Full 的数据、dump、镜像、题目）。
11. **Full 的公开数据**：审查 2026-11-29 已查到（168 开工时用 HF API 再核对，见第 18 条）：HF 数据集 `birdsql/livesqlbench-base-full-v1`（上游 `README.md:41`、`:88`），dump 的 Google Drive id `1V9SFIWebi27JtaDUAScG1xE9ELbYcWLR`（`README.md:172`），244 张表、2011 列（`README.md:208-213`）；revision 由审查从 HF API 查到 `e33469b1d1134dac377deda2643c0bda945cdfc9`（主会话没有复核）；`evals/livesqlbench_images/init-db.sh:15-36` 的 22 个 `*_template` 和 Full 的 22 个库一致（审查对照 HF 文件列表）。答案文件由人放到服务器，位置照 Lite（`../da-benchmarks/` 下，Lite 是 `livesqlbench-answers.jsonl`，`scripts/da-remote:132`），文件名由 168 约定一个，写进交接。

## 主会话已定（2026-11-29，第三次：审查之后）

四份审查（167、168、169-170、171-172）的结论，主会话定。主会话抽查过的代码事实在各条里写明"核实"；其余文件:行是审查所述，工单 agent 开工时以代码为准。工单正文已照改。

13. **冲榜清单放行 `check_dev_list`**（167 审查 B1）：冲榜清单路径固定为 `evals/lsb-leaderboard.json`。`evals/report.py` 的 `check_dev_list`（`:418-434`）按清单**内容**放行，不按传入的路径：这份提交过的清单 `dev` 里的 `lsb-` 题号不再对 `evals/manifest.json` 的 `holdout` 检查；它的 `holdout`（Full）对任何 dev 列表都查；非 `lsb-` 题号照旧。原因：`ablate` 的 dev 报告用临时 `tasks.json`（`evals/ablate.py:849-856`），再经 `report`（`report.py:625`）和 `diverge`（`diverge.py:161`）检查；只按路径放行会在 810 个 trial 跑完后才被拒。归 167。
14. **清单题号的分工**：167 建清单，`dev` 先放仓库里已有的 180 道查询题题号（`evals/manifest.json` 的 60 + 120），`holdout` 为空；168 把 90 道管理题题号补进 `dev`（Lite 管理题生成后）、Full 600 题号补进 `holdout`（Full 数据到手后）。167 的测试只要求 `dev` 的前 32 个字符互不相同。
15. **LSB Skill 目录用文件级链接**（167 审查 B2，取代第 4 条的"目录链接"）：`evals/profiles/livesqlbench/skills/` 下共用的 `sql-workflow`、`postgres-sql` 和其他方言 Skill 各是一个**实体目录**，目录里每个文件是一个指向 `skills/<同名>/<文件>` 的文件符号链接。原因：`skill_version`（`src/data_agent/agent.py:1710-1723`）用 `rglob`，Python 3.12 不进入链接的目录，宿主算出的版本会和 wheel（hatchling 展开链接）里的不同，续跑被 `check_conditions` 拒绝。167 加测试：宿主和 wheel 解包后的 `skill_version` 相等；共用 Skill 每个文件都有对应链接。
16. **层文件名、运行记录、传给 Harbor 的格式**（167 审查 S1、S3、S6）：`--layer` 的文件名（stem）不得和 `LAYER_NAMES` 或彼此重名（退出 2），因为叠了层的运行 `version` 事件的 `config` 是最后一个层文件名（`src/data_agent/config.py:827-830`）；运行记录记下 `layers` 和 `manifest`，`docs/setup.md` 写明标签规则。层以一个 `--ak layers=<JSON 列表>` 传给 Harbor（Harbor 的 `parse_kwargs` 按 JSON 解析，重复的 `--ak` 会覆盖）。`pull` 只改 ablate 一段，board 一段不动。
17. **快照只由主会话重录**：任何工单 agent 都不重录快照（`tests/acceptance/product_config_support.py:20-31` 的说明）；需要重录时工单停下交回，主会话重录并看 diff。
18. **168 的实现方式**（168 审查 B1–B5，取代第 8 条里驱动、分类报分两项"由工单定"）：
    - 统计做成 `python -m evals livesqlbench-parity stats` 一步，复用对拍脚本起库容器的做法；`da-remote start` 对 `livesqlbench-parity` 已经给写库凭据（`scripts/da-remote:581-588`），不改 `start`。每条语句前 `SAVEPOINT`，出错回到 savepoint 后继续。
    - 驱动：管理题的测试用例照上游用 psycopg2，`Dockerfile.main` 现在就加 `psycopg2-binary==2.9.9`（上游 `LiveSQLBench-CLI/adapters/livesqlbench/template/environment/requirements.txt:1`）；查询题判分仍用 psycopg 3。改镜像会让所有镜像重建（和 170 的镜像改动各自合入后由主会话各重建一次）。
    - 类别：验证脚本把公开字段 `category` 写进 `diagnostics.json`，`evals/report.py` 照 `no_gold_answer`（`:408-415`）的做法读；读不到时按题号里的 `_M_` 兜底并报兜底数。不加 `--tasks-dir`，不改 `evals/__main__.py`。172 用同一个读法。
    - 数据变体：`evals/livesqlbench_server.py` 加 `lite`/`full` 两个变体，各有自己的 HF id、revision、dump 文件 id、期望表数列数和 ROOT（Full 用 `../da-benchmarks/livesqlbench-full`）。
    - `task.toml`：查询题逐字节不变（`task_type = "query"`）；管理题 `task_type = "management"`，不加新键。
19. **170 的隔离机制：已定（人 2026-11-29）用 SECURITY DEFINER 函数，170 Context 6 的计数推翻其前提就改用服务容器；规则文字也已定，AGENTS.md、ADR-0010 已改（`19f55f6`）。下面是定之前的分析。**（169-170 审查 B5）。人定的是要求（decisions.md 补记：凭据和 agent、沙箱隔离，不接受 `/proc` 可读的方案）；机制有两个：单独的服务容器、数据库里的 SECURITY DEFINER 函数。**主会话推荐 SECURITY DEFINER**：属主角色 `NOLOGIN`，根本没有可泄漏的口令，改动面小；代价是函数里以属主身份执行（不能 `SET ROLE`、不能调用自己提交的存储过程）。推荐依赖两个未核实的前提：表属于同一个非超级用户角色（大概率 `root`，`bootstrap-db-image.sh:55`，`未确认`）；Lite 管理题 `sol_sql` 不需要事务控制、不依赖 `current_user`。170 工单把两种做法的 Authority 和 Context 都写好，定了哪种就删另一种；不管哪种，写库凭据都不进主容器。170 `Status: needs-info`，定了再改 `ready-for-agent`。另一个待人定的点：AGENTS.md 的 MUST"对数据源的写只走 `dbt_execute`"和 ADR-0010 第 3 条，产品多了一条只回滚的写路径后怎么写（170 不改这两个文件）。
20. **169 的系统提示词长度**（169-170 审查 S1）：SDK 用 `--system-prompt <字符串>` 传系统提示词，走 argv，Linux 单个参数最多 131072 字节。已核实安装的 `claude_agent_sdk` 0.2.187 有 `SystemPromptFile`（`types.py:81`，`_internal/transport/subprocess_cli.py:530-532` 传 `--system-prompt-file`），CLI 认不认 `--system-prompt-file` `未确认`（自带 CLI 2.1.330 的 `--help` 只在 `--bare` 的说明里提到 `--system-prompt[-file]`），169 先实测。所以：docs 全文真的放进提示词时，系统提示词写成文件、用 `SystemPromptFile` 传；CLI 不认时退回总长度守门（超过安全值就只写路径）；其他情况照旧是字符串（验收的截停接缝 `system_prompt_of` 要求字符串，`tests/acceptance/product_config_support.py:324-327`；快照也记字符串）。
21. **171 的 Skill 和提醒**（171 审查 S1–S4）：P0 的每条规则都写进 LSB Skill，不靠共用 Skill（重复的也写成一行）；和共用 Skill 冲突的是 `skills/postgres-sql/SKILL.md` 的 `COALESCE(SUM(col), 0)`（`:19`）和 `NULLS LAST`（`:23`），写明"本类任务以这里为准"；两参数 `ROUND`（`:15`）和 P0 一致，是重复不是冲突；`RANK()` 不算冲突（`../livesqlbench/spec.md` D4 补充已撤回）。加一条 P0 有证据的规则：算"距今多少天、多少年、年龄"时用当前日期作锚点，整年用 `EXTRACT(YEAR FROM AGE(CURRENT_DATE, d))`（P0 里 5 条 medium/high 的 `general_rule`，对应类别"年龄按整年 4（4）"，`runs/lsb-p0/`）；只限这一类，"过去 N 个月"这类窗口不写（P0 只有 low 的相反说法）。Skill 写明只管答案是 SELECT 结果的任务（管理题规则留给 E4）。提醒先做成层里 `answer_rule` 末尾的一句静态话，E2 看效果，不够再另开 `src/` 工单。
22. **172 的导出**（171-172 审查 S1–S9）：scrub 之后逐行核对 `pred_sqls` 和源 `agent/pred.json` 完全相同，不同就失败（只报行数）；只能整次选（每一次是各题的第 i 个 trial），不按题挑；如果 Full 开跑时答案还没到（算不出分），就交第 1 次（开跑前就这么定，不看分）；输出用 gzip（`.jsonl.gz`）；`scripts/da-remote` 加一个子命令，只把提交文件取回本机，不取答案、不取逐题分，不打印内容，谁都不用 `scp`。
23. **合并顺序和层**：169、170 都改 `src/data_agent/config.py` 的 `SOURCE` 和 `docs/setup.md` 的 `[sources]` 段，后合入的那张先合 main 再审查。169、170 的层不写 `[prompts]`（会整段替换 171 的 `answer_rule`）。
24. **真实运行和服务器检查归主会话**：工单 agent 不调模型（Spend cap $0，也拿不到模型环境）。169、170 的真实运行、170 的服务器检查（表属主、权限与语句计数、隔离检查）由主会话做，工单 agent 给出命令。
