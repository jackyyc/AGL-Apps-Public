# AGL Apps 公开版

这是面向 BetterMEB 用户的公开版插件仓库，提供灯光精灵、日夜自动模式和 N-SPORT 电子声浪。

[仓库主页](https://github.com/vw-id-headunit-lab/AGL-Apps-Public)用于浏览说明与源码，[Releases](https://github.com/vw-id-headunit-lab/AGL-Apps-Public/releases)提供安装包下载，可在 BetterMEB Web 本地上传安装。

## 插件

| 插件 | 版本 | 支持固件 | 功能 |
|---|---|---|---|
| [灯光精灵 / SmartLight](plugins/smartlight-agl/docs/bettermeb.md) | 0.5.5 | 2995、3001 | 仪表导航转向联动 ID.Light，按车速提前提醒，并处理异常断电后遗留的灯带请求。 |
| [日夜自动模式](plugins/auto-day-night/README.md) | 0.2.6 | 2995、3001（实验） | 跟随原厂日夜信号切换主题，默认 0.5 秒渐变、3 分钟自动切换间隔，可手动选择日间或夜间。 |
| [N-SPORT 电子声浪](plugins/nsport-studio/README.md) | 1.0.6 | 2961、2995、3001（实验） | 五种发动机音色、Web 控制台与原生界面；默认关闭自启和播放。 |
| [方向盘按键增强](plugins/steering-key-enhance/README.md) | 1.0.0 | 2995 | 语音键接听/挂断与语音助手选择，OK 键控制 CarLife 播放/暂停；默认关闭自启，BetterMEB 安装包实车待验。 |
| [控制台](plugins/bench-console/README.md) | 1.0.2 | 3001 | 原厂应用网格中的终端入口，支持 USB 键盘执行命令和回显。 |
| [OK 触摸重置里程](plugins/ok-trip-reset/README.md) | 0.1.0 | 2995 | 轻触 OK 后抬手，清零小仪表当前显示的「自启动起」或「累计」。保留原厂短按，默认关闭自启。 |
| [腾讯我的车定位弹窗修复](plugins/favw-tencent-mycar-fix/README.md) | 0.1.0 | 3001.01 | 修复一汽大众 ID 微信发送地点后不弹窗；启停会重启导航，默认关闭自启。 |

插件的具体操作、作者信息和验证范围见各自说明。3001 为实验适配，N-SPORT 实车音频仍待验证。

## 开发与发布

完整开发约定见 [开发文档](docs/README.md)及[插件开发规则](docs/PLUGIN-DEVELOPMENT.md)，包含受管生命周期、原生 HMI 页面、固件适配、测试与发布要求。

发布入口是七列 [catalog.tsv](catalog.tsv) 和 `plugins/<id>/plugin.json`。插件保留源码、作者信息及各自许可证。[自动构建流程](.github/workflows/plugin-release.yml)执行目录与发布工具检查、Go race/vet、Java/Python 回归及 N-SPORT Web 测试，生成 Linux ARM64 安装包。`main` 上的发布会同步生成 V2 目录 Release。

后续发布新插件版本时，提升相应运行清单的版本：

- SmartLight：`plugins/smartlight-agl/deploy/plugins/smartlight-agl/manifest.json`。
- 日夜自动模式：`plugins/auto-day-night/manifest.json`。
- N-SPORT：`plugins/nsport-studio/manifest.json`。
- 方向盘按键增强：`plugins/steering-key-enhance/manifest.json`。
- 控制台：`plugins/bench-console/manifest.json`。
- OK 触摸重置里程：`plugins/ok-trip-reset/manifest.json`。
- 腾讯我的车定位弹窗修复：`plugins/favw-tencent-mycar-fix/manifest.json`。

安装包保存在独立的 `package-assets` 分支，下载描述绑定固定提交及真实 SHA-256。目录 `catalog-vN` 包含 `catalog.tsv`、`index.json`、`catalog-release.json`、`catalog-snapshot.tar.gz` 和 `SHA256SUMS`，标签指向无源码祖先的 `catalog-assets` 分支。发布配置见 [catalog-publish.json](catalog-publish.json)。已发布版本的安装包不覆盖。

Go 程序裁剪符号与调试信息。日夜 Java 构建使用锁定版本和摘要的 ProGuard，并在打包前运行保护后的 JVM 回归；映射不进入发布附件。`source/{2961,2995,3001}/` 中的 Git LFS 原厂输入仅供编译，权利归原权利人，不随插件运行包分发。设备凭据、绑定身份和台架私有配置不提交。

本地检查：

```sh
git lfs pull
python3 tools/plugin-release.py check-catalog
python3 -B tools/test-plugin-release.py
python3 -B tools/test-catalog-release.py
python3 -B -m unittest discover -s plugins/steering-key-enhance/tests -v
python3 -B tools/test-release-protection.py
python3 -B tools/check-daynight.py --inputs source --jdk /path/to/jdk21
python3 -B plugins/nsport-studio/check.py --jdk /path/to/jdk21 --panel
python3 -B -m unittest discover -s plugins/nsport-studio/tests -v
```

完整 N-SPORT Go 测试需 Linux。回退时发布新的目录快照，已安装插件按各自说明停止、卸载或安装相应版本。
