import XCTest

final class ChineseCompositionCaretTests: XCTestCase {
    private let diagnosticPage = """
    <!doctype html>
    <html lang="zh-CN">
    <head>
      <meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
      <style>
        * { box-sizing: border-box; }
        html, body { margin: 0; width: 100%; height: 100%; background: #f7f7f8; }
        body { font: 17px -apple-system, sans-serif; }
        #composer {
          position: fixed; left: 16px; right: 16px; bottom: 24px;
          min-height: 58px; padding: 17px 18px; border: 1px solid #bbb;
          border-radius: 20px; background: white; color: black;
          outline: none; caret-color: #111; white-space: pre-wrap;
        }
        #composer p { margin: 0; min-height: 1.25em; }
        #composer p.is-editor-empty:first-child::before {
          content: '给 GPT 发消息'; color: #777; float: left;
          height: 0; pointer-events: none;
        }
      </style>
    </head>
    <body>
      <div id="composer" class="ProseMirror" role="textbox"
           aria-label="GPT 测试输入框" contenteditable="true" translate="no"><p class="is-editor-empty"><br class="ProseMirror-trailingBreak"></p></div>
      <script>
        const composer = document.getElementById('composer');
        const markNonEmpty = () => composer.querySelector('p')?.classList.remove('is-editor-empty');
        document.addEventListener('click', () => composer.focus());
        composer.addEventListener('focus', () => composer.style.borderColor = '#00a67e');
        composer.addEventListener('compositionstart', markNonEmpty);
        composer.addEventListener('beforeinput', markNonEmpty);
        composer.addEventListener('input', markNonEmpty);
        window.addEventListener('load', () => alert('Ready __RUN__'));
        let attempt = 0;
        let active = false, marked = false, sawInput = false;
        composer.addEventListener('compositionstart', event => {
          ++attempt;
          active = event.isTrusted;
          marked = false;
          sawInput = false;
        });
        composer.addEventListener('compositionupdate', event => {
          if (active && event.isTrusted && event.data) marked = true;
        });
        composer.addEventListener('input', event => {
          if (event.isTrusted && composer.textContent === '你好') sawInput = true;
        });
        composer.addEventListener('compositionend', event => {
          const ok = active && marked && event.isTrusted && event.data === '你好';
          active = false;
          if (!ok) return;
          const completed = attempt;
          // Allow input to follow compositionend, and leave time for caret screenshots.
          setTimeout(() => {
            if (completed === attempt && sawInput && composer.textContent === '你好') {
              alert('Committed __RUN__');
            }
          }, 2500);
        });
      </script>
    </body>
    </html>
    """

    private func keepScreenshot(_ name: String) {
        let attachment = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }

    // Diagnostic for full Pinyin on a local page. Caret visibility needs
    // visual review. This does not exercise the Ziranma double Pinyin layout.
    @available(iOS 13.4, *)
    func testPinyinCompositionCommitDiagnostic() throws {
        continueAfterFailure = false
        let app = XCUIApplication()
        let run = UUID().uuidString
        let ready = "Ready \(run)"
        let committed = "Committed \(run)"
        app.launchEnvironment["REYNARD_IME_DIAGNOSTICS"] = "1"
        let page = diagnosticPage.replacingOccurrences(of: "__RUN__", with: run)
        let encodedPage = Data(page.utf8).base64EncodedString()
        app.launchEnvironment["REYNARD_UI_TEST_URL"] = "data:text/html;charset=utf-8;base64,\(encodedPage)"
        app.launch()

        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 30))
        XCTAssertTrue(app.alerts.staticTexts[ready].waitForExistence(timeout: 30))
        app.alerts.buttons["Allow"].tap()
        keepScreenshot("01-page-loaded")

        let candidateOffsets: [CGVector] = [
            CGVector(dx: 0.50, dy: 0.45),
            CGVector(dx: 0.50, dy: 0.69),
            CGVector(dx: 0.50, dy: 0.63),
            CGVector(dx: 0.50, dy: 0.74),
        ]
        for offset in candidateOffsets where !app.keyboards.firstMatch.exists {
            app.coordinate(withNormalizedOffset: offset).tap()
            _ = app.keyboards.firstMatch.waitForExistence(timeout: 3)
        }

        keepScreenshot("02-composer-focused")
        XCTAssertTrue(
            app.keyboards.firstMatch.exists,
            "The Gecko contenteditable did not become first responder"
        )
        guard app.keyboards.firstMatch.exists else { return }

        // The iOS 15 accessibility server may try to scroll a software key.
        // Use its observed midpoint, never a guessed screen location.
        func tapVisible(_ element: XCUIElement, name: String) throws {
            guard element.waitForExistence(timeout: 3), !element.frame.isEmpty else {
                throw XCTSkip("无法确认键盘上的 \(name)，本次输入诊断未完成。")
            }
            let frame = element.frame
            let bounds = app.frame
            let center = CGPoint(x: frame.midX, y: frame.midY)
            guard bounds.contains(center) else { throw XCTSkip("\(name) 不在可见区域内。") }
            app.coordinate(withNormalizedOffset: CGVector(
                dx: (center.x - bounds.minX) / bounds.width,
                dy: (center.y - bounds.minY) / bounds.height
            )).tap()
        }
        for (index, letter) in ["n", "i", "h", "a", "o"].enumerated() {
            try tapVisible(app.keyboards.firstMatch.keys[letter], name: letter)
            usleep(300_000)
            keepScreenshot(String(format: "03-composition-%02d-%@", index, letter))
        }

        // A blinking caret alternates between visible and hidden frames. Keep
        // several stationary frames so a single unlucky screenshot cannot be
        // mistaken for a permanently missing caret.
        for index in 0..<6 {
            usleep(250_000)
            keepScreenshot(String(format: "04-caret-blink-%02d", index))
        }

        let candidate = app.keyboards.firstMatch.descendants(matching: .any)
            .matching(NSPredicate(format: "label == %@", "你好")).firstMatch
        XCTAssertFalse(app.alerts.staticTexts[committed].exists)
        try tapVisible(candidate, name: "候选词“你好”")
        usleep(500_000)
        keepScreenshot("05-after-candidate-tap")

        for index in 0..<4 {
            usleep(250_000)
            keepScreenshot(String(format: "06-plain-caret-blink-%02d", index))
        }
        XCTAssertTrue(app.alerts.staticTexts[committed].waitForExistence(timeout: 8),
                      "未观察到完整组词事件和输入框中的“你好”")
        app.alerts.buttons["Allow"].tap()
    }
}

// MARK: - Offline native acceptance
// Keep these cases in the source included by both the checked-in project and XcodeGen.
final class NativeDownloadTests: XCTestCase {
    func testMarkdownDownload() throws {
        try checkDownload(ext: "md", source: "# 测试 🚀", reading: "测试 🚀")
    }

    func testLongNameMarkdownDownload() throws {
        try checkDownload(ext: "md", source: "# 长文件名 🚀", reading: "长文件名 🚀",
                          namePrefix: "codex-generated-long-source-file-name-with-multiple-components")
    }

    func testStaticHTMLDownload() throws {
        try checkDownload(ext: "html", source: "<h1>测试 &amp; 预览</h1>", reading: "测试 & 预览")
    }

    func testCancelAttachmentTwice() throws {
        let app = try launchFixture("""
            <label for="picker" style="position:fixed;inset:0">Choose file</label>
            <input hidden id="picker" type="file">
            """)
        for _ in 0..<2 {
            app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.48)).tap()
            let choose = app.sheets.buttons["选取文件"]
            XCTAssertTrue(choose.waitForExistence(timeout: 10))
            app.sheets.buttons["取消"].tap()
            let closed = expectation(for: NSPredicate(format: "exists == false"), evaluatedWith: choose, handler: nil)
            wait(for: [closed], timeout: 5)
        }
        app.buttons["codex.downloads"].tap()
        XCTAssertTrue(app.buttons["downloads.done"].waitForExistence(timeout: 5))
        app.buttons["downloads.done"].tap()
    }

    private func launchFixture(_ body: String) throws -> XCUIApplication {
        continueAfterFailure = false
        let ready = "Ready \(UUID().uuidString.prefix(8))"
        // The unique marker verifies this is our offline Gecko page before any
        // coordinate tap. Some Gecko builds do not expose a DOM accessibility tree.
        let page = """
        <!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
        \(body)
        <script>window.addEventListener('load', () => alert('\(ready)'))</script>
        """
        let app = XCUIApplication()
        app.launchEnvironment["REYNARD_UI_TEST_URL"] =
            "data:text/html;charset=utf-8;base64," + Data(page.utf8).base64EncodedString()
        app.launch()
        let marker = app.alerts.staticTexts[ready]
        guard marker.waitForExistence(timeout: 30) else {
            throw NSError(domain: "NativeDownloadTests", code: 1, userInfo: [
                NSLocalizedDescriptionKey: "The local Gecko page did not reach its native alert"
            ])
        }
        app.alerts.buttons["Allow"].tap()
        return app
    }

    private func checkDownload(ext: String, source: String, reading: String,
                               namePrefix: String = "local") throws {
        let name = "\(namePrefix)-\(UUID().uuidString.prefix(8)).\(ext)"
        let payload = Data(source.utf8).base64EncodedString()
        let app = try launchFixture("""
            <a style="position:fixed;inset:0" download="\(name)"
               href="data:application/octet-stream;base64,\(payload)">\(name)</a>
            """)
        let bar = app.toolbars.firstMatch
        XCTAssertTrue(bar.waitForExistence(timeout: 5))
        let buttons = ["back", "home", "reload", "downloads", "settings"].map {
            bar.buttons["codex.\($0)"]
        }
        for button in buttons {
            XCTAssertTrue(button.exists)
            XCTAssertFalse(button.frame.isEmpty)
            XCTAssertTrue(app.frame.insetBy(dx: -1, dy: -1).contains(button.frame))
            if button.isEnabled { XCTAssertTrue(button.isHittable) }
        }
        let frames = buttons.map(\.frame).sorted { $0.minX < $1.minX }
        for (left, right) in zip(frames, frames.dropFirst()) {
            XCTAssertLessThanOrEqual(left.maxX, right.minX + 1)
        }
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.48)).tap()
        let confirmation = app.alerts["Download \(name)?"]
        XCTAssertTrue(confirmation.waitForExistence(timeout: 15))
        confirmation.buttons["Allow"].tap()
        bar.buttons["codex.downloads"].tap()
        let row = app.cells.matching(identifier: "downloads.completed")
            .containing(.staticText, identifier: name).firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 15))
        let action = row.staticTexts.matching(NSPredicate(format: "label BEGINSWITH %@", "预览 · ")).firstMatch
        XCTAssertTrue(action.exists)
        XCTAssertFalse(action.frame.isEmpty)
        XCTAssertTrue(row.frame.insetBy(dx: -1, dy: -1).contains(action.frame))
        row.tap()
        let toggle = app.buttons["preview.toggleSource"]
        XCTAssertTrue(toggle.waitForExistence(timeout: 10))
        let body = app.descendants(matching: .any)["preview.body"]
        XCTAssertTrue(body.exists)
        XCTAssertGreaterThan(body.frame.height, 44)
        XCTAssertTrue((body.value as? String ?? body.label).contains(reading))
        XCTAssertTrue(app.staticTexts["preview.status"].label.contains(ext == "html" ? "HTML 静态阅读" : "Markdown"))
        toggle.tap()
        XCTAssertEqual(body.value as? String ?? body.label, source)
        toggle.tap()
        XCTAssertTrue((body.value as? String ?? body.label).contains(reading))
        let back = app.navigationBars.buttons.firstMatch
        XCTAssertNotEqual(back.identifier, "preview.toggleSource")
        back.tap()
        XCTAssertTrue(row.waitForExistence(timeout: 5))
        app.buttons["downloads.done"].tap()
        XCTAssertTrue(bar.buttons["codex.downloads"].waitForExistence(timeout: 5))
    }
}
