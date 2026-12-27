#!/usr/bin/env python3
"""Local fixtures only. No SDK, network, private keys, installation or signing.

Run with --require-llvm to require the independent Clang + ld64.lld cases.
All other Mach-O images and package metadata are explicitly synthetic.
"""
from __future__ import annotations

import io
import json
import os
import plistlib
import shutil
import stat
import struct
import subprocess as sp
import sys
import tarfile
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import artifacts as ar
import macho as m
import reynard_bundle as b
import verify_reynardgpt as gate

ROOT = ar.ROOT
APP_RPATH = "@executable_path/Frameworks"
EXT_RPATH = "@executable_path/../../Frameworks"
GECKO_ID = "@rpath/GeckoView.framework/GeckoView"
CLANG, LLD = shutil.which("clang"), shutil.which("ld64.lld")
if "--require-llvm" in sys.argv:
    sys.argv.remove("--require-llvm")
    if not (CLANG and LLD):
        sys.exit("--require-llvm needs clang and ld64.lld on PATH")


def write(path, data, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)
    return path


def command(code, text, offset=12):
    raw = text.encode() + b"\0"
    length = (offset + len(raw) + 7) & ~7
    return (struct.pack("<III", code, length, offset).ljust(offset, b"\0") + raw).ljust(length, b"\0")


def fake(kind=m.DYLIB, *, platform=2, cpu=m.ARM64, subtype=0, minimum=m.TARGET,
         deps=(), paths=(), identity="@rpath/libFixture.dylib", signature=True, extra=(), signature_size=16):
    """Simulated load-command fixtures. Zero data and no usable code signature."""
    link_size = 16 + (signature_size if signature else 0)
    cmds = [
        struct.pack("<II16sQQQQIIII", m.LC_SEGMENT_64, 152, b"__TEXT", 0, 4096, 0, 4096, 5, 5, 1, 0)
        + struct.pack("<16s16sQQ8I", b"__text", b"__TEXT", 2048, 64, 2048, 2, 0, 0, 0, 0, 0, 0),
        struct.pack("<II16sQQQQIIII", m.LC_SEGMENT_64, 72, b"__LINKEDIT", 4096, link_size, 4096, link_size, 1, 1, 0, 0),
    ]
    if minimum is not None:
        cmds.append(struct.pack("<6I", m.LC_BUILD_VERSION, 24, platform, minimum, m.TARGET, 0))
    if kind == m.DYLIB:
        cmds.append(command(m.LC_ID_DYLIB, identity, 24))
    elif kind == m.EXECUTE:
        cmds.extend((command(0xE, "/usr/lib/dyld"), struct.pack("<IIQQ", 0x80000028, 24, 2048, 0)))
    cmds.extend(command(0xC, dep, 24) for dep in deps)
    cmds.extend(command(m.LC_RPATH, path) for path in paths)
    if signature:
        cmds.append(struct.pack("<4I", m.LC_CODE_SIGNATURE, 16, 4112, signature_size))
    cmds.extend(extra)
    raw = b"".join(cmds)
    return (struct.pack("<8I", 0xFEEDFACF, cpu, subtype, kind, len(cmds), len(raw), 4, 0)
            + raw).ljust(4096 + link_size, b"\0")


def metadata(root):
    specs = [
        ("", "ReynardGPT/Resources", "com.jkleissjl.gpt13", b.MAIN),
        (b.EXT, "Helper", "com.jkleissjl.gpt13.helper", "Reynard Helper"),
        (b.FW, "GeckoView", "com.jkleissjl.gpt13.geckoview", "GeckoView"),
    ]
    for dest, source, bundle, exe in specs:
        data = plistlib.loads((ROOT / "browser" / source / "Info.plist").read_bytes())
        data.update(CFBundleIdentifier=bundle, CFBundleExecutable=exe, CFBundleVersion="17",
                    CFBundleShortVersionString="0.1.26", MinimumOSVersion="13.0",
                    DTPlatformName="iphoneos", CFBundleSupportedPlatforms=["iPhoneOS"])
        if not dest:
            scenes = data["UIApplicationSceneManifest"]["UISceneConfigurations"]
            window = scenes["UIWindowSceneSessionRoleApplication"][0]
            window["UISceneDelegateClassName"] = window["UISceneDelegateClassName"].replace(
                "$(PRODUCT_MODULE_NAME)", b.MAIN)
            data["UIDeviceFamily"] = [1, 2]
            data["CFBundleIcons"] = {"CFBundlePrimaryIcon": {"CFBundleIconName": "AppIcon"}}
        elif dest == b.FW:
            data["CFBundlePackageType"] = "FMWK"
        write(root / dest / "Info.plist", plistlib.dumps(data, fmt=plistlib.FMT_BINARY))
    write(root / "Assets.car", b"fixture")
    write(root / "AppIcon60x60@2x.png", b"\x89PNG\r\n\x1a\nfixture")
    runtime = root / b.RUNTIME
    write(runtime / "defaults/pref/mobile.js", b"// preference fixture")
    write(runtime / "chrome.manifest", b"resource default-theme file:default-theme/\n")
    write(runtime / "default-theme/manifest.json", json.dumps({
        "browser_specific_settings": {"gecko": {"id": "default-theme@mozilla.org"}},
        "icons": {"32": "icon.svg"},
    }).encode())
    write(runtime / "default-theme/icon.svg", b"<svg/>")


def simulated(root):
    metadata(root)
    for name, path in ((b.MAIN, APP_RPATH), (b.HELPER, EXT_RPATH)):
        write(root / name, fake(m.EXECUTE, deps=[GECKO_ID], paths=[path]), 0o755)
    write(root / b.GECKO, fake(identity=GECKO_ID, deps=["@rpath/XUL"]))
    write(root / b.XUL, fake(identity="@rpath/XUL", deps=["@loader_path/libmozglue.dylib"]))
    for name in b.LIBS:
        write(root / name, fake(identity="@rpath/" + Path(name).name))


def package_data(root):
    for name in b.NOTICES:
        write(root / b.ATTR / name, (ROOT / name).read_bytes())
    write(root / b.MANIFEST, json.dumps(b.manifest(b.collect(root))).encode())
    write(root / b.JIT, fake(m.EXECUTE), 0o755)


def detached(root, work):
    """Arrange an unsigned diagnostic fixture exactly as driver.bundle() does."""
    for name in b.NOTICES:
        write(work / "diagnostic" / name, (ROOT / name).read_bytes())
    info = b.references()
    project = info.pop("project")
    info.update(driver=ar.sha(ROOT / "tools/gecko_ci/driver.py"),
                workflow=ar.sha(ROOT / ".github/workflows/gecko-manual.yml"))
    write(work / "diagnostic/engine.json", json.dumps(info).encode())
    write(work / "diagnostic/commit.txt", (project + "\n" + "b" * 64 + "\n").encode())
    for name, path in b.collect(root).items():
        if name.startswith(b.RUNTIME + "default-theme/"):
            target = work / ar.THEME / path.name
        elif name.startswith(b.RUNTIME):
            target = work / ar.BIN / name[len(b.RUNTIME):]
        elif name == b.XUL or name.endswith(".dylib"):
            target = work / ar.BIN / path.name
        else:
            target = work / ar.APP / name
        write(target, path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
    write(work / ar.BIN / "chrome.manifest", b"manifest chrome/fixture.manifest\n")
    return b.fingerprint(info)


def diagnostic_tar(work):
    path = work.parent / "unsigned-diagnostics.tar"
    with tarfile.open(path, "w") as archive:
        for root in ("diagnostic", ar.APP, ar.BIN, ar.THEME):
            archive.add(work / root, arcname=root)
    return path


def zip_data(entries):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive, warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        for name, data, mode in entries:
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = mode << 16
            archive.writestr(info, data)
    out.seek(0)
    return out


class Scratch(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=ar.safe_dir(ROOT / ".build-cache"),
                                                prefix="fixture with spaces-")
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.app = self.tmp / "Fixture.app"
        self.work = self.tmp / "diagnostic fixture"

    def inspect(self, data):
        return m.inspect(write(self.tmp / "sample with spaces", data))

    def run_cli(self, script, *args):
        interpreter = [sys.executable, "-I", "-B"] if script.endswith(".py") else ["sh"]
        return sp.run([*interpreter, str(HERE / script), *args], cwd=self.tmp, capture_output=True, text=True,
                      timeout=60, env={k: v for k, v in os.environ.items() if k != "REYNARDGPT_TIPA_SHA256"})


class SyntheticMachO(Scratch):
    def test_platform_architecture_and_target(self):
        self.assertEqual(self.inspect(fake(minimum=m.MAX_IOS)).minimum, m.MAX_IOS)
        for kwargs, reason in [
            ({"platform": 1}, "device platform"), ({"platform": 7}, "device platform"),
            ({"platform": 6}, "device platform"), ({"cpu": 0x01000007}, "plain arm64"),
            ({"subtype": 2}, "plain arm64"), ({"subtype": 0x80000002}, "plain arm64"),
            ({"minimum": 0}, "minOS"), ({"minimum": m.MAX_IOS + 1}, "minOS"),
            ({"minimum": 16 << 16}, "minOS"), ({"minimum": None}, "missing LC_BUILD_VERSION"),
            ({"kind": 1}, "linked Mach-O"), ({"identity": "/tmp/XUL"}, "install name"),
            ({"identity": "@loader_path/../../libFixture.dylib"}, "install name"),
            ({"identity": "@rpath//XUL"}, "install name"),
        ]:
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(m.Invalid, reason):
                self.inspect(fake(**kwargs))

    def test_conflicting_legacy_truncated_and_fat(self):
        for raw in [
            fake(extra=[struct.pack("<6I", m.LC_BUILD_VERSION, 24, 7, m.TARGET, m.TARGET, 0)]),
            fake(extra=[struct.pack("<4I", 0x25, 16, m.TARGET, m.TARGET)]),
            fake(extra=[struct.pack("<II", 0xC, 0)]),
            fake(extra=[struct.pack("<4I", m.LC_RPATH, 16, 255, 0)]),
            fake(extra=[struct.pack("<II", 0x27, 8)]),
            fake(extra=[struct.pack("<II", 0x8000FFFF, 8)]),
            fake(extra=[struct.pack("<6I", 0x2C, 24, 0, 0, 1, 0)]),
            fake().replace(b"__text", b"__data"),
            fake()[:7], fake()[:-1], *(magic + b"\0" * 100 for magic in m.MACH_MAGICS),
        ]:
            with self.subTest(prefix=raw[:4]), self.assertRaises(m.Invalid):
                self.inspect(raw)

    def test_import_types_and_spaces(self):
        dep = "@rpath/Library With Spaces.dylib"
        img = self.inspect(fake(extra=[command(code, dep, 24) for code in m.LOADS]))
        self.assertEqual(img.dependencies, (dep,) * len(m.LOADS))
        self.assertIsNone(self.inspect(b"plain resource"))


class SyntheticBundle(Scratch):
    def setUp(self):
        super().setUp()
        simulated(self.app)

    def check(self, **kwargs):
        return b.audit(b.collect(self.app), **kwargs)

    def test_complete_package_shape_and_strict_signature_presence(self):
        package_data(self.app)
        build, images = self.check(package=True)
        self.assertEqual(build, "17")
        self.assertEqual(len(images), 14)
        b.verify_manifest(b.collect(self.app))
        write(self.app / "Assets.car", b"changed")
        with self.assertRaisesRegex(m.Invalid, "resource digest"):
            b.verify_manifest(b.collect(self.app))
        write(self.app / "other.bin", fake(signature=False))
        with self.assertRaisesRegex(m.Invalid, "LC_CODE_SIGNATURE"):
            self.check(package=True)

    def test_non_executable_and_extensionless_payload(self):
        for image, reason in [(fake(platform=7), "device platform"), (fake(subtype=2), "plain arm64"),
                              (fake(minimum=16 << 16), "minOS"),
                              (fake(deps=["@rpath/unbundled.dylib"]), "unresolved")]:
            with self.subTest(reason=reason), self.assertRaisesRegex(m.Invalid, reason):
                write(self.app / "images/opaque.dat", image, 0o644)
                self.check()

    def test_missing_component_or_pretend_dylib(self):
        for name in [b.MAIN, b.HELPER, b.GECKO, b.XUL, *sorted(b.LIBS), "Assets.car",
                     b.RUNTIME + "chrome.manifest", b.RUNTIME + "default-theme/icon.svg",
                     b.RUNTIME + "default-theme/manifest.json", b.RUNTIME + "defaults/pref/mobile.js"]:
            path = self.app / name
            before, mode = path.read_bytes(), stat.S_IMODE(path.stat().st_mode)
            path.unlink()
            with self.subTest(name=name), self.assertRaisesRegex(m.Invalid, "missing or empty"):
                self.check()
            write(path, before, mode)
        write(self.app / "Frameworks/libmozglue.dylib", b"not Mach-O")
        with self.assertRaisesRegex(m.Invalid, "expected Mach-O"):
            self.check()

    def test_helper_metadata_and_modes(self):
        path = self.app / b.EXT / "Info.plist"
        obj = plistlib.loads(path.read_bytes())
        for key, value in [("CFBundleExecutable", "Other"), ("MinimumOSVersion", "13.0.1"),
                           ("CFBundleSupportedPlatforms", ["iPhoneSimulator"]), ("CFBundleVersion", "77"),
                           ("NSExtension", {}), ("XPCService", {}), ("CFBundleIdentifier", "example.invalid")]:
            with self.subTest(key=key), self.assertRaises(m.Invalid):
                write(path, plistlib.dumps({**obj, key: value}))
                self.check()
        write(path, plistlib.dumps(obj))
        (self.app / b.HELPER).chmod(0o644)
        with self.assertRaisesRegex(m.Invalid, "non-executable"):
            self.check()

    def test_ipod_touch_compatibility_and_empty_unexpected_bundle(self):
        path = self.app / "Info.plist"
        doc = plistlib.loads(path.read_bytes())
        for value in ([2], [True], None, ["1"]):
            write(path, plistlib.dumps({**doc, "UIDeviceFamily": value}, fmt=plistlib.FMT_BINARY))
            with self.subTest(value=value), self.assertRaisesRegex(m.Invalid, "iPod touch"):
                self.check()
        (self.app / "PlugIns/Unexpected.appex").mkdir()
        with self.assertRaisesRegex(m.Invalid, "unexpected embedded code"):
            b.collect(self.app, app=True)

    def test_ipod_capabilities_and_scene_entry(self):
        path = self.app / "Info.plist"
        doc = plistlib.loads(path.read_bytes())
        key = "UIRequiredDeviceCapabilities"
        for capabilities in (["arm64"], {"telephony": False, "arm64": True}):
            write(path, plistlib.dumps({**doc, key: capabilities}))
            self.check()
        for capabilities in (["telephony"], {"telephony": True}, {"arm64": False}, {"arm64": 1},
                             ["arm64", 42], "arm64"):
            write(path, plistlib.dumps({**doc, key: capabilities}))
            with self.subTest(value=capabilities), self.assertRaisesRegex(m.Invalid, "capabilities"):
                self.check()
        scenes = doc["UIApplicationSceneManifest"]
        for bad in ({}, {**scenes, "UIApplicationSupportsMultipleScenes": True},
                    {**scenes, "UISceneConfigurations": {}},
                    {**scenes, "UISceneConfigurations": {"UIWindowSceneSessionRoleApplication": [
                        {"UISceneDelegateClassName": "OldApp.SceneDelegate"}]}}):
            write(path, plistlib.dumps({**doc, "UIApplicationSceneManifest": bad}))
            with self.subTest(value=bad), self.assertRaisesRegex(m.Invalid, "scene"):
                self.check()

    def test_exact_deployment_and_exclusions(self):
        for name in ["OpenIn/data", "Homepage.storyboard", "PlugIns/Unknown.appex/Info.plist",
                     b.RUNTIME + "certutil", b.RUNTIME + "gmp-fake/config"]:
            path = write(self.app / name, b"unexpected")
            with self.subTest(name=name), self.assertRaises(m.Invalid):
                self.check()
            path.unlink()
        write(self.app / b.MAIN, fake(m.EXECUTE, minimum=m.TARGET + 1), 0o755)
        with self.assertRaisesRegex(m.Invalid, "exactly"):
            self.check()

    def test_separate_loader_context_and_cycle(self):
        write(self.app / b.XUL, fake(identity="@rpath/XUL",
                                     deps=["@loader_path/libmozglue.dylib", "@rpath/With Spaces.dylib"]))
        write(self.app / "Frameworks/With Spaces.dylib",
              fake(identity="@rpath/With Spaces.dylib", deps=["@rpath/XUL"]))
        self.check()
        write(self.app / b.HELPER, fake(m.EXECUTE, deps=[GECKO_ID], paths=[APP_RPATH]), 0o755)
        with self.assertRaisesRegex(m.Invalid, "Reynard Helper.*unresolved"):
            self.check()

    def test_missing_or_unsafe_dependencies(self):
        for dep in ["@rpath/Missing.dylib", "@loader_path/../../escape", "@rpath/../XUL",
                    "@executable_path/Assets.car", "@executable_path/Frameworks/No.dylib",
                    "/System/Library/../tmp/tool", "/usr/lib/../../tmp/x", "/opt/homebrew/lib/libx.dylib",
                    "@rpath/libswiftUnknown.dylib", "@rpath/libswiftCore.dylib", "relative"]:
            with self.subTest(dep=dep), self.assertRaises(m.Invalid):
                write(self.app / b.XUL, fake(identity="@rpath/XUL", deps=[dep]))
                self.check()
        write(self.app / b.XUL, fake(identity="@rpath/XUL", paths=["/usr/lib/swift"], deps=[
            "@rpath/libswiftCore.dylib", "/usr/lib/libSystem.B.dylib", "/System/Library/Frameworks/A.framework/A"]))
        self.check()

    def test_wrong_dylib_install_name(self):
        write(self.app / b.XUL, fake(identity="@rpath/unrelated"))
        with self.assertRaisesRegex(m.Invalid, "mismatched dylib install name"):
            self.check()

    def test_needs_real_gecko_link_not_just_files(self):
        write(self.app / b.MAIN, fake(m.EXECUTE), 0o755)
        with self.assertRaisesRegex(m.Invalid, "unlinked Gecko"):
            self.check()

    def test_verify_gecko_copy_and_optional_helpers(self):
        detached(self.app, self.work)
        binary = self.work / ar.BIN
        write(self.app / b.RUNTIME / "chrome.manifest",
              (binary / "chrome.manifest").read_bytes() + b"resource default-theme file:default-theme/\n")
        write(binary / "certutil", b"excluded")
        source_data = write(self.work / "engine/firefox/helper.data", b"resource")
        (binary / "alias.data").symlink_to(source_data)
        write(self.app / b.RUNTIME / "alias.data", source_data.read_bytes())
        files = b.collect(self.app)
        _, images = self.check()
        b.verify_copy(self.work, files, images)
        for tool in ("plugin-container", "pingsender"):
            source = write(binary / tool, fake(m.EXECUTE, signature=False), 0o755)
            with self.subTest(tool=tool), self.assertRaisesRegex(m.Invalid, "missing copied"):
                b.verify_copy(self.work, files, images)
            copied = write(self.app / b.RUNTIME / tool, fake(m.EXECUTE), 0o755)
            b.verify_copy(self.work, b.collect(self.app), self.check()[1])
            copied.unlink()
            source.unlink()
        source_data.write_bytes(b"tampered")
        with self.assertRaisesRegex(m.Invalid, "changed Gecko resource"):
            b.verify_copy(self.work, files, images)
        (binary / "unexpected-link").symlink_to(self.app / b.MAIN)
        with self.assertRaisesRegex(m.Invalid, "external Gecko input"):
            b.verify_copy(self.work, files, images)

    def test_code_change_with_unchanged_load_commands(self):
        detached(self.app, self.work)
        write(self.app / b.RUNTIME / "chrome.manifest",
              (self.work / ar.BIN / "chrome.manifest").read_bytes() + b"resource default-theme file:default-theme/\n")
        original = (self.app / b.XUL).read_bytes()
        write(self.app / b.XUL, original[:2048] + b"!" + original[2049:])
        with self.assertRaisesRegex(m.Invalid, "code or data changed"):
            b.verify_copy(self.work, b.collect(self.app), self.check()[1])

    def test_signature_changes_must_preserve_link_data_and_padding(self):
        detached(self.app, self.work)
        source, staged = self.work / ar.BIN / "XUL", self.app / b.XUL
        write(self.app / b.RUNTIME / "chrome.manifest",
              (self.work / ar.BIN / "chrome.manifest").read_bytes() + b"resource default-theme file:default-theme/\n")

        def compare():
            b.verify_copy(self.work, b.collect(self.app), self.check()[1])

        # Simulate growth of the signature alone, never a real Apple signature.
        signed = fake(identity="@rpath/XUL", signature_size=32)[:-32] + b"S" * 32
        write(staged, signed)
        write(source, fake(identity="@rpath/XUL"))
        compare()
        unsigned = fake(identity="@rpath/XUL", signature=False)
        write(source, unsigned)
        compare()
        end = m.inspect(source).unsigned_header_end
        write(source, unsigned[:end] + b"X" + unsigned[end+1:])
        with self.assertRaises(m.Invalid):
            compare()
        write(source, unsigned)
        write(staged, signed[:4096] + b"X" + signed[4097:])
        with self.assertRaises(m.Invalid):
            compare()
        write(staged, signed + b"unaccounted")
        with self.assertRaises(m.Invalid):
            compare()
        # Shorten the unsigned __LINKEDIT by seven bytes. A new signature
        # can align the payload to 16 only by adding zero padding.
        short = bytearray(unsigned[:-7])
        segment = short.index(b"__LINKEDIT") - 8
        struct.pack_into("<Q", short, segment + 48, 9)
        write(source, short)
        write(staged, signed)
        compare()
        write(staged, signed[:4105] + b"X" + signed[4106:])
        with self.assertRaises(m.Invalid):
            compare()
        write(source, signed)
        write(staged, unsigned)
        with self.assertRaises(m.Invalid):
            compare()

    def test_missing_gitlink_or_wrong_patch_digest(self):
        with patch.object(b, "git", side_effect=["a" * 40, ""]):
            with self.assertRaisesRegex(m.Invalid, "Firefox pin"):
                b.references()
        with patch.object(b, "PATCHSET", "f" * 64):
            with self.assertRaisesRegex(m.Invalid, "patch set"):
                b.references()

    def test_project_bridge_sources_must_be_clean(self):
        # Use separate Git state. The repository under test is left untouched.
        root = self.tmp / "local project"
        sp.run(["git", "clone", "--quiet", "--no-local", "--no-recurse-submodules",
                ROOT, root], check=True)
        sp.run(["git", "-C", root, "remote", "remove", "origin"], check=True)
        with patch.object(b, "ROOT", root):
            b.references()
            for name in ("Compatibility/xpc/xpc.h", "Reynard/Shared/Utils.h", "Reynard/Shared/Utils.m"):
                path = root / "browser" / name
                data = path.read_bytes()
                path.write_bytes(data + b"\n// local change\n")
                with self.subTest(name=name), self.assertRaisesRegex(m.Invalid, "clean checkout"):
                    b.references()
                path.write_bytes(data)
            sp.run(["git", "-C", root, "update-index", "--assume-unchanged",
                    "browser/Reynard/Shared/Utils.m"], check=True)
            path.write_bytes(data + b"\n// hidden change\n")
            with self.assertRaisesRegex(m.Invalid, "index flags"):
                b.references()

    def test_downstream_capture_guard_is_required(self):
        self.assertEqual(b.references()["patches"],
                         "cd10c65b642f402132d94fcb66d083ddf8b789a5a387e82846a82bf6c9850670")
        self.assertEqual(b.PATCHED_TREE, "0c3b3e4793e27b32763c438496a87b51d02884ce")
        with patch.object(b, "CAPTURE_GUARD", "tools/gecko_ci/missing.diff"):
            with self.assertRaisesRegex(m.Invalid, "missing or linked Firefox patch"):
                b.references()

    def test_actual_engine_checkout_must_match(self):
        # A tiny independent repository exercises Git. No Firefox checkout or SDK required.
        path = self.tmp / "engine" / "firefox"
        path.mkdir(parents=True)
        with self.assertRaisesRegex(m.Invalid, "missing Firefox checkout"):
            b.verify_firefox_checkout(path)

        def git(*args):
            return sp.check_output(["git", "-C", path, *args], text=True).strip()

        git("init", "-q")
        source = write(path / "source", b"base")
        git("add", "source")
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "-qm", "base")
        with self.assertRaisesRegex(m.Invalid, "checkout revision"):
            b.verify_firefox_checkout(path)
        source.write_bytes(b"patched")
        git("add", "source")
        with patch.object(b, "REV", git("rev-parse", "HEAD")):
            with self.assertRaisesRegex(m.Invalid, "patched Firefox tree"):
                b.verify_firefox_checkout(path)
            with patch.object(b, "PATCHED_TREE", git("write-tree")):
                b.verify_firefox_checkout(path)
                for flag in ("assume-unchanged", "skip-worktree"):
                    git("update-index", "--" + flag, "--", "source")
                    source.write_bytes(b"hidden")
                    with self.subTest(flag=flag), self.assertRaisesRegex(m.Invalid, "index flags"):
                        b.verify_firefox_checkout(path)
                    source.write_bytes(b"patched")
                    git("update-index", "--no-" + flag, "--", "source")
                source.write_bytes(b"unstaged")
                with self.assertRaisesRegex(m.Invalid, "source changes"):
                    b.verify_firefox_checkout(path)
                source.write_bytes(b"patched")
                write(path / "untracked", b"extra")
                with self.assertRaisesRegex(m.Invalid, "source changes"):
                    b.verify_firefox_checkout(path)

    def test_manifest_notices_and_source_checks(self):
        package_data(self.app)
        files = b.collect(self.app)
        for name in b.NOTICES:
            path = files[b.ATTR + name]
            original = path.read_bytes()
            path.write_bytes(b"changed")
            with self.subTest(name=name), self.assertRaisesRegex(m.Invalid, "notice mismatch"):
                b.verify_manifest(files)
            path.write_bytes(original)
        obj = b.read_json(files[b.MANIFEST])
        obj["references"]["project"] = "0" * 40
        files[b.MANIFEST].write_text(json.dumps(obj))
        with self.assertRaisesRegex(m.Invalid, "manifest"):
            b.verify_manifest(files)
        files[b.MANIFEST].write_text('{"format":1,"format":1}')
        with self.assertRaisesRegex(m.Invalid, "duplicate"):
            b.verify_manifest(files)


class ArchiveAndToolChecks(Scratch):
    def test_reject_unsafe_zip_members(self):
        regular = stat.S_IFREG | 0o644
        item = (ar.PAYLOAD + "/Info.plist", b"data", regular)
        groups = [
            [(name, b"x", regular)] for name in (
                "../outside", ar.PAYLOAD + "/../outside", "/absolute", "Payload/Other.app/Info.plist",
                ar.PAYLOAD + "//empty", ar.PAYLOAD + "/bad\\name", ar.PAYLOAD + "/a\nb",
            )
        ] + [
            [(ar.PAYLOAD + "/link", b"../outside", stat.S_IFLNK | 0o777)],
            [(ar.PAYLOAD + "/fifo", b"", stat.S_IFIFO | 0o644)],
            [item, item], [item, (ar.PAYLOAD + "/info.plist", b"x", regular)],
            [(ar.PAYLOAD + "/é/icon", b"x", regular), (ar.PAYLOAD + "/e\u0301/y", b"x", regular)],
        ]
        for i, rows in enumerate(groups):
            with self.subTest(rows=rows), self.assertRaises(m.Invalid):
                ar.unpack(zip_data(rows), self.tmp / str(i), False)
        with patch.object(ar, "LIMIT", 2), self.assertRaisesRegex(m.Invalid, "size limit"):
            ar.unpack(zip_data([item]), self.tmp / "large", False)
        self.assertFalse((self.tmp / "outside").exists())

    def test_staging_refuses_links_and_untrusted_cache(self):
        write(self.app / "file", b"data")
        (self.app / "alias").symlink_to(self.app / "file")
        with self.assertRaisesRegex(m.Invalid, "non-regular"):
            b.collect(self.app)
        (self.tmp / "cache").symlink_to(self.app)
        with self.assertRaisesRegex(m.Invalid, "unsafe work"):
            ar.safe_dir(self.tmp / "cache")
        with self.assertRaisesRegex(m.Invalid, "ZIP local header"):
            ar.unpack(io.BytesIO(b"tar data"), self.work, False)

    def test_zip_in_memory_no_installable_output(self):
        simulated(self.app)
        package_data(self.app)
        fixture = zip_data([(ar.PAYLOAD + "/" + n, p.read_bytes(), p.stat().st_mode)
                            for n, p in b.collect(self.app).items()])
        ar.unpack(fixture, self.work, False)
        files = b.collect(self.work / ar.PAYLOAD)
        b.audit(files, package=True)
        b.verify_manifest(files)
        self.assertFalse(files[b.XUL].stat().st_mode & 0o111)

    @unittest.skipUnless(shutil.which("zip"), "Info-ZIP is optional for this fixture")
    def test_real_zip_unix_permissions_and_directory_entries(self):
        # Stream a deliberately incomplete ZIP directly to memory.
        write(self.tmp / ar.PAYLOAD / "Frameworks/without-x", b"data")
        write(self.tmp / ar.PAYLOAD / "program", b"placeholder", 0o755)
        data = sp.check_output(["zip", "-qry", "-", "Payload"], cwd=self.tmp, timeout=15)
        ar.unpack(io.BytesIO(data), self.work, False)
        files = b.collect(self.work / ar.PAYLOAD)
        self.assertEqual(stat.S_IMODE(files["Frameworks/without-x"].stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(files["program"].stat().st_mode), 0o755)

    def test_tar_links_and_escape(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.REGTYPE):
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode="w") as tar:
                info = tarfile.TarInfo("diagnostic/../../escaped")
                info.type = kind
                info.linkname = "other"
                tar.addfile(info)
            data.seek(0)
            with self.subTest(kind=kind), self.assertRaises(m.Invalid):
                ar.unpack(data, self.work, True)

    def test_digest_and_diagnostic_provenance(self):
        simulated(self.app)
        engine = detached(self.app, self.work)
        tar = diagnostic_tar(self.work)
        exact = ar.sha(tar)
        for bad in ("", exact[:12], " " + exact, exact + "\n", exact.upper(), "a" * 64):
            with self.subTest(bad=bad), self.assertRaises(m.Invalid):
                with ar.artifact(tar, bad, diagnostic=True):
                    self.fail("accepted an invalid artifact SHA")
        with ar.artifact(tar, exact, diagnostic=True) as unpacked:
            b.diagnostic(unpacked, "b" * 64, engine)
            for dist, fp in (("c" * 64, engine), ("b" * 64, "c" * 64)):
                with self.subTest(dist=dist), self.assertRaises(m.Invalid):
                    b.diagnostic(unpacked, dist, fp)
            (unpacked / "diagnostic/NOTICE.md").write_text("wrong")
            with self.assertRaisesRegex(m.Invalid, "notice mismatch"):
                b.diagnostic(unpacked, "b" * 64, engine)
        self.assertFalse(unpacked.exists())
        with self.assertRaisesRegex(m.Invalid, "changed during"):
            with ar.artifact(tar, exact, diagnostic=True):
                tar.write_bytes(b"new data")
        result = self.run_cli("verify-reynardgpt-tipa.sh", tar, "--sha256", ar.sha(tar))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("regular .tipa", result.stderr)

    def test_no_implicit_digest_or_signature_skip(self):
        for args in ((), ("--skip-signatures",), ("--sha256", "abcdef")):
            result = self.run_cli("verify-reynardgpt-tipa.sh", *args)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("passed", result.stdout)
        if sys.platform != "darwin":
            with self.assertRaisesRegex(m.Invalid, "requires macOS"):
                gate.tools()
            result = self.run_cli("create-reynardgpt-tipa.sh")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("external volume", result.stdout)

    def test_mocked_signature_tools_require_all_binaries_and_exact_types(self):
        # Unit-level tool contracts only. These stubs are never exposed to the CLI.
        simulated(self.app)
        package_data(self.app)
        write(self.app / "Frameworks/without-execute-bit", fake())
        _, images = b.audit(b.collect(self.app), package=True)
        known = {self.app / key: (ROOT / "browser" / src).read_bytes()
                 for key, src in gate.ENTITLEMENTS.items()}
        with patch.object(gate, "tools", return_value=("codesign", "ldid")), patch("builtins.print"), \
                patch.object(sp, "run") as run, \
                patch.object(sp, "check_output", side_effect=lambda argv, **kw: known[argv[-1]]) as read:
            gate.signatures(self.app, images)
            self.assertEqual({c.args[0][-1] for c in run.call_args_list},
                             {self.app / name for name in (*images, b.FW)})
            for call in run.call_args_list:
                self.assertEqual(call.args[0][1:4], ["--verify", "--strict", "--all-architectures"])
                self.assertTrue(call.kwargs["check"])
            self.assertEqual({c.args[0][-1] for c in read.call_args_list}, set(known))
            self.assertEqual(len(read.call_args_list), len(known) * 2)
            self.assertEqual({call.args[0][0] for call in read.call_args_list}, {"ldid", "codesign"})
            data = plistlib.loads(known[self.app / b.MAIN])
            data["platform-application"] = 1
            known[self.app / b.MAIN] = plistlib.dumps(data)
            with self.assertRaisesRegex(m.Invalid, "entitlements differ"):
                gate.signatures(self.app, images)
            run.side_effect = sp.CalledProcessError(1, "codesign")
            with self.assertRaises(sp.CalledProcessError):
                gate.signatures(self.app, images)


@unittest.skipUnless(CLANG and LLD, "real cross-link tests need clang and ld64.lld")
class RealClangLLD(Scratch):
    """Real Mach-O created from tiny C sources. All app metadata is still simulated."""

    def tool(self, *args):
        return sp.check_output(args, cwd=self.tmp, env={**os.environ, "TMPDIR": str(self.tmp)},
                               text=True, stderr=sp.STDOUT, timeout=60)

    def compile(self, triple, main=False):
        source = write(self.tmp / ("main.c" if main else "library.c"),
                       b"int main(void) { return 0; }\n" if main else b"int example(void) { return 5; }\n")
        obj = source.with_suffix("." + triple + ".o")
        self.tool(CLANG, "-target", triple, "-c", source, "-o", obj)
        return obj

    def link(self, obj, dest, *, platform="ios", version="13.0", arch="arm64", identity=None,
             deps=(), rpath=None, options=()):
        dest.parent.mkdir(parents=True, exist_ok=True)
        args = [LLD, "-arch", arch, "-platform_version", platform, version, version, "-o", dest, obj]
        if identity:
            args += ["-dylib", "-install_name", identity]
        if rpath:
            args += ["-rpath", rpath]
        for dep in deps:
            args += ["-needed_library", dep]
        self.tool(*args, *options)
        return dest

    def test_real_apple_targets_and_arm64e_object(self):
        for triple, platform, version, arch, failure in (
            ("arm64-apple-ios13.0", "ios", "13.0", "arm64", None),
            ("arm64-apple-macos11.0", "macos", "11.0", "arm64", "device platform 2, found 1"),
            ("arm64-apple-ios14.0-simulator", "ios-simulator", "14.0", "arm64", "device platform 2, found 7"),
            ("arm64-apple-ios15.0.1", "ios", "15.0.1", "arm64", "minOS 15.0.1"),
            ("x86_64-apple-ios14.0-simulator", "ios-simulator", "14.0", "x86_64", "plain arm64"),
        ):
            with self.subTest(triple=triple):
                obj = self.compile(triple)
                path = self.link(obj, self.tmp / (triple + ".dylib"), platform=platform, version=version,
                                 arch=arch, identity="@rpath/libFixture.dylib")
                if failure:
                    with self.assertRaisesRegex(m.Invalid, failure):
                        m.inspect(path)
                    if platform != "ios":
                        simulated(self.app)
                        write(self.app / "opaque.dat", path.read_bytes(), 0o644)
                        with self.assertRaisesRegex(m.Invalid, failure):
                            b.audit(b.collect(self.app))
                else:
                    self.assertEqual(m.inspect(path).minimum, m.TARGET)
        # LLD 19 can canonicalize arm64e to arm64 on link. The genuine Clang
        # object proves the subtype test. The arm64e dylib above is synthetic.
        obj = self.compile("arm64e-apple-ios14.0")
        self.assertEqual(struct.unpack_from("<I", obj.read_bytes(), 8)[0] & 0xFFFFFF, 2)
        with self.assertRaisesRegex(m.Invalid, "plain arm64"):
            m.inspect(obj)

    def test_real_code_change_is_detected(self):
        obj = self.compile("arm64-apple-ios13.0")
        first = self.link(obj, self.tmp / "one.dylib", identity="@rpath/one.dylib", options=["-no_uuid"])
        write(self.tmp / "library.c", b"int example(void) { return 7; }\n")
        self.tool(CLANG, "-target", "arm64-apple-ios13.0", "-c", self.tmp / "library.c", "-o", obj)
        second = self.link(obj, self.tmp / "two.dylib", identity="@rpath/one.dylib", options=["-no_uuid"])
        expected = m.inspect(first)
        self.assertEqual(expected, m.inspect(second))
        self.assertTrue(b.same_range(first, first, expected.text_range))
        self.assertFalse(b.same_range(first, second, expected.text_range))

    def test_real_constant_change_with_unchanged_instructions(self):
        # Two genuine iOS dylibs can have identical instructions and install
        # names but return a different string in __TEXT,__cstring.
        simulated(self.app)
        detached(self.app, self.work)
        binary = self.work / ar.BIN
        write(self.app / b.RUNTIME / "chrome.manifest",
              (binary / "chrome.manifest").read_bytes() + b"resource default-theme file:default-theme/\n")
        source, staged = binary / "XUL", self.app / b.XUL
        for token, path in (("FIRST", source), ("OTHER", staged)):
            c = write(self.tmp / "const.c", f'const char* example(void) {{ return "{token}"; }}\n'.encode())
            obj = self.tmp / "const.o"
            self.tool(CLANG, "-target", "arm64-apple-ios13.0", "-c", c, "-o", obj)
            self.link(obj, path, identity="@rpath/XUL", options=["-no_uuid"])
        self.assertIn(b"FIRST\0", source.read_bytes())
        self.assertIn(b"OTHER\0", staged.read_bytes())
        self.assertEqual(m.inspect(source), m.inspect(staged))
        self.assertTrue(b.same_range(source, staged, m.inspect(source).text_range))
        files = b.collect(self.app)
        with self.assertRaisesRegex(m.Invalid, "changed"):
            b.verify_copy(self.work, files, b.audit(files)[1])
        write(staged, source.read_bytes())
        b.verify_copy(self.work, files, b.audit(files)[1])

    def test_real_export_and_load_command_changes(self):
        simulated(self.app)
        detached(self.app, self.work)
        source, staged = self.work / ar.BIN / "XUL", self.app / b.XUL
        write(self.app / b.RUNTIME / "chrome.manifest",
              (self.work / ar.BIN / "chrome.manifest").read_bytes() + b"resource default-theme file:default-theme/\n")

        def library(path, symbol, version):
            c = write(self.tmp / "symbol.c", f"int {symbol}(void) {{return 3;}}\n".encode())
            obj = self.tmp / "symbol.o"
            self.tool(CLANG, "-target", "arm64-apple-ios13.0", "-c", c, "-o", obj)
            self.link(obj, path, identity="@rpath/XUL",
                      options=["-no_uuid", "-no_adhoc_codesign", "-current_version", version])

        library(source, "tokenA", "1.0")
        ref = m.inspect(source)
        for symbol, version in (("tokenB", "1.0"), ("tokenA", "2.0")):
            library(staged, symbol, version)
            self.assertTrue(b.same_range(source, staged, (ref.unsigned_header_end, ref.linkedit_offset)))
            self.assertNotEqual(source.read_bytes(), staged.read_bytes())
            if symbol == "tokenB":
                self.assertTrue(b.same_range(source, staged, (0, ref.linkedit_offset)))
            files = b.collect(self.app)
            with self.subTest(symbol=symbol, version=version), self.assertRaises(m.Invalid):
                b.verify_copy(self.work, files, b.audit(files)[1])
        write(staged, source.read_bytes())
        files = b.collect(self.app)
        b.verify_copy(self.work, files, b.audit(files)[1])

    def test_real_link_graph_and_missing_dependency_through_cli(self):
        metadata(self.app)
        obj = self.compile("arm64-apple-ios13.0")
        exe = self.compile("arm64-apple-ios13.0", main=True)
        for name in sorted(b.LIBS):
            self.link(obj, self.app / name, identity="@rpath/" + Path(name).name)
        extra = self.link(obj, self.app / "Frameworks/Extra Library.dylib", identity="@rpath/Extra Library.dylib")
        extra.chmod(0o644)
        self.link(obj, self.app / b.XUL, identity="@rpath/XUL", deps=[extra, self.app / "Frameworks/libmozglue.dylib"])
        self.link(obj, self.app / b.GECKO, identity=GECKO_ID, deps=[self.app / b.XUL])
        for name, runpath in ((b.MAIN, APP_RPATH), (b.HELPER, EXT_RPATH)):
            self.link(exe, self.app / name, deps=[self.app / b.GECKO], rpath=runpath)
        self.assertEqual(len(b.audit(b.collect(self.app))[1]), 14)
        engine = detached(self.app, self.work)
        for missing in (False, True):
            if missing:
                (self.work / ar.BIN / extra.name).unlink()
            tar = diagnostic_tar(self.work)
            result = self.run_cli("verify_reynardgpt.py", "link", tar, "--sha256", ar.sha(tar),
                                  "--dist-sha256", "b" * 64, "--fingerprint", engine)
            if missing:
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("unresolved dependency '@rpath/Extra Library.dylib'", result.stderr)
                self.assertNotIn("passed", result.stdout)
            else:
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Unsigned link diagnostics passed", result.stdout)
                self.assertIn("14 Mach-O images", result.stdout)
                self.assertIn(ar.sha(tar), result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
