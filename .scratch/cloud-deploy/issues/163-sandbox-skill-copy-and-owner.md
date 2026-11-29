# 163 — 沙箱：Skill 用 tar 流复制进沙箱；孤儿清理按实例 id + 开机 id

Status: done
Blocked by: product-config 147, 152
Spec: ../spec.md（Implementation Decisions"沙箱"）；决定：`.scratch/product-config/decisions.md`"调研后定"第 1、2 条
Claimed by: claude (worktree 163)
Branch: worktree-163-sandbox-skill-copy-and-owner

## Goal

data-agent 跑在容器里、经挂进来的 Docker socket 起沙箱时（cloud 模式），两件事要能用：
1. **Skill 进沙箱**：Docker 后端不再 bind mount Skill 目录，改成每次运行起沙箱后用 tar 流把 Skill（内置的和 `[skills].dirs` 的）复制进沙箱里约定的路径，只读。镜像仍然自包含，不依赖宿主机上有 Skill 目录。
2. **孤儿清理**：owner 标签不再只记 pid，加实例 id 和开机 id；每个实例只清自己起的沙箱；容器加存活上限兜底。

本机模式（`--sandbox local`）和现有行为不变；Docker 后端在本机的行为从调用方看也不变（Skill 路径、只读、`${CLAUDE_SKILL_DIR}`）。

## Authority

- May edit：
  - `src/data_agent/sandbox.py`：`DockerSandbox.start`（Skill 挂载 `:278`、owner 标签 `:271`）、复制 Skill 的新函数、`alive`/`remove_orphaned_containers`（`:371-396`）、存活上限。
  - `src/data_agent/agent.py`（`:2226` 调 `remove_orphaned_containers` 处）、`evals/dab.py`（`:466` 同上）：只为传实例信息或改调用签名。
  - `tests/`（除 `tests/acceptance/`）。
- Must not edit：`tests/acceptance/`；`skills/`（Skill 文本不改）；`sandbox-image/`；`Dockerfile`、`deploy/`、`docs/`（归 155）；147 的 Skill 发现与打包代码（只用它给出的目录列表）；其他工单的文件、`.claude/`、`CODING_STANDARDS.md`、`AGENTS.md`。
- Server access：none（真实运行交主会话）。
- Spend cap：$0。

## Context

- 取证：`docs/research/2026-11-27-sandbox-skill-mount-and-orphans.md`（根因、七个复制方案、六个清理方案、上游代码位置）；`docs/research/2026-11-27-sandbox-in-container-spike.md`（152："155 的阻塞点"、第 4 条孤儿清理）。
- **根因 1**：内置 Skill 经 force-include 打进包里（`pyproject.toml:69-72`、`run_config.py:18-22`），容器里只在镜像自己的文件系统上；bind mount 的源路径由守护进程在宿主机上解析，所以挂不进去。147 的"同名路径挂载"也解决不了内置 Skill。
- **复制的做法**（照 Harbor `upload_dir` 的 tar 回退；Docker `put_archive` / `docker cp`）：
  - 目标父目录不存在时 `docker cp` 失败：tar 里带完整路径、在 `/` 解开（调研本机实测）。macOS 上打 tar 要去掉 xattrs（`--no-xattrs` 或用 Python `tarfile` 自己写头）。
  - 复制进去的文件属于 tar 头里的 uid（实测 `501:0`），不是 root；沙箱以 data-agent 的 uid 跑（`sandbox.py:274`），所以要在 tar 头里写 uid 0 或去掉写权限，Skill 才只读。Linux 宿主上没测过，要测。
  - 沙箱里的路径与 147 合入后 `${CLAUDE_SKILL_DIR}` 解析到的路径一致（以 147 合入的代码为准）。
- **根因 2**：标签记 MCP 服务器的 `os.getpid()`（`:271`），`alive()` 在本进程的 pid 命名空间里判断（`:371-385`），而 `labelled(OWNER_LABEL)` 列的是守护进程上全部带标签的容器：范围不一致。容器里 pid 常是小数字、重启后复用。
- **清理的做法**（照 Testcontainers 的会话标签；DockerSpawner 按 id 认领）：标签加实例 id（如主机名/容器 id）和开机 id（进程或容器启动时生成）；只清"实例 id 是自己、开机 id 不是本次"或"实例 id 是自己、开机 id 是本次且 pid 已不在"的容器；别的实例的一概不碰。存活上限（如容器里 `sleep` 改成有上限的时长，或标签记截止时间）兜底。
- 改回挂载的条件（`decisions.md`）：运行中 Skill 必须实时更新，或 `[skills].dirs` 很大。实现时发现属于这种情况就停下。

## Acceptance

- [ ] 单元测试（替身 docker 调用）：起沙箱的参数里没有 Skill 的 bind mount；起来后有一次复制；复制的 tar 头 uid 为 0 或文件没有写权限。
- [ ] 单元测试：标签含实例 id 和开机 id；清理只删自己实例的孤儿；别的实例（含 owner pid 为 1 的）不删；本实例上次开机留下的删。
- [ ] 集成测试（`-m integration`，真 Docker）：Skill 在沙箱里可读、写入被拒；`${CLAUDE_SKILL_DIR}` 下的脚本能跑。
- [ ] 本机模式与已有测试不改就通过。
- [ ] `make check` 通过。

## Evidence required

贴到 Comments：`make check` 输出；集成测试输出。真实运行交主会话（在服务器上，Linux 宿主）：照 152 的探针在一个 data-agent 容器里挂 Docker socket 起沙箱，`sandbox_exec` 读 Skill、写 Skill 被拒；起两个实例，杀掉一个的运行，确认另一个不清它的沙箱、它自己重启后清掉。最终回复写出命令。

## Stop conditions

- 147 合入的 Skill 路径或 `${CLAUDE_SKILL_DIR}` 的解析方式和复制方案对不上，要改 147 的代码。
- 复制方案在 Linux 宿主上做不到只读。
- 要改验收测试或 `skills/`。

## Failure handling

停下时：最终回复写明 `Status: ready-for-human`，Comment 写试了什么、哪里失败、分支名。

## Ledger

- Attempts: 1
- Review rounds: 1 fix round (da-review ×2, eng:code-review ×1)
- Model spend: $0
- Outcome: implemented; integration test and server run pending in the main session

## Comments

- 2026-11-27（主会话建票）：依据 `decisions.md`"调研后定"第 1、2 条（人确认"按证据支持的方式"）。155 等本工单。
- 2026-11-28 (ticket agent):
  - make check (after fix round 1, e374f64): ruff "All checks passed!"; "565 files already formatted"; basedpyright "0 errors, 0 warnings, 0 notes"; pytest "3989 passed, 3 skipped, 82 deselected, 93 xfailed"; web "Tests 465 passed (465)".
  - Real check (no Docker here): built the real archive of the built-in Skills with skill_archive and listed it with `tar tvf`. Every entry is "root root" with "dr-xr-xr-x" / "-r--r--r--"; a deep target (/opt/given/plugin/...) has no parent headers; 300K. On macOS boot_id() = "-".
  - Integration test test_the_skills_are_a_read_only_copy_at_the_paths_the_skills_name was written but not run here (local Docker disk full); it goes to the server.
  - Review: da-review round 1 had 2 P2s.
    - Fixed: private Skills (0700/0600) became unreadable once root owned them; modes are now normalised.
    - Not fixed: a uid-0 sandbox can still write the copy. 152 ran data-agent non-root; open decision for the human.
    - da-review round 2: only the uid-0 item again.
  - Review: eng:code-review.
    - Standards: fixed the duplicated ps parsing (labelled(label, keys)), named the boot fallback NO_BOOT_ID, fixed a stale test section header.
    - Standards, not fixed: renaming skill_mounts / DATA_AGENT_SKILL_MOUNTS reaches cli.py and 147's code, outside Authority.
    - Spec, not fixed, recorded as known limits:
      (1) Two instances with the same hostname (host networking, a shared hostname:) would delete each other's sandboxes; 155 must give each instance its own hostname.
      (2) If a Mac's hostname changes, sandboxes under the old name are only removed by the 24h cap.
      (3) Containers made before 163 (sleep infinity, no instance label) are no longer swept; remove them once by hand.
    - Spec also judged the existing-test edits legitimate.
  - Decision: lifetime cap 24h (LIFETIME_S); nothing else bounds a run.
- 2026-11-28（主会话）：改动的已有单元测试（断言旧的 bind mount、用不存在的 Skill 目录）接受。uid 0 下沙箱能改 Skill 副本：作已知限制（`decisions.md`"主会话定"第 14 条），155 的镜像以非 root 运行；同 hostname 的两个实例、Mac 改 hostname、163 之前的旧容器三条已知限制写进 155。
- 2026-11-28（主会话）：服务器 Docker 核查（`e374f64`，$0，以 uid 10001 + docker 组运行）：(1) `pytest -m integration tests/test_sandbox_docker.py` 15 passed；(2) 非 root 的 `DockerSandbox` 里 `cat /skills/sql-workflow/SKILL.md` 可读，`touch /skills/x` Permission denied，`/skills` 和文件属 root、无写位；(3) 用 `unshare --uts --pid` 模拟两个 hostname 不同的实例：A 的运行被 SIGKILL 后，B 清理时 A 的沙箱留着，A 自己清理时被删，owner 还活着时不删；(4) 没有 instance 标签为空的旧沙箱容器。注：集成测试自带的 `docker build` 把 `data-agent-sandbox:latest` 换了镜像 id（同一 Dockerfile、创建时间相同）。
- 2026-11-28（主会话）：CI 绿（`e374f64`）；Codex 1 条 P2 是 uid 0 下副本可写，已定为已知限制（`decisions.md`"主会话定"第 14 条，155 的镜像非 root）。PR #163 squash 合并（`87e97dc84cf4f1fa368a853fd348ae00c8d0c809`）。Status done。
