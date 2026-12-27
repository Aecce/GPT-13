# ReynardGPT 链接与 TIPA 校验

这两项检查均为手动入口。要求 Python 3.9+、Git 和干净的项目源码。请在仓库根目录运行。不会触发远端作业、安装或发布，不修改 Gecko 驱动、许可证或权限模板。

| 输入 | 成功能说明什么 | 后续仍需验证 |
| --- | --- | --- |
| `cp1`、`cp2` | 构建中途保存了检查点 | Gecko 编译是否完成、是否有合格的 `dist` |
| `dist` | 上游构建阶段检查了若干独立文件 | App 链接、依赖和拷贝后的资源 |
| `unsigned-diagnostics.tar` | 本工具在分离输入上验证链接、资源与元数据 | 真实打包、签名和运行 |
| 本地 `.tipa` | 校验了指定字节、内部清单、Mach-O 签名、GeckoView 框架及三套权限 | 安装、系统信任、真机运行、对应源码交付和发布审查 |

## 本地回归

```sh
python3 -I -B tools/release/test_verify_reynardgpt.py
python3 -I -B tools/release/test_verify_reynardgpt.py --require-llvm
```

普通模式缺少 `clang` 或 `ld64.lld` 时会明确跳过真实交叉链接测试。第二条命令要求两者均在 PATH。可选的 Info-ZIP 测试需要 `zip`。测试只写项目内的临时目录，不下载工具。Linux 上验证过 Debian Clang 和 LLD 19.1.7。

- `RealClangLLD` 从微型 C 源码生成真实目标文件与动态库，也链接两个最小可执行文件。它覆盖 iOS 设备、arm64 macOS、iOS 模拟器、15.0.1 最低版本、相同加载信息但不同指令、指令相同但字符串不同以及移除间接依赖。依赖图中的 Mach-O 文件由工具链生成，包元数据和资源是测试数据，无 Apple SDK、Swift、Gecko 或真实签名。
- LLD 19 可能把 arm64e 输入链接为普通 arm64。测试检查 Clang 生成的真实 arm64e 目标文件，同时用模拟的 arm64e-only 动态库检查最终文件类型。
- 合成包只在内存中组装 ZIP。签名命令的单元测试使用模拟返回值。通过这些测试无法确认 `codesign` 接受 `ldid` 的输出。

## 独立检查链接诊断

现有 `tools/gecko_ci/driver.py` 在 `bundle` 阶段生成短期诊断 tar，项目工程在此路径去掉了 AddGecko 拷贝和签名阶段。只有在同一可信提交、同一作业仍保有诊断文件时才可执行这一步。本补丁没有接入工作流，也不会恢复缓存或重新编译。请分别从受信记录取得诊断 tar 的 SHA-256、**已完成 dist** 的归档 SHA-256，以及该次预检的环境指纹。三者都须为完整的小写 64 位十六进制字符串。

```sh
python3 -I -B tools/release/verify_reynardgpt.py link \
  .gecko-ci/unsigned-diagnostics.tar \
  --sha256 "$DIAGNOSTIC_SHA256" \
  --dist-sha256 "$DIST_SHA256" \
  --fingerprint "$ENGINE_FINGERPRINT"
```

工具核验 tar 本身的 SHA-256 以及 `diagnostic/commit.txt`、`engine.json`、三份声明文件、Firefox 固定版本、补丁内容、驱动和工作流摘要。dist 摘要来自交接记录，原始 dist 归档应由上游恢复步骤独立验证。随后按 `browser/Scripts/AddGecko.sh` 的目标位置在内存中解析分离的 App、运行时和主题文件。只解析预期会复制的输入。此步骤不会把归档变成 App 或 TIPA。

## 在受信的 Mac 上检查本地候选

保留现有外置卷限制及 Gecko 构建的 `/Volumes/Outside` 检查。需要原项目工具链、已构建的同源 Gecko、Xcode iPhoneOS SDK、`xcodegen`、`/usr/bin/codesign` 以及绝对 PATH 中受信的 `ldid`。在项目原有构建流程中手动运行以下脚本。

```sh
tools/release/build-reynardgpt.sh
tools/release/create-reynardgpt-tipa.sh
```

打包前核验归档标识符和构建号，逐项比较 Gecko 的预期拷贝清单。检查包含构建实际生成的 `pingsender`、`plugin-container`，并核对普通资源内容和主题注册行。制包前检查父项目的 Firefox gitlink、314 份补丁摘要和实际 Firefox 工作副本的 HEAD、已应用补丁的索引树及未暂存改动。来源核验包括 XPC 兼容头与共享的 Utils 源文件。受检源码不能通过 Git 的 assume-unchanged 或 skip-worktree 标记隐藏，制包需完整检出。对未签名副本逐字节比对。对重签副本核对文件头、加载命令、代码、常量和数据，包括签名之前的 `__LINKEDIT` 导出及绑定信息。允许变化的部分限于签名命令、表长度与计数、`__LINKEDIT` 的内存与文件大小、首次签名所需的零填充和末尾签名。真实 Apple 重签的兼容性仍需实测，dist 是否由当前源码编译也需独立证明。最终包中的签名和字节另行校验。原签名流程保持不变。

创建脚本在 `dist` 下建立一次性私有目录。它先独立计算候选的 SHA-256，再让校验器对同一候选执行静态和签名检查。只有全部通过才替换 `dist/ReynardGPT-TrollStore.tipa`。失败时旧文件可能仍存在，不能据此判断本次成功。首次计算的摘要仅标识本地字节，请另存到受信记录。以后重新验证时需显式提供该记录中的摘要，或设置 `REYNARDGPT_TIPA_SHA256`。

```sh
tools/release/verify-reynardgpt-tipa.sh \
  dist/ReynardGPT-TrollStore.tipa --sha256 "$TRUSTED_TIPA_SHA256"
```

校验器要求同一项目提交及其声明和权限模板。它对所有 Mach-O 及 GeckoView 框架运行严格的 `codesign --verify`，并对主程序、Helper、JIT 的 `codesign --display` 与 `ldid -e` 输出和仓库模板做有类型的完整比对。没有跳过签名参数。缺少工具、权限不符或 Mac 拒绝签名都会中止。检查范围不包括对主 App 和扩展的完整资源封印作独立认证，也不代表 TrollStore 或 iOS 已接受这些签名。后续需在另行获准的测试设备上记录实际 iOS 版本、安装、冷启动、Helper、JIT 和稳定性，不能从上游设备记录推断 iPod touch 7 的结果。

## 严格策略与边界

- 两种归档都在项目 `.build-cache` 的独立私有子目录中读取。禁止链接、特殊文件、路径越界、大小写及规范化别名、重复条目与多余顶层目录。文件与展开内容各限 8 GiB，最多 100,000 个成员。检查前后都核对归档摘要。
- 扫描所有文件的魔数，忽略执行位和扩展名的影响。只接受单一薄片、普通 arm64、唯一的 iOS 设备 `LC_BUILD_VERSION`。拒绝模拟器、Mac Catalyst、macOS、arm64e、通用文件、旧式或矛盾的平台命令。主 App 的 UIDeviceFamily 须包含 iPhone 和 iPod touch 的设备族 1，不得要求电话功能或排除 arm64，并须保留本项目的单场景入口。其余设备能力仍需人工核对。主程序、Helper、GeckoView 和 JIT 须为 13.0.0，其余最低版本不得晚于 15.0.0。按三个版本分量比较，目标是覆盖从 iOS 15.0 起的设备。这项检查不证明所有库都支持 iOS 13。
- 分别从主程序、扩展和其他入口解析本地加载路径。检查弱导入、重导出、向上和延迟加载。缺失的本地弱依赖也会被拒绝。两个主要入口都须能到达 GeckoView 和 XUL。独立检查九个 Gecko 动态库以及未被直接引用的其他 Mach-O。只将规范的 `/System/Library/`、`/usr/lib/` 路径和具备实际系统搜索路径的指定 Swift 库视作外部系统依赖。此静态检查无法证明具体 iOS 版本的系统库和符号可用，也无法穷举程序运行时拼接的加载路径。
- 包中的 `Attribution/` 保留原样的 `LICENSE`、`LICENSE.firefox`、`NOTICE.md`。清单记录项目提交、Firefox 引用、补丁及资源摘要。资源摘要按相对路径与内容计算，排除清单本身和稍后由 ldid 签名的三个程序。外层精确 SHA-256 覆盖整个归档。旧包缺少清单时需从对应源码重新构建。引用和声明只能说明所记录的来源，无法证明可复现性。分发前需另外准备并核查该二进制的完整对应源码、依赖、补丁、构建说明和组件声明。

平台编号、CPU 子类型和加载路径依据 Apple 的 [loader.h](https://github.com/apple-oss-distributions/xnu/blob/main/EXTERNAL_HEADERS/mach-o/loader.h)、[machine.h](https://github.com/apple-oss-distributions/xnu/blob/main/osfmk/mach/machine.h) 和 [dyld 手册](https://github.com/apple-oss-distributions/dyld/blob/main/doc/man/man1/dyld.1)。设备族定义见 [Apple iOS Keys](https://developer.apple.com/library/archive/documentation/General/Reference/InfoPlistKeyReference/Articles/iPhoneOSKeys.html)。权限显示命令见 [Apple TN3125](https://developer.apple.com/documentation/technotes/tn3125-inside-code-signing-provisioning-profiles)。资源检查对应固定 Firefox 提交中的 [iOS 首选项](https://github.com/mozilla-firefox/firefox/blob/c178247e1dfea52241a6b18b18cf3a00f8da935c/mobile/ios/app/moz.build) 和 [默认主题清单](https://github.com/mozilla-firefox/firefox/blob/c178247e1dfea52241a6b18b18cf3a00f8da935c/toolkit/mozapps/extensions/default-theme/manifest.json)。
