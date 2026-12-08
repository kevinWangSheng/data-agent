# 174 — Memory：验收测试（开关与评测强制关、存储与批准、读取接线、写入、网页接口、真实模型端到端）

Status: ready-for-agent
Blocked by: —
Spec: ../spec.md（Testing Decisions"验收测试接缝""174 提议、人审的契约"）；决定：`docs/adr/0013-memory.md`、`../decisions.md` M1–M30
Claimed by: —
Branch: —

## Goal

spec"验收测试接缝"的每一组都有验收测试，写在约定的接缝上。还没实现的行为标预期失败（pytest `xfail(strict=True)`），按转绿的工单分标记：
- 开关、评测强制关、local 拒绝启动、`version` 记状态和原因：`TICKET_175`
- 存储、校验、入库、批准事务、编辑 / 删除 / 拒绝、孤儿、容量、快照渲染：`TICKET_176`
- 运行开始时的快照与交给运行、生成失败、舍弃事件：`TICKET_177`
- `remember` 工具、提示词那一节、`memory_proposal`、消息 id 与发送人、收尾入库：`TICKET_178`
- 网页后端接口与权限：`TICKET_179`
- 真实模型端到端（`integration`）：`TICKET_181`

现在就成立的行为写成守门测试，不标记：
- Docker 沙箱的挂载不含设置库和运行目录里工作区之外的部分；
- `workspace_guard` 拒绝快照路径；
- 网页起的运行用 Docker。

本工单不改 `src/`。由人审过才合并，之后的工单不能改这些测试（唯一例外见 AGENTS.md 硬规矩）。

## Authority

- May edit（都是新建）：
  - `tests/acceptance/memory_support.py`：共用的辅助。已有 support 文件里要用的辅助照抄进来，已有文件只读（照 `settings_support.py` 的做法）。
  - `tests/acceptance/test_memory_switch.py`（`TICKET_175`）
  - `tests/acceptance/test_memory_eval_off.py`（`TICKET_175`）
  - `tests/acceptance/test_memory_store.py`（`TICKET_176`）
  - `tests/acceptance/test_memory_read.py`（`TICKET_177` 和守门）
  - `tests/acceptance/test_memory_write.py`（`TICKET_178`）
  - `tests/acceptance/test_memory_api.py`（`TICKET_179`）
  - `tests/acceptance/test_memory_e2e.py`（`integration`，`TICKET_181`）
  - `tests/fixtures/memory/`：替身事件文件、示例配置（只带 `${VAR}` 引用和 `.example` 主机名）。
- Must not edit：`src/`（不加空壳）、`evals/`、`web/`、`skills/`、`tests/acceptance/` 和 `tests/fixtures/` 里已有的任何文件、`Makefile`、`pyproject.toml`（不加依赖，要加就停下）、`.github/workflows/`、其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access: none
- Spend cap: $0。不调模型、不联网。e2e 测试只写、不跑，由主会话在 181 跑。

## Context

行号取自 main `6cf623d`，认领时按符号名在当前 main 上核对。

- **决定**：spec 全文；ADR-0013；decisions.md M1–M30（原文）。spec"主会话定的契约细节"C1–C10 照写进断言和契约（C4 是契约 8 的引用形状，C3、C5–C8 写成断言）。以下几条另说明：
  - C1（快照重录）、C2（`sdk_env` 默认关闭）是 175 的实现细节，本工单不比较录下的快照；
  - C5（目录落在挂载内拒绝启动）和 C8（拒绝 local 的两处）写进 `test_memory_switch.py`；C3（运行成功）、C9（`query_N` 在 MCP server 内解析，只认 `query_database`，解析不到返回工具失败）写进 `test_memory_write.py`；C6（Telegram、Discord 关）、C10（运行开始时的目录检查）写进 `test_memory_read.py`；C7（能看到的连接）写进 `test_memory_api.py`。
  - 契约 4 里快照目录的参数名定为 `memory_dir`。
- **接缝**：不加 `src/` 空壳，照 157。还不存在的模块和属性经辅助去取：先 `assert` 存在再调用，所以今天的失败是 `AssertionError`，不是 `ImportError`。
  - 辅助照抄 `tests/acceptance/settings_support.py` 的 `module_of`、`attr_of`、`has_parameter`、`patch_attr`、`load_config`。
  - 那个文件的 docstring 说明了做法（`settings_support.py:1-25`）。
- **各组的驱动方式**：
  - **评测入口**：照 141 快照组（`tests/acceptance/product_config_support.py`，截停 SDK 传输、捕获 options 和事件），驱动 harbor 的 `data-agent run` 命令行、DAB `run_query`、jaffle、LiveSQLBench。
    - 只断言 Memory 相关的四样：关闭变量、`autoMemoryDirectory`、`remember` 注册、提示词那一节；再加 `version` 的状态和原因。
    - **不比较**录下的快照。快照重录归 175 和主会话（C1）。
  - **`build_options`**：`src/data_agent/agent.py:2550-2778`。env 在 `:2745` 拼，`settings` 在 `:2769`，MCP server 参数在 `:2627-2654`，系统提示词在 `:2731-2739`。DAB 在 `evals/dab.py:528-542` 调它，并在 `:483-504` 写自己的 `version`。
  - **启动拒绝**：照 151 / 157 的做法，走整条 `data-agent web --config F` 并 monkeypatch `uvicorn.run`。参照 cloud 拒绝 local 的现有检查 `cli.py:612-630`。
  - **网页**：`create_app` 加 `TestClient`，替身 `start_run` 记参数（照 `tests/acceptance/test_web_api.py:122`）。`create_app` 签名（`src/data_agent/web/app.py:647-660`）只能往后加带默认值的参数。
  - **IM**：照抄 `im_support.py` / `settings_support.py` 的替身平台，经 `Adapter` 驱动。
  - **收尾入库**：替身 `start_run` 返回一个立刻退出的假进程，并在运行目录写好事件文件（含 `memory_proposal`、`answer`、`result`）。收尾在 `launcher.py:468-486`。
  - **记录**：`record_message`（`agent.py:2858-2925`）直接喂 SDK 消息对象。
  - **MCP 工具**：`data_server`（`mcp_server.py:344-402`）建出服务后调工具。
  - **登录替身**：照抄 157 的（`settings_support.py`）。
- **预期失败的标记**：照 157。
  - 写法：
    ```python
    TICKET_175 = pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="ticket 175: the memory switch is not built yet"
    )
    ```
  - 只接受 `AssertionError`。报错类的断言写成 `try/except` 再 `assert`。
  - 每个带标记的测试至少有一条正向断言，在该标记的工单合入前一直失败。只有否定断言的检查（如"评测入口没有 `remember`"）要和正向断言（如"关闭变量为 `1`"）放在同一个测试里。
  - 夹具自己失败时抛 `RuntimeError`。
- **e2e**：`integration` 标记，`make test-integration` 跑（`pyproject.toml:108-110`）。照 `tests/acceptance/test_mcp_e2e.py` 的写法，题目和数据是我们自己的（ADR-0004、ADR-0005）。断言 spec"验收测试接缝"最后一组；`--resume` 是否重读只记录、不断言。
- **契约**：spec"174 提议、人审的契约"第 1–11 条，由本工单提议，写进对应测试文件的 docstring，最终回复逐项列出。
- 只用 uv。每个 worktree 用自己的 `runs/`。

## Acceptance

- [ ] spec"验收测试接缝"每一组都有断言，落在 Authority 列的文件里；契约 1–11 写在 docstring 里
- [ ] `TICKET_175`…`TICKET_179` 的测试当前都以预期失败通过，没有被跳过的；守门测试当前通过且不带标记
- [ ] 每个预期失败的原因是功能没做，不是夹具或 import 失败。最终回复给每个标记贴一个 `--runxfail` 跑出的真实失败原因
- [ ] 临时写一个参考实现（不提交，结束后 `git status src/` 干净），证明去掉标记后至少 `TICKET_176` 一组能通过。每组至少一个反向检查会失败，例如：
  - 评测入口没设关闭变量；
  - 入库不原子，并发时超过 3 条；
  - 批准时不查容量；
  - 孤儿条目被注入；
  - 运行失败的候选也入库了；
  - 普通用户能看待批建议。
- [ ] `git diff main -- src/` 为空；`git diff main --stat -- tests/acceptance tests/fixtures` 只有新文件
- [ ] `make check` 通过

## Evidence required

贴到最终回复的 Comments：
- `make check` 的输出（`tee` 存文件）。
- `uv run pytest tests/acceptance/test_memory_*.py -v`：每个测试名，XFAIL 还是 PASSED。
- 每个标记的 `--runxfail` 失败原因。
- 参考实现和反向检查的结果。
- 契约 1–11。

真实运行：本工单不调模型，没有交给主会话的。

## Stop conditions

- 某条行为在约定接缝上测不了，或者要加 `src/` 空壳、改已有验收文件才能测。
- 守门测试写出来现在就不通过。
- 断言需要人还没定的选择，而那条既不在 C1–C10，也不属于契约里由本工单提议的细节。
- spec、ADR-0013、decisions.md 互相矛盾，或者和代码不符。
- 第二轮审查修复后仍不过。
- 不停止、不重启本机的 Docker / colima 守护进程。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 0
- Review rounds: 0
- Model spend: $0 (data-agent model calls only, read from run event files; Claude Code / Codex subscription usage is not recorded)
- Outcome: — (accepted | returned)
- Human review minutes: — (filled by the human at merge, optional)

## Comments
