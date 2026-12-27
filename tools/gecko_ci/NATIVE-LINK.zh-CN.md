# 同一 Intel 作业内的无签名原生链接验收

`gecko-intel-full.yml` 让同一台公开标准 Intel Mac 依次验证 Gecko、GeckoView 框架、Reynard Helper 扩展和 ReynardGPT 主程序。`intel_full.py` 负责一次全新引擎构建。已有的 `native_link.py` 只读本次引擎产物，执行一次临时 Release 编译与链接。无缓存、跨作业导入、产物上传、签名或安装包。

## 执行依据和授权

[公开引擎作业 160999657676](https://github.com/Aecce/GPT-13/actions/runs/52069117530/job/160999657676) 使用提交 `a3aaa424c097696b7186e23a586bb7e2f6a006c8`。其 16,106 字节的证明 SHA-256 为 `af70feb2412b2929df6b5d2330667cfdf2a924507f6c2a02b456a0af8e8d25ab`。该作业验收了 XUL、九个动态库、25 个 UIKit 对象以及 Rust 的 869 个 arm64 成员。`applicationValidated=false`，`enginePayloadRetained=false`。核对该历史日志需使用对应提交的读取脚本和配方。该证明无法代替下一次的库文件。

- 只允许 `Aecce/GPT-13` 公开仓库 `validation/ios15` 上首次、非强制的单提交推送，唯一变更须为新增 `.github/gecko-intel-native-link-request.json`。本次代码补丁不附带请求，执行前需单独审核和授权。已有的 `.github/gecko-intel-full-request.json` 是固定的历史输入，不能改写或用作新入口。
- 仍由原 `ubuntu-24.04` 前置作业验证引擎来源、补丁和前序作业的成功记录。`intel_full.body()` 用 `intel-full-unsigned-native` 绑定新的范围，校验工作流、引擎验证脚本、原生脚本、XcodeGen 配置及原生目标输入。摘要须在最终获准的干净源码上生成。源文件或配置变化会使旧请求失效。
- 仅原 `engine` 作业使用 `macos-15-intel`。Intel macOS 构建号 24H241、Python 3.12.10、Xcode 16.4 (16F6)、iPhoneOS 18.5 (22F76) 和 SDK 路径均沿用既有检查。先在工作区外的临时目录核对官方 XcodeGen 2.49.1 压缩包及版本。SHA-256 为 `85a9fc411a8d0c1679093b9cd56f6cc4d6b360758eb8a0819cc730e10730f63b`。
- `intel_full.emit` 在校验引擎后返回本次证明摘要，父进程在同一步骤直接传给原生 CLI。消费者核对 `.gecko-intel-configure/full-proof.json`、运行编号、HEAD 和相同配置，再读取 `.gecko-intel-configure/engine/firefox/obj-aarch64-apple-ios/dist`。失败立即停止，不从旧日志、其他作业或未验证的缓存中恢复。

## 只读输入

原始引擎证明绑定 Firefox `c178247e1dfea52241a6b18b18cf3a00f8da935c`、补丁树 `0c3b3e4793e27b32763c438496a87b51d02884ce` 及平台配置。脚本重新核对证明、实际动态库的内容与加载关系、`dependentlibs.list` 和三个导出头文件。

- `dist/bin/XUL` 和清单中全部 `*.dylib` 必须齐全。三个目标链接 XUL 及 mozglue、nss3、freebl3、softokn3、lgpllibs、mozavcodec、mozavutil、gkcodecs、mozinference。Helper 还须保留 `-Wl,-u,_NSExtensionMain`。
- `dist/include/GeckoView` 下需要 `GeckoViewRuntimeSupport.h`、`GeckoViewSwiftSupport.h`、`IOSBootstrap.h`。`GeckoRuntimeBridge.mm` 还直接导入 `dist/include/mozilla-config.h`。此生成文件未被当前生产证明绑定，故限同一可信工作区使用。检查版本宏，若对象根目录有同名头则按字节摘要比对，并在结果中记录摘要。
- XUL 需导出 `_XRE_GetBootstrap`、`_MainProcessInit`、`_ChildProcessInit`、`_GeckoViewOpenWindow` 和主程序直接调用的 `_ReportJITStatusForChild`。最后一项超出了现有引擎证明的四个符号。

## 离线验收和预算

在仓库根目录使用已有 Python 和 PyYAML。以下检查不联网，不发起 GitHub Actions，不编译 Gecko。工作流入口测试采用本地临时 Git 事件和只读 API 样本。Apple 工具、成功链接和 Mach-O 数据是测试样本。

```sh
python3 -B -Werror tools/gecko_ci/native_link.py check
python3 -B -Werror tools/gecko_ci/test_intel_full.py -v
python3 -B -Werror tools/gecko_ci/test_native_link.py -v
git diff --check
```

历史实测从准备阶段到引擎证明为 238 分 13 秒，其中 `mach build --jobs 2` 为 13,534.3 秒，最低可用空间 86.24 GiB。下表列出本次限制。原生阶段的实际耗时与磁盘峰值仍待测量。

| 位置 | 时间上限 | 磁盘要求 |
| --- | --- | --- |
| 公开 Linux 授权 | 5 分钟 | 不构建 |
| Mac 作业和执行步骤 | 作业 310 分钟，步骤 305 分钟，驱动 300 分钟 | 不清除 SDK 或用户文件 |
| 引擎 | 从引擎准备开始至编译结束最多 270 分钟，至链接检查最多 280 分钟 | 开始 86 GiB，编译前 75 GiB，编译期间每 5 秒检查 14 GiB 余量 |
| 原生 | 启动需至少余 17 分钟，执行最多 15 分钟 | 开始 20 GiB，编译前 19 GiB，编译期间每 5 秒检查 14 GiB 余量 |

## 证据与判定

1. 临时副本仅去掉 `Copy Gecko Runtime` 阶段。原 `AddGecko.sh` 会直接调用 `codesign`，仅设 `CODE_SIGNING_ALLOWED=NO` 不够。用 XcodeGen 重新生成工程，逐目标核对编译文件并拒绝额外脚本、构建规则及包依赖。
2. 用 `xcodebuild -showBuildSettings -json` 对照三项目标的 Release、Swift 5 语言模式、arm64、iphoneos、最低 13.0、搜索路径、链接参数与签名开关。沿用原最低版本以覆盖 iOS 15。仅执行一次 `-scheme ReynardGPT -configuration Release -sdk iphoneos -destination generic/platform=iOS -jobs 2 build`，传入绝对 `GECKO_DIST`、诊断版本号 `CURRENT_BUILD=1`，禁用签名和包更新。
3. 在临时 `Release-iphoneos/ReynardGPT.app` 内核对主程序、`Frameworks/GeckoView.framework/GeckoView` 与 `PlugIns/Reynard Helper.appex/Reynard Helper`。以 Mach-O、lipo、vtool、otool、nm 检查 arm64 真机、最低 13.0、SDK 18.5、无签名、实际加载路径和关键导入。主程序强链接 GeckoView 及 XUL，GeckoView 强链接 XUL，Helper 强链接 GeckoView 并导入 `_XPCConnectionFromNSXPC`。不要求链接器保留未使用的所有 `-l` 项。
4. **链接通过** 仅认进程成功退出且出现唯一、完整、与本次运行及三个产物相符的 `GPT13_NATIVE_LINK_ONLY` JSON，记录生产摘要、版本、输入、产物摘要、导入符号和加载关系。**停止** 若输入不全、平台或摘要不符、资源不足、超时、工具失败或缺少结果。保留命令、首条编译或链接错误、退出码、剩余时间和磁盘信息。不要自动重试引擎。
5. **发布仍然停止**。原始引擎的 `appReleaseBlockers` 原样保留，包括历史作业已确认的 XUL 桌面搜索路径 `@executable_path/../Frameworks/ChannelPrefs.framework`，不会用它解析库。结果始终标为 `runtimeValidated=false`、`releaseEligible=false`。本检查未嵌入 Gecko 运行数据，未验证装机、启动、登录、远控、审批或设备行为。
