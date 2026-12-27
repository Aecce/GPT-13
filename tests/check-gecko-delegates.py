#!/usr/bin/env python3
"""Offline source checks for callbacks with no-op Swift protocol defaults.

A method with a wrong label can compile but never run. Compare the actual
protocol requirements to the app implementations and the download wire keys.
These checks deliberately cover the simple signatures below, not Swift syntax
in general. Run typecheck-native-app.py on an Apple SDK as a separate check.
"""

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
GECKO = ROOT / "browser/GeckoView"
APP = ROOT / "browser/ReynardGPT/App"
REQUIRED = {
    "Navigation": ("onLocationChange", "onCanGoBack", "onLoadRequest", "onPreNavigation",
                   "onSubframeLoadRequest", "onNewSession"),
    "Progress": ("onPageStart", "onPageStop", "onProgressChange"),
    "Content": ("onSlowScript", "onCrash", "onKill", "onExternalResponse",
                "onExternalResponseProgress", "onExternalResponseComplete"),
    "Permission": ("permissionDelegate",),
    "Prompt": ("onPrompt", "onPromptDismiss"),
    "SelectionAction": ("onShowSelectionAction", "onHideSelectionAction"),
}


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def signatures(text, name):
    pattern = rf"\bfunc\s+{name}\s*\([^)]*\)(?:\s+async)?(?:\s*->\s*[\w?.]+)?"
    result = set()
    for signature in re.findall(pattern, text):
        # Compare external labels and types. Local parameter names may differ.
        signature = re.sub(r"(\w+)\s+\w+\s*:", r"\1:", signature)
        result.add(re.sub(r"\s+", "", signature))
    return result


def main():
    controller = (APP / "GPTBrowserViewController.swift").read_text()
    selection = (APP / "GPTSelectionController.swift").read_text()
    session = (GECKO / "Session/GeckoSession.swift").read_text()
    before_open = controller.split("private func openSession(", 1)[1].split("session.open()", 1)
    require(len(before_open) == 2, "Missing session.open()")
    count = 0
    for kind, callbacks in REQUIRED.items():
        protocol = "PermissionEmbedderDelegate" if kind == "Permission" else kind + "Delegate"
        source = (GECKO / "Delegates" / (kind + "Delegate.swift")).read_text()
        body = re.search(rf"public protocol {protocol}\b.*?\n}}", source, re.S)
        require(body, f"Missing {protocol} requirements")
        prop = kind[:1].lower() + kind[1:] + "Delegate"
        target = "selectionController" if kind == "SelectionAction" else "self"
        require(f"public var {prop}: {protocol}?" in session, f"Unexpected type of {prop}")
        require(f"session.{prop} = {target}" in before_open[0], f"Missing {prop} before open()")
        implementation = selection if kind == "SelectionAction" else controller
        for method in callbacks:
            expected = signatures(body.group(), method)
            actual = signatures(implementation, method)
            require(expected and expected == actual, f"{protocol}.{method}: {expected} != {actual}")
            count += len(expected)
    print(f"Matched {count} callback signatures and {len(REQUIRED)} delegate bindings before open()")

    for callback in ("onLocationChange", "onCanGoBack", "onPageStart", "onPageStop", "onProgressChange"):
        body = controller.split("func " + callback + "(", 1)[1].split("\n    }", 1)[0]
        require("self.session === session, session.isOpen()" in body, f"Stale callback: {callback}")
    prompt = controller.split("func onPrompt(", 1)[1].split("\n    }", 1)[0]
    dismissed = controller.split("func onPromptDismiss(", 1)[1].split("\n    }", 1)[0]
    require("activePromptID == promptId" in dismissed and "promptDismissed = true" in dismissed
            and 0 <= prompt.find("await presentPrompt(")
            < prompt.find("!promptDismissed, !disconnected, self.session === session, session.isOpen()")
            < prompt.find("filePicker?.discardStagedSelection()")
            < prompt.find("return response"), "Recheck cancellation and discard an undelivered selection")
    present = controller.split("private func presentPrompt(", 1)[1].split("\n    }", 1)[0]
    require("filePicker = nil" not in present and "filePicker = nil" in prompt,
            "Keep the picker until the final session check")
    picker = (APP / "GPTFilePicker.swift").read_text()
    require("controller.presentationController?.delegate = self" in picker
            and "self.panel === presentationController.presentedViewController" in picker,
            "A sheet dismissal must finish only its own picker")
    require(picker.count("self.panel === alert") == 4 and picker.count("self.panel === controller") == 2
            and picker.count("self.panel === picker") == 2,
            "Guard source menu, document and media callbacks before acting on them")
    print("Matched file picker source, dismissal and result guards (source check only)")

    patch = (ROOT / "patches/widget/uikit/ExternalResponseService.mm.patch").read_text()
    delegate = (GECKO / "Delegates/ContentDelegate.swift").read_text()
    for suffix, producer, action, fields in [
        ("", "DispatchExternalResponse", "begin", ["url", "filename", "mimeType", "contentLength"]),
        ("Progress", "DispatchProgress", "update", ["bytesReceived"]),
        ("Complete", "DispatchCompletion", "complete", ["succeeded"]),
    ]:
        event = "GeckoView:ExternalResponse" + suffix
        sender = patch.split("nsresult ExternalResponseListener::" + producer + "(", 1)[1].split("\n+}", 1)[0]
        case = "externalResponse" + suffix
        handler = delegate.split("case ." + case + ":", 1)[1].split("case .", 1)[0]
        method = "onExternalResponse" + suffix
        receiver = controller.split("func " + method + "(", 1)[1].split("\n    }", 1)[0]
        require(f'"{event}"' in sender and f'case {case} = "{event}"' in delegate, f"Bad event {event}")
        require(f"delegate?.{method}(" in handler and f"downloadStore.{action}(" in receiver,
                f"Missing handoff for {event}")
        if not suffix:
            capture = receiver.find("GPTDownloadCapture(localFilePath: response.localFilePath)")
            confirm = receiver.find("await confirm(")
            begin = receiver.find("downloadStore.begin(")
            require(0 <= capture < confirm < begin and "capture: capture" in receiver[begin:],
                    "Pin the suspended capture before confirmation and use it on approval")
        for field in ["localFilePath"] + fields:
            require(f'"{field}"' in sender and f'message?["{field}"]' in handler,
                    f"Missing {field} for {event}")
    print("Matched three download events and their fields from the Gecko patch to the app store calls")


if __name__ == "__main__":
    main()
