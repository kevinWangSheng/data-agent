有 **4 处需要补清，均集中在第 14 条及其与 D4 的衔接**；其余补充未发现新的阻塞。

1. **工具只能确认“已接收候选”，不能确认“已进入审批队列”。** 入库发生在模型结束之后，因此工具返回应明确：“候选已接收，运行成功后由服务端校验保存，目前未保存、未生效”；即时参数错误返回工具失败。原第 12 条的“返回已有条目”也应改为服务端最终处理结果，不能承诺同步返回。服务端当前在子进程退出后收尾：[launcher.py:468](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/web/launcher.py:468)。

2. **MCP server 目前不能直接复用运行事件写入器。** 它是独立 stdio 子进程；`EventLog` 独占创建文件、在进程内维护序号，没有多进程追加协议。最小改法：**MCP 返回结构化候选，由运行进程在接收成功工具结果时写 `memory_proposal`**，继续保持单一写入者。现成接缝见 [agent.py:2627](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/agent.py:2627)、[events.py:85](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/events.py:85)、[agent.py:2912](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/agent.py:2912)。

3. **结束后不能直接往现有事件文件追加保存结果。** 当前运行状态要求最后一条是 `result`，SSE 遇到它就关闭；随后追加“提议未保存”，可能让运行被判为仍在运行，网页也收不到通知。spec 须明确服务端收尾状态的存储与通知通路，例如独立保存处理状态、网页在运行结束后继续查询至处理完成；若坚持同一事件流，就必须调整终止协议。见 [runs.py:262](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/web/runs.py:262)、[app.py:1082](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/web/app.py:1082)。

4. **D4 不能只保护审批接口。** 当前有权查看运行的人会收到完整事件；建议正文还会出现在 `remember` 的 `tool_start.input`、工具结果中。必须在服务端同时过滤这些载荷及 `memory_proposal`，不能只在界面隐藏。另外应明确：管理员专属的是“审批中的证据视图”，原对话和查询记录仍沿用原运行权限，否则 D4 会扩大成整个运行记录的权限改造。见 [agent.py:2890](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/agent.py:2890)、[app.py:833](/Users/shenghuikevin/dev/AI/data-agent/src/data_agent/web/app.py:833)。

**补清这 4 处即可写 spec，无须改变整体方向。**
