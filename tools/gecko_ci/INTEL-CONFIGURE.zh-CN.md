# Intel 真机 Gecko 配置检查

此工作流只运行到 Firefox 的 `mach --no-interactive configure`。生成的配置和诊断指纹写入日志。没有引擎编译、跨作业缓存、应用链接、签名、发布或自动进入下一阶段的步骤。前置条件是维护者已审核 [Intel 工具探测第 2 次运行](https://github.com/Aecce/GPT-13/actions/runs/52052833143/job/160947684364)。脚本只核对该探测的输入版本，不查询历史 CI 结果。

## 单次触发

1. 将代码、工作流和测试放入公开仓库 `Aecce/GPT-13` 的 `validation/ios15`，保持新请求文件缺席。先运行现有的 `test_driver.py`、`test_intel_probe.py` 以及 `python3 -B tools/gecko_ci/test_intel_configure.py`。离线测试需已有 PyYAML，Mac 作业只使用 Python 标准库和固定源码自带的 Python 包。
2. 复核后另作一次单提交推送，只新增普通 100644 文件 `.github/gecko-intel-configure-request.json`。使用 UTF-8 下列单行和一个 LF。不要和代码一起推送。

```json
{"stage":"intel-configure","revision":"c178247e1dfea52241a6b18b18cf3a00f8da935c","patchedTree":"35aebec439d1d8f810fec5b5cfed9f50255dd7ff","attempt":1}
```

3. 只接受首次正常 push。禁止修改已有请求、强制推送、重跑、多个提交或附带其他文件。出现错误先读首个失败命令和版本，再单独审查必要变更。保留旧请求、上游说明和 `/Volumes/Outside` 检查。

## 输入及停止条件

- 使用 GitHub 托管的标准 `macos-15-intel`，只读仓库权限。作业上限 55 分钟，检出项目后的步骤上限 50 分钟，排队时间另计。检查原生 Intel、[镜像预装 CPython 3.12.10 和 Xcode 16.4 16F6](https://github.com/actions/runner-images/blob/main/images/macos/macos-15-Readme.md)、iOS 18.5 和 macOS 15.5 SDK。缺少工具或版本变化即停。
- 延用已锁定的 `intel_probe.py`，核对 Mozilla Clang 21.1.8、Node 22.16.0、Rust 1.94.1 x86_64 主机和 iOS arm64 标准库，重做 C、Rust、dylib Mach-O 和 C++ XPC 预检。下载工具前至少 48 GiB，获取 Firefox 前至少 40 GiB，配置前至少 20 GiB。在源码拉取、检出和配置期间每 5 秒检查 14 GiB 保留量。三个子过程分别限时 16、7、13 分钟，受步骤总时限约束。
- [固定源码的 bindgen 检查](https://github.com/mozilla-firefox/firefox/blob/c178247e1dfea52241a6b18b18cf3a00f8da935c/build/moz.configure/bindgen.configure)要求 cbindgen 至少 0.29.4 和可加载的 libclang。[固定版本的工具定义](https://github.com/mozilla-firefox/firefox/blob/c178247e1dfea52241a6b18b18cf3a00f8da935c/taskcluster/kinds/fetch/toolchains.yml)给出 cbindgen 0.29.4 源提交 `b826cb8911488fe8a209d2b693492c0c673e8cca`。采用同批 Mozilla ESR 153 [Intel 工具任务](https://firefox-ci-tc.services.mozilla.com/api/queue/v1/task/WFBMM4wvRGObt-GkDFW84A)及其[归档摘要](https://firefox-ci-tc.services.mozilla.com/api/queue/v1/task/WFBMM4wvRGObt-GkDFW84A/artifacts/public/chain-of-trust.json)。只取锁定的 1,889,859 字节归档，校验解压后二进制、架构、实际版本和 Clang 自带 libclang 的摘要、架构及符号。过期或不符时停止，禁止改用 latest。
- 独立目录为 `.gecko-intel-configure/engine/firefox`。核对标签 `FIREFOX_153_0_4_RELEASE`、提交、深度 1 和原树 `67a42390d152b075ec56ffe52db381fc1d1564c8`。沿用上游补丁树 `1b7f47f5d31252a31565e5313feb6d46b3251464` 和 314 个原始补丁的摘要。只在临时副本修正两份 GeckoEditableSupport 补丁首行路径。先执行 `git apply --check --index`，再执行 `git apply --index`，核对全部目标和结果树。没有三方合并或跳过失败的路径。
- 在原有十项 mozconfig 选项之后，固定两个 SDK、libclang、对象目录并关闭自动 bootstrap。按[固定版本的 Mach Python 规则](https://github.com/mozilla-firefox/firefox/blob/c178247e1dfea52241a6b18b18cf3a00f8da935c/python/mach/mach/site.py)设置 `MACH_BUILD_PYTHON_NATIVE_PACKAGE_SOURCE=none`，并为 uv、pip、Cargo 开启离线选项。保留 XPC 头文件末位回退、Rust LTO 兼容开关和 Cargo 单任务。配置进程不继承 Actions 令牌或云凭据环境变量。
- 要求命令成功，`config.status`、`config.status.json`、`Makefile` 均生成。对此次构建的配置文件核对宿主、iOS 真机目标、Rust、Clang、Node、cbindgen、WebRTC、UIKit、优化、SDK 及 C/C++ 的 iOS 13.0 最低版本和 XPC 回退。最后再次检查补丁树，记录 `gpt13-intel-config-v1-<SHA256>`。这只证明配置成立。

## 后续建议，当前工作流不执行

1. 单独审核编译工作流，要求请求中携带实测配置指纹。重新跑相同的配置校验并比对指纹，另锁编译脚本和作业定义。固定源路径、宿主镜像、SDK、工具、程序参数和补丁树。首次可从 `mach build --jobs 2`、`CARGO_BUILD_JOBS=1` 开始，采样每阶段的耗时、内存、可用空间和压缩率。首次结果未出前不承诺总时长。
2. 最多三次人工批准的独立切片。每片总作业上限 350 分钟，从作业起始计 270 分钟后停止编译以预留检查和打包时间。优先完整结束构建目标。若有失败、未干净退出或无法验证增量状态，禁止保存检查点。仅在免费缓存余量足够、归档不超过 8 GiB 且原目录可重现时考虑保存。使用独立的 `gpt13-intel-build-v1-<configuration>-<recipe>-<kind>-<sha256>` 键，不读 ARM 缓存，不设前缀回退。恢复时先验来源、精确命中、摘要、路径和符号链接，再验证环境、源码树、配置与对象状态。压缩后超限或出现失效重编译时停止并评估单机方案。
3. 构建结束后单独验证 `dist/include/GeckoView`、`dist/bin/XUL`、各动态库、运行时数据和默认主题。对所有 Mach-O 验证设备平台、arm64、最低系统版本和依赖。再由独立的应用链接作业按 XcodeGen 2.49.1 生成项目并验证三个目标及部署版本，在隔离副本分离 AddGecko 阶段，先做无签名链接，核查 ReynardGPT、GeckoView 和 Reynard Helper 扩展。打包授权、运行时复制、签名、安装、真机内存和网站会话另验，保留 LICENSE、LICENSE.firefox、NOTICE.md 和上游归属。
