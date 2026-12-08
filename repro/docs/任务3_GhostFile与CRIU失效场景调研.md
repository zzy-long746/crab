# 任务 3：Ghost File 规模、成因、跨任务分化与 CRIU 失效场景调研

> **目的**：直接回应组会中老师的三个核心追问——① 超限 Ghost File 到底多不多；② 什么具体的 Agent 行为决定 Ghost File 的大小；③ 不同类别 Agent 任务是否存在显著分化（论文是否可能 cherry-pick）；并通过 `0–500 MB` 本地实测微基准证明“简单调大 `ghost-limit` 治标不治本”。

---

## 一、什么 Agent 行为决定了 Ghost File 的大小？

在 Linux 中，只要一个文件被 `unlink`/`rm`/覆盖替换，但仍有存活进程持有其 `fd` 或 `mmap` 映射，它就变成 `(deleted)` Ghost File。**Ghost File 的大小直接等于该被删文件在磁盘上的完整逻辑大小（`st_size`）**，而非进程在内存里读了多少页。

| 行为类别 | 典型 Agent 操作 | 为什么会产生 Ghost File | 常见规模 |
|---|---|---|---|
| **1. 包管理升级系统库/二进制** | `apt-get install/upgrade`、`pip install -U`、`conda` | 原子替换（写新文件 + `rename` 覆盖旧文件），常驻 `bash`/`tmux`/`python` 仍映射旧 `.so` | **1 MB – 数百 MB**（`libc.so.6` ~1.3 MB；`libstdc++` ~1.1 MB；`libtorch`/`libcuda` 可达数百 MB） |
| **2. 数据库与工具临时表** | SQLite（`/var/tmp/etilqs_*`）、PostgreSQL、`sort`、编译器 | 经典编程惯用法：`open()` 后立刻 `unlink()`，进程崩溃 OS 自动回收空间 | **1 MB – 数 GB**（本实测 `query-optimize` 撞到 `1.217 MiB`） |
| **3. Python / ML 临时对象与共享内存** | `tempfile.TemporaryFile()`、PyTorch/Ray `/dev/shm`、mmap 缓冲 | `TemporaryFile()` 在 Linux 下创建后默认立刻 `unlink` | **几十 MB – 数十 GB** |
| **4. 清理正在写入的日志** | Agent 执行 `rm server.log` 释放空间，但后台服务未重启 | 目录项被删，但后台服务仍持有 `fd` 持续追加写入 | **几十 MB – 数 GB**（且随写入持续变大） |
| **5. 重新编译覆盖运行中程序** | `make install` 覆盖正在跑的二进制或 `.so` 插件 | 旧服务进程未重启仍映射旧 ELF 文件 | **几 MB – 数百 MB** |
| **小 Ghost File 场景（<1 MB）** | 普通文本编辑临时交换文件、小配置文件覆盖、短命纯读脚本 | 文件本身很小，或操作完进程立刻退出释放 inode | **几 KB – 几百 KB**（不触发默认 1 MB 报错） |

---

## 二、67 条有效轨迹按官方任务类别分组统计（跨任务分化实证）

直接读取 `~/workspace/terminal-bench/original-tasks/<task>/task.yaml` 的官方 `category` 字段，对全部 67 条有效轨迹做分组统计：

| 官方任务类别 (`category`) | 轨迹数 | 独立任务数 | 总轮次 | Full 评估次数 | `failed:full` 次数 | 触发 Ghost File 轨迹数（占比） | 最终恢复失败数 |
|---|---:|---:|---:|---:|---:|---:|---:|
| **`data-science`** | 5 | 3 | 65 | 33 | **24 (72.7%)** | **3 / 5 (60.0%)** | 0 *(靠重放过关)* |
| **`system-administration`** | 1 | 1 | 8 | 6 | **5 (83.3%)** | **1 / 1 (100.0%)** | **1** |
| **`model-training`** | 2 | 2 | 14 | 11 | **5 (45.5%)** | **1 / 2 (50.0%)** | 0 *(靠重放过关)* |
| **`software-engineering`** | 23 | 15 | 257 | 58 | **27 (46.6%)** | **2 / 23 (8.7%)** | **2** |
| **`file-operations`** | 5 | 3 | 37 | 14 | 1 (7.1%) | **1 / 5 (20.0%)** | 0 |
| **`debugging`** | 5 | 3 | 38 | 9 | 2 (22.2%) | 0 | 0 |
| **`optimization`** | 2 | 1 | 9 | 6 | 2 (33.3%) | 0 | 0 |
| `security` / `mathematics` / `scientific-computing` / `machine-learning` / `data-processing` / `data-querying` / `games` / `personal-assistant` / `video-processing` | 24 | 17 | 182 | 34 | **0 (0.0%)** | **0 / 24 (0.0%)** | 0 |
| **合计** | **67** | **45** | **610** | **171** | **66 (38.6%)** | **9 / 67 (13.4%)** | **3** |

**核心结论（直接回应“不同 Agent 行为分化 & 论文是否 cherry-pick”）**：
1. **跨任务类型呈现极端分化**：
   - 在 **数据科学（60%）**、**模型训练（50%）**、**系统运维（100%）** 与 **C/C++ 编译构建** 类任务中，Agent 频繁执行 `apt`/`pip` 安装底层库、运行数据库查询临时表，导致 Full Checkpoint 占比极高且 Ghost File 频繁触发；
   - 而在纯代码修改/算法/安全/数学类任务（以及论文中 **SWE-agent @ SWE-bench**，论文 Fig. 13 显示其 Full Ckpt ≈ 0%），几乎不触发 CRIU dump，自然完全看不到 Ghost File 问题。
2. **关于论文效果的客观判断**：与其说作者刻意 cherry-pick，不如说是 **Benchmark 负载结构（SWE-bench 偏纯代码）+ 基础镜像时间漂移（早期镜像无需升级 `libc6`）** 共同掩盖了该问题；一旦放到真实运维、编译、数据科学和 ML 训练 Agent 上，Ghost File 与 CRIU 脆弱性就会大面积暴露。

---

## 三、`0–500 MB` Ghost File 对 CRIU 性能影响实测微基准

为证明“**不能靠简单把 `ghost-limit` 调大到 1 GB 来一劳永逸解决问题**”，使用 [bench_criu_ghost_size.py](file:///users/IcyLI/workspace/crab-reproduction/repro/scripts/bench_criu_ghost_size.py) 在本地 `runc` 容器（`python:3.11-slim`）中构造 `0 / 1 / 10 / 50 / 200 / 500 MB` 的非稀疏 unlinked Ghost File，设置 `ghost-limit 1 GB`，每档跑 2 次取均值（原始数据位于 `/proj/nfv-measurements-PG0/crab/targeted_experiments/ghost_microbench/ghost_size_microbench.json`）：

| Ghost File 大小 (MB) | CRIU Dump 冻结耗时 (ms) | CRIU Restore 耗时 (ms) | CRIU 镜像总大小 (MB) | 其中 Ghost 镜像大小 (MB) |
|---:|---:|---:|---:|---:|
| **0** *(稳态 trial 2)* | 218.4 *(含冷启均值 384.9)* | 138.9 *(均值 159.5)* | 2.86 *(均值 3.16)* | 0.00 |
| **1** | 223.9 | 143.0 | 4.87 | 1.00 |
| **10** | 255.0 | 159.2 | 13.86 | 10.00 |
| **50** | 251.3 | 225.6 | 53.86 | 50.00 |
| **200** | **501.3** *(2.3×)* | **436.4** *(3.1×)* | **203.86** *(71×)* | **200.00** |
| **500** | **1,083.3** *(5.0×)* | **860.3** *(6.2×)* | **503.86** *(176×)* | **500.00** |

**量化结论**：
1. **1:1 无去重全量拷贝放大**：CRIU 每次 Checkpoint 都会把整个 Ghost File 原样拷贝写盘（500 MB Ghost File 使单个 CRIU 镜像从 `2.86 MB` 暴涨 **176 倍**至 `503.86 MB`），且只要进程不退出，**后续每一轮 Full Checkpoint 都要重复全量拷贝**，彻底破坏 ZFS 写时复制（CoW）的增量优势。
2. **冻结延迟与恢复延迟线性恶化**：500 MB 时单沙箱单次 dump 冻结即达 **1.08 秒**（稳态 5×），restore 达 **860 ms**（6.2×）。在 Crab 论文目标的 **64–96 并发高密度**下，哪怕仅 1/4 沙箱持有 200 MB Ghost File，单轮并发写盘就会产生 **3–5 GB** 同步 I/O 尖峰，直接击穿宿主机存储带宽。

---

## 四、CRIU 其他常见不可 Dump / 失效场景盘点

结合我们 67 条日志实证与生产常见负载，Ghost File 只是 CRIU 脆弱性的冰山一角：

| 失效场景 | 来源 | 根本原因 |
|---|---|---|
| **Ghost File 超限 / I/O 放大** | 本实验实测（9/67 轨迹，61 次） | `apt` 升级 `.so`、SQLite 临时表、Python `TemporaryFile`、删除写入中日志 |
| **文件锁（`flock`/`fcntl`）** | 本实验实测（2/67 轨迹，`merge-diff-arc-agi-task`） | `runc checkpoint` 默认未传 `--file-locks` |
| **`/proc` 短命子进程退出竞态** | 本实验实测（1/67 轨迹，`kv-store-grpc`） | CRIU 遍历 `/proc` 时并发子进程恰好退出 |
| **活跃外部 TCP/TLS 长连接** | 联网 / API / 数据库 Agent | 恢复后对端已重置或加密会话状态失效 |
| **嵌套虚拟化（QEMU/KVM）** | 系统/内核测试 Agent（如 `qemu-*`） | CRIU 无法 dump `/dev/kvm` 虚拟化设备上下文 |
| **GPU / CUDA 上下文** | ML 训练 / 推理 Agent | 显存与 NVIDIA 驱动状态不在 CRIU 标准支持范围 |
| **FUSE / 特殊挂载点** | 数据湖 / 远程挂载 Agent | CRIU 对用户态文件系统挂载点恢复支持受限 |
