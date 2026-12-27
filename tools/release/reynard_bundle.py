"""Project-specific checks shared by unsigned link diagnostics and TIPA verification."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import plistlib
import re
import stat
import subprocess
from dataclasses import replace
from pathlib import Path

from artifacts import APP, BIN, ROOT, THEME, sha
from macho import DYLIB, EXECUTE, TARGET, closure, inspect, require

MAIN = "ReynardGPT"
EXT = "PlugIns/Reynard Helper.appex"
HELPER = EXT + "/Reynard Helper"
FW = "Frameworks/GeckoView.framework"
GECKO = FW + "/GeckoView"
RUNTIME = FW + "/Frameworks/"
XUL = "Frameworks/XUL"
JIT = "ts_ptrace_jit"
LIBS = {"Frameworks/lib" + lib + ".dylib" for lib in (
    "mozglue", "nss3", "freebl3", "softokn3", "lgpllibs", "mozavcodec", "mozavutil",
    "gkcodecs", "mozinference",
)}
NOTICES = ("LICENSE", "LICENSE.firefox", "NOTICE.md")
ATTR = "Attribution/"
MANIFEST = ATTR + "manifest.json"
TAG = "FIREFOX_153_0_4_RELEASE"
REV = "c178247e1dfea52241a6b18b18cf3a00f8da935c"
CAPTURE_GUARD = "tools/gecko_ci/guard/ExternalResponseService.mm.diff"
PATCHSET = "cd10c65b642f402132d94fcb66d083ddf8b789a5a387e82846a82bf6c9850670"
PATCHED_TREE = "0c3b3e4793e27b32763c438496a87b51d02884ce"
EXCLUDE = ("Test*", "test_*", "*_unittest", "certutil", "pk12util", "xpcshell", "nsinstall",
           "gmp-fake", "gmp-fakeopenh264", "dependentlibs.list.gtest", ".lldbinit", ".purgecaches")


class Unique(dict):
    def __setitem__(self, key, value):
        require(key not in self, f"duplicate key {key!r}")
        super().__setitem__(key, value)


def read_json(path):
    def unique_pairs(pairs):
        require(len(dict(pairs)) == len(pairs), f"duplicate JSON key in {path}")
        return dict(pairs)

    require(path.stat().st_size <= 1 << 20, f"oversized metadata {path}")
    obj = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_pairs)
    require(isinstance(obj, dict), f"expected JSON object in {path}")
    return obj


def fingerprint(value):
    # Match the canonical encoding used by tools/gecko_ci/driver.py.
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def git(*args):
    return subprocess.check_output(["git", "-C", ROOT, *args], text=True, timeout=60).strip()


def require_visible_sources(query, *paths):
    # git diff/status can silently ignore tracked files with these index flags.
    # -v emits H for ordinary cached entries, S for skip-worktree and lowercase
    # tags for assume-unchanged. Release inputs must be fully materialized.
    entries = query("ls-files", "-v", "--", *paths)
    require(entries and not re.search(r"^(?!H )", entries, re.M),
            "require complete source inputs without hidden Git index flags")


def references():
    require((ROOT / "engine/release.txt").read_text().strip() == TAG, "unreviewed Firefox tag")
    revision = git("rev-parse", "HEAD")
    require(re.fullmatch("[0-9a-f]{40}", revision), "missing project commit")
    gitlink = git("ls-tree", "HEAD", "engine/firefox")
    require(gitlink.split()[:3] == ["160000", "commit", REV], "Firefox pin mismatch")
    inputs = (*NOTICES, "patches", CAPTURE_GUARD, "engine/release.txt", "browser/Configuration/Reynard.xcconfig",
              "browser/project-reynardgpt.yml", "browser/Scripts/AddGecko.sh", "browser/GeckoView",
              "browser/Helper", "browser/ReynardGPT", "browser/Reynard/JIT/Unsandboxed",
              "browser/Compatibility", "browser/Reynard/Shared")
    require_visible_sources(git, *inputs)
    require(not git("status", "--porcelain", "--untracked-files=all", "--", *inputs),
            "use a clean checkout of the referenced sources and notices")
    files = [*(ROOT / "patches").rglob("*.patch"), ROOT / CAPTURE_GUARD]
    require(len(files) == 315 and all(p.is_file() and p.resolve() == p for p in files),
            "missing or linked Firefox patch set input")
    patches = {p.relative_to(ROOT).as_posix(): sha(p) for p in files}
    require(fingerprint(patches) == PATCHSET, "unexpected Firefox patch set")
    return dict(project=revision, rev=REV, tag=TAG, patches=PATCHSET)


def verify_firefox_checkout(firefox):
    """Check the actual working copy before packaging, not just the parent gitlink."""
    require(firefox.resolve(strict=True) == firefox and (firefox / ".git").exists(),
            "missing Firefox checkout")

    def query(*args):
        return git("-C", str(firefox), *args)

    require(Path(query("rev-parse", "--show-toplevel")).resolve() == firefox
            and query("rev-parse", "HEAD") == REV, "unexpected Firefox checkout revision")
    require(query("write-tree") == PATCHED_TREE, "unexpected patched Firefox tree")
    require_visible_sources(query)
    require(not query("diff", "--no-ext-diff", "--name-only", "--")
            and not query("ls-files", "--others", "--exclude-standard"),
            "unreviewed Firefox source changes")


def collect(root: Path, *, app=False, prefix=""):
    """Index regular files in a copied bundle, refusing links and special files."""
    require(stat.S_ISDIR(root.lstat().st_mode), f"expected directory {root}")
    files = {}
    for name in root.iterdir():
        mode = name.lstat().st_mode
        relative = prefix + name.name
        if stat.S_ISDIR(mode):
            if app:
                check_member(relative)
            files.update(collect(name, app=app, prefix=relative + "/"))
        else:
            require(stat.S_ISREG(mode), f"non-regular bundle member {name}")
            files[relative] = name
    return files


def required(files, name):
    require(name in files and files[name].stat().st_size > 0, f"missing or empty {name}")
    return files[name]


def check_info(files, name, expected):
    path = required(files, name)
    require(path.stat().st_size <= 1 << 20, f"oversized plist {name}")
    value = plistlib.loads(path.read_bytes(), dict_type=Unique)
    require(isinstance(value, dict), f"bad plist {name}")
    for key, wanted in expected.items():
        require(value.get(key) == wanted, f"{name}: unexpected {key}")
    require(value.get("DTPlatformName", "iphoneos") == "iphoneos", f"{name}: expected iphoneos")
    return value


def metadata(files):
    bundle = "com.jkleissjl.gpt13"
    version = os.environ.get("REYNARDGPT_VERSION", "0.1.26")
    require(re.fullmatch(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?", version), "invalid expected app version")
    common = dict(MinimumOSVersion="13.0", CFBundleSupportedPlatforms=["iPhoneOS"])
    main = check_info(files, "Info.plist", dict(
        **common, CFBundleIdentifier=bundle, CFBundleDisplayName="GPT", CFBundleName="GPT",
        CFBundleShortVersionString=version, CFBundleExecutable=MAIN, CFBundlePackageType="APPL"))
    family = main.get("UIDeviceFamily")
    family = family if isinstance(family, list) else [family]
    require(any(type(item) is int and item == 1 for item in family), "missing iPhone/iPod touch device family")
    capabilities = main.get("UIRequiredDeviceCapabilities", [])
    if isinstance(capabilities, list):
        require(all(isinstance(item, str) and item for item in capabilities),
                "invalid required device capabilities")
        capabilities = dict.fromkeys(capabilities, True)
    require(isinstance(capabilities, dict) and all(type(v) is bool for v in capabilities.values()),
            "invalid required device capabilities")
    require(not capabilities.get("telephony", False) and capabilities.get("arm64", True),
            "device capabilities exclude iPod touch")
    scenes = main.get("UIApplicationSceneManifest")
    require(isinstance(scenes, dict) and scenes.get("UIApplicationSupportsMultipleScenes") is False,
            "expected single-scene app")
    roles = scenes.get("UISceneConfigurations")
    windows = roles.get("UIWindowSceneSessionRoleApplication") if isinstance(roles, dict) else None
    require(isinstance(windows, list) and len(windows) == 1 and isinstance(windows[0], dict)
            and windows[0].get("UISceneDelegateClassName") == "ReynardGPT.GPTSceneDelegate",
            "missing or unexpected scene delegate")
    build = main.get("CFBundleVersion")
    require(isinstance(build, str) and re.fullmatch("[1-9][0-9]*", build), "invalid app build number")
    helper = check_info(files, EXT + "/Info.plist", dict(
        **common, CFBundleIdentifier=bundle + ".helper", CFBundlePackageType="XPC!",
        CFBundleShortVersionString=version, CFBundleVersion=build, CFBundleExecutable="Reynard Helper"))
    extension = helper.get("NSExtension")
    require(isinstance(extension, dict)
            and extension.get("NSExtensionPointIdentifier") == "com.apple.ar.viewer"
            and extension.get("NSExtensionPrincipalClass") == "ReynardHelperMain",
            "missing or invalid Helper extension entry point")
    service = helper.get("XPCService")
    require(isinstance(service, dict) and service.get("ServiceType") == "Application"
            and service.get("_MultipleInstances") is True and service.get("_ProcessType") == "App",
            "invalid Helper XPC service")
    check_info(files, FW + "/Info.plist", dict(
        **common, CFBundleIdentifier=bundle + ".geckoview", CFBundlePackageType="FMWK",
        CFBundleExecutable="GeckoView"))
    urls = main.get("CFBundleURLTypes")
    require(isinstance(urls, list) and any(isinstance(u, dict) and u.get("CFBundleURLSchemes") == ["gpt13"]
                                           for u in urls), "missing gpt13 URL scheme")
    for key in ("NSCameraUsageDescription", "NSMicrophoneUsageDescription", "NSPhotoLibraryUsageDescription"):
        require(isinstance(main.get(key), str) and main[key].strip(), f"missing {key}")
    icons = main.get("CFBundleIcons", {})
    require(isinstance(icons, dict) and isinstance(icons.get("CFBundlePrimaryIcon"), dict)
            and icons["CFBundlePrimaryIcon"].get("CFBundleIconName") == "AppIcon", "missing AppIcon")
    required(files, "Assets.car")
    with required(files, "AppIcon60x60@2x.png").open("rb") as icon:
        require(icon.read(8) == b"\x89PNG\r\n\x1a\n", "invalid app icon")
    return build


def excluded(name):
    return any(fnmatch.fnmatchcase(p, pattern) for p in name.split("/") for pattern in EXCLUDE)


def resources(files, detached):
    chrome = required(files, RUNTIME + "chrome.manifest")
    require(chrome.stat().st_size <= 16 << 20, "oversized chrome.manifest")
    if not detached:
        lines = chrome.read_text(encoding="utf-8").splitlines()
        require(any(line.split() == ["resource", "default-theme", "file:default-theme/"] for line in lines),
                "missing default theme registration")
    required(files, RUNTIME + "defaults/pref/mobile.js")
    theme = read_json(required(files, RUNTIME + "default-theme/manifest.json"))
    require(theme.get("browser_specific_settings") == {"gecko": {"id": "default-theme@mozilla.org"}}
            and theme.get("icons", {}) == {"32": "icon.svg"}, "invalid default theme manifest")
    required(files, RUNTIME + "default-theme/icon.svg")
    for name in files:
        check_member(name)


def check_member(name):
    parts = name.split("/")
    require(not any(p in (".DS_Store", "__MACOSX") or p.startswith("._") for p in parts),
            f"unexpected Mac metadata {name}")
    require("openin" not in name.casefold(), f"unexpected OpenIn component {name}")
    require(all(not p.casefold().endswith((".app", ".appex", ".framework", ".xpc"))
                or "/".join(parts[:i + 1]) in (EXT, FW) for i, p in enumerate(parts)),
            f"unexpected embedded code bundle {name}")
    if parts[0] not in ("Frameworks", "PlugIns"):
        require(not any(s in name.casefold() for s in ("bookmark", "homepage", "sidebar")),
                f"generic browser UI {name}")
    if name.startswith(RUNTIME):
        require(not excluded(name[len(RUNTIME):]), f"unexpected build tool or test {name}")


def audit(files, *, detached=False, package=False):
    build = metadata(files)
    resources(files, detached)
    kinds = {MAIN: EXECUTE, HELPER: EXECUTE, GECKO: DYLIB, XUL: DYLIB, **dict.fromkeys(LIBS, DYLIB)}
    if package:
        kinds[JIT] = EXECUTE
    else:
        require(JIT not in files, "unexpected pre-packaging JIT helper")
    for tool in ("pingsender", "plugin-container"):
        if RUNTIME + tool in files:
            kinds[RUNTIME + tool] = EXECUTE
    for name in kinds:
        required(files, name)
    images = {}
    for name, path in files.items():
        image = inspect(path)  # independent of suffix and executable permission
        if image is None:
            require(name not in kinds and not name.casefold().endswith(".dylib"), f"expected Mach-O {name}")
            continue
        if name in kinds:
            require(image.kind == kinds[name], f"wrong Mach-O file type {name}")
        if name.casefold().endswith(".dylib"):
            require(image.kind == DYLIB, f"invalid dylib {name}")
        if image.kind == EXECUTE:
            require(name in kinds and path.stat().st_mode & stat.S_IXUSR, f"unexpected or non-executable {name}")
        if name in (MAIN, HELPER, GECKO, JIT):
            require(image.minimum == TARGET, f"{name}: deployment target must be exactly 13.0.0")
        if package:
            require(image.signature, f"missing LC_CODE_SIGNATURE {name}")
        images[name] = image
    closure(images, files, MAIN, HELPER, {GECKO, XUL})
    return build, images


def manifest(files):
    # Generated before ldid signs three binaries. The outer SHA-256 covers
    # those binaries and the manifest too. References do not prove reproducibility.
    inventory = {name: sha(path) for name, path in files.items()
                 if name not in (MAIN, HELPER, JIT, MANIFEST)}
    return dict(format=1, references=references(), resources_sha256=fingerprint(inventory),
                notices={name: sha(ROOT / name) for name in NOTICES})


def notices(files, prefix):
    for name in NOTICES:
        require(sha(required(files, prefix + name)) == sha(ROOT / name), f"notice mismatch {name}")


def verify_manifest(files):
    notices(files, ATTR)
    found = read_json(required(files, MANIFEST))
    require(fingerprint(found) == fingerprint(manifest(files)), "manifest or resource digest mismatch")


def runtime_layout(binaries, theme):
    """Mirror the AddGecko.sh copy filters without creating or modifying an app."""
    result = {}
    for name, path in binaries.items():
        if "/" not in name and (name == "XUL" or name.endswith(".dylib")):
            result["Frameworks/" + name] = path
        elif not excluded(name) and not name.endswith(".dylib") and name.split("/")[-1] != "XUL":
            result[RUNTIME + name] = path
    for name, path in theme.items():
        result[RUNTIME + "default-theme/" + name] = path
    return result


def same_range(source, copied, bounds):
    # Compare large binaries without reading the entire XUL image into memory.
    start, end = bounds
    with source.open("rb") as first, copied.open("rb") as second:
        first.seek(start)
        second.seek(start)
        remaining = end - start
        while remaining:
            n = min(remaining, 1 << 20)
            block = first.read(n)
            if len(block) != n or block != second.read(n):
                return False
            remaining -= n
    return True


def same_payload(source, copied, original, staged):
    """Permit a new terminal signature, preserving every other payload byte."""
    if not staged.signature:
        return (not original.signature and original.payload_end == staged.payload_end
                and same_range(source, copied, (0, original.payload_end)))
    start = original.unsigned_header_end + 16
    if start > original.text_range[0]:
        return False
    if not original.signature:
        # A newly inserted load command must occupy unused header padding.
        with source.open("rb") as stream:
            stream.seek(original.unsigned_header_end)
            if stream.read(16) != bytes(16):
                return False
    if staged.payload_end != original.payload_end:
        # A signature may need up to 15 bytes of zero alignment padding.
        padding = staged.payload_end - original.payload_end
        if original.signature or padding != (-original.payload_end) % 16:
            return False
        with copied.open("rb") as stream:
            stream.seek(original.payload_end)
            if stream.read(padding) != bytes(padding):
                return False
    return same_range(source, copied, (start, original.payload_end))


def verify_copy(root, files, images):
    """Compare staging to trusted local build inputs before generating the manifest."""
    firefox = root / "engine/firefox"
    require(firefox.resolve(strict=True) == firefox, "unexpected Firefox input location")

    def inputs(folder, parents=()):
        # mach may make symlinks into its source or objdir. Restrict all reads
        # to that checkout and reject filesystem cycles as well as external links.
        folder = folder.resolve(strict=True)
        require(folder.is_relative_to(firefox) and folder not in parents and len(parents) < 64,
                f"unsafe Gecko input directory {folder}")
        result = {}
        for member in folder.iterdir():
            if excluded(member.name):
                continue
            path = member.resolve(strict=True)
            require(path.is_relative_to(firefox), f"external Gecko input {member}")
            if path.is_dir():
                for key, value in inputs(path, (*parents, folder)).items():
                    result[member.name + "/" + key] = value
            else:
                require(path.is_file(), f"invalid Gecko input {member}")
                result[member.name] = path
        return result

    expected = runtime_layout(inputs(root / BIN), inputs(root / THEME))
    require({XUL, *LIBS} <= expected.keys(), "incomplete Gecko build inputs")
    for name, source in expected.items():
        require(name in files, f"missing copied Gecko input {name}")
        if name in images:
            # AddGecko signs the destination, so whole-file hashes can differ.
            original, staged = inspect(source), images[name]
            require(original and replace(original, signature=staged.signature,
                                         payload_end=staged.payload_end) == staged,
                    f"Gecko image metadata changed {name}")
            require(same_payload(source, files[name], original, staged),
                    f"Gecko code or data changed {name}")
        elif name == RUNTIME + "chrome.manifest":
            registration = b"resource default-theme file:default-theme/\n"
            require(source.read_bytes() + registration == files[name].read_bytes(),
                    "unexpected chrome.manifest copy")
        else:
            require(sha(source) == sha(files[name]), f"changed Gecko resource {name}")
    for name in files:
        if name.startswith(RUNTIME):
            require(name in expected, f"unexpected runtime file {name}")


def diagnostic(work, expected_dist, expected_engine):
    """Check the original unsigned-diagnostics.tar layout without assembling an app."""
    meta = collect(work / "diagnostic")
    require(set(meta) == {*NOTICES, "commit.txt", "engine.json"}, "unexpected diagnostic metadata")
    notices(meta, "")
    refs = references()
    commit = required(meta, "commit.txt")
    require(commit.stat().st_size == 106 and commit.read_bytes() == f"{refs['project']}\n{expected_dist}\n".encode(),
            "diagnostic project or dist SHA mismatch")
    info = read_json(required(meta, "engine.json"))
    require(fingerprint(info) == expected_engine, "engine fingerprint mismatch")
    require(all(info.get(k) == refs[k] for k in ("tag", "rev", "patches"))
            and info.get("driver") == sha(ROOT / "tools/gecko_ci/driver.py")
            and info.get("workflow") == sha(ROOT / ".github/workflows/gecko-manual.yml"),
            "unexpected engine inputs")
    files = collect(work / APP, app=True)

    for name, path in runtime_layout(collect(work / BIN), collect(work / THEME)).items():
        require(name not in files, f"ambiguous diagnostic overlay {name}")
        files[name] = path
    return audit(files, detached=True)
