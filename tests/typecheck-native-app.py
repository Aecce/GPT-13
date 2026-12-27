#!/usr/bin/env python3
"""Check the actual Swift framework, app, extension and UI tests without XUL.

    python3 tests/typecheck-native-app.py --fetch
    python3 tests/typecheck-native-app.py --firefox /path/to/pristine/firefox --inputs-only

The default source is a pristine engine/firefox directory. --fetch reads just
two public header blobs. All staging, including patches, stays in a temp dir.
--inputs-only verifies inputs on Linux. It never reports a compiler result.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
BROWSER = ROOT / "browser"
FIREFOX = "c178247e1dfea52241a6b18b18cf3a00f8da935c"
# SHA-256 of pristine and patched headers at the pinned submodule revision.
HEADERS = {
    "widget/uikit/GeckoViewSwiftSupport.h": (
        "ba143f815b2eb7b527a0557ad4ca6339a852275a7035cee6bffba147b1e44373",
        "88d5d9215808d1a8a683d971b520a26d7645079b952febbc2b53699a24b82ad8",
    ),
    "toolkit/xre/IOSBootstrap.h": (
        "91f3448be890691b76bfae8376c1c11dff2c1185cab7897643243de1a98bec4c",
        "8157d33637237ceb70165e857cd12347dca4419d1d37e1d1db24e658491fb006",
    ),
    "widget/uikit/GeckoViewRuntimeSupport.h": (
        None,
        "44598acdcc08d064619a22c05aa5028d51fe9d779e32c26ca71e93e16e341a48",
    ),
}


def check(data, digest, name):
    if sha256(data).hexdigest() != digest:
        raise SystemExit(f"Unexpected header contents: {name}")


def verify_firefox_pin():
    link = subprocess.check_output(["git", "ls-tree", "HEAD", "engine/firefox"],
                                   cwd=ROOT, text=True).split()
    if link[:3] != ["160000", "commit", FIREFOX]:
        raise SystemExit("Firefox gitlink has changed. Revalidate the header pins.")


def prepare(work, args):
    verify_firefox_pin()
    headers = work / "GeckoView.framework/Headers"
    headers.mkdir(parents=True)
    for name in ("GeckoView/View/GeckoView.h", "GeckoView/Runtime/GeckoRuntimeBridge.h",
                 "Helper/ExtensionBridge.h", "Reynard/Shared/Utils.h"):
        shutil.copyfile(BROWSER / name, headers / Path(name).name)
    # The patched headers are included via GECKO_DIST/include, not part of
    # the framework's four public headers in project.pbxproj.
    include = work / "include/GeckoView"
    include.mkdir(parents=True)
    for name, (before, after) in HEADERS.items():
        source = work / name
        if before:
            if args.fetch:
                url = f"https://raw.githubusercontent.com/mozilla-firefox/firefox/{FIREFOX}/{name}"
                with urlopen(url, timeout=30) as response:
                    data = response.read(16384)
            else:
                original = args.firefox / name
                if not original.is_file():
                    raise SystemExit(f"Missing {original}. Supply --firefox with pristine headers or use --fetch.")
                data = original.read_bytes()
            check(data, before, name)
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(data)
        patch = ROOT / "patches" / (name + ".patch")
        subprocess.run(["git", "apply", "--include=" + name, patch], cwd=work, check=True)
        check(source.read_bytes(), after, name)
        shutil.copyfile(source, include / source.name)
        print(f"Verified {name} {after}", flush=True)
    modules = headers.parent / "Modules"
    (modules / "GeckoView.swiftmodule").mkdir(parents=True)
    (modules / "module.modulemap").write_text(
        'framework module GeckoView { umbrella header "GeckoView.h" export * module * { export * } }\n'
    )
    return headers.parent, include


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument("--firefox", type=Path, default=ROOT / "engine/firefox")
    sources.add_argument("--fetch", action="store_true")
    parser.add_argument("--inputs-only", action="store_true")
    args = parser.parse_args()
    if not args.inputs_only and not shutil.which("xcrun"):
        parser.error("The compiler check requires macOS and Xcode with iPhoneOS SDK")
    framework = sorted((BROWSER / "GeckoView").rglob("*.swift"))
    app = sorted((BROWSER / "ReynardGPT").rglob("*.swift"))
    helper = BROWSER / "Helper/Helper.swift"
    bridge = BROWSER / "ReynardGPT/Bridging/ReynardGPT-Bridging-Header.h"
    tests = sorted((ROOT / "tests/ReynardGPTUITests").glob("*.swift"))
    required = [helper, bridge, BROWSER / "Compatibility/xpc/xpc.h",
                BROWSER / "ReynardGPT/App/GPTBrowserViewController.swift",
                BROWSER / "ReynardGPT/main.swift", BROWSER / "GeckoView/Session/GeckoSession.swift"]
    if not tests or not all(p.is_file() for p in required):
        raise SystemExit("Missing app, framework, bridge, helper or UI test sources")
    print(f"Swift inputs: GeckoView {len(framework)}, app {len(app)}, helper 1, UI tests {len(tests)}")
    with tempfile.TemporaryDirectory(prefix="gpt-native-") as temp:
        work = Path(temp)
        template, include = prepare(work, args)
        if args.inputs_only:
            print("Inputs only. No Swift compilation, linking or device tests.")
            return
        xcrun = ["xcrun", "--sdk", "iphoneos"]
        sdk = subprocess.check_output(xcrun + ["--show-sdk-path"], text=True).strip()
        platform = Path(subprocess.check_output(xcrun + ["--show-sdk-platform-path"], text=True).strip())
        subprocess.run(xcrun + ["swiftc", "--version"], check=True)
        for deployment in ("15.0", "13.0"):
            target = "arm64-apple-ios" + deployment
            print(f"Checking {target} using {sdk}", flush=True)
            build = work / deployment
            framework_dir = build / template.name
            shutil.copytree(template, framework_dir)
            swift = xcrun + ["swiftc", "-swift-version", "5", "-target", target, "-sdk", sdk,
                             "-module-cache-path", build / "cache", "-F", build]
            for directory in (BROWSER / "Compatibility", include.parent, include,
                              BROWSER / "GeckoView", framework_dir / "Headers"):
                swift.extend(["-Xcc", "-I" + str(directory)])
            output = framework_dir / "Modules/GeckoView.swiftmodule/arm64-apple-ios.swiftmodule"
            subprocess.run(swift + ["-module-name", "GeckoView", "-parse-as-library",
                                    "-application-extension", "-import-underlying-module",
                                    "-emit-module", "-emit-module-path", output] + framework, check=True)
            check_app = swift + ["-typecheck", "-import-objc-header", bridge]
            subprocess.run(check_app + ["-module-name", "ReynardGPT"] + app, check=True)
            subprocess.run(check_app + ["-module-name", "Reynard_Helper", "-parse-as-library",
                                       "-application-extension", helper], check=True)
            subprocess.run(swift + ["-typecheck", "-parse-as-library", "-module-name", "ReynardGPTUITests",
                                    "-F", platform / "Developer/Library/Frameworks",
                                    "-I", platform / "Developer/usr/lib"] + tests, check=True)
        print("Swift type checks passed. No engine build, link or device execution.")


if __name__ == "__main__":
    main()
