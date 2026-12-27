"""Read local build artifacts without running payloads or using extractall()."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import tarfile
import tempfile
import unicodedata
import zipfile
from contextlib import contextmanager
from pathlib import Path

from macho import require

ROOT = Path(__file__).resolve().parents[2]
PAYLOAD = "Payload/ReynardGPT.app"
APP = "derived/Build/Products/Release-iphoneos/ReynardGPT.app"
BIN = "engine/firefox/obj-aarch64-apple-ios/dist/bin"
THEME = "engine/firefox/toolkit/mozapps/extensions/default-theme"
LIMIT = 8 << 30


def digest(stream):
    value = hashlib.sha256()
    for block in iter(lambda: stream.read(1 << 20), b""):
        value.update(block)
    return value.hexdigest()


def sha(path):
    with path.open("rb") as stream:
        return digest(stream)


def checked_digest(value):
    require(re.fullmatch("[0-9a-f]{64}", value or ""), "expected a full lowercase SHA-256")
    return value


def safe_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o022,
            f"unsafe work directory {path}")
    return path


def unpack(stream, dest, diagnostic):
    """Only the exact layouts emitted by the two project scripts are accepted."""
    roots = ("diagnostic", APP, BIN, THEME) if diagnostic else (PAYLOAD,)
    seen, spelling = set(), {}
    total = 0

    def output(name, is_dir, size):
        nonlocal total
        require(is_dir or not name.endswith("/"), f"bad archive member {name!r}")
        if is_dir and name.endswith("/"):
            name = name[:-1]
        parts = name.split("/")
        require(name.isprintable() and len(name) <= 1024 and len(parts) <= 64
                and "\\" not in name and ":" not in name
                and all(p not in ("", ".", "..") for p in parts), f"unsafe archive path {name!r}")
        require(any(name.startswith(r + "/") or (is_dir and (r == name or r.startswith(name + "/")))
                    for r in roots), f"unexpected archive member {name!r}")
        require(name not in seen and len(seen) < 100_000, f"duplicate or excessive members {name!r}")
        seen.add(name)
        # A Linux check must catch collisions that case-insensitive APFS would merge.
        for i in range(len(parts)):
            prefix = "/".join(parts[:i + 1])
            key = unicodedata.normalize("NFD", prefix).casefold()
            require(spelling.setdefault(key, prefix) == prefix, f"aliased archive path {name!r}")
        total += size
        require(0 <= size <= total <= LIMIT and (not is_dir or size == 0), "archive size limit")
        path = dest / name
        if is_dir:
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def copy(source, path, mode, size):
        require(source is not None, f"missing data {path}")
        with source, path.open("xb") as f:
            shutil.copyfileobj(source, f, 1 << 20)
            require(f.tell() == size, f"truncated member {path}")
        # Preserve only read/write/execute permissions. Never restore special bits.
        path.chmod(mode & 0o777)

    if diagnostic:
        with tarfile.open(fileobj=stream, mode="r:") as tar:
            for item in tar:
                require((item.isdir() or item.isreg()) and item.sparse is None and not item.mode & 0o7000,
                        f"unsupported diagnostic tar entry {item.name!r}")
                target = output(item.name, item.isdir(), item.size)
                if item.isreg():
                    copy(tar.extractfile(item), target, item.mode, item.size)
    else:
        require(stream.read(4) == b"PK\x03\x04", "expected a ZIP local header")
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            for item in archive.infolist():
                mode = item.external_attr >> 16
                require(item.orig_filename == item.filename and item.create_system == 3
                        and not item.flag_bits & 1 and not mode & 0o7000
                        and (stat.S_ISDIR(mode) if item.is_dir() else stat.S_ISREG(mode))
                        and item.compress_type in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED),
                        f"unsupported ZIP entry {item.orig_filename!r}")
                target = output(item.filename, item.is_dir(), item.file_size)
                if not item.is_dir():
                    copy(archive.open(item), target, mode, item.file_size)


@contextmanager
def artifact(path: Path, expected: str, *, diagnostic=False):
    checked_digest(expected)
    suffix = ".tar" if diagnostic else ".tipa"
    require(path.suffix == suffix and stat.S_ISREG(path.lstat().st_mode),
            f"expected a regular {suffix} file")
    if diagnostic:
        require(path.resolve().is_relative_to(ROOT), "diagnostics must be in the project workspace")
    with path.open("rb") as stream:
        initial = os.fstat(stream.fileno())
        require(0 < initial.st_size <= LIMIT and digest(stream) == expected,
                f"artifact SHA-256 mismatch or size limit {path}")
        stream.seek(0)
        cache = safe_dir(ROOT / ".build-cache")
        with tempfile.TemporaryDirectory(prefix="audit-", dir=cache) as directory:
            work = Path(directory)
            unpack(stream, work, diagnostic)
            yield work
            # Detect replacement or in-place mutation during the checks as well.
            stream.seek(0)
            require(digest(stream) == expected and os.path.samestat(initial, path.lstat()),
                    "artifact changed during verification")
