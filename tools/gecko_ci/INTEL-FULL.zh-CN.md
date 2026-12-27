# Intel 完整 Gecko 与无签名原生链接验证

本次请求覆盖完整 Firefox 引擎和同一运行器上的[无签名原生链接验收](NATIVE-LINK.zh-CN.md)。引擎证明和三个原生目标的证据应分别核验。没有签名、安装包、产物上传或发布，运行结束不保留二进制。历史引擎作业 52069117530 未编译 App。

## 启用前

1. 负责人先核对 [守护补丁作业 160987939440](https://github.com/Aecce/GPT-13/actions/runs/52065465327/job/160987939440) 的原始日志和提交 `371ba9eb28512f0a4969fb8bd17428cb81ca0828`。检查配置 `04d99c9ed00f1b4e5c106b14b34d33c4407cfde7aabb385ee1653348996b0e0e`、25 个 UIKit 设备对象、守护源码 `e177ce6ad19cc0a8ee60389ad970fae31e10982fc95c388e8d62941cf418a5c2`。这个作业只证明局部编译。
2. 在公开的 `Aecce/GPT-13`、`validation/ios15` 分支先单独审查和提交本工作流与配套源码。保留已有的 `.github/gecko-intel-download-guard-request.json`，其 Git blob 必须为 `9f21d3cab98ede91b5d5c3c765a3304e5ee5f7ae`。不要在旧基线上为此重新提交历史请求。
3. 在仓库根目录执行 `python3 -B tools/gecko_ci/test_intel_full.py -v`。另执行 `python3 -B tools/gecko_ci/test_native_link.py -v`。离线测试需 Python 3.12、PyYAML、Git、Bash。以下只计算并输出待审请求，未写入仓库。

```sh
python3 -B -c 'import sys; sys.path.insert(0,"tools/gecko_ci"); import intel_full; sys.stdout.buffer.write(intel_full.body())'
```

4. 保留历史文件 `.github/gecko-intel-full-request.json` 的原始内容和 `100644` 模式。它对应公开运行 `52069117530` 的引擎作业 `160999657676`，Git blob 为 `6fa0ac82e00317011da2d7842fc8e7dea5515115`。比对审定稿与上一步的完整输出，包括末尾换行。负责人确认后，单次普通 push 只含一个非合并提交，只新增 `.github/gecko-intel-native-link-request.json`，模式 `100644`。工作流、驱动、校验器、配置、补丁、历史前置输入、分支或请求字节不符会拒绝。禁止强推、重跑或复用请求。不要把代码和请求合在一个 push。其他已有的离线检查可能因代码变动而运行。

## 一次性执行约束

- Ubuntu 24.04 标准托管作业最多 5 分钟。仓库令牌只用于只读查询指定的运行与作业，验证成功状态、首次尝试、分支、提交、Intel 标签、原生编译步骤。检查或 API 失败即停。Mac 作业依赖这个检查和绑定当次请求、提交、运行的摘要。
- Mac 仅使用公开仓库标准 `macos-15-intel`，原生 x86_64，至少 2 线程、8 GiB 内存。锁定 macOS 15 构建 24H241、Xcode 16.4 16F6、iPhoneOS 18.5、macOS SDK 15.5、CPython 3.12.10，按守护阶段的工具来源与散列验证 Mozilla Clang 21.1.8、Node 22.16.0、Rust 1.94.1 和 cbindgen 0.29.4。镜像或 SDK 更新需要单独复核。绝不自动切换到付费机型。
- 获取工具前需 86 GiB 可用。复用既有守护流程的主机验证与小型设备编译，临时目录必须不存在。取 Firefox `c178247e1dfea52241a6b18b18cf3a00f8da935c` 浅检出，验证 314 个原始补丁和单独的下游修复，最终树 `0c3b3e4793e27b32763c438496a87b51d02884ce`，补丁清单 `cd10c65b642f402132d94fcb66d083ddf8b789a5a387e82846a82bf6c9850670`。不使用旧缓存，不修改上游脚本或外部磁盘保护。
- 在同一个新工作目录只显式执行一次 `mach --no-interactive configure`。校验配置、XUL 输入和空产物后，需 75 GiB 可用且剩余至少 60 分钟。完整命令为 `"$python" -B mach --no-interactive build --jobs 2`，不指定局部目标。设置 Cargo 离线和单作业、Rayon 两线程、关闭 Rust LTO，沿用守护构建日期 `20261227052404`。
- Mac 作业上限 310 分钟，步骤上限 305 分钟，驱动上限 300 分钟。准备好已核对的 XcodeGen 后，从引擎准备开始计时，270 分钟内结束编译，280 分钟内完成链接核验。原生阶段需至少余 17 分钟，执行上限 15 分钟。编译时每 5 秒检查一次，约每 90 秒输出余时和空间。低于 14 GiB、超时或取消即停止进程组。保留真实命令诊断和非零退出状态，失败不生成成功证明，不删 SDK，不上传部分产物。不保证单次冷构建能跑完。

## 验收与停点

- 重新核对源码、配置、25 个 UIKit 对象和守护 ObjC++ 依赖与符号。要求 XUL 链接清单保持一致，含守护对象和构建 ID。检查 `libgkrust.a` 的原生 arm64 成员和三个 GeckoView 导出头文件。
- 对 `dist/bin/XUL` 和全部同目录动态库解析 Mach-O，并用 `lipo` 和 `xcrun vtool` 交叉核对。要求单架构 arm64、设备 iOS 13.0、SDK 18.5、已链接 MH_DYLIB、有效代码、安装名和依赖。检查项目所需 9 个库、XUL 构建日期、4 个导出入口、非系统导入闭包和实际 `dependentlibs.list`。找不到库、工具异常、清单不一致或缺少任何必需证据均失败。
- 当前 Darwin 链接选项可能为 XUL 带来桌面专用的 `@executable_path/../Frameworks/ChannelPrefs.framework`。严禁用它解析依赖。出现时在清单 `appReleaseBlockers` 和作业警告中明确阻断 App 放行，后续独立检查真实包的搜索路径。不要放宽发布验证器。其他未知搜索路径直接失败。
- 下载实际成功的 **engine 作业原始文本日志**，从同一版代码的仓库根目录恢复清单。传入本次完整构建的公开请求提交 SHA 和运行 ID，不能传守护作业号。SHA-256 仅防传输损坏，原始作业来源、结论和步骤仍需独立核查。

```sh
python3 -B tools/gecko_ci/read_intel_proof.py engine.log --head "$ENGINE_HEAD" --run "$ENGINE_RUN_ID" > full-proof.json
shasum -a 256 full-proof.json
```

清单最大 192 KiB，保留在日志和步骤摘要。若作业跳过、日志截断、清单无法复核、源码有变化，均不能认定链接通过。若首轮超时或内存不足，先核对首个错误、用时、空间和最后完成的目标，再另行审查资源或阶段方案。此前的引擎请求无法授权本次原生消费。本次执行请求须明确覆盖原生输入和同机链接步骤，并通过全部旧检查。引擎成功后，仍须检查同一作业的 `GPT13_NATIVE_LINK_ONLY` 记录和三个目标的实际导入。发布阻断项继续生效。
