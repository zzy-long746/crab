# 组会汇报：Crab 论文复现进度与核心机制分析

> **论文**：*Crab: A Semantics-Aware Checkpoint/Restore Runtime for Agent Sandboxes*（arXiv:2604.28138，HKUST）
> **汇报人**：IcyLI ｜ **日期**：2026-12-01
> **当前阶段目的**：通过完整部署、真实轨迹复现与源码剖析，吃透 Crab 的核心机制与系统边界，为后续科研选题打下基础。

---

## 一、复现背景与目标

Crab 针对长程 AI Agent Sandbox 的 **Agent–OS 语义鸿沟**（应用层只懂对话、不懂 OS 副作用；OS 层只见文件/进程变化、不懂 Turn 边界），提出了一套透明的宿主机侧 C/R 运行时：
- **Coordinator（§5.1）**：代理 Agent–LLM HTTP 流量，识别 Turn 边界，利用 LLM 等待窗口异步触发 Checkpoint，并通过 Completion Gating 隐藏延迟；
- **Inspector（§5.2）**：基于 eBPF（文件系统净变化）+ cgroup & `soft-dirty`（进程/内存变化），决定每轮是 `Skip`、`FS-only`、`Proc-only` 还是 `Full`；
- **C/R Engine（§5.3）**：基于 `runc + CRIU + OpenZFS`，通过双队列反应式调度和事务性版本化 Manifest $C_i = (P_j, F_k)$ 支持高密度并发与任意版本回滚。

**本次复现重点**：
1. 在真实 Linux 主机上完整跑通 `runc + CRIU + ZFS + eBPF` 全栈系统；
2. 利用公开 Terminal-Bench 2.0 轨迹跑通端到端 **Trace Replay + 故障注入与恢复** 实验；
3. 提取全量 Telemetry，对照论文核心指标（恢复正确率 Fig. 12、Checkpoint 稀疏性 Fig. 13、延迟分解 Fig. 17）；
4. 深入分析复现中暴露的失败案例，**区分工程实现缺陷与论文机制边界**，提炼潜在科研切入点。

---

## 二、实验环境与数据构建

### 2.1 实验环境
- **节点**：CloudLab `apt058`（32 vCPU，62 GiB RAM，Ubuntu 24.04，Linux 6.8，根盘 `/` 64 GB ext3，文件型 ZFS pool `crab` 31.5 GB）。
- **系统栈验证**：已通过官方 `smoke-rollback.sh` 验证 `runc + CRIU + ZFS + eBPF` 文件与后台进程恢复链路正常。
- **工程适配**：针对 64 GB 根盘限制与并发构建竞态，编写了分批流水线脚本（`run_terminus_batch.py` / `run_terminus_campaign.py` / `summarize_terminus_campaign.py`），将 100 条轨迹拆分为 29 个磁盘安全子批次（`batch01`、`batch201–228`），每批完成后定向清理任务镜像，全量日志与 Telemetry 归档至 NFS。

### 2.2 数据集筛选漏斗（严格口径）
由于论文未公开原始 100 条任务列表与 Trace，采用公开轨迹替代路线：
- 初期尝试 `yoonholee/terminalbench-trajectories` 的 Claude Code 轨迹，但格式被压缩且缺少工具完整参数，仅 19 条可回放，遂弃用。
- 切换为 HuggingFace `harborframework/terminal-bench-2-leaderboard` 的 **`Terminus2__Claude-Opus-4.6`** 完整轨迹（ATIF v1.6）：

| 筛选阶段 | 样本规模 | 说明 |
|---|---:|---|
| 原始公开轨迹 | 445 trials（89 任务） | 完整下载并校验 2741 个文件 |
| 筛选可回放成功轨迹 | **100 条**（66 任务） | 仅保留 `reward=1.0`、非超时、`task_complete=true`、本地任务定义完整的轨迹 |
| 无故障 Replay 校验 | **70 / 100 通过** | 排除 30 条（重镜像超 30 GB 磁盘限制、外部网络/apt 源失效、交互挂起等） |
| **有效故障恢复评估集** | **67 条**（45 独立任务） | 70 条进入故障注入（2/3 处强制注入 1 次，短轨迹 1/3 处）；排除 2 条 `regex-log`（验证环境 uv 超时）和 1 条 `constraints-scheduling`（故障未注入前任务已结束） |

---

## 三、核心复现结果（基于 67 条有效轨迹）

### 3.1 故障恢复正确性（对标论文 Fig. 12）
- **有效恢复率**：**64 / 67 = 95.52%**（恢复后通过 Terminal-Bench 原生 pytest 验证）。
- **3 条真实失败**：`sqlite-with-gcov`、`build-pov-ray`、`build-pmars`（均为编译构建类任务，已开启 `DEBUG` 日志 100% 稳定复现并完成根因定位，见第四节）。

### 3.2 Checkpoint 稀疏性与版本化恢复（对标论文 Fig. 13 & §5.3）

对 67 条有效轨迹的 **610 轮** 调度评估做全量统计：

| 统计范围 | 总评估轮次 | Skip | Filesystem Only | Process Only | Full (FS+Proc) |
|---|---:|---:|---:|---:|---:|
| 全部轮次（67 条） | 610 | **36.56%** (223) | **35.41%** (216) | 0.0% (0) | **28.03%** (171) |
| **剔除 Turn-0 初始基线** | **543** | **41.07%** (223) | **39.78%** (216) | 0.0% (0) | **19.15%** (104) |
| 仅 64 条通过轨迹 | 569 | 38.49% (219) | 37.61% (214) | 0.0% (0) | 23.90% (136) |
| 仅 3 条 build 失败轨迹 | 41 | 9.76% (4) | 4.88% (2) | 0.0% (0) | 85.37% (35) |

**关键观察**：
1. **负载粒度决定稀疏度**：论文中 Claude-code Skip 率为 87%（平均 117 轮/任务，含大量单步只读工具调用）；而 Terminus2 平均仅 **9.1 轮/任务**，单轮常打包多条 `bash_command`，因此 `FS-only` 占比高达 **39.78%**。即便如此，Crab 仍使 **80.85%** 的非初始轮次避开了昂贵的进程级 CRIU dump。
2. **版本化 Manifest 组合机制被高频触发**：67 次恢复中有 **51 次（76.12%）** 使用了混合版本恢复 $C_i = (P_j, F_k), j \neq k$（进程与文件快照平均间隔 `2.90` 轮，中位数 `2.0` 轮），直接印证了论文 §5.3 解耦 FS 与 Process 版本的有效性。

### 3.3 Checkpoint 与恢复延迟分解（对标论文 Fig. 17 & §7.5）

基于全部 **321 次成功 Checkpoint** 与 **67 次故障恢复** 的 Telemetry 统计：

| 指标 (ms) | Count | Mean | P50 | P90 | P95 | P99 |
|---|---:|---:|---:|---:|---:|---:|
| **Overall `checkpoint.total_ms`** | 321 | 657.8 | **254.7** | 633.7 | 5125.7 | 5266.6 |
| ↳ Filesystem-only `total_ms` | 216 | 587.3 | **228.2** | 539.6 | 5135.8 | 5249.9 |
| ↳ Full (FS+Proc) `total_ms` | 105 | 802.9 | **462.7** | 653.6 | 1279.6 | 5328.8 |
| ↳ Metadata（artifacts+manifest+retention） | 321 | 3.93 | **3.47** | 5.82 | 7.48 | 13.82 |
| **Coordinator forward**（§5.1） | 610 | 3.52 | **3.63** | — | 5.79 | 6.96 |
| **Scheduler evaluate**（§5.3） | 610 | 0.28 | **0.25** | — | 0.59 | 1.14 |
| **Restore total**（`zfs rollback` + `CRIU`） | 67 | 1080.1 | **522.5** | — | 1718.6 | 10727.4 |
| **End-to-end recovery** | 67 | 2751.8 | **1163.7** | — | 16155.6 | 27919.0 |

- **双峰分布与论文 Fig. 17 趋势一致**：FS-only（P50 `228.2 ms`）约为 Full（P50 `462.7 ms`）的一半；分位桶中 00–20% 全部为 FS-only，80–90% 中 Full 占比达 84.4%；Metadata 开销几乎可忽略（P50 `3.47 ms`）。
- **端到端恢复延迟**：P50 为 **1.16 s**（核心 restore `522.5 ms`），与论文 §7.5 报告的 ~1 s 恢复量级吻合。
- **硬件差异说明**：本机使用 ext3 上的稀疏文件 ZFS pool（而非论文的 4×NVMe SSD），叠加偶发 5 s `host-inspector fs sync timeout`，导致 P95 尾延迟抬升至 ~5.1 s。

---

## 四、深入剖析：从失败案例看 Crab 的机制边界（核心收获）

针对 3 条失败任务，我们开启 `log_level: debug` 完整重跑并排查了全部 67 条轨迹的日志，发现了一个**隐藏很深但极具科研价值的现象**：

> **全部 67 条有效轨迹中，共有 13 条（19.4%，近 1/5）在运行中触发了 `failed:full` 进程 Checkpoint 失败，累计高达 66 次**（3 条失败轨迹 31 次 + **64 条通过轨迹中竟也有 10 条 / 35 次**）。

### 4.1 全部 66 次 `failed:full` 失败原因实证分类

| 失败原因分类 | 64 条通过中 | 3 条失败中 | 合计（占比） | 典型任务与报错 |
|---|---:|---:|---:|---|
| **CRIU Ghost File 超限（>1 MB）** | 30 | 31 | **61 (92.4%)** | |
| ↳ `apt` 升级 `libc.so.6` / `libstdc++.so.6` | 28 | 31 | 59 (89.4%) | `sqlite-with-gcov`, `build-pov-ray`, `build-pmars`, `rstan-to-pystan`(×2), `pytorch-model-cli`, `gcode-to-text` |
| ↳ SQLite unlinked 临时文件 `/var/tmp/etilqs_*` | 2 | 0 | 2 (3.0%) | `query-optimize`（1.22 MB，应用层正常临时表模式） |
| **CRIU 未启用 `--file-locks`** | 2 | 0 | **2 (3.0%)** | `merge-diff-arc-agi-task`（进程持有文件锁） |
| **CRIU `/proc` 短命子进程退出竞态** | 1 | 0 | **1 (1.5%)** | `kv-store-grpc`（`Can't open <pid>/status`） |
| **Crab 自身 `validation_error`** | 2 | 0 | **2 (3.0%)** | `portfolio-optimization` |

### 4.2 三个构建任务的 4 层故障链

```mermaid
flowchart LR
    A["1. apt 升级 libc6<br/>常驻进程映射 (deleted) libc.so.6"] --> B["2. CRIU ghost > 1MB<br/>后续所有 Full Ckpt<br/>事务性全盘丢弃"]
    B --> C["3. 2/3 处注入故障<br/>恢复被迫回退到 Turn 1–3"]
    C --> D["4. 外部 Agent 恢复失步<br/>游标混用跳过 apt / 非阻塞 tmux 盲重放竞态"]
```

### 4.3 剥离工程 Bug 后，提炼出的 4 个 Crab 论文机制边界

先明确区分：**上游工程实现 Bug** 包括 `terminus.py` 混用 LLM 游标与 shell 命令序号、`fault.py` 注释掉故障前 checkpoint 校验。剥离这些实现问题后，上述实证数据清晰暴露了 Crab 论文设计的 **4 个本质边界**：

1. **黑盒 CRIU 后端的脆弱性（vs. MicroVM 快照，§4.2 & §5.3）**
   - Crab 选择 `runc + CRIU` 换取高密度，但用户态进程 dump 对容器内常见 OS 行为极其敏感：包管理升级共享库（`libc.so.6`）、数据库 unlinked 临时文件（`etilqs_*`）、文件锁（`flock`）、短命进程退出竞态等都会直接打断 CRIU。
   - **为何论文 Fig. 12 达到 100%？** 一是论文 Table 3 中 `agent-with-a-sandbox` 仅测了几乎不调用 CRIU 的 SWE-bench（Full Ckpt ≈ 0%）；二是基础镜像随时间推移出现安全更新后，`apt-get install` 才触发 `libc6` 升级（时间漂移）。
2. **事务性全盘丢弃在持续性失败下导致“无界陈旧”（§5.3 Fig. 8）**
   - 论文设计的事务性发布假设失败是瞬态的；一旦进入持续不可 dump 状态，每次成功的 ZFS 文件快照都被 CRIU 异常连带丢弃，且无任何降级或告警，导致恢复点卡死在 Turn 1–3（例如 `rstan-to-pystan` 连续失败 11 次，恢复后实际上隐式退化成了“近似 Restart 重跑”，靠运气才通过验证）。
3. **`agent-with-a-sandbox` 恢复协议对“单步同步 Turn 边界”的强假设（§6）**
   - 论文 §6 假设外部 Agent 最多只有 1 条 in-flight 命令需要重发，且假设“发出下一次 LLM 请求 = 上一轮工具已执行完”。但对于 **Terminus2 这类非阻塞交互终端（`tmux`）** 以及多轮 checkpoint 失败后的大跨度滞后，缺少跨多轮的状态对齐与执行完成屏障。
4. **Inspector 的“净变化判定”未区分“进程可恢复性”与“状态必要性”（§5.2）**
   - 编译构建任务真正依赖的是文件系统产物，但只要常驻 shell/tmux 存在脏页，Inspector 就强制要求进程级 CRIU dump，反而把原本靠 ZFS 就能保存的构建进度整体拖垮。

---

## 五、定向机制验证实验（因果闭环与全机制拼图补齐）

为实证第四节的边界分析，并补齐论文核心贡献中的 **R2 异步重叠、R3 并发与反应式调度、§6 `agent-in-a-sandbox` Fast-Forward**，完成了三组定向小实验（完整记录位于 `/proj/nfv-measurements-PG0/crab/targeted_experiments/EXPERIMENT_REPORT.md`）：

### 5.1 实验 1：CRIU `ghost-limit` 消融（因果闭环，对标 Fig. 12）
在不改动一行 Crab 源码、不改动系统全局 `/etc/criu` 的前提下，仅通过进程级 `$HOME/.criu/default.conf` 设置 `ghost-limit 64MB` + `file-locks`，重跑此前 3 个失败的 build 任务，**3/3 全部通过**：

| 任务 | 默认 CRIU (1 MB) | `ghost-limit 64 MB` | 保留 Ckpt 数 | `recovery_ms` | 总耗时 |
|---|---|---|---|---|---|
| `sqlite-with-gcov` | `failed` | **`passed`** | `2 → 5` | `1203.5 → 603.8 ms` | 6m25s → 4m41s |
| `build-pov-ray` | `failed` | **`passed`** | `2 → 17` | `1809.8 → 804.3 ms` | 13m51s → 12m27s |
| `build-pmars` | `failed` | **`passed`** | `2 → 6` | `1404.1 → 803.5 ms` | 4m39s → 3m32s |

- **结论**：67 条有效轨迹的恢复正确率从 **`64/67 (95.52%)` 提升至 `67/67 (100%)`**，直接形成因果闭环，证明 CRIU 默认 ghost-file 上限叠加事务性丢弃确为 3 起失败的第一推动力。

### 5.2 实验 2：并发扩展、选择性跳过与异步/反应式调度（对标 Fig. 15 & Fig. 18）
精选 8 条轻量独立任务，在相同故障点下运行 6 组对照（实际注入的 `7/7` 任务在 6 组下 **42/42 = 100% 恢复通过**）：

| 配置 | 阶段总耗时 | 单任务 P50 | `skip / fs / full` | `ckpt_total_ms` (P50 / Mean) | `gate_wait_ms` (P50 / P95 / Mean) | `urgent` 提权 |
|---|---:|---:|---|---:|---:|---:|
| `c1_crab`（并发 1） | **690.8 s** | 58.3 s | `15 / 13 / 16` | 244.5 / 285.6 | 343.1 / 639.4 / 305.5 | 0 |
| `c4_crab`（并发 4） | **290.3 s** (2.38×) | 55.2 s | `17 / 15 / 12` | 257.9 / 350.6 | 316.3 / 830.3 / 321.9 | 0 |
| `c8_crab`（并发 8） | **272.9 s** (2.53×) | 58.9 s | `17 / 15 / 12` | 393.5 / 405.0 | 340.6 / 775.9 / 352.8 | 0 |
| `c8_no_skip`（关闭跳过） | 271.7 s | 59.0 s | `2 / 30 / 12` | 380.8 / 457.2 | 283.4 / **987.2** / 402.0 | 0 |
| `c8_delay02_fifo`（0.2× LLM 延迟） | 285.8 s | 69.1 s | `17 / 15 / 12` | 250.7 / 324.5 | **0.0 / 0.1 / 4.0** | 0 |
| `c8_delay02_reactive`（0.2× + 反应式） | **281.5 s** | 68.8 s | `17 / 15 / 12` | 287.2 / 414.6 | **0.0** / 233.4 / 38.8 | **2** |

- **R2 异步重叠（Fig. 18 左）**：加入 `0.2×` 真实 LLM 等待窗口后，暴露门控延迟 `gate_wait_ms` 中位数从 `340.6 ms` 降至 **`0.0 ms`**，均值从 `352.8 ms` 降至 **`4.0 ms`**（隐藏 **98.9%** Checkpoint 延迟）。
- **R1 选择性跳过**：`c8_no_skip` 关闭 `require_change_signal` 后，FS 评估翻倍，`gate_wait_ms` P95 恶化 **+27%**（`775.9 → 987.2 ms`）。
- **R3 并发与反应式调度（Fig. 15 & Fig. 18 右）**：`c=1 → c=8` 实现 **2.53× 加速**且单任务 P50 不退化；`Reactive` 成功触发 `urgent` 高优提权且总耗时略降（`285.8 → 281.5 s`），但 8 并发尚未打满 2 个 checkpoint worker（`queue_wait_ms < 1 ms`），也直观说明论文为何在 64–96 高密度下才放大调度收益。

### 5.3 实验 3：`agent-in-a-sandbox`（`iFlow-cli` 与 Fast-Forward，对标 §6 Fig. 9）
- **真机容器内验证**：在真实 `runc` 容器内运行 `iFlow-cli`（`agent-in-a-sandbox`），连续 12 轮 LLM 请求全部经由 HTTP Interceptor 拦截并成功创建 **12 次真实 Checkpoint**（覆盖 FS-only 与 Full）。
- **Fast-Forward 机制验证**：通过全部 **51/51** 项官方 `iFlow` 回放与 Fast-Forward 单元测试，确认其实现细节——当旧进程恢复面对新文件系统 $C_i = (P_j, F_k), j < k$ 时，Crab 识别出 Agent 重发的重复请求并**返回 dummy no-op 工具调用参数**，推进 Agent 状态机而不重复产生副作用。

---

## 六、下一步计划与潜在科研方向

### 6.1 短期计划（1–2 周）
1. **源码精读（按模块对照论文）**：
   - Stage 1：Coordinator（`crab/interceptor.py`、`crab/system.py` 中的 Response Gate 与 Urgency Signaling）
   - Stage 2：Inspector（`crab/host_inspector/bpf/fs_monitor.bpf.c`、`process_monitor.py`、`process_filter.py`）
   - Stage 3：C/R Engine（`crab/scheduler.py`、`crab/executor.py`、`crab/workers/composite.py`、`crab/runtime/runc.py`）
2. **明确不再重复投入的方向**：基于上述全机制闭环，不再花时间重跑论文 Table 3 另外两组 `Agent+Model` 的全量 100 题刷分，尽快转入源码深挖与科研选题。

### 6.2 初步思考的科研切入点（待与老师讨论）
1. **混合/可降级 Agent C/R（Hybrid & Degradable C/R）**：针对容器级 CRIU 在真实 OS 演化中 ~20% 任务的脆弱性，设计运行时的失败感知与优雅降级机制（如 FS 快照保留 + 轻量进程重建描述，或针对不可 dump 沙箱的动态策略切换），避免事务性全盘丢弃导致的无界陈旧。
2. **跨 Turn 异步/长时工具执行的一致性快照**：打破“LLM 请求即工具静默”的同步 Turn 边界假设，解决后台编译、交互终端、常驻服务在跨 Turn 期间的 checkpoint 一致性与恢复语义。
3. **多 Agent 协作场景的分布式 C/R**：将 Crab 的单沙箱 Turn 边界扩展到存在跨 Agent 依赖与外部副作用（共享库/DB/消息传递）的多沙箱协同恢复问题。
