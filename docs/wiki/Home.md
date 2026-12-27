# GPT-13 · iOS 15 上的 Codex

**目标设备为 iPod touch（第 7 代，Touch7），目标系统为 iOS 15.8.8。** [Aecce/GPT-13 的实验分支](https://github.com/Aecce/GPT-13/tree/validation/ios15)用 Gecko 打开 [Codex 官方网页](https://chatgpt.com/codex/)，由网页处理账户和任务。应用提供返回、回到 Codex、下载管理以及小屏上的原生文件阅读。项目与 OpenAI 无隶属、认可或赞助关系。

> **完整 Gecko 引擎已链接，尚无经过验证的应用安装包。** [Intel 构建记录](https://github.com/Aecce/GPT-13/actions/runs/52069117530/job/160999657676)确认 XUL 和九个动态库通过 iOS 设备检查。该作业未链接应用，也未保留引擎二进制。TIPA 校验、Touch7 启动及官方 Codex 远程操作仍待验证。请勿用上游发行包替代本分支验收。

## 从这里开始

| 想做什么 | 入口 |
| --- | --- |
| 了解网页登录、Gecko 会话、文件归属与预览限制 | [架构与数据边界](Architecture.md) |
| 在干净副本运行测试，核对编译器、SDK 和 CI 产物 | [构建与持续集成](Build-and-CI.md) |
| 判断能否安装，执行最少的真机检查并报告结果 | [测试与发布](Testing-and-Release.md) |
| 认领独立任务，查依赖、审核顺序和验收条件 | [开发任务清单](Roadmap.md) |

## 目前能证明什么

下表更新至 2026-12-27 的公开提交 [`a3aaa42`](https://github.com/Aecce/GPT-13/commit/a3aaa424c097696b7186e23a586bb7e2f6a006c8)。每项结论仅适用于对应提交及实际执行的步骤。

| 证据 | 可以得出的结论 | 仍需验证 |
| --- | --- | --- |
| [Linux 主机测试](https://github.com/Aecce/GPT-13/actions/runs/52048982441) · [macOS 检查](https://github.com/Aecce/GPT-13/actions/runs/52048982432) | 导航、恢复、预览和下载的 Swift 主机测试通过。Mac 另通过 iOS 15.0 / 13.0 预览类型检查、应用语法解析和 XcodeGen 工程检查 | 使用真实 GeckoView 的完整应用编译、链接和运行 |
| [Intel 探针](https://github.com/Aecce/GPT-13/actions/runs/52052833143) | 在 Intel Mac 上生成 iOS 设备用的 arm64 C、Rust 对象并链接测试动态库，最低目标 13.0 | Firefox `configure`、完整 Gecko `dist`、应用链接 |
| [Intel 配置](https://github.com/Aecce/GPT-13/actions/runs/52055850465/job/160957365536) · [`3b6a5f2`](https://github.com/Aecce/GPT-13/commit/3b6a5f23c3e71ff2a5c926fc41cbf655e6f1ea56) | 源码树、314 个补丁、主机、目标和 SDK 已核对，`mach configure` 成功 | 完整引擎、缓存、链接、签名和设备运行 |
| [首片对象编译](https://github.com/Aecce/GPT-13/actions/runs/52060008617) | 官方 SDK 实际编译 18 个 mozglue 与 25 个 UIKit 设备对象，缓存准确保存和读回 | 仅对旧源码树成立；非完整引擎或链接 |
| [新下载引擎编译](https://github.com/Aecce/GPT-13/actions/runs/52065465327) | 新树重新配置、25 个 UIKit 设备对象和实际 ObjC++ 下载组件编译成功 | Swift 文件交接仍待审查 |
| [完整 Gecko 设备链接](https://github.com/Aecce/GPT-13/actions/runs/52069117530/job/160999657676) · [`a3aaa42`](https://github.com/Aecce/GPT-13/commit/a3aaa424c097696b7186e23a586bb7e2f6a006c8) | XUL、九个动态库及依赖关系通过 arm64 iOS 13.0 检查 | 未保留可复用的 `dist`。默认主题、应用链接及桌面搜索路径的发布阻断项见[验收状态](Testing-and-Release.md) |
| [真实 Apple SDK 类型检查](https://github.com/Aecce/GPT-13/actions/runs/52067101542) · [Linux Swift](https://github.com/Aecce/GPT-13/actions/runs/52067101500) | iOS 13/15 类型检查与主机回归通过；Swift 6 语言模式仍有隔离警告 | 完整应用链接、设备行为 |
| [离线验收](https://github.com/Aecce/GPT-13/actions/runs/52067275205) | 发布校验 35/35，含实际交叉链接夹具 | 实际应用制包、签名及安装 |
| [ARM 检查作业](https://github.com/Aecce/GPT-13/actions/runs/52050071485/job/160938762117) | 作业取消，未取得 ARM 主机检查结果 | 可用空间、工具预检、分段编译和恢复 |

工程的最低部署目标是 iOS 13.0。**设备可用性要用实机证明。** 上游在 iPhone 13 Pro（iOS 15.3.1）上的测试不适用于本分支。能登录、打开普通对话或看到 Codex 首页，也不能据此判断远程任务是否可读、能否提交新一轮操作。

## 来源与许可

[JKleissJL/GPT-13 的贡献者](https://github.com/JKleissJL/GPT-13)在 [Reynard Browser](https://github.com/minh-ton/reynard-browser) 的 iOS 应用和 Gecko 集成之上开发了专用 ChatGPT 客户端。本分支从上游 [`fcf6960`](https://github.com/JKleissJL/GPT-13/commit/fcf6960626515674e28122c4d25fdd7d188a9c5f) 派生，增加 Codex 入口、原生阅读、下载与恢复改动及独立验证流程。Copyright 2026 the GPT-13 contributors.

- 引擎取自 [Mozilla Firefox Gecko](https://github.com/mozilla-firefox/firefox/tree/c178247e1dfea52241a6b18b18cf3a00f8da935c)。设备相关依赖见 [idevice](https://github.com/jkcoxson/idevice/tree/92323d1262598cfcb31aa54ef94c26bb26c5c7a0) 和 [子模块声明](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/.gitmodules)。预期安装环境及 JIT 工作流参考 [TrollStore](https://github.com/opa334/TrollStore)。
- 项目源码遵循 [GPL-3.0](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/LICENSE)，`patches/` 下的 Gecko 修改遵循 [MPL-2.0](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/LICENSE.firefox)。保留 [NOTICE](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/NOTICE.md) 与组件各自的声明和许可证。OpenAI、ChatGPT 等商标归各自权利人。
- 项目说明见[中文 README](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/README.zh-CN.md) 与 [English README](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/README.md)。分发前还需按[发布检查表](Testing-and-Release.md)核实交付文件和对应源码。

### 源文件中的其他署名

[Helper 入口](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/Helper/main.m)引用 [LiveContainer](https://github.com/LiveContainer/LiveContainer)，[共享工具](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/Reynard/Shared/Utils.m)引用 [Amethyst-iOS](https://github.com/AngelAuraMC/Amethyst-iOS) 与 TrollStore。[输入法补丁](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/patches/widget/uikit/GeckoEditableSupport.mm.patch)还参考了 [WebKit](https://github.com/WebKit/WebKit) 的交互实现。页面渲染使用 Gecko。

保留的 Reynard 源码还包括 Tim Oliver 的 [BlurUIKit](https://github.com/TimOliver/BlurUIKit)（[MIT 许可](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/Reynard/ThirdParty/BlurUIKit/LICENSE)），并引用 [StikDebug](https://github.com/StikDebug/StikDebug) 和 [DeveloperDiskImage](https://github.com/doronz88/DeveloperDiskImage)。这些是源码出处，最终分发物中包含哪些组件须另行核实。
