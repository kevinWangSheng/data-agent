# 183 — Memory：快照每行带记忆 id，模型能用 `replaces` 提替换

Status: done
Blocked by: —
Spec: ../spec.md（"写入"M5；"读取"M15、M17、M20）；decisions.md C16
Claimed by: claude (opus-5.5, -w 183)
Branch: worktree-183-memory-snapshot-ids

## Goal

- 快照行从 `- [<kind>] <text>` 改成 `- [<kind> #<id>] <text>`（`entry_line`/`section`/`render`，`src/data_agent/settings/memory.py:138-145,631`），id 是 `memories.id`。
- 系统提示词的 Memory 一节（`MEMORY_PROMPT`，`src/data_agent/agent.py:286-306`）写明：记忆行里的 `#<id>` 是它的 id；数据推翻一条事实时，用 `remember` 提修正并把 `replaces` 设为那个 id。工具说明（`REMEMBER_DESCRIPTION`，`src/data_agent/mcp_server.py:434`）的 `replaces` 一项同步写出 id 从哪来。
- 容量照旧按渲染后的文本算（M17）。

## Authority

- May edit：`src/data_agent/settings/memory.py`（渲染部分）、`src/data_agent/agent.py`（只改 `MEMORY_PROMPT`）、`src/data_agent/mcp_server.py`（只改 `REMEMBER_DESCRIPTION` 的 `replaces` 一项）、`tests/`（除 `tests/acceptance/`）的单元测试、`docs/setup.md` 里描述快照格式的句子（如有）。
- `tests/acceptance/memory_support.py`：唯一例外（C16），只把契约 1 docstring 里的 `- [<kind>] <text>` 改成新格式；断言、夹具、输入一字不改。
- Must not edit：`tests/acceptance/` 的其他一切、`tests/fixtures/`、`evals/`、`web/`、`skills/`、`Makefile`、`pyproject.toml`、`.github/`、`.claude/`、其他工单文件。
- Server access: 主会话执行 `da-remote`
- Spend cap: $0.5（主会话在服务器上跑一次真实验证）

## Context

- 现状：`render` 只取 `(kind, text)`（`memory.py:637`），模型拿不到 id，所以 M5 的"被数据反例推翻时提一条替换"走不通（decisions.md 178 的"待对齐"）。
- 入库和批准已支持 `replaces`（`memory.py:264-293,433-438`；批准事务 M11）。
- 174 的 `test_memory_store.py:507-560` 断言渲染内容与 24 KB / 190 行舍弃，行格式变长后须仍通过；不通过就停下。

## Acceptance

- [ ] 单元测试：渲染出的行带正确 id；替换后新条的 id 出现、旧条消失。
- [ ] 174 的 `test_memory_*.py` 全部仍通过。
- [ ] `make check` 通过。
- [ ] 真实运行（主会话，服务器）：预置一条错误的 `table` 记忆，问一个能被数据推翻它的问题，记下是否提了带 `replaces` 的候选（观察，不作为合并门槛）。

## Evidence required

`make check` 摘要；渲染出的快照样例；主会话的真实运行命令与 `memory_proposal` 事件原文。

## Stop conditions

- 需要改 Authority 以外的文件，或 174 的验收断言、夹具、输入。
- 已有验收测试因本改动变红且不是 Authority 允许的那一处。
- 第二轮审查修复后仍不过。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 1
- Model spend: $0
- Outcome: accepted

## Comments

### 2026-12-10 工单 agent 最终回复（主会话抄入）

- 分支 `worktree-183-memory-snapshot-ids`，两个提交：
  - `546fe68`：实现与测试。
  - `e9c8559`：审查修复。
- **改动**
  - `entry_line` / `section` / `render`（`settings/memory.py`）输出带 id 的行。
  - `MEMORY_PROMPT` 写明 `#` 后的数字是记忆 id，数据推翻一条事实时把 `replaces` 设为它。
  - `REMEMBER_DESCRIPTION` 只改了 `replaces` 一项，写明 id 从哪来。
  - `docs/setup.md` 里描述快照的那一句同步改了。
- **测试**（都在 `tests/test_settings_memory.py`，最后一项除外）
  - 渲染出的行带正确 id。
  - 用 `replaces` 批准替换、以及 `edit` 之后：新条的 id 出现，旧条的 id 和文本都消失。
  - 精确 6 KB 边界测试按 id 参数化：新 id 是 29（和其他 id 同样长），以及新 id 是 10（比其他 id 多一位）。我故意把 `next_memory_id` 少加 1 做了一次变异检查，只有"多一位"那一例变红，说明这个测试能区分精确和近似的算法。
  - `tests/test_memory_writing.py` 加了一条，固定提示词和工具说明里的格式与 `replaces` 字样。
  - 另外两个旧测试只改了预期字符串：`test_memory_read_wiring.py:151`，以及 `test_settings_memory.py:372`（这里的硬编码 id 后来改成从数据里取）。
- **基线**：改动前 memory 相关测试 84 passed。
- **`make check`（HEAD `e9c8559`）**：ruff 全部通过；basedpyright 0 errors, 0 warnings；pytest 4852 passed, 3 skipped, 116 deselected；web 41 个文件、538 个测试全部通过。
- **174 的验收测试**：`tests/acceptance/test_memory_*.py`、`tests/test_memory_*.py`、`tests/test_settings_memory.py` 共 192 passed。另有 4 个被跳过，是 integration 测试（`test_memory_e2e.py`）；它对快照只查子串 `"big order"`，不受行格式影响。
- **渲染出的快照样例**（真实调用 `render`）：

  ```
  ## shop
  - [definition #1] Orders holds one row per item.
  - [definition #2] Amounts are in cents.
  ```

  提交一条 `replaces=1` 的候选并批准之后：

  ```
  ## shop
  - [definition #2] Amounts are in cents.
  - [definition #3] Orders holds one row per order.
  ```

- **审查 1，`da-review main`（Codex）**：没有发现问题。
- **审查 2，`eng:code-review main`**：Standards、Spec 两个子 agent 都是干净上下文。
  - **已修**（`e9c8559`）：元组改回按名字解包；`next_memory_id` 的说明写清楚；测试参数类型从 `Any` 改为 `Callable[[int], str]`；去掉硬编码的 id `#46`。
  - **不修：格式串出现在三处**（`entry_line`、`MEMORY_PROMPT`、`REMEMBER_DESCRIPTION`）。新加的测试会检查这三处一致；抽成共享常量要再动别的模块，超出 Authority。
  - **不修：边界测试写得比较密。** 精确的边界算术就是这个测试要验证的东西，已经写了注释。
  - **已知限制**：本改动之前批准的记忆按短行格式算过容量，接近满的数据源现在渲染出来可能略超 6 KB（每行多约 4 字节）。`render` 本来只管 24 KB / 190 行的总量，所以快照照常生成；之后对这个数据源的批准或编辑会因为超容量被拒，直到删掉几条。
- **真实运行（主会话，服务器，验收第 4 项）**：还没跑。做法是预置一条错误的 `table` 记忆，问一个能被数据推翻它的问题，记下 `memory_proposal` 事件里 `replaces` 是否带了那条的 id。按工单这是观察项，不作为合并门槛。


- 主会话 2026-12-10：接受 `check_new_memory` / `next_memory_id` 的改动与 `memory_support.py` 的 3 行重排（见 decisions.md C21）。

### 2026-12-10 主会话

PR #189 合入（CI 绿、Codex GitHub app 无意见）。

### 2026-12-11 主会话：验收第 4 项观察（服务器 `ad9bc95`，子 agent）

预置错误记忆 #1（pitfall：orders 没有 refunded），问 refunded 的单数与金额（run `20261211T052726Z-0ffd6e`）。快照行 `- [pitfall #1] sales.orders has no refunded orders: ...`；`memory_proposal` 的候选 `"replaces": 1`，证据 `query_1`，入库为 pending proposal #1；回答 11 单 / 1154.50。花费 $0.0093。
