# Crab Telemetry 分析报告（67 条有效 Terminus2 轨迹）

## 1. 样本口径
- **有效轨迹数**：`67` 条（覆盖 `45` 个独立任务）
  - Fault 恢复通过：`64` 条
  - 确认的真实失败：`3` 条（`sqlite-with-gcov__uxijX92`、`build-pov-ray__oqNZo8y`、`build-pmars__oUXMKkP`）
  - 有效恢复率：`95.52%`（`64/67`）
- **已排除（3 条无效环境/未注入样本）**：`constraints-scheduling__qymhLz4, regex-log__AEanV5S, regex-log__tXcS3om`

## 2. Figure 13：Checkpoint 稀疏性

| 统计范围 | 总评估轮次 | Skip | Filesystem Only | Process Only | Full (FS+Proc) |
|---|---:|---:|---:|---:|---:|
| 全部轮次（67 条） | 610 | 36.56% (223) | 35.41% (216) | 0.0% (0) | 28.03% (171) |
| 剔除 Turn-0 初始基线 | 543 | 41.07% (223) | 39.78% (216) | 0.0% (0) | 19.15% (104) |
| 仅 64 条通过轨迹 | 569 | 38.49% (219) | 37.61% (214) | 0.0% (0) | 23.9% (136) |
| 仅 3 条 build 失败轨迹 | 41 | 9.76% (4) | 4.88% (2) | 0.0% (0) | 85.37% (35) |

- Checkpoint 执行结果统计（67 条）：`{"failed:full": 66, "skipped:none": 223, "succeeded:filesystem_only": 216, "succeeded:full": 105}`
  - 仅 64 条通过轨迹：`{"failed:full": 35, "skipped:none": 219, "succeeded:filesystem_only": 214, "succeeded:full": 101}`
  - 仅 3 条 build 失败轨迹：`{"failed:full": 31, "skipped:none": 4, "succeeded:filesystem_only": 2, "succeeded:full": 4}`

## 3. Figure 17：Checkpoint 延迟分解（仅成功 Checkpoint）

| 指标 (ms) | Count | Mean | P50 | P75 | P90 | P95 | P99 | Max |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Overall `checkpoint.total_ms` | 321 | 657.831 | 254.689 | 468.321 | 633.665 | 5125.718 | 5266.614 | 24251.585 |
| Filesystem-only `total_ms` | 216 | 587.307 | 228.241 | 312.575 | 539.553 | 5135.762 | 5249.858 | 5335.945 |
| Full (FS+Proc) `total_ms` | 105 | 802.908 | 462.676 | 528.829 | 653.615 | 1279.634 | 5328.844 | 24251.585 |
| Filesystem worker (`zfs snapshot`) | 321 | 333.518 | 187.417 | 304.229 | 461.56 | 568.346 | 1246.766 | 24203.915 |
| Process worker (`runc/CRIU dump`) | 105 | 322.07 | 242.009 | 283.043 | 429.688 | 491.974 | 2892.565 | 3333.105 |
| Metadata (`artifacts+manifest+retention`) | 321 | 3.932 | 3.472 | 4.036 | 5.815 | 7.477 | 13.824 | 18.887 |

### 分位桶分解（对应论文 Fig. 17 右图）

| 分位桶 | Count | Total Mean (ms) | FS Mean (ms) | Process Mean (ms) | Metadata Mean (ms) | Full 占比 |
|---|---:|---:|---:|---:|---:|---:|
| 00-10% | 32 | 153.84 | 114.34 | 0.0 | 3.36 | 0.0% |
| 10-20% | 32 | 172.76 | 130.22 | 0.0 | 3.26 | 0.0% |
| 20-30% | 32 | 202.21 | 159.37 | 16.48 | 3.52 | 9.4% |
| 30-40% | 32 | 226.98 | 179.99 | 27.6 | 3.38 | 15.6% |
| 40-50% | 32 | 243.71 | 185.86 | 58.36 | 3.83 | 31.2% |
| 50-60% | 32 | 271.95 | 196.6 | 100.66 | 3.88 | 46.9% |
| 60-70% | 32 | 344.13 | 265.36 | 98.74 | 3.57 | 40.6% |
| 70-80% | 32 | 460.67 | 359.39 | 170.74 | 4.2 | 59.4% |
| 80-90% | 32 | 545.01 | 430.81 | 279.16 | 7.23 | 84.4% |
| 90-100% | 33 | 3857.07 | 1283.55 | 295.82 | 3.11 | 39.4% |

## 4. Figure 14 / 16 与恢复开销

| 指标 (ms) | Count | Mean | P50 | P95 | P99 | Max |
|---|---:|---:|---:|---:|---:|---:|
| Coordinator forward (`interceptor.request.forward`) | 610 | 3.52 | 3.626 | 5.79 | 6.955 | 9.414 |
| Scheduler evaluate (`scheduler.evaluate`) | 610 | 0.284 | 0.245 | 0.586 | 1.141 | 2.153 |
| Restore total (`restore.total_ms`) | 67 | 1080.128 | 522.515 | 1718.589 | 10727.444 | 27460.0 |
| Restore filesystem (`restore.filesystem_ms`) | 67 | 864.439 | 328.095 | 1468.192 | 10151.596 | 26188.843 |
| Restore process (`restore.process_ms`) | 67 | 212.483 | 167.462 | 253.25 | 1302.815 | 1369.422 |
| End-to-end recovery (`benchmark.end_to_end_recovery_ms`) | 67 | 2751.765 | 1163.749 | 16155.556 | 27918.964 | 31012.008 |

- **混合版本恢复（`C_i = (P_j, F_k), j != k`）**：`51/67`（`76.12%`），平均/P50 进程-文件间隔轮数：`2.896` / `2.0` turns。
- **Checkpoint 体积**：Process dump P50/P95 = `1.796` / `114.754` MB；ZFS written P50/P95 = `0.202` / `150.498` MB。
