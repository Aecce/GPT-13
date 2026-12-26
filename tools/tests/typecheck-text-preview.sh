#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
sdk="$(xcrun --sdk iphoneos --show-sdk-path)"
exec xcrun --sdk iphoneos swiftc -target arm64-apple-ios15.0 -sdk "$sdk" -typecheck \
    browser/ReynardGPT/Core/GPTTextPreview.swift \
    browser/ReynardGPT/Core/GPTMarkdownPreview.swift \
    browser/ReynardGPT/Core/GPTHTMLPreview.swift \
    browser/ReynardGPT/App/GPTTextViewController.swift
