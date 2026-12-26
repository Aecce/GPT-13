import UIKit

@MainActor
final class GPTTextViewController: UIViewController {
    private static let reader = DispatchQueue(label: "codex.download.prefix", qos: .userInitiated)
    // Main-actor scheduling keeps only the latest waiting viewer.
    private static var reading = false
    private static weak var pending: GPTTextViewController?
    private let file: URL
    private let status = UILabel()
    private let body = UITextView()
    private var request: UUID?

    init(file: URL) {
        self.file = file
        super.init(nibName: nil, bundle: nil)
        title = file.lastPathComponent
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .systemBackground
        status.font = .preferredFont(forTextStyle: .footnote)
        status.adjustsFontForContentSizeCategory = true
        status.numberOfLines = 0
        status.textColor = .secondaryLabel
        status.setContentCompressionResistancePriority(.required, for: .vertical)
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
            stack.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor, constant: 8),
            stack.bottomAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor),
            stack.leadingAnchor.constraint(equalTo: margins.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: margins.trailingAnchor)
        ])
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        guard request == nil else { return }
        request = UUID()
        status.text = "正在读取…"
        Self.pending = self
        Self.startNext()
    }

    private static func startNext() {
        guard !reading, let viewer = pending else { return }
        pending = nil
        guard let token = viewer.request else { return }
        reading = true
        let url = viewer.file
        reader.async { [weak viewer] in
            let result = try? GPTTextPreview.read(url)
            DispatchQueue.main.async { [weak viewer] in
                defer {
                    GPTTextViewController.reading = false
                    GPTTextViewController.startNext()
                }
                guard let viewer, viewer.request == token,
                      viewer.navigationController?.topViewController === viewer else { return }
                guard let result else {
                    viewer.status.text = "文件不可用，或不是有效的 UTF-8 文本"
                    return
                }
                viewer.display(result)
            }
        }
    }

    private func display(_ result: GPTTextPreview) {
        let ext = file.pathExtension.lowercased()
        let markdown = ["md", "markdown"].contains(ext)
        let kind = markdown ? "Markdown 原文" : (["htm", "html"].contains(ext) ? "HTML 源码" : "UTF-8")
        status.text = kind + (result.truncated ? " · 已截断，仅显示前 64 KiB 内的完整字符" : " · 只读")
        if result.text.isEmpty { status.text = "空文件" }
        if markdown || ext == "txt" {
            let style = NSMutableParagraphStyle()
            style.lineSpacing = 4
            style.lineBreakMode = .byWordWrapping
            body.attributedText = NSAttributedString(string: result.text, attributes: [
                .font: UIFont.preferredFont(forTextStyle: .body),
                .foregroundColor: UIColor.label, .paragraphStyle: style
            ])
        } else {
            body.font = UIFontMetrics.default.scaledFont(for: .monospacedSystemFont(ofSize: 14, weight: .regular))
            body.text = result.text
        }
        body.setContentOffset(.zero, animated: false)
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
        request = nil
        body.attributedText = nil
        status.text = nil
    }
}
