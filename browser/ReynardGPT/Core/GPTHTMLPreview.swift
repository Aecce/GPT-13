import Foundation

/// A text-only grammar for downloaded snippets. No browser, HTML importer, DOM or URL handling.
/// Never partially render an unsupported document. Decoded text never re-enters the scanner.
enum GPTHTMLPreview {
    case reading([GPTMarkdownPreview.Run])
    case unsupported
    case overBudget

    init(_ source: String) {
        guard source.utf8.count <= GPTMarkdownPreview.maxBytes else {
            self = .overBudget
            return
        }
        do {
            var parser = Parser()
            try parser.parse(source)
            self = .reading(parser.runs)
        } catch Failure.budget {
            self = .overBudget
        } catch {
            self = .unsupported
        }
    }

    private enum Failure: Error { case unsupported, budget }

    private struct Parser {
        typealias Style = GPTMarkdownPreview.Style
        struct Frame {
            let tag: String
            var count = 0
        }

        static let blocks: Set<String> = [
            "html", "head", "title", "body", "main", "article", "section", "div", "p",
            "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "pre"
        ]
        static let inline: Set<String> = ["strong", "b", "code", "span"]
        var stack: [Frame] = []
        var runs: [GPTMarkdownPreview.Run] = []
        var tagCount = 0
        var lineBytes = 0
        var lines = 1
        var outputBytes = 0
        var pendingSpace = false
        var hasText = false

        mutating func parse(_ source: String) throws {
            // The delimiters are single ASCII bytes. No rescanning or recursive descent.
            let bytes = Array(source.utf8)
            var i = 0
            var buffer: [UInt8] = []
            while i < bytes.count {
                switch bytes[i] {
                case 60: // <
                    try flush(buffer)
                    buffer.removeAll(keepingCapacity: true)
                    guard let end = bytes[(i + 1)...].prefix(96).firstIndex(of: 62) else {
                        throw Failure.unsupported
                    }
                    let tag = bytes[(i + 1)..<end]
                    guard tag.allSatisfy({ $0 >= 32 && $0 < 127 }) else { throw Failure.unsupported }
                    try consume(String(decoding: tag, as: UTF8.self).lowercased())
                    i = end + 1
                case 38: // &
                    guard let end = bytes[(i + 1)...].prefix(12).firstIndex(of: 59) else {
                        throw Failure.unsupported
                    }
                    let name = String(decoding: bytes[(i + 1)..<end], as: UTF8.self)
                    let decoded = try Self.entity(name)
                    buffer.append(contentsOf: decoded.utf8)
                    i = end + 1
                default:
                    buffer.append(bytes[i])
                    i += 1
                }
            }
            try flush(buffer)
            guard stack.isEmpty, hasText, tagCount > 0 else { throw Failure.unsupported }
        }

        static func entity(_ name: String) throws -> String {
            switch name {
            case "lt": return "<"
            case "gt": return ">"
            case "amp": return "&"
            case "quot": return "\""
            case "apos": return "'"
            case "nbsp": return "\u{00a0}"
            default:
                let hex = name.hasPrefix("#x") || name.hasPrefix("#X")
                let digits = name.dropFirst(hex ? 2 : 1)
                guard name.hasPrefix("#"), !digits.isEmpty,
                      digits.allSatisfy({ $0.isASCII && $0.isHexDigit }),
                      let value = UInt32(digits, radix: hex ? 16 : 10),
                      let scalar = Unicode.Scalar(value) else { throw Failure.unsupported }
                return String(scalar)
            }
        }

        mutating func consume(_ token: String) throws {
            tagCount += 1
            guard tagCount <= 512 else { throw Failure.budget }
            if token == "!doctype html", tagCount == 1, !hasText { return }
            let parent = stack.last?.tag
            if token == "meta charset=\"utf-8\"", parent == "head" { return }
            if token.hasPrefix("/") {
                let name = String(token.dropFirst())
                guard parent == name else { throw Failure.unsupported }
                stack.removeLast()
                if Self.blocks.contains(name) { try lineBreak() }
                return
            }
            if parent == "head" && token != "title" { throw Failure.unsupported }
            if parent == "title" { throw Failure.unsupported }
            let list = parent == "ul" || parent == "ol"
            guard list == (token == "li") else { throw Failure.unsupported }
            if ["br", "br/", "br /"].contains(token) {
                try lineBreak(force: true)
                return
            }
            let block = Self.blocks.contains(token)
            guard block || Self.inline.contains(token) else { throw Failure.unsupported }
            guard stack.count < 12 else { throw Failure.budget }
            if let parent {
                if block && (Self.inline.contains(parent) || parent == "pre" || parent == "p"
                             || Self.heading(parent) != nil) { throw Failure.unsupported }
                if parent == "pre" && token != "code" { throw Failure.unsupported }
            }
            if block { try lineBreak() }
            if token == "li" {
                let index = stack.count - 1 // list parent required above
                stack[index].count += 1
                let marker = parent == "ol" ? "\(stack[index].count). " : "• "
                try emit(marker, .body)
            }
            stack.append(Frame(tag: token))
        }

        static func heading(_ name: String) -> Int? {
            if name == "title" { return 1 }
            guard name.count == 2, name.hasPrefix("h") else { return nil }
            return Int(name.dropFirst())
        }

        var style: Style {
            for frame in stack.reversed() {
                switch frame.tag {
                case "pre": return .code
                case "code": return stack.contains(where: { $0.tag == "pre" }) ? .code : .inlineCode
                case "strong", "b": return .strong
                case "blockquote": return .quote
                default:
                    if let level = Self.heading(frame.tag) { return .heading(level) }
                }
            }
            return .body
        }

        mutating func flush(_ bytes: [UInt8]) throws {
            guard !bytes.isEmpty else { return }
            let literal = String(decoding: bytes, as: UTF8.self)
            let pre = stack.contains { $0.tag == "pre" }
            var text = ""
            for scalar in literal.unicodeScalars {
                let value = scalar.value
                if value == 32 || value == 9 || value == 10 || value == 13 {
                    if pre {
                        text.unicodeScalars.append(scalar)
                    } else {
                        pendingSpace = lineBytes > 0 || !text.isEmpty
                    }
                    continue
                }
                guard value >= 32, !(127...159).contains(value),
                      !(0x202A...0x202E).contains(value), !(0x2066...0x2069).contains(value),
                      !(0x2028...0x2029).contains(value) else { throw Failure.unsupported }
                if pendingSpace { text.append(" "); pendingSpace = false }
                text.unicodeScalars.append(scalar)
                hasText = true
            }
            guard !text.isEmpty else { return }
            if let parent = stack.last?.tag, ["ul", "ol", "head"].contains(parent) {
                throw Failure.unsupported
            }
            let textStyle = style
            try emit(text, textStyle)
        }

        mutating func lineBreak(force: Bool = false) throws {
            pendingSpace = false
            if force || lineBytes > 0 { try emit("\n", .body) }
        }

        mutating func emit(_ text: String, _ style: Style) throws {
            guard runs.count < GPTMarkdownPreview.maxRuns else { throw Failure.budget }
            outputBytes += text.utf8.count
            guard outputBytes <= GPTMarkdownPreview.maxBytes else { throw Failure.budget }
            // Count CRLF as one break just as the pager does. Preserve both bytes in <pre>.
            var previousWasCR = false
            for byte in text.utf8 {
                if byte == 10 || byte == 13 {
                    lineBytes = 0
                    if !(byte == 10 && previousWasCR) { lines += 1 }
                } else {
                    lineBytes += 1
                }
                previousWasCR = byte == 13
                guard lineBytes <= GPTMarkdownPreview.maxLineBytes,
                      lines <= GPTMarkdownPreview.maxLines else { throw Failure.budget }
            }
            runs.append(.init(style: style, text: text))
        }
    }
}
