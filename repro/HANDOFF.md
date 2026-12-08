# Crab 论文复现项目交接文档（HANDOFF）

> **用途**：供换新服务器后快速恢复环境，以及让新会话的 Antigravity / AI 助手在 30 秒内接续全部上下文。
> **最后更新**：2026-12-08
> **项目目标**：复现 Crab（arXiv:2604.28138，*A Semantics-Aware Checkpoint/Restore Runtime for Agent Sandboxes*），从代码与真实实验吃透核心机制与边界，为后续系统科研选题打基础。

---

## 1. 仓库与分支约定

- **个人仓库（`origin`）**：`https://github.com/zzy-long746/crab.git`
- **上游仓库（`upstream`）**：`https://github.com/open-agent-infra/crab.git`
- **工作分支**：`repro/setup`（基于 `upstream/main` commit `9607d61`，**上游源码保持零修改**，所有个人脚本、配置、分析与文档均在 `repro/` 目录下）

---

## 2. 已完成的全部工作与核心结论

### 2.1 数据集与全量 Replay + Fault 复现
- **数据源**：HuggingFace `harborframework/terminal-bench-2-leaderboard` 中 `Terminus2__Claude-Opus-4.6` 的 445 trials / 89 任务（ATIF v1.6）。
- **筛选漏斗**：445 → **100 条**（66 任务，`repro/manifests/terminus_replay_100.jsonl`）→ 无故障 replay **70/100 通过** → 故障注入后排除 3 条无效样本（`regex-log` ×2 uv 超时、`constraints-scheduling` ×1 未注入），锁定 **67 条有效轨迹（45 个独立任务）**。
- **核心复现指标**（详见 `repro/analysis/telemetry_analysis_67.md` 与 `repro/analysis/final_summary.md`）：
  - **恢复正确率（对标 Fig. 12）**：`64 / 67 = 95.52%`；3 条真实失败均为编译构建任务（`sqlite-with-gcov`、`build-pov-ray`、`build-pmars`）。
  - **Checkpoint 稀疏性（对标 Fig. 13）**：610 轮总评估；剔除 67 次 Turn-0 初始基线后（543 轮），`Skip = 41.07%`、`FS-only = 39.78%`、`Full = 19.15%`（**80.85%** 避开 CRIU 进程 dump）。
  - **版本化混合恢复（对标 §5.3）**：`51 / 67 = 76.12%` 触发混合版本恢复 $C_i = (P_j, F_k), j \neq k$，进程与文件平均间隔 `2.90` 轮（P50 `2.0` 轮）。
  - **延迟分解（对标 Fig. 17）**：FS-only P50 `228.2 ms` vs Full P50 `462.7 ms`，Metadata P50 `3.47 ms`，核心 Restore P50 `522.5 ms`，端到端恢复 P50 `1.16 s`。

### 2.2 失败根因与 CRIU 边界实证（核心科研发现）
- 全量排查 67 条轨迹日志，发现 **13/67 条（19.4%）累计触发 66 次 `failed:full`**：
  - **61/66（92.4%）为 CRIU Ghost File 超过默认 1 MiB 上限**（`libc.so.6` 1.159–1.285 MiB、`libstdc++.so.6.0.30` 1.052 MiB、SQLite 临时表 `/var/tmp/etilqs_*` 1.217 MiB）；
  - 其余为 `--file-locks` 缺失（2 次）、`/proc` 短命子进程退出竞态（1 次）、`validation_error`（2 次）。
- **3 个构建任务的 4 层故障链**：
  1. `apt-get install` 升级 `libc6` → 常驻进程映射 `(deleted) libc.so.6`（`1.206–1.285 MiB > 1 MiB`）；
  2. CRIU dump 失败 → `composite.py:304` 事务性全盘丢弃（连带作废成功的 ZFS 文件快照）；
  3. `fault.py:527-540` 注释了故障前 checkpoint 校验 → 仍注入故障，恢复回退至 Turn 1–3 旧快照；
  4. `terminus.py` 恢复重放时混用 LLM 游标与 shell 命令序号（`build-pmars` 跳过 `action=1` `apt-get install`）+ 非阻塞 `tmux` 盲重放竞态（`sqlite`/`pov-ray`）。

### 2.3 三组定向机制验证实验（详见 `repro/analysis/EXPERIMENT_REPORT.md`）
1. **实验 1（CRIU `ghost-limit` 消融）**：不改一行 Crab 源码，仅通过 `$HOME/.criu/default.conf` 设置 `ghost-limit 67108864`（64 MB）+ `file-locks`，3 个失败任务 **3/3 全部转为 `passed`**（`retained_checkpoints`: `2→5 / 2→17 / 2→6`，恢复延迟减半），67 条恢复率 **`95.52% → 100%`**。
2. **实验 2（并发与调度，8 条轻量任务 6 组对照）**：`c=1→4→8` 提速 **2.53×** 且单任务 P50 不退化；关闭选择性跳过（`c8_no_skip`）致门控 P95 +27%；加入 `0.2×` 真实 LLM 延迟窗口后暴露门控延迟 P50 从 `340.6 ms → 0.0 ms`（**隐藏 98.9%**，复现 Fig. 18 左）；`Reactive` 成功触发 `urgent` 提权。
3. **实验 3（`agent-in-a-sandbox`）**：容器内跑通 `iFlow-cli` 12 轮连续 C/R + 通过全部 51 项 Fast-Forward 单元测试，确认重复请求返回 dummy no-op 工具调用实现（Fig. 9）。

---

## 3. 关键文件索引

```text
repro/HANDOFF.md                                  # 本文档（新机器/新对话入口）
repro/docs/组会后续任务规划与复盘.md               # ⭐ 当前下一步 4 项任务 + 汇报复盘
repro/docs/组会汇报_Crab论文复现进度.md            # 组会汇报完整稿
repro/实验记录.md                                  # 详细实验操作流水记录
repro/Crab论文实验复现方案.md                      # 最初复现总方案
repro/analysis/final_summary.md / .json            # 100 条全量汇总
repro/analysis/telemetry_analysis_67.md / .json    # 67 条 Telemetry 分析（Fig. 13/17）
repro/analysis/EXPERIMENT_REPORT.md                # 实验 1–3 完整记录
repro/analysis/terminus_trace_durations.csv        # 100 条轨迹耗时
repro/manifests/terminus_replay_100.jsonl          # 100 条精选数据集索引
repro/manifests/sub_batches.json                   # 29 个子批次映射
repro/manifests/exp2_light8*.jsonl                 # 实验 2 轻量 8 任务集
repro/scripts/run_terminus_batch.py                # 单批 replay+fault 流水线
repro/scripts/run_terminus_campaign.py             # 多批顺序调度+磁盘保护
repro/scripts/summarize_terminus_campaign.py       # 全量汇总脚本
repro/scripts/analyze_crab_telemetry.py            # 67 条 Telemetry 分析脚本
repro/configs/{batches,debug,targeted}/            # 全部 YAML 配置
```

---

## 4. 新服务器恢复环境速查

1. Clone 本仓库并切到 `repro/setup` 分支；
2. 安装 Crab 系统依赖：`sudo ./scripts/install-ubuntu.sh` 并跑 `sudo ./scripts/smoke-rollback.sh` 验证 `runc + CRIU + ZFS + eBPF`；
3. 安装 `swebench`：`sudo /opt/crab/venv/bin/pip install swebench==4.1.0`；
4. Clone Terminal-Bench 任务定义并建软链：`ln -s ~/workspace/terminal-bench/original-tasks results/original-tasks`；
5. 如需重跑轨迹，按 `repro/实验记录.md` §2.3 从 HuggingFace 重新下载 `Terminus2__Claude-Opus-4.6` 到 `results/traces/tbench-terminus-all/`，并将 `repro/manifests/*.jsonl` 复制回 `results/datasets/`。

---

## 5. 当前待推进任务（优先级顺序）

请直接阅读 `repro/docs/组会后续任务规划与复盘.md`，核心 4 项任务：
1. **核查新/旧服务器第二块盘（若有 `/dev/sdb`）健康状态与挂载方案**；
2. **整理《三条故障分析链的证据核验包》**（亲自核对原始日志行号、精确 Ghost File 字节大小、实验 1 消融证据）；
3. **完成《Ghost File 规模、成因、跨任务分化与 CRIU 失效场景调研》**（67 条按官方 `task.yaml` category 统计 + `0–500 MB` Ghost File CRIU 性能微基准）；
4. **绘制《端到端 Agent 任务全链路故障风险图》与逐节点覆盖矩阵**，提炼 2–3 个候选科研选题与导师定题。
