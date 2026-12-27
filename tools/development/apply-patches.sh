#!/bin/zsh

set -euo pipefail

SCRIPT_DIR="${0:A:h}"
ROOT_DIR="${SCRIPT_DIR:h:h}"
SUBMODULE_PATH="engine/firefox"
PATCH_DIR="${ROOT_DIR}/patches"

cd "$ROOT_DIR"

if [[ ! -f "engine/release.txt" ]]; then
	echo "Cannot get Firefox release tag: Missing engine/release.txt."
	exit 1
fi

RELEASE_TAG="$(tr -d '\000\r' < "engine/release.txt" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"

if [[ -z "$RELEASE_TAG" ]]; then
	echo "Cannot get Firefox release tag: engine/release.txt is empty."
	exit 1
fi

if ! git submodule status -- "$SUBMODULE_PATH" >/dev/null 2>&1; then
	echo "Missing submodule $SUBMODULE_PATH. Add it first, then run tools/development/update-gecko.sh."
	exit 1
fi

if ! git -C "$SUBMODULE_PATH" rev-parse -q --verify "$RELEASE_TAG^{commit}" >/dev/null 2>&1; then
	echo "Tag $RELEASE_TAG does not exist in $SUBMODULE_PATH."
	echo "Run tools/development/update-gecko.sh to fetch and checkout the release tag."
	exit 1
fi

RELEASE_COMMIT="$(git -C "$SUBMODULE_PATH" rev-parse "$RELEASE_TAG^{commit}")"
HEAD_COMMIT="$(git -C "$SUBMODULE_PATH" rev-parse HEAD)"

if [[ "$HEAD_COMMIT" != "$RELEASE_COMMIT" ]]; then
	CURRENT_TAG="$(git -C "$SUBMODULE_PATH" describe --tags --exact-match HEAD 2>/dev/null || echo "no-exact-tag")"
	echo "Submodule HEAD ($HEAD_COMMIT, tag: $CURRENT_TAG) does not match engine/release.txt ($RELEASE_TAG -> $RELEASE_COMMIT)."
	echo "Run tools/development/update-gecko.sh to sync the submodule commit before applying patches."
	exit 1
fi

if [[ ! -d "$PATCH_DIR" ]]; then
	echo "Missing patches directory: $PATCH_DIR."
	exit 1
fi

if [[ -n "$(git -C "$SUBMODULE_PATH" status --porcelain)" ]]; then
	echo "$SUBMODULE_PATH has uncommitted changes. Commit, stash, or reset before applying patches."
	exit 1
fi

# Reuse only the offline patch preparation and source-tree checks. The two
# GeckoEditableSupport headers in the patch set have inconsistent path prefixes.
exec python3 -I -B - <<'PY'
from pathlib import Path
import sys
import tempfile

root = Path.cwd()
sys.path.insert(0, str(root / "tools/gecko_ci"))
import driver
from download_source import apply_local

ff = root / "engine/firefox"
driver.require(ff.resolve() == ff and (ff / ".git").exists(),
               "Expected a local Firefox submodule checkout")
driver.require(driver.read("git", "ls-tree", "HEAD", "engine/firefox").split()[:3]
               == ["160000", "commit", driver.REV]
               and (root / "engine/release.txt").read_text().strip() == driver.TAG,
               "Unexpected Firefox tag or gitlink")
driver.require(driver.read("git", "rev-parse", "HEAD:patches") == driver.LOCK["patches"]
               and not driver.read("git", "status", "--porcelain", "--untracked-files=all",
                                   "--", "patches"),
               "Use the reviewed patch set")
with tempfile.TemporaryDirectory(prefix="reynard-patches-") as tmp:
    apply_local(ff, Path(tmp).resolve())
PY
