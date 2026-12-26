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
        guard !source.isEmpty, source.utf8.count <= Self.maxBytes else { return nil }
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
