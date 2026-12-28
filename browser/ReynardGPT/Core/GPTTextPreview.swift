import Foundation
import Dispatch
#if canImport(Darwin)
import Darwin
#elseif canImport(Glibc)
import Glibc
#endif

// A completed path can be reused between the table selection and a queued read.
// Match the actual descriptor, not only the name in the downloads manifest.
struct GPTDownloadFileID: Equatable, Codable {
    let inode: UInt64
    let size: Int64
    private let modifiedSeconds: Int64
    private let modifiedNanos: Int64

    init?(_ info: stat) {
        guard (info.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG), info.st_size >= 0 else { return nil }
        inode = UInt64(info.st_ino)
        size = Int64(info.st_size)
        #if canImport(Darwin)
        let modified = info.st_mtimespec
        #else
        let modified = info.st_mtim
        #endif
        modifiedSeconds = Int64(modified.tv_sec)
        modifiedNanos = Int64(modified.tv_nsec)
    }

    static func current(at url: URL) -> Self? {
        var info = stat()
        guard url.isFileURL, lstat(url.path, &info) == 0 else { return nil }
        return Self(info)
    }

    // Never fall back to recursive directory deletion if a file was replaced.
    func unlinkFile(at url: URL) -> Bool {
        let dir = open(url.deletingLastPathComponent().path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard dir >= 0 else { return false }
        defer { close(dir) }
        var info = stat()
        guard fstatat(dir, url.lastPathComponent, &info, AT_SYMLINK_NOFOLLOW) == 0,
              Self(info) == self else { return false }
        return unlinkat(dir, url.lastPathComponent, 0) == 0
    }
}

// Pin the file Gecko created before the user sees the confirmation. The open
// descriptor prevents an unlinked inode being recycled during a delayed reply.
// A transfer may change size and mtime only after approval.
final class GPTDownloadCapture {
    let localFilePath: String
    let original: GPTDownloadFileID
    private let descriptor: Int32

    init?(localFilePath: String) {
        guard localFilePath.hasPrefix("/"), !localFilePath.contains("\0") else { return nil }
        let fd = open(localFilePath, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard fd >= 0 else { return nil }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_nlink == 1, let original = GPTDownloadFileID(info) else {
            close(fd)
            return nil
        }
        descriptor = fd
        self.localFilePath = localFilePath
        self.original = original
    }

    deinit { close(descriptor) }

    func identity(at url: URL) -> GPTDownloadFileID? {
        var pinned = stat()
        var named = stat()
        guard url.isFileURL, fstat(descriptor, &pinned) == 0, lstat(url.path, &named) == 0,
              pinned.st_nlink == 1, named.st_nlink == 1, pinned.st_dev == named.st_dev,
              pinned.st_ino == named.st_ino, let current = GPTDownloadFileID(pinned),
              current == GPTDownloadFileID(named) else { return nil }
        return current
    }
}

struct GPTTextPreview {
    static let limit = 64 * 1024
    private static let extensions: Set<String> = [
        "txt", "md", "markdown", "log", "csv", "tsv", "json", "jsx", "tsx", "ts", "js",
        "html", "htm", "xml", "css", "yaml", "yml", "toml", "ini", "sql", "py", "swift",
        "sh", "c", "h", "cpp", "java", "rs", "go", "rb", "kt", "diff", "patch"
    ]
    let text: String
    let truncated: Bool
    let markdown: GPTMarkdownPreview?
    let html: GPTHTMLPreview?

    var readingRuns: [GPTMarkdownPreview.Run]? {
        if case .reading(let runs)? = html { return runs }
        return markdown?.runs
    }

    private init(text: String, truncated: Bool, url: URL) {
        self.text = text
        self.truncated = truncated
        // Format complete local downloads only, on the existing serial reader.
        let ext = url.pathExtension.lowercased()
        markdown = !truncated && ["md", "markdown"].contains(ext) ? GPTMarkdownPreview(text) : nil
        html = !truncated && ["html", "htm"].contains(ext) ? GPTHTMLPreview(text) : nil
    }

    static func supports(_ url: URL) -> Bool {
        url.isFileURL && extensions.contains(url.pathExtension.lowercased())
    }

    // Only called with a manifest-validated direct child of Documents/Downloads.
    static func read(_ url: URL, matching expected: GPTDownloadFileID? = nil) throws -> GPTTextPreview {
        let invalid = CocoaError(.fileReadCorruptFile)
        guard supports(url) else { throw invalid }
        let directory = open(url.deletingLastPathComponent().path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard directory >= 0 else { throw invalid }
        defer { close(directory) }
        let fd = openat(directory, url.lastPathComponent, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard fd >= 0 else { throw invalid }
        defer { close(fd) }
        var info = stat()
        guard fstat(fd, &info) == 0, let opened = GPTDownloadFileID(info),
              expected == nil || expected == opened else { throw invalid }
        let size = opened.size
        let count = Int(min(size, Int64(limit)))
        // FileHandle.read(upToCount:) requires iOS 13.4. Read this descriptor only,
        // tolerating short reads and interrupted syscalls without increasing the budget.
        var bytes = Data(count: count)
        if count > 0 {
            try bytes.withUnsafeMutableBytes { (buffer: UnsafeMutableRawBufferPointer) throws -> Void in
                guard let base = buffer.baseAddress else { throw invalid }
                var offset = 0
                while offset < count {
                    let n = pread(fd, base.advanced(by: offset), count - offset, off_t(offset))
                    if n == -1 && errno == EINTR { continue }
                    guard n > 0 else { throw invalid }
                    offset += n
                }
            }
        }
        guard !bytes.contains(0), fstat(fd, &info) == 0,
              GPTDownloadFileID(info) == opened else { throw invalid }
        let truncated = size > Int64(limit)
        if let text = String(data: bytes, encoding: .utf8) {
            return GPTTextPreview(text: text, truncated: truncated, url: url)
        }
        // Trim only an incomplete final scalar. Never hide invalid interior bytes.
        guard truncated else { throw invalid }
        for n in 1...3 {
            let tail = bytes.suffix(n)
            guard let lead = tail.first, (0xC2...0xF4).contains(lead) else { continue }
            let width = lead < 0xE0 ? 2 : (lead < 0xF0 ? 3 : 4)
            guard n < width, tail.dropFirst().allSatisfy({ $0 & 0xC0 == 0x80 }) else { throw invalid }
            if n > 1 {
                let second = tail[tail.startIndex + 1]
                if (lead == 0xE0 && second < 0xA0) || (lead == 0xED && second >= 0xA0)
                    || (lead == 0xF0 && second < 0x90) || (lead == 0xF4 && second >= 0x90) {
                    throw invalid
                }
            }
            if let text = String(data: bytes.dropLast(n), encoding: .utf8) {
                return GPTTextPreview(text: text, truncated: true, url: url)
            }
        }
        throw invalid
    }
}

// Main-thread state shared by the viewer and its lifecycle tests.
struct GPTPreviewSession {
    private(set) var request: UUID?
    private(set) var content: GPTTextPreview?
    private(set) var showsReading = false

    mutating func begin() {
        clear()
        request = UUID()
    }

    mutating func accept(_ result: GPTTextPreview, for token: UUID) -> Bool {
        guard token == request, content == nil else { return false }
        content = result
        showsReading = result.readingRuns != nil
        return true
    }

    mutating func toggleSource() {
        guard content?.readingRuns != nil else { return }
        showsReading.toggle()
    }

    mutating func clear() {
        request = nil
        content = nil
        showsReading = false
    }
}

// MARK: - On-demand, in-memory preview diagnostics

// This is the same entry point in Settings and the host suite. No file or URL inputs.
struct GPTPreviewSelfTest {
    struct Check {
        let name: String
        let passed: Bool
        let milliseconds: Double
    }

    let checks: [Check]
    let totalMilliseconds: Double

    var summary: String {
        let passed = checks.filter { $0.passed }.count
        func time(_ value: Double) -> String { String(format: "%.2f ms", value) }
        let heading = "通过 \(passed)/\(checks.count) · 失败 \(checks.count - passed)\n合计 \(time(totalMilliseconds))"
        let rows = checks.map {
            "\($0.passed ? "通过" : "失败") · \($0.name)\n\(time($0.milliseconds))"
        }
        return ([heading] + rows).joined(separator: "\n\n")
    }

    static func run() -> Self {
        evaluate(parseHTML: GPTHTMLPreview.init)
    }

    #if os(macOS) || os(Linux)
    // Only the host suite can substitute a parser. Inputs stay fixed in evaluate.
    static func run(parseHTML: (String) -> GPTHTMLPreview) -> Self {
        evaluate(parseHTML: parseHTML)
    }
    #endif

    private static func evaluate(parseHTML: (String) -> GPTHTMLPreview) -> Self {
        let start = DispatchTime.now()
        var checks: [Check] = []
        func elapsed(_ since: DispatchTime) -> Double {
            Double(DispatchTime.now().uptimeNanoseconds - since.uptimeNanoseconds) / 1_000_000
        }
        func check(_ name: String, _ verify: () -> Bool) {
            let before = DispatchTime.now()
            let passed = verify()
            checks.append(Check(name: name, passed: passed, milliseconds: elapsed(before)))
        }

        // Fixed Touch7 matrix samples. A failed check must not trap or skip later checks.
        check("U1 组合字符跨页") {
            let first = String(repeating: "字", count: 12_287) + "e\u{301}"
            let last = "👩🏾‍💻"
            let pages = GPTPreviewLayout(text: first + last, readingRuns: nil).pages
            return pages.count == 2 && pages[0].utf8.elementsEqual(first.utf8)
                && pages[1].utf8.elementsEqual(last.utf8)
        }
        check("T5 空白尾页") {
            let source = String(repeating: "a\n", count: 512)
            let runs = GPTMarkdownPreview(source)?.runs
            let layout = GPTPreviewLayout(text: source, readingRuns: runs)
            guard runs == nil, layout.pages.count == 2, layout.pages[1] == "\n" else { return false }
            let notice = layout.notice(page: 1, kind: "Markdown · 仅源码", sourceOnly: true, truncated: false)
            return notice.visible == "2/2 页 · 仅空白" && notice.spoken.contains("本页仅含空白字符")
                && layout.pages.joined(separator: "").utf8.elementsEqual(source.utf8)
        }
        check("M1 Markdown 样式") {
            let source = "# 标题🌿\r\n- [x] 完成\n- [ ] 待办\n> 引用\n**加粗**与`值`\n```swift\n**原样**\n```"
            let expected = "标题🌿\n☑ 完成\n☐ 待办\n│ 引用\n加粗与值\n**原样**\n"
            guard let runs = GPTMarkdownPreview(source)?.runs else { return false }
            return GPTPreviewLayout(text: source, readingRuns: runs).canRead
                && runs.map(\.text).joined() == expected
                && runs.contains { $0.style == .strong && $0.text == "加粗" }
                && runs.contains { $0.style == .code && $0.text == "**原样**\n" }
        }
        check("H1 静态 HTML 与实体") {
            let source = "<h1>报告 &amp; &#x1F33F;</h1><p>青 <strong>柠</strong> 和 <code>&lt;tag&gt;</code><br>第二行</p>"
            let expected = "报告 & 🌿\n青 柠 和 <tag>\n第二行\n"
            guard case .reading(let runs) = parseHTML(source) else { return false }
            return GPTPreviewLayout(text: source, readingRuns: runs).canRead
                && runs.map(\.text).joined() == expected
                && runs.contains { $0.style == .heading(1) && $0.text == "报告 & 🌿" }
                && runs.contains { $0.style == .inlineCode && $0.text.trimmingCharacters(in: .whitespaces) == "<tag>" }
        }
        check("H2 残缺 HTML 仅源码") {
            let source = "<p>visible prefix</p><p>open"
            guard case .unsupported = parseHTML(source) else { return false }
            let layout = GPTPreviewLayout(text: source, readingRuns: nil)
            return !layout.canRead && layout.pages.joined(separator: "") == source
        }
        check("H3 展开超限仅源码") {
            let paragraph = "<p>" + String(repeating: "x", count: 25) + "</p>"
            let source = String(repeating: paragraph, count: 256)
            guard case .reading(let runs) = parseHTML(source) else { return false }
            let layout = GPTPreviewLayout(text: source, readingRuns: runs)
            return !layout.canRead && layout.pages.count == 1 && layout.pages[0] == source
        }
        func boundary() -> String {
            String(repeating: String(repeating: "字", count: 341) + "\n", count: 32)
        }
        check("M5 32 KiB 可阅读") {
            let source = boundary()
            guard source.utf8.count == 32_768, let runs = GPTMarkdownPreview(source)?.runs else { return false }
            return GPTPreviewLayout(text: source, readingRuns: runs).canRead
                && runs.map(\.text).joined().utf8.elementsEqual(source.utf8)
        }
        check("M6 多 1 字节仅源码") {
            let source = boundary() + "x"
            let runs = GPTMarkdownPreview(source)?.runs
            let layout = GPTPreviewLayout(text: source, readingRuns: runs)
            return source.utf8.count == 32_769 && runs == nil && !layout.canRead
                && layout.pages.count == 1 && layout.pages[0].utf8.elementsEqual(source.utf8)
        }
        return Self(checks: checks, totalMilliseconds: elapsed(start))
    }
}
