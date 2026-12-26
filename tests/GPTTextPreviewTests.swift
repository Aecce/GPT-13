// macOS: xcrun swiftc browser/ReynardGPT/Core/GPTTextPreview.swift browser/ReynardGPT/Core/GPTMarkdownPreview.swift tests/GPTTextPreviewTests.swift -o /tmp/test-preview && /tmp/test-preview
import Foundation

@main
enum GPTTextPreviewTests {
    static func main() throws {
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: dir, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: dir) }
        let url = dir.appendingPathComponent("test.HTML")
        func read(_ bytes: Data) throws -> GPTTextPreview {
            try bytes.write(to: url)
            return try GPTTextPreview.read(url)
        }
        let limit = 65536
        precondition(GPTTextPreview.limit == limit)
        let empty = try read(Data())
        precondition(empty.text.isEmpty && !empty.truncated)
        let literal = "<script>alert(1)</script>"
        let html = try read(Data(literal.utf8))
        precondition(html.text == literal && html.markdown == nil)
        let full = try read(Data(repeating: 65, count: limit))
        precondition(full.text.utf8.count == limit && !full.truncated)
        let extra = try read(Data(repeating: 65, count: limit + 1))
        precondition(extra.text.utf8.count == limit && extra.truncated)
        for scalar in ["é", "中", "🌿"] {
            for n in 1..<scalar.utf8.count {
                let prefix = String(repeating: "a", count: limit - n)
                let result = try read(Data((prefix + scalar).utf8))
                precondition(result.truncated && result.text == prefix)
            }
        }
        for bad in [Data([0]), Data([0xF0]), Data([0xFF]) + Data(repeating: 65, count: limit),
                    Data(repeating: 65, count: limit - 2) + Data([0xED, 0xA0, 0x80])] {
            try bad.write(to: url)
            precondition((try? GPTTextPreview.read(url)) == nil)
        }
        let link = dir.appendingPathComponent("link.txt")
        try fm.createSymbolicLink(at: link, withDestinationURL: url)
        try Data("ok".utf8).write(to: url)
        precondition((try? GPTTextPreview.read(link)) == nil)
        precondition(!GPTTextPreview.supports(URL(string: "https://example.org/x.txt")!))
        precondition(!GPTTextPreview.supports(dir.appendingPathComponent("test.pdf")))
        try testMarkdown(in: dir)
        print("GPTTextPreview tests passed")
    }

    private static func testMarkdown(in dir: URL) throws {
        let file = dir.appendingPathComponent("notes.MARKDOWN")
        func readMarkdown(_ text: String) throws -> GPTTextPreview {
            try Data(text.utf8).write(to: file)
            return try GPTTextPreview.read(file)
        }
        let sample = "# 标题🌿\r\n- [x] 完成\n- [ ] 待办\n> 引用\n**加粗**与`值`\n```swift\n**原样**\n```"
        let rendered = try readMarkdown(sample)
        guard let document = rendered.markdown else { preconditionFailure("Missing Markdown") }
        let visible = document.runs.map(\.text).joined()
        precondition(visible == "标题🌿\n☑ 完成\n☐ 待办\n│ 引用\n加粗与值\n**原样**\n")
        precondition(document.runs.contains { $0.style == .heading(1) && $0.text == "标题🌿" })
        precondition(document.runs.contains { $0.style == .code && $0.text == "**原样**\n" })
        precondition(document.runs.contains { $0.style == .inlineCode && $0.text == "值" })
        precondition(document.runs.contains { $0.style == .strong && $0.text == "加粗" })
        precondition(rendered.text == sample)

        let links = "[看](javascript:alert(1)) ![图](https://example.invalid/**raw**) [本地](file:///private/x)\n<script>alert(1)</script>"
        let inert = try readMarkdown(links)
        precondition(inert.markdown?.runs.map(\.text).joined() == links)
        // ICU ranges are UTF-16. Check exact bytes across combining marks and a ZWJ emoji.
        let mixed = "e\u{301}👩🏾‍💻"
        let result = try readMarkdown(mixed + " **中文** " + mixed)
        guard let styled = result.markdown else { preconditionFailure("Missing Unicode Markdown") }
        let expected = mixed + " 中文 " + mixed
        precondition(styled.runs.map(\.text).joined().utf8.elementsEqual(expected.utf8))
        precondition(styled.runs.contains { $0.style == .strong && $0.text == "中文" })
        let hostile = "![**外部**](data:text/html,<script>alert(1)</script>)\n<iframe src=\"file:///private/x\"></iframe>"
        let literal = try readMarkdown(hostile)
        precondition(literal.markdown?.runs.map(\.text).joined() == hostile)
        precondition(literal.markdown?.runs.allSatisfy { $0.style == .body } == true)
        let odd = try readMarkdown("**unclosed\n`open\n[标签](bad")
        precondition(odd.markdown?.runs.map(\.text).joined() == odd.text)
        let fence = try readMarkdown("~~~\nnot closed")
        precondition(fence.markdown == nil)
        let chinese = String(repeating: "你好👩🏾‍💻", count: 70)
        let long = try readMarkdown("## " + chinese + " **尾**")
        precondition(long.markdown?.runs.map(\.text).joined() == chinese + " 尾")
        let boundary = String(repeating: String(repeating: "字", count: 341) + "\n", count: 32)
        precondition(boundary.utf8.count == GPTMarkdownPreview.maxBytes)
        let fits = try readMarkdown(boundary)
        precondition(fits.markdown != nil)
        for source in [boundary + "x", String(repeating: "😃", count: 513),
                       String(repeating: "\n", count: 512), String(repeating: "`x`\n", count: 400)] {
            let fallback = try readMarkdown(source)
            precondition(fallback.markdown == nil && !fallback.truncated && fallback.text == source)
        }
        let huge = try readMarkdown(String(repeating: "🌿", count: 20_000))
        precondition(huge.markdown == nil && huge.truncated && huge.text.utf8.count == GPTTextPreview.limit)

        var session = GPTPreviewSession()
        session.begin()
        let stale = session.request!
        session.begin()
        let current = session.request!
        precondition(!session.accept(fits, for: stale))
        precondition(session.accept(rendered, for: current))
        precondition(session.showsMarkdown)
        session.toggleSource()
        precondition(!session.showsMarkdown && session.content?.text == sample)
        session.toggleSource()
        precondition(session.showsMarkdown)
        session.clear()
        precondition(session.content == nil && session.request == nil && !session.showsMarkdown)
        precondition(!session.accept(rendered, for: current))
        for _ in 0..<1_000 {
            session.begin()
            let reading = session.request!
            session.clear()
            precondition(!session.accept(fits, for: reading))
        }
        print("Markdown and preview lifecycle tests passed")
    }
}
