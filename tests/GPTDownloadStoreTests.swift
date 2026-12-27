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
            precondition(store.begin(capture: GPTDownloadCapture(localFilePath: file.path)!, filename: name,
                                     url: "https://example.invalid/a?token=fixture-only",
                                     mimeType: "text/markdown", contentLength: 8))
        }

        try begin(first, name: "plan.md")
        precondition(store.begin(capture: GPTDownloadCapture(localFilePath: first.path)!, filename: "plan.md", url: "",
                                 mimeType: "text/markdown", contentLength: 8))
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
        let body = try GPTTextPreview.read(imported, matching: saved[0].fileID)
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
        try checkOwnership(in: root.appendingPathComponent("Ownership"))
        print("Download lifecycle, replacement, clear snapshot and manifest tests passed")
    }

    @MainActor
    private static func checkOwnership(in root: URL) throws {
        let fm = FileManager.default
        let documents = root.appendingPathComponent("Documents")
        let downloads = documents.appendingPathComponent("Downloads")
        let support = root.appendingPathComponent("Support")
        let manifest = support.appendingPathComponent("ReynardGPT/Downloads.json")
        let store = GPTDownloadStore(documents: documents, applicationSupport: support)

        @MainActor func capture(_ name: String?, type: String = "text/markdown") throws -> URL {
            let file = root.appendingPathComponent(UUID().uuidString)
            try Data().write(to: file)
            precondition(store.begin(capture: GPTDownloadCapture(localFilePath: file.path)!, filename: name,
                                     url: "data:text/plain,fixture-only", mimeType: type, contentLength: nil))
            // The real listener writes after onExternalResponse accepts the empty capture.
            let handle = try FileHandle(forWritingTo: file)
            handle.write(Data("download".utf8))
            handle.closeFile()
            return file
        }

        @MainActor func finish(_ file: URL, named name: String) -> GPTDownloadItem {
            store.complete(localFilePath: file.path, succeeded: true)
            let matches = store.summary().items.filter { $0.fileName == name && $0.state == .completed }
            precondition(matches.count == 1 && matches[0].fileID != nil)
            return matches[0]
        }

        let first = finish(try capture("first"), named: "first.md")
        let second = try capture("second.md")
        let confirmed = Set(store.summary().items.filter { $0.state == .completed }.map(\.id))
        let newer = finish(second, named: "second.md")
        store.removeCompleted(ids: confirmed)
        precondition(!fm.fileExists(atPath: first.fileURL!.path))
        precondition(store.summary().items == [newer] && store.completedFile(for: newer) != nil)

        // Reusing an absent path invalidates the old row, including a pending swipe.
        let original = newer.fileURL!
        try fm.moveItem(at: original, to: root.appendingPathComponent("first-copy"))
        let replacement = finish(try capture("second.md"), named: "second.md")
        precondition(replacement.id != newer.id && store.badge.totalCount == 1)
        store.remove(newer)
        precondition(store.completedFile(for: newer) == nil && store.completedFile(for: replacement) != nil)
        precondition((try? GPTTextPreview.read(original, matching: newer.fileID)) == nil)

        // Replace after table selection but before the viewer starts. Keep the old
        // inode alive, and use the same byte count so a size-only check would fail.
        let queuedURL = store.completedFile(for: replacement)!
        try fm.moveItem(at: queuedURL, to: root.appendingPathComponent("second-copy"))
        try Data("external".utf8).write(to: queuedURL)
        precondition((try? GPTTextPreview.read(queuedURL, matching: replacement.fileID)) == nil)
        precondition(store.completedFile(for: replacement) == nil)
        let reopened = GPTDownloadStore(documents: documents, applicationSupport: support)
        precondition(reopened.summary().items.isEmpty)
        store.remove(replacement)
        precondition((try? Data(contentsOf: queuedURL)) == Data("external".utf8))

        let old = finish(try capture("folder.md"), named: "folder.md")
        try fm.removeItem(at: old.fileURL!)
        try fm.createDirectory(at: old.fileURL!, withIntermediateDirectories: false)
        let nested = old.fileURL!.appendingPathComponent("keep.txt")
        try Data("keep".utf8).write(to: nested)
        store.removeCompleted(ids: [old.id])
        precondition(fm.fileExists(atPath: nested.path))
        precondition(GPTDownloadCapture(localFilePath: old.fileURL!.path) == nil)

        // The decision can take arbitrarily long. A replacement at the same
        // name must never become the accepted download, even when both are empty.
        let suspended = root.appendingPathComponent("reynard-download.tmp")
        try Data().write(to: suspended)
        let beforePrompt = GPTDownloadCapture(localFilePath: suspended.path)!
        try fm.moveItem(at: suspended, to: root.appendingPathComponent("suspended-original"))
        try Data().write(to: suspended)
        precondition(!store.begin(capture: beforePrompt, filename: "approved.md",
                                  url: "", mimeType: nil, contentLength: nil))
        store.complete(localFilePath: suspended.path, succeeded: true)
        precondition(fm.fileExists(atPath: suspended.path) && store.badge.totalCount == 0)
        let changed = GPTDownloadCapture(localFilePath: suspended.path)!
        let writer = try FileHandle(forWritingTo: suspended)
        writer.write(Data("changed".utf8))
        writer.closeFile()
        precondition(!store.begin(capture: changed, filename: "approved.md",
                                  url: "", mimeType: nil, contentLength: nil))
        let alias = root.appendingPathComponent("suspended-alias")
        try fm.linkItem(at: suspended, to: alias)
        precondition(GPTDownloadCapture(localFilePath: alias.path) == nil)
        precondition(GPTDownloadCapture(localFilePath: suspended.path) == nil)
        for cancel in [false, true] {
            let file = try capture("race.md")
            if cancel { store.remove(store.summary().items.first { $0.state == .downloading }!) }
            try fm.moveItem(at: file, to: root.appendingPathComponent(UUID().uuidString))
            try Data("reused".utf8).write(to: file)
            store.complete(localFilePath: file.path, succeeded: true)
            precondition((try? Data(contentsOf: file)) == Data("reused".utf8))
            precondition(store.badge.totalCount == 0)
        }

        let html = finish(try capture(nil, type: "text/html; charset=UTF-8"), named: "Download.html")
        let realDirectory = root.appendingPathComponent("saved-downloads")
        try fm.moveItem(at: downloads, to: realDirectory)
        try fm.createSymbolicLink(at: downloads, withDestinationURL: realDirectory)
        precondition(store.completedFile(for: html) == nil)
        precondition((try? GPTTextPreview.read(html.fileURL!, matching: html.fileID)) == nil)
        store.remove(html)
        precondition(fm.fileExists(atPath: realDirectory.appendingPathComponent(html.fileName).path))
        try fm.removeItem(at: downloads)
        try fm.moveItem(at: realDirectory, to: downloads)

        // A legacy row cannot authorize a same-sized replacement. Keep its redacted metadata only.
        let rows = try JSONSerialization.jsonObject(with: Data(contentsOf: manifest)) as! [[String: Any]]
        var legacy = rows[0]
        legacy.removeValue(forKey: "fileID")
        legacy["sourceURL"] = "https://example.invalid/?fixture-only"
        var duplicate = legacy
        duplicate["id"] = UUID().uuidString
        var outside = legacy
        outside["id"] = UUID().uuidString
        outside["relativePath"] = "../keep.md"
        outside["fileName"] = "../keep.md"
        let keep = documents.appendingPathComponent("keep.md")
        try Data("external".utf8).write(to: keep)
        try JSONSerialization.data(withJSONObject: [legacy, duplicate, outside]).write(to: manifest)
        try fm.moveItem(at: html.fileURL!, to: root.appendingPathComponent("legacy-original"))
        try Data("external".utf8).write(to: html.fileURL!)
        let migrated = GPTDownloadStore(documents: documents, applicationSupport: support)
        precondition(migrated.badge.totalCount == 0 && migrated.summary().items.isEmpty)
        precondition(migrated.completedFile(for: html) == nil)
        let json = try Data(contentsOf: manifest)
        precondition(!String(decoding: json, as: UTF8.self).contains("fixture-only"))
        let preserved = try JSONSerialization.jsonObject(with: json) as! [[String: Any]]
        precondition(preserved.count == 1 && preserved[0]["fileID"] == nil)
        migrated.removeCompleted(ids: [html.id, UUID(uuidString: outside["id"] as! String)!])
        precondition((try? Data(contentsOf: html.fileURL!)) == Data("external".utf8))
        precondition(fm.fileExists(atPath: keep.path))
        let reopenedLegacy = GPTDownloadStore(documents: documents, applicationSupport: support)
        precondition(reopenedLegacy.summary().items.isEmpty && reopenedLegacy.badge.totalCount == 0)
    }
}
