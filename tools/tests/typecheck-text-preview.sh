#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
sdk="$(xcrun --sdk iphoneos --show-sdk-path)"
for deployment in 15.0 13.0; do
    set -- xcrun --sdk iphoneos swiftc -typecheck -parse-as-library -swift-version 5 \
        -target "arm64-apple-ios$deployment" -sdk "$sdk" \
        browser/ReynardGPT/Core/GPTTextPreview.swift \
        browser/ReynardGPT/Core/GPTMarkdownPreview.swift \
        browser/ReynardGPT/Core/GPTHTMLPreview.swift \
        browser/ReynardGPT/App/GPTTextViewController.swift
    printf 'argv: <%s>\n' "$@"
    "$@"
done
