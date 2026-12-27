# 架构与数据边界

[首页](Home.md) · [构建与 CI](Build-and-CI.md) · [测试与发布](Testing-and-Release.md) · [开发任务](Roadmap.md)

以下描述以 [`f0d12d9`](https://github.com/Aecce/GPT-13/commit/f0d12d906958984e0ca078d45fba69cae9334f2c) 的代码为准。主机测试可以检查策略和模型。网页是否兼容、JIT 是否生效、恢复后能否继续操作，仍要在 Touch7 上观察。

## 一次会话经过哪些组件

| 顺序 | 组件与代码入口 | 职责 |
| --- | --- | --- |
| 1 | [`main.swift`](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/ReynardGPT/main.swift) | 在 Gecko 启动前处理待执行的资料清理，准备持久化目录，启动 JIT 状态监听，进入 `GeckoRuntime.main` |
| 2 | [`GPTSceneDelegate`](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/ReynardGPT/App/GPTSceneDelegate.swift) → [`GPTBrowserViewController`](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/ReynardGPT/App/GPTBrowserViewController.swift) | 为窗口创建单站点界面，先注册导航、进度、内容、权限等回调，再打开会话并加载首页 |
| 3 | [GeckoView](https://github.com/Aecce/GPT-13/tree/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/GeckoView) 与 [Reynard Helper](https://github.com/Aecce/GPT-13/tree/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/Helper) | 框架连接 Swift、原生桥接与 Gecko 引擎，Helper 承担子进程相关工作。[工程规范](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/project-reynardgpt.yml)定义依赖和嵌入关系 |
| 4 | [`GPTDownloadStore`](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/ReynardGPT/Core/GPTDownloadStore.swift) → [下载列表](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/ReynardGPT/App/GPTDownloadsViewController.swift) → [原生阅读器](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/ReynardGPT/App/GPTTextViewController.swift) | 接收用户确认的下载，只把通过检查的已完成文件交给预览或系统分享界面 |

[`GPTJITController`](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/ReynardGPT/JIT/GPTJITController.swift) 监听内容进程启动，并在设置中报告等待、启用、不可用或失败。真机方案依赖 TrollStore 环境、特定权限和配套辅助程序。模拟器走不同的分支。安装前须核对包的来源、摘要与权限，不能用模拟器状态代替真机结论。

## 官方网页与登录

正常启动地址为 [`https://chatgpt.com/codex/`](https://chatgpt.com/codex/)。“Codex 首页”也回到这里。网页负责登录、验证、任务列表及远端操作，账户已有的访问范围决定能看到什么。项目不提供账号、额外额度或 API 密钥。测试页覆盖入口只供界面测试，真机验收须使用默认入口。

[导航策略](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/ReynardGPT/Core/GPTNavigationPolicy.swift)主要判断**顶层导航**，按目标主机、发起页、登录流程状态和打开方式作决定。

- ChatGPT 站点在会话内打开。登录主机限代码列出的 OpenAI、Google、Apple、Microsoft 等地址，站内发起或处于登录流程时可在应用内继续。回到 ChatGPT 后退出登录流程状态。[浏览器标识策略](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/ReynardGPT/Core/GPTUserAgentPolicy.swift)对 Google 登录页有独立兼容设置。服务方仍可拒绝登录。
- 挑战页与资源域的顶层跳转检查发起页。普通外站链接由用户点按或请求新窗口时交给系统，当前窗口的无手势外站跳转通常被拒绝。新窗口即使没有手势，也可能唤起系统浏览器。未知自定义协议默认拒绝。
- 常规导航策略同时处理 `http` 和 `https`，不能据此推断只允许 HTTPS。子框架、跨域资源和顶层 `about:`、`blob:`、`data:` 的处理不同。这里没有对每项网络请求做域名隔离。只在已确认的官方流程内继续，遇到异常跳转或登录循环就停止并记录现象。

## 本地资料、权限与下载

Gecko 资料保存在应用支持目录下的 `ReynardGPT/Gecko`。站点相机、麦克风及定位的选择按主机与权限保存在偏好设置里，iOS 还可能单独询问。代码对持久存储、存储访问和自动播放默认放行。文件选择和分享应由使用者确认内容与目的地。

设置中的 `Clear GPT Sign-in Data` 会[安排清理](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/ReynardGPT/Core/GPTWebsiteDataCleaner.swift)。按提示关闭并重新打开应用后，启动代码才尝试移除 Gecko 资料和已记住的站点权限。可在设置中检查清理结果。操作会影响此应用内的多个站点登录，需单独确认，下载目录另行管理。

下载开始、进度与完成回调检查当前会话。临时文件成功交接后移入 `Documents/Downloads`，同名时另取名称。新的 `ReynardGPT/Downloads.json` 记录把来源网址字段留空，文件名和内容仍可能包含隐私。取消时不抢先删除仍在写入的文件。当前 Swift 候选在迟到成功或交接失败时会尝试清理路径；该流程尚未完成审查，不可视为安全的发布实现。新版 Gecko 仅关闭已持有的描述符，不在失败时按路径自动删除。过期的“取消”操作不能删除刚完成的条目。打开时再次确认记录编号、直接子路径、普通文件及符号链接条件。图片、PDF 等未支持的格式进入分享界面。

候选修补在确认前打开下载临时文件，在批准和完成时检查文件身份。旧清单缺少身份字段时保留有效的脱敏记录，不据同名或同样大小认领文件。引擎取消清理仍按路径执行，替换时的误删风险应单独复测。文件选择器的交互关闭和迟到事件需要 UIKit 真机验证。

## 本地文字阅读

| 路径 | 处理上限与超限表现 |
| --- | --- |
| [文本、代码](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/ReynardGPT/Core/GPTTextPreview.swift) | 从已打开的本地普通文件描述符读取至多 64 KiB。超长时仅保留完整 UTF-8 字符并提示截断。读入的前缀含 NUL 或无效编码时拒绝预览 |
| [Markdown](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/ReynardGPT/Core/GPTMarkdownPreview.swift) | 完整输入至多 32 KiB、512 行、每行 2,048 字节、768 个文字片段。支持标题、任务项、引用和代码等。链接与图片仅显示文字，超限或代码围栏未闭合时显示源码 |
| [静态 HTML](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/browser/ReynardGPT/Core/GPTHTMLPreview.swift) | 输入和输出各至多 32 KiB，输出也限制行数、行长和片段数。最多 512 个标签、12 层嵌套。脚本、链接、外部图片、未知结构或超限会使整份退回源码。详见[支持语法](https://github.com/Aecce/GPT-13/blob/f0d12d906958984e0ca078d45fba69cae9334f2c/docs/StaticHTML.zh-CN.md) |

阅读器用只读、可选中的 `UITextView` 排版，禁用自动链接检测。截断后只显示源码前缀。原生阅读不会执行文件脚本、请求外部资源或把结果再交给浏览器运行。交互式网页仍由 Gecko 负责。上述数字只限制处理的内容，进程峰值内存要另测。

## 返回、后台与中断

- 预览读取串行执行，只保留最近的等待项。每次显示分配新的请求编号，回调须匹配当前编号和栈顶页面。页面消失或收到内存警告时清空内容，过期结果应被丢弃。
- 当前 Gecko 会话崩溃或被终止时，控制器取消待处理弹窗、选择器与下载跟踪，断开旧会话。仅在前台活跃且没有覆盖页面时自动重试，两次自动重试至少相隔 30 秒。其余情况保留手动重新载入入口。场景断开时关闭会话。
- 自动恢复只保留主机恰为 `chatgpt.com` 的 HTTPS `/codex` 或其子路径，排除显式端口、用户信息、查询串与片段。其他位置回到 Codex 首页。应用冷启动另走默认入口。若上一轮请求结果不明，先查看任务状态，避免重复提交。

问题报告只写脱敏后的步骤和现象。不要附账户信息、认证回调、任务内容、下载清单、Gecko 资料或完整应用容器。
