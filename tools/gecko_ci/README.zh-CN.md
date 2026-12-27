# GPT-13 Gecko 验证分支请求草案

以本地 65ab93af1b4566998f54e335599d6651d9339f3d 为基线。远端 b4b93c7d7aaa1e45b7d542c10e757bd5cf86c16d 是协调者提供的参照，本次没有检出或改动远端。先在干净分支运行下面两条本地命令。第二条仅供有 PyYAML、Git、Bash、tar、zstd 的测试机使用，CI 驱动本身用 Python 标准库。测试刻意重复一个新增文件补丁并断言 Git 拒绝，日志中出现一次 already exists in index 属预期。

    python3 tools/gecko_ci/driver.py audit
    python3 -B tools/gecko_ci/test_driver.py

## 先验证原生界面

应用改动在 validation/ios15 上由 macos-validation.yml 检查。独立运行 bash tools/tests/validate-macos.sh . 可复现。此入口需要 Xcode 16.4、iPhoneOS SDK 18.5、Python 3.9+ 和可读取 XcodeGen 2.49.1 的网络。它检查 iOS 15.0 与 13.0 两套 arm64 预览类型、应用语法和临时生成的工程。没有 GeckoView 的界面依赖无法通过此入口做完整类型检查。不会签名或触发 Gecko 阶段。

引擎阶段另行选择。只改请求文件为 {"stage":"inspect","expected":"","archive":""} 可检查 ARM64、补丁、SDK、40 GiB 空间门槛及远端标签。通过后另一次独立提交才选择 preflight 下载工具。inspect 不产生编译指纹。工具下载按临时机器重新校验，未引入常驻缓存。

## 运行前必须确认

- 只考虑受信的公开仓库、标准 GitHub 托管 macos-15 ARM64、零额外付费的缓存设置。不要开通更高缓存配额。若无法确认免费额度，停在 preflight。此草案没有推送、创建运行或更改计费设置。只监听 validation/ios15 的 .github/gecko-ci-request.json 变动，不依赖默认分支。单独提交请求文件不会启动 Intel 门禁。
- 先看实际可用空间。GitHub 规格列出 3 核 M1、7 GB 内存、14 GB SSD，单作业最多 6 小时。本草案引擎门槛为初始 40 GiB，安装工具后 34 GiB，编译期间留 11 GiB。仅恢复 dist 进行应用验证时分别要求 14 和 8 GiB。阈值是保守估计，未实测。标准镜像很可能没有足够磁盘。此时停止，不删除 Xcode、模拟器或其他文件，不用 Intel 替代，不转付费机器。运行器排队时间不受 job timeout 保证。
- 只接受公开仓库指定分支的首次 push 运行，不自动推进或重试。要求原生 ARM64、Xcode 16.4 16F6、iOS 18.5/macOS 15.5 SDK、缓存的原生 Python 3.12。预检确认空间后才下载锁定的 Mozilla macosx64-aarch64 Clang 21、Node 22 和 XcodeGen 2.49.1，校验 SHA-256；rustup 安装 1.94.1 和 aarch64-apple-ios 标准库。锁定的 Taskcluster 产物有过期时间，若不可用必须复核来源和摘要，不静默改用 latest。工具链取自公开元数据，原作者没有公开完整二进制构建清单，不能证明与其机器逐字节相同。
- 仓库保留所有许可证和原始构建脚本。工作在临时 checkout 的 .gecko-ci/ 与 .handoff/ 内。只读校验原脚本、工程规范、许可和补丁，独立生成标准 jemalloc、iOS 13.0 最低目标的 mozconfig（兼容 iOS 15），按原仓库限制 Rust LTO，C++ 两个任务，Cargo 一个任务。无签名权限、设备、账号、私有接口、发布与安装步骤。主仓库的外置卷保护不变。

## 每次提交一个阶段请求

首次补丁须作为同一提交应用到 validation/ios15，包含 .github/gecko-ci-request.json 的新增或变更。初始值为 {"stage":"preflight","expected":"","archive":""}。预检在 checkout 后按 1 分钟选择 Python、1 分钟校验请求、20 分钟执行预检设置上限。未达到磁盘门槛时不下载工具，预检从不下载 Firefox 源码。总作业的 350 分钟上限预留给后续显式编译请求，不会在预检后继续编译。

后续仅在先前阶段成功并核验其输出后，单独提交一次请求文件修改，单次 push 只含此非合并提交。stage、expected、archive 均为字符串，不能添加其他字段或重复键。非空摘要必须为 64 位小写十六进制。先校验事件、HEAD、提交差异、JSON 和工作区，再写入环境。请求文件自身不进入引擎指纹。勿把令牌、账号或私有数据放入文件。仅推送其他源码不会触发此工作流。

| stage | expected | archive | 结果 |
| --- | --- | --- | --- |
| preflight | 空 | 空 | 主机、空间、源码锁、工具、XcodeGen 和 C++/Rust iOS 冒烟测试。只查远程标签，不取 Firefox 源码。通过后记录 fingerprint。 |
| compile | 上一步 fingerprint | 空 | 浅取 FIREFOX_153_0_4_RELEASE，严格验证 c178247e1dfea52241a6b18b18cf3a00f8da935c。成功产出 dist，超时且进程组清空才可产出 cp1。 |
| resume2 | 同上 | cp1 SHA256 | 验证并恢复 cp1，产出 dist 或 cp2。 |
| resume3 | 同上 | cp2 SHA256 | 最后一次编译机会，未完成则失败。 |
| link | 同上 | dist SHA256 | 只恢复 dist 与主题，执行无签名 arm64 真机链接并核验主程序、GeckoView 和 Helper。 |
| bundle | 同上 | dist SHA256 | 重新链接，另一步在运行器本地创建诊断 tar，含未签名产品、独立运行时、主题、许可、源提交及指纹。作业结束即丢弃。 |

缓存限同一受信分支，禁止使用不明来源的摘要。archive 仅取自此前成功作业中经缓存查找确认的输出。匹配项包含引擎输入指纹、阶段、压缩文件 SHA-256。指纹覆盖引擎提交、补丁、工作路径、系统和 SDK 版本、工具、配置与工作流。应用源码单独记录提交，允许仅改 UI 后复用引擎。镜像或工作路径变动会阻止续编。恢复先校验 SHA-256，随后校验内部元数据。无模糊回退、无跨分支发布。缓存可能被 GitHub 淘汰。单个压缩包上限 8 GiB，按 API 检查已有缓存加新包不超过 9,000,000,000 字节；API 有统计延迟，无法保证其他作业不并发占用，必须保留免费上限。

每阶段从作业起始标记起最多约 280 分钟用于准备和编译，整个 job 上限 350 分钟。最多三段。检查点包括 Firefox 浅仓、已应用的补丁和对象目录。后续任务重建工具环境，mach 可能重建依赖或重新编译。检查点恢复和最终链接仍需真实 ARM 主机验证。非零编译退出不保存检查点。不得把 cp1 或 cp2 的成功视为生成引擎。

## 已知差异与边界

314 个上游补丁锁定到 Git 树 1b7f47f5d31252a31565e5313feb6d46b3251464。只有 GeckoEditableSupport.h.patch 和 .mm.patch 首行多出 engine/firefox/，会使 git apply 拒绝。仅临时移除首行路径前缀，验证新增文件的 Git blob 前缀，其他补丁逐字保留。先统一执行 git apply --check --index，随后原子应用，不用三方合并或交互。若镜像未保留子模块 gitlink，仍严格校验远端标签、实际检出提交和补丁。

XcodeGen 临时规范剔除原 AddGecko.sh 的复制签名阶段，核验 Swift 源、扩展和架构。诊断 tar 中的资源没有合并到可安装 App。不产生 IPA、TIPA、签名或可发布产物。后续合规签名、引擎能力、JIT、iOS 15 实机登录和网页可用性均需另行验证，文件选择器结果不能证明这些能力。

参考 [固定版本的分段构建](https://github.com/minh-ton/reynard-browser/blob/5c10e7077c0d51a7d9c52acc7da76957d406a655/.github/workflows/build-gecko.yml)、[运行器规格](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)、[时限与免费额度](https://docs.github.com/en/actions/reference/limits)、[镜像清单](https://github.com/actions/runner-images/blob/main/images/macos/macos-15-arm64-Readme.md)、[Clang 摘要](https://firefox-ci-tc.services.mozilla.com/api/queue/v1/task/KoZC94zsRnyGFnUOqI7EJQ/artifacts/public/chain-of-trust.json)、[Node 摘要](https://firefox-ci-tc.services.mozilla.com/api/queue/v1/task/Vv_I7frIQyGsOpzveKLrmg/artifacts/public/chain-of-trust.json)、[XcodeGen 版本](https://github.com/yonaskolb/XcodeGen/releases/tag/2.49.1)。
