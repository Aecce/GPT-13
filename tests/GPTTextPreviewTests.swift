// macOS: xcrun swiftc browser/ReynardGPT/Core/GPTTextPreview.swift browser/ReynardGPT/Core/GPTMarkdownPreview.swift browser/ReynardGPT/Core/GPTHTMLPreview.swift tests/GPTTextPreviewTests.swift -o /tmp/test-preview && /tmp/test-preview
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
        precondition(html.text == literal && html.readingRuns == nil)
        let full = try read(Data(repeating: 65, count: limit))
        precondition(full.text.utf8.count == limit && !full.truncated)
        let extra = try read(Data(repeating: 65, count: limit + 1))
        precondition(extra.text.utf8.count == limit && extra.truncated)
        let clipped = GPTPreviewLayout(text: extra.text, readingRuns: extra.readingRuns)
        precondition(!clipped.canRead && clipped.pages.count == 6)
        precondition(clipped.pages.map { String($0) }.joined().utf8.elementsEqual(extra.text.utf8))
        for scalar in ["é", "中", "🌿"] {
            for n in 1..<scalar.utf8.count {
                let prefix = String(repeating: "a", count: limit - n)
                let result = try read(Data((prefix + scalar).utf8))
                precondition(result.truncated && result.text == prefix)
            }
        }
        // Exercise UTF-8 scalar-range boundaries, not just ordinary emoji/CJK.
        for scalar in ["\u{80}", "\u{7ff}", "\u{800}", "\u{D7FF}", "\u{E000}", "\u{10000}", "\u{10FFFF}"] {
            let exact = String(repeating: "a", count: limit - scalar.utf8.count) + scalar
            let complete = try read(Data(exact.utf8))
            precondition(!complete.truncated && complete.text.utf8.elementsEqual(exact.utf8))
            let clipped = try read(Data((exact + "x").utf8))
            precondition(clipped.truncated && clipped.text.utf8.elementsEqual(exact.utf8))
            for n in 1..<scalar.utf8.count {
                let prefix = String(repeating: "a", count: limit - n)
                let partial = try read(Data((prefix + scalar).utf8))
                precondition(partial.truncated && partial.text.utf8.elementsEqual(prefix.utf8))
            }
        }
        // Never silently trim an invalid UTF-8 sequence disguised as a split scalar.
        let invalidSplitScalars: [([UInt8], [UInt8])] = [
            ([0xC0], [0x80]), ([0xC1], [0xBF]), ([0xF5], [0x80, 0x80, 0x80]),
            ([0xE0, 0x9F], [0xBF]), ([0xED, 0xA0], [0x80]),
            ([0xF0, 0x8F], [0xBF, 0xBF]), ([0xF4, 0x90], [0x80, 0x80]),
            ([0xF0, 0x90, 0x41], [0x80]),
            ([0x80, 0xF0], [0x90, 0x80, 0x80])
        ]
        for (inside, outside) in invalidSplitScalars {
            let bytes = Data(repeating: 65, count: limit - inside.count) + Data(inside) + Data(outside)
            precondition(bytes.count > limit)
            try bytes.write(to: url)
            precondition((try? GPTTextPreview.read(url)) == nil, "Accepted malformed UTF-8 at preview boundary")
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
        try testHTML(in: dir)
        try testLayoutPressure(in: dir)
        testCompactNotices()
        testOfflinePreviewReport()
        testOfflinePreviewContinuation()
        print("GPTTextPreview tests passed")
    }

    private static func testOfflinePreviewReport() {
        let report = GPTPreviewSelfTest.run()
        let ids = report.checks.map { String($0.name.prefix(2)) }
        precondition(ids == ["U1", "T5", "M1", "H1", "H2", "H3", "M5", "M6"])
        for item in report.checks {
            precondition(item.passed, item.name)
            precondition(item.milliseconds.isFinite && item.milliseconds >= 0)
            precondition(report.summary.contains("通过 · " + item.name))
        }
        precondition(report.totalMilliseconds.isFinite && report.totalMilliseconds >= 0)
        precondition(report.summary.hasPrefix("通过 8/8 · 失败 0"))

        // A failure stays visible alongside later successes. Never synthesize a device result.
        let mixed = GPTPreviewSelfTest(checks: [
            .init(name: "示例甲", passed: false, milliseconds: 1),
            .init(name: "示例乙", passed: true, milliseconds: 2)
        ], totalMilliseconds: 3)
        precondition(mixed.summary.hasPrefix("通过 1/2 · 失败 1"))
        precondition(mixed.summary.contains("失败 · 示例甲") && mixed.summary.contains("通过 · 示例乙"))
        print("Offline preview core and report formatting passed (host only)")
    }

    private static func testOfflinePreviewContinuation() {
        var htmlCalls = 0
        let report = GPTPreviewSelfTest.run(parseHTML: { source in
            htmlCalls += 1
            let parsed = GPTHTMLPreview(source)
            guard htmlCalls == 1 else { return parsed }
            // Change only the heading level. All text, entities and other styles stay intact.
            guard case .reading(var runs) = parsed,
                  let index = runs.firstIndex(where: { $0.style == .heading(1) && $0.text == "报告 & 🌿" }) else {
                preconditionFailure("Missing H1 heading in the fixed preview fixture")
            }
            let heading = runs[index]
            runs[index] = .init(style: .heading(2), text: heading.text)
            return .reading(runs)
        })
        precondition(htmlCalls == 3, "H2 and H3 must still reach the parser after H1 fails")
        precondition(report.checks.map { String($0.name.prefix(2)) } == ["U1", "T5", "M1", "H1", "H2", "H3", "M5", "M6"])
        precondition(report.checks.map(\.passed) == [true, true, true, false, true, true, true, true])
        let summary = report.summary
        precondition(summary.hasPrefix("通过 7/8 · 失败 1") && summary.contains("失败 · H1 "))
        for id in ["H2", "H3", "M5", "M6"] {
            precondition(summary.contains("通过 · " + id + " "))
        }
        print("Controlled H1 style failure and four subsequent checks passed (host only)")
    }

    private static func testCompactNotices() {
        let single = GPTPreviewLayout(text: "中🍊", readingRuns: nil)
        let cases = [
            ("Markdown · 链接与图片仅显示文字 · 只读", "只读 · 链接与图片仅显示文字"),
            ("HTML 含不支持的内容 · 仅源码 · 只读", "HTML 内容不支持 · 仅源码"),
            ("HTML 超出排版限制 · 仅源码 · 只读", "HTML 排版超限 · 仅源码"),
            ("文件不可用，或不是有效的 UTF-8 文本", "文件不可用或非 UTF-8 文本")
        ]
        for (full, short) in cases {
            func visible(_ height: CGFloat, landscape: Bool = true) -> String {
                GPTPreviewLayout.displayNotice(full, landscape: landscape, fullHeight: height, limit: 80)
            }
            precondition(visible(80) == full && visible(106) == short)
            precondition(visible(106, landscape: false) == full && visible(53) == full)
            if full.hasSuffix(" · 只读") {
                let kind = String(full.dropLast(" · 只读".count))
                let notice = single.notice(page: 0, kind: kind, sourceOnly: !single.canRead, truncated: false)
                precondition(notice.visible == full && notice.spoken == full)
            }
        }
        for text in ["129/129 页 · 仅源码", "2/2 页 · 仅空白", "已截断 · 前 64 KiB · 1/6",
                     "已截断·前64KiB 129/129 仅空白", "空文件", "仅空白", "UTF-8 · 只读"] {
            precondition(GPTPreviewLayout.displayNotice(text, landscape: true, fullHeight: 106, limit: 80) == text)
        }
    }

    // Exercise the same bounded reader as the viewer. Report host-only times
    // and estimated page counts for independent TextKit checks.
    private static func testLayoutPressure(in dir: URL) throws {
        func read(_ source: String, _ ext: String) throws -> GPTTextPreview {
            let file = dir.appendingPathComponent("pressure." + ext)
            try Data(source.utf8).write(to: file)
            guard let id = GPTDownloadFileID.current(at: file) else { preconditionFailure() }
            let preview = try GPTTextPreview.read(file, matching: id)
            precondition(!preview.truncated && preview.text.utf8.elementsEqual(source.utf8))
            return preview
        }

        func checkedLayout(_ preview: GPTTextPreview) -> GPTPreviewLayout {
            let layout = GPTPreviewLayout(text: preview.text, readingRuns: preview.readingRuns)
            let joined = layout.pages.map { String($0) }.joined()
            precondition(joined.utf8.elementsEqual(preview.text.utf8))
            precondition(!layout.pages.isEmpty && layout.pages.allSatisfy {
                GPTPreviewLayout.fits(String($0)) && (preview.text.isEmpty || !$0.isEmpty)
            })
            return layout
        }

        try testSelectionRanges(read: read, checkedLayout: checkedLayout)
        try testSplitCRLF(read: read, checkedLayout: checkedLayout)

        // Exercise both long single lines and large counts of short source lines.
        for (source, pages) in [("", 1), (String(repeating: "A", count: 65536), 6),
                                (String(repeating: "a\n", count: 32768), 65),
                                (String(repeating: "\n", count: 65536), 129),
                                (String(repeating: "👩🏾‍💻", count: 4369), 1)] {
            let code = try read(source, "swift")
            precondition(code.readingRuns == nil && checkedLayout(code).pages.count == pages)
        }

        // Preserve the final LF as the sole source character on the second page.
        let ending = try read(String(repeating: "a\n", count: 512), "md")
        let endPages = checkedLayout(ending)
        precondition(endPages.pages.count == 2 && endPages.pages[1] == "\n")
        let kind = "Markdown · 仅源码"
        let six = GPTPreviewLayout(text: String(repeating: "a", count: 65536), readingRuns: nil)
        let compact = six.notice(page: 0, kind: kind, sourceOnly: true, truncated: false)
        precondition(compact.visible == "1/6 页 · 仅源码")
        precondition(compact.spoken == "第 1 页，共 6 页。Markdown · 仅源码 · 只读")
        let limited = six.notice(page: 0, kind: kind, sourceOnly: true, truncated: true)
        precondition(limited.visible == "已截断 · 前 64 KiB · 1/6" && limited.spoken.contains(kind))
        let first = endPages.notice(page: 0, kind: kind, sourceOnly: true, truncated: false)
        let last = endPages.notice(page: 1, kind: kind, sourceOnly: true, truncated: false)
        precondition(first.visible == "1/2 页 · 仅源码" && first.spoken.contains(kind + " · 只读"))
        precondition(last.visible == "2/2 页 · 仅空白" && last.spoken.contains("第 2 页，共 2 页"))
        precondition(last.spoken.contains("本页仅含空白字符") && last.spoken.contains(kind))
        let dense = GPTPreviewLayout(text: String(repeating: "\n", count: 65536), readingRuns: nil)
        let clipped = dense.notice(page: 128, kind: "UTF-8", sourceOnly: false, truncated: true)
        precondition(clipped.visible == "已截断·前64KiB 129/129 仅空白")
        precondition(clipped.spoken.contains("已截断") && clipped.spoken.contains("第 129 页，共 129 页"))
        precondition(clipped.spoken.contains("本页仅含空白字符") && clipped.spoken.contains("UTF-8 · 只读"))
        for (text, expected) in [("", "空文件"), (" \t\r\n", "仅空白"), (" a", "UTF-8 · 只读")] {
            let plain = GPTPreviewLayout(text: text, readingRuns: nil)
            let notice = plain.notice(page: 0, kind: "UTF-8", sourceOnly: false, truncated: false)
            precondition(notice.visible == expected)
        }

        let fullLine = String(repeating: "字", count: 24 * 512 - 1) + "e\u{301}"
        let unicode = try read(fullLine + "👩🏾‍💻", "txt")
        let split = checkedLayout(unicode)
        precondition(split.pages.count == 2 && split.pages[0].utf8.elementsEqual(fullLine.utf8))
        precondition(split.pages[1] == "👩🏾‍💻")
        for separator in ["\n", "\r", "\r\n", "\u{B}", "\u{C}", "\u{85}", "\u{2028}", "\u{2029}"] {
            let prefix = String(repeating: separator, count: 511)
            let value = try read(prefix + separator, "md")
            let layout = checkedLayout(value)
            precondition(!layout.canRead && layout.pages.count == 2 && String(layout.pages[1]) == separator)
            let blank = layout.notice(page: 1, kind: kind, sourceOnly: true, truncated: false)
            precondition(blank.visible == "2/2 页 · 仅空白")
        }
        let tabs = String(repeating: "\t", count: 3 * 512)
        precondition(GPTPreviewLayout.fits(tabs) && !GPTPreviewLayout.fits(tabs + "x"))

        // Static HTML preserves preformatted text. The parser and the pager
        // must agree on the last readable row, including Windows line endings.
        for separator in ["\n", "\r", "\r\n"] {
            let row = "中e\u{301}🌿" + separator
            let body = String(repeating: row, count: 511)
            let valid = try read("<pre>\(body)</pre>", "html")
            guard let runs = valid.readingRuns else { preconditionFailure("Lost preformatted HTML at 512 rows") }
            precondition(checkedLayout(valid).canRead)
            precondition(runs.map(\.text).joined().utf8.elementsEqual(body.utf8))

            let over = try read("<pre>\(body)\(row)</pre>", "html")
            guard case .overBudget? = over.html else { preconditionFailure("Missed HTML row limit") }
            let fallback = checkedLayout(over)
            precondition(!fallback.canRead && fallback.pages.count == 2)
            precondition(fallback.pages[1].utf8.elementsEqual((separator + "</pre>").utf8))
        }

        // Both fixtures alternate styles. HTML also uses exactly 512 tags.
        let cases = [
            ("md", String(repeating: "a`x`", count: 384), String(repeating: "ax", count: 384)),
            ("html", String(repeating: "<h1>x<br>y<br>z</h1>", count: 128),
             String(repeating: "x\ny\nz\n", count: 128))
        ]
        for (ext, source, visible) in cases {
            let full = try read(source, ext)
            guard let runs = full.readingRuns else { preconditionFailure("Missing boundary preview") }
            precondition(checkedLayout(full).canRead)
            precondition(runs.count == 768 && runs.map(\.text).joined() == visible)
            let overflow = try read(ext == "md" ? source + "a" : "a" + source, ext)
            precondition(overflow.readingRuns == nil)
            if ext == "html" {
                guard case .overBudget? = overflow.html else { preconditionFailure("Expected run limit") }
            }
        }

        // Each heading/paragraph break also consumes space in the rendered form.
        let paragraph = "<p>" + String(repeating: "x", count: 25) + "</p>"
        let expanded = try read(String(repeating: paragraph, count: 256), "html")
        let fallback = checkedLayout(expanded)
        precondition(expanded.readingRuns != nil && fallback.pages.count == 1 && !fallback.canRead)

        // Source line count, styled fragments and output bytes are different budgets.
        // Keep the original source available even when reading mode falls back.
        let bullets = "- " + String(repeating: "x", count: 125) + "\n"
        let separators = String(repeating: "a\u{2028}", count: 511) + "\n"
        let incomplete = String(repeating: "[](", count: 681) + "**\n"
        for (kind, line, count) in [("bullets", bullets, 256), ("separators", separators, 16),
                                    ("incomplete links", incomplete, 16)] {
            let source = String(repeating: line, count: count)
            let start = ProcessInfo.processInfo.systemUptime
            let result = try read(source, "md")
            let elapsed = ProcessInfo.processInfo.systemUptime - start
            let layout = checkedLayout(result)
            precondition(result.markdown == nil && !layout.canRead && layout.pages.count > 1)
            print("Host fixture \(kind): input=\(source.utf8.count) source pages=\(layout.pages.count)",
                  "file+read(s)=\(elapsed)")
        }
    }

    private static func testSplitCRLF(
        read: (String, String) throws -> GPTTextPreview,
        checkedLayout: (GPTTextPreview) -> GPTPreviewLayout
    ) throws {
        // One break left. Entities keep the source on one page while an inline tag splits CRLF.
        let prefix = String(repeating: "x\r\n", count: 510)
        let cases: [(String, String, GPTMarkdownPreview.Style)] = [
            ("x", "&#10;", .code), ("中e\u{301}👩🏾‍💻", "<b>&#10;</b>", .strong)
        ]
        for (marker, tail, style) in cases {
            let file = try read("<pre>\(prefix)\(marker)&#13;<code>\(tail)</code></pre>", "html")
            guard let runs = file.readingRuns, runs.count == 2 else { preconditionFailure("Lost split CRLF") }
            precondition(runs[0].style == .code && runs[0].text.utf8.elementsEqual((prefix + marker + "\r").utf8))
            precondition(runs[1].style == style && runs[1].text == "\n")
            let layout = checkedLayout(file)
            precondition(layout.pages.count == 1 && layout.canRead)
        }

        // Check the display budget independently, even when the parser rejects the extra break.
        for (tail, decoded) in [("字&#10;", "字\n"), ("&#13;", "\r"), ("&#10;&#10;", "\n\n")] {
            let file = try read("<pre>\(prefix)x&#13;<code>\(tail)</code></pre>", "html")
            guard case .overBudget? = file.html else { preconditionFailure("Missed separate breaks") }
            let fallback = checkedLayout(file)
            precondition(fallback.pages.count == 1 && !fallback.canRead)
            let runs: [GPTMarkdownPreview.Run] = [
                .init(style: .code, text: prefix + "x\r"), .init(style: .code, text: decoded)
            ]
            precondition(!GPTPreviewLayout(text: file.text, readingRuns: runs).canRead)
        }

        // Literal CR and LF have markup between them in source. That extra source page still wins.
        let raw = try read("<pre>\(prefix)x\r<code>\n</code></pre>", "html")
        precondition(raw.readingRuns?.map(\.text).joined() == prefix + "x\r\n")
        let paged = checkedLayout(raw)
        precondition(!paged.canRead && paged.pages.count == 2 && paged.pages[1] == "\n</code></pre>")
    }

    private static func testSelectionRanges(
        read: (String, String) throws -> GPTTextPreview,
        checkedLayout: (GPTTextPreview) -> GPTPreviewLayout
    ) throws {
        // NSText APIs use UTF-16 ranges. Check exact source bytes, including a
        // decomposed accent, across page boundaries and style changes. UIKit
        // selection handles and focus still need a separate interaction test.
        func checkSpan(_ text: String, after prefix: String, matches value: String) {
            let selection = NSRange(location: prefix.utf16.count, length: value.utf16.count)
            guard let span = Range(selection, in: text) else { preconditionFailure("Invalid text range") }
            precondition(text[..<span.lowerBound].utf8.elementsEqual(prefix.utf8))
            precondition(text[span].utf8.elementsEqual(value.utf8))
            precondition((text as NSString).substring(with: selection).utf8.elementsEqual(value.utf8))
        }
        let marker = "中e\u{301}🍊"
        let lead = "👩🏾‍💻 "
        let pagePrefix = String(repeating: "a", count: 24 * 512 - marker.count)
        let paged = try read(pagePrefix + marker + lead + "尾", "txt")
        let plainPages = checkedLayout(paged)
        precondition(plainPages.pages.count == 2 && !plainPages.canRead)
        for index in [0, 1, 0] {
            let page = String(plainPages.pages[index])
            checkSpan(page, after: index == 0 ? pagePrefix : lead, matches: index == 0 ? marker : "尾")
            let info = plainPages.notice(page: index, kind: "UTF-8", sourceOnly: false, truncated: false)
            precondition(info.visible == "\(index + 1)/2 页 · 只读")
            precondition(info.spoken == "第 \(index + 1) 页，共 2 页。UTF-8 · 只读")
        }

        let formats = [
            ("md", "## ", "**中**`e\u{301}`🍊", ""),
            ("html", "<p>", "<strong>中</strong><code>e&#769;</code>&#x1F34A;", "</p>")
        ]
        for (ext, opening, marked, closing) in formats {
            let source = opening + lead + marked + closing
            let result = try read(source, ext)
            let layout = checkedLayout(result)
            precondition(layout.canRead && layout.pages.count == 1)
            var session = GPTPreviewSession()
            session.begin()
            guard let token = session.request else { preconditionFailure() }
            precondition(session.accept(result, for: token))
            for _ in 0..<2 {
                guard session.showsReading, let runs = session.content?.readingRuns else {
                    preconditionFailure("Reading mode lost its content")
                }
                precondition(runs.contains { $0.style == .strong } && runs.contains { $0.style == .inlineCode })
                checkSpan(runs.map(\.text).joined(), after: lead, matches: marker)
                session.toggleSource()
                precondition(!session.showsReading && session.request == token)
                precondition(session.content?.text.utf8.elementsEqual(source.utf8) == true)
                checkSpan(String(layout.pages[0]), after: opening + lead, matches: marked)
                session.toggleSource()
            }
            session.clear()
            precondition(!session.accept(result, for: token))
        }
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
        precondition(GPTPreviewLayout(text: fits.text, readingRuns: fits.readingRuns).canRead)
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
        precondition(session.showsReading)
        session.toggleSource()
        precondition(!session.showsReading && session.content?.text == sample)
        session.toggleSource()
        precondition(session.showsReading)
        session.clear()
        precondition(session.content == nil && session.request == nil && !session.showsReading)
        precondition(!session.accept(rendered, for: current))
        for _ in 0..<1_000 {
            session.begin()
            let reading = session.request!
            session.clear()
            precondition(!session.accept(fits, for: reading))
        }
        print("Markdown and preview lifecycle tests passed")
    }

    private static func testHTML(in directory: URL) throws {
        let url = directory.appendingPathComponent("静态文档 👩🏾‍💻.HtMl")
        func readHTML(_ source: String, at target: URL? = nil) throws -> GPTTextPreview {
            let file = target ?? url
            try Data(source.utf8).write(to: file)
            return try GPTTextPreview.read(file)
        }
        let document = """
        <!doctype html><html><head><meta charset="UTF-8"></head><body>
        <H1>报告 &amp; &#x1F33F;</H1>
        <p>青 <strong>柠</strong> 和 <code>&lt;tag&gt;</code><br>第二行</p>
        <ul><li>甲</li><li>乙</li></ul><ol><li>one</li><li>two</li></ol>
        <blockquote>引用</blockquote><pre><code>  a &lt; b
          c &gt; d</code></pre></body></html>
        """
        let result = try readHTML(document)
        guard let runs = result.readingRuns else { preconditionFailure("Missing static HTML") }
        let expected = "报告 & 🌿\n青 柠 和 <tag>\n第二行\n• 甲\n• 乙\n1. one\n2. two\n引用\n  a < b\n  c > d\n"
        precondition(runs.map(\.text).joined() == expected)
        precondition(runs.contains { $0.style == .heading(1) && $0.text == "报告 & 🌿" })
        precondition(runs.contains { $0.style == .code && $0.text.hasPrefix("  a") })
        precondition(runs.contains { $0.style == .quote && $0.text == "引用" })
        precondition(result.markdown == nil && result.text == document)
        let fragment = "<p>&lt;script&gt;&amp;lt;&#39;&quot;&nbsp;&#20013; https://example.invalid</p>"
        let short = try readHTML(fragment, at: directory.appendingPathComponent("fragment.htm"))
        precondition(short.readingRuns?.map(\.text).joined() == "<script>&lt;'\"\u{a0}中 https://example.invalid\n")
        let mixed = String(repeating: "e\u{301}你好👩🏾‍💻", count: 80)
        let unicode = try readHTML("<p>\(mixed)</p>")
        guard let text = unicode.readingRuns?.map(\.text).joined() else { preconditionFailure() }
        precondition(text.utf8.elementsEqual((mixed + "\n").utf8))

        for attack in [
            "<script>alert(1)</script>", "<STYLE>@import 'x'</STYLE>", "<p onclick='x'>a</p>",
            "<img src=\"data:text/html,hi\">", "<a href='file:///private/x'>x</a>",
            "<a href='javascript:void(0)'>x</a>", "<svg onload='x'/>", "<iframe src='https://example.invalid'>",
            "<meta http-equiv='refresh' content='0'>", "<!-- <p> -->", "<p><b>bad</p></b>",
            "<p>open", "<li>orphan</li>", "<p><div>x</div></p>", "<p>broken<", "<p>&#0;</p>",
            "<p>&#xD800;</p>", "<p>&#x110000;</p>", "<p>&#x202e;</p>", "<p>&unknown;</p>", "<p>&</p>"
        ] {
            let source = "<p>visible prefix</p>" + attack
            let rejected = try readHTML(source)
            guard case .unsupported? = rejected.html else { preconditionFailure("Unsupported input accepted") }
            precondition(rejected.readingRuns == nil && rejected.text == source)
        }
        for large in [
            String(repeating: "<div>", count: 13) + "x" + String(repeating: "</div>", count: 13),
            String(repeating: "<p>a</p>", count: 257),
            "<pre>" + String(repeating: "🌿", count: 513) + "</pre>",
            "<pre>" + String(repeating: "\n", count: 512) + "x</pre>",
            "<p>" + String(repeating: " ", count: 32 * 1024) + "</p>"
        ] {
            let largeFile = try readHTML(large)
            guard case .overBudget? = largeFile.html else { preconditionFailure("Missing budget fallback") }
            precondition(largeFile.text == large && !largeFile.truncated && largeFile.readingRuns == nil)
        }
        let atCap = "<p>x</p>" + String(repeating: " ", count: GPTTextPreview.limit - 8)
        let capped = try readHTML(atCap + "<script>hidden</script>")
        precondition(capped.text == atCap && capped.truncated && capped.readingRuns == nil)
        let plain = try readHTML(document, at: directory.appendingPathComponent("report.html.txt"))
        precondition(plain.readingRuns == nil && plain.text == document)
        precondition(!GPTTextPreview.supports(URL(string: "https://example.invalid/report.html")!))
        let symlink = directory.appendingPathComponent("linked.html")
        try FileManager.default.createSymbolicLink(at: symlink, withDestinationURL: url)
        precondition((try? GPTTextPreview.read(symlink)) == nil)
        var session = GPTPreviewSession()
        session.begin()
        let token = session.request!
        precondition(session.accept(result, for: token) && session.showsReading)
        session.toggleSource()
        precondition(session.content?.text == document && !session.showsReading)
        session.clear()
        session.begin()
        let next = session.request!
        precondition(!session.accept(result, for: token))
        precondition(session.accept(capped, for: next))
        session.toggleSource()
        precondition(!session.showsReading)
        session.clear()
        precondition(session.content == nil && !session.accept(result, for: next))
        print("Static HTML, inert source fallback and lifecycle tests passed")
    }
}
