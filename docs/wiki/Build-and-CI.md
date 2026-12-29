# 构建与持续集成

[首页](Home.md) · [架构](Architecture.md) · [测试与发布](Testing-and-Release.md) · [开发任务](Roadmap.md)

## 复现已有检查

在新的工作目录克隆仓库，之后的命令都从仓库根目录运行。下列检查无需初始化大型 Firefox 子模块。要对照日志，先检出相应提交。要测试新的候选版本，改用该版本的完整提交号并另存结果。

```bash
git clone --branch validation/ios15 --single-branch https://github.com/Aecce/GPT-13.git
cd GPT-13
git checkout --detach 48379d1e0a0cb4bc3c6b72b1f70754b65e3baf92
git rev-parse HEAD
git status --porcelain
```

[Linux 脚本](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/tools/linux-ci/validate-swift.sh)需要可执行的 `swiftc`，使用 Swift 5 语言模式编译并运行三组主机测试。

```bash
bash tools/linux-ci/validate-swift.sh
```

[macOS 脚本](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/tools/tests/validate-macos.sh)使用同一提交和测试。另需 Xcode 16.4（16F6）、iPhoneOS SDK 18.5、Python 3.9+、至少 512 MiB 临时空间及下载 [XcodeGen 2.49.1](https://github.com/yonaskolb/XcodeGen/releases/tag/2.49.1) 的网络。脚本先校验归档 SHA-256，再在临时目录生成工程。`DEVELOPER_DIR` 按实际安装位置设置。

```bash
export DEVELOPER_DIR=/Applications/Xcode_16.4.app/Contents/Developer
bash tools/tests/validate-macos.sh .
```

只做[预览及查看器的 iOS 类型检查](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/tools/tests/typecheck-text-preview.sh)时，可在同一 Mac 环境运行 `bash tools/tests/typecheck-text-preview.sh`。单独执行这条命令会跳过主机测试、应用语法和工程检查。

候选提交另需运行 `python3 -B tests/check-gecko-delegates.py` 和 `python3 -B tests/typecheck-native-app.py --fetch`。后者取回两份固定头文件，在临时目录核对补丁后，用 iPhoneOS SDK 检查 GeckoView、应用、Helper 和 UI 测试。Linux 可用 `--inputs-only` 核对输入，不能据此判定类型检查或链接通过。

### 在 Linux 上检查 CI 脚本

以下命令切换到包含 Intel 配置请求的提交。使用完整 Git 工作副本，保持 `git status --porcelain` 无输出。离线测试另需 Python 3、PyYAML、Git、Bash、tar 和 zstd。

```bash
git checkout --detach 3b6a5f23c3e71ff2a5c926fc41cbf655e6f1ea56
git rev-parse HEAD
git status --porcelain
python3 -B tools/gecko_ci/driver.py audit
python3 -B tools/tests/test-mac-gate.py
python3 -B tools/gecko_ci/test_driver.py
python3 -B tools/gecko_ci/test_intel_probe.py
python3 -B tools/gecko_ci/test_intel_configure.py
```

`audit` 校验锁定输入、314 个补丁的内容摘要和补丁头。测试分别有 3、9、8、11 项，使用临时仓库、样本和模拟工具。`test_patches` 故意重复应用已新增的文件，单次 `already exists in index` 是预期的拒绝。仍须检查四组最终均为 `OK` 且退出码为零。这里没有对真实 Firefox 源码应用全部补丁。

在含 [首片对象提案的提交](https://github.com/Aecce/GPT-13/commit/ea5d4812968cfb02bbba790fab8d7109c0363ff7) 上，另用 Python 3.12 运行 `python3 -B tools/gecko_ci/test_intel_build.py`，命令和对象检查使用离线替身。即使真实首片作业通过，也只证明经校验的特定设备对象和对应检查点，不代表完整引擎。

## 哪些作业确实运行过

| 公开作业与提交 | 已核对的环境 | 证据范围 |
| --- | --- | --- |
| [Linux 52048982441](https://github.com/Aecce/GPT-13/actions/runs/52048982441/job/160935247001) · [`48379d1`](https://github.com/Aecce/GPT-13/commit/48379d1e0a0cb4bc3c6b72b1f70754b65e3baf92) | `ubuntu-24.04`，Ubuntu 24.04.5，Swift 6.4.3 | 导航与恢复、预览、下载三组主机测试通过 |
| [Mac 52048982432](https://github.com/Aecce/GPT-13/actions/runs/52048982432/job/160935246917) · [`48379d1`](https://github.com/Aecce/GPT-13/commit/48379d1e0a0cb4bc3c6b72b1f70754b65e3baf92) | `macos-15-intel`，macOS 15.8.3，Xcode 16.4（16F6），Apple Swift 6.1.2，iPhoneOS SDK 18.5，macOS SDK 15.5，XcodeGen 2.49.1 | 三组主机测试、`arm64-apple-ios15.0` 和 `arm64-apple-ios13.0` 预览类型检查、应用 Swift 语法解析、三个 Release 目标的工程检查通过。没有链接应用 |
| [Intel 52052833143](https://github.com/Aecce/GPT-13/actions/runs/52052833143/job/160947684364) · [`f0d12d9`](https://github.com/Aecce/GPT-13/commit/f0d12d906958984e0ca078d45fba69cae9334f2c) | 原生 `x86_64-apple-darwin`，同版 Xcode 和 SDK，Mozilla Clang 21.1.8、Node 22.16.0、Rust / Cargo 1.94.1，目标 `aarch64-apple-ios` | C 和 Rust 对象经设备 SDK 链接为 `libProbe.dylib`，三者均核实 arm64、iOS 设备平台和 `minos 13.0`。C++ 只做 XPC 头语法检查。未检出或配置 Firefox |
| [Intel 配置 52055850465](https://github.com/Aecce/GPT-13/actions/runs/52055850465/job/160957365536) · [`3b6a5f2`](https://github.com/Aecce/GPT-13/commit/3b6a5f23c3e71ff2a5c926fc41cbf655e6f1ea56) | Intel、Xcode 16.4、iPhoneOS 18.5、Python 3.12.10、目标 `aarch64-apple-ios` | 314 个补丁应用后的树为 `35aebec439d1d8f810fec5b5cfed9f50255dd7ff`。配置指纹为 `gpt13-intel-config-v1-db37c14e2b9fa24d244ff81d10a37742d652239bdb059d316fd5c1c38d2e046e`。未执行 Gecko 编译或缓存 |
| [Intel 完整引擎 52069117530](https://github.com/Aecce/GPT-13/actions/runs/52069117530/job/160999657676) · [`a3aaa42`](https://github.com/Aecce/GPT-13/commit/a3aaa424c097696b7186e23a586bb7e2f6a006c8) | `macos-15-intel`，Xcode 16.4，iPhoneOS 18.5，arm64 设备目标 13.0 | 全新编译并核验 XUL、九个动态库、三个 GeckoView 导出头文件及 25 个 UIKit 对象。未链接应用 |
| [ARM 52050071485](https://github.com/Aecce/GPT-13/actions/runs/52050071485) · [`618f330`](https://github.com/Aecce/GPT-13/commit/618f33011219ecdc25f4e9a7e5ee936dc1b6ad1f) | 申请 `macos-15`，实际环境未知 | 工作流结果 `failure`，[`validate` 作业](https://github.com/Aecce/GPT-13/actions/runs/52050071485/job/160938762117)为 `cancelled`，无步骤记录。没有空间或编译结论 |

[两次成功提交之间的差异](https://github.com/Aecce/GPT-13/compare/48379d1e0a0cb4bc3c6b72b1f70754b65e3baf92...f0d12d906958984e0ca078d45fba69cae9334f2c)涉及探针、CI 请求、归属及文档等。历史通过记录不能代替后续候选提交的回归测试。`13.0` 是部署目标，`18.5` 是构建用的 SDK，Touch7 验收系统为 `15.8.8`。

## 触发方式和费用边界

公开仓库使用标准 GitHub 托管 runner，计算时间免费，存储和缓存另有上限。不要开启付费机器或提高付费额度。额度、主机类型或可用磁盘无法确认时，停止相应阶段。参阅 [GitHub 标准 runner 规格](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)及 [Actions 限制](https://docs.github.com/en/actions/reference/limits)。

| 工作流 | 在 `validation/ios15` 的触发条件 | 作业上限 |
| --- | --- | --- |
| [Linux](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/.github/workflows/linux-swift-host.yml) | 指定 Core 源文件、测试、验证脚本或对应工作流的推送。还监听 `validation/swift-linux` | 8 分钟 |
| [Mac](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/.github/workflows/macos-validation.yml) | 应用、工程、测试或对应工作流等指定路径的推送，限首次运行 | 10 分钟 |
| [Intel 探针](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/.github/workflows/gecko-intel-probe.yml) | 仅 `.github/gecko-intel-request.json` 变更，并由[探针](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/tools/gecko_ci/intel_probe.py)校验父提交和请求字节 | 16 分钟 |
| [Intel 配置](https://github.com/Aecce/GPT-13/blob/3b6a5f23c3e71ff2a5c926fc41cbf655e6f1ea56/.github/workflows/gecko-intel-configure.yml) | 首次单独新增 `.github/gecko-intel-configure-request.json`，已执行。只改应用或文档不会触发 | 55 分钟 |
| [Intel 首片对象](https://github.com/Aecce/GPT-13/blob/ea5d4812968cfb02bbba790fab8d7109c0363ff7/.github/workflows/gecko-intel-build.yml) | 仅 `.github/gecko-intel-build-request.json`。目标限 `mozglue/misc` 与 `widget/uikit` 的设备对象。按 [52060008617](https://github.com/Aecce/GPT-13/actions/runs/52060008617/job/160970640332) 的实际日志判定 | 125 分钟 |
| [Intel 同机无签名链接](../../tools/gecko_ci/NATIVE-LINK.zh-CN.md) | 仅单独新增 `.github/gecko-intel-native-link-request.json` 的首次普通推送可通过入口检查。旧引擎请求固定保留 | Linux 授权 5 分钟，Mac 作业 310 分钟 |
| [ARM 引擎](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/.github/workflows/gecko-manual.yml) | 监听 `.github/gecko-ci-request.json` 变更，由[驱动](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/tools/gecko_ci/driver.py)复核首次推送事件和当前提交 | 350 分钟 |

单改 Wiki 不会触发上表作业。Intel 和 ARM 各构建请求均须单独审核，不能通过重跑旧作业推进。`attempt=2` 仅属于历史 Intel 探针。新的同机链接请求限定 `attempt=1`。Intel 与 ARM 的工具归档分别锁定，诊断指纹不能混用。

## 从源码锁到链接

下表描述 [`f0d12d9` 的 ARM 驱动](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/tools/gecko_ci/driver.py)如何工作。各阶段仍待在真实 ARM runner 验证。驱动锁定 [`FIREFOX_153_0_4_RELEASE`](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/engine/release.txt) 对应的 [`c178247e1dfea52241a6b18b18cf3a00f8da935c`](https://github.com/mozilla-firefox/firefox/commit/c178247e1dfea52241a6b18b18cf3a00f8da935c) 和 [314 个补丁](https://github.com/Aecce/GPT-13/tree/f0d12d906958984e0ca078d45fba69cae9334f2c/patches)。它仅在临时副本中修正两条 `GeckoEditableSupport` 补丁路径，编译时才检查并应用完整补丁集。

请求字段为 `stage`、`expected`、`archive`。前两阶段的后两字段均为空字符串。其余阶段的 `expected` 必须等于同环境预检产生的指纹，`archive` 按表填写。每个阶段单独审核，建议请求文件独立成一次非合并提交并单独推送。驱动对 `preflight` 以外的阶段强制这一限制。没有自动递进。

| `stage` | `archive` 输入 | 可接受的结果 |
| --- | --- | --- |
| `inspect` | 空 | 检查 ARM 主机、SDK、源码锁、空间及远端标签，不取引擎和工具，无指纹 |
| `preflight` | 空 | 校验锁定工具、XcodeGen 工程和 C++ / Rust 探针，输出环境指纹。未检出 Firefox |
| `compile` | 空 | 浅取固定 Firefox、应用补丁、执行 `mach build`。完成后检查 `dist`，超时且安全停止时才可保存 `cp1` |
| `resume2` | `cp1` 的 SHA-256 | 校验并恢复后继续编译，得到 `dist` 或第二个检查点 `cp2` |
| `resume3` | `cp2` 的 SHA-256 | 最后一段，只接受完整 `dist`。未完成则停止 |
| `link` | `dist` 的 SHA-256 | 检查 XUL、动态库、头文件和主题，链接并核对未签名的应用、GeckoView 和 Helper |
| `bundle` | `dist` 的 SHA-256 | 重新链接，临时打包诊断 tar。运行时资源与应用分开放置，作业结束后丢弃 |

**`cp1` 和 `cp2` 只表示编译进度。** 成功执行 `mach build` 并通过 `dist_check` 才能记录引擎产物。完整 `configure` 要以真实配置日志及生成的 host、target、SDK 为证。此版 ARM 驱动中没有独立的 `configure` 请求阶段。链接时临时工程移除了 `AddGecko.sh` 复制和签名步骤。无签名链接或诊断 tar 均不能安装。

- ARM 流程要求原生 Python 3.12、Xcode 16.4（16F6）、iPhoneOS 18.5 和 macOS 15.5 SDK，预检另校验锁定的 ARM Clang 21、Node 22、Rust 1.94.1 和 XcodeGen 2.49.1。工具归档过期或摘要不符时停止。
- 引擎阶段要求起始 40 GiB、工具就绪后 34 GiB，编译中保留 11 GiB。`link` / `bundle` 的前两处门槛为 14 / 8 GiB。Intel 探针见到的 104.5 / 102.2 GiB 只属于该次机器。不要删除 SDK 或其他文件来满足门槛。
- 每段从请求记录时间起最多约 280 分钟用于准备和编译。编译报错、磁盘不足或未能干净停止时不保存续编点。单个压缩包最多 8 GiB，已有缓存与新包之和必须 ≤ 9,000,000,000 字节。只接收受信分支上已保存且精确查到的键，核对指纹、种类和 SHA-256 后恢复。缺失或不符即停止。

## 本地发行脚本的前提

[README 中的本地构建步骤](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/README.zh-CN.md)另需完整子模块、适配的 Apple Silicon 工具链、XcodeGen 和 `ldid`。`build-gecko.sh` 要求可写的 `/Volumes/Outside`，应用归档及制包脚本要求仓库位于可写外置卷。本候选的 `tools/development/apply-patches.sh` 复用离线补丁准备步骤。若仍是逐个 `--3way` 的旧脚本，请停止并核对提交。制包后单独保留可信构建记录，将其中的 SHA-256 填入 `TRUSTED_TIPA_SHA256`。**本分支尚未完成端到端验证。** 以下命令只供符合上述条件的专用副本使用。每步都要确认成功，出现冲突时停止，不沿用旧产物。

```bash
tools/development/update-gecko.sh
tools/development/apply-patches.sh
tools/development/build-gecko.sh
tools/release/build-reynardgpt.sh
tools/release/create-reynardgpt-tipa.sh
tools/release/verify-reynardgpt-tipa.sh dist/ReynardGPT-TrollStore.tipa --sha256 "${TRUSTED_TIPA_SHA256:?}"
```

[制包脚本](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/tools/release/create-reynardgpt-tipa.sh)会重建暂存目录并覆盖同名目标 `dist/ReynardGPT-TrollStore.tipa`。已有测试包请先按摘要单独留存。校验通过后仍须执行[发布与真机检查](Testing-and-Release.md)。

## 新版下载引擎验证

[独立下载保护门禁](../../tools/gecko_ci/INTEL-DOWNLOAD-GUARD.zh-CN.md)将下游修补和原始 314 个补丁分开锁定。[首次新树作业](https://github.com/Aecce/GPT-13/actions/runs/52065465327)完成新树配置与 25 个 arm64 iOS 设备对象验证。Swift 文件交接仍待独立审查。

## 完整引擎和下一步验证

[引擎作业 160999657676](https://github.com/Aecce/GPT-13/actions/runs/52069117530/job/160999657676)从准备到生成证明耗时约 238 分 13 秒。其中 `mach --no-interactive build --jobs 2` 用时 13,534.3 秒，最低可用空间 86.24 GiB。Rust 静态库有 869 个 arm64 对象成员。原始证明共 16,106 字节，SHA-256 为 `af70feb2412b2929df6b5d2330667cfdf2a924507f6c2a02b456a0af8e8d25ab`。复核该历史日志时使用 [`a3aaa42`](https://github.com/Aecce/GPT-13/commit/a3aaa424c097696b7186e23a586bb7e2f6a006c8) 对应的读取脚本。

证明记录 `applicationValidated=false` 和 `enginePayloadRetained=false`。旧作业没有可供另一台机器链接的引擎文件。XUL 含桌面搜索路径 `@executable_path/../Frameworks/ChannelPrefs.framework`，该路径已排除在依赖解析之外，并继续阻断发布。

后续[同机验证方案](../../tools/gecko_ci/INTEL-FULL.zh-CN.md)需独立授权。先在 270 分钟内完成引擎准备与编译，至第 280 分钟前完成引擎链接核验。原生阶段至少需余 17 分钟，执行上限 15 分钟。只有同一运行器产生的新证明及实际文件可用于检查 ReynardGPT、GeckoView 和 Helper。

## 2026-12-27 后续：原生预览分页与实际回归

公开验证提交 [`fb2245f`](https://github.com/Aecce/GPT-13/commit/fb2245f5e4db18945ba2833bbd6b8bd9e014a35f) 增加了有界源码分页、Unicode 字符完整性、紧凑横屏提示和空白末页说明。每页 512 行是按 24 字符单位估算的预算，并非 UIKit 实际行数或内存的硬上限。仍保留 64 KiB 下载文本和 32 KiB 格式化上限。

- [Linux Swift 主机 CI](https://github.com/Aecce/GPT-13/actions/runs/52105845451/job/161117278738)：Swift 6.4.3 实际编译运行通过；Markdown、HTML、分页、Unicode 及预览生命周期断言通过。三组约 32 KiB Markdown 压力样例分别分为 4、17、3 页，主机读入及处理约 3.2、3.2、3.0 毫秒。
- [Mac SDK 检查](https://github.com/Aecce/GPT-13/actions/runs/52105845465/job/161117279092)：Xcode 16.4、iPhoneOS 18.5 SDK，arm64 iOS 13.0 和 15.0 类型检查、主机测试与生成工程检查通过；Swift 5 语言模式仍有 Swift 6 迁移警告。**未完整链接 App。**
- [离线验收](https://github.com/Aecce/GPT-13/actions/runs/52105845527/job/161117278804)：包括真实 LLVM 的 35 项门禁用例全部通过；不代表可安装包。
- 独立 Linux Pango 模型中，65,537 排版行的全换行文本拆成单页最高 512 行；字号改变可产生更多实际行。紧凑横屏标签高度从 106 px 降至 53 px，末页原始 LF 保留且显示空白提示。以上是合成排版与主机测试，不是 Touch7 内存、帧率或 VoiceOver 实测。

此前 [同机完整 App 链接 CI](https://github.com/Aecce/GPT-13/actions/runs/52100776581/job/161100993086) 前置检查成功，但 GitHub 托管 Mac 等待 15 分 01 秒后未获分配，未运行编译或生成日志。旧一次性请求未重跑。完整 Gecko 设备引擎链接已由先前作业证实，但完整 App 链接、运行时资源、真机安装、实际远控以及发布阻断项仍未通过。下一阶段应优先获得正常受支持的 Mac 构建资源；不将上述结果称为可发布应用。

## 预览自测的主机验证

2026-12-28，以下三个公开作业均检出了 [`c99db1f`](https://github.com/Aecce/GPT-13/commit/c99db1f6742ad815e096ffdd1dd34cbed16de02b)，结果均为 `success`。该提交加入了[原生预览离线自测](Testing-and-Release.md#原生预览离线自测)。

| 作业 | 已验证范围 |
| --- | --- |
| [Linux Swift 主机测试](https://github.com/Aecce/GPT-13/actions/runs/52225754207/job/161501867666) | Swift 6.4.3 编译并运行主机测试。预览核心及报告格式检查通过，日志包含 `Offline preview core and report formatting passed (host only)`。 |
| [离线验收](https://github.com/Aecce/GPT-13/actions/runs/52225754117/job/161501867462) | 最后的 LLVM 校验测试组通过 35/35，用时 4.060 秒。这个数字只计该组测试，App 内的预览自测有 8 项。 |
| [Mac 主机与 Apple SDK 检查](https://github.com/Aecce/GPT-13/actions/runs/52225754233/job/161501867688) | Xcode 16.4（16F6）、Apple Swift 6.1.2、iPhoneOS SDK 18.5。主机自测和 XcodeGen 2.49.1 工程检查通过。Swift 5 语言模式下，预览、应用、Helper 及 UI 测试源码通过 arm64 iOS 15.0 和 13.0 类型检查。 |

这三次作业未链接完整 App，也未在 iPod touch 7 上运行。真机入口、计时、内存占用、滚动、复制和 VoiceOver 仍待实测。后续提交 [105cd23](https://github.com/Aecce/GPT-13/commit/105cd2302042b117836620f4dffc3a7f863450ed) 已由 [Linux 主机检查](https://github.com/Aecce/GPT-13/actions/runs/52227998615/job/161509025167)、[Mac SDK 检查](https://github.com/Aecce/GPT-13/actions/runs/52227998584/job/161509025246) 实际验证 H1 故意失败后四项仍继续通过，[离线验收](https://github.com/Aecce/GPT-13/actions/runs/52227998542/job/161509024938) 最末 LLVM 测试组为 35/35（4.902 秒）。这些日志均记录同一提交，不能据此判定完整链接或真机通过。
