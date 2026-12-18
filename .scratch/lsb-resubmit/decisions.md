# LSB 重新提交：决定记录

人与主会话在 2026-12-17、2026-12-18 对齐，是本线唯一依据。

## 背景
- 2026-12-17，BIRD 拒收 sh-da 的 LiveSQLBench Base-Full v1 提交（run 2，41.5%）。原因：
  - agent 的 `sandbox_exec` 跑在 Harbor 任务容器里（`--sandbox local`），容器能访问公网，agent 从 huggingface.co 和 github.com 下载了题库（含 sol_sql、normal_query）；
  - 顶层 `cost`（实扣、错峰 5 折）是轨迹 `total_cost_usd`（标价）的一半。
- 已核实：受保护字段只在外部请求之后出现，没有本地泄露路径（attempt 1/2/3 分别有 30/41/30 个 trial 发起了外部请求，2026-12-18 扫描）。
- 官方提交指南（全文已读）：`cost` 为 "based on the API pricing from the model provider or OpenRouter"，没有网络规定；离线标准只出现在拒稿信里。官方 LiveSQLBench-CLI 框架本身让 agent 在 main 容器里直连模型 API。

## 已定
1. **代码版本**：用当前 main 加本线的修复，不回到 25c83c0。前提已核实：25c83c0 之后 `src/` 的改动只有 memory（4 个提交），memory 在所有评测入口强制关闭（ticket 175）；`evals/` 只改了 `dab.py` 4 行。
2. **出网**：只放行模型 API 的主机名，从 `DATA_AGENT_BASE_URL` 取（不写死 DeepSeek）；榜单运行不开 tracing。不事先询问 BIRD，在重新提交的邮件里写明"唯一出网是经白名单访问模型 API，其余外连全部拦截，有测试证明；导出前扫描轨迹，外部请求为 0"。
3. **范围**：data-eng-bench 一并隔离。已提交的成绩（DEB 309 条、DAB 270 条、LSB Base-Lite E0–E4）都扫一遍轨迹，只看汇总。扫描结果的处理规则现在就定：
   - 干净：成绩保留，report 里补一句"已扫描确认没有外部请求"；
   - 有外部检索：README 和 report 里该成绩标"作废，待重跑"。DEB 重跑（309 trial）属于大规模付费运行，要人单独批；要不要在 PR #20 或评测方那边说明，到时由人定。
4. **文档**：LSB 成绩不先标作废，重跑完成后一次改成新成绩（面向面试的作品集，人 2026-12-18 定）。
5. **成本口径**：提交的 `cost` 用标价（listed），必须等于轨迹的 `total_cost_usd`。这是官方指南的口径，取代工单 172 的 billed。

## 主会话定（实测之后，2026-12-18；依据见 spec "实测"一节）
6. **隔离机制**：用 Harbor 0.24 自带的 egress-control sidecar（gost 透明代理加 nftables），不自己写代理。意图与第 2 项相同。
7. **DEB 的 5 道 `allow_internet = true` 题**：不扩大白名单（不放行 `hub.getdbt.com`，更不放行 GitHub，否则重新打开泄露口）。依据：DEB 官方 README "Benchmark integrity" 写明 DuckDB 变体 "needs only your model API host"。这 5 道题在隔离下预计失败，在提交说明里写明。
8. **残留缺口可以接受**：外部 DNS 能解析、裸 TCP 能在本地建立连接但收不到数据。这是 Harbor sidecar 机制本身的限制，拿不到题库。
