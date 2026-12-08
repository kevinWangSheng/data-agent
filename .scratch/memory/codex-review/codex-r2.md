**方向同意，但还有几处边界需要改，主要是跨连接证据、查看权限、行数限制和入口判定。** 本轮只读核对了方案、代码和官方文档，未修改文件、未重跑模型。

1. **同意。** Docker 限制与目录隔离合理。验收还应覆盖 Docker 下无法读写设置库、无法修改快照；只测“local 拒绝启动”不足以验证目录隔离。

2. **同意，但引用校验须结合第 10 条。** 用户声明必须引用真实用户消息；数据事实必须引用**成功的数据查询及结果**，不能接受任意 `tool_use_id`。现有事件已有工具名称、结果及错误标志，可直接利用：[agent.py:2912](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/agent.py:2912)。

3. **不同意“已经解决跨连接问题”。** 归属同一次运行，不代表归属目标连接：同时挂 A、B 时，仍可能拿 B 的查询给 A 提议。最小补充：**查询证据的连接必须等于 `source`；用户声明涉及哪个连接不清楚时，不提议。** 现有 SQL 事件已记录连接，无需新建追踪系统：[agent.py:2904](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/agent.py:2904)。

4. **同意。** 生成失败时还须显式关闭本次 CLI auto memory；仅不传新目录可能重新读取默认目录。指定目录与默认目录的行为见[实测笔记:100](/Users/shenghuikevin/dev/AI/data-agent/docs/research/2026-12-07-auto-memory-spike.md:100)。

5. **同意简化。** 前提写清：待批准建议不可原地修改；管理员编辑生成新条目，旧条目失效。容量检查也放进批准事务，避免两个批准各自检查通过、合起来超限。

6. **不同意目前仅按字节限制。** 很多短条目可以不到 6 KB 就超过 200 行。官方仍规定 **200 行或 25 KB，先到者截断**；仓库也明确尚未实测边界：[笔记:292](/Users/shenghuikevin/dev/AI/data-agent/docs/research/2026-12-07-auto-memory-spike.md:292)、[官方文档](https://code.claude.com/docs/en/memory#how-it-works)。保留你的方案，增加渲染后行数检查，计入标题；合并按固定连接顺序整节舍弃，并记录遗漏连接即可。

7. **同意。** 新对话保证、恢复对话不承诺更新，符合当前证据。另明确：关闭开关也不会清除已有对话历史中的记忆内容。

8. **不同意目前只处理改名。** 同名连接换库、删除后同名重建仍会继承旧条目；当前配置允许分别指定名称和目标：[config.py:224](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/config.py:224)。更简单的约束是：**名称作为不可复用身份，换数据源必须用新名称；孤儿条目禁止批准和注入。** 暂不需要稳定 ID 或自动迁移。

9. **同意，但这是需要新增的数据传递。** 当前首条消息没有独立消息 ID，追加消息只有 `id/text`，没有发送人：[conversations.py:199](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/web/conversations.py:199)。spec 要包含首条及追加消息的可信 ID、发送人记录，并让模型获得可引用的标识。

10. **同意。** 结合 D2，`preference` 应限定为**连接共享的使用约定**；“我喜欢中文回答”之类个人偏好不能发布成全组织记忆。事实保留适用条件和查询时间即可。

11. **同意。** 系统提示词与工具说明的位置、最终回答完整性要求都合适。

12. **同意，但明确成功前不可批准。** 否则管理员可能在运行结束前批准，随后运行失败，已经注入的内容无法靠“作废建议”收回。最简单是仅在服务端确认运行成功后进入审批队列；去重和额度检查原子执行。

13. **同意，验收再补一个确定性检查。** 暗号“答不出”不能单独证明未注入。断言传给 SDK 的关闭变量确实为 `1`，再检查工具与提示词关闭，暗号测试作为端到端补充。事件记录**本次实际生效状态及禁用原因**，不能只抄部署配置。

14. **同意存储位置，但 D5 没有自动解决写入通路。** 网页对话底层同样启动 `data-agent run`，且子进程配置明确排除了设置库路径：[cli.py:1592](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/cli.py:1592)、[launcher.py:240](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/web/launcher.py:240)。spec 必须交代服务端如何接收并持久化建议，不能假定子进程已有可写 Store；写失败应明确返回提议失败。

关于四项决策：

- **D2：同意。** 按连接、部署内共享足够简单；需要第 3、8、10 条的约束。
- **D4：批准权限同意，查看范围不同意原样采用。** “所有登录者看全部”会暴露其他连接的记忆；若包含证据，还会公开私聊原话和查询结果。现有连接会按运行范围筛选，运行证据也有频道成员／本人限制：[launcher.py:213](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/web/launcher.py:213)、[runs.py:57](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/web/runs.py:57)。最小方案：**普通用户看当前授权连接的生效文本；待审建议与原始证据仅组织管理员看。** 管理权限直接复用 [Access.is_org_admin](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/settings/access.py:102)。本地认证模式与 local 沙箱是两回事，本地本人使用 Docker 没有冲突。
- **D5：同意产品范围，需按运行来源判定。** 不能按命令名关闭，否则网页也被关闭。有效开启条件是“部署开启＋服务端发起的网页／Slack 对话＋Docker”。网页旧的单次运行表单也明确关闭。
- **D6：同意统一关闭、不重跑历史全量评测。** 但“profile 不打开”应收紧成**所有评测入口强制关闭**；DAB 直接调用 `build_options`，不能只改 CLI：[dab.py:528](/Users/shenghuikevin/dev/AI/data-agent/evals/dab.py:528)。历史“目录为空、行为不变”本轮未核实，现有笔记只写“通常是空的”，应与此次关闭验收区分。

**结论：补齐第 3、6、8、12、14 条，以及 D4 的查看范围、D5/D6 的强制入口判定后，可以写 spec。**
