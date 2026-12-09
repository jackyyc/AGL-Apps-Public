## 变更

新增 BetterMEB 进程插件 `favw-tencent-mycar-fix` 0.1.0，修复一汽大众 ID 系列软件版本 3001.01 上「微信发送地点后车机不弹窗」。作者 AlieZ777，原始项目 [favw-3001-tencentmycar-fix](https://github.com/AlieZ777/favw-3001-tencentmycar-fix)。

- 根因：车机收到微信地点后返回 `HTTP 201`，但导航界面在 `CCellLib_Popup::DealPOISendToCar` 的微信分支只放行厂商编号 `4`（上汽大众），一汽大众车机是 `5`，弹窗在构造前退出；官方 App 走通用分支所以正常。
- 做法：核对 3001.01 固件标记与三项原厂组件摘要及只读挂载，用内置 UPX 5.3.1 解包原厂 `MXNavi`，改写 `0x789FAC` 处使微信分支同时接受 `4` 和 `5`，再把 `/data/lge/navi/navicore` 原子切到 `/data/lge/navi/favw-3001-tencentmycar-fix` 并重启导航；95 秒内修正版没起来会自动回退原厂。
- 受管生命周期：`run.sh` 安装后写 `ready`，每 10 秒巡检，状态丢失最多重装 3 次；停止插件即恢复原厂；`cleanup.sh` 独立恢复并写 `CLEAN` / `FAILED`。默认关闭自启。
- 工作流新增 `favw-tencent-mycar-fix` job（测试、`sh -n`、打包、包校验、上传产物），并加入 `publish` 的 `needs`。

## 目录

```text
plugins/favw-tencent-mycar-fix/
  manifest.json        受管运行清单（daemon / 3001 / 默认关闭自启）
  plugin.json          商店下载描述（固定提交、SHA-256 与真实 Release 附件）
  catalog-entry.json   首发实验性预发布标记
  run.sh               exec manager/manager.sh serve
  cleanup.sh           exec manager/manager.sh cleanup
  manager/common.sh    路径、摘要常量与共用校验
  manager/install.sh   解包、打补丁、切链、等待启动（含自动回退）
  manager/restore.sh   切回原厂并清理（幂等）
  manager/manager.sh   受管生命周期 serve / cleanup
  bin/upx              UPX 5.3.1 Linux ARM64（固定摘要）
  bin/UPX-LICENSE      GPL-2.0-or-later 许可证与 COPYING
  build.py             确定性 tar.gz
  verify_package.py    条目、权限、摘要校验
  tests/               12 项结构、shell 语法与补丁契约回归
  README.md            适用范围、安装、回退、风险、许可
```

不含原厂 JAR、固件或派生二进制；`third-party/upx/` 源码树没有带入，只保留运行所需的解包器和许可证文本。

## 本地验证

- `build.py` → `favw-tencent-mycar-fix-0.1.0.tar.gz`，最终包摘要写入同名 `.sha256` 文件。
- `verify_package.py`：12 个条目、权限、逐文件内容与摘要通过。
- `unittest`：12 项通过（清单字段、逐文件 shell 语法、POSIX 换行、补丁与摘要常量、`bin/upx` 固定摘要与 AArch64 ELF 头、两次构建字节一致、运行目录名）。
- `tools/test-plugin-release.py` 覆盖共享发布器：模拟提升到 `0.1.1` 后，不依赖固件或 JDK，执行测试、逐文件 shell 检查、构建与包校验，并生成摘要。

## 发布说明

`catalog.tsv` 与 `plugin.json` 同步登记 `0.1.0`，下载描述绑定 `package-assets` 的固定提交、安装包真实 SHA-256 和经过校验的 Release 附件 ID；首发标记为实验性预发布。

PR 的 Actions 只测试、构建、校验并上传临时产物，`publish` 任务跳过。合并后的 `main` 发布流程会生成商店目录；后续只需提升 `manifest.json` 版本，共享发布器便会自动测试、打包、发布并更新目录。

## 验证范围

| 项 | 结果 |
| --- | --- |
| 实车 | 一汽大众 ID.4 CROZZ，软件版本 3001.01：微信与官方 App 分别弹窗，整机重启后复测通过；恢复后链接与运行进程均指回原厂 |
| 打包、权限、摘要、重复构建 | 通过（开发机） |
| 其他固件、休眠、长期运行 | 未验证 |

## 风险

- 需要 root，启动与停止都会重启 `naviengine.service`，导航短暂不可用。
- 修正版由原厂二进制派生，`payload/MXNavi` 仍属原权利人，不随包分发。

## 许可

插件脚本与构建代码 MIT。`bin/upx` 为未修改的 UPX 5.3.1 Linux ARM64 构建，SHA-256 `d07ae3136e54eb25c5681e78a3bc206d7858570338dec8e741149f983663b7de`，GPL-2.0-or-later，许可证随包提供，源码见上游发布页。
