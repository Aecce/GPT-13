#!/bin/sh

set -eu
umask 022  # mktemp keeps the staging root private while bundles retain normal permissions.

SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)"
ROOT_DIR="$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd -P)"
ARCHIVE_PATH="$ROOT_DIR/dist/ReynardGPT.xcarchive"
ARCHIVE_APP="$ARCHIVE_PATH/Products/Applications/ReynardGPT.app"
OUTPUT_PATH="$ROOT_DIR/dist/ReynardGPT-TrollStore.tipa"

case "$ROOT_DIR" in
	/Volumes/*/*) ;;
	*) echo "The Reynard repository is not on an external volume."; exit 1 ;;
esac
if [ ! -w "$ROOT_DIR" ]; then
	echo "The external Reynard repository is not writable."
	exit 1
fi

if [ ! -d "$ARCHIVE_APP" ] || [ -L "$ROOT_DIR/dist" ] || [ -L "$ARCHIVE_APP" ]; then
	echo "Missing or unsafe archive app. Run tools/release/build-reynardgpt.sh first."
	exit 1
fi
if [ -L "$OUTPUT_PATH" ] || [ -d "$OUTPUT_PATH" ]; then
	echo "Refusing an unsafe output path."
	exit 1
fi

LDID_PATH="$(command -v ldid || true)"
case "$LDID_PATH" in
	/*) ;;
	*) echo "Missing ldid on an absolute PATH."; exit 1 ;;
esac
CLANG_PATH="$(/usr/bin/xcrun --sdk iphoneos --find clang)"
SDK_PATH="$(/usr/bin/xcrun --sdk iphoneos --show-sdk-path)"
WORK_DIR="$(mktemp -d "$ROOT_DIR/dist/.reynardgpt.XXXXXXXX")"
trap 'rm -rf "$WORK_DIR"' EXIT
trap 'exit 1' HUP INT TERM
PAYLOAD_APP="$WORK_DIR/Payload/ReynardGPT.app"
CANDIDATE="$WORK_DIR/ReynardGPT-TrollStore.tipa"
mkdir "$WORK_DIR/Payload"
cp -R "$ARCHIVE_APP" "$PAYLOAD_APP"

# Validate the archived IDs instead of silently repairing an unrelated archive.
# Add attribution before the original signing steps, never to signed output.
python3 -I -B "$SCRIPT_DIR/verify_reynardgpt.py" prepare "$PAYLOAD_APP"
HELPER_BINARY="$PAYLOAD_APP/PlugIns/Reynard Helper.appex/Reynard Helper"

"$CLANG_PATH" \
	-arch arm64 \
	-isysroot "$SDK_PATH" \
	-miphoneos-version-min=13.0 \
	-Os \
	"$ROOT_DIR/browser/Reynard/JIT/Unsandboxed/ptrace_jit.c" \
	-o "$PAYLOAD_APP/ts_ptrace_jit"
chmod 0755 "$PAYLOAD_APP/ts_ptrace_jit"

"$LDID_PATH" -S"$ROOT_DIR/browser/Reynard/JIT/Unsandboxed/ptrace_jit.entitlements" \
	"$PAYLOAD_APP/ts_ptrace_jit"
"$LDID_PATH" -S"$ROOT_DIR/browser/ReynardGPT/Entitlements/ReynardGPTHelper.private.entitlements" \
	"$HELPER_BINARY"
"$LDID_PATH" -S"$ROOT_DIR/browser/ReynardGPT/Entitlements/ReynardGPT.private.entitlements" \
	"$PAYLOAD_APP/ReynardGPT"

(
	cd "$WORK_DIR"
	/usr/bin/zip -qry "$CANDIDATE" Payload -x '._*' -x '.DS_Store' -x '__MACOSX/*'
)

# Only replace the local output after checking exactly the bytes we will move.
# This newly measured digest must be recorded independently for later checks.
DIGEST="$(/usr/bin/shasum -a 256 "$CANDIDATE")"
DIGEST=${DIGEST%% *}
sh "$SCRIPT_DIR/verify-reynardgpt-tipa.sh" "$CANDIDATE" --sha256 "$DIGEST"
mv -f "$CANDIDATE" "$OUTPUT_PATH"
echo "Created local TrollStore candidate: $OUTPUT_PATH"
echo "Record for later verification: REYNARDGPT_TIPA_SHA256=$DIGEST"
