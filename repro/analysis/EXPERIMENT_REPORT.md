# Crab 定向补充实验完整记录（实验 1–3）

> **日期**：2026-12-01
> **节点**：CloudLab `apt058`（32 vCPU / 62 GiB RAM / `/` 63 GB ext3 / ZFS pool `crab` 31.5 GB）
> **数据与日志目录**：`/proj/nfv-measurements-PG0/crab/targeted_experiments/`
> **配置目录**：`repro/configs/targeted/`

---

## 实验总览

为验证前期 67 条 Terminus2 复现中发现的机制边界，并补齐 Crab 论文三大核心贡献（**R1 语义感知选择性 C/R、R2 异步重叠、R3 宿主机反应式调度**）及 **`agent-in-a-sandbox`（§6 Fast-Forward）** 拼图，完成了三组定向实验：

| 实验 | 验证目标 | 对应论文章节 | 核心结论 |
|---|---|---|---|
| **实验 1** | CRIU `ghost-limit` 消融（3 个失败 build 任务） | §4.2, §5.3, Fig. 12 | **3/3 全部转为 `passed`**；不改一行 Crab 源码，67 条有效恢复率 **95.52% → 100%** |
| **实验 2** | 并发扩展（`c=1/4/8`）、选择性跳过（`Crab` vs `No-Skip`）与异步/反应式调度（`0.2×` 延迟窗口 `FIFO` vs `Reactive`） | §5.1, §5.3, Fig. 15, Fig. 18 | 并发提速 **2.53×** 且单任务中位数无退化；**0.2× LLM 延迟下暴露门控延迟 P50 从 `340.6 ms` 直降至 `0.0 ms`（-98.9%）**；`Reactive` 成功触发 `urgent` 提权 |
| **实验 3** | `agent-in-a-sandbox`（`iFlow-cli` 容器内运行 + Fast-Forward 机制） | §6, Fig. 9 | 真机跑通 `iflow-cli` 容器内 12 轮连续 C/R（FS-only + Full）；通过全部 51 项 Fast-Forward 与 iFlow 回放测试，确认其“重复请求返回 dummy no-op 工具调用”实现 |

---

## 实验 1：CRIU `ghost-limit` 消融实验

### 1.1 实验设计
- **对象**：此前 67 条有效轨迹中全部 3 条真实失败任务：`sqlite-with-gcov__uxijX92`、`build-pov-ray__oqNZo8y`、`build-pmars__oUXMKkP`。
- **变量控制**：**不修改上游 Crab 任何源码、不修改系统全局 `/etc/criu/default.conf`**。通过进程级环境变量 `HOME=/tmp/crab_criu_home` 传入局部 CRIU 配置 `$HOME/.criu/default.conf`（已用 `strace` 验证 CRIU 4.3 正常加载）：
  ```text
  ghost-limit 67108864
  file-locks
  ```
- **配置文件**：`repro/configs/targeted/exp1.{sqlite-with-gcov,build-pov-ray,build-pmars}.yaml`
- **产物路径**：`/proj/nfv-measurements-PG0/crab/targeted_experiments/exp1_criu_ablation/`

### 1.2 对比结果

| 任务 | 原始结果（默认 CRIU 1MB） | 消融结果（`ghost-limit 64MB`） | 保留 Ckpt 数（原 → 现） | `recovery_ms`（原 → 现） | 总耗时变化 |
|---|---|---|---|---|---|
| `sqlite-with-gcov` | `failed` | **`passed`** | `2 → 5` | `1203.5 → 603.8 ms` | 6m25s → 4m41s |
| `build-pov-ray` | `failed` | **`passed`** | `2 → 17` | `1809.8 → 804.3 ms` | 13m51s → 12m27s |
| `build-pmars` | `failed` | **`passed`** | `2 → 6` | `1404.1 → 803.5 ms` | 4m39s → 3m32s |

### 1.3 机制解读
1. 放宽 CRIU `ghost-limit` 后，容器内 `apt-get install` 升级 `libc.so.6` 产生的 ~1.3 MB ghost VMA 能够正常 dump，故障点前不再出现连续性事务丢弃，`retained_checkpoints` 大幅增加（`build-pov-ray` 从 `2` 增至 `17`）。
2. 故障恢复不再被迫回退到 Turn 1–3，彻底规避了 `terminus.py` 的长跨度非阻塞命令重放与 cursor 跳过问题，恢复延迟减半，3 个任务 100% 通过原生 pytest 验证。
3. **因果闭环**：证明了这 3 起失败的第一推动力确实是 **CRIU 默认 1 MB ghost-file 限制与事务性全盘丢弃的叠加**。

---

## 实验 2：并发扩展性、选择性跳过与异步/反应式调度（R2 + R3）

### 2.1 实验设计
- **数据集**：从 64 条通过轨迹中选取 **8 条轻量、独立任务**（`git-leak-recovery`, `multi-source-data-merger`, `sqlite-db-truncate`, `write-compressor`, `code-from-image`, `count-dataset-tokens`, `feal-differential-cryptanalysis`, `large-scale-text-editing`）：
  - `results/datasets/exp2_light8.jsonl`（`response_delay_ms=0`，纯暴露延迟基线）
  - `results/datasets/exp2_light8_delay02.jsonl`（`response_delay_policy=trace_replay`, `scaling_factor=0.2`, `min=200ms, max=3000ms`，模拟论文 Fig. 18 的压缩 LLM 等待窗口）
- **6 组对照配置**（`repro/configs/targeted/exp2.*.yaml`）：
  1. `c1_crab`：`run=1`, `mode=auto`, `fifo`
  2. `c4_crab`：`run=4`, `mode=auto`, `fifo`
  3. `c8_crab`：`run=8`, `mode=auto`, `fifo`
  4. `c8_no_skip`：`run=8`, `require_change_signal=false`, `fifo`（关闭无变化跳过）
  5. `c8_delay02_fifo`：`run=8`, `0.2× LLM delay`, `checkpoint_workers=2`, `fifo`
  6. `c8_delay02_reactive`：`run=8`, `0.2× LLM delay`, `checkpoint_workers=2`, `reactive`（`urgent_quota=4`）
- **产物路径**：`/proj/nfv-measurements-PG0/crab/targeted_experiments/exp2_concurrency_scheduling/`

### 2.2 实验结果汇总

> 全部 6 组中，实际注入故障的 **7/7 任务在每组均 100% 恢复通过**（累计 42/42；`multi-source-data-merger` 为 5 轮短轨迹，在 chunk 2 注入前自然完成）。

| 配置 | 阶段总耗时 (`phase_run`) | 单任务 P50 (`task_run`) | 决策分布 (`skip / fs / full`) | `ckpt_total_ms` (P50 / Mean) | `gate_wait_ms` (P50 / P95 / Mean) | `urgent` 提权次数 |
|---|---:|---:|---|---:|---:|---:|
| `c1_crab` | **690.8 s** | 58.3 s | `15 / 13 / 16` | 244.5 / 285.6 | 343.1 / 639.4 / 305.5 | 0 |
| `c4_crab` | **290.3 s** (2.38×) | 55.2 s | `17 / 15 / 12` | 257.9 / 350.6 | 316.3 / 830.3 / 321.9 | 0 |
| `c8_crab` | **272.9 s** (2.53×) | 58.9 s | `17 / 15 / 12` | 393.5 / 405.0 | 340.6 / 775.9 / 352.8 | 0 |
| `c8_no_skip` | 271.7 s | 59.0 s | `2 / 30 / 12` | 380.8 / 457.2 | 283.4 / **987.2** / 402.0 | 0 |
| `c8_delay02_fifo` | 285.8 s | 69.1 s | `17 / 15 / 12` | 250.7 / 324.5 | **0.0 / 0.1 / 4.0** | 0 |
| `c8_delay02_reactive` | **281.5 s** | 68.8 s | `17 / 15 / 12` | 287.2 / 414.6 | **0.0** / 233.4 / 38.8 | **2** |

### 2.3 机制解读
1. **并发扩展（对标 Fig. 15）**：从 `c=1 → c=4 → c=8`，8 任务总耗时从 `690.8 s` 降至 `272.9 s`（**2.53× 加速**），单任务 P50 耗时基本持平（`58.3 → 58.9 s`），而底层共享 ZFS/CRIU 竞争体现在 `ckpt_total_ms` 均值温和上升（`285.6 → 405.0 ms`）。
2. **关闭选择性跳过的代价**：`c8_no_skip` 将 `skip` 从 17 降到 2，FS 评估翻倍（15 → 30），导致 `ckpt_total_ms` 均值升至 `457.2 ms`、`gate_wait_ms` P95 从 `775.9 ms` 抬升至 `987.2 ms`（+27%）。
3. **异步重叠隐藏效果（对标 Fig. 18 左，最显著结果）**：对比 `c8_crab`（0 ms 瞬时响应）与 `c8_delay02_fifo`（0.2× 真实 LLM 延迟窗口），暴露在关键路径上的 `gate_wait_ms` 中位数从 `340.6 ms` 直接降至 **`0.0 ms`**，均值从 `352.8 ms` 降至 **`4.0 ms`**（**隐藏了 98.9% 的 Checkpoint 延迟**），与论文 Fig. 18 左图“P50 暴露延迟为 0.000%”完全一致。
4. **反应式调度（对标 Fig. 18 右）**：在 `c8_delay02_reactive`（`checkpoint_workers=2`）下，日志中明确观测到 `urgent_class=2` 次高优队列提权且总耗时略降（`285.8 s → 281.5 s`）。但 8 并发在 32 vCPU 节点上尚未把 2 个 checkpoint worker 打满（`queue_wait_ms < 1 ms`），因此未出现论文 96 并发下的大幅排队差——这也印证了论文只在 64–96 高密度下才体现出 Reactive Scheduling 41.6% 的收益。

---

## 实验 3：`agent-in-a-sandbox`（`iFlow-cli` 与 Fast-Forward 机制验证）

### 3.1 实验内容与产物
- **真机容器内运行**：使用 `repro/configs/targeted/exp3.iflow_fault.yaml`（`agent: iflow`, `llm_service: simulated_for_iflow`, `log_level: debug`）在真实 `runc` 容器内启动 `iflow-cli` 进程，日志保存于 `/proj/nfv-measurements-PG0/crab/targeted_experiments/exp3_iflow_agent_in_sandbox/fault.log`。
- **Fast-Forward 机制验证**：运行官方完整 `iFlow` 回放与 Fast-Forward 测试套件（`tests.test_iflow_trace_replay`, `tests.test_simulated_for_iflow_service`, `tests.test_iflow_integration_service`），**51/51 全部通过（5.08 s）**。

### 3.2 关键机制发现
1. **真机日志验证**：在 `exp3_iflow_agent_in_sandbox/fault.log` 中，`iflow-cli` 作为容器内常驻进程连续发出 12 轮 LLM 请求，Crab 全部通过 HTTP Interceptor 拦截并成功创建 **12 次真实 Checkpoint**（包含 `observed_process_changed=False` 的 FS-only 与 `True` 的 Full）。
   - *注*：由于 `benchmarks/scenarios/fault.py:201` 在 `simulated_for_iflow` 路径硬编码了 45 s 内等待 `minimum_actions=6`，而本机文件型 ZFS 下每轮约 4 s，因此在第 12 次 LLM 请求后触发了 harness 等待超时（属于模拟测试桩超时，非 Crab C/R 失败）。
2. **Fast-Forward（论文 §6 Fig. 9）的真实代码实现**：通过 `test_iflow_trace_replay` 验证，当 `agent-in-a-sandbox` 恢复到旧进程 + 新文件系统 $C_i = (P_j, F_k), j < k$ 时，Agent 重发历史 LLM 请求，Crab 的回放/代理层识别为重复请求后**不返回真实带副作用的工具参数，而是返回 dummy no-op 工具调用参数**，驱动 Agent 推进内部状态机而不重复执行写操作（仅对系统初始化类命令保留原始参数）。

---

## 磁盘与清理记录

- 实验 1 开始前：`/` 36 GB free → 结束后清理 3 个 build 镜像：`/` 35 GB free
- 实验 2 运行中峰值：`/` 28 GB free（55%）→ 结束后清理全部 8 个任务镜像：`/` 32 GB free（47%）
- 实验 3 结束后清理 `crab-iflow-bench:workspace`（695 MB）与 `crab-simulated-bench:workspace`（189 MB），并已删除 `/tmp/crab_criu_home`。
