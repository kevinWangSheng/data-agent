# LiveSQLBench 冲榜：Base-Full v1

日期：2026-11-29。决定全部来自 `../livesqlbench/decisions.md`（人 2026-11-29 确认，是唯一依据）；本 spec 只做摘要、排工单，并记下主会话 2026-11-29 对实现方式的决定（"主会话已定"一节）。历史背景见 `../livesqlbench/spec.md`。本 spec 里的代码事实都对照过 2026-11-29 的 main（文件:行）；没对照的标 `未确认`。

## 目标

- 在 LiveSQLBench 官网榜单 Base-Full v1（600 题：411 查询、189 管理）上交一次成绩。只用 DeepSeek 模型。
- 开发集：Base-Lite 全部 270 题（180 查询、90 管理；答案和测试用例已在服务器）。逐题轨迹可读。
- 测试集：Base-Full 600 题。只跑定稿配置、只看汇总分（查询、管理、合计）。
- Full 和 Lite 没有相同的题、库名也都不同（decisions.md "前提"）。Full 的答案人已发邮件申请。

## 已定的五项（摘要，原文见 `../livesqlbench/decisions.md`）

1. **提分方向**：decisions.md 没有单独的"第 1 项定"，只有 P0 结果（旧留出集 120 题的失败归类和子 agent 提的通用规则）。P0 的规则交给工单 171 的 Skill。
2. **一份 LSB 配置的四层**：基础配置 `evals/profiles/livesqlbench.toml`（模型、轮数上限、答案格式、不联网、`no-verifiers`）；每道题的项目级配置 `/app/.data-agent/config.toml`（题目生成器写：`[sources.<库名>]` 的连接、一句话说明、`docs = "/app/db_assets"`）；LSB 专用 Skill 放 `evals/profiles/livesqlbench/skills/`，用 `[skills].dirs` 引用，预加载，60 行内，交答案前再提醒；变体层 `evals/profiles/layers/lsb/*.toml`，`ablate` 接受任意层文件、可叠加。这一项的第 2、3 层和现有代码、验收测试有冲突（下文"冲突" 1–3），主会话照"不改意图、只换实现"改了实现方式（第 2 层改成冲榜专用层 `lsb/sources.toml`），见"主会话已定" 2–4。资料进提示词做成产品功能（默认关，docs 目录总大小在上限内全文进系统提示词，默认上限 100 KB），之后删掉 139 的 `--inline-assets`。新配置项默认关，DEB、DAB 快照不变。
3. **管理题**：生成器加入管理题（Lite 90、Full 189），要的是一组修改语句，写进 `pred.json`；判分照上游 `template/tests/evaluator.py` 跑测试用例，照工单 136 对拍；agent 用"试运行写操作"工具（事务里执行再回滚，产品功能，默认关，LSB 打开，写库凭据只在工具服务器里）；不能放进事务的语句直接告诉 agent 无法预览，第一步先统计这类语句的比例；管理题的 Skill 规则等 Lite 跑一轮、读失败轨迹后再写；报分分查询、管理、合计。
4. **实验顺序和预算**：见下文"实验"。
5. **Full 的跑法和提交**：Full 600 × 3 跑一次，定稿配置、固定 worktree、只看汇总分；交 3 次里最好的一次，邮件和 README 写 3 次的平均、波动和每次分数；导出脚本（工单 172）生成提交 JSONL，导出前用 `evals/scrub.py` 遮密钥和服务器地址；邮件由人发，主会话起草；verified 以后再申请；Full 的数据准备并进工单 168。

## 工单

| 工单 | 内容 | 改哪里 | 审查 | 依赖 |
|---|---|---|---|---|
| 167（A） | `ablate` 叠加任意层文件；LSB 冲榜专用的数据源层 `lsb/sources.toml`；LSB Skill 目录（占位 Skill）；LSB 冲榜清单和按运行清单的 `pull`；现有快照不动 | `evals/`（加 `scripts/da-remote` 的 `pull`） | 一道（`eng:code-review`） | 无 |
| 168（B） | 管理题生成与判分、对拍脚本、分类报分；Full 的数据准备；不能进事务语句的统计脚本 | `evals/`（加 `scripts/da-remote` 的 LSB 几段） | 一道 | 无；Full 的题号写进 167 的清单 |
| 169（C） | `docs_in_prompt`；删掉 139 的内联任务 | `src/`、`evals/` | 两道（`da-review` + `eng:code-review`）+ Codex PR | 167、168 合入后开工（改同一批函数） |
| 170（D） | 试运行写操作工具；LSB 任务给工具服务器一个可写连接 | `src/`、`evals/` | 两道 + Codex PR | 168 |
| 171（E） | LSB Skill 正文（P0 规则）和交答案前的提醒 | LSB Skill 与层文件 | 一道 | 167 |
| 172（F） | 提交 JSONL 导出 | `evals/` | 一道 | 168 |

顺序（decisions.md 第 4 项）：167、168 并行；再 169、170；171 等 167。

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
- 快照守门：改了就重录，主会话看 diff。预计现有快照都不动；若 167 不得不改动 `livesqlbench-full.json`，用录制命令重录（`tests/acceptance/product_config_support.py:20-31`），diff 交主会话看。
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
- 按"主会话已定" 2，数据源条目在冲榜专用层 `lsb/sources.toml` 里，只在冲榜运行用 `--layer` 叠加；`--data-source-name` 也只在叠了这个层（或显式选项）时才传。所以现有 `SNAPSHOT_CASES`（基础配置 + `full` 层）的命令不变，LSB 快照应当不动；做不到条件传入时，照常重录 `livesqlbench-full.json` 并交主会话看 diff。DEB、DAB、jaffle 的快照不动。169、170 的新配置项默认关，不该挪任何快照。哪张工单挪了快照，就在 Comments 写明原因，主会话重录并看 diff。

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
2. **数据源条目放冲榜专用层**（冲突 1；2026-11-29 第二次修改，取代"放基础配置"）：不写每题的项目级配置，也不放进基础配置。新建 `evals/profiles/layers/lsb/sources.toml`，写 `[sources.<固定名，如 database>]`：`kind = "postgres"`、`env = "LSB_DATABASE_URL"`、`docs = "/lsb_docs"`（绝对路径，第 3 条的挂载点）；`description` 写一句通用说明或不写（各库差异靠 docs）。只在冲榜运行时用 `--layer` 叠加，所以第三个 `--config` 只在这类运行出现；现有 `SNAPSHOT_CASES`（基础配置 + `full` 层）不受影响，`test_config_snapshot.py:155` 和隔离测试都不动。`_query_command`（`evals/harbor_agent.py:439-464`）只在叠了这个层（或显式选项）时才加 `--data-source-name <固定名>`（它和 `--postgres-env` 可以一起给，`src/data_agent/cli.py:455-458`），这样现有 LSB 快照也不动；做不到条件传入就照常重录 `livesqlbench-full.json` 交主会话看 diff。不用"装包时替换链接"的绕法。叠加顺序：基础配置 → 命名层（`full`/`no-verifiers`）→ `--layer` 的文件（167 Context 2）。按第 2 项的意图：数据源用产品的 `[sources.*]` 声明。归 167。
3. **docs 挂载**（冲突 2）：`compose` 把 `db_assets` 再只读挂一份到 `/app` 外的 `/lsb_docs`，`/app/db_assets` 和任务说明不变；只改生成器的 `compose`（`evals/livesqlbench.py:268-296`），镜像 tag 不变，任务要重新生成。归 167。
4. **LSB Skill 目录**（冲突 3）：`evals/profiles/livesqlbench/skills/` 下放 LSB 规则 Skill，用链接引用共用的 `sql-workflow`、`postgres-sql`（方言替换要用的其他方言 Skill 一样）。167 先测 wheel 构建后链接内容还在，不在就停下交回。
5. **开发集口径**（冲突 4）：新建一份 LSB 冲榜清单（Lite 270 全部 `dev`，Full 600 全部 `holdout`）；`da-remote pull` 按运行自己的清单判断；旧 `evals/manifest.json` 和钉它的验收测试不动。归 167（Authority 含 `scripts/da-remote` 里 `pull` 的相关段）；Full 的题号由 168 在 Full 数据到手后补进这份清单。
6. **写库角色**：新建非超级用户角色，只对本题的库有写权限，不用 `lsb_writer`。归 170。改镜像会让所有镜像重建；168 若也改镜像（第 8 条），各自合入后由主会话各重建一次。
7. **`/proc` 暴露**：`--sandbox local` 下沙箱命令可能从 `/proc` 读到写库 URL（`src/data_agent/sandbox.py:224-234` 只管环境变量）。接受，记为已知限制。理由：评测容器和库都是一次性的，判分从模板复制新库，agent 直接写库不影响判分；产品里这个功能默认关，Docker 沙箱下凭据只在工具服务器。170 在 Comments 写明是否实测到。
8. **驱动**（冲突 6）、**10 导出细节**、**12 分类报分**：由各工单（168、172、168）定，记进 Comments。
9. **168 改 `scripts/da-remote`**：可以改 LiveSQLBench 的那几段（准备 Full 的数据、dump、镜像、题目）。
11. **Full 的公开数据**：HF 数据集 id、revision、dump 地址由 168 第一步查证（取证笔记只写了 22 个库、600 题，`docs/research/2026-11-23-livesqlbench.md:39`；`evals/livesqlbench_images/init-db.sh:15-36` 已有 22 个 `*_template` 的表顺序，推断是 Full 的库，`未确认`）。答案文件由人放到服务器，位置照 Lite（`../da-benchmarks/` 下，Lite 是 `livesqlbench-answers.jsonl`，`scripts/da-remote:132`），文件名由 168 约定一个，写进交接。
