# Intel 下载文件保护验收

## 生效范围

从 Firefox `c178247e1dfea52241a6b18b18cf3a00f8da935c` 的干净检出开始，使用 `tools/development/apply-patches.sh`。旧的 314 个上游补丁逐字保留，继续按原规则临时校正两份补丁的首行。随后必须应用 `tools/gecko_ci/guard/ExternalResponseService.mm.diff`。仅应用 `patches/` 仍会得到存在误删风险的旧代码。任一步失败都要停止构建。旧的构建和配置工作流仅用于历史记录。

| 检查对象 | 必须匹配的值 |
|---|---|
| 上游补丁应用后的中间树 | `35aebec439d1d8f810fec5b5cfed9f50255dd7ff` |
| 314 个上游文件和 1 个下游差异的清单 SHA-256 | `cd10c65b642f402132d94fcb66d083ddf8b789a5a387e82846a82bf6c9850670` |
| 最终 Firefox Git 树 | `0c3b3e4793e27b32763c438496a87b51d02884ce` |
| 最终 `ExternalResponseService.mm` SHA-256 | `e177ce6ad19cc0a8ee60389ad970fae31e10982fc95c388e8d62941cf418a5c2` |

清单算法沿用 `driver.fingerprint`，对仓库相对路径到原始文件 SHA-256 的映射按键排序后用 Python 默认 JSON 编码，再取 SHA-256。新旧树之间只允许修改 `widget/uikit/ExternalResponseService.mm`。

## 文件保护

`mkstemp` 原子创建私有临时文件。监听器保留原描述符，Gecko 输出流使用它的副本，避免再次按名打开或截断。记录路径中的进程内递增序号，避免旧回调串到新下载。初次授权、写入、进度回复和成功交接都会核对普通文件、单一硬链接、设备、inode 和预期长度。初次拒绝不写数据，短写、流关闭失败、身份变化和进度取消不能转成成功，结束后的重复回调不能再次恢复请求。

`fstat` 与 `lstat` 只提供检查瞬间的证据。iOS 13/15 的常规路径删除接口不能在同一次操作中比较预期 inode 并删除。引擎在所有结束和失败路径只关闭持有的描述符。用户拒绝后可能留下空文件，失败后可能留下部分内容，位于私有临时目录。系统回收时机没有保证，不能依此承诺立即擦除。不要添加按名称或前缀扫描并删除的补救逻辑。

Swift 收到的路径仍然可能变化。应用层需要独立复核临时文件交接、移动和删除，尤其要检查 `GPTDownloadStore.complete` 中取消后迟到的成功回调及移动失败时的自动清理。引擎测试不能证明这些操作具有原子性。

## 本地测试

在已提交且干净的仓库根运行以下命令。需要 Python 3.11+、PyYAML、Git、C++20 编译器和 zsh。测试使用合成文件，不需要登录、网络或设备。

```sh
python3 -B tools/gecko_ci/test_download_listener.py
python3 -B tools/gecko_ci/test_intel_download_guard.py -v
python3 -B tools/tests/test-local-patches.py -v
```

第一项从原始补丁和下游差异重建真实源码，抽取监听器的启动、写入、决定和结束方法，使用 POSIX 文件和 Gecko 接口替身。第二项使用合成 Mach-O 和本地 Git 事件，覆盖入口、宿主、磁盘、执行顺序、错误传播、符号、依赖和平台。二者不能代替 Apple SDK 编译。

## 下一次公开 Mac 验收

1. 先单独审查和提交代码。保持旧工作流、旧请求文件、旧配置记录和上游补丁不变。
2. 在仓库根打印 `python3 -B -c 'import sys; sys.path.insert(0,"tools/gecko_ci"); import intel_download_guard as g; sys.stdout.buffer.write(g.body())'`。核对提交给评审的原始请求字节，发生差异则停止。请求包含预期配置和构建脚本的摘要，运行成功后才有实际配置证据。
3. 仅在获批的公开 `Aecce/GPT-13` 的 `validation/ios15` 分支，单独一次提交新文件 `.github/gecko-intel-download-guard-request.json`。不得与代码或其他提交一起推送。只接受首次执行，没有手动重跑、自动升级阶段、缓存恢复、保存或制包。
4. 仅用标准 `macos-15-intel` 原生 Intel，Xcode 16.4 16F6、iPhoneOS 18.5、macOS SDK 15.5、CPython 3.12.10、Mozilla Clang 21.1.8、Node 22.16.0、Rust 1.94.1、cbindgen 0.29.4。旧记录只提供工具版本、SDK 路径和预期目标等对照字段。重新下载并核验工具、检查设备探针、重新拉取深度 1 的标签源码、应用两层补丁。开始前至少 48 GiB 空闲、2 逻辑 CPU、8 GiB 内存。下载源码及编译子进程保留 14 GiB，低于阈值终止。单任务上限 65 分钟，脚本步骤上限 60 分钟，内部编译验收截止 56 分钟。
5. 要求全新对象目录。执行 `mach --no-interactive configure` 后校验实际状态，运行 `mach --no-interactive build --jobs 2 pre-export export` 和 `mach --no-interactive build --jobs 2 -C . widget/uikit/target-objects`。这两个编译步骤分别至多 12 和 10 分钟。检查导出头文件、25 个 UIKit 对象及其编译依赖。对 `ExternalResponseService.o` 额外要求实际 `.mm` 摘要、非空代码段、设备 arm64、最低 iOS 13.0、服务符号、临时文件创建和元数据读取符号，同时拒绝直接删除、改名或截断符号。保存原始日志中的配置、清单、目标文件和依赖摘要。符号检查只作为额外证据。
6. Apple SDK 编译通过也不代表已链接 XUL、完成应用构建或通过设备运行验收。设备测试还需覆盖拒绝、取消后到达成功回调、断网、磁盘写满、替换同名文件、成功查看文件和重复操作后的临时存储占用。

## 后续完整构建

旧引擎 [52060008617](https://github.com/Aecce/GPT-13/actions/runs/52060008617/job/160970640332) 的导出用时约 213 秒，两个编译目标约 142 秒。旧数据只用于设置本阶段预算，不能推算完整 Firefox 耗时，也不能把 12 MB 对象缓存当作完整引擎断点。

本门禁通过后，审阅新配置和真实对象摘要。下一次独立请求在全新受控目录直接进入 `mach --no-interactive build --jobs 2`，Cargo 并发 1。不要另跑一次只有配置或相同 UIKit 目标的任务。建议单次作业上限 345 分钟，内部编译截止在启动后 310 分钟，余量用于核对输出、记录和清理。保留至少 14 GiB，编译前建议至少 75 GiB 空闲。若预计剩余磁盘不足或达到截止时间，应终止编译并记录最后完成的目标、磁盘和耗时，不把中断当作成功。

若必须分段，先按真实 `root.mk` 的依赖图划分已完成目标。每个断点都需重新审查独立的宿主、配置、源码、构建日期、请求和输入依赖摘要。仅允许列明的完整对象及编译依赖，单个压缩断点建议上限 1 GiB，保存前检查免费缓存余量。拒绝旧树、未完成文件、主机程序、全目录恢复及前缀匹配。未验证恢复机制时只保留日志。完整 Gecko 成功后先检查 XUL、mozglue、NSS 等运行库的设备架构、最低系统版本和依赖闭包，再安排独立的无签名 app、GeckoView、Helper 链接验收。完整引擎证明和链接记录需要自己的工作流与来源校验。此门禁未授权完整编译、上传或发布。
