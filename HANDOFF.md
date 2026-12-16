# HANDOFF — 通用 data agent 求职项目

> **当前状态（2026-12-12）：计划里的功能线全部做完，Memory 工单 174–184 也都 done（最后一个 PR #190，2026-12-11 合并）。榜单：DAB 已上榜，维护者 2026-12-01 在他们的 PR #150 里按 0.7421 加入，并关了我们的 #144；他们重新打分，和我们的分层 Pass@1 一致，没发现答案泄漏，两条说明写进了报告 Limitations。data-eng-bench #20 仍 open，2026-11-15 后没有动静。LiveSQLBench 2026-12-06 已提交，等上榜。2026-12-12 服务器部署升级到 `059211f`（设置库备份 `/srv/data-agent/runs/settings.sqlite.bak-20261212`），部署后的真实检查做完：159 第 1 项、160、161 第 1–4 项、162 单身份部分全部通过，结果在各工单 Comments；161 的 `disabled_models` 一步在固定模型的部署上测不了。第二个 Slack 账号的检查（159 第 2、3 项，162 多人部分）2026-12-13 做完。154：人建了私有测试仓库 `kevinWangSheng/data-agent-context-test` 的只读令牌，已写进服务器密钥文件 `DATA_AGENT_GIT_TOKEN`（7 天有效），2026-12-13 线上检查通过（工单 154 Comments），git 配置已撤回。人 2026-12-13 定：榜单 PR（data-eng-bench #20、LiveSQLBench）不催，提过即有证据；161 第 5 项（Telegram/Discord）继续暂缓；浏览器扩展不配令牌，重连时人点"允许"；视频后面再讨论。浏览器自动化：`playwright-cdp` 已改成 `--extension`，连人自己的 Chrome（Default 配置）。下一步之后照 plan §10 做展示类：视频 → 博客（可选）→ 中文版 → 求职材料。**
>
> **2026-12-13 展示类已和人逐项定完，全文在 `docs/plan.md` §10 第 23 项下面（视频、博客、中文版、求职材料）。执行顺序：① 把 LiveSQLBench 补进 `docs/report.md`（遗漏）→ ② 并行：视频（GPT-6.3 Astra 用 `codex exec` 做；先试 `xhigh` 能不能用、核实 Remotion 许可证、在服务器上跑 3 条新的真实运行）、博客初稿（Opus 子 agent 写，注明出处）、`README.zh-CN.md` → ③ 项目素材全量提取，写到 `~/dev/resume/records/agent/data-agent.md`（可和 ② 并行）→ ④ 视频嵌进博客和 README，人确认后 push `my-blog`。需要人的只有两处：Slack 那段如果自动录不了要人手动录屏；博客发布前要人确认。**
>
> **2026-12-16 展示类已全部发布（第 23 项完成）**：博客 https://kevinwangsheng.github.io/my-blog/notes/data-agent/ （my-blog 提交 "feat(notes): add data-agent showcase post with videos"，含两篇子文）；主视频和 4 个短片进 release `showcase-video-2026-12`；4 个短片另传为 GitHub 附件嵌进 README 中英版（`d1a122f`）。已匿名在线核对：博客 3 页、5 个视频和图片 200 且字节数与本地一致，README 4 个视频匿名可播放。

> **2026-12-13 进展：③ 已做完**：`~/dev/resume/records/agent/data-agent.md`（主文档 §0–§7，2,613 行）加附录 `~/dev/resume/records/agent/data-agent/features-A..D.md`（功能逐工单细节），只在本机。做法：6 个 sonnet 子 agent 按来源提取 → opus 合并、统一冲突（DAB 三个分数的标签、README 里过时的 PR/测试数）→ 上下文干净的 sonnet 核对：引用文件与行号都存在、§0 全表和约 100 条数字抽查无错、无密钥与留出集逐题细节。未确认项在其 §7。① 已做（`1fe0cd5`）。② 进展（2026-12-15 更新）：视频 5 支全部用真实素材做完（含 Slack + Memory 自动录屏），两轮独立逐帧验收通过；博客已嵌视频、删掉出处注释（带注释原稿在会话 scratchpad），本机预览通过；README 视频位已提交（`e77f675`，短片位是 `<!-- CLIP_URL:... -->` 占位，发布时换成 GitHub 附件地址，主视频进 release `showcase-video-2026-12`）；Pages 已重新部署，613 个文件逐个核对一致；服务器 `video-runs` 已删。剩下唯一的人工关口：人看博客预览后确认发布（push my-blog、建 release、上传短片附件、push main）。以下为 2026-12-14 记录：`README.zh-CN.md` 和 README 统计修正已提交（`083fdf7`）；博客初稿在本机 `~/dev/my-blog/src/content/notes/data-agent*.md`（未提交，已核对出处，视频位置是占位，发布前删 src 注释）；视频：Remotion 工程 `video/` 已提交，成片在 `video/out/`（不进 git，`pnpm --dir video render` 重渲），主片 59 s、短片 4 个，独立逐帧验收过（隐私、数字无问题）；只差 Slack + Memory 四段素材（自动录卡在人 Chrome 的翻译扩展，手动步骤 `runs/video-raw/slack-manual-steps.md`），补到 `video/clips.mjs` 后重渲。待人：Slack 录屏方式；删服务器 `/root/data-agent/runs/video-runs/`（含 claude-config 副本，子 agent 被拦）；GitHub Pages 线上 205 个文件 0 字节（Pages 同步故障，非构建问题），重新部署待人批准。
>
> 旧状态（2026-11-29 晚）：LiveSQLBench 冲榜的准备做完了，下一个会话从派工开始，见下面"2026-11-29 LSB 冲榜交接"。

## 2026-11-29 LSB 冲榜交接（新会话先读这一节）

- **目标**：只用 DeepSeek，冲 LiveSQLBench 官网榜单 Base-Full v1（600 题：411 查询、189 管理）。Lite 270 题当开发集，Full 600 题当测试集。
- **依据**：决定全在 `.scratch/livesqlbench/decisions.md`（人逐项确认）；spec 与工单在 `.scratch/lsb-leaderboard/`（spec.md，工单 167–172）。只对这条线放开的规矩和保留的规矩在 decisions.md 开头。
- **DEB、DAB 不重跑**：配置改版后快照守门测试 23 passed，旧成绩有效；LSB 的改动只在 LSB 的层文件里。
- **派工顺序**：本地 main 已全部 push（`068c618`），直接并行派 167、168；之后 169（等 167、168）、170（等 167、168）、171（等 167）、172（等 168）。一律加 `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`。
- **人要做的**：① Full 的答案已到，已放到服务器（见下面"Base-Full 答案"）。② E0 开跑前给 DeepSeek 充值，总预算 ¥500（2026-11-29 余额 ¥28.46）。③ 最后的提交邮件由人发（主会话起草，队名和方法名人定）。
- **实验**：Lite 270 × 3 逐步叠加 E0–E4（spec "实验"），每步约 $9.5；Full 600 × 3 约 $21。用到预算 80% 或单步超估算 30% 时停下报告。
- **P0 已做**：旧留出集 120 题的失败归类结果在 decisions.md "P0 结果"，交给 171 写 Skill。
- **170 已定**：写库凭据必须和 agent、沙箱隔离（人 2026-11-29 定）。机制用数据库里的 SECURITY DEFINER 函数（无口令）；170 写好权限计数后会停下交回，主会话在服务器上跑计数，推翻函数方案的前提就在 Comments 写"改 B"（服务容器），不再问人。AGENTS.md、ADR-0010 的规则文字已改。170 为 ready-for-agent，等 167、168。
- **派工前先审工单**：spec 和 167–172 是子 agent 写的、改了两轮，本会话只抽查了开头。新会话派工前派一个上下文干净的只读子 agent 审 167、168：逐条核对 文件:行；找前几轮留下的过时说法；查 `evals/` 里读 `version` 事件 `config` 的地方（叠了层后它是最后一个层文件名，如 `sources`）：`evals/report.py:275-300` 合并要求同一 config，`evals/selection.py:152-171` 比较各报告的 config，`evals/attribute.py:440`、`evals/export.py:506,571`、`evals/dab.py:692` 也读它。
- **P0 逐题报告**：本机 `runs/lsb-p0/`（`group-*.json`、`tasks.json`，不进 git），171 和 E4 用。
- **Base-Full 答案**：人 2026-11-30 收到 `livesqlbench_base_full_v1_gt_kg_testcases_20260613.jsonl`（卡上写的最新版）。2026-12-01 主会话已放到服务器 `../da-benchmarks/livesqlbench-full-answers.jsonl`（168 约定的位置，权限 600）：600 行，sha256 `95f61859…a636413b` 和本机一致；去掉清单的 `lsb-` 前缀后，id 和 `evals/lsb-leaderboard.json` 的 holdout 600 个完全相同；189 道管理题，412 道没有测试用例（411 道查询题用标准 SQL 判分，外加上游 #14 的 `insider_trading_M_7`）。服务器上还没有 `livesqlbench-full/` 目录，所以 Full 的数据和任务还没准备。下一步由执行会话照 168 最后一条 Comment 做：查磁盘，`benchmarks`，再 `check`。不要在 Lite 实验运行中途重跑 `benchmarks`。
- **服务器**：本会话在 `/tmp` 留的 `lsb-ho-nv.*`、`lsb-assets.*` 已删。

> 旧状态（2026-11-29 下午）：product-config、cloud-deploy、settings 工单全部合入，见"2026-11-29 编排结果"。以下为旧状态——（2026-11-27 夜）：派工已开始，见"2026-11-27 夜 编排交接"。以下为晚间状态：两条线。① LiveSQLBench 诊断（D1、D4 做完，D2/D3 暂停，待对齐）。② 产品配置 + 云端部署 + 设置界面：ADR-0011、ADR-0012，三份 spec（product-config、cloud-deploy、settings），工单 140–162 都已建好、对齐完，**到可以派工为止**；140、142、152 已开 PR 未合并。下一个会话从派工开始。详见"2026-11-27 交接"。**
>
> 先读：`AGENTS.md`；`docs/plan.md` §10（一期各项和结果）；`docs/report.md`（分数、消融、失败归因）。
> 2026-11-01 到 11-22 的逐日进度记录已从本文件移出，原文见 `git show 9493448:HANDOFF.md`；各项结论以 ADR（尤其 ADR-0004、0005、0008 的各个 Update）、工单 Comments 和 plan §10 为准。

## 2026-11-29 编排结果（新会话先读这一节）

- **product-config、cloud-deploy、settings 三条线的工单全部 done**：141、143–149、151、153–155、157–166（156 wontfix）。PR #149–#170 都已 squash 合并，worktree 和分支已删；main 与 origin 一致。
- **主会话代人定的事**记在 `.scratch/product-config/decisions.md` 末尾"主会话定"1–22（人可推翻）；"145 实测后定"1–4 是人定的。
- **后续清单**（排在后面）：`decisions.md` 的"后续"一节和"主会话定"第 8、10、22 条、第 7 条（是否总是 strict 要改 141 的验收测试，归对齐会话）、第 18 条（多 Slack 工作区的 Sign in with Slack）。
- **收尾（2026-12-07）**：本地只剩 main 和未合并分支 `perf/lsb-tail`（`57b78de`：LSB sources 层把 `sandbox_exec` 限到 60 秒、删没用的 `model_entries`，无 PR，worktree 已删）；进后续，下次跑 LSB（如申请 Verified）时再定合不合。GitHub 上已合并 PR 的 26 个 `worktree-*` 分支已删。服务器：删了 `/tmp` 里 4.2 GB 的 `data-agent-*` 临时目录和临时脚本、`~/lsbq`、旧检出 `~/data-agent-t100-main`（它的 `runs/t100-main-dev-full` 移进了 `~/data-agent/runs/`），清了 5.5 GB 构建缓存，空闲 33 → 40 GB；LSB 当前镜像（tag `48dd1fa3812a`）、DAB 数据库容器和 `da-benchmarks/` 都保留。服务器仓库停在 `25c83c0`（detached）。
- **IM 只做 Slack**（人 2026-12-06 定）：Telegram（132）、Discord（133）的真实平台验收和 161 第 5 条暂缓，进后续；132、133、137 改 done。Slack 机器人 11-25 已真实验收（131），算做完；之后加的 137 Slack 部分、159 登录、161 第 1–4 条归入下面"部署后的真实检查"，部署时一起做。
- **只能部署后做的真实检查**：真实 Slack 应用的登录（159）、IM 的 `!configure`/公告/线程覆盖/运行链接（161）、设置页（160）、会话可见性（162）、私有 git 仓库加令牌（154）。步骤在各工单最后的 Comments。
- **并发**：本机一次 2 个工单 agent，内存够时 3 个；要 Docker、集成测试、真实运行的检查在服务器上做（`scripts/da-remote`，仓库里的那份）。

## 2026-11-27 夜 编排交接（新编排会话先读这一节）

**主会话只编排**（人 2026-11-27 定）：执行和验证都交给工单 agent 或子 agent；验证通过就合并，验收测试工单（141、151、157）也不再等人审，改由上下文干净的子 agent 把契约逐项对照 spec 核过、偏差为零再合，不能从 spec 推出的选择列进工单 Comments 供人事后看。

- **已合并**：140（#145）、142（#146）、152（#147）、150（#148），工单都是 done，worktree 和分支已删。main 与 origin 一致。
- **141 退回（第 1 轮）**：PR #149，分支 `worktree-141-config-acceptance-tests`（worktree 还在）。退回原因 9 条写在工单最后一条 Comment。Status `ready-for-agent`，在原分支、原 worktree 里接着修：`cd .claude/worktrees/141-config-acceptance-tests && CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0 claude -p --model opus --permission-mode auto "/implement <141 工单绝对路径>"`（加一句"被退回，照最后一条 Comment 修"）。修完后：CI、Codex（`runs/dispatch/watch_pr.sh 149 codex`）、服务器上 `/work` 挂载的 `python:3.12-slim` 快照复跑、上下文干净的子 agent 复核契约，都过了就合并，然后派 143。
- **决定**：`decisions.md` 末尾"调研后定"四条（Skill tar 复制进沙箱、孤儿清理按实例 id + 开机 id、`docs` 留在工作区外只读、快照守门只管迁移第一步），取证两份笔记 `docs/research/2026-11-27-sandbox-skill-mount-and-orphans.md`、`2026-11-27-context-docs-and-snapshot-guards.md`。已按它改了 143、144、146、147、148 的票、product-config spec 第 42 行，新建 cloud-deploy 163（等 147、152；155 等 163）。
- **派工顺序**：141 合入 → 143 → 144、145（145 等 143）→ 146（等 143、144）→ 147、148、149；cloud-deploy 151（等 143）→ 153（等 144、146、151）、154（等 143、147、148、151、152）→ 163（等 147、152）→ 155（等 152、153、163）；settings 157（等 143）→ 158（等 143、144、157）→ 159（等 153、158）、161（等 158）→ 160（等 158、159）→ 162。以各工单 `Blocked by:` 为准。
- **146 合入前不合入改 `skills/` 的提交**（快照守门，"调研后定"第 4 条）。
- **派工注意**：一律加 `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`（不加会在最后一轮 10 分钟后截停工单 agent 的后台子 agent，141 第一次就这样断的）；本机 main 不能有未推送提交；本机 Docker 磁盘满，要 Docker 的测试和真实运行交子 agent 用 `scripts/da-remote` 在服务器上跑，连续调用间隔 60–90 秒（会被 SSH 断开）。服务器已建好 `data-agent-sandbox` 镜像（2026-11-27，`efbaa2a`）。
- **Codex**：`da-review` 在工单 agent 里能跑（150、141 都跑了）；PR 上的 Codex GitHub app 能用，`watch_pr.sh <PR> codex` 自动请求并等结果，只认当前 head 上 `status: completed` 的审查。

## 2026-11-27 交接（先读这一节）

### ① LiveSQLBench：为什么留出集只有 35%

- 记录在 `.scratch/livesqlbench/spec.md` 末尾几节（D1 结果、D4 结果、三个 D4 补充）。
- D1（`lsb-dev-3`，60 × 3，`no-verifiers`）：开发集 52.8% ± 1.8，开发集看不到 35% 的症状，D1 关口触发，D2/D3 暂停。难度构成解释不了差距（开发集按留出集难度加权仍 53.9%）。
- D4（31 题、76 个错 trial，sonnet 子 agent 读轨迹）：过程（工具、超时、读资料）不是原因，错在对题意和公式的取舍；判分照上游会删 `DISTINCT`/`ROUND`，`IS DISTINCT FROM` 被改成语法错（已核实，`cross_db_10` 两次）；Skill 规则照做率 33%（前 N 名用 `RANK`），照不照做看不出影响分数。
- 工单 138（单次调用基线）、139（内联资料）已合并（PR #144、#143）；服务器 1 题冒烟通过。
- 待人定（对齐会话）：D2/D3 还跑不跑；是否看留出集按难度或按库的汇总分（ADR-0004）；判分清洗缺陷照官方保留还是修。

### ② 产品配置与云端部署

- 依据：`docs/adr/0011-product-config-and-eval-profiles.md`；对齐记录 `.scratch/product-config/decisions.md`（方向 1–9、Q1–Q8，人逐条确认的原话）；spec `.scratch/product-config/spec.md`、`.scratch/cloud-deploy/spec.md`；取证 `docs/research/2026-11-27-product-config-audit.md`（审计）、`2026-11-27-config-layering-local-cloud.md`（分层与跑榜）、`2026-11-27-chatbot-agent-config.md`（Slack 类 bot 的配置）、`2026-11-27-skill-tool-spike.md`、`2026-11-27-sandbox-in-container-spike.md`。
- **设置界面 + 数据库 + 平台身份（已对齐完）**：ADR-0012、spec `.scratch/settings/spec.md`、工单 `.scratch/settings/issues/157-162`；决定原话在 `decisions.md`"设置界面 + Slack 权限"一节（S1–S9）和"建 settings 工单时主会话定的细节"1–18；排在后面的事在"后续"清单。不再分一期二期。156 作废（wontfix），由 159、160 取代；144、151、153、155 已按 ADR-0012 调整。
- **工单状态**（都在 `.scratch/product-config/issues/`、`.scratch/cloud-deploy/issues/`）：
  - 140 三处安全默认：PR #145，in-review。Postgres 集成测试已在服务器上用临时容器跑过：14 passed（本机资源不够，以后这类测试都在服务器上跑，做法见工单 140 最后一条 Comment）。合并前还剩：工单里写的两次真实运行、CI 和 Codex GitHub app 意见。
  - 142 Skill 工具实测：PR #146，in-review。DeepSeek 下能用（模型自己从列表选 Skill，$0.046）；147 要显式把 `"Skill"` 放进 `tools`；推荐 Skill 目录按原路径只读挂进沙箱。
  - 152 容器里起沙箱实测：PR #147，in-review。挂 Docker socket 可行，只能用同名路径挂载；**155 的阻塞点**：产品镜像里 Skill 目录在 Python 包内、宿主机上没有，沙箱挂不进去（改 `src/` 让 Skill 目录可配置或每次运行复制，或部署层绕开）；另有孤儿容器清理在容器 pid 命名空间里会误判。
  - 141、143–151、153–155、157–162：已建票未派。起草时发现的问题已按 decisions.md Q8 和 settings 细节 1–18 处理；"留给下一个会话"四条见 decisions.md。
  - **派工顺序**（按依赖）：先 141（product-config 验收测试，人审合入）、140/142/152 的 PR 收尾；然后 143 → 144、145、146 → 147、148、149、150；cloud-deploy 151（等 143）→ 153（等 144、146）、154（等 143、147、148、151、152：端到端验收要 147、148 读到路径）→ 155（等 152、153）；settings 157（等 143）→ 158（等 143、144、157）→ 159（等 153、158）、161（等 158）→ 160（等 159）→ 162。验收测试工单的合并门已改，见 decisions.md"留给下一个会话"的处理结果。验收测试工单（141、151、157）都要人审后合入，之后的实现工单不能改它们。
  - 派工前要人审的契约：141、151、157 各自列出的契约（157 含临时覆盖的语法、Cookie 细节、路由）。
- 派工前提醒：本机 main 不能有未推送提交（`-w` 从 `origin/main` 建 worktree）；工单 agent 写不了主 checkout，回复由主会话抄进工单；前端工单（149、156）不用 Codex，派 Opus 审。

### 要人处理的本机清理

- 本机 colima VM 磁盘满（29.4G 用了 29.3G），本机资源不够：需要 Docker 的测试改在服务器上跑（见工单 140）。152 的 `volume-subpath` 一项实测因此没跑成。
- 152 失败构建留下的：`docker rm jovial_dijkstra && docker rmi 52cbbf487b61 16b32c86f809 1ce9b35fba76 279e99c8cc08`；它还 pull 了 `docker:cli`（212 MB）。
- `runs/spike-152-fast/`、`runs/spike-152-perm/`（`runs/` 不进 git）。
- 已合并可删的 worktree：`.claude/worktrees/138-lsb-single-shot-baseline`、`139-lsb-inline-assets`（PR #144、#143 已 MERGED）。

### 服务器

- 在 `aec89d6`，没有任务在跑；模型余额约 $4.48（`da-remote check`，D1 和 1 题冒烟之后）。


## 现状

- **plan §10 第 1–26 项**都已完成（第 23 项博客可选，没做）。工单全部 `done`，最后一批是 107、108、110（2026-11-22）。没有 `ready-for-agent` 的工单。
- **榜单提交**（都 open，对方没有评论）：
  - DAB：ucbepic/DataAgentBench #144，盲跑 0.7421（b7c6071），Tuned prompt 标否；轨迹在 release `dab-submission-2026-11-13`。换成盲跑的三步已做完（fork 分支在 d36cc71）。旧 release `dab-submission-2026-11-15`（第一次例外那轮的轨迹）保留不删：#144、README、报告都不引用它，删了不可恢复也没收益（人 2026-11-23 定）。
  - data-eng-bench：Snowflake-Labs/data-eng-bench #20，64.1% ± 1.6（ea740b5，no-verifiers，103 × 3）。
- **分数对应的代码版本**：README 和报告里的每个分数都标了 commit。DAB 在沙箱改造（工单 97–101）之后跑过一次全量（69a7e2b，0.7639，两次例外算 Tuned，不提交）；data-eng-bench 全量是改造前的 ea740b5，改造后的证据是工单 100 的跑分验收（开发集 full × 3 不低于 main，小样本不低于上次正式成绩）。110（1M 窗口、自动压缩）之后没跑过全量。
- **在线版**：`https://kevinwangsheng.github.io/data-agent/`，main 每次 push 由 Pages 工作流重新构建。
- **服务器**：在 71a5bcc，没有任务在跑。模型余额 ¥60.34（2026-11-23 收尾运行后 `da-remote check`）。

## 已定的规则（这一阶段新加的）

- 优化不再每轮跑全量（人 2026-11-23 定）：修复按 ADR-0008 只做单元测试、单题真实运行或目标题 × 3 初筛；开发集统一评估、DAB 全量、data-eng-bench 全量只在里程碑跑一次，且先经人批准。
- 不再针对 DAB 优化，榜上只留盲跑（ADR-0005 Update 2026-11-22）。
- 不再开"读 trace 再修"的一轮（2026-11-23 评估）：剩下的失败大头是题面和评分器不一致（ADR-0005 不允许针对题目写 Skill）和模型波动；前几轮修复准确率都在波动范围内（报告 Failure attribution）。重新考虑的条件：读到占比大（如 >10%）的新通用失败类型，或 DAB 改为可以提交新结果。

## 剩下的事

### 一期验收线对照（2026-11-23 核对）

| 验收线 | 现状 |
|---|---|
| DAB、data-eng-bench 超过裸基线（plan §4：配对 bootstrap 区间不含 0） | DAB 过（+4.09，+1.18 到 +6.88）。data-eng-bench 留出集没过：no-verifiers − baseline +5.6（−3.3 到 +15.6），full − baseline +1.1；103 题上 baseline 没跑过 |
| 消融拆出各层贡献 | 没过：5 个配置差值都不显著（报告"读不出方向"）；澄清层消融在二期；"失败归因自改进"成了开发流程，不是可开关的层。不补，照实报告 |
| 接任意 Postgres + dbt | 过：jaffle-shop 7/7（71a5bcc，full，$0.137，2026-11-23），写进 README Results 和报告 |

2026-11-23 讨论的结论：已跑过的全量都不重跑。103 题 baseline 不跑（混了调过 Skill 的开发集，估算还是不显著，未实测）。再开一轮优化也不建议：要显著需拉开约 10 分，前几轮修复都在波动范围内。唯一保留的判断入口（开发集配对分析）已做，没过开修复轮的线，data-eng-bench 和消融两条照实报告。

### 收尾的 1–4 项（2026-11-23 做完）

结果写在 plan §10 "2026-11-23 下一批的结果"、报告 Development set 一节和 Limitations、README Results。
1. 开发集配对分析：两个配置都系统性输给 baseline 的只有 2 题（6.7%），机制不同（rfm 内连接丢客户、tier-migration 题面歧义），不开修复轮。本机明细 `runs/dev-paired/summary.md`（不进 git）。
2. jaffle-shop：7/7，71a5bcc。本机 `runs/jaffle-main/`。
3. 110 在 dbt 上初筛：5/9 对 b7c6071 的 6/9，在波动内，单价持平；dbt trial 的上下文远没到压缩点，110 在 dbt 上不起作用。本机和服务器 `runs/t110-dbt-b/`（第一次运行在本机 `runs/t110-dbt-b.first/`）。
4. 收尾文档：本次提交。

### 下一步（新会话从这里开始）

5. **还没做、待人定的（2026-11-23 核对，一次讨论一个）**：
   - 录视频：plan 定了第 24 项对话界面做完再录，24 已完成，视频没录。
   - 博客（可选）：排在视频之后，给视频引流，没准备好就推迟。
   - 报告和 README 中文版：做不做待人定。
   - 求职材料：只排了顺序（冻结后做），内容没讨论。
   - 项目终点：2026-11-23 已定（plan §10）。顺序：可观测性（spec 已定，工单 111–114 待拆）→ 外部 MCP 接入（spec 已定，工单 115–117 待拆；不做对外暴露 MCP）→ 答案图表（spec 已定，工单 118–120 待拆）→ IM 入口（spec 已定，工单 121–124 待拆）→ 小范围自动改写 Skill（spec 已定，工单 125–126）→ LiveSQLBench（spec 已定，工单 127–129；标准答案由人发邮件申请，全量在里程碑由人批准） → 小范围自动改写 Skill → LiveSQLBench；上面的展示类最后做。Memory 已定做，方案和工单见 `.scratch/memory/spec.md`（ADR-0013）。2026-12-08 工单 174–181 全部合入（PR #178–#187）；服务器上真实模型 e2e 4/4 通过（`6adef83`）。2026-12-10 Slack 演示（M28）通过：服务器首次 Compose 部署（cloud，`fe8e5b8`，配置 `/srv/data-agent/config.toml`、密钥 `/etc/data-agent/data-agent.env`，由 `scripts/da-upload-secrets` 上传），https 走 Cloudflare quick tunnel（容器 `da-tunnel`，重启会换地址，要同步改 `public_url` 和 Slack 应用的 Redirect URL）；提议→网页批准→新对话用上定义，证据和三条新发现见工单 181 Comments。主会话定的 C11–C15 和两条"待对齐"（`replaces` 没法用、包装结果让 `run_facts` 的最后一行防护失效）在 `.scratch/memory/decisions.md`，交对齐会话。服务器仓库 2026-12-12 升到 `059211f`。
- 11-18 的 4 个清理分支（`cleanup-prune-features`、`test-cleanup`、`cleanup-prune-tests`、`cleanup-speed`）和 `chore/glossary-rename` 已由人定删除（2026-11-23，未合入；内容见 `6adb612`、`e84a615`、`0447ec4` 等提交，可能被 gc 回收）。
- **一期外的功能候选**（各 spec 的 Out of Scope，要做先在对齐会话讨论）：答案里出图表；查数任务读 dbt 模型说明当业务语义（现在只有验证者读 `target/manifest.json`）；在对话里做 dbt；对话总花费上限。其余（登录多用户、公网部署、MongoDB 连接器、Langfuse、LiveSQLBench、澄清层消融等）价值低或偏平台。

## 已知限制

- DAB 工具服务器偶发启动失败（全量 540 次里 2 次），原因未确认；107 之后每个 trial 留 `dab_server_stderr.log`，要等下次失败。服务器上启动约 7.4 s（导入 5.7 s）。这个文件也收 DAB `BaseTool` 的 INFO 日志，单 trial 约 172 KB。
- 110 之后 trial 不再在 177k 被拦，轨迹变长，单次花费上升（agnews q3 标价 $0.43 → $0.60）。抽样：stockmarket q2 3/5 → 5/5，agnews q3 仍 0/5（都答完了但全错，分类口径问题，未读轨迹）。压缩摘要由 deepseek-flash 写，可能丢任务细节。
- 服务器事件里 240 次 dbt `api_error` 全部出自 10-22 的 `dev-3`（共 450 个 trial），都是 `402 Insufficient Balance`，不是 bug。
- 对话页面 e2e（`make test-integration` 里，调真模型）的澄清用例偶发失败，原因未查；推测是模型输出波动，未确认。只记限制，不排修复。
- `runs/f18c/par.py`（运行目录里的一次性脚本，不进 git）对上次 exit 非 0 的任务不记日志就跳过。

## 操作提示

- 派工：`claude -p -w NN-<slug> --model opus --permission-mode auto "/implement <工单绝对路径>"`，输出写 `runs/dispatch/`；派工前本地 main 不能有未 push 的提交。工单会话 source 不了模型 env 文件，真实运行由主会话用 `scripts/da-remote` 做（用仓库里的版本，不用 `~/.local/bin` 的旧版）。
- `da-remote start` 不透传额外环境变量；要临时变量的运行用 `da-remote exec -- bash -c 'nohup env X=... ...'`（做法见工单 110 Comments）。连续多次 ssh 偶尔被断开，隔一会儿重试即可。
- 审查：`da-review`（Codex CLI）在这个账号上不能用，用 fable 子 agent 代替（见 memory）；Codex GitHub app 能用，没出审查时评论 `@codex review`。前端工单不用 Codex，见 AGENTS.md。
- 本机 Docker 是 colima，集成测试前先 `colima start`。集成测试设计为本机手动跑（CI 和服务器都不跑）；其中 32 个 Postgres 用例要 `DATA_AGENT_TEST_POSTGRES_URL` 指向一个本机临时库，没设就失败，不是代码问题。要跑时起一个临时 Postgres 容器再设这个变量（做法同 2026-11-23 的 jaffle 重跑：`docker run postgres:17`，绑 127.0.0.1，随机密码，跑完删容器）。
- 已合并的 worktree 和分支在 2026-11-23 清理完：本地和远端都只剩 `main`。

---

以下是立项时（2026-09）的背景，保留作参考；其中的榜单现状、对标数据是当时的快照，不代表现状。§6、§7、§9（当时的下一个决策点、待核实项、建议 skills）已经过时，已删除，原文见 git 历史。

## 0. 一句话

做一个开源、可自托管的**通用 data agent**，对标 **SignalPilot**，主语是 agent（skills 方法、验证子 agent、问/做策略、上下文策略、失败归因自改进），工具层复用现成，在四个公开榜单上出分并做消融。目的是求职作品集，目标岗位 **agent 应用开发为主**。

## 1. 目标与约束（用户原话归纳，已锁定）

- 求职用项目；面试官看的是 agent 能力项（抽查 2026 年 JD 关键词：任务规划、工具调用、上下文管理、长期记忆、多 Agent 协作、Agent 评测体系；无一提 text-to-SQL）。
- 领域：data agent，但要**通用**，不要小领域单点。
- 必须是 agent；agent 循环/记忆/上下文管理用第三方 SDK，不自造。
- **主语必须是 agent 的行为**，不是网关/执行链/后端能力；不要拿"后端出身适合"当论据（用户三次纠正同一漂移）。
- 要快：尽量复用对标项目代码；有现成 benchmark 或易自建的参考标准。
- 非 demo 判据：公开榜单分数 + 可复现 eval 与消融 + 系统规模与工程完整度。
- 只看项目是否过时/是否还新/是否可用，不看市场与商业。
- 考虑 MCP / skills 接企业已有资产。
- 资源：个人几台 Linux 服务器，无 GPU，无云数仓账号。
- **不设工期维度**：项目由 coding agent 实现，不问不估工期。
- eval/tracing/benchmark 是每个 agent 项目的标准配套流程，不是产品卖点。

## 2. 否掉的方向（别再绕回去）

| 方向 | 否决理由 |
|---|---|
| 单轮 text-to-SQL（含"受治理 text-to-SQL + 网关"） | 已被模型吸收；复杂度在工具侧；2023 类项目（Vanna 已归档）；JD 不认 |
| 多轮澄清 text-to-SQL（BIRD-Interact 为主体） | 读起来仍是 text-to-SQL；榜单 2025-04 后无更新 → 降为可选子能力 |
| 多步分析报告 agent（KramaBench/DABstep 为主体） | ChatGPT/平台内置；数据清洗才是大头；面试难答 |
| AI DBA 诊断修复 agent 为主体 | DBA-Bench 仓库 "Coming Soon" 未开源；只能当一个 skill |
| 治理网关 / 多库联邦 / 语义层建模工具 / 微调 | 工具侧或资源不允许 |

## 3. 项目定义稿（用户已确认"确定做这个项目"）

**定位**：开源可自托管通用 data agent；MCP 接数据库、dbt 项目、文档；skills 承载方法；验证子 agent 把关；四个公开榜单出分；消融说明 agent 每层贡献。

**场景**：分析师/工程师给业务问题或数据任务，agent 探索多个数据源、必要时向人澄清、执行、自检、交付。三类任务：跨库查数与整合；分析工程（改 dbt 模型/修数据 bug）；SQL 与 CRUD 管理操作。

**agent 侧五块（全部工作量所在）**
1. skills：每类任务的做事方法（探索到什么程度、何时动手、何时停）。
2. 验证子 agent 协议：审哪几项、只改 FAIL、改完再审、停止判据。
3. 问与做的策略：何时澄清、问什么、预算怎么花。
4. 宽 schema 上下文策略：先取什么、跨步骤记什么，不整库塞上下文。
5. 失败归因驱动的自改进：按失败类型改 skills/策略；成功口径沉淀回记忆。

**复用不做**：agent 循环与记忆 = Claude Agent SDK；治理网关、MCP server、沙箱 = SignalPilot 现成实现；上下文层参考 ktx。

**交付物**：仓库（agent、skills、验证协议、Harbor 接入、eval 与消融脚本、trace 进 Langfuse）；四榜分数与提交记录；失败归因与消融报告。

**验收线**：DAB 与 data-eng-bench 上超过 Claude Code 裸基线；消融表能拆出五层各自贡献；agent 能脱离榜单接任意 Postgres + dbt 项目跑。

**不做**：语义层建模工具、多库联邦引擎、微调、治理网关产品化。

## 4. 对标与参考代码（2026-09-20 核过）

| 项目 | 许可 | 状态 | 拿来干什么 |
|---|---|---|---|
| SignalPilot 主仓库 https://github.com/SignalPilot-Labs/SignalPilot | Apache-2.0 | 2026-03-31 创建，2026-09-17 推送，Spider2-DBT 官方榜 #1 65.6（#2 JetBrains Databao 60.29） | 治理网关、40 个 MCP 工具、11 连接器、`benchmark/`（Claude Agent SDK 写的评测管线）直接复用 |
| SignalPilot 插件 https://github.com/SignalPilot-Labs/signalpilot-plugin | Apache-2.0 | 25 个 SKILL.md（约 2,800 行）+ `agents/verifier.md`、`value-verifier.md`、`notion-verify.md` + dbt-workflow 的 scan/validate 脚本 | skills 结构与 8 步 dbt 工作流照抄；验证协议（表存在/列完整/行数与 fan-out/基数；数值交叉核对）逐条可抄。注意验证 agent 依赖其 MCP 工具（map_columns、audit_model_sources） |
| ktx https://github.com/Kaelio/ktx | Apache-2.0 | 2026-05-10 创建，1,600★，2026-09-11 推送 | 上下文层（join 图、指标定义、文档矛盾标记）→ MCP 的做法；它无任何公开分数、无 eval |
| nao https://github.com/getnao/nao | 主体 Apache-2.0 + 文件级企业条款 | 1,670★，2026-09-18 推送 | `nao test`（yaml 问题+期望 SQL）eval 骨架、chat UI、Slack |
| agno/dash https://github.com/agno-agi/dash | Apache-2.0 | 2,268★，2026-07-10 推送（2 个月未动） | 五类 eval 骨架（accuracy/routing/security/governance）|
| Wren AI https://github.com/Canner/WrenAI | 核心 Apache-2.0 | 17.7k★ | 语义层、LangGraph/Pydantic AI SDK；evals 目录空壳 |
| BIRD-Interact-ADK https://github.com/bird-bench/BIRD-Interact/tree/main/BIRD-Interact-ADK | MIT | 三微服务（agent/user_simulator/db_env） | 澄清策略参考：一次 ask 只解一个歧义；模拟器拒答 schema 问题；预算 6+2×歧义+2×耐心；ask=2/submit=3/探针 0.5–1 |

剔除：pandas-ai（2025-10 后停更）、Chat2DB（转数据库客户端）、Metabase Metabot（商业许可目录）、DB-GPT（7 包太重，solo 对标成本高）。

## 5. 评测组合（全本地可跑，GT 可拿）

| 榜 | 测什么 | 接入 | GT | 现状 |
|---|---|---|---|---|
| DAB (UC Berkeley DataAgentBench) https://github.com/ucbepic/DataAgentBench | 54 题/12 数据集/PG+Mongo+SQLite+DuckDB；跨库整合、脏键 join、非结构化抽取；Pass@1 | `common_scaffold/` 自带 DataAgent.py 与只读工具；输出 JSON 走 validate；PR 附轨迹上榜 | 仓库内 | 最活跃 agent 榜：39 条，最新 2026-09-13，榜首 0.9467；需本地 PostgreSQL ≥17.5 + MongoDB 8；许可未确认 |
| LiveSQLBench-Lite https://github.com/bird-bench/livesqlbench | 270 题（180 SELECT + 90 CRUD），Postgres docker | LiveSQLBench-CLI（Harbor，`--agent-import-path` 接自定义 CLI agent，需自建 agent 镜像）或 LiveSQLBench-Agent（ADK，替换 system_agent 服务） | 邮件 bird.bench25@gmail.com 标题 `[livesqlbench-base-lite GT&Test Cases]` 自动回 | 榜首 48.0（2026-05），榜上有 Claude Code / OpenHands 条目可对比 |
| data-eng-bench (Snowflake Labs) https://github.com/Snowflake-Labs/data-eng-bench | 103 个 dbt 数据工程任务，pytest 逐行比对 | Harbor 原生，`DB_TYPE=duckdb` 完全本地，有 30 题快速子集 | 仓库内 | Harbor Hub 在线榜；Claude Code+Opus 5 69.6%，Cortex Code 73.8%，Codex 60.5% |
| DABstep https://huggingface.co/spaces/adyen/DABstep | 多步分析事实题，quasi exact match | 输出 JSONL 上传表单 | dev 公开，全集私有 | Validated 榜已关（v2 将出），只能上 Unvalidated；当 smoke test |

可选：BIRD-Interact（澄清能力消融用；榜停在 2025-04）；ADE-bench（dbt Labs，Apache-2.0，接自定义 agent 要改 harness）。不能用：Spider2-Snow/Lite（云账号，Snowflake 账号 2026-08 中断）、DBA-Bench（未开源）、Data Intelligence Index（只评模型无 harness）。

Harbor = Terminal-Bench 团队的容器化 agent 评测框架（Apache-2.0，`uv tool install harbor`），同一份 agent 可复用于 LiveSQLBench-CLI 与 data-eng-bench。

## 8. 证据来源

- Data Agent 全景调研（2026-09-07，含 Codex 换模型复核）：https://claude.ai/artifact/LTjfDy1iujQvwAo6hdgsiE
- BIRD-Interact 论文 v3（2026-03-24）arXiv 2510.05318：>80% 失败源于歧义未解决；强 agent 先探索后提交、ask/submit 与探针均衡。
- DBA-Bench arXiv 2607.22165：Safe Pass 最佳 17.9% vs 人类 93.4%；仓库 https://github.com/TanJI-C/DBA-Bench "Coming Soon"。
- 两路子调研原文（开源项目扫描 20 仓库；benchmark 扫描 13 项）在原会话中，结论已并入第 4、5 节。

## 10. 协作方式（用户偏好）

- 规划一个决策点一个决策点推进，先证据后结论；别顺从式复述，要带审视。
- 决策阶段不写代码；口径、验收、分期确认后再执行。
- 简短优先；"最佳实践"类问题直接给一个答案。
- 读过 README ≠ 验证过；未核的一律标"未确认"。

## LSB 实验结果（Lite 270 × 3，dev）

| 步 | 层 | 总分 | query | management | 计费 | 运行 |
|---|---|---:|---:|---:|---:|---|
| E0 | sources | 49.9 ± 0.8（404/810） | 41.7 | 66.3 | $9.74 | `runs/lsb-e0`，`ce7656f`，infra 0，readiness clean |
| E1 | + trial-write | 50.4 ± 0.8 | 41.1 | 68.9 | $10.74 | `runs/lsb-e1`，`ce7656f`，readiness clean |

对 E0 按题配对 bootstrap（95%）：total +0.5 [-1.9, +2.8]（`evals compare` 同值）；query -0.6 [-3.5, +2.4]；management +2.6 [-0.7, +6.3]；都不显著。照保留规则（点估计变高、没有某类明显变差）**保留 trial-write**。

| 步 | 层 | 总分 | query | management | 计费 | 运行 |
|---|---|---:|---:|---:|---:|---|
| E2 | + skill | 56.9 ± 0.7（461/810） | 51.5 | 67.8 | $10.23 | `runs/lsb-e2`，`ce7656f`，infra 0，readiness clean；`--budget 12.5`（余额不够 15.5），计费过了 80% 线但 810 个 trial 都跑完 |

对 E1 按题配对 bootstrap（95%）：total +6.5 [+3.5, +9.9] **显著**（`evals compare` 同值）；query +10.4 [+6.1, +14.8] **显著**；management -1.1 [-4.8, +2.2] 不显著。**保留 skill**。

| 步 | 层 | 总分 | query | management | 计费 | 运行 |
|---|---|---:|---:|---:|---:|---|
| E3 | + docs-in-prompt | 57.8 ± 0.7（468/810） | 53.0 | 67.4 | $10.40 | `runs/lsb-e3`，`ce7656f`，infra 0，readiness clean |

对 E2 按题配对 bootstrap（95%）：total +0.9 [-1.4, +3.1]（`evals compare` 同值）；query +1.5 [-1.1, +4.1]；management -0.4 [-4.4, +3.3]；都不显著。照保留规则**保留 docs-in-prompt**。E0–E3 合计计费 $41.11。

| 步 | 层 | 总分 | query | management | 计费 | 运行 |
|---|---|---:|---:|---:|---:|---|
| E4 | + E4 规则（LSB Skill，工单 173） | 58.4 ± 0.7（473/810） | 53.5 | 68.1 | $10.86 | `runs/lsb-e4`，`25c83c0`，infra 0，readiness clean；没有新层文件，改的是 `lsb/skill.toml` 引用的 Skill；先因余额不足预检拒跑一次，充值后跑完，中途没停 |

对 E3 按题配对 bootstrap（95%）：total +0.6 [-1.4, +2.7]（`evals compare` 同值）；query +0.6 [-1.7, +3.0]；management +0.7 [-3.0, +4.8]；都不显著。照保留规则**保留 E4 规则**。E0–E4 合计计费 $51.97。下一步照 spec "实验"：E5 可选（人定），之后 Full 600 × 3 一次。

人 2026-12-03 定：跳过 E5；总预算从 ¥500 提到 ¥650（约 $89），因为按 E4 实价（$0.0134/trial）Full 约 $24，原预算不够；Full 单步停止线 $31.2（估算 +30%）。Full 用 `25c83c0`（E4 的定稿配置）。

2026-12-04：Full 准备通过（600 题、244 表、22 个库的 docs 都在 102400 字节内）。开跑 32 分钟后按停止线预判停下：Full 每 trial 原价约 $0.036（E4 约 $0.023），全峰时会到 $63–66。人定：从 2026-12-04 10:00 UTC 起只在非峰时续跑（峰时 01–04、06–10 UTC 周一到周五，`evals/spend.py:33`），Full 停止线改为 $40，估计 $32–34。已花 $0.84，`runs/lsb-full` 续跑。

## LSB Full 结果（Base-Full v1，600 × 3，留出集，只看汇总）

`runs/lsb-full`，`25c83c0`，E4 定稿配置（no-verifiers + sources、trial-write、skill、docs-in-prompt 四层），2026-12-06 02:10 UTC 跑完，exit 0。

| 次 | 合计 | query（411） | management（189） |
|---|---:|---:|---:|
| 1 | 39.8 | 35.3 | 49.7 |
| **2** | **41.5** | **36.5** | **52.4** |
| 3 | 40.7 | 36.0 | 50.8 |
| 均值 ± sd | 40.7 ± 0.8 | 35.9 ± 0.6 | 51.0 ± 1.3 |

- 汇总 732/1800；pass@2 0.443、pass@3 0.463。计费 $29.62（原价 $58.42，1778/1802 个事件文件在非峰时）；infra 3 个已重跑；readiness clean；中途没停。全项目合计约 $81.6（¥650 内）。
- 提交：照决定 22 交汇总最好的一次 = **第 2 次**。本机 `runs/lsb-full/submission/attempt-{1,2,3}.jsonl.gz`（没打开）。导出报 pred.json 缺 10、修复 1（3 次合计）。
- 服务器磁盘 2026-12-06 已清到 33 GB 空闲（删了 LSB 旧镜像 tag `ae9b0990638c`、`65fdda0d463b`、`65309ca13587` 和全部未用的构建缓存；当前 tag `48dd1fa3812a` 保留）。
- 提交：人 2026-12-06 发出邮件（队名 shenghui，方法名 sh-da，附第 2 次；草稿在本机 `runs/lsb-full/submission-email.md`）。README 已写 3 次分数和均值（`7ff2c25`）。等上榜后把 README 的 "pending listing" 换成榜单链接；Verified 以后再申请。
