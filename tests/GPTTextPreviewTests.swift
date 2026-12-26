// macOS: xcrun swiftc browser/ReynardGPT/Core/GPTTextPreview.swift tests/GPTTextPreviewTests.swift -o /tmp/test-preview && /tmp/test-preview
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
        precondition(html.text == literal)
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
        print("GPTTextPreview tests passed")
    }
}
