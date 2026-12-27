import MobileCoreServices
import GeckoView
import UIKit

@MainActor
final class GPTFilePicker: NSObject {
    private weak var presenter: UIViewController?
    // Retain the current panel until its decision arrives, even when a sheet
    // was removed by an interactive dismissal before the main-actor task runs.
    private var panel: UIViewController?
    private var continuation: CheckedContinuation<[String: Any]?, Never>?
    private var allowsMultipleSelection = false
    private var stagedDirectory: URL?

    func present(
        request: FilePickerPromptRequest,
        from presenter: UIViewController
    ) async -> [String: Any]? {
        // This picker implements file uploads only. A folder request needs its
        // own consent and relative-path handling, never a recursive copy here.
        guard continuation == nil, request.mode == "single" || request.mode == "multiple" else { return nil }
        stagedDirectory = nil
        self.presenter = presenter
        allowsMultipleSelection = request.mode == "multiple"

        return await withCheckedContinuation { continuation in
            self.continuation = continuation
            presentSourceMenu()
        }
    }

    func cancel() {
        guard continuation != nil else { return }
        panel?.dismiss(animated: false)
        finish(nil)
    }

    private func show(_ controller: UIViewController, from presenter: UIViewController) {
        guard continuation != nil, presenter.viewIfLoaded?.window != nil else {
            finish(nil)
            return
        }
        panel = controller
        presenter.present(controller, animated: true)
        guard controller.presentingViewController != nil else {
            finish(nil)
            return
        }
        controller.presentationController?.delegate = self
    }

    private func presentSourceMenu() {
        guard let presenter else {
            finish(nil)
            return
        }

        let alert = UIAlertController(title: "添加附件", message: nil, preferredStyle: .actionSheet)
        if UIImagePickerController.isSourceTypeAvailable(.photoLibrary) {
            alert.addAction(UIAlertAction(title: "照片图库", style: .default) { [weak self, weak alert] _ in
                guard let self, let alert, self.panel === alert else { return }
                self.presentMediaPicker(sourceType: .photoLibrary)
            })
        }
        if UIImagePickerController.isSourceTypeAvailable(.camera) {
            alert.addAction(UIAlertAction(title: "拍照", style: .default) { [weak self, weak alert] _ in
                guard let self, let alert, self.panel === alert else { return }
                self.presentMediaPicker(sourceType: .camera)
            })
        }
        alert.addAction(UIAlertAction(title: "选取文件", style: .default) { [weak self, weak alert] _ in
            guard let self, let alert, self.panel === alert else { return }
            self.presentDocumentPicker()
        })
        alert.addAction(UIAlertAction(title: "取消", style: .cancel) { [weak self, weak alert] _ in
            guard let self, let alert, self.panel === alert else { return }
            self.finish(nil)
        })

        if let popover = alert.popoverPresentationController {
            popover.sourceView = presenter.view
            popover.sourceRect = CGRect(
                x: presenter.view.bounds.midX,
                y: presenter.view.bounds.maxY,
                width: 1,
                height: 1
            )
        }
        show(alert, from: presenter)
    }

    private func presentDocumentPicker() {
        guard let presenter else {
            finish(nil)
            return
        }
        let picker = UIDocumentPickerViewController(
            documentTypes: [kUTTypeItem as String],
            in: .open
        )
        picker.delegate = self
        picker.allowsMultipleSelection = allowsMultipleSelection
        show(picker, from: presenter)
    }

    private func presentMediaPicker(sourceType: UIImagePickerController.SourceType) {
        guard let presenter else {
            finish(nil)
            return
        }
        guard UIImagePickerController.isSourceTypeAvailable(sourceType) else {
            finish(nil)
            return
        }
        let picker = UIImagePickerController()
        picker.delegate = self
        picker.sourceType = sourceType
        show(picker, from: presenter)
    }

    // Only clean up a private directory that this picker created and did not
    // hand to Gecko. A stale callback must never delete a user-supplied URL.
    func discardStagedSelection() {
        guard let root = stagedDirectory else { return }
        stagedDirectory = nil
        try? FileManager.default.removeItem(at: root)
    }

    private func createStagingDirectory() throws -> URL {
        let fm = FileManager.default
        let uploads = fm.temporaryDirectory.appendingPathComponent("ReynardGPTUploads", isDirectory: true)
        try fm.createDirectory(at: uploads, withIntermediateDirectories: true)
        guard try fm.attributesOfItem(atPath: uploads.path)[.type] as? FileAttributeType == .typeDirectory else {
            throw CocoaError(.fileWriteUnknown)
        }
        let root = uploads.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: root, withIntermediateDirectories: false)
        stagedDirectory = root
        return root
    }

    private func stage(urls: [URL]) -> [String: Any]? {
        guard !urls.isEmpty, allowsMultipleSelection || urls.count == 1 else { return nil }
        let fm = FileManager.default
        do {
            let root = try createStagingDirectory()
            var paths: [String] = []
            for (index, source) in urls.enumerated() {
                guard source.isFileURL else { return nil }
                let accessed = source.startAccessingSecurityScopedResource()
                defer { if accessed { source.stopAccessingSecurityScopedResource() } }
                let name = source.lastPathComponent
                guard !name.isEmpty, name != ".", name != "..", !name.contains("/"), !name.contains("\0"),
                      try fm.attributesOfItem(atPath: source.path)[.type] as? FileAttributeType == .typeRegular
                else { return nil }
                // Preserve basenames even when a multi-selection has duplicates.
                let slot = root.appendingPathComponent(String(index), isDirectory: true)
                try fm.createDirectory(at: slot, withIntermediateDirectories: false)
                let destination = slot.appendingPathComponent(name, isDirectory: false)
                try fm.copyItem(at: source, to: destination)
                guard try fm.attributesOfItem(atPath: destination.path)[.type] as? FileAttributeType == .typeRegular
                else { return nil }
                paths.append(destination.path)
            }
            return ["files": paths]
        } catch {
            return nil
        }
    }

    private func stage(image: UIImage) -> [String: Any]? {
        guard let data = image.jpegData(compressionQuality: 0.92) else { return nil }
        do {
            let destination = try createStagingDirectory().appendingPathComponent("photo.jpg")
            try data.write(to: destination, options: .atomic)
            return ["files": [destination.path]]
        } catch {
            return nil
        }
    }

    private func finish(_ result: [String: Any]?) {
        guard let continuation else { return }
        self.continuation = nil
        panel = nil
        if result == nil { discardStagedSelection() }
        continuation.resume(returning: result)
    }
}

extension GPTFilePicker: UIAdaptivePresentationControllerDelegate {
    nonisolated func presentationControllerDidDismiss(_ presentationController: UIPresentationController) {
        Task { @MainActor [weak self] in
            guard let self, self.panel === presentationController.presentedViewController else { return }
            self.finish(nil)
        }
    }
}

extension GPTFilePicker: UIDocumentPickerDelegate {
    nonisolated func documentPicker(
        _ controller: UIDocumentPickerViewController,
        didPickDocumentsAt urls: [URL]
    ) {
        Task { @MainActor [weak self] in
            guard let self, self.panel === controller else { return }
            self.finish(self.stage(urls: urls))
        }
    }

    nonisolated func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) {
        Task { @MainActor [weak self] in
            guard let self, self.panel === controller else { return }
            self.finish(nil)
        }
    }
}

extension GPTFilePicker: UIImagePickerControllerDelegate, UINavigationControllerDelegate {
    nonisolated func imagePickerControllerDidCancel(_ picker: UIImagePickerController) {
        Task { @MainActor [weak self] in
            guard let self, self.panel === picker else { return }
            picker.dismiss(animated: true)
            self.finish(nil)
        }
    }

    nonisolated func imagePickerController(
        _ picker: UIImagePickerController,
        didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]
    ) {
        let mediaURL = info[.mediaURL] as? URL
        let imageURL = info[.imageURL] as? URL
        let image = info[.originalImage] as? UIImage
        Task { @MainActor [weak self] in
            guard let self, self.panel === picker else { return }
            picker.dismiss(animated: true)
            if let mediaURL {
                self.finish(self.stage(urls: [mediaURL]))
            } else if let imageURL {
                self.finish(self.stage(urls: [imageURL]))
            } else if let image {
                self.finish(self.stage(image: image))
            } else {
                self.finish(nil)
            }
        }
    }
}
