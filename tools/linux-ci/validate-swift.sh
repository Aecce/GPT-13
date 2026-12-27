#!/usr/bin/env bash
# Compile the same Foundation-only production sources and suites as validate-macos.sh.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $(uname -s) == Linux ]] || { echo 'Linux host required' >&2; exit 69; }
core=browser/ReynardGPT/Core
nav=("$core/GPTNavigationPolicy.swift" "$core/GPTUserAgentPolicy.swift" tests/ReynardGPTNavigationPolicyTests.swift)
preview=("$core/GPTTextPreview.swift" "$core/GPTMarkdownPreview.swift" "$core/GPTHTMLPreview.swift" tests/GPTTextPreviewTests.swift)
download=("$core/GPTDownloadStore.swift" "$core/GPTTextPreview.swift" "$core/GPTMarkdownPreview.swift" "$core/GPTHTMLPreview.swift" tests/GPTDownloadStoreTests.swift)
for source in "${nav[@]}" "${preview[@]}" "${download[@]}"; do
    [[ -f $source && -s $source && -r $source && ! -L $source ]] || {
        echo "Missing or invalid source: $source" >&2
        exit 66
    }
done
compiler=$(type -P swiftc) || {
    echo 'swiftc not found. No Linux Swift tests ran.' >&2
    exit 69
}
"$compiler" --version
tmp=$(mktemp -d "${TMPDIR:-/tmp}/gpt13-host.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
export TMPDIR="$tmp"
flags=(-swift-version 5 -parse-as-library -Onone -module-cache-path "$tmp/modules")
echo 'Running navigation and user-agent policies'
"$compiler" "${flags[@]}" "${nav[@]}" -o "$tmp/navigation"
"$tmp/navigation"
echo 'Running local text, UTF-8, Markdown, static HTML and lifecycle checks'
"$compiler" "${flags[@]}" "${preview[@]}" -o "$tmp/preview"
"$tmp/preview"
echo 'Running download ownership and preview lifecycle checks'
"$compiler" "${flags[@]}" "${download[@]}" -o "$tmp/download"
"$tmp/download"
echo 'Linux Swift host tests passed. UIKit, iOS and Gecko were not built or tested.'
