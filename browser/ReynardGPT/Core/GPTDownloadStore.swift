import Foundation

extension Notification.Name {
    static let gptDownloadsDidChange = Notification.Name("GPTDownloadsDidChange")
}

struct GPTDownloadItem: Equatable {
    enum State: Equatable {
        case downloading
        case completed
    }

    let id: UUID
    let fileName: String
    let fileURL: URL?
    let fileID: GPTDownloadFileID?
    let mimeType: String?
    let addedAt: Date
    let downloadedBytes: Int64
    let expectedBytes: Int64?
    let state: State

    var progress: Double? {
        guard let expectedBytes, expectedBytes > 0 else { return nil }
        return min(max(Double(downloadedBytes) / Double(expectedBytes), 0), 1)
    }
}

struct GPTDownloadSummary: Equatable {
    let items: [GPTDownloadItem]
    let activeCount: Int
    let hasUnviewedCompletedDownloads: Bool
}

@MainActor
final class GPTDownloadStore {
    static let shared = GPTDownloadStore()

    // Toolbar updates must not enumerate and stat every file on each progress callback.
    var badge: (activeCount: Int, totalCount: Int, hasUnviewedCompletedDownloads: Bool) {
        (activeDownloads.count, activeDownloads.count + verifiedCount, hasUnviewedCompletedDownloads)
    }

    private struct Record: Codable {
        let id: UUID
        let fileName: String
        let relativePath: String
        let fileID: GPTDownloadFileID? // absent in older manifests
        var sourceURL: String
        let mimeType: String?
        let fileSize: Int64
        let addedAt: Date
    }

    private struct ActiveDownload {
        let id: UUID
        let capture: GPTDownloadCapture
        let fileName: String
        let mimeType: String?
        let addedAt: Date
        let expectedBytes: Int64?
        var downloadedBytes: Int64
    }

    private let fileManager = FileManager.default
    private let downloadsDirectory: URL
    private let manifestURL: URL
    // Old manifests have no proof that a same-sized path still belongs to us.
    // Preserve their redacted rows for recovery without exposing a file action.
    private var verifiedCount = 0
    private var records: [Record] = [] {
        didSet { verifiedCount = records.lazy.filter { $0.fileID != nil }.count }
    }
    private var cancelledPaths: [String: GPTDownloadCapture] = [:]
    private var activeDownloads: [String: ActiveDownload] = [:]
    private var hasUnviewedCompletedDownloads = false
    private var lastProgressNotification = Date.distantPast

    private convenience init() {
        let fileManager = FileManager.default
        guard let documents = fileManager.urls(for: .documentDirectory, in: .userDomainMask).first,
              let applicationSupport = fileManager.urls(
                for: .applicationSupportDirectory,
                in: .userDomainMask
              ).first else {
            fatalError("GPT download storage directories are unavailable")
        }

        self.init(documents: documents, applicationSupport: applicationSupport)
    }

    init(documents: URL, applicationSupport: URL) {
        downloadsDirectory = documents.appendingPathComponent("Downloads", isDirectory: true)
        let metadataDirectory = applicationSupport
            .appendingPathComponent("ReynardGPT", isDirectory: true)
        manifestURL = metadataDirectory.appendingPathComponent("Downloads.json")

        try? fileManager.createDirectory(
            at: downloadsDirectory,
            withIntermediateDirectories: true
        )
        try? fileManager.createDirectory(
            at: metadataDirectory,
            withIntermediateDirectories: true
        )
        loadRecords()
    }

    private var hasDownloadsDirectory: Bool {
        let attributes = try? fileManager.attributesOfItem(atPath: downloadsDirectory.path)
        return (attributes?[.type] as? FileAttributeType) == .typeDirectory
    }

    private func localURL(for record: Record) -> URL? {
        let name = record.relativePath
        guard name == record.fileName, !name.isEmpty, name != ".", name != "..",
              !name.contains("/"), !name.contains("\0") else { return nil }
        return downloadsDirectory.appendingPathComponent(name, isDirectory: false)
    }

    func completedFile(for item: GPTDownloadItem) -> URL? {
        guard item.state == .completed, let fileID = item.fileID, hasDownloadsDirectory,
              let record = records.first(where: { $0.id == item.id }), record.fileID == fileID,
              let url = localURL(for: record), url == item.fileURL,
              GPTDownloadFileID.current(at: url) == fileID else { return nil }
        return url
    }

    func summary() -> GPTDownloadSummary {
        let activeItems = activeDownloads.values.map { download in
            GPTDownloadItem(
                id: download.id,
                fileName: download.fileName,
                fileURL: nil,
                fileID: nil,
                mimeType: download.mimeType,
                addedAt: download.addedAt,
                downloadedBytes: download.downloadedBytes,
                expectedBytes: download.expectedBytes,
                state: .downloading
            )
        }
        let available = hasDownloadsDirectory
        let completedItems = records.compactMap { record -> GPTDownloadItem? in
            guard available, let fileID = record.fileID, let fileURL = localURL(for: record),
                  GPTDownloadFileID.current(at: fileURL) == fileID else { return nil }
            return GPTDownloadItem(
                id: record.id,
                fileName: record.fileName,
                fileURL: fileURL,
                fileID: fileID,
                mimeType: record.mimeType,
                addedAt: record.addedAt,
                downloadedBytes: record.fileSize,
                expectedBytes: record.fileSize,
                state: .completed
            )
        }
        return GPTDownloadSummary(
            items: (activeItems + completedItems).sorted { $0.addedAt > $1.addedAt },
            activeCount: activeItems.count,
            hasUnviewedCompletedDownloads: hasUnviewedCompletedDownloads
        )
    }

    @discardableResult
    func begin(
        capture: GPTDownloadCapture, filename: String?, url: String, mimeType: String?, contentLength: Int64?
    ) -> Bool {
        let localFilePath = capture.localFilePath
        let temporaryURL = URL(fileURLWithPath: localFilePath, isDirectory: false)
        guard cancelledPaths[localFilePath] == nil, hasDownloadsDirectory,
              capture.identity(at: temporaryURL) == capture.original else { return false }
        if let active = activeDownloads[localFilePath] {
            return active.capture.identity(at: temporaryURL) == capture.original
        }

        let fileName = uniqueFileName(
            suggestedName: filename,
            sourceURL: url,
            mimeType: mimeType
        )
        activeDownloads[localFilePath] = ActiveDownload(
            id: UUID(),
            capture: capture,
            fileName: fileName,
            mimeType: mimeType,
            addedAt: Date(),
            expectedBytes: contentLength,
            downloadedBytes: 0
        )
        notifyChange()
        return true
    }

    func update(localFilePath: String, bytesReceived: Int64) -> Bool {
        guard var active = activeDownloads[localFilePath] else { return false }
        active.downloadedBytes = max(0, bytesReceived)
        activeDownloads[localFilePath] = active

        let now = Date()
        if now.timeIntervalSince(lastProgressNotification) >= 0.1 {
            lastProgressNotification = now
            notifyChange()
        }
        return true
    }

    func complete(localFilePath: String, succeeded: Bool) {
        // If cancellation lost the race with Gecko's final write, only the successful
        // handoff belongs to us. Gecko cleans up failures itself.
        let temporaryURL = URL(fileURLWithPath: localFilePath, isDirectory: false)
        if let cancelled = cancelledPaths.removeValue(forKey: localFilePath) {
            if succeeded, let file = cancelled.identity(at: temporaryURL) {
                _ = file.unlinkFile(at: temporaryURL)
            }
            return
        }
        // A late or duplicate completion does not grant ownership of a path.
        guard let active = activeDownloads.removeValue(forKey: localFilePath) else { return }
        guard succeeded, let capture = active.capture.identity(at: temporaryURL) else {
            // Gecko removes its own temporary file after a failed transfer.
            notifyChange()
            return
        }
        guard hasDownloadsDirectory else {
            _ = capture.unlinkFile(at: temporaryURL)
            notifyChange()
            return
        }
        // Another download or Files may have claimed this name during the transfer.
        let name = uniqueFileName(suggestedName: active.fileName, sourceURL: nil, mimeType: nil)
        let destination = downloadsDirectory.appendingPathComponent(name, isDirectory: false)
        // Both paths are in this app's data container. Do not retry a failed
        // move by copying whichever file now happens to be at the source.
        guard active.capture.identity(at: temporaryURL) == capture,
              (try? fileManager.moveItem(at: temporaryURL, to: destination)) != nil,
              let fileID = active.capture.identity(at: destination), fileID == capture else {
            _ = capture.unlinkFile(at: temporaryURL)
            notifyChange()
            return
        }

        // A removed file may still have a manifest row. Retire it before reusing
        // the name so a stale swipe can never act on this new transfer.
        records.removeAll { $0.relativePath == name }
        records.insert(
            Record(
                id: active.id,
                fileName: name,
                relativePath: name,
                fileID: fileID,
                sourceURL: "", // Keep the legacy schema without persisting signed URLs.
                mimeType: active.mimeType,
                fileSize: fileID.size,
                addedAt: active.addedAt
            ),
            at: 0
        )
        hasUnviewedCompletedDownloads = true
        saveRecords()
        notifyChange()
    }

    func markCompletedAsViewed() {
        guard hasUnviewedCompletedDownloads else { return }
        hasUnviewedCompletedDownloads = false
        notifyChange()
    }

    func cancelOutstanding() {
        // The destroyed Gecko window cannot hand off a capture. Its listener owns
        // cleanup until completion. Unlinking a live capture would allow path reuse.
        cancelledPaths.removeAll()
        guard !activeDownloads.isEmpty else { return }
        activeDownloads.removeAll()
        notifyChange()
    }

    // The swipe action was created from a snapshot. A pending "Cancel" must never
    // turn into "Delete" if Gecko finishes while that swipe menu is open.
    func remove(_ item: GPTDownloadItem) {
        let id = item.id
        if item.state == .downloading {
            guard let active = activeDownloads.first(where: { $0.value.id == id }) else { return }
            activeDownloads.removeValue(forKey: active.key)
            cancelledPaths[active.key] = active.value.capture // next progress reply cancels the channel
            notifyChange()
            return
        }

        removeCompleted(ids: [id])
    }

    func removeCompleted(ids: Set<UUID>) {
        guard !ids.isEmpty, hasDownloadsDirectory else { return }
        let previousCount = records.count
        records = records.filter { record in
            guard ids.contains(record.id), let url = localURL(for: record),
                  let fileID = record.fileID else { return true }
            if fileID.unlinkFile(at: url) { return false }
            // Drop obsolete references, but retain a matching file if unlink failed.
            return GPTDownloadFileID.current(at: url) == fileID
        }
        guard records.count != previousCount else { return }
        if verifiedCount == 0 { hasUnviewedCompletedDownloads = false }
        saveRecords()
        notifyChange()
    }

    private func loadRecords() {
        guard let data = try? Data(contentsOf: manifestURL),
              let decoded = try? JSONDecoder().decode([Record].self, from: data) else {
            records = []
            return
        }
        guard hasDownloadsDirectory else { return }
        var seenNames = Set<String>()
        var seenIDs = Set<UUID>()
        records = decoded.compactMap { record in
            guard let url = localURL(for: record), let fileID = GPTDownloadFileID.current(at: url),
                  record.fileSize == fileID.size, record.fileID == nil || record.fileID == fileID,
                  !seenNames.contains(record.relativePath), !seenIDs.contains(record.id) else { return nil }
            seenNames.insert(record.relativePath)
            seenIDs.insert(record.id)
            var redacted = record
            redacted.sourceURL = ""
            return redacted
        }
        if records.count != decoded.count || decoded.contains(where: { !$0.sourceURL.isEmpty }) {
            saveRecords()
        }
    }

    private func saveRecords() {
        guard let data = try? JSONEncoder().encode(records) else { return }
        try? data.write(to: manifestURL, options: .atomic)
    }

    private func uniqueFileName(
        suggestedName: String?,
        sourceURL: String?,
        mimeType: String?
    ) -> String {
        var name = sanitizedFileName(suggestedName?.trimmingCharacters(in: .whitespacesAndNewlines))
        // Never parse a potentially large data/blob payload as a file name.
        if name.isEmpty, let sourceURL {
            let prefix = sourceURL.prefix(8).lowercased()
            if prefix.hasPrefix("https://") || prefix.hasPrefix("http://") {
                name = sanitizedFileName(URL(string: sourceURL)?.lastPathComponent)
            }
        }
        if name.isEmpty || name == "." || name == ".." { name = "Download" }
        if (name as NSString).pathExtension.isEmpty, let extensionName = fileExtension(for: mimeType) {
            name += ".\(extensionName)"
        }

        let base = (name as NSString).deletingPathExtension
        let pathExtension = (name as NSString).pathExtension
        var result = name
        var index = 2
        while fileManager.fileExists(atPath: downloadsDirectory.appendingPathComponent(result).path)
            || activeDownloads.values.contains(where: { $0.fileName.caseInsensitiveCompare(result) == .orderedSame }) {
            let suffix = pathExtension.isEmpty ? "" : ".\(pathExtension)"
            result = "\(base) (\(index))\(suffix)"
            index += 1
        }
        return result
    }

    private func sanitizedFileName(_ value: String?) -> String {
        guard let value else { return "" }
        let lastComponent = (value as NSString).lastPathComponent
        let forbidden = CharacterSet(charactersIn: "/\\:\0")
            .union(.controlCharacters)
        return lastComponent.unicodeScalars
            .map { forbidden.contains($0) ? "_" : String($0) }
            .joined()
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func fileExtension(for mimeType: String?) -> String? {
        switch mimeType?.lowercased().split(separator: ";").first.map(String.init) {
        case "image/png": return "png"
        case "image/jpeg": return "jpg"
        case "image/webp": return "webp"
        case "image/gif": return "gif"
        case "application/pdf": return "pdf"
        case "application/zip": return "zip"
        case "text/plain": return "txt"
        case "text/markdown", "text/x-markdown": return "md"
        case "text/html": return "html"
        default: return nil
        }
    }

    private func notifyChange() {
        NotificationCenter.default.post(name: .gptDownloadsDidChange, object: self)
    }
}
