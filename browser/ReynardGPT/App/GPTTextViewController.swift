import UIKit

@MainActor
final class GPTTextViewController: UIViewController {
    private static let reader = DispatchQueue(label: "codex.download.prefix", qos: .userInitiated)
    // Main-actor scheduling keeps only the latest waiting viewer.
    private static var reading = false
    private static weak var pending: GPTTextViewController?
    private let file: URL
    private let fileID: GPTDownloadFileID
    private let status = UILabel()
    private let body = UITextView()
    private var session = GPTPreviewSession()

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
            status.heightAnchor.constraint(lessThanOrEqualTo: view.safeAreaLayoutGuide.heightAnchor, multiplier: 0.4),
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
                guard let result else {
                    viewer.status.text = "文件不可用，或不是有效的 UTF-8 文本"
                    return
                }
                guard viewer.session.accept(result, for: token) else { return }
                viewer.display()
            }
        }
    }

    private func display() {
        guard let result = session.content else { return }
        let ext = file.pathExtension.lowercased()
        let kind: String
        if session.showsReading, let runs = result.readingRuns {
            kind = result.html == nil ? "Markdown · 链接与图片仅显示文字" : "HTML 静态阅读 · 无交互"
            body.attributedText = styled(runs)
        } else {
            switch ext {
            case "htm", "html":
                switch result.html {
                case .overBudget?: kind = "HTML 超出排版限制 · 仅源码"
                case .unsupported?: kind = "HTML 含不支持的内容 · 仅源码"
                default: kind = "HTML 源码 · 不执行脚本"
                }
            case "md", "markdown": kind = result.markdown == nil ? "Markdown · 仅源码" : "Markdown 源码"
            default: kind = "UTF-8"
            }
            // Reset all styles on return from formatted text. Never import HTML.
            let font = ext == "txt" ? UIFont.preferredFont(forTextStyle: .body) : codeFont
            body.attributedText = NSAttributedString(string: result.text, attributes: [
                .font: font, .foregroundColor: UIColor.label
            ])
        }
        if result.readingRuns != nil {
            let button = UIBarButtonItem(title: session.showsReading ? "源码" : "阅读",
                                         style: .plain, target: self, action: #selector(toggleSource))
            button.accessibilityIdentifier = "preview.toggleSource"
            navigationItem.rightBarButtonItem = button
        }
        status.text = kind + (result.truncated ? " · 已截断，仅显示前 64 KiB 内的完整字符" : " · 只读")
        if result.text.isEmpty { status.text = "空文件" }
        body.setContentOffset(.zero, animated: false)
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
        navigationItem.rightBarButtonItem = nil
        body.attributedText = nil
        status.text = nil
    }
}
