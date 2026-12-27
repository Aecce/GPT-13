# Intel 设备目标编译，第 1 片

只为公开仓库 `Aecce/GPT-13` 的 `validation/ios15` 准备。先复现 [52055850465 / 160957365536](https://github.com/Aecce/GPT-13/actions/runs/52055850465/job/160957365536) 的成功配置。该作业对应公开提交 `3b6a5f23c3e71ff2a5c926fc41cbf655e6f1ea56`。按原始日志末尾的完整 JSON 对象重算 SHA-256，结果为 `db37c14e2b9fa24d244ff81d10a37742d652239bdb059d316fd5c1c38d2e046e`。原始字段收录在 `intel-config-52055850465.json`。正式执行前重新核验原始脚本、工作流、补丁、工具包、宿主、SDK、Rust、mozconfig、路径和目标配置。镜像或 ABI 变化需要单独复核。

## 触发

1. 先单独推送已审查的代码，在该次推送中保持 `.github/gecko-intel-build-request.json` 缺席。不要替换前一阶段的请求。
2. 维护者批准本次编译后，用以下方式在干净的项目根生成唯一请求。文件含配置与编译脚本摘要，必须单独提交该文件，再单独推送这一个提交。触发规则拒绝非首次尝试、混合提交、强推、非指定公开仓库及分支。失败后先检查日志，禁止自动重试。

```bash
python3 -B - <<'PY'
import sys
sys.path.insert(0, 'tools/gecko_ci')
import intel_build
with open(intel_build.REQUEST, 'xb') as request:
    request.write(intel_build.body())
PY
```

## 执行和验收

- GitHub 标准 `macos-15-intel`，Xcode 16.4 16F6、iPhoneOS 18.5、macOS SDK 15.5、CPython 3.12.10、Mozilla Clang 21.1.8、Node 22.16.0、cbindgen 0.29.4、Rust 1.94.1。至少两个逻辑 CPU、8 GiB 物理内存。Make 并发 2，Cargo 并发 1，Rayon 并发 2。沿用已验证的离线配置、XPC 头回退和 Rust LTO 开关。为稳定生成的头文件，MOZ_BUILD_DATE 使用已审查配置的 UTC 记录时间 20261227042730。
- 作业上限 125 分钟，主步骤 100 分钟，从脚本入口起 88 分钟内必须完成编译和编译后配置检查。导出与设备对象命令各最多 35、22 分钟。下载工具前要求 60 GiB 可用空间，检出前 40 GiB，编译每阶段前 30 GiB，打包前 20 GiB。沿用原监控器，在受监控子进程运行期间每 5 秒检查 14 GiB 保留量。非零退出、低空间或超时禁止进入缓存保存步骤。
- 依照固定版本的 [Make 层级](https://github.com/mozilla-firefox/firefox/blob/c178247e1dfea52241a6b18b18cf3a00f8da935c/config/baseconfig.mk)、[递归调度](https://github.com/mozilla-firefox/firefox/blob/c178247e1dfea52241a6b18b18cf3a00f8da935c/config/recurse.mk)及 [target-objects 规则](https://github.com/mozilla-firefox/firefox/blob/c178247e1dfea52241a6b18b18cf3a00f8da935c/config/rules.mk)执行以下两个命令。先检查导出的两个 GeckoView 头文件和 buildid.h，再核对真实 backend.mk 的所有目标对象与非空依赖记录。

```bash
python3 -B mach --no-interactive build --jobs 2 pre-export export
python3 -B mach --no-interactive build --jobs 2 -C . mozglue/misc/target-objects widget/uikit/target-objects
```

- 每个对象必须是 arm64 iOS 真机 MH_OBJECT，最低版本 13.0。四个关键对象为 AwakeTimeStamp、GeckoEditableSupport、IOSBridge 和 nsWindow。还需非空代码段、不同内容摘要、对应源码依赖、已定义的特征符号以及 lipo、otool 复核。记录编译器依赖输入文件的聚合摘要，禁止把原始 SDK、工具链、源码、凭据、整个对象目录或签名包放入缓存。
- 只保存两个目标下的 .o、.o.pp 及 checkpoint.json。最多 192 个数据文件，单个对象最多 256 MiB，单个依赖记录最多 8 MiB，原始总量最多 2 GiB，ZIP 最多 1 GiB。保存前要求仓库已用字节数加两倍 ZIP 字节数和 100 MB 余量不超过 8,000,000,000 字节。配额查询失败即停止，不提额、不主动删除缓存。GitHub 的仓库用量可能存在统计延迟。
- 只使用 `gpt13-intel-build-v1-<配置>-<配方>-cp1-<ZIP摘要>`。在保存后移开本地候选，实际恢复到空路径，要求 cache-hit=true、匹配键完全相同、逐字节相同、SHA-256 和 ZIP 成员全部通过复核。仅以最终 `Verified exact Intel object checkpoint after cache readback` 和作业成功作为本片验收依据。缓存可能过期或被平台淘汰。
- 下一片须另行审批。重新复现配置、源码、工作路径、导出和构建日期，显式锁定前一成功作业的配方、键、ZIP 摘要。先验证归档身份、路径、类型、大小和每个对象，再在隔离目录核对实际输入和 Make 依赖。请勿直接执行缓存内的依赖文件。允许 Make 正常重编失效对象，不用修改源时间戳来跳过依赖检查。建议下一步测量 Rust 及剩余编译图，随后另验 XUL、动态库、应用、框架和辅助扩展链接。此工作流未实现跨作业续编、完整引擎构建、签名、发布或安装。
