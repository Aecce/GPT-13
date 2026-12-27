#!/usr/bin/env python3
"""Audit signed TIPA files on macOS, or unsigned link diagnostics separately."""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
import zlib
from pathlib import Path
from xml.parsers.expat import ExpatError

# The shell entry points run isolated Python (-I) with no PYTHONPATH.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from artifacts import PAYLOAD, ROOT, artifact, checked_digest, safe_dir
from macho import require
from reynard_bundle import (ATTR, FW, HELPER, JIT, MAIN, MANIFEST, NOTICES,
                            Unique, audit, collect, diagnostic, git, manifest, verify_copy, verify_firefox_checkout,
                            verify_manifest)

ENTITLEMENTS = {
    MAIN: "ReynardGPT/Entitlements/ReynardGPT.private.entitlements",
    HELPER: "ReynardGPT/Entitlements/ReynardGPTHelper.private.entitlements",
    JIT: "Reynard/JIT/Unsandboxed/ptrace_jit.entitlements",
}


def tools():
    require(sys.platform == "darwin", "signed TIPA verification requires macOS codesign and ldid")
    codesign = Path("/usr/bin/codesign")
    ldid = Path(shutil.which("ldid") or "")
    for path in (codesign, ldid):
        require(path.is_absolute() and path.is_file() and os.access(path, os.X_OK),
                "require /usr/bin/codesign and an executable ldid on an absolute PATH")
    return codesign, ldid.resolve(strict=True)


def entitlement_bytes(data):
    obj = plistlib.loads(data, dict_type=Unique)
    require(isinstance(obj, dict) and obj, "missing entitlement dictionary")
    # Compare typed values, including false versus 0 and true versus 1.
    return plistlib.dumps(obj, sort_keys=True)


def signatures(app, images):
    codesign, ldid = tools()
    print(f"Verifiers {codesign} and {ldid}", flush=True)
    for name in [*sorted(images), FW]:
        subprocess.run([codesign, "--verify", "--strict", "--all-architectures", app / name],
                       check=True, stdin=subprocess.DEVNULL, timeout=180)
    for name, source in ENTITLEMENTS.items():
        actual = subprocess.check_output([ldid, "-e", app / name], stdin=subprocess.DEVNULL, timeout=60)
        apple = subprocess.check_output([codesign, "--display", "--entitlements", "-", "--xml", app / name],
                                        stdin=subprocess.DEVNULL, timeout=60)
        expected = (ROOT / "browser" / source).read_bytes()
        require(entitlement_bytes(actual) == entitlement_bytes(apple) == entitlement_bytes(expected),
                f"{name}: signed entitlements differ from {source}")


def prepare(app):
    """Only called on a fresh private copy by create-reynardgpt-tipa.sh."""
    require(ROOT.parts[1:2] == ("Volumes",) and len(ROOT.parts) >= 4, "require external volume")
    tools()
    work = app.parent.parent
    require(work.parent == ROOT / "dist" and re.fullmatch(r"\.reynardgpt\.[a-zA-Z0-9]{8}", work.name)
            and app == work / PAYLOAD and app.resolve(strict=True) == app
            and stat.S_IMODE(work.stat().st_mode) == 0o700, "unexpected staging directory")
    safe_dir(work.parent)
    safe_dir(work)
    files = collect(app, app=True)
    build, images = audit(files)
    require(build == git("rev-list", "--count", "HEAD"), "stale archive build number")
    verify_firefox_checkout(ROOT / "engine/firefox")
    verify_copy(ROOT, files, images)
    (app / ATTR).mkdir()
    for name in NOTICES:
        shutil.copyfile(ROOT / name, app / ATTR / name)
    record = manifest(collect(app))
    (app / MANIFEST).write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("prepare", help="internal staging step", allow_abbrev=False)
    stage.add_argument("app", type=Path)
    tipa = commands.add_parser("package", help="macOS signed package check", allow_abbrev=False)
    tipa.add_argument("path", nargs="?", type=Path, default=ROOT / "dist/ReynardGPT-TrollStore.tipa")
    tipa.add_argument("--sha256", default=os.environ.get("REYNARDGPT_TIPA_SHA256"),
                      help="exact SHA-256 from a trusted record, or set REYNARDGPT_TIPA_SHA256")
    link = commands.add_parser("link", help="check only unsigned-diagnostics.tar", allow_abbrev=False)
    link.add_argument("path", type=Path)
    link.add_argument("--sha256", required=True)
    link.add_argument("--dist-sha256", required=True)
    link.add_argument("--fingerprint", required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.app)
        return
    if args.command == "link":
        with artifact(args.path, args.sha256, diagnostic=True) as work:
            build, images = diagnostic(work, checked_digest(args.dist_sha256), checked_digest(args.fingerprint))
        print("Unsigned link diagnostics passed. Separate runtime inputs. No package or signature verification.")
    else:
        require(args.sha256, "provide --sha256 or REYNARDGPT_TIPA_SHA256 from a trusted record")
        with artifact(args.path, args.sha256) as work:
            app = work / PAYLOAD
            files = collect(app, app=True)
            build, images = audit(files, package=True)
            verify_manifest(files)
            signatures(app, images)
        print("Static TIPA and Mach-O signature checks passed. Installation and device behavior remain untested.")
    print(f"Build {build}, {len(images)} Mach-O images, artifact {args.path}")
    print(f"SHA-256: {args.sha256}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, EOFError, RecursionError, subprocess.SubprocessError,
            tarfile.TarError, zipfile.BadZipFile, zlib.error, ExpatError,
            plistlib.InvalidFileException) as error:
        sys.exit(f"VERIFY FAILED: {error}")
