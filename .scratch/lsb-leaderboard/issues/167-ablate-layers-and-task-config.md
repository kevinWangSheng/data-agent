# 167 — LSB 冲榜：`ablate` 叠加层文件、冲榜专用的数据源层、LSB Skill 目录、冲榜清单（spec A）

Status: ready-for-agent
Blocked by: —
Spec: ../spec.md
Claimed by: —
Branch: —

## Goal

`ablate` 能在命名配置之上再叠任意几个 `evals/profiles/` 下的层文件；冲榜专用层 `lsb/sources.toml` 用产品的 `[sources.*]` 声明数据源（连接、通用说明、docs 目录），叠了它的运行，每道题的系统提示词写出它；有一个 LSB Skill 层，把 `evals/profiles/livesqlbench/skills/` 预加载进来（Skill 正文是占位，由 171 写）；有一份 LSB 冲榜清单（Lite 270 全部 `dev`、Full 全部 `holdout`），`da-remote pull` 按运行自己的清单判断。现有的 `--config` 用法不变；所有现有快照不变（做不到条件传 `--data-source-name` 时，只重录 LSB 快照交主会话看 diff）。实现方式是主会话 2026-11-29 定的（spec "主会话已定" 2–5）。

## Authority

- May edit：
  - `evals/ablate.py`：加 `--layer`（可重复）；`harbor_run_args`（`:532-551`）把层传给 Harbor；`conditions`（`:374-381`）、`configs_sha256`（`:462-472`）、`check_request`（`:414-459`）、`make_record`（`:692-707`）把层算进去；
  - `evals/harbor_agent.py`：`DataAgentOptions`（`:243-276`）加层的 kwarg，`_config_args`（`:398-408`）拼出层的 `--config`；`_query_command`（`:439-464`）在叠了数据源层（或显式选项）时加 `--data-source-name <固定名>`（spec "主会话已定" 2）；
  - `evals/livesqlbench.py`：只限 `compose`（`:268-296`），把资料再只读挂一份到 `/app` 外（spec "主会话已定" 3）；
  - 新建 LSB 冲榜清单（如 `evals/lsb-leaderboard.json`：Lite 270 全部 `dev`；`holdout` 留给 Full 600，Full 的题号由 168 补）；`evals/ablate.py` 把 `--manifest` 记进运行记录；
  - `scripts/da-remote`：只限 `pull` 判断 dev/holdout 的几段（`:705-760` 的说明和 board 一段、`:760-800` 起 ablate 一段的 `evals/manifest.json`），改成按运行自己的清单；
  - 新建 `evals/profiles/layers/lsb/sources.toml`、`evals/profiles/layers/lsb/skill.toml`、`evals/profiles/livesqlbench/skills/`（占位 Skill 和指向共用 Skill 的符号链接，spec "主会话已定" 4）；
  - `tests/`（除 `tests/acceptance/`）；`docs/setup.md`（`ablate --layer` 和 LSB 层的用法）；
  - `tests/fixtures/product_config/snapshots/livesqlbench-full.json`：只在做不到条件传 `--data-source-name` 时，用录制命令重录这一个文件（`DATA_AGENT_RECORD_SNAPSHOTS=1 uv run pytest tests/acceptance/test_config_snapshot.py -k "guard and livesqlbench"`，`tests/acceptance/product_config_support.py:20-31`），diff 贴进 Comments 交主会话看（decisions.md "快照守门：改了就重录，主会话看 diff"）。
- Must not edit：
  - `src/`（含 `src/data_agent/run_config.py` 的 `profile_files`、`LAYER_NAMES`：要改才做得到就停下）；
  - `skills/`（共用 Skill，decisions.md "保留的规矩"）；
  - `evals/profiles/data-eng-bench.toml`、`evals/profiles/dab.toml`、`evals/profiles/layers/*.toml`（现有六个层）；
  - `evals/livesqlbench_images/`（镜像 tag 是这个目录的摘要，`evals/livesqlbench.py:122-128`）；
  - `evals/profiles/livesqlbench.toml`（基础配置不动）；
  - `tests/acceptance/`、其他快照文件、`evals/manifest.json`、`evals/livesqlbench_databases.json`、`scripts/da-remote` 里 `pull` 以外的部分、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none。改了的 `pull` 由主会话在服务器上用一次 dev 运行验证。
- Spend cap：$0。

## Context

1. **现在的配置怎么进一次 trial。** `ablate` 的 `--config` 只收六个名字（`evals/ablate.py:123` `CONFIGS`，`:216-218`），以 `--ak run_config=<名字>` 传给 Harbor（`:540`）。`DataAgentOptions._known_config` 只认 `LAYER_NAMES`（`evals/harbor_agent.py:268-276`），`LAYER_NAMES` 只扫 `layers/*.toml` 一层（`src/data_agent/run_config.py:32-34`），所以 `layers/lsb/` 下的文件不是名字。`_config_args` 用 `profile_files` 拼出两个 `--config`：容器里的 `/installed-agent/profiles/<benchmark>.toml` 和层文件（`evals/harbor_agent.py:398-408`；`profiles` 是 wheel 里 `data_agent/evals/profiles` 的链接，`:280-284`、`:365-367`；wheel 由 `pyproject.toml:70-75` force-include `evals/profiles`）。所以层文件必须在 `evals/profiles/` 下，容器里才看得到。
2. **两条验收测试不能破**（spec "冲突" 1）：命名配置的 trial 正好两个 `--config`，第二个是 `profiles/layers/<层>.toml`，`version` 事件的 `config` 是层名（`tests/acceptance/test_config_snapshot.py:144-158`）；评测入口不读工作区的 `.data-agent/config.toml`（`tests/acceptance/test_config_eval_isolation.py:1-16`）。所以：
   - 不给 `--layer` 时，命令和今天逐字相同；
   - 给了 `--layer` 时，顺序是基础配置 → 命名配置的层文件（`full`/`no-verifiers` 等）→ `--layer` 的文件，按给出的顺序（主会话定）。job 名、报告名仍是命名配置（`--job-name`，`evals/ablate.py:539`），E0–E4 的 `--out` 区分各步。注意：`from_effective` 用最后一个文件命名这次运行（`src/data_agent/run_config.py:97-104`），所以叠了层的运行，`version` 事件的 `config` 是最后一个层文件的名字（如 `sources`），不再是命名配置。查清哪些地方读 `version` 事件的 `config`（`evals/` 下的报告、`compare`、`diverge`、`readiness`、`export` 等，`未确认`），确认它们不把它当 job 名用；有就停下说明。`full-old-skill` 设了 `[skills].dirs`，和 `lsb/skill.toml` 一起用时拒绝这个组合并报错。
3. **`ablate` 里要跟着改的地方**：
   - `conditions` 现在用 `DEFAULT_BENCHMARK`（data-eng-bench）的基础配置算 `skill_version`（`evals/ablate.py:374-381`）。LSB 有了自己的 Skill 目录后，续跑时 `check_conditions`（`:384-411`）会把 LSB trial 记下的 `skill_version` 当成不一致。改成按 `args.benchmark` 的基础配置加本次的层算。
   - `configs_sha256`（`:462-472`）只算 `LAYER_NAMES`；给了 `--layer` 时把这些文件也算进去，同一个 `--out` 换了层文件内容要被拒绝（`check_request`，`:414-459`）。不给时哈希和今天相同（已有 `--out` 能续跑）。
   - `make_record`（`:692-707`）记下层文件的相对路径。
   - `--layer` 的路径要在 `evals/profiles/` 下、是文件、以 `.toml` 结尾；否则退出 2。
4. **冲榜专用的数据源层**（spec "主会话已定" 2、3）：
   - 新建 `evals/profiles/layers/lsb/sources.toml`：`[sources.<固定名，如 database>]`，`kind = "postgres"`、`env = "LSB_DATABASE_URL"`（`evals/livesqlbench.py:107` `DATABASE_URL_ENV`）、`docs = "/lsb_docs"`（绝对路径）；`description` 写一句通用说明或不写（各库差异靠 docs）。固定名记进 Comments，169、170 的层要用它。基础配置 `evals/profiles/livesqlbench.toml` 不动。
   - 只在冲榜运行用 `--layer` 叠加，所以第三个 `--config` 只在这类运行出现；现有 `SNAPSHOT_CASES`（基础配置 + `full` 层）不受影响，`tests/acceptance/test_config_snapshot.py:155` 和隔离测试都不动。
   - 系统提示词按数据源名找 `description` 和 `docs`（`src/data_agent/agent.py:2170-2183` `source_contexts`）。今天 LSB 的命令只给 `--postgres-env`，数据源名是变量名 `LSB_DATABASE_URL`（`agent.py:1409-1418`），找不到这一节。所以 `_query_command` 加 `--data-source-name <固定名>`（`src/data_agent/cli.py:455-458`：它和 `--postgres-env` 一起给），**只在叠了这个层（或显式选项）时才传**：例如 harbor_agent 读叠加的层文件，层里有 `[sources.*]` 时取它的名字。这样现有 LSB 快照不动；做不到条件传入，就照常重录 `livesqlbench-full.json` 交主会话看 diff。
   - 系统提示词的 `## Data sources` 一节写出名字、说明和 `Docs: <路径>`（`agent.py:2195-2215`）。
   - `docs` 和工作区 `/app` 不能互相包含（`agent.py:3064-3078`，`:3195` 对任何沙箱都查）。所以 `compose` 把 `./db_assets` 再只读挂到 `/lsb_docs`；`/app/db_assets` 和任务说明不变，镜像 tag 不变，任务要重新生成。
   - `data-agent run` 开跑前查每个 docs 都是目录，不是就退出 2（`src/data_agent/cli.py:1170-1174`，`src/data_agent/config.py:1119-1141`）。这个层只在冲榜运行（容器里有 `/lsb_docs`）用，所以宿主上的验收测试不受影响；本工单的测试用临时目录代替 `/lsb_docs`，并测 docs 路径不存在时报错清楚（点名配置文件、键和缺的目录）。
5. **Skill 层**（spec "主会话已定" 4）：
   - `layers/lsb/skill.toml`：`[skills] dirs = ["../../livesqlbench/skills"]`（路径从层文件所在目录算，同 `layers/full-old-skill.toml`），`tool = false`，`preload = ["sql-workflow", "postgres-sql", "livesqlbench"]`（LSB Skill 的名字可另取，记进 Comments）。
   - `tool = false` 时这个目录代替内置 `skills/`，`preload` 的每个 Skill 都要在里面（`src/data_agent/run_config.py:97-128`）；方言替换也在这个目录里找（`agent.py:1828-1852`）。所以目录里放 LSB Skill，加指向 `skills/sql-workflow`、`skills/postgres-sql` 以及其他方言 Skill 的符号链接。
   - 要实测：`uv build --wheel` 后 wheel 里这些链接的内容在（`evals/harbor_agent.py:200-226` 就是这样打包的）；`skill_version` 对这个目录算得出、内容变了会变（`src/data_agent/agent.py` `skill_version`）。做不到就停下。
   - 占位 Skill：合法的 `SKILL.md` 头和一行说明，正文由 171 写。
6. **快照**：基础配置不动、`--data-source-name` 只在叠了数据源层时传，所以所有现有快照都不该动。做不到条件传入时，LSB 快照会在任务提示的 `Database:` 一行（`QUERY_PROMPT`，`agent.py:284-297`）和 `task` 事件的数据源名上变，这时重录 `livesqlbench-full.json`，diff 交主会话看。DEB、DAB、jaffle 的快照不能动（spec "快照"）。
7. **冲榜清单和 `pull`**（spec "主会话已定" 5）：
   - 旧 `evals/manifest.json` 和钉它的验收测试（`tests/acceptance/test_livesqlbench_split.py:115-125`、`tests/test_eval_manifest.py`）不动。
   - 新清单的格式和旧清单一样（顶层 `dev`、`holdout`），`ablate --manifest` 直接用；`dev` 是 Lite 270 道题的题号。90 道管理题的题号格式和查询题相同（`lsb-<instance_id>`，`evals/livesqlbench.py:115-119`），前 32 个字符要互不相同（`scripts/da-remote` 按 `task[:32]` 认 trial，`:770-777`），测试覆盖。
   - `pull` 今天固定读服务器 checkout 的 `evals/manifest.json`（board 一段 `:722`，ablate 一段 `:761`、`:788`）。改成读运行记录（`make_record`，`evals/ablate.py:692-707`）里记下的清单；只接受服务器 checkout 里已提交的、`evals/` 下的清单文件，别的情况照旧用 `evals/manifest.json`。不能让一次运行靠自带的清单把留出题取回来。
   - Full 的题号不在 `dev` 里，Full 的运行照旧只取汇总（`:871-891`）。
8. 主会话之后的运行（写进 `docs/setup.md`）：`ablate --benchmark livesqlbench --tasks-dir <重新生成的任务> --manifest <冲榜清单> --split dev --config no-verifiers --reference no-verifiers --layer evals/profiles/layers/lsb/sources.toml --trials 3 --out runs/lsb-e0 --budget <按 spec>`。E1–E3 在同样的命令上依次多加 `--layer`（spec "实验"），各用自己的 `--out`。

## Acceptance

- [ ] 单元测试（不连库、不调模型）：
  - 不给 `--layer` 时，`harbor_run_args` 和 `_config_args` 的输出和改动前逐字相同；`configs_sha256` 不变；
  - 叠 `lsb/sources.toml` 时，trial 命令的 `--config` 依次是基础配置、命名层（`full` 和 `no-verifiers` 各测一次）、`lsb/sources.toml`，路径都在容器的 `profiles` 下，并带 `--data-source-name <固定名>`；不叠时没有 `--data-source-name`，命令和今天逐字相同；
  - 给两个 `--layer` 时，两个层文件按给出的顺序排在命名层之后；
  - `--layer` 指向 `evals/profiles/` 外、不存在、不是 `.toml` 时退出 2；和 `full-old-skill` 同时给 `lsb/skill.toml` 时退出 2；
  - 层文件内容变了，同一个 `--out` 被 `check_request` 拒绝；
  - `conditions` 对 LSB 用 LSB 的基础配置和层，叠了 `lsb/skill.toml` 时 `skill_version` 是 LSB Skill 目录的；
  - 用基础配置 + `no-verifiers` + `lsb/sources.toml`（`docs` 换成临时目录）跑一次截停在 SDK 客户端的 `data-agent run --type query --postgres-env LSB_DATABASE_URL --data-source-name <固定名>`（照 `tests/acceptance/product_config_support.py` 的截停接缝，可以 import，不能改）：系统提示词有 `## Data sources`、数据源名和 `Docs:` 路径；
  - 同样的运行，`docs` 指向不存在的目录：退出 2，报错点名配置文件、`sources.<固定名>.docs` 和缺的目录；
  - 同样叠上 `lsb/skill.toml`：系统提示词依次含 `sql-workflow`、`postgres-sql`、LSB 占位 Skill 的全文；
  - `compose` 的输出同时有 `/app/db_assets` 和新挂载点，都是 `:ro`；
  - 冲榜清单：`dev` 正好是 Lite 270 道题、互不重复、前 32 个字符互不相同；`pull` 的判断（照 `tests/test_da_remote.py` 的做法）：运行记录指向冲榜清单时 Lite 旧留出题算 dev；指向不存在或 `evals/` 外的文件时照旧用 `evals/manifest.json`；有 Full 题号的运行只取汇总。
- [ ] `uv run pytest tests/acceptance -k "livesqlbench or split" -q` 照旧通过（旧清单没动）。
- [ ] 不重录任何快照，`uv run pytest tests/acceptance/test_config_snapshot.py tests/acceptance/test_config_eval_isolation.py -q` 通过，`git diff --stat tests/fixtures/` 为空（做不到条件传入时：只重录 `livesqlbench-full.json`，diff 全文贴进 Comments）。
- [ ] 本机 `uv build --wheel`，列出 wheel 里 `data_agent/evals/profiles/livesqlbench/skills/` 下的文件，贴输出。
- [ ] `docs/setup.md` 写明 `--layer` 和叠加顺序、`lsb/sources.toml`、Skill 层、冲榜清单和 `pull` 的规则。
- [ ] `make check` 通过。

## Evidence required

`make check` 输出；两条验收测试的输出；wheel 内容；一次截停运行打印出的系统提示词中 `## Data sources` 一节；给主会话的服务器顺序（push → `da-remote setup <commit>` → `da-remote benchmarks` 重新生成任务 → `da-remote check` → E0）。

## Stop conditions

- 定下的做法要改 `src/`、`tests/acceptance/` 才做得到。
- `evals/` 里有地方把 `version` 事件的 `config` 当 job 名用（Context 2）。
- 符号链接在 wheel 里不保留内容，或 `skill_version` 算不出。
- 不叠层时任何快照挪了；或做不到条件传入而重录的 LSB 快照 diff 除了数据源名还有别的变化。
- 一道审查（`eng:code-review main`）修复两轮后仍不过。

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
- 2026-11-29（主会话）：定了数据源放基础配置、docs 挂到 `/app` 外、Skill 目录用链接、新建冲榜清单并改 `pull`（spec "主会话已定" 2–5）；状态改为 `ready-for-agent`。
- 2026-11-29（主会话，第二次）：数据源条目不进基础配置，改为冲榜专用层 `lsb/sources.toml`（`docs = "/lsb_docs"`），只用 `--layer` 叠加；`--data-source-name` 只在叠了这个层时传；去掉装包时替换链接的绕法；叠加顺序是基础配置 → 命名层 → `--layer`。
