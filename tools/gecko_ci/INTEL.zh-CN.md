# Intel 备用探针

本地基线 808ea41f4cd8d3ef0de5713a3589795f95786803。保留默认 ARM 入口、原有磁盘保护、子模块和引擎缓存逻辑。Intel 探针没有引擎缓存的读写权限需求，不会自动递进。输出的 gpt13-intel-smoke-v1 标识仅用于诊断，不可填入现有 ARM 流程。独立主机类型、编译器和归档摘要都进入标识。

## 操作顺序

1. 离线复查 python3 -B tools/gecko_ci/test_intel_probe.py 和 python3 -B tools/gecko_ci/test_driver.py。测试机需要 PyYAML、Git、Bash 和 zstd。
2. 如获准，在公开仓库 validation/ios15 上先提交修复补丁，保持原请求内容。审查后仅以一个非合并提交更新 .github/gecko-intel-request.json，单独 push，使用下面的精确 UTF-8 字节（结尾一个 LF）。不要触碰 ARM 的 .github/gecko-ci-request.json。

       {"stage":"intel-smoke","revision":"c178247e1dfea52241a6b18b18cf3a00f8da935c","attempt":2}

3. 只允许 macos-15-intel 标准托管机首次执行，作业最多 16 分钟，排队时间另计。核对事件、原生 Intel、Xcode 16.4 16F6、iOS SDK 18.5、macOS SDK 15.5、上游补丁锁和 40 GiB 空间。只查询远程 Firefox 标签，不下载 Firefox。此后才下载工具，要求安装后尚余 34 GiB。前一次 104 GiB 的读数无法保证后续机器相同。
4. 校验归档字节数和完整 SHA-256 后才解压。检查 x86_64 主机切片和实际程序版本，安装 Rust 1.94.1-x86_64-apple-darwin 的最小集与 aarch64-apple-ios 标准库。检查 C 对象、Rust 对象、设备 SDK 动态库的 Mach-O 头和 LC_BUILD_VERSION，另用 lipo 和 otool 复核。C++ 仅做 XPC 兼容性语法检查。没有设备运行、发布、签名身份或应用产物。
5. 仅在成功且获准后考虑单独的 configure 作业。重新核对同一指纹和空间，固定 Python 3.12，使用相同 Intel 工具路径与 Rust host，选择独立的临时源码树，复用 driver.checkout() 中的单标签浅检出、严格修补和标准 mozconfig。按原环境设置 CC、CXX、HOST_CC、HOST_CXX、NODEJS、XPC 头回退及 REYNARD_DISABLE_RUST_LTO=1。运行 python3 mach configure，检查生成配置的 host、target、SDK 和引擎路径后停止。此阶段可能另取 Mozilla 依赖，未实现为自动步骤。完整编译和跨任务恢复另行评估。

## 工具来源

[Firefox 固定提交的源工具定义](https://github.com/mozilla-firefox/firefox/blob/c178247e1dfea52241a6b18b18cf3a00f8da935c/taskcluster/kinds/fetch/toolchains.yml)指定 LLVM 21.1.8 的 2078da43e25a4623cab2d0d60decddf709aaea28 和 Node 22.16.0 darwin-x64 原归档 5c34638f2c0e3f3aaa7b3a94b58304765a169730da1896ebba8515ea4d987a9c。对应的 Mozilla ESR153 工具任务来自同一批次。已核对输入版本，未证明与原作者机器的完整工具环境逐字节相同。不要把工具任务源版本当成应用引擎提交。

- [Clang 归档摘要](https://firefox-ci-tc.services.mozilla.com/api/queue/v1/task/KEsXrwKHTX-MWIr_V4wRgA/artifacts/public/chain-of-trust.json)，451906269 字节，fd3237ef7cb9785f0d523e29cbae53512cd37e0486180eb0372fdce85f8a2330。上游原始编译任务 X9NEWbz2TemS9irhvAlf6w 使用 [LLVM 获取任务](https://firefox-ci-tc.services.mozilla.com/api/queue/v1/task/Oqmeg7-gS_y7oiGMIaVk1w)。
- [Node 归档摘要](https://firefox-ci-tc.services.mozilla.com/api/queue/v1/task/DOnUxmMEQymUcRMItT5nuQ/artifacts/public/chain-of-trust.json)，39302737 字节，2b6a263c457679cd2d7d5209813b84b9bd8f470d7238a00fb3ee9bc1fd5bd7e5。[上游获取任务](https://firefox-ci-tc.services.mozilla.com/api/queue/v1/task/Xr3lqnMeQUyYbR9Y7TNsqw)与原始版本和摘要一致。未选用最新索引中的 22.23.5。

本地只读核对了 Mozilla 任务元数据和 HTTP 206 的开头 32 字节。两个归档的元数据标明到期日为 2027-11-28 UTC。完整文件哈希及工具实际执行仍由 Mac 复核；过期、校验失败、配置漂移均停止，不回退到 latest。
