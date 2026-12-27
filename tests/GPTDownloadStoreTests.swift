// swiftc -swift-version 5 -parse-as-library -Onone browser/ReynardGPT/Core/{GPTDownloadStore,GPTTextPreview,GPTMarkdownPreview,GPTHTMLPreview}.swift tests/GPTDownloadStoreTests.swift -o /tmp/gpt-download-tests
import Foundation

@main
enum GPTDownloadStoreTests {
    @MainActor
    static func main() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let documents = root.appendingPathComponent("Documents", isDirectory: true)
        let support = root.appendingPathComponent("Support", isDirectory: true)
        let store = GPTDownloadStore(documents: documents, applicationSupport: support)
        defer { try? fm.removeItem(at: root) }
        let first = root.appendingPathComponent("first.tmp")
        let second = root.appendingPathComponent("second.tmp")
        let existing = documents.appendingPathComponent("Downloads/plan.md")

        @MainActor func begin(_ file: URL, name: String) throws {
            try Data("download".utf8).write(to: file)
            precondition(store.begin(localFilePath: file.path, filename: name,
                                     url: "https://example.invalid/a?token=fixture-only",
                                     mimeType: "text/markdown", contentLength: 8))
        }

        try begin(first, name: "plan.md")
        try begin(first, name: "plan.md")
        precondition(store.badge.activeCount == 1)
        precondition(store.update(localFilePath: first.path, bytesReceived: 4))
        let staleCancel = store.summary().items[0]
        precondition(staleCancel.progress == 0.5 && store.completedFile(for: staleCancel) == nil)
        try Data("previous".utf8).write(to: existing)
        store.complete(localFilePath: first.path, succeeded: true)
        store.remove(staleCancel)
        let original = try Data(contentsOf: existing)
        precondition(original == Data("previous".utf8))
        let saved = store.summary().items
        precondition(saved.count == 1 && saved[0].fileName == "plan (2).md")
        guard let imported = store.completedFile(for: saved[0]) else { preconditionFailure() }
        let body = try GPTTextPreview.read(imported)
        var preview = GPTPreviewSession()
        preview.begin()
        let token = preview.request!
        precondition(preview.accept(body, for: token))
        precondition(preview.showsReading && preview.content?.text == "download")
        preview.clear()
        precondition(!preview.accept(body, for: token))
        let json = try Data(contentsOf: support.appendingPathComponent("ReynardGPT/Downloads.json"))
        precondition(!String(decoding: json, as: UTF8.self).contains("fixture-only"))

        // A reused temp path no longer belongs to the previous completion.
        try Data("later".utf8).write(to: first)
        store.complete(localFilePath: first.path, succeeded: true)
        precondition(fm.fileExists(atPath: first.path) && store.badge.totalCount == 1)
        try begin(first, name: "test.md")
        try begin(second, name: "TEST.md")
        let names = store.summary().items.filter { $0.state == .downloading }.map { $0.fileName.lowercased() }
        precondition(Set(names) == Set(["test.md", "test (2).md"]))
        let inFlight = store.summary().items.first { $0.fileName == "test.md" }!
        store.remove(inFlight)
        precondition(!store.update(localFilePath: first.path, bytesReceived: 6))
        precondition(fm.fileExists(atPath: first.path))
        store.complete(localFilePath: first.path, succeeded: true)
        precondition(!fm.fileExists(atPath: first.path))
        store.cancelOutstanding()
        precondition(!store.update(localFilePath: second.path, bytesReceived: 6))
        precondition(fm.fileExists(atPath: second.path)) // still owned by Gecko
        precondition(store.badge.totalCount == 1 && store.badge.activeCount == 0)
        let reopened = GPTDownloadStore(documents: documents, applicationSupport: support)
        precondition(reopened.completedFile(for: saved[0]) != nil)
        reopened.remove(saved[0])
        precondition(reopened.completedFile(for: saved[0]) == nil && fm.fileExists(atPath: existing.path))
        print("Download lifecycle tests passed")
    }
}
