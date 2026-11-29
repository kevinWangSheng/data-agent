# 167 — LSB 冲榜：`ablate` 叠加层文件、冲榜专用的数据源层、LSB Skill 目录、冲榜清单（spec A）

Status: done
Blocked by: —
Spec: ../spec.md
Claimed by: claude (worktree 167-ablate-layers)
Branch: worktree-167-ablate-layers

## Goal

`ablate` 能在命名配置之上再叠任意几个 `evals/profiles/` 下的层文件；冲榜专用层 `lsb/sources.toml` 用产品的 `[sources.*]` 声明数据源（连接、通用说明、docs 目录），叠了它的运行，每道题的系统提示词写出它；有一个 LSB Skill 层，把 `evals/profiles/livesqlbench/skills/` 预加载进来（Skill 正文是占位，由 171 写）；有一份 LSB 冲榜清单 `evals/lsb-leaderboard.json`（本工单放 Lite 180 道查询题进 `dev`；管理题 90 道和 Full 600 道由 168 补），`check_dev_list` 按这份清单的内容放行旧留出的 Lite 题，`da-remote pull` 的 ablate 一段按运行自己的清单判断。现有的 `--config` 用法不变；所有现有快照不变（做不到时停下交回，主会话重录）。实现方式是主会话 2026-11-29 定的（spec "主会话已定" 2–5、13–17）。

## Authority

- May edit：
  - `evals/ablate.py`：加 `--layer`（可重复）；`add_parser`（`:192-254`）、`run`（`:947` 起）只为 `--layer` 和清单的接线；`harbor_run_args`（`:532-551`）把层传给 Harbor；`conditions`（`:374-381`，连同它的 docstring）、`check_conditions`（`:384-411`）、`configs_sha256`（`:462-472`）、`check_request`（`:414-459`）、`make_record`（`:692-707`）把层和清单算进去；
  - `evals/harbor_agent.py`：`DataAgentOptions`（`:243-273`）加层的 kwarg（一个 JSON 列表，Context 3），`_config_args`（`:398-408`）拼出层的 `--config`；`_query_command`（`:439-464`）在叠了数据源层时加 `--data-source-name <固定名>`（spec "主会话已定" 2）；
  - `evals/livesqlbench.py`：只限 `compose`（`:268-296`），把资料再只读挂一份到 `/app` 外（spec "主会话已定" 3）；
  - 新建 LSB 冲榜清单 `evals/lsb-leaderboard.json`（路径固定，`check_dev_list` 认它）：`dev` 放仓库里已有的 180 道查询题题号（`evals/manifest.json` 的 `dev` + `holdout`），`holdout` 为空；管理题 90 道进 `dev`、Full 600 道进 `holdout` 都由 168 补（spec "主会话已定" 14）；
  - `evals/report.py`：只限 `check_dev_list`（`:418-434`），按清单内容放行（Context 7、spec "主会话已定" 13），可加一个冲榜清单路径常量；`tests/test_eval_improve.py`、`tests/test_lsb_single_shot.py` 按需跟着改；
  - `scripts/da-remote`：只限 `pull` 里 ablate 的判断（`:705-718` 说明里 ablate 那几行、`:760-812` 的 ablate 一段），改成按运行自己的清单；board 一段（`:719-759` 的说明与判断、`:818` 起的 board 分支）不动；
  - 新建 `evals/profiles/layers/lsb/sources.toml`、`evals/profiles/layers/lsb/skill.toml`、`evals/profiles/livesqlbench/skills/`（占位 Skill；共用 Skill 各一个实体目录、每个文件一个文件符号链接，spec "主会话已定" 15）；
  - `tests/`（除 `tests/acceptance/`）；`docs/setup.md`（`ablate --layer` 和 LSB 层的用法）。
- Must not edit：
  - `src/`（含 `src/data_agent/run_config.py` 的 `profile_files`、`LAYER_NAMES`：要改才做得到就停下）；
  - `skills/`（共用 Skill，decisions.md "保留的规矩"）；
  - `evals/profiles/data-eng-bench.toml`、`evals/profiles/dab.toml`、`evals/profiles/layers/*.toml`（现有六个层）；
  - `evals/livesqlbench_images/`（镜像 tag 是这个目录的摘要，`evals/livesqlbench.py:122-128`）；
  - `evals/profiles/livesqlbench.toml`（基础配置不动）；
  - `tests/acceptance/`、所有快照文件（重录只由主会话做，spec "主会话已定" 17）、`evals/manifest.json`、`evals/livesqlbench_databases.json`、`scripts/da-remote` 里 `pull` ablate 一段以外的部分、`evals/report.py` 里 `check_dev_list` 以外的部分、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none。改了的 `pull` 由主会话在服务器上用一次 dev 运行验证。
- Spend cap：$0。

## Context

1. **现在的配置怎么进一次 trial。** `ablate` 的 `--config` 只收六个名字（`evals/ablate.py:123` `CONFIGS`，`:216-218`），以 `--ak run_config=<名字>` 传给 Harbor（`:540`）。`DataAgentOptions._known_config` 只认 `LAYER_NAMES`（`evals/harbor_agent.py:268-273`），`LAYER_NAMES` 只扫 `layers/*.toml` 一层（`src/data_agent/run_config.py:32-34`），所以 `layers/lsb/` 下的文件不是名字。`_config_args` 用 `profile_files` 拼出两个 `--config`：容器里的 `/installed-agent/profiles/<benchmark>.toml` 和层文件（`evals/harbor_agent.py:398-408`；`profiles` 是 wheel 里 `data_agent/evals/profiles` 的链接，`:280-284`、`:365-367`；wheel 由 `pyproject.toml:70-75` force-include `evals/profiles`）。所以层文件必须在 `evals/profiles/` 下，容器里才看得到。
2. **两条验收测试不能破**（spec "冲突" 1）：命名配置的 trial 正好两个 `--config`，第二个是 `profiles/layers/<层>.toml`，`version` 事件的 `config` 是层名（`tests/acceptance/test_config_snapshot.py:144-158`）；评测入口不读工作区的 `.data-agent/config.toml`（`tests/acceptance/test_config_eval_isolation.py:1-16`）。所以：
   - 不给 `--layer` 时，命令和今天逐字相同；
   - 给了 `--layer` 时，顺序是基础配置 → 命名配置的层文件（`full`/`no-verifiers` 等）→ `--layer` 的文件，按给出的顺序（主会话定）。job 名、报告名仍是命名配置（`--job-name`，`evals/ablate.py:539`），E0–E4 的 `--out` 区分各步。注意：`from_effective` 用最后一个文件命名这次运行（`src/data_agent/run_config.py:97-104`，`src/data_agent/config.py:827-830` `name()` 取最后一个文件的 stem），所以叠了层的运行，`version` 事件的 `config` 是最后一个层文件的名字（如 `sources`），不再是命名配置。已查清（审查 2026-11-29）：没有地方把它当 job 名用；`report` 合并（`evals/report.py:274-301`）、`run_contract`（`:543`）、`compare`、`diverge`、`readiness`、`ablate` 的表都用 job 名或只要求同一值，E0–E3 不受影响；`select`（`evals/selection.py:152-154`）要求各报告最后一层不同、`export`（`evals/export.py:466-484`）按它分组，只是标签变成层文件名。所以：`--layer` 的文件名（stem）不得与 `LAYER_NAMES` 或彼此重名（退出 2）；`docs/setup.md` 写明"叠了层的运行，`version` 事件和报告的 `run.config` 是最后一个层文件名，配置名看 job 名和运行记录的 `layers`"。`full-old-skill` 设了 `[skills].dirs`，和 `lsb/skill.toml` 一起用时拒绝这个组合并报错。例外：同一 OUT 里不同命名配置的 job 叠层后 `version.config` 相同，`report` 能把它们误合并（以前会拒绝）；`select` 拒绝同一 OUT 的两个命名配置。E0–E3 每步一个命名配置、各自 `--out`，不受影响；写进 `docs/setup.md`。
3. **`ablate` 里要跟着改的地方**：
   - `conditions` 现在用 `DEFAULT_BENCHMARK`（data-eng-bench）的基础配置算 `skill_version`（`evals/ablate.py:374-381`）。LSB 有了自己的 Skill 目录后，续跑时 `check_conditions`（`:384-411`）会把 LSB trial 记下的 `skill_version` 当成不一致。改成按 `args.benchmark` 的基础配置加本次的层算；`conditions`、`check_conditions` 多带 benchmark 和层，新参数 keyword-only、带默认值（`benchmark=DEFAULT_BENCHMARK, layers=()`），默认时结果和今天相同；`evals/board.py`（`:229`、`:271`、`:698` 调这些函数）不改；共用的函数（`smoke` 等）不读 `args.layer`，层从参数传入；`conditions` 的 docstring（`:375-376`"Skill 目录取层文件的，不管哪个基础配置"）同步改。
   - `configs_sha256`（`:462-472`）只算 `LAYER_NAMES`；给了 `--layer` 时把这些文件也算进去，同一个 `--out` 换了层文件内容要被拒绝（`check_request`，`:414-459`）。不给时哈希和今天相同（已有 `--out` 能续跑）。
   - `make_record`（`:692-707`）记下 `layers`（层文件相对 `evals/profiles/` 的路径，按顺序）和 `manifest`（清单相对仓库根的路径）。
   - `--layer` 的路径要在 `evals/profiles/` 下、是文件、以 `.toml` 结尾，文件名不和 `LAYER_NAMES` 或别的 `--layer` 重名；否则退出 2。
   - 层传给 Harbor：一个 `--ak layers=<JSON 列表>`（Harbor 的 `parse_kwargs` 按 JSON 解析，`.venv/.../harbor/cli/utils.py:114-127`；重复的 `--ak` 会被后一个覆盖），列表项是相对 `evals/profiles/` 的路径；`DataAgentOptions` 校验每项在 `PROFILES_DIR` 下、是 `.toml`、存在，同 `_known_config`（`evals/harbor_agent.py:268-273`），这样 Harbor 一侧拿到坏值也失败。
4. **冲榜专用的数据源层**（spec "主会话已定" 2、3）：
   - 新建 `evals/profiles/layers/lsb/sources.toml`：`[sources.<固定名，如 database>]`，`kind = "postgres"`、`env = "LSB_DATABASE_URL"`（`evals/livesqlbench.py:107` `DATABASE_URL_ENV`）、`docs = "/lsb_docs"`（绝对路径）；`description` 写一句通用说明或不写（各库差异靠 docs）。固定名记进 Comments，169、170 的层要用它。基础配置 `evals/profiles/livesqlbench.toml` 不动。
   - 只在冲榜运行用 `--layer` 叠加，所以第三个 `--config` 只在这类运行出现；现有 `SNAPSHOT_CASES`（基础配置 + `full` 层）不受影响，`tests/acceptance/test_config_snapshot.py:155` 和隔离测试都不动。
   - 系统提示词按数据源名找 `description` 和 `docs`（`src/data_agent/agent.py:2170-2183` `source_contexts`）。今天 LSB 的命令只给 `--postgres-env`，数据源名是变量名 `LSB_DATABASE_URL`（`agent.py:1409-1418`），找不到这一节。所以 `_query_command` 加 `--data-source-name <固定名>`（`src/data_agent/cli.py:941`、`:1190`：和 `--postgres-env` 一起给时作数据源名；`:455-458` 只拒绝不带 `--duckdb`/`--postgres-env` 的情形；`:671-676` 的 `chat.sources` 策略不能关掉这个名字，截停测试会覆盖），**只在叠了这个层时才传**：harbor_agent 读叠加的层文件，层里有 `[sources.*]` 时取它的名字。这样现有 LSB 快照不动；做不到条件传入就停下交回（Stop conditions），由主会话重录。
   - 系统提示词的 `## Data sources` 一节写出名字、说明和 `Docs: <路径>`（`agent.py:2195-2215`）。
   - `docs` 和工作区 `/app` 不能互相包含（`agent.py:3064-3078`，`:3195` 对任何沙箱都查）。所以 `compose` 把 `./db_assets` 再只读挂到 `/lsb_docs`；`/app/db_assets` 和任务说明不变，镜像 tag 不变，任务要重新生成。
   - `data-agent run` 开跑前查每个 docs 都是目录，不是就退出 2（`src/data_agent/cli.py:1170-1174`，`src/data_agent/config.py:1119-1141`）。这个层只在冲榜运行（容器里有 `/lsb_docs`）用，所以宿主上的验收测试不受影响；本工单的测试用临时目录代替 `/lsb_docs`，并测 docs 路径不存在时报错清楚（点名配置文件、键和缺的目录）。
5. **Skill 层**（spec "主会话已定" 4）：
   - `layers/lsb/skill.toml`：`[skills] dirs = ["../../livesqlbench/skills"]`（路径从层文件所在目录算，同 `layers/full-old-skill.toml`），`tool = false`，`preload = ["sql-workflow", "postgres-sql", "livesqlbench"]`（LSB Skill 的名字可另取，记进 Comments）。
   - `tool = false` 时这个目录代替内置 `skills/`，`preload` 的每个 Skill 都要在里面（`src/data_agent/run_config.py:97-128`）；方言替换也在这个目录里找（`agent.py:1828-1852`）。所以目录里放 LSB Skill；共用的 `sql-workflow`、`postgres-sql` 和其他方言 Skill 各建一个**实体目录**，目录里每个文件是指向 `skills/<同名>/<文件>` 的**文件**符号链接（spec "主会话已定" 15）。不用目录链接：`skill_version`（`src/data_agent/agent.py:1710-1723`）用 `rglob`，Python 3.12 不进入链接的目录（审查实测：目录链接时宿主算出的是空输入的哈希），宿主算出的版本会和 wheel（hatchling 会展开链接）里的不同，`check_conditions`（`evals/ablate.py:401-411`）会拒绝续跑。
   - 要实测：`uv build --wheel` 后 wheel 里这些文件的内容在（`evals/harbor_agent.py:200-226` 就是这样打包的）；同一个 Skill 目录，宿主 checkout 上算出的 `skill_version` 和 wheel 解包后算出的相同；改共用 Skill 一个文件，两边的值一起变。做不到就停下。
   - 占位 Skill：合法的 `SKILL.md` 头和一行说明，正文由 171 写。
6. **快照**：基础配置不动、`--data-source-name` 只在叠了数据源层时传，所以所有现有快照都不该动。做不到条件传入时，LSB 快照会在任务提示的 `Database:` 一行（`QUERY_PROMPT`，`agent.py:284-297`）和 `task` 事件的数据源名上变；这时停下，在 Comments 写明原因和预计的 diff，由主会话重录并看 diff（`tests/acceptance/product_config_support.py:20-31`；spec "主会话已定" 17）。工单 agent 不重录任何快照。
7. **冲榜清单和 `pull`**（spec "主会话已定" 5）：
   - 旧 `evals/manifest.json` 和钉它的验收测试（`tests/acceptance/test_livesqlbench_split.py:115-125`、`tests/test_eval_manifest.py`）不动。
   - 新清单的格式和旧清单一样（顶层 `dev`、`holdout`），`ablate --manifest` 直接用。本工单的 `dev` 是仓库里已有的 180 道查询题题号（`evals/manifest.json` 的 60 + 120，`evals/livesqlbench_databases.json` 也是这 180 条），`holdout` 为空；90 道管理题和 Full 600 道由 168 补（spec "主会话已定" 14），本工单不取 HF 数据。题号格式 `lsb-<instance_id>`（`evals/livesqlbench.py:115-119`）；`dev` 的前 32 个字符要互不相同（`scripts/da-remote` 按 `task[:32]` 认 trial，`:770-777`），测试只对 `dev` 查（Full 有两个库的题号前 32 个字符不唯一，Full 只在 `holdout`，见 168）。
   - `check_dev_list`（`evals/report.py:418-434`）今天除了查传入的清单，还查 `evals/manifest.json` 的 `holdout`；冲榜清单的 `dev` 含 120 道旧留出题，所以 `ablate --split dev` 会在花钱前退出 2（`evals/ablate.py:987-995`）。只按路径放行也不行：`ablate` 的 dev 报告用临时 `reports/<stamp>/tasks.json`（`:849-856`），再经 `report`（`report.py:625`）和 `diverge`（`diverge.py:161`）检查，会在 trial 跑完后才被拒。所以按内容放行（spec "主会话已定" 13）：提交过的 `evals/lsb-leaderboard.json` 的 `dev` 里列出的 `lsb-` 题号不再对 `evals/manifest.json` 的 `holdout` 检查；冲榜清单的 `holdout`（Full）对**任何** dev 列表都查；非 `lsb-` 题号照旧。经它的还有 `improve`（`evals/improve.py:1108`）、`lsb_single_shot_agent`（`:160`）：它们也会把 Lite 旧留出题当 dev，这和 decisions.md "Lite 全部当开发集"一致，写进 Comments。
   - `pull` 今天 ablate 一段固定读服务器 checkout 的 `evals/manifest.json`（`:761`、`:788`）。改成：读 OUT 下**全部** `records/*.json`，每份都记了同一个 `manifest`，且它是服务器 checkout 里 `git ls-files` 有、没有未提交改动的 `evals/` 下文件，才用它；否则照旧用 `evals/manifest.json`（没有 `records/` 或记录里没有 `manifest` 时也照旧：`tests/acceptance/test_livesqlbench_split.py:165-192` 造的运行就没有记录，靠的正是这条退路）。服务器 checkout 是 `git clone`（`scripts/da-remote:339-371`），所以"已提交"查得出来。不能让一次运行靠自带的清单把留出题取回来。board 一段（`:722` 等）不动：LSB 不走 board。
   - `check_request` 在 `--manifest` 不是 `evals/manifest.json` 时把它记进 `request.json`（是时不记，已有 OUT 照旧可续跑），同一个 `--out` 换了清单被拒。
   - Full 的题号不在 `dev` 里，Full 的运行照旧只取汇总（`:871-891`）。
   - 已知限制（写进 `docs/setup.md` 和 Comments，由主会话决定是否另开工单）：`evals attribute` 不认 `lsb/skill.toml` 的 Skill 目录（`evals/attribute.py:145-156`，E2 起每个 trial 会记 "no Skill directory here has"）；`evals export` 按层文件名分组（`evals/export.py:466-484`），找不到参照组；`evals export` 的 `exportable`（`evals/export.py:182-189`）自己减去 `evals/manifest.json` 的 `holdout`，所以 `--manifest evals/lsb-leaderboard.json` 时 120 道旧留出 Lite 题被拒导出；`--trace` 时 `split_tier(task, MANIFEST)`（`evals/harbor_agent.py:96`、`:392`）按旧清单给旧留出题和管理题 `structure` 档。
8. 主会话之后的运行（写进 `docs/setup.md`）：`ablate --benchmark livesqlbench --tasks-dir <重新生成的任务> --manifest <冲榜清单> --split dev --config no-verifiers --reference no-verifiers --layer evals/profiles/layers/lsb/sources.toml --trials 3 --out runs/lsb-e0 --budget <按 spec>`。E1–E3 在同样的命令上依次多加 `--layer`（spec "实验"），各用自己的 `--out`。

## Acceptance

- [ ] 单元测试（不连库、不调模型）：
  - 不给 `--layer` 时，`harbor_run_args` 和 `_config_args` 的输出和改动前逐字相同；`configs_sha256` 不变；
  - 叠 `lsb/sources.toml` 时，trial 命令的 `--config` 依次是基础配置、命名层（`full` 和 `no-verifiers` 各测一次）、`lsb/sources.toml`，路径都在容器的 `profiles` 下，并带 `--data-source-name <固定名>`；不叠时没有 `--data-source-name`，命令和今天逐字相同；
  - 给两个 `--layer` 时，两个层文件按给出的顺序排在命名层之后；
  - `--layer` 指向 `evals/profiles/` 外、不存在、不是 `.toml` 时退出 2；文件名和现有层名（如别的目录下的 `full.toml`）或彼此重名时退出 2；和 `full-old-skill` 同时给 `lsb/skill.toml` 时退出 2；层以一个 `--ak layers=<JSON 列表>` 传给 Harbor，`DataAgentOptions` 拒绝 `PROFILES_DIR` 外或不存在的项；
  - 层文件内容变了，或换了 `--manifest`，同一个 `--out` 被 `check_request` 拒绝；不给 `--layer`、用 `evals/manifest.json` 时 `request.json` 和今天相同；运行记录有 `layers` 和 `manifest`；
  - `conditions` 对 LSB 用 LSB 的基础配置和层，叠了 `lsb/skill.toml` 时 `skill_version` 是 LSB Skill 目录的；宿主 checkout 和 wheel 解包后的 `skill_version` 相等；`skills/` 下这几个 Skill 的每个文件都有对应的链接（测试列出缺的文件）；
  - 用基础配置 + `no-verifiers` + `lsb/sources.toml`（`docs` 换成临时目录）跑一次截停在 SDK 客户端的 `data-agent run --type query --postgres-env LSB_DATABASE_URL --data-source-name <固定名>`（照 `tests/acceptance/product_config_support.py` 的截停接缝，可以 import，不能改）：系统提示词有 `## Data sources`、数据源名和 `Docs:` 路径；
  - 同样的运行，`docs` 指向不存在的目录：退出 2，报错点名配置文件、`sources.<固定名>.docs` 和缺的目录；
  - 同样叠上 `lsb/skill.toml`：系统提示词依次含 `sql-workflow`、`postgres-sql`、LSB 占位 Skill 的全文；
  - `compose` 的输出同时有 `/app/db_assets` 和新挂载点，都是 `:ro`；
  - 冲榜清单：`dev` 包含 `evals/manifest.json` 里全部 180 个 `lsb-` 题号、互不重复、前 32 个字符互不相同（只查 `dev`）；不钉死总数，168 补管理题后把这条测试改成 270（168 Authority）；
  - `check_dev_list`：dev 列表含旧 `evals/manifest.json` 的 LSB 留出题、且这些题都在冲榜清单 `dev` 里时通过（直接给冲榜清单、给只含这些题的临时清单，各测一次）；冲榜清单 `holdout` 里的题出现在任何 dev 列表时被拒；非 `lsb-` 的仓库留出题照旧被拒；
  - `write_reports`（`evals/ablate.py:839-895`）对一个造好的、已跑完的 OUT（任务含旧留出的 Lite 题，用两个配置如 `full` 与 `no-verifiers`，否则 `:869-881` 跳过 `diverge`）跑通 `report` 和 `diverge`，写出 `ablation.json`；
  - `pull` 的判断（照 `tests/test_da_remote.py` 的做法）：全部运行记录指向冲榜清单时 Lite 旧留出题算 dev；记录之间清单不同、指向不存在、未提交或 `evals/` 外的文件时照旧用 `evals/manifest.json`；有 Full 题号的运行只取汇总；board 运行的行为不变。
- [ ] `uv run pytest tests/acceptance -k "livesqlbench or split" -q` 照旧通过（旧清单没动）。
- [ ] 不重录任何快照，`uv run pytest tests/acceptance/test_config_snapshot.py tests/acceptance/test_config_eval_isolation.py -q` 通过，`git diff --stat tests/fixtures/` 为空。
- [ ] 本机 `uv build --wheel`，列出 wheel 里 `data_agent/evals/profiles/livesqlbench/skills/` 下的文件，贴输出。
- [ ] `docs/setup.md` 写明 `--layer` 和叠加顺序、层文件名的限制和 `version.config` 的标签规则、`lsb/sources.toml`、Skill 层（文件级链接）、冲榜清单、`check_dev_list` 和 `pull` 的规则；已知限制：`evals attribute` 不认 `lsb/skill.toml` 的 Skill 目录（`evals/attribute.py:145-156`），`evals export` 按层文件名分组（`evals/export.py:466-484`）、拒绝导出旧留出 Lite 题（`:182-189`），`--trace` 的档按旧清单（`evals/harbor_agent.py:392`）。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；两条验收测试的输出；wheel 内容；一次截停运行打印出的系统提示词中 `## Data sources` 一节；给主会话的服务器顺序（push → `da-remote setup <commit>` → `da-remote benchmarks` 重新生成任务 → `da-remote check` → E0（168 合入后））。新测试放新文件 `tests/test_ablate_layers.py`（和 168 并行，少冲突）；`docs/setup.md` 写自己的小节。

## Stop conditions

- 定下的做法要改 `src/`、`tests/acceptance/` 才做得到。
- 发现某个入口因为 `version.config` 是层文件名而拒绝或算错 E0–E3 的运行（Context 2 列出的 `select`、`export` 标签退化除外）。
- 符号链接在 wheel 里不保留内容，或宿主和 wheel 的 `skill_version` 不相等。
- 不叠层时任何快照挪了（含做不到条件传 `--data-source-name`）：停下，在 Comments 写明原因和预计的 diff，由主会话重录并看 diff（`tests/acceptance/product_config_support.py:20-31`）。
- 一道审查（`eng:code-review main`）修复两轮后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 1 (`eng:code-review`), plus one follow-up after the advisor's check
- Model spend: $0
- Outcome: implemented; `make check` fails only on the worktree-name test above
- Human review minutes: —

## Comments

- 2026-11-29（对齐会话建票）：依据 `../../livesqlbench/decisions.md` 第 2–5 项；spec 见 `../spec.md`。
- 2026-11-29（主会话）：定了数据源放基础配置、docs 挂到 `/app` 外、Skill 目录用链接、新建冲榜清单并改 `pull`（spec "主会话已定" 2–5）；状态改为 `ready-for-agent`。（数据源一项已被下一条取代；Skill 目录链接一项已被第 15 条取代。）
- 2026-11-29（主会话，第二次）：数据源条目不进基础配置，改为冲榜专用层 `lsb/sources.toml`（`docs = "/lsb_docs"`），只用 `--layer` 叠加；`--data-source-name` 只在叠了这个层时传；去掉装包时替换链接的绕法；叠加顺序是基础配置 → 命名层 → `--layer`。
- 2026-11-29（主会话，审查之后）：照审查改：`check_dev_list` 按冲榜清单内容放行（Authority 加 `evals/report.py`）；Skill 目录改成实体目录 + 文件链接，测宿主和 wheel 的 `skill_version` 相等；`--layer` 文件名不得和现有层名或彼此重名，运行记录记 `layers` 和 `manifest`，`pull` 读全部记录；层以一个 JSON 列表 kwarg 传给 Harbor；清单只放 180 道查询题，管理题和 Full 由 168 补；`pull` 的 board 一段不在范围；快照只由主会话重录；`version.config` 的读取已查清，停止条件改写（spec "主会话已定" 13–17）。
- 2026-11-29（主会话，派工前审查）：上下文干净的只读子 agent 审 167/168，文件:行全部对得上。照审查改：`conditions`/`check_conditions` 新参数 keyword-only 带默认值，`evals/board.py` 不改；Authority 补 `add_parser`/`run` 接线、`report.py` 清单路径常量；删未定义的"显式选项"；已知限制补 `export` 的 `exportable` 和 `--trace` 档；`version.config` 一节补同一 OUT 误合并的例外；`write_reports` 测试用两个配置；新测试放 `tests/test_ablate_layers.py`。
- **2026-11-29 (ticket agent):**
  - **What was built:**
    - `ablate --layer` is repeatable. Order: base config → named layer file → `--layer` files in the order given.
    - Layers reach Harbor as one `--ak layers=<JSON list>`; a user `--agent-kwarg layers=…` is refused.
    - `DataAgentOptions.layers` checks each item is a `.toml` file under `PROFILES_DIR`, and refuses layers that name more than one data source.
    - `--data-source-name` is passed only when a stacked layer has `[sources.*]`.
    - New files: `layers/lsb/sources.toml`, `layers/lsb/skill.toml`, the LSB Skill directory, and `evals/lsb-leaderboard.json`.
    - Also changed: `check_dev_list` (lets tasks through by the leaderboard manifest's content), the ablate part of `pull`, `compose` (adds `/lsb_docs:ro`), and a new subsection in `docs/setup.md`.
  - **Fixed names:**
    - The data source is `database`; 169 and 170's layers use it.
    - The LSB Skill is `livesqlbench` (placeholder body; 171 writes it).
    - The LSB Skill directory holds `sql-workflow`, `postgres-sql` and `duckdb-sql` as real directories of file links, plus `livesqlbench/`.
  - **Edits outside the named functions:**
    - `ablate.ensure_job` gets a keyword-only `layers` argument, needed to pass layers on to `check_conditions` and `harbor_run_args`.
    - `ablate.agent_kwarg` refuses `layers=`; a later `--ak` would silently replace the `--layer` list.
    - New helpers in `ablate.py`: `check_layers`, `sets_skill_dirs`, `layered_config`, `manifest_label`, `REPO_MANIFEST_PATH`.
    - New helpers in `harbor_agent.py`: `layer_file`, `source_name`.
    - The smoke run gets the layers through its existing `run_args` argument (`functools.partial`); `smoke` itself is unchanged.
    - In `report.py`, the only changes are inside `check_dev_list` plus the `LEADERBOARD_MANIFEST` constant.
  - **Existing tests changed (Authority allows it):**
    - `tests/test_eval_ablate.py`, `test_a_request_file_from_before_agent_kwargs_is_still_reused`: its temporary manifest is now recorded in `request.json`, as Context 7 says.
    - `tests/test_lsb_single_shot.py`, two tests: they used an old Lite holdout task, which the leaderboard manifest now lets through. A fixture empties the leaderboard `dev` so they still test the repo-holdout refusal.
  - **Behaviour changes for the main session:**
    - An existing OUT run with a `--manifest` other than `evals/manifest.json` (a temporary one, say) is refused on resume. There is no migration path, per the ticket text.
    - `improve` and `lsb-single-shot` now treat the 120 old Lite holdout tasks as dev, matching decisions.md "Lite 全部当开发集".
  - **Real-behaviour evidence:**
    - The stopped run (base config + `no-verifiers` + `lsb/sources.toml`, docs in a temp directory) prints this section of the system prompt:
      ```
      ## Data sources

      What the user says about the data sources. A docs directory is read-only: read it with the Read, Glob and Grep tools at the path given.

      - `database`: The task's PostgreSQL database; its docs describe the schema and the domain.
        Docs: /private/var/folders/.../lsb_docs
      ```
      The `version` event's `config` is `sources`.
    - `skill_version` on host and wheel was `beba8716061e` for both. After adding a line to `skills/sql-workflow/SKILL.md`, both became `9e043ce3fedf`; after restoring it, both were `beba8716061e` again.
    - `uv build --wheel` contains:
      ```
      data_agent/evals/profiles/layers/lsb/skill.toml
      data_agent/evals/profiles/layers/lsb/sources.toml
      data_agent/evals/profiles/livesqlbench/skills/duckdb-sql/SKILL.md      2141
      data_agent/evals/profiles/livesqlbench/skills/livesqlbench/SKILL.md     183
      data_agent/evals/profiles/livesqlbench/skills/postgres-sql/SKILL.md    3121
      data_agent/evals/profiles/livesqlbench/skills/sql-workflow/SKILL.md    9345
      ```
  - **Checks run:**
    - `uv run pytest tests/acceptance -k "livesqlbench or split" -q`: 64 passed.
    - Snapshot and isolation tests: 29 passed.
    - `git diff --stat main...HEAD -- tests/fixtures tests/acceptance`: empty.
    - `tests/test_ablate_layers.py`: 44 passed, covering every acceptance item, an E0-shaped run, and `report`/`diverge` on trials whose `version.config` is `sources`.
    - `make check`: see the failure note above.
  - **Review:** one review, `eng:code-review main` (Standards + Spec, Opus subagents), as the spec gives this ticket; no `da-review`. Neither axis found a blocking issue.
    - Fixed: the smoke closure became `functools.partial`; `skill_dirs` became `sets_skill_dirs` returning a bool; a plain `import os` replaced `__import__("os")`; the edited test's docstring was updated.
    - Also fixed after the advisor's check: the `/lsb_docs` constant moved inside `compose` to stay within Authority; added the run test and the wheel layer-file assertion.
    - Not fixed, layer-path validation exists twice (`ablate.check_layers` and `harbor_agent.layer_file`): `ablate` imports Harbor lazily on purpose, and a shared module is outside Authority.
    - Not fixed, `layers` is threaded through several signatures: this is the minimal keyword-only wiring the ticket asks for, and `evals/board.py` stays unchanged.
    - Not fixed, `check_dev_list` depends on a hardcoded manifest: that is the decided design (spec 13).
    - Not fixed, no new board test for `pull`: the board part is untouched, and the existing `tests/test_da_remote.py` board tests pass.
  - **Known limits** (also in `docs/setup.md`):
    - `evals attribute` does not see the `lsb/skill.toml` Skill directory.
    - `evals export` groups by the last layer file's name, and refuses to export the 120 old holdout Lite tasks.
    - `--trace` assigns tiers from the old manifest.
    - A layered run's `version.config` is the last layer's file name, so `select` refuses two named configs in one OUT and `report` can wrongly merge them. E0–E3 each use their own `--out`.
  - **Server order for the main session:**
    1. push
    2. `da-remote setup <commit>`
    3. `da-remote benchmarks`, which regenerates the tasks with the new `/lsb_docs` mount. The image tag does not change, so `da-remote check` will not flag stale tasks; a task missing `/lsb_docs` shows up as an exit-2 smoke run.
    4. `da-remote check`
    5. After 168 merges, E0 (command in `docs/setup.md`). The changed `pull` is confirmed by one dev run on the server.
- 2026-11-29（主会话）：PR #171 CI 绿（两次 check 都 pass，含 test_trial_deadline），squash 合并为 `4b76bea`；done。
