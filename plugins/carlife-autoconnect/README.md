# CarLife 自动连接 0.1.1

适用于上汽大众 ID.6 X 中国版 ICAS3 S2995，HMI HCN1.1.134。手机连上车机热点与蓝牙并发起无线 CarLife 后，插件通过车机本地服务请求连接。BetterMEB Supervisor 托管前台进程，默认关闭自启。

## 打包和安装

在仓库根目录运行 `python3 plugins/carlife-autoconnect/build.py --output build/carlife-autoconnect`，生成安装包和 SHA-256 文件。在 BetterMEB 中通过应用来源安装，或在 BetterMEB Web 本地上传压缩包。

1. 从 hook 自启切换时，先备份 `/data/lge/wlan/hook.sh`，移除其中调用 `carlife-boot.sh` 的四行，并停掉当前的 `carlife-autoconnect.service`。切换期间保持一套自动连接实例。
2. 从插件 0.1.0 升级时，先在 BetterMEB 停止旧版并确认清理完成，再上传新版。升级后保留原配置和数据。旧版 PID 记录残留时，新版会报告冲突并拒绝启动。
3. 保持自启关闭，手动启动，检查 BetterMEB 的就绪状态和 `watcher.log`。手机发起后，以车机实际进入 CarLife 和日志出现 `已 connected` 为准。通过实车验证后可在 BetterMEB 开启自启。

## 配置与依赖

插件使用 BetterMEB 提供的 `PLUGIN_CONFIG`，未提供时读取包内的 `config.json`。以下参数在启动时加载。

| 参数 | 默认 | 用途 |
|---|---|---|
| `trigger_mode` | `auto` | 优先抓包，首次抓包失败时切换到 `rsi`。设置 `capture` 可要求抓包可用。 |
| `capture_interface` / `capture_port` | `wlap` / `7999` | 手机向车机热点发送发现广播的接口和端口。 |
| `offer_window_sec` | `10` | 识别手机发起广播的时间窗口。 |
| `poll_interval_sec` | `2` | 轮询间隔。 |
| `cooldown_sec` | `15` | 两次连接尝试间的冷却时间。 |
| `connect_wait_sec` | `20` | 连接结果轮询的等待预算。 |
| `service_type` | `baiduCarlife` | 固件的 CarLife 服务类型。 |
| `device_uri` | 空 | 自动从设备快照选取。设备 ID 可能在重启后改变。 |

运行依赖 S2995 的 `rsi-send`、`rsi-subscribe` 和 `flock`。抓包模式还依赖 `tcpdump` 以及 root 或 `CAP_NET_RAW`。降级到 `rsi` 时，设备出现即触发一次尝试，手机尚未发起 CarLife 时可能连不上。

## 生命周期与回退

watcher 读到无线 CarLife 状态且触发方式可用后，manager 才在 `$PLUGIN_TMP_DIR/ready` 写入非空回执。等待超时或进程退出时由 BetterMEB 显示失败，需手动重新启动。

BetterMEB 停止插件后，检查 `$PLUGIN_TMP_DIR/cleanup.status`。收到 `CLEAN` 后可以升级、卸载或切回 hook 自启。出现 `FAILED` 时保留相关进程记录，可重试清理。插件用 PID、启动时间和 boot ID 核对 watcher、RSI 工具和抓包进程。

回退到 hook 自启时，先在 BetterMEB 停止并禁用插件，随后从备份恢复 `hook.sh` 中的 CarLife 调用。原厂启动脚本和服务无需改动。

0.1.1 为预发布版本。原 hook 方式的自动连接已在 ID.6 X S2995 实车验证。BetterMEB 版通过 ARM64 Linux 模拟验证，覆盖就绪、模拟请求、单实例和强制终止后清理。BetterMEB Supervisor 下的安装、抓包权限、连接和跨重启行为仍待实车确认。

贡献者为 jackyyc。自编脚本采用 [MIT 许可证](https://opensource.org/license/mit)。
