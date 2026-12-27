import Darwin
import GeckoView
import UIKit

private func makeWebsiteModeSetting(
    for configuration: GPTUserAgentConfiguration
) -> WebsiteModeSetting {
    WebsiteModeSetting(
        userAgentOverride: configuration.userAgentOverride,
        platformOverride: configuration.platformOverride,
        appVersionOverride: configuration.appVersionOverride,
        oscpuOverride: configuration.oscpuOverride,
        buildIDOverride: configuration.buildIDOverride,
        userAgentMode: 0,
        viewportMode: 0
    )
}

private func makeReynardGPTInitialSession() -> GeckoSession {
    let configuration = GPTUserAgentPolicy().configuration(
        for: GPTNavigationPolicy.homeURL,
        geckoVersion: GeckoRuntime.version
    )
    return GeckoSession(
        settings: GeckoSessionSettings(
            websiteMode: makeWebsiteModeSetting(for: configuration),
            pageZoom: .default,
            language: LanguageSetting(codes: ["zh-CN", "zh", "en"])
        )
    )
}

@MainActor
final class GPTBrowserViewController: UIViewController {
    private let geckoView = GeckoView()
    private let toolbar = UIToolbar()
    private let progressView = UIProgressView(progressViewStyle: .bar)
    private let policy = GPTNavigationPolicy()
    private let userAgentPolicy = GPTUserAgentPolicy()
    private let selectionController = GPTSelectionController()
    private var session = makeReynardGPTInitialSession()
    private var recovery = GPTBrowserRecovery()
    private var disconnected = false
    private var hideProgress: DispatchWorkItem?
    private let retryButton = UIButton(type: .system)
    private var activePromptID: String?
    private var promptDismissed = false
    private var cancelPromptUI: (() -> Void)?
    private let downloadStore = GPTDownloadStore.shared
    private var geckoTopConstraint: NSLayoutConstraint?
    private var geckoBottomConstraint: NSLayoutConstraint?
    private var focusedInputOffset: CGFloat = 0
    private var filePicker: GPTFilePicker?
    private var authenticationFlowActive = false
    private var activeUserAgentConfiguration = GPTUserAgentPolicy().configuration(
        for: GPTNavigationPolicy.homeURL,
        geckoVersion: GeckoRuntime.version
    )
    private var currentURL = GPTNavigationPolicy.homeURL
    private var lastExternalOpen: (url: URL, date: Date)?

    private lazy var backItem = UIBarButtonItem(
        image: UIImage(systemName: "chevron.backward") ?? UIImage(systemName: "chevron.left"),
        style: .plain,
        target: self,
        action: #selector(goBack)
    )

    private lazy var homeItem = UIBarButtonItem(
        title: "Codex 首页",
        style: .plain,
        target: self,
        action: #selector(showCodexHome)
    )

    private lazy var downloadsItem = UIBarButtonItem(
        image: UIImage(systemName: "arrow.down.circle"),
        style: .plain,
        target: self,
        action: #selector(showDownloads)
    )

    override func viewDidLoad() {
        super.viewDidLoad()
        GPTWebsiteDataClearDiagnostics.markInterruptedAttemptIfNeeded()
        view.backgroundColor = .systemBackground
        configureLayout()
        configureToolbar()
        let initialURL = ProcessInfo.processInfo.environment["REYNARD_UI_TEST_URL"]
            ?? GPTNavigationPolicy.homeURL.absoluteString
        openSession(at: initialURL)
        observeKeyboard()
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(downloadsDidChange),
            name: .gptDownloadsDidChange,
            object: downloadStore
        )
        updateDownloadsItem()
    }

    deinit {
        NotificationCenter.default.removeObserver(self)
        session.close()
    }

    private func configureLayout() {
        geckoView.translatesAutoresizingMaskIntoConstraints = false
        toolbar.translatesAutoresizingMaskIntoConstraints = false
        progressView.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(geckoView)
        retryButton.translatesAutoresizingMaskIntoConstraints = false
        retryButton.setTitle("页面已停止，点按重新载入", for: .normal)
        retryButton.addTarget(self, action: #selector(reloadPage), for: .touchUpInside)
        retryButton.isHidden = true
        view.addSubview(retryButton)
        view.addSubview(toolbar)
        view.addSubview(progressView)

        let geckoTopConstraint = geckoView.topAnchor.constraint(
            equalTo: view.safeAreaLayoutGuide.topAnchor
        )
        let geckoBottomConstraint = geckoView.bottomAnchor.constraint(equalTo: toolbar.topAnchor)
        self.geckoTopConstraint = geckoTopConstraint
        self.geckoBottomConstraint = geckoBottomConstraint

        NSLayoutConstraint.activate([
            retryButton.centerXAnchor.constraint(equalTo: geckoView.centerXAnchor),
            retryButton.centerYAnchor.constraint(equalTo: geckoView.centerYAnchor),
            retryButton.heightAnchor.constraint(greaterThanOrEqualToConstant: 44),
            geckoTopConstraint,
            geckoView.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            geckoView.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            geckoBottomConstraint,
            progressView.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor),
            progressView.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            progressView.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            toolbar.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            toolbar.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            toolbar.bottomAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor),
        ])
    }

    private func observeKeyboard() {
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(keyboardWillShow(_:)),
            name: UIResponder.keyboardWillShowNotification,
            object: nil
        )
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(keyboardWillHide(_:)),
            name: UIResponder.keyboardWillHideNotification,
            object: nil
        )
    }

    @objc private func keyboardWillShow(_ notification: Notification) {
        guard view.window != nil, presentedViewController == nil, session.isOpen(),
              focusedInputOffset == 0,
              let frameValue = notification.userInfo?[UIResponder.keyboardFrameEndUserInfoKey] as? NSValue else {
            return
        }

        let keyboardFrame = view.convert(frameValue.cgRectValue, from: nil)
        let isDockedAtBottom = keyboardFrame.maxY >= view.bounds.maxY - 1
            && keyboardFrame.width >= view.bounds.width * 0.8
        guard isDockedAtBottom, !session.isInHardwareKeyboardMode() else {
            resetFocusedInputRelocation(using: notification)
            return
        }

        relocateFocusedInput(above: keyboardFrame, using: notification)
    }

    @objc private func keyboardWillHide(_ notification: Notification) {
        resetFocusedInputRelocation(using: notification)
    }

    private func relocateFocusedInput(above keyboardFrame: CGRect, using notification: Notification) {
        view.layoutIfNeeded()
        let unshiftedFrame = geckoView.frame.offsetBy(dx: 0, dy: focusedInputOffset)
        let newOffset = max(0, unshiftedFrame.maxY - keyboardFrame.minY)
        guard abs(newOffset - focusedInputOffset) > 1 else { return }

        focusedInputOffset = newOffset
        updateFocusedInputConstraints()
        animateKeyboardLayout(keyboardAnimation(from: notification))
    }

    private func resetFocusedInputRelocation(using notification: Notification) {
        guard focusedInputOffset != 0 else { return }
        focusedInputOffset = 0
        updateFocusedInputConstraints()
        animateKeyboardLayout(keyboardAnimation(from: notification))
    }

    private func updateFocusedInputConstraints() {
        // Change both constants by the same amount. This translates Gecko's
        // surface without changing its size, keeping IME and touch coordinates stable.
        geckoTopConstraint?.constant = -focusedInputOffset
        geckoBottomConstraint?.constant = -focusedInputOffset
    }

    private func keyboardAnimation(from notification: Notification) -> (TimeInterval, UIView.AnimationOptions) {
        let duration = notification.userInfo?[UIResponder.keyboardAnimationDurationUserInfoKey]
            as? TimeInterval ?? 0.25
        let rawCurve = notification.userInfo?[UIResponder.keyboardAnimationCurveUserInfoKey]
            as? UInt ?? 7
        return (duration, UIView.AnimationOptions(rawValue: rawCurve << 16))
    }

    private func animateKeyboardLayout(_ animation: (TimeInterval, UIView.AnimationOptions)) {
        UIView.animate(
            withDuration: animation.0,
            delay: 0,
            options: [animation.1, .beginFromCurrentState, .allowUserInteraction]
        ) {
            self.view.layoutIfNeeded()
        }
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        // Keep all five actions visible on a 320-point iPod in portrait.
        let title = toolbar.bounds.width < 375 ? "首页" : "Codex 首页"
        if homeItem.title != title { homeItem.title = title }
    }

    private func configureToolbar() {
        backItem.isEnabled = false
        func space() -> UIBarButtonItem {
            UIBarButtonItem(barButtonSystemItem: .flexibleSpace, target: nil, action: nil)
        }
        let reload = UIBarButtonItem(
            barButtonSystemItem: .refresh,
            target: self,
            action: #selector(reloadPage)
        )
        let settings = UIBarButtonItem(
            image: UIImage(systemName: "gearshape") ?? UIImage(systemName: "gear"),
            style: .plain,
            target: self,
            action: #selector(showSettings)
        )
        backItem.accessibilityIdentifier = "codex.back"
        backItem.accessibilityLabel = "返回"
        homeItem.accessibilityIdentifier = "codex.home"
        homeItem.accessibilityLabel = "Codex 首页"
        reload.accessibilityIdentifier = "codex.reload"
        settings.accessibilityIdentifier = "codex.settings"
        settings.accessibilityLabel = "设置"
        downloadsItem.accessibilityIdentifier = "codex.downloads"
        downloadsItem.accessibilityHint = "查看下载，点按已完成的文本或代码可试阅"
        toolbar.items = [backItem, space(), homeItem, space(), reload, space(), downloadsItem, space(), settings]
    }

    private func openSession(at initialURL: String) {
        guard !disconnected, !session.isOpen() else { return }
        retryButton.isHidden = true
        homeItem.isEnabled = true
        backItem.isEnabled = false
        progressView.isHidden = true
        // GeckoSession.close() clears delegates. open() reads their enabled flags.
        session.navigationDelegate = self
        session.progressDelegate = self
        session.contentDelegate = self
        session.permissionDelegate = self
        session.promptDelegate = self
        session.selectionActionDelegate = selectionController
        session.open()
        geckoView.session = session
        if let url = URL(string: initialURL) {
            currentURL = url
        }
        session.load(initialURL)
    }

    func disconnect() {
        disconnected = true
        NotificationCenter.default.removeObserver(self)
        closeSession()
    }

    private func closeSession() {
        hideProgress?.cancel()
        progressView.isHidden = true
        focusedInputOffset = 0
        updateFocusedInputConstraints()
        cancelPromptUI?()
        filePicker?.cancel()
        selectionController.onHideSelectionAction(session: session)
        geckoView.session = nil
        session.close()
        downloadStore.cancelOutstanding()
    }

    private func handleTermination(_ terminated: GeckoSession) {
        guard !disconnected, terminated === session, session.isOpen() else { return }
        closeSession()
        authenticationFlowActive = false
        currentURL = GPTBrowserRecovery.destination(after: currentURL)
        backItem.isEnabled = false
        homeItem.isEnabled = true
        retryButton.isHidden = false
        let visible = view.window?.windowScene?.activationState == .foregroundActive
            && presentedViewController == nil
        if recovery.shouldRetry(visible: visible, uptime: ProcessInfo.processInfo.systemUptime) {
            restoreSession(at: currentURL)
        }
    }

    private func restoreSession(at destination: URL) {
        guard !disconnected, !session.isOpen() else { return }
        // A fresh dispatcher queues the single load until its new window activates.
        session = makeReynardGPTInitialSession()
        activeUserAgentConfiguration = userAgentPolicy.configuration(
            for: GPTNavigationPolicy.homeURL, geckoVersion: GeckoRuntime.version
        )
        openSession(at: destination.absoluteString)
    }

    @objc private func goBack() {
        session.goBack()
    }

    @objc private func showCodexHome() {
        guard session.isOpen() else {
            restoreSession(at: GPTNavigationPolicy.homeURL)
            return
        }
        guard homeItem.isEnabled, !GPTNavigationPolicy.isCodexHome(currentURL) else { return }
        homeItem.isEnabled = false
        updateUserAgent(for: GPTNavigationPolicy.homeURL)
        session.load(GPTNavigationPolicy.homeURL.absoluteString)
    }

    @objc private func reloadPage() {
        guard session.isOpen() else {
            restoreSession(at: currentURL)
            return
        }
        session.reload()
    }

    @objc private func showDownloads() {
        guard presentedViewController == nil else { return }
        let downloads = GPTDownloadsViewController(store: downloadStore)
        let navigation = UINavigationController(rootViewController: downloads)
        present(navigation, animated: true)
    }

    @objc private func downloadsDidChange() {
        updateDownloadsItem()
    }

    private func updateDownloadsItem() {
        let summary = downloadStore.badge
        let highlighted = summary.activeCount > 0 || summary.hasUnviewedCompletedDownloads
        downloadsItem.image = UIImage(
            systemName: highlighted ? "arrow.down.circle.fill" : "arrow.down.circle"
        )
        downloadsItem.accessibilityLabel = "下载"
        downloadsItem.accessibilityValue = summary.activeCount > 0
            ? "\(summary.activeCount) 个下载进行中"
            : "\(summary.totalCount) 个下载"
    }

    @objc private func showSettings() {
        guard presentedViewController == nil else { return }
        let settings = GPTSettingsViewController(
            clearWebsiteData: {
                GPTWebsiteDataCleaner.scheduleProfileReset()
            },
            didClearWebsiteData: { [weak self] in
                self?.session.stop()
                // The pending reset runs at the very beginning of the next
                // launch, before Gecko opens its profile.
                exit(EXIT_SUCCESS)
            }
        )
        let navigation = UINavigationController(rootViewController: settings)
        present(navigation, animated: true)
    }

    private func navigationContext(
        for request: LoadRequest,
        topLevel: Bool = true
    ) -> GPTNavigationContext {
        GPTNavigationContext(
            isTopLevel: topLevel,
            target: request.target == .current ? .current : .newWindow,
            hasUserGesture: request.hasUserGesture || request.isUserInitiatedNavigation,
            isRedirect: request.isRedirect,
            triggerURL: request.triggerUri.flatMap(URL.init(string:)),
            authenticationFlowActive: authenticationFlowActive
        )
    }

    private func evaluate(
        url: URL?,
        context: GPTNavigationContext,
        openExternal: Bool
    ) -> AllowOrDeny {
        switch policy.decision(for: url, context: context) {
        case .allowInApp:
            updateUserAgent(for: url)
            if policy.beginsAuthenticationFlow(url) {
                authenticationFlowActive = true
            }
            return .allow
        case .openExternally:
            if openExternal, let url {
                openInDefaultBrowserOnce(url)
            }
            return .deny
        case .deny:
            return .deny
        }
    }

    private func updateUserAgent(for url: URL?) {
        let configuration = userAgentPolicy.configuration(
            for: url,
            geckoVersion: GeckoRuntime.version
        )
        guard configuration != activeUserAgentConfiguration else { return }
        activeUserAgentConfiguration = configuration

        let currentSettings = session.settings
        session.updateSettings(
            GeckoSessionSettings(
                websiteMode: makeWebsiteModeSetting(for: configuration),
                pageZoom: currentSettings.pageZoom,
                language: currentSettings.language
            )
        )
    }

    private func openInDefaultBrowserOnce(_ url: URL) {
        if let lastExternalOpen,
           lastExternalOpen.url == url,
           Date().timeIntervalSince(lastExternalOpen.date) < 1 {
            return
        }
        lastExternalOpen = (url, Date())
        UIApplication.shared.open(url, options: [:])
    }

    // A failed UIKit presentation would otherwise leave Gecko waiting indefinitely.
    // A nil response means interrupted, never a saved permission denial.
    private func ask<Value>(
        _ controller: UIViewController,
        actions: (@escaping (Value?) -> Void) -> Void
    ) async -> Value? {
        guard !disconnected, viewIfLoaded?.window != nil, presentedViewController == nil,
              cancelPromptUI == nil else { return nil }
        return await withCheckedContinuation { continuation in
            var pending: CheckedContinuation<Value?, Never>? = continuation
            let finish: (Value?) -> Void = { [weak self] result in
                guard let reply = pending else { return }
                pending = nil
                self?.cancelPromptUI = nil
                reply.resume(returning: result)
            }
            cancelPromptUI = { [weak controller] in
                controller?.dismiss(animated: false)
                finish(nil)
            }
            actions(finish)
            present(controller, animated: true)
            if controller.presentingViewController == nil { finish(nil) }
        }
    }

    private func confirm(title: String, message: String?) async -> Bool? {
        let alert = UIAlertController(title: title, message: message, preferredStyle: .alert)
        return await ask(alert) { finish in
            alert.addAction(UIAlertAction(title: "Don’t Allow", style: .cancel) { _ in finish(false) })
            alert.addAction(UIAlertAction(title: "Allow", style: .default) { _ in finish(true) })
        }
    }
}

extension GPTBrowserViewController: NavigationDelegate {
    func onLocationChange(session: GeckoSession, url: String?, permissions: [ContentPermission]) {
        guard self.session === session, session.isOpen(),
              let url = url.flatMap(URL.init(string:)) else { return }
        currentURL = url
        updateUserAgent(for: url)
        if policy.completesAuthenticationFlow(url) {
            authenticationFlowActive = false
        }
    }

    func onCanGoBack(session: GeckoSession, canGoBack: Bool) {
        guard self.session === session, session.isOpen() else { return }
        backItem.isEnabled = canGoBack
    }

    func onLoadRequest(session: GeckoSession, request: LoadRequest) async -> AllowOrDeny {
        guard self.session === session, session.isOpen() else { return .deny }
        return evaluate(
            url: URL(string: request.uri),
            context: navigationContext(for: request),
            openExternal: true
        )
    }

    func onPreNavigation(session: GeckoSession, request: LoadRequest) async -> AllowOrDeny {
        guard self.session === session, session.isOpen() else { return .deny }
        return evaluate(
            url: URL(string: request.uri),
            context: navigationContext(for: request),
            openExternal: true
        )
    }

    func onSubframeLoadRequest(session: GeckoSession, request: LoadRequest) async -> AllowOrDeny {
        .allow
    }

    func onNewSession(
        session: GeckoSession,
        uri: String,
        windowId: String,
        target: LoadRequestTarget
    ) async -> GeckoSession? {
        guard self.session === session, session.isOpen() else { return nil }
        let context = GPTNavigationContext(
            isTopLevel: true,
            target: .newWindow,
            hasUserGesture: true,
            isRedirect: false,
            triggerURL: currentURL,
            authenticationFlowActive: authenticationFlowActive
        )
        let url = URL(string: uri)
        switch policy.decision(for: url, context: context) {
        case .allowInApp:
            updateUserAgent(for: url)
            if policy.beginsAuthenticationFlow(url) {
                authenticationFlowActive = true
            }
            self.session.load(uri)
        case .openExternally:
            if let url { openInDefaultBrowserOnce(url) }
        case .deny:
            break
        }
        return nil
    }
}

extension GPTBrowserViewController: ProgressDelegate {
    func onPageStart(session: GeckoSession, url: String) {
        guard self.session === session, session.isOpen() else { return }
        hideProgress?.cancel()
        progressView.isHidden = false
        progressView.progress = 0.05
    }

    func onProgressChange(session: GeckoSession, progress: Int) {
        guard self.session === session, session.isOpen() else { return }
        progressView.setProgress(Float(progress) / 100, animated: true)
    }

    func onPageStop(session: GeckoSession, success: Bool) {
        guard self.session === session, session.isOpen() else { return }
        homeItem.isEnabled = true
        progressView.setProgress(1, animated: true)
        hideProgress?.cancel()
        let hide = DispatchWorkItem { [weak self] in
            self?.progressView.isHidden = true
            self?.progressView.progress = 0
        }
        hideProgress = hide
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2, execute: hide)
    }
}

extension GPTBrowserViewController: PermissionEmbedderDelegate {
    func permissionDelegate(
        decideContentPermission permission: ContentPermission,
        session: GeckoSession
    ) async -> ContentPermission.Value {
        guard self.session === session, session.isOpen(),
              let requestedPermission = permission.permission else { return .deny }
        switch requestedPermission {
        case .persistentStorage, .storageAccess, .autoplay:
            return .allow
        case .camera, .microphone, .geolocation:
            let host = ContentPermission.permissionHost(from: permission.uri)
            if let allowed = GPTSitePermissionStore.decision(
                for: requestedPermission,
                host: host
            ) {
                let value: ContentPermission.Value = allowed ? .allow : .deny
                PermissionDelegate.setPermission(permission, value: value)
                return value
            }
            guard activePromptID == nil, let allowed = await confirm(
                title: "Allow \(host)?",
                message: "This permission is required by the current ChatGPT page."
            ), self.session === session, session.isOpen() else { return .deny }
            GPTSitePermissionStore.setDecision(allowed, for: requestedPermission, host: host)
            let value: ContentPermission.Value = allowed ? .allow : .deny
            PermissionDelegate.setPermission(permission, value: value)
            return value
        default:
            return .deny
        }
    }

    func permissionDelegate(
        decideMediaPermission request: MediaPermissionRequest,
        session: GeckoSession
    ) async -> Bool {
        guard self.session === session, session.isOpen() else { return false }
        var requested: [ContentPermission.Permission] = []
        if request.videoRequested { requested.append(.camera) }
        if request.audioRequested { requested.append(.microphone) }
        guard !requested.isEmpty else { return false }

        let decisions = requested.map { GPTSitePermissionStore.decision(for: $0, host: request.host) }
        if decisions.contains(where: { $0 == false }) { return false }
        if decisions.allSatisfy({ $0 == true }) { return true }

        let capabilities: String
        switch (request.videoRequested, request.audioRequested) {
        case (true, true): capabilities = "camera and microphone"
        case (true, false): capabilities = "camera"
        case (false, true): capabilities = "microphone"
        case (false, false): return false
        }
        guard activePromptID == nil, let allowed = await confirm(
            title: "Allow \(request.host) to use the \(capabilities)?",
            message: "iOS may show an additional system permission prompt."
        ), self.session === session, session.isOpen() else { return false }
        for permission in requested {
            GPTSitePermissionStore.setDecision(allowed, for: permission, host: request.host)
        }
        return allowed
    }
}

extension GPTBrowserViewController: ContentDelegate {
    func onSlowScript(session: GeckoSession, scriptFileName: String) async -> SlowScriptResponse {
        .resume
    }

    func onCrash(session: GeckoSession) {
        handleTermination(session)
    }

    func onKill(session: GeckoSession) {
        handleTermination(session)
    }

    func onExternalResponse(session: GeckoSession, response: ExternalResponseInfo) async -> Bool {
        guard self.session === session, session.isOpen(), activePromptID == nil,
              let capture = GPTDownloadCapture(localFilePath: response.localFilePath) else { return false }
        let accepted = await confirm(
            title: "Download \(response.filename ?? "file")?",
            message: response.mimeType
        )
        guard accepted == true, self.session === session, session.isOpen() else { return false }
        return downloadStore.begin(
            capture: capture, filename: response.filename,
            url: response.url, mimeType: response.mimeType, contentLength: response.contentLength
        )
    }

    func onExternalResponseProgress(
        session: GeckoSession,
        localFilePath: String,
        bytesReceived: Int64
    ) -> Bool {
        guard self.session === session, session.isOpen() else { return false }
        return downloadStore.update(localFilePath: localFilePath, bytesReceived: bytesReceived)
    }

    func onExternalResponseComplete(session: GeckoSession, localFilePath: String, succeeded: Bool) {
        guard self.session === session, session.isOpen() else { return }
        downloadStore.complete(localFilePath: localFilePath, succeeded: succeeded)
    }
}

extension GPTBrowserViewController: PromptDelegate {
    func onPrompt(session: GeckoSession, request: PromptRequest) async -> PromptResponse? {
        guard !disconnected, self.session === session, session.isOpen(), activePromptID == nil,
              cancelPromptUI == nil, presentedViewController == nil, viewIfLoaded?.window != nil else { return nil }
        activePromptID = request.id
        promptDismissed = false
        defer {
            activePromptID = nil
            filePicker = nil
        }
        let response = await presentPrompt(request)
        // A picker or alert can resume a continuation just before Gecko cancels
        // its prompt. Check again before handing any selected file or text back.
        guard !promptDismissed, !disconnected, self.session === session, session.isOpen() else {
            filePicker?.discardStagedSelection()
            return nil
        }
        return response
    }

    private func presentPrompt(_ request: PromptRequest) async -> PromptResponse? {
        switch request {
        case .alert(let request):
            _ = await confirm(title: request.title, message: request.message)
            return .button(0)
        case .button(let request):
            return await presentButtonPrompt(request)
        case .text(let request):
            return await presentTextPrompt(request)
        case .auth(let request):
            return await presentAuthPrompt(request)
        case .folderUpload:
            return .folderUpload(allowed: await confirm(
                title: "Upload this folder?",
                message: "The selected folder contents will be shared with ChatGPT."
            ) == true)
        case .color(let request):
            return .color(request.value)
        case .dateTime(let request):
            return .dateTime(request.value)
        case .file(let request):
            let picker = GPTFilePicker()
            filePicker = picker
            let result = await picker.present(request: request, from: self)
            return result.map(PromptResponse.files)
        case .choice(let request):
            return await presentChoicePrompt(request)
        case .share(let request):
            return await presentSharePrompt(request)
        }
    }

    private func presentSharePrompt(_ request: SharePromptRequest) async -> PromptResponse {
        var items: [Any] = []
        if !request.text.isEmpty { items.append(request.text) }
        if let value = request.url, !value.isEmpty {
            // Only pass web links to system activities. Never turn a page-supplied
            // file URL into a native attachment.
            guard let url = URL(string: value), let scheme = url.scheme?.lowercased(),
                  ["https", "http"].contains(scheme), url.host?.isEmpty == false else {
                return .share(.failure)
            }
            items.append(url)
        }
        if items.isEmpty, !request.title.isEmpty { items.append(request.title) }
        guard !items.isEmpty else { return .share(.failure) }
        let activity = UIActivityViewController(activityItems: items, applicationActivities: nil)
        if let popover = activity.popoverPresentationController {
            popover.sourceView = geckoView
            popover.sourceRect = CGRect(x: geckoView.bounds.midX, y: geckoView.bounds.midY, width: 1, height: 1)
        }
        let result: SharePromptResult? = await ask(activity) { finish in
            activity.completionWithItemsHandler = { _, completed, _, error in
                let outcome: SharePromptResult = error != nil ? .failure : (completed ? .success : .aborted)
                DispatchQueue.main.async { finish(outcome) }
            }
        }
        return .share(result ?? .aborted)
    }

    func onPromptDismiss(session: GeckoSession, promptId: String) {
        // Delayed Gecko dismissals must not close native downloads, previews or settings.
        guard self.session === session, activePromptID == promptId else { return }
        promptDismissed = true
        filePicker?.cancel()
        cancelPromptUI?()
    }

    private func presentButtonPrompt(_ request: ButtonPromptRequest) async -> PromptResponse? {
        let alert = UIAlertController(title: request.title, message: request.message, preferredStyle: .alert)
        return await ask(alert) { finish in
            let titles = request.buttonTitles + request.customButtonTitles
            for (index, title) in titles.enumerated() {
                alert.addAction(UIAlertAction(title: title, style: index == 1 ? .cancel : .default) { _ in
                    finish(.button(index))
                })
            }
            if titles.isEmpty {
                alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in
                    finish(.button(0))
                })
            }
        }
    }

    private func presentTextPrompt(_ request: TextPromptRequest) async -> PromptResponse? {
        let alert = UIAlertController(title: request.title, message: request.message, preferredStyle: .alert)
        return await ask(alert) { finish in
            alert.addTextField { $0.text = request.value }
            alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in
                finish(nil)
            })
            alert.addAction(UIAlertAction(title: "OK", style: .default) { [weak alert] _ in
                finish(.text(alert?.textFields?.first?.text ?? ""))
            })
        }
    }

    private func presentAuthPrompt(_ request: AuthPromptRequest) async -> PromptResponse? {
        let alert = UIAlertController(title: request.title, message: request.message, preferredStyle: .alert)
        return await ask(alert) { finish in
            alert.addTextField {
                $0.placeholder = "Username"
                $0.text = request.username
                $0.textContentType = .username
            }
            alert.addTextField {
                $0.placeholder = "Password"
                $0.text = request.password
                $0.isSecureTextEntry = true
                $0.textContentType = .password
            }
            alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in
                finish(nil)
            })
            alert.addAction(UIAlertAction(title: "Sign In", style: .default) { [weak alert] _ in
                finish(.auth(
                    username: alert?.textFields?[0].text ?? "",
                    password: alert?.textFields?[1].text ?? ""
                ))
            })
        }
    }

    private func presentChoicePrompt(_ request: SelectPromptRequest) async -> PromptResponse? {
        let choices = request.choices.flatMap { $0.items ?? [$0] }.filter { !$0.separator && !$0.disabled }
        let alert = UIAlertController(title: nil, message: nil, preferredStyle: .actionSheet)
        return await ask(alert) { finish in
            for choice in choices {
                alert.addAction(UIAlertAction(title: choice.label, style: .default) { _ in
                    finish(.choices([choice.id]))
                })
            }
            alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in
                finish(nil)
            })
            if let popover = alert.popoverPresentationController {
                popover.sourceView = geckoView
                popover.sourceRect = request.anchor.rect ?? geckoView.bounds
            }
        }
    }
}
