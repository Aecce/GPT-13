#!/bin/bash
set -euo pipefail
cd "${1:-.}"
printf 'Source root: %s\n' "$PWD"
core=browser/ReynardGPT/Core
nav=("$core/GPTNavigationPolicy.swift" "$core/GPTUserAgentPolicy.swift" tests/ReynardGPTNavigationPolicyTests.swift)
model=("$core/GPTTextPreview.swift" "$core/GPTMarkdownPreview.swift" "$core/GPTHTMLPreview.swift")
preview=("${model[@]}" tests/GPTTextPreviewTests.swift)
download=("$core/GPTDownloadStore.swift" "${model[@]}" tests/GPTDownloadStoreTests.swift)
viewer=browser/ReynardGPT/App/GPTTextViewController.swift
for f in "${nav[@]}" "${preview[@]}" "${download[@]}" "$viewer"; do
    if [[ ! -f "$f" || ! -s "$f" || ! -r "$f" ]]; then
        printf 'Missing, empty or unreadable: %s\n' "$f" >&2
        exit 66
    fi
done
run() {
    printf 'argv:' >&2
    printf ' %q' "$@" >&2
    printf '\n' >&2
    "$@"
}
run uname -m
run df -h .
version=$(run xcodebuild -version)
printf '%s\n' "$version"
[[ "$version" == $'Xcode 16.4\nBuild version 16F6' ]] || { echo 'Select Xcode 16.4 (16F6)' >&2; exit 69; }
run xcrun swiftc -version
run xcrun --sdk macosx --show-sdk-version
sdk_version=$(run xcrun --sdk iphoneos --show-sdk-version)
echo "iPhoneOS SDK $sdk_version"
[[ "$sdk_version" == 18.5 ]] || { echo 'iOS SDK 18.5 required' >&2; exit 69; }
mac=$(run xcrun --sdk macosx --show-sdk-path)
ios=$(run xcrun --sdk iphoneos --show-sdk-path)
[[ -d "$mac" && -d "$ios" ]] || { echo "Missing SDK" >&2; exit 69; }
tmp=$(mktemp -d "${TMPDIR:-/tmp}/swift-check.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
host=(xcrun --sdk macosx swiftc -sdk "$mac" -swift-version 5 -parse-as-library -Onone)
run "${host[@]}" "${nav[@]}" -o "$tmp/navigation"
run "$tmp/navigation"
run "${host[@]}" "${preview[@]}" -o "$tmp/preview"
run "$tmp/preview"
run "${host[@]}" "${download[@]}" -o "$tmp/download"
run "$tmp/download"
run bash tools/tests/typecheck-text-preview.sh
# Remaining app files import GeckoView directly or transitively. Parse only.
run xcrun swiftc -frontend -parse browser/ReynardGPT/main.swift browser/ReynardGPT/{Core,App,JIT}/*.swift
run python3 -B tools/tests/mac-project.py
echo "Host suites, iOS 15/13 preview typechecks, app syntax and XcodeGen settings passed. No app linked."
