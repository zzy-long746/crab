# 任务 1：`/dev/sdb` 磁盘健康状态核查报告

> **核查日期**：2026-12-08
> **核查方式**：纯只读检测（`lsblk -f /dev/sdb` + `sudo smartctl -H -A /dev/sdb`），未执行任何分区、格式化或挂载操作。

---

## 一、原始 SMART 核心指标汇总

设备：`/dev/sdb`（1 TB Seagate 机械硬盘，当前无文件系统、未挂载）
`SMART overall-health self-assessment test result: PASSED`（尚未跌破厂商强制报废阈值，但底层原始计数已出现严重老化/坏道告警）：

| SMART ID | 属性名 | VALUE / WORST / THRESH | 原始值 (`RAW_VALUE`) | 状态解读 |
|---:|---|---:|---:|---|
| **197** | `Current_Pending_Sector`（待映射不稳定扇区） | 096 / 082 / 000 | **698** | **⚠️ 高危**：698 个扇区读取失败、等待重映射（健康盘应为 `0`） |
| **187** | `Reported_Uncorrect`（已报告不可修复错误） | **001 / 001** / 000 | **1,799** | **⚠️ 高危**：归一化健康值已跌到最低分 `001`，累计 1,799 次不可纠错读取错误 |
| **5** | `Reallocated_Sector_Ct`（已重映射坏扇区） | 100 / 100 / 010 | **32** | **⚠️ 异常**：已出现 32 个物理坏扇区并消耗备用扇区（健康盘应为 `0`） |
| **1** | `Raw_Read_Error_Rate`（原始读取错误率） | 072 / **042** / 044 | `148,192,630` | **⚠️ 曾超阈值**：`WHEN_FAILED = In_the_past`（历史最差值 42 已低于阈值 44） |
| **188** | `Command_Timeout`（I/O 命令超时） | 100 / 099 / 000 | `34,360,262,666` | **⚠️ 异常**：存在反复 I/O 超时记录 |
| **9** | `Power_On_Hours`（通电时长） | 077 / 011 / 000 | `20,545 h` (~2.3 年) | 老盘正常范围（本身不是风险主因） |
| **198** | `Offline_Uncorrectable` | 100 / 100 / 000 | `0` | 离线扫描未记坏道 |
| **194** | `Temperature_Celsius` | 026 / 040 / 000 | `26 °C` | 温度正常 |

---

## 二、结论与使用建议

1. **为什么之前未挂载（一手数据依据）**：
   - 风险**不是**因为 `Power_On_Hours` 通电时间长，而是因为盘上确实存在 **698 个 `Current_Pending_Sector`（待映射坏道）**、**1,799 次 `Reported_Uncorrect`（不可修复读取错误，`VALUE=001`）** 和 **32 个已重映射物理坏扇区**，且 `Raw_Read_Error_Rate` 曾跌破过阈值。
   - 外加本机为约 10 人共用的 CloudLab 共享节点，未经协调不宜格式化共享裸盘。
2. **如果后续在同节点（或新节点）确需使用 `/dev/sdb` 的安全方案**：
   - **前提**：在 `apt058` 这块盘上，鉴于存在 698 个 pending bad sectors，**绝对不要存放任何重要日志、源码或长期数据**；仅可作为**可随时重建的临时缓存区**（如 `.cache/crab/images` 导出的 rootfs 缓存），重要结果仍落盘到 NFS（`/proj`）并同步 GitHub。
   - **不迁移 Docker 的隔离用法**：若换到健康的新节点且同组确认 `/dev/sdb` 无人占用，格式化挂载至 `/mnt/sdb` 后，只需将 Crab 的 `.cache/crab/images` 与 ZFS backing file 指向 `/mnt/sdb`，**完全不动共享的 `/var/lib/docker`**，即可将单任务根盘占用减半且零副作用。
