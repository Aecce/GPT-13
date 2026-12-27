"""Strict, read-only audit for this project's thin arm64 iPhoneOS images.

Parse load commands directly. Text from lipo/file/otool is lossy for filenames,
weak imports, self install names, and multiple build commands. See Apple's
mach-o/loader.h, mach/machine.h and dyld(1). No payload code is executed.
"""
from __future__ import annotations

import hashlib
import os
import posixpath
import struct
from dataclasses import dataclass
from pathlib import Path


class Invalid(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


ARM64 = 0x0100000C
EXECUTE, DYLIB, BUNDLE = 2, 6, 8
LC_SEGMENT_64 = 0x19
LC_BUILD_VERSION = 0x32
LC_RPATH = 0x8000001C
LC_ID_DYLIB = 0xD
LC_CODE_SIGNATURE = 0x1D
# LOAD, WEAK, REEXPORT, LAZY, UPWARD. Missing local weak imports also fail:
# an intentional optional dependency needs review before changing this policy.
LOADS = (0xC, 0x80000018, 0x8000001F, 0x20, 0x80000023)
MAGIC = bytes.fromhex("cffaedfe")
MACH_MAGICS = {bytes.fromhex(x) for x in (
    "cffaedfe", "feedfacf", "cefaedfe", "feedface",  # 64/32, both byte orders
    "cafebabe", "bebafeca", "cafebabf", "bfbafeca",  # universal and universal64
)}
MAX_IOS = 15 << 16
TARGET = 13 << 16


@dataclass(frozen=True)
class Image:
    kind: int
    minimum: int
    dependencies: tuple[str, ...]
    rpaths: tuple[str, ...]
    signature: bool
    install_name: str | None
    text_range: tuple[int, int]
    unsigned_header_end: int
    linkedit_offset: int
    entry: int | None
    command_digest: bytes
    payload_end: int


def inspect(path: Path) -> Image | None:
    """Read only the bounded header and load commands, including for large XUL."""
    with path.open("rb") as stream:
        magic = stream.read(4)
        if magic not in MACH_MAGICS:
            return None
        require(magic == MAGIC, f"{path}: expected thin little-endian arm64 Mach-O")
        header = stream.read(28)
        require(len(header) == 28, f"{path}: truncated Mach-O header")
        cpu, subtype, kind, count, length, flags, _ = struct.unpack("<7I", header)
        require((cpu, subtype) == (ARM64, 0), f"{path}: expected plain arm64, subtype {subtype:#x}")
        require(kind in (EXECUTE, DYLIB, BUNDLE) and flags & 4, f"{path}: expected linked Mach-O")
        size = os.fstat(stream.fileno()).st_size
        require(0 < count <= 16384 and count * 8 <= length <= min(size - 32, 16 << 20),
                f"{path}: invalid load command table")
        data = stream.read(length)
        require(len(data) == length, f"{path}: truncated load commands")

    minimum = entry = signature = text_range = None
    dylib_id = dyld = None
    segments = {}
    dependencies, rpaths = [], []
    # A signer may add LC_CODE_SIGNATURE and adjust ncmds and sizeofcmds.
    # Preserve the rest of the header and the ordered non-signature commands.
    commands = hashlib.sha256(header[:12] + header[20:])
    pos = 0
    for _ in range(count):
        require(pos + 8 <= length, f"{path}: missing load command")
        cmd, n = struct.unpack_from("<II", data, pos)
        end = pos + n
        require(n >= 8 and n % 8 == 0 and end <= length, f"{path}: bad load command size")

        def string_at(offset):
            start, = struct.unpack_from("<I", data, pos + 8)
            require(offset <= start < n, f"{path}: invalid load string offset")
            stop = data.find(b"\0", pos + start, end)
            require(stop > pos + start, f"{path}: missing load string or terminator")
            result = data[pos + start:stop].decode("utf-8")
            require(result.isprintable() and "\\" not in result, f"{path}: bad load string")
            return result

        if cmd == LC_BUILD_VERSION:
            require(n >= 24 and minimum is None, f"{path}: invalid or duplicate LC_BUILD_VERSION")
            platform, minimum, _, tools = struct.unpack_from("<4I", data, pos + 8)
            require(n == 24 + 8 * tools, f"{path}: invalid build tool count")
            require(platform == 2, f"{path}: expected iOS device platform 2, found {platform}")
            require(1 << 16 <= minimum <= MAX_IOS,
                    f"{path}: unsupported minOS {minimum >> 16}.{minimum >> 8 & 255}.{minimum & 255}")
        elif cmd in (0x24, 0x25, 0x2F, 0x30):
            raise Invalid(f"{path}: legacy platform metadata, require LC_BUILD_VERSION")
        elif cmd == LC_SEGMENT_64:
            require(n >= 72, f"{path}: truncated segment")
            name = data[pos + 8:pos + 24].split(b"\0", 1)[0]
            offset, size_on_disk, _, protection, sections = struct.unpack_from("<QQIII", data, pos + 40)
            require(n == 72 + 80 * sections and offset + size_on_disk <= size and name not in segments,
                    f"{path}: invalid segment {name!r}")
            segments[name] = (offset, offset + size_on_disk, protection)
            if name == b"__TEXT":
                for sec in range(pos + 72, end, 80):
                    section = data[sec:sec + 16].split(b"\0", 1)[0]
                    if section == b"__text":
                        length_on_disk, start = struct.unpack_from("<QI", data, sec + 40)
                        require(text_range is None and length_on_disk >= 4 and start >= 32 + length
                                and start + length_on_disk <= offset + size_on_disk,
                                f"{path}: invalid __text section")
                        text_range = start, start + length_on_disk
        elif cmd in LOADS or cmd == LC_ID_DYLIB:
            require(n >= 24, f"{path}: truncated dylib command")
            name = string_at(24)
            if cmd == LC_ID_DYLIB:
                require(kind == DYLIB and dylib_id is None, f"{path}: unexpected LC_ID_DYLIB")
                require(name.startswith(("@rpath/", "@loader_path/", "@executable_path/"))
                        and all(part not in ("", ".", "..") for part in name.split("/")[1:]),
                        f"{path}: unexpected install name {name!r}")
                dylib_id = name  # an image's own ID is never a dependency
            else:
                dependencies.append(name)
        elif cmd == LC_RPATH:
            require(n >= 16, f"{path}: truncated LC_RPATH")
            rpaths.append(string_at(12))
        elif cmd == 0xE:  # LC_LOAD_DYLINKER
            require(n >= 16 and dyld is None, f"{path}: invalid dynamic linker command")
            dyld = string_at(12)
            require(dyld == "/usr/lib/dyld", f"{path}: unexpected dynamic linker")
        elif cmd == 0x80000028:  # LC_MAIN
            require(n == 24 and entry is None, f"{path}: invalid LC_MAIN")
            entry, = struct.unpack_from("<Q", data, pos + 8)
        elif cmd == LC_CODE_SIGNATURE:
            require(n == 16 and signature is None, f"{path}: invalid signature command")
            offset, size_on_disk = struct.unpack_from("<II", data, pos + 8)
            require(size_on_disk > 0 and offset + size_on_disk <= size, f"{path}: bad signature bounds")
            signature = offset, offset + size_on_disk
        elif cmd in (0x21, 0x2C):  # LC_ENCRYPTION_INFO / LC_ENCRYPTION_INFO_64
            require(n == 24 and struct.unpack_from("<I", data, pos + 16)[0] == 0,
                    f"{path}: encrypted or invalid image")
        elif cmd == 0x27:
            raise Invalid(f"{path}: unexpected LC_DYLD_ENVIRONMENT")
        elif cmd & 0x80000000 and cmd not in (0x80000022, 0x80000033, 0x80000034):
            raise Invalid(f"{path}: unsupported required dyld command {cmd:#x}")
        if cmd == LC_SEGMENT_64 and name == b"__LINKEDIT":
            # Only this segment's vmsize and filesize can grow with a signature.
            commands.update(data[pos:pos + 32] + data[pos + 40:pos + 48] + data[pos + 56:end])
        elif cmd != LC_CODE_SIGNATURE:
            commands.update(data[pos:end])
        pos = end

    require(pos == length and minimum is not None, f"{path}: invalid table or missing LC_BUILD_VERSION")
    require(b"__TEXT" in segments and b"__LINKEDIT" in segments, f"{path}: missing linked segments")
    start, stop, prot = segments[b"__TEXT"]
    link_start, link_stop, _ = segments[b"__LINKEDIT"]
    require(start == 0 and prot & 4 and text_range and 32 + length < stop <= link_start < link_stop,
            f"{path}: inconsistent linked segments")
    if signature is not None:
        require(link_start <= signature[0] < signature[1] == link_stop == size,
                f"{path}: expected terminal signature in __LINKEDIT")
    if kind == EXECUTE:
        require(dyld and entry is not None and text_range[0] <= entry < text_range[1],
                f"{path}: bad entry point")
    else:
        require(entry is None and dyld is None, f"{path}: unexpected executable commands")
    require(kind != DYLIB or dylib_id, f"{path}: missing LC_ID_DYLIB")
    # An ad hoc signature may add exactly one LC_CODE_SIGNATURE to the table.
    unsigned_header_end = 32 + length - (16 if signature is not None else 0)
    return Image(kind, minimum, tuple(dependencies), tuple(rpaths), signature is not None,
                 dylib_id, text_range, unsigned_header_end, link_start, entry,
                 commands.digest(), signature[0] if signature else size)


# Only a specific Swift overlay with a real /usr/lib/swift run path may
# resolve outside the bundle via @rpath. Never exempt libswift*.dylib wholesale.
SWIFT = frozenset("libswift" + s + ".dylib" for s in (
    "Core", "CoreAudio", "CoreFoundation", "CoreGraphics", "CoreImage", "CoreLocation",
    "CoreMedia", "Darwin", "Dispatch", "Foundation", "Metal", "ObjectiveC", "QuartzCore",
    "UIKit", "os", "simd", "_Concurrency", "AVFoundation", "CoreData", "UniformTypeIdentifiers",
))


def system_path(name):
    return (name.startswith(("/System/Library/", "/usr/lib/"))
            and all(part not in ("", ".", "..") for part in name[1:].split("/")))


def expand(name, loader, executable):
    """Use POSIX paths relative to the conceptual app, never the host filesystem."""
    token, _, tail = name.partition("/")
    require(token in ("@loader_path", "@executable_path") and not tail.startswith("/"),
            f"{loader}: unexpected path {name!r}")
    base = posixpath.dirname(loader if token == "@loader_path" else executable)
    target = posixpath.normpath(posixpath.join(base, tail))
    require(target != ".." and not target.startswith("../"), f"{loader}: path escapes app {name!r}")
    return target


def closure(images, files, main, helper, required):
    """Audit each executable's dependency chain with its own inherited run paths."""
    covered = set()

    def runpaths(loader, executable, inherited):
        paths = []
        for raw in images[loader].rpaths:
            if raw.startswith("/"):
                require(raw == "/usr/lib/swift", f"{loader}: unexpected absolute run path {raw!r}")
                paths.append(raw)
            else:
                paths.append(expand(raw, loader, executable))
        return tuple(dict.fromkeys([*paths, *inherited]))

    def resolve(name, loader, executable, stack):
        if name.startswith("/"):
            require(system_path(name), f"{loader}: unexpected dependency {name!r}")
            return None
        if name.startswith("@rpath/"):
            suffix = name[len("@rpath/"):]
            require(all(p not in ("", ".", "..") for p in suffix.split("/")),
                    f"{loader}: unsafe @rpath import {name!r}")
            for base in stack:
                if base == "/usr/lib/swift":
                    if suffix in SWIFT:
                        return None
                    continue
                candidate = posixpath.normpath(posixpath.join(base, suffix))
                if candidate in files:
                    break
            else:
                raise Invalid(f"{loader} via {executable}: unresolved dependency {name!r}")
        else:
            candidate = expand(name, loader, executable)
        require(candidate in images and images[candidate].kind == DYLIB,
                f"{loader} via {executable}: unresolved dependency {name!r} (need dylib at {candidate})")
        require(posixpath.basename(images[candidate].install_name) == posixpath.basename(candidate),
                f"{loader}: mismatched dylib install name for {candidate}")
        return candidate

    def visit(root, executable, inherited=()):
        seen, reached = set(), set()
        pending = [(root, inherited)]
        while pending:
            loader, inherited = pending.pop()
            stack = runpaths(loader, executable, inherited)
            if (loader, stack) in seen:
                continue
            seen.add((loader, stack))
            require(len(seen) <= 4096 and len(stack) <= 128, f"{root}: excessive dependency graph")
            reached.add(loader)
            for dep in images[loader].dependencies:
                child = resolve(dep, loader, executable, stack)
                if child:
                    pending.append((child, stack))
        covered.update(reached)
        return reached

    for root, image in images.items():
        if image.kind == EXECUTE:
            reached = visit(root, root)
            if root in (main, helper):
                require(required <= reached, f"{root}: unlinked Gecko components {sorted(required - reached)}")
    # Audit unreferenced Mach-O files too, including dlopen candidates.
    for path in sorted(images.keys() - covered):
        visit(path, main, runpaths(main, main, ()))
