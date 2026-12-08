# CloudLab 服务器与项目环境记录

最后更新：2026-11-25

## 1. 服务器基本信息

| 配置 | 当前信息 |
|---|---|
| 平台 | CloudLab / Emulab |
| SSH 地址 | `<cloudlab-host>` (CloudLab c6220) |
| SSH 用户 | `<username>` |
| 主机名 | node0 |
| 操作系统 | Ubuntu 24.04.5 LTS |
| 系统架构 | x86_64 |
| Kernel | 6.8.0-149-generic |
| Git | 2.43.0 |
| sudo | 已验证可用 |

## 2. SSH 连接配置

Windows 本地私钥位置：

`<local-ssh-key-path>`

Windows CMD 连接命令：

`ssh -i "<local-ssh-key-path>" -o IdentitiesOnly=yes <username>@<cloudlab-host>`

注意：
- 私钥保存在本地 Windows，不上传到 GitHub。
- 不记录 SSH 私钥内容和 Passphrase。
- Antigravity 已成功连接该服务器。

## 3. 硬件配置

| 配置 | 实际信息 |
|---|---|
| CPU | Intel Xeon E5-2650 v2 |
| CPU 插槽 | 2 |
| 每插槽核心数 | 8 |
| 物理核心 | 16 |
| 逻辑 CPU | 32 |
| 内存 | 约 62 GiB |
| Swap | 8 GiB |
| GPU | 当前实验不需要 GPU |

## 4. 磁盘与存储

| 设备 | 容量 | 当前用途 |
|---|---|---|
| /dev/sda | 931.5 GB | 系统磁盘 |
| /dev/sda3 | 64 GB | Ubuntu 根分区 |
| /dev/sda99 | 8 GB | Swap |
| /dev/sdb | 931.5 GB | 尚未挂载，具体用途待确认 |

根分区：
- 文件系统：ext3
- 可用空间：初始检查约 57 GB

注意：
- 不要随意格式化或分区 /dev/sdb。
- 不要将物理磁盘容量误认为根分区可用容量。
- 定期使用 df -h 检查磁盘空间。

## 5. NFS 共享存储

服务器存在以下共享存储：

- /share
- /proj/nfv-measurements-PG0

目前决定暂不使用 NFS 作为项目备份区。

## 6. 项目工作目录

本地项目路径：

~/workspace/crab-reproduction

主要目录：

- benchmarks/：官方 Benchmark
- config/：官方配置
- crab/：Crab 核心代码
- docs/：官方文档
- examples/：官方示例
- integrations/：Agent 集成
- scripts/：官方脚本
- tests/：测试代码
- repro/：个人复现管理目录

个人复现目录：

repro/
├── analysis/
├── configs/
├── docs/
├── manifests/
└── scripts/

## 7. GitHub 配置

个人仓库：

https://github.com/zzy-long746/crab

官方仓库：

https://github.com/open-agent-infra/crab

Git Remote：

- origin：个人 Fork
- upstream：官方仓库

Git 身份：

- user.name：zzy-long746
- user.email：182513566+zzy-long746@users.noreply.github.com

当前工作分支：

repro/setup

初始复现基准：

- 官方分支：main
- Commit：9607d61

Git 操作原则：

- 官方代码更新从 upstream 获取。
- 自己的修改提交到 origin。
- 重要修改及时 Commit 和 Push。
- 不直接在 main 分支开展实验开发。

## 8. 服务器使用注意事项

1. CloudLab 实验服务器具有使用期限，当前预计使用周期约两周，具体以实验分配期限为准。
2. 节点本地磁盘可能随实验结束而被回收。
3. GitHub 用于保存代码、脚本、配置和复现文档。
4. 大型 Trace、Checkpoint 和实验日志不要直接提交到 GitHub。
5. 重要实验数据应及时下载到本地或其他持久化存储。
6. 更换服务器后，通过 GitHub 重新 Clone 项目并恢复实验环境。
7. 不要随意修改系统磁盘、格式化磁盘或删除其他项目的数据。

## 9. 待检查的系统依赖

以下组件尚未完成安装状态核查：

- Docker
- runc
- CRIU
- ZFS
- eBPF

后续部署 Crab 时，根据官方要求逐项检查。

