#!/bin/bash
set -euo pipefail
cd "${1:-.}"
printf 'Source root: %s\n' "$PWD"
core=browser/ReynardGPT/Core
nav=("$core/GPTNavigationPolicy.swift" "$core/GPTUserAgentPolicy.swift" tests/ReynardGPTNavigationPolicyTests.swift)
model=("$core/GPTTextPreview.swift" "$core/GPTMarkdownPreview.swift" "$core/GPTHTMLPreview.swift")
preview=("${model[@]}" tests/GPTTextPreviewTests.swift)
viewer=browser/ReynardGPT/App/GPTTextViewController.swift
for f in "${nav[@]}" "${preview[@]}" "$viewer"; do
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
run xcodebuild -version
run xcrun swiftc -version
run xcrun --sdk macosx --show-sdk-version
run xcrun --sdk iphoneos --show-sdk-version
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
run xcrun --sdk iphoneos swiftc -typecheck -swift-version 5 -target arm64-apple-ios15.0 -sdk "$ios" "${model[@]}" "$viewer"
echo "Both macOS test executables passed. UIKit typecheck only. No app built."
