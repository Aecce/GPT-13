import UIKit

@MainActor
final class GPTTextViewController: UIViewController {
    private static let reader = DispatchQueue(label: "codex.download.prefix", qos: .userInitiated)
    // Main-actor scheduling keeps only the latest waiting viewer.
    private static var reading = false
    private static weak var pending: GPTTextViewController?
    private let file: URL
    private let fileID: GPTDownloadFileID
    private static let statusHeightFraction: CGFloat = 0.4
    private let status = UILabel()
    private let fullStatus = UILabel()
    private let body = UITextView()
    private var session = GPTPreviewSession()
    private var layout: GPTPreviewLayout?
    private var page = 0

    init(file: URL, fileID: GPTDownloadFileID) {
        self.file = file
        self.fileID = fileID
        super.init(nibName: nil, bundle: nil)
        title = file.lastPathComponent
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .systemBackground
        status.accessibilityIdentifier = "preview.status"
        body.accessibilityIdentifier = "preview.body"
        status.font = .preferredFont(forTextStyle: .footnote)
        status.adjustsFontForContentSizeCategory = true
        status.numberOfLines = 0
        fullStatus.numberOfLines = 0
        status.textColor = .secondaryLabel
        status.lineBreakMode = .byTruncatingTail
        status.setContentCompressionResistancePriority(.defaultHigh, for: .vertical)
        body.isEditable = false
        body.isSelectable = true
        body.dataDetectorTypes = []
        body.isScrollEnabled = true
        body.textContainer.widthTracksTextView = true
        body.textContainer.lineBreakMode = .byCharWrapping
        body.textContainer.lineFragmentPadding = 0
        body.adjustsFontForContentSizeCategory = true
        let stack = UIStackView(arrangedSubviews: [status, body])
        stack.axis = .vertical
        stack.spacing = 6
        stack.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(stack)
        let margins = view.layoutMarginsGuide
        NSLayoutConstraint.activate([
            // Keep room for selectable text in compact landscape with accessibility sizes.
            status.heightAnchor.constraint(lessThanOrEqualTo: view.safeAreaLayoutGuide.heightAnchor, multiplier: Self.statusHeightFraction),
            stack.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor, constant: 8),
            stack.bottomAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor),
            stack.leadingAnchor.constraint(equalTo: margins.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: margins.trailingAnchor)
        ])
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        guard session.request == nil else { return }
        session.begin()
        status.text = "正在读取…"
        Self.pending = self
        Self.startNext()
    }

    private static func startNext() {
        guard !reading, let viewer = pending else { return }
        pending = nil
        guard let token = viewer.session.request else { return }
        reading = true
        let url = viewer.file
        let fileID = viewer.fileID
        reader.async { [weak viewer] in
            let result = try? GPTTextPreview.read(url, matching: fileID)
            let layout = result.map { GPTPreviewLayout(text: $0.text, readingRuns: $0.readingRuns) }
            DispatchQueue.main.async { [weak viewer] in
                defer {
                    GPTTextViewController.reading = false
                    GPTTextViewController.startNext()
                }
                guard let viewer, viewer.session.request == token else { return }
                guard viewer.navigationController?.topViewController === viewer else {
                    // A cancelled interactive pop can call viewDidAppear again without
                    // viewDidDisappear. A discarded result must not strand its token.
                    viewer.clear()
                    return
                }
                guard let result, let layout else {
                    viewer.showStatus("文件不可用，或不是有效的 UTF-8 文本")
                    return
                }
                guard viewer.session.accept(result, for: token) else { return }
                viewer.layout = layout
                viewer.display()
            }
        }
    }

    private func display() {
        guard let result = session.content, let layout else { return }
        let ext = file.pathExtension.lowercased()
        let kind: String
        var sourceOnly = false
        if layout.canRead, session.showsReading, let runs = result.readingRuns {
            kind = result.html == nil ? "Markdown · 链接与图片仅显示文字" : "HTML 静态阅读 · 无交互"
            body.attributedText = styled(runs)
        } else {
            switch ext {
            case "htm", "html":
                sourceOnly = !layout.canRead
                switch result.html {
                case .overBudget?: kind = "HTML 超出排版限制 · 仅源码"
                case .unsupported?: kind = "HTML 含不支持的内容 · 仅源码"
                case .reading(_)? where !layout.canRead: kind = "HTML 超出排版限制 · 仅源码"
                default: kind = "HTML 源码 · 不执行脚本"
                }
            case "md", "markdown":
                sourceOnly = !layout.canRead
                kind = layout.canRead ? "Markdown 源码" : "Markdown · 仅源码"
            default: kind = "UTF-8"
            }
            // Reset all styles on return from formatted text. Never import HTML.
            let font = ext == "txt" ? UIFont.preferredFont(forTextStyle: .body) : codeFont
            body.attributedText = NSAttributedString(string: String(layout.pages[page]), attributes: [
                .font: font, .foregroundColor: UIColor.label
            ])
        }
        let paged = layout.pages.count > 1
        if paged {
            // Retain the navigation controls across page changes.
            if (navigationItem.rightBarButtonItems ?? []).isEmpty {
                let previous = UIBarButtonItem(image: UIImage(systemName: "chevron.left"), style: .plain,
                                               target: self, action: #selector(previousPage))
                let next = UIBarButtonItem(image: UIImage(systemName: "chevron.right"), style: .plain,
                                           target: self, action: #selector(nextPage))
                previous.accessibilityLabel = "上一页"
                next.accessibilityLabel = "下一页"
                previous.accessibilityIdentifier = "preview.previousPage"
                next.accessibilityIdentifier = "preview.nextPage"
                navigationItem.rightBarButtonItems = [next, previous]
            }
            navigationItem.rightBarButtonItems?.last?.isEnabled = page > 0
            navigationItem.rightBarButtonItems?.first?.isEnabled = page + 1 < layout.pages.count
        } else if layout.canRead {
            let button = UIBarButtonItem(title: session.showsReading ? "源码" : "阅读",
                                         style: .plain, target: self, action: #selector(toggleSource))
            button.accessibilityIdentifier = "preview.toggleSource"
            navigationItem.rightBarButtonItem = button
        }
        let notice = layout.notice(page: page, kind: kind, sourceOnly: sourceOnly, truncated: result.truncated)
        showStatus(notice.visible, spoken: notice.spoken)
        body.setContentOffset(.zero, animated: false)
    }

    private func showStatus(_ text: String, spoken: String? = nil) {
        fullStatus.text = text
        status.text = text
        status.accessibilityLabel = spoken ?? text
        view.setNeedsLayout()
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        let width = status.bounds.width
        let limit = view.safeAreaLayoutGuide.layoutFrame.height * Self.statusHeightFraction
        guard let full = fullStatus.text, width > 0, limit > 0 else { return }
        // Measure the original offscreen so a shorter label never triggers a switch back.
        fullStatus.font = status.font
        let size = fullStatus.sizeThatFits(CGSize(width: width, height: .greatestFiniteMagnitude))
        let visible = GPTPreviewLayout.displayNotice(full, landscape: view.bounds.width > view.bounds.height,
                                                     fullHeight: size.height, limit: limit)
        if status.text != visible { status.text = visible }
    }

    @objc private func previousPage() { showPage(page - 1) }
    @objc private func nextPage() { showPage(page + 1) }

    private func showPage(_ index: Int) {
        guard let layout, layout.pages.indices.contains(index) else { return }
        page = index
        display()
    }

    @objc private func toggleSource() {
        session.toggleSource()
        display()
    }

    private var codeFont: UIFont {
        UIFontMetrics.default.scaledFont(for: .monospacedSystemFont(ofSize: 14, weight: .regular))
    }

    // Construct attributes from a closed style set, never from file-supplied values.
    private func styled(_ runs: [GPTMarkdownPreview.Run]) -> NSAttributedString {
        typealias Attributes = [NSAttributedString.Key: Any]
        let output = NSMutableAttributedString(string: "")
        let paragraph = NSMutableParagraphStyle()
        paragraph.lineSpacing = 4
        paragraph.lineBreakMode = .byWordWrapping
        let regular = UIFont.preferredFont(forTextStyle: .body)
        var cache: [GPTMarkdownPreview.Style: Attributes] = [:]
        for run in runs {
            if cache[run.style] == nil {
                var attributes: Attributes = [
                    .font: regular, .foregroundColor: UIColor.label, .paragraphStyle: paragraph
                ]
                switch run.style {
                case .heading(let level):
                    let size: UIFont.TextStyle = level == 1 ? .title1 : (level == 2 ? .title2 : .headline)
                    attributes[.font] = UIFont.preferredFont(forTextStyle: size)
                case .strong:
                    attributes[.font] = UIFont.preferredFont(forTextStyle: .headline)
                case .quote:
                    attributes[.foregroundColor] = UIColor.secondaryLabel
                case .code, .inlineCode:
                    attributes[.font] = codeFont
                    attributes[.backgroundColor] = UIColor.secondarySystemBackground
                    attributes.removeValue(forKey: .paragraphStyle)
                case .body:
                    break
                }
                cache[run.style] = attributes
            }
            output.append(NSAttributedString(string: run.text, attributes: cache[run.style]))
        }
        return output
    }

    override func viewDidDisappear(_ animated: Bool) {
        super.viewDidDisappear(animated)
        clear()
    }

    override func didReceiveMemoryWarning() {
        super.didReceiveMemoryWarning()
        clear()
        status.text = "内存不足，已关闭预览"
    }

    private func clear() {
        if Self.pending === self { Self.pending = nil }
        session.clear()
        layout = nil
        page = 0
        navigationItem.rightBarButtonItems = nil
        fullStatus.text = nil
        status.accessibilityLabel = nil
        body.attributedText = nil
        status.text = nil
    }
}

// MARK: - Offline preview report

@MainActor
final class GPTPreviewSelfTestViewController: UIViewController {
    private static var running = false
    private let report = UITextView()

    override func loadView() {
        report.backgroundColor = .systemBackground
        report.textColor = .label
        report.font = .preferredFont(forTextStyle: .body)
        report.adjustsFontForContentSizeCategory = true
        report.textContainerInset = UIEdgeInsets(top: 12, left: 12, bottom: 20, right: 12)
        report.isEditable = false
        report.isSelectable = true
        report.dataDetectorTypes = []
        report.accessibilityIdentifier = "preview.selftest.report"
        view = report
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        title = "预览核心自测"
        guard !Self.running else {
            report.text = "上一次自测还在运行，请稍后返回设置重试。"
            return
        }
        Self.running = true
        report.text = "正在检查内置样本…"
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let summary = GPTPreviewSelfTest.run().summary
            DispatchQueue.main.async { [weak self] in
                GPTPreviewSelfTestViewController.running = false
                // Only this instance owns the report, including during a cancelled back swipe.
                guard let self else { return }
                self.report.text = """
                \(summary)

                \(self.deviceState)
                计时含样本构造、解析、分页及核对。未测文件读取、界面绘制和内存占用。
                """
                self.report.setContentOffset(CGPoint(x: 0, y: -self.report.adjustedContentInset.top), animated: false)
            }
        }
    }

    private var deviceState: String {
        let device = UIDevice.current
        let process = ProcessInfo.processInfo
        let heat: String
        switch process.thermalState {
        case .nominal: heat = "正常"
        case .fair: heat = "略高"
        case .serious: heat = "较高"
        case .critical: heat = "严重"
        @unknown default: heat = "未知"
        }
        let time = DateFormatter.localizedString(from: Date(), dateStyle: .short, timeStyle: .medium)
        return """
        \(time) · \(device.model) · \(device.systemName) \(device.systemVersion)
        低电量模式\(process.isLowPowerModeEnabled ? "开" : "关") · 热状态\(heat)
        """
    }
}
