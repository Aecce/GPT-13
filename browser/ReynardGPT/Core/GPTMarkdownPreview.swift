import Foundation

/// A small, non-recursive display grammar. No URL, HTML or attachment attributes.
struct GPTMarkdownPreview {
    enum Style: Hashable {
        case body, heading(Int), quote, strong, inlineCode, code
    }

    struct Run {
        let style: Style
        let text: String
    }

    static let maxBytes = 32 * 1024
    static let maxLines = 512
    static let maxLineBytes = 2048
    static let maxRuns = 768

    // Preserve simple links and image syntax verbatim, including the destination.
    // Only the two captured inline styles remove delimiters.
    private static let inline = try? NSRegularExpression(
        pattern: #"(?i)!?\[[^\[\]]*\]\([^)]*\)|https?://\S+|`([^`]+)`|\*\*([^*]+)\*\*"#
    )

    private(set) var runs: [Run] = []

    init?(_ source: String) {
        // Large display-only documents go straight to source paging, before
        // normalization, splitting or any per-line regular expression work.
        guard !source.isEmpty, source.utf8.count <= Self.maxBytes,
              GPTPreviewLayout.fits(source) else { return nil }
        let normalized = source.replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
        let lines = normalized.split(separator: "\n", maxSplits: Self.maxLines,
                                     omittingEmptySubsequences: false)
        guard lines.count <= Self.maxLines else { return nil }

        var fence: String?
        for (index, raw) in lines.enumerated() {
            guard raw.utf8.count <= Self.maxLineBytes else { return nil }
            let line = String(raw)
            let ending = index + 1 < lines.count ? "\n" : ""
            if let delimiter = fence {
                let trimmed = line.trimmingCharacters(in: .whitespaces)
                if trimmed.hasPrefix(delimiter), trimmed.allSatisfy({ $0 == delimiter.first }) {
                    fence = nil
                    if !append(ending, as: .body) { return nil }
                } else if !append(line + ending, as: .code) {
                    return nil
                }
            } else if line.hasPrefix("```") || line.hasPrefix("~~~") {
                let marker = line.prefix { $0 == line.first }
                fence = String(marker)
            } else {
                let (prefix, content, style) = Self.block(line)
                guard append(prefix, as: style),
                      appendInline(content, style: style),
                      append(ending, as: style) else { return nil }
            }
        }
        guard fence == nil, !runs.isEmpty else { return nil }
    }

    private static func block(_ line: String) -> (String, String, Style) {
        let hashes = line.prefix { $0 == "#" }.count
        if (1...6).contains(hashes), line.dropFirst(hashes).first == " " {
            return ("", String(line.dropFirst(hashes + 1)), .heading(hashes))
        }
        if line.hasPrefix("> ") { return ("│ ", String(line.dropFirst(2)), .quote) }
        if line.hasPrefix("- ") || line.hasPrefix("* ") || line.hasPrefix("+ ") {
            let rest = line.dropFirst(2)
            switch rest.prefix(4) {
            case "[x] ", "[X] ": return ("☑ ", String(rest.dropFirst(4)), .body)
            case "[ ] ": return ("☐ ", String(rest.dropFirst(4)), .body)
            default: return ("• ", String(rest), .body)
            }
        }
        return ("", line, .body)
    }

    private mutating func appendInline(_ line: String, style: Style) -> Bool {
        guard line.contains("`") || line.contains("**") else { return append(line, as: style) }
        guard let regex = Self.inline else { return false }
        let text = line as NSString
        var start = 0
        let range = NSRange(location: 0, length: text.length)
        for match in regex.matches(in: line, range: range) {
            let literal = NSRange(location: start, length: match.range.location - start)
            guard append(text.substring(with: literal), as: style) else { return false }
            if match.range(at: 1).location != NSNotFound {
                guard append(text.substring(with: match.range(at: 1)), as: .inlineCode) else { return false }
            } else if match.range(at: 2).location != NSNotFound {
                guard append(text.substring(with: match.range(at: 2)), as: .strong) else { return false }
            } else {
                guard append(text.substring(with: match.range), as: style) else { return false }
            }
            start = NSMaxRange(match.range)
        }
        return append(text.substring(from: start), as: style)
    }

    private mutating func append(_ text: String, as style: Style) -> Bool {
        guard !text.isEmpty else { return true }
        guard runs.count < Self.maxRuns else { return false }
        runs.append(Run(style: style, text: text))
        return true
    }
}

// Estimate the display cost of hard breaks and long lines before TextKit
// layout. Actual line counts vary with font and width. Keep source slices
// on Character boundaries, including CRLF, combining marks and ZWJ sequences.
struct GPTPreviewLayout {
    private struct Budget {
        // A fixed estimate keeps page boundaries stable across rotations.
        static let columns = 24
        var rows = 1
        var column = 0

        mutating func consume(_ character: Character) -> Bool {
            if character.isNewline {
                rows += 1
                column = 0
            } else {
                let width = character == "\t" ? 8 : 1
                if column + width > Self.columns {
                    rows += 1
                    column = 0
                }
                column += width
            }
            return rows <= GPTMarkdownPreview.maxLines
        }
    }

    static func fits(_ text: String) -> Bool {
        var budget = Budget()
        return text.allSatisfy { budget.consume($0) }
    }

    let pages: [Substring]
    let canRead: Bool
    private let blankPages: [Bool]

    init(text: String, readingRuns: [GPTMarkdownPreview.Run]?) {
        var slices: [Substring] = []
        var start = text.startIndex
        var budget = Budget()
        for index in text.indices {
            let character = text[index]
            if !budget.consume(character) {
                slices.append(text[start..<index])
                start = index
                budget = Budget()
                _ = budget.consume(character)
            }
        }
        slices.append(text[start...])
        pages = slices
        // Classify on the serial reader, never rescan the text on a page tap.
        blankPages = slices.map { page in
            !page.isEmpty && page.allSatisfy { $0.isWhitespace }
        }
        // Never style part of a document. HTML can add breaks during parsing.
        if slices.count == 1, let runs = readingRuns {
            var output = Budget()
            var previousWasCR = false
            canRead = runs.allSatisfy { run in
                // CRLF is already one Character inside a run. Count it once across styles too.
                guard let last = run.text.utf8.last else { return true }
                let splitCRLF = previousWasCR && run.text.utf8.first == 10
                previousWasCR = last == 13
                return run.text.dropFirst(splitCRLF ? 1 : 0).allSatisfy { output.consume($0) }
            }
        } else {
            canRead = false
        }
    }

    // Only these single-page captions have shorter forms. Never shorten page or truncation notices.
    static func displayNotice(_ full: String, landscape: Bool, fullHeight: CGFloat, limit: CGFloat) -> String {
        guard landscape, fullHeight > limit else { return full }
        switch full {
        case "Markdown · 链接与图片仅显示文字 · 只读": return "只读 · 链接与图片仅显示文字"
        case "HTML 含不支持的内容 · 仅源码 · 只读": return "HTML 内容不支持 · 仅源码"
        case "HTML 超出排版限制 · 仅源码 · 只读": return "HTML 排版超限 · 仅源码"
        case "文件不可用，或不是有效的 UTF-8 文本": return "文件不可用或非 UTF-8 文本"
        default: return full
        }
    }

    // Status stays outside the selectable source, even for a page of line breaks.
    func notice(page: Int, kind: String, sourceOnly: Bool, truncated: Bool)
        -> (visible: String, spoken: String) {
        if pages[page].isEmpty { return ("空文件", "空文件") }
        let paged = pages.count > 1
        let position = "\(page + 1)/\(pages.count)"
        let warning = truncated ? "已截断，仅显示前 64 KiB 内的完整 UTF-8 文本。" : ""
        let progress = paged ? "第 \(page + 1) 页，共 \(pages.count) 页。" : ""
        let blank = blankPages[page]
        let detail = blank ? "本页仅含空白字符。" : ""
        let spoken = "\(warning)\(progress)\(detail)\(kind) · 只读"
        if truncated {
            if blank {
                let counter = paged ? "\(position) " : ""
                return ("已截断·前64KiB \(counter)仅空白", spoken)
            }
            return ("已截断 · 前 64 KiB" + (paged ? " · \(position)" : ""), spoken)
        }
        if paged {
            let mode = blank ? "仅空白" : (sourceOnly ? "仅源码" : "只读")
            return ("\(position) 页 · \(mode)", spoken)
        }
        return (blank ? "仅空白" : "\(kind) · 只读", spoken)
    }
}
