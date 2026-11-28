# 147 — Skill、MCP、插件：插件打包、按需加载与 `preload`、使用者 Skill 目录、`[mcp]` 与 `claude_code_config`、`[plugins]`、Skill 工具事件、插件清单不计入 Skill 版本哈希

Status: done
Blocked by: 142、143、146
Spec: ../spec.md（"Skill、MCP、插件（方向 1、3，Q3）"）
Claimed by: claude (ticket agent, 2026-11-28)
Branch: worktree-147-skills-mcp-plugins

## Goal

产品运行打开 Claude Code 的默认能力：内置 `skills/` 作为本地插件 `data-agent` 交给 SDK（`plugins=[{"type": "local", "path": ...}]`），`[skills].dirs` 每个目录运行时包成一个本地插件；SDK `skills` = 发现的全部减 `[skills].disabled`，模型经 Skill 工具按需读全文；`[skills].preload` 的全文照旧进系统提示词，默认只有本任务类型的工作流 Skill。`[mcp].servers` 和（`claude_code_config = true` 时）使用者的 Claude Code MCP 配置挂给 agent；`[plugins].dirs` 作为本地插件加载。Skill 工具每次调用写一条事件。插件清单文件不计入 Skill 版本哈希（`decisions.md` Q8 人定第 2 条）。Skill 文本一字不改：dbt-workflow 第 2 步的改写和任何 Skill 文本改动推到迁移第二步（主会话做，和"评测改用产品新默认"一起在开发集上量）。评测配置文件（146 的 `[skills].tool = false`）的运行参数不变。141 合入的 `TICKET_147` 验收测试全部转绿（只删标记）。

## Authority

- May edit：
  - `skills/` 下新增插件清单（格式照 142 的结论，例如 `skills/.claude-plugin/plugin.json`）。只加清单，不改任何 `SKILL.md`。
  - `src/data_agent/agent.py` 的 `skill_version`（`agent.py:1289-1296`）：插件清单文件不计入哈希（评测和 `ablate` 的 `conditions`、`dab.py` 都经它算 `skill_version`）。
  - `src/data_agent/config.py`：只补 `[skills]`、`[mcp]`、`[plugins]` 的校验，不改 143 的加载与合并。
  - `src/data_agent/agent.py`：只改 Skill、MCP、插件相关部分：`QUERY_SKILLS`/`DBT_SKILLS` 与注释（`agent.py:111-115`；`:112` 是代码注释，不是 Skill 文本）、`load_skills`（`:1316-1326`）、`skill_names`/`injected_skills`（`:1329-1341`）、`system_prompt` 的 Skill 段（`:1360-1383`）、`build_options` 的 `mcp_servers`/`strict_mcp_config`/`setting_sources`/`skills`/新增 `plugins`（`:1713-1721`）、`record_message`（`:1810`）里记 Skill 工具调用的事件、`run` 里生成插件临时目录。
  - `src/data_agent/external_mcp.py`：加读使用者 Claude Code MCP 配置的路径（spec"已定"1 的放行与环境变量规则和 116 的不同，分开写）。
  - `src/data_agent/sandbox.py`：只在 142 推荐"Skill 目录按原路径挂进 Docker 沙箱"时改 `DockerSandbox` 的挂载（`sandbox.py:278`）。
  - `src/data_agent/web/conversations.py`：只在对话一轮的 `CLAUDE_CONFIG_DIR` 下插件发现需要额外设置时改（142 问题 2 的结论）。
  - `evals/profiles/*.toml`：只在 146 写的 `[skills]` 键名需要随本工单对齐时改，评测行为不变。
  - `tests/acceptance/` 里 141 标了 `TICKET_147` 的文件（`test_config_skills.py` 等，清单见 141 最终回复）：**只删** `TICKET_147` 标记，以及因此没用的定义和 import。
  - `tests/`（除 `tests/acceptance/`）；`docs/setup.md`（`[skills]`、`[mcp]`、`[plugins]`、`[instructions]` 之外）；`README.md`（使用者的 MCP 不在只读保证之内，spec"验收"）。
- Must not edit：`tests/acceptance/` 里除 `TICKET_147` 标记以外的一切；`tests/fixtures/product_config/`；`skills/` 里任何 `SKILL.md` 和脚本（Skill 文本改动推到迁移第二步）；`skills-frozen/`；`agent.py` 的提示词文字（148）、模型设置（145）、上限（144）；`evals/` 里除 `evals/profiles/` 的 `[skills]` 键名以外的文件；`web/src/`；其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none。
- Spend cap：工单 agent $0（不能 source 模型的 env 文件）。

## Context

行号以 main `e494e49` 为准。

- **142 的结论**：`docs/research/2026-11-27-skill-tool-spike.md`（142 的交付物，建票时还不存在）。本工单开工前先读它：三个问题的答案、`${CLAUDE_SKILL_DIR}` 推荐哪个方案、给 147 的注意事项。插件清单格式、Skill 名的写法（`data-agent:sql-workflow`）、对话 `CLAUDE_CONFIG_DIR` 下的发现行为都以它为准。
- **现状**：
  - Skill 全文写进系统提示词，`skills=[]` 关掉 Skill 工具（`agent.py:1721`）；`load_skills` 把 `${CLAUDE_SKILL_DIR}` 换成沙箱挂载路径或真实路径（`:1316-1326`，`SKILLS_MOUNT = "/skills"` 在 `sandbox.py:42`，挂载 `:278`）。
  - `DBT_SKILLS` 的注释"its Step 2 Skills are preloaded with it, as there is no Skill tool"（`agent.py:112`）；`dbt-workflow` 第 2 步"loaded below this one"（`skills/dbt-workflow/SKILL.md:125-131`）。
  - `strict_mcp_config=True`（`agent.py:1714`）、`setting_sources=["user"]`（`:1716`，ADR-0001：不读本仓库 `.claude/`）、`Bash` 在 `DENIED_TOOLS`（`:131`，ADR-0010）。spec：产品运行不再设 `strict_mcp_config`，但只加载 `[mcp].servers` 和 `claude_code_config` 两处来源，不让 SDK 去找本仓库的 `.mcp.json`；`setting_sources` 不含 `project`、禁用 Bash 不变。
  - 外部 MCP（116）：`external_mcp.load`（`external_mcp.py:189`）、`sdk_servers`（`:109`）、`allowed_tools`（`:125`）、`summary`（`:138`）。`[mcp].servers` 照 116 的规矩（放行清单、`DATA_AGENT_MCP_` 前缀）。
  - 使用者 Claude Code MCP 配置（spec"已定"1）：默认放行它的全部工具，可在 `[mcp]` 按服务器名补 `allowedTools` 收窄；环境变量照 Claude Code 原样展开，不加前缀限制；`config show` 和运行开头的事件列出这些服务器和工具。Claude Code 把用户级 MCP 配置放在哪个文件、什么格式：照官方文档核实，附链接和访问日期，没核实到的标 `未确认`。
- **SDK**：`claude-agent-sdk==0.2.187`（`uv.lock:620-621`）。`ClaudeAgentOptions.skills: list[str] | "all" | None`、`plugins: list[SdkPluginConfig]`（`.venv` 里 `claude_agent_sdk/types.py:2772`、`:2806`）；初始化消息带 `skills`、`plugins`（`types.py:1571-1572`）。
- **评测不变**：146 的评测配置文件 `[skills].tool = false`、`preload` = 现在注入的全部 Skill、`[mcp]`/`[plugins]`/`[skills].dirs` 为空。141 的快照守门组逐项比系统提示词全文和 `skill_version`；`skill_version` 哈希 Skill 目录下的每个文件（`agent.py:1289-1296`），所以插件清单要排除在哈希外（Q8），Skill 文本不改。
- **按需加载与现有 Skill 文本**：dbt-workflow 第 2 步仍写"loaded below this one"（`skills/dbt-workflow/SKILL.md:125-131`），产品默认只常驻 `dbt-workflow` 后这句和实际不符；Q8 定这类文本改动推到迁移第二步，本工单不改，在最终回复里列出受影响的句子供第二步用。
- **`${CLAUDE_SKILL_DIR}`**：Skill 里的脚本路径（`skills/dbt-workflow/SKILL.md:50`、`:61`、`:108`、`:134`、`:391`）不改，所以 142 的两个候选里本工单只能用"Skill 目录按原路径挂进 Docker 沙箱"（改 `sandbox.py`）；142 推荐另一个时见 Stop conditions。
- **Skill 工具事件**：字段（Skill 名、来源插件）由本工单定，写进 `record_message` 附近；不在 141 的截停接缝上（没有模型调用），用单元测试（喂一条手写的 Skill 工具调用消息）覆盖，真实运行由主会话确认。
- **并行工单**：148 改系统提示词的其他段、145 改模型设置、144 改上限，都在 `agent.py`；后合入的一方 rebase。
- **沙箱里的 Skill**（人 2026-11-27 定，`decisions.md`"调研后定"第 1 条）：Docker 后端改成每次运行用 tar 流把 Skill 复制进沙箱，归新工单 cloud-deploy 163，不在本工单。本工单照原计划让使用者 Skill 目录在本机模式下能用，不另做容器内的方案。

- **先验证插件根目录就是 `skills/`**（141 契约复核第 2 条）：`test_config_skills.py` 要求本地插件路径解析到 `skills/` 本身（Skill 在 `skills/<名字>/SKILL.md`，清单在 `skills/.claude-plugin/`）。142 只实测过 `<插件>/skills/<名字>/SKILL.md` 的布局。动手前先用打包的 CLI 确认这种布局能列出 Skill（清单里的 `skills` 路径字段）；不行就停下交回，不改测试。
- **Skill 工具要进 `tools`**：142 实测 CLI 以 `--tools` 为准，只设 `skills` 时没有 Skill 工具；141 第 2 轮退回后验收测试会钉 `"Skill" in options.tools`。
- **`[skills].dirs` 在 `tool = false` 时的含义**（146 交回）：146 让 `tool = false` 时 `[skills].dirs` 里唯一的目录替换内置 `skills/`（只 `layers/full-old-skill.toml` 这样用，指向 `skills-frozen/fa6028eef62b`）。产品用户设 `tool = false` 加一个目录会丢掉内置 Skill。本工单定这个键的含义（可改名），评测的 `full-old-skill` 照旧冻结旧 Skill，141 的快照守门照旧通过。

## Acceptance

- [ ] 开工前读了 142 的结论文档，最终回复写明照它的哪个方案做的。
- [ ] `TICKET_147` 标记全部删掉；`git diff main -- tests/acceptance tests/fixtures` 只有这些删除行。
- [ ] `uv run pytest tests/acceptance/test_config_skills.py -v` 全部 PASSED，0 个 xfail。
- [ ] 141 的快照守门组和评测隔离组照旧通过（`skill_version` 不因插件清单改变）；其他已合入的验收测试照旧通过。
- [ ] Skill 工具调用事件有单元测试；`[skills].dirs` 包成插件的临时目录在运行结束后的去留写明并有测试；使用者 Claude Code MCP 配置的读取有单元测试（假家目录）。
- [ ] `docs/setup.md` 写了 `[skills]`、`[mcp]`、`[plugins]`；README 写明产品默认按需加载 Skill、使用者的 MCP 不在只读保证之内。
- [ ] `make check` 通过。
- [ ] spec"已定"第 1 条的列出要求有单元测试：`config show` 和运行开头的事件都列出 Claude Code 的 MCP 服务器和它们的工具（141 合并前审查第 11 条，验收测试没钉）。
- [ ] 网页单次运行和 IM 运行的产品默认 `tools` 里也有 `Skill`（单元测试；141 只在 CLI 查数、dbt 和对话轮次钉了，141 第 2 轮审查）。
- [ ] `config` 事件的 `file_hashes` 包含插件目录里的文件（单元测试；141 只钉了 Skill 和说明文件，第 2 轮复核 N2）。

## Evidence required

`make check` 输出；`test_config_skills.py` 的 `-v` 输出；`git diff main -- tests/acceptance | grep '^[-+]' | grep -v '^[-+][-+]'`。不调模型的真实运行（$0）：一次产品查数运行截停前的选项摘要（`skills`、`plugins`、`mcp_servers` 的键、系统提示词里有哪些 Skill 全文）。

交给主会话（写出命令）：
- 一次产品默认的查数运行（`--sandbox docker`）：事件里有 Skill 工具调用（例如模型读了 `data-agent:duckdb-sql`），记下调了哪些 Skill。
- 一次产品默认的 dbt 运行（`--sandbox docker`，临时 schema）：`dbt-workflow` 的脚本（`scan_project.py`）在沙箱里跑通。
- 一份带 `[skills].dirs`（一个自写的小 Skill）的配置跑一次，确认 Skill 被发现、被调用。
- 142 探针若需要在本工单的实现上重跑一次，写出命令。

## Stop conditions

- 142 的结论文档不存在，或三个问题任一答"否"（decisions.md Q3：停下回对齐）。
- 142 的结论是只有"Skill 里统一写挂载路径"可行（要改 Skill 文本，Q8 推到迁移第二步），或推荐的方案要改 Authority 以外的文件。
- 产品默认按需加载不改 Skill 文本就跑不通（例如主会话的 dbt 冒烟里 agent 因第 2 步的旧说法卡住）：写明现象交回，不改 Skill。
- 产品运行不设 `strict_mcp_config` 时，实测 SDK 仍会去读本仓库的 `.mcp.json` 或 `.claude/`。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 2
- Review rounds: 2（初次实现）；退回第 1 轮：1（da-review + eng:code-review）
- Model spend: $0
- Outcome：退回两条已修，Codex P1 和 code-review 的发现已修；Codex P2（插件 MCP server 接入）待主会话定。
- Return round 2: preload checked after the dialect swap against `disabled`, exit 2 on a match; plugins that declare MCP servers refused, exit 2.
- Codex: fallback masking reads the raw strings; linked plugin Skills mounted where the sandbox follows the link, and checked; file tools may read Skill directories.
- Code review: one shared rule for which plugins load; error and docs wording.
- Changed files: `src/data_agent/agent.py`, `src/data_agent/external_mcp.py`, `docs/setup.md`, `tests/test_skill_plugins.py`.

## Comments

- 2026-11-27（主会话建票）：方向 1、3 和 Q3 的实现；照 142 的结论（`docs/research/2026-11-27-skill-tool-spike.md`，建票时还没有）。
- 2026-11-27（主会话）：按 `decisions.md` Q8 改票：Skill 文本（含 dbt-workflow 第 2 步）不改，推到迁移第二步；插件清单不计入 `skill_version`，由本工单做；去掉"加清单或改 Skill 让快照失败"的停止条件。
- 2026-11-27（主会话）：按调研后的决定补 Context：沙箱里 Skill 的复制方案归 cloud-deploy 163。
- 2026-11-27（主会话）：按 141 退回第 1 轮后的契约复核补 Context：先验证插件根目录是 `skills/` 的布局；Skill 工具要进 `tools`。
- 2026-11-27（主会话）：验收标准加"网页单次运行和 IM 运行的 `tools` 里也有 `Skill`"（141 第 2 轮审查）。
- 2026-11-27（主会话）：按 141 第 2 轮契约复核补验收标准：`file_hashes` 含插件目录。
- 2026-11-28（主会话）：按 146 交回补 Context：`[skills].dirs` 在 `tool = false` 时的含义由本工单定。
- **142 conclusions:** I followed plan A (same-path mounts).
  - The Skill tool is listed in `tools`.
  - `skills` is an explicit `<plugin>:<Skill>` list; "all" is not used.
  - The Docker sandbox mounts each Skill directory read-only at the path the SDK fills in.
  - Skill text with the tool on uses the host path; with it off it uses `/skills`, as before.
- **Plugin root is `skills/`:** checked with the bundled CLI ($0). The manifest needs `"skills": "./"`; without that field the CLI lists none of our Skills.
- **More CLI facts (measured, $0):**
  - Skill names come from the directory name, not the frontmatter `name`.
  - A plugin without a manifest is named after its directory.
  - The CLI itself expands `${VAR}` in `command` and `args`.
  - Local-scope `projects[cwd].mcpServers` is not loaded.
  - The official docs name `~/.claude.json`. The top-level key and the effect of `CLAUDE_CONFIG_DIR` are marked `未确认` in the docs and recorded as measured.
- **Behavior:**
  - The product default preloads only `sql-workflow` or `dbt-workflow`; the other Skills load on demand.
  - Each `[skills].dirs` directory is copied (not linked) into its own plugin. For a single run it goes in a temp directory deleted at the end. For a conversation it goes in `<conversation>/plugins/`, rebuilt each turn and kept afterwards.
  - Each Skill tool call writes a `skill` event with the Skill name, its plugin and any args.
  - `skill_version` leaves out `.claude-plugin/`.
  - The config now rejects: a missing Skill or plugin directory, a comma in its path, a Skill both preloaded and disabled, an unknown name in `[plugins].enabled`, and two plugins with the same name.
- **Evaluations unchanged:** with `tool = false` there is no Skill tool, `skills=[]`, `plugins=[]`, strict stays on, and Skill paths are `/skills`. The 141 snapshot and isolation tests pass.
  - Nine older unit tests (in seven files) pinned the old defaults, so I pointed them at the evaluation setting via `tool_off_config`.
  - `test_eval_ablate` lays out its copied profiles like the checkout.
  - Four other tests were updated for the new product default.
- **Evidence:**
  - `uv run pytest tests/acceptance/test_config_skills.py -v`: 8 PASSED, 0 xfail.
  - `git diff main...HEAD -- tests/acceptance tests/fixtures`: only the 6 removed marker lines plus one blank line.
  - New unit tests in `tests/test_skill_plugins.py` (34) cover:
    - the Skill event;
    - whether the temp plugin directory stays or goes;
    - reading the Claude Code config from a fake home, including narrowing, masking and `CLAUDE_CONFIG_DIR`;
    - `config show` and the `version` event listing those servers;
    - `Skill` in `tools` for web form runs and IM runs;
    - plugin files in `file_hashes`;
    - the Docker mounts;
    - the config checks.
- **$0 run:** a product query run (`--sandbox local`, stopped before the session) gave:
  - `tools` included `Skill`;
  - `skills` listed all 6 `data-agent:*` Skills;
  - `plugins` was `[{local, <wt>/skills}]`;
  - `mcp_servers` was only `data`, and `strict_mcp_config` was True;
  - only `sql-workflow`'s full text was in the system prompt.
- **Codex review (`da-review main`):** 4 findings, all real and fixed in `333da60`, each with a test that fails on the old code:
  - unmasked `${VAR:-default}` fallback values;
  - a Claude Code server narrowed to `[]` was parsed as one of our own servers;
  - `data-agent:<name>` in `disabled` did not stop that Skill's preload;
  - two plugins with the same name silently dropped one.
- **`eng:code-review main`:** fixed in `e3f9811`:
  - `[plugins].dirs` were dropped when the Skill tool was off; they now load (test fails on the old code);
  - one rule for disabled names;
  - the nested conditional;
  - the tool-off fixture moved out of `tests/fixtures/`;
  - the narrowed-to-`[]` warning and docs now say the CLI may still start that server.

  Not fixed:
  - the Authority points above;
  - moving the plugin code into its own module (a new file isn't in Authority);
  - the `PLUGIN_NAME` alias (one source in config, tests use the agent name);
  - bundling `ExternalServers`' Claude Code fields, and a shape check on the mount JSON (internal value) — small, no behavior change.
- **Not checked:** whether the wheel's force-include carries the dotfile `skills/.claude-plugin/`. I didn't build a wheel and can't edit `pyproject.toml`.
- **Skill text for migration step 2 (not changed here):**
  - `skills/dbt-workflow/SKILL.md:125-127`: Step 2, "loaded below this one".
  - `skills/dbt-workflow/SKILL.md:12-13`: "dbt-write, dbt-debugging and the database's SQL skill are loaded with this one".
  - `skills/dbt-write/SKILL.md:3`: description "Loaded at Step 2".
  - `skills/sql-workflow/SKILL.md` never tells the model to load the dialect Skill, so query runs may not load `duckdb-sql` or `postgres-sql`.
- **For the main session (commands):**
  - Load the env and run `uv run data-agent run --type query --duckdb <shop.duckdb> --workspace <ws> --events-dir <ev> --sandbox docker --task "..."`. Check for `skill` events and note which Skills were called.
  - The same with `--type dbt` on a dbt workspace (default `--dbt-target scratch`). Check that `scan_project.py` runs in the sandbox at the host path.
  - Add `--config x.toml` with `[skills] dirs = ["~/tmp/my-skills"]` holding one small Skill. Check it is listed in the `version` event's `skill_tool_skills` and gets called.
  - The 142 probe does not need a rerun.
- **Merging:** the branch is based on `fee8e83`, and local `main` has moved to `3d65364`. 145 (PR #154) and 148 also edit `agent.py`; whichever merges later rebases.
- 2026-11-28（主会话）：交回要人看的几处由主会话定（`decisions.md`"主会话定"第 7 条）：`cli.py` 三处接线和 `docs/setup.md` 的 `[skills]`/`[mcp]`/`[plugins]` 节超出 Authority，接受（验收标准要求）；`strict_mcp_config` 只在挂了 Claude Code 服务器时关，接受（保住"不悄悄起用户的服务器"）；`[skills].dirs` 在 `tool = false` 时替换内置 Skill 照 146 保留，作已知限制；`preload` 只认内置 Skill 进后续清单。轮子是否带上 `skills/.claude-plugin/` 由合并前真实运行核对。
- 2026-11-28（主会话）：合并前真实运行（服务器 `e3f9811`，约 $0.033）：查数（docker）`version.skills = ["sql-workflow"]`、`plugins` 是 `skills/`、`skill_tool_skills` 列 6 个 `data-agent:*`；没有 `skill` 事件（模型没加载 `duckdb-sql`，见 `decisions.md`"主会话定"第 8 条的 Skill 文本后续），答案 Avery Lane 285.25，duckdb 核对正确。dbt（docker、scratch）：`skill` 事件 `dbt-workflow`（已预载，重复加载）、`dbt-write`、`duckdb-sql`，`sandbox_exec` 跑 `python3 "/root/data-agent/skills/dbt-workflow/scan_project.py" "/workspace"` 退出 0、`validate_project.py` PASS，验证器 1–7 全过。用户 Skill 目录：`plugins` 多了临时副本、`skill_tool_skills` 有 `my-skills:row-count-check`，`skill` 事件调用了它，答案照 Skill 的格式；运行后临时目录已删。轮子带上 `data_agent/skills/.claude-plugin/plugin.json`（`"skills": "./"`）和 6 个 Skill、2 个脚本。
- 2026-11-28（主会话）：PR #157 CI 绿；Codex GitHub app 1 条 P2，主会话对照代码核实属实。**退回（第 1 轮）：原因如下，在原分支 `worktree-147-skills-mcp-plugins` 上接着修**。
  1. **同名服务器的权限被合并**（`src/data_agent/external_mcp.py:151-172`）：`[mcp].file` 里的服务器和 Claude Code 的服务器同名时，`sdk_servers()` 按名字覆盖、只留 Claude Code 的连接，`allowed_tools()` 却把两边的允许列表都留下。例：文件里允许 `notes.delete`，`[mcp.servers.notes]` 把 Claude Code 的 `notes` 收窄到 `search`，结果连的是 Claude Code 的 `notes`、`delete` 和 `search` 都放行，收窄失效、可能放出写操作。改成跨来源的同名服务器拒绝（退出 2，点名名字和两处来源），和本工单已有的"同名插件拒绝"一致；配修复前会失败的单元测试。
  2. **合并 origin/main、解冲突**：148（PR #156，`4e0f512`）已合入，本分支在 `docs/setup.md`、`agent.py`、`cli.py`、`sandbox.py` 冲突。148 的 `[prompts]`、`## Data sources`/`## Instructions`、docs 只读守卫和 `/docs/<名字>` 挂载，与本工单的 Skill 挂载都保留；`test_config_prompts.py`、`test_config_skills.py`、快照与隔离守门都要全过、无 XPASS。
- **2026-11-28（工单 agent，退回第 1 轮）：**
  1. **同名服务器拒绝**（`external_mcp.with_claude_code`，`cli.config_mcp` 转成 `parser.error`）：`[mcp].file` 里的服务器和 Claude Code 配置里的服务器同名时退出 2，报出名字和两个文件。只出现在收窄表里、没挂上的 Claude Code 服务器也算同名。
     - 测试 `test_a_file_server_named_like_a_claude_code_server_is_refused` 在旧代码上失败（`DID NOT RAISE SystemExit`），修后通过。
     - 真实运行（$0，`--sandbox local`）：`data-agent run: error: [mcp]: MCP server 'notes' is both in <tmp>/servers.json and in your Claude Code MCP config (<tmp>/home/.claude.json); rename one`，退出 2，没有生成事件目录。
     - `docs/setup.md` 补了这条。
  2. **合并 origin/main**：中途 main 动了两次，一共合了三次。
     - 148（`4df9437`）：`sandbox.py` 两种挂载都保留（`skill_mounts` 和 `docs`）；`cli.server_sandbox` 两个参数都传；`agent.py` 改成 `skills_root=SKILLS_MOUNT if docker and not tool`，import 合并；`docs/setup.md` 两节都留。
     - 145（`0b64096`）：import 合并（加上 `BUILTIN_PLUGIN`、`SdkPluginConfig`）；`SKILL_MOUNTS_ENV` 和 145 无条件的 `server_env |= settings.tool_env()` 都留；`show_config` 用 145 的 overridden 注记，后面接 147 的 Claude Code 服务器列表。
     - 149（`e3407f0`）：只改 `web/`，没有冲突。
     - 合并后 `test_config_prompts.py`、`test_config_skills.py`、快照、隔离、`test_config_models.py` 全过，没有 XPASS。
- **`da-review main`（Codex），2 条：**
  - **P1 修了**：Docker 运行开跑前也检查挂进沙箱的 Skill 目录，有凭据文件、DuckDB 文件（按名字），或本次运行自己的 DuckDB 文件，就拒绝。
    - 和 148 的 `check_docs` 共用新函数 `check_mounted`。
    - 检查范围：`/skills` 那个目录（包括 `tool = false` 时代替内置 Skill 的 `[skills].dirs` 目录）；Skill 工具开时还有 `enabled` 选中的 `[plugins].dirs` 和 `[skills].dirs` 里的每个 Skill。路径先 resolve。
    - 测试：参数化 7 个用例，在 `71b6541` 的 `agent.py` 上全部失败，现在全过。
    - 内置 `skills/` 和 `skills-frozen/` 里没有凭据文件，也没有 `.duckdb` 文件，所以评测不会被这个检查拦。
  - **P2 没修**：插件自带的 MCP server 用不了。
    - 理由：spec 第 54 行只放行 `[mcp].servers` 和 `claude_code_config` 两处来源。要接上插件的服务器，得定允许列表的规矩，还得实测 CLI 对插件服务器的命名（`未确认`），这是 spec 层面的决定，交主会话定。
    - 改成在 `docs/setup.md` 写实情：工具不在允许列表里，`dontAsk` 下会被拒绝；CLI 会不会启动这种服务器标 `未确认`；挂了 Claude Code 服务器时 `strict_mcp_config` 是关的，插件的 stdio 服务器可能被启动并拿到 CLI 的整个环境。
- **`eng:code-review main`：**
  - **Standards 修了：**
    - 检查原先在 `EventLog` 打开之后才跑，被拒的运行会留下一个空事件文件；现在挪到 `check_docs` 旁边，从配置算，不再依赖 `RunPlugins`。
    - `/skills` 挂载原先没检查，现在检查。
    - 按目录来源反推 key 的代码，和对 `None` 的多余判断，都去掉了。
    - 测试里的局部 import 挪到文件顶部。
  - **Standards 没修**：`declared` 每次调用都重算，开销很小。
  - **Spec 没有缺项。** 没修的两条：
    - `config show` 不提示同名冲突：spec 只要求列出服务器和工具。
    - 那句 CLI 行为没有实测：已标 `未确认`。
  - 最后一个提交（`688f8c9`：resolve 路径、跳过 `enabled` 没选中的插件目录、文档标 `未确认`）是看过审查后自己补的，两道审查都没看过。
- **超出 Authority、请主会话接受：**
  - 把 148 的 `check_docs` 拆出 `check_mounted`：行为不变，提示文字只把"什么目录"做成参数。
  - `run` 开跑前多了一项 Docker 检查，每次 Docker 运行都会走，包括评测。
- **证据：**
  - `make check` 最后一次：3875 passed、3 skipped、34 xfailed、exit 0（`e3407f0`）。
  - `git diff main...HEAD -- tests/acceptance tests/fixtures` 只有删掉的 6 行 `TICKET_147` 标记和 1 个空行。
- **过程说明**：`make check` 一次只跑一份，但前后跑了 5 次，原因是 main 动了两次、审查又带出修改。有两次跑到一半我改了工作区；其中一次结果作废，另一次中途停掉，最后两次是在干净的已提交状态上跑的。
- 2026-11-28（主会话）：`check_mounted` 从 148 拆出、Docker 运行多一项开跑前检查，接受。Codex P2（插件自带的 MCP 服务器）由主会话定（`decisions.md`"主会话定"第 10 条）：声明了 MCP 服务器的插件拒绝（退出 2，点名插件和文件），支持插件的 MCP 服务器进后续清单；等 PR 上 Codex 对当前 head 的意见一起作为退回第 2 轮。
- 2026-11-28（主会话）：退回第 1 轮核查：CI 绿（`e3407f0`）；Codex 在当前 head 1 条新 P2（另一条是第 1 轮已修的旧意见）。**退回（第 2 轮，最后一轮）：在原分支 `worktree-147-skills-mcp-plugins` 上接着修**：
  1. **方言替换后注入了被禁用的 Skill**（`src/data_agent/config.py:808` 附近）：Postgres 运行 `preload = ["duckdb-sql"]`、`disabled = ["postgres-sql"]` 时，配置检查只比字面名字、放行，`injected_skills()` 经 `with_dialects()` 把 `duckdb-sql` 换成 `postgres-sql`，把明确禁用的 Skill 全文注入系统提示词；带插件前缀的禁用名和多数据库运行同理。改成在知道运行的方言后，用替换后的预载列表对照禁用列表：命中时拒绝（退出 2，点名 Skill 和键），不悄悄跳过。配修复前会失败的单元测试（含带前缀、多数据库）。
  2. **声明了 MCP 服务器的插件拒绝**（`decisions.md`"主会话定"第 10 条）：插件目录里有 `.mcp.json` 或清单里有 `mcpServers` 时退出 2，点名插件和文件；`docs/setup.md` 改写这一节（去掉"可能被启动、拿到整个环境"的未确认描述，写明现在拒绝、支持在后续清单）。配单元测试。
  - 先 merge origin/main（157 已合入，只有 `tests/acceptance/` 和工单文件）。
- **2026-11-28 (ticket agent, return round 2):**
  0. **Merged origin/main** (`f27f114`, the merge-base was `e61e798`): no conflicts. local `main` has since moved to `326f181`, so the main session merges once more before pushing.
  1. **A preload whose dialect swap lands on a disabled Skill is now refused** (`agent.injected_skills`).
     - `run()` calls it before the events are written. If the swapped preload hits `[skills].disabled`, the run gets a ConfigError, the CLI exits 2, and the message names the Skill and both keys. A Skill named with its plugin prefix counts too.
     - Test: `test_a_preload_whose_dialect_swap_names_a_disabled_skill_is_refused`, 4 cases: Postgres, the `data-agent:` prefix, and two with several databases. It failed on the old code (`DID NOT RAISE`).
     - Also tested: the run is refused before any event (`test_a_run_whose_preload_swaps_in_a_disabled_skill_is_refused_before_its_events`), and a swap that misses the disabled list is kept.
  2. **A plugin that declares MCP servers is now refused** (`plugin_servers` / `check_plugin_servers`, decisions.md "主会话定" item 10).
     - Refused when the plugin has `.mcp.json` at its root, or `mcpServers` in its manifest. This covers the plugins `[plugins].enabled` keeps, with the Skill tool on or off. Exit 2, and the message names the plugin and the file.
     - Checked early in `run()`, and also inside `run_plugins`.
     - Tests: 4 parametrized cases (file or manifest × tool on/off); a plugin `enabled` leaves out is not refused; the run is refused before any event. All failed on the old code.
     - `docs/setup.md` now says this is refused and that support is in the backlog. The "may be started and get the whole environment" text marked `未确认` is gone.
  3. **Real runs** ($0, `--sandbox local`, refused before any session), after the last commit:
     - `preload = ["postgres-sql"]`, `disabled = ["data-agent:duckdb-sql"]`, DuckDB run → `data-agent run: error: skills.preload: duckdb-sql (with its dialect Skills swapped for those of the run's databases: duckdb) is also in skills.disabled; take it out of one of them`. Exit 2, no events directory.
     - A plugin whose manifest has `mcpServers` → `data-agent run: error: plugins.dirs: the plugin 'acme-tools' declares MCP servers (<tmp>/acme/.claude-plugin/plugin.json), which a run does not support yet; …`. Exit 2, no events directory. Run with `.mcp.json` instead, it gives the same result naming `<tmp>/acme/.mcp.json`.
- **`da-review main` (Codex): 3 P2s, all on code from earlier rounds of this ticket, all fixed (`cdafa38`):**
  - **Masking a `${VAR:-default}` fallback:** fallbacks were read from the JSON text, so a fallback holding a quote, a backslash or a non-ASCII character was registered in its escaped form and never masked. It is now read from the raw strings (`external_mcp.config_strings`). The test failed on the old code.
  - **Plugin Skill directories that link outside the plugin:** Docker mounted only the plugin root, so the link pointed at nothing inside the sandbox. The real directory is now also mounted read-only (`linked_skill_dirs`), and `check_skill_mounts` checks it for credential and DuckDB files. Both tests failed on the old code.
  - **Reading a Skill's own files:** with the Skill tool on, the guard's `read_dirs` now gets every Skill mount, both the path the Skill names and the real path. Read, Glob and Grep are allowed there; Write is denied, and credential files are still refused. The test failed on the old code.
- **`eng:code-review main`:**
  - **Fixed (`4311b02`):**
    - **Linked Skill mount path:** it was mounted at its real path, but the sandbox follows links from the plugin path as given, so a relative link under a linked path (`~/plugins` → elsewhere) still pointed at nothing. It is now mounted where the link points as written. The new test failed on the old code.
    - **"Plugins `enabled` keeps" rule:** it was written in three places; the two checks now share `loaded_plugin_dirs`.
    - **Error wording:** it always said "dialect Skill", even for a Skill that is not one.
    - **Test helper:** `mkdir() or …` is now two plain lines.
    - **Docs wording:** they now say the file tools can read the whole plugin directory, and that the DuckDB check runs only before a Docker run starts.
  - **Not fixed:**
    - **The guard's denial text still names only the docs directories** (`workspace_guard.py:464-470`): that file is outside Authority.
    - **`check_plugin_servers` runs twice:** the early call in `run()` keeps a refused run from leaving an events file. The call inside `run_plugins` covers `build_options`, which can be reached without `run()`.
    - **`run()` calls `injected_skills` only for its exception:** the swapped names are worked out in that one function, so a separate check function would only pass the call on.
    - **`agent.py` size / a separate plugin module:** a new file is outside Authority.
    - **No CLI test asserts exit 2:** ConfigError → `parser.error` is the path every other refusal uses (`cli.py:1018`), and the real runs above show exit 2.
- **Outside Authority, for the main session to accept or reject:** the `read_dirs` passed to `workspace_guard` in `build_options` now include the Skill and plugin directories. This came from a Codex finding, and no spec line asked for it. It widens what the file tools can read: the whole `[plugins].dirs` directory, hooks and agents included. A local run does not check those directories for DuckDB files, the same as the docs directories (148).
- **Evidence:**
  - Last `make check` (on the tree committed as `4311b02`): 3901 passed, 3 skipped, 121 xfailed, 0 XPASS, exit 0; web 465 passed.
  - `git diff main...HEAD -- tests/acceptance tests/fixtures`: only the 7 deleted lines for the `TICKET_147` marks.
- **Process note:** `make check` ran three times, one copy at a time, once after each fix commit. The output is in `/tmp/147-r2-check{,2,3}.log`.
- 2026-11-28（主会话）：`read_dirs` 加上 Skill 和插件目录（超出 Authority）接受（`decisions.md`"主会话定"第 12 条）。主会话合并 origin/main（153）解 `config.py` 一处冲突：保留本工单的 `check_skill_keys` 和 153 的 `is_cloud`、`Lock`、`locks` 签名；ruff、format、basedpyright 通过，`test_skill_plugins.py`、`test_server_mode.py`、`test_config_skills.py`、`test_cloud_locks.py`、`test_cloud_startup.py`、`test_config_load.py` 156 passed；全量交 CI。
- 2026-11-28（主会话）：CI 绿（`eba6f5e`）；Codex 在当前 head 1 条新 P2（Claude Code 服务器的连接串没按组成部分打码），本工单已用完 2 轮退回，转新工单 166，作已知限制合入；另两条是已修的旧意见。PR #157 squash 合并（`4c465f8f74c4cbb33e620f0bedd139b2a930513b`）。Status done。
