"""Restricted checkpoint of compiled iOS objects and Clang dependency records only."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import struct
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import driver as d
import intel_configure as cfg
import intel_probe as intel
from driver import fingerprint, require, sha

PATH = d.ROOT/'.intel-checkpoint/cp1.zip'
GROUPS = ('mozglue/misc', 'widget/uikit')
PROOF = {
    'mozglue/misc/AwakeTimeStamp.o': 'AwakeTimeStamp.cpp',
    'widget/uikit/GeckoEditableSupport.o': 'GeckoEditableSupport.mm',
    'widget/uikit/IOSBridge.o': 'IOSBridge.mm',
    'widget/uikit/nsWindow.o': 'nsWindow.mm',
}
SYMBOLS = {
    'AwakeTimeStamp.cpp': 'AwakeTimeStamp', 'GeckoEditableSupport.mm': 'ChildViewTextPosition',
    'IOSBridge.mm': 'nsIOSBridge', 'nsWindow.mm': 'nsWindow',
}
MAX_ARCHIVE = d.GIB
MAX_OBJECT = 256*1024**2
MAX_DEPS = 8*1024**2
MAX_FILES = 192
MAX_TOTAL = 2*d.GIB
META = 'checkpoint.json'


def code_size(data):
    # intel.macho already validates header, file type and load command boundaries.
    pos = 32
    for _ in range(struct.unpack_from('<I', data, 16)[0]):
        cmd, length = struct.unpack_from('<II', data, pos)
        if cmd == 0x19:  # LC_SEGMENT_64
            require(length >= 72, 'Short Mach-O segment')
            count = struct.unpack_from('<I', data, pos+64)[0]
            require(count <= (length-72)//80, 'Malformed Mach-O section count')
            for i in range(count):
                start = pos+72+80*i
                name, segment, _, size, offset = struct.unpack_from('<16s16sQQI', data, start)
                if name.rstrip(b'\0') == b'__text' and segment.rstrip(b'\0') == b'__TEXT':
                    require(offset >= 32 and offset+size <= len(data), 'Truncated code section')
                    return size
        pos += length
    return 0


def dependency_inputs(obj, record, source, cache):
    # Consult the local compiler's own first rule, never paths from a downloaded ZIP.
    rule = record.read_text().replace('\\\n', ' ').splitlines()[0]
    target, colon, raw = rule.partition(':')
    require(colon and Path(target).name == obj.name, 'Mismatched Clang dependency target')
    items = shlex.split(raw)
    require(0 < len(items) <= 20000, 'Unexpected dependency count')
    allowed = (cfg.FF, cfg.WORK/'clang', Path(os.environ['DEVELOPER_DIR']).resolve())
    seen = set()
    for item in items:
        path = Path(os.path.normpath(obj.parent/item))
        if path not in cache:
            real = path.resolve(strict=True)
            require(any(real.is_relative_to(root) for root in allowed)
                    and real.is_file() and real.stat().st_size <= 64*1024**2,
                    'Unexpected dependency outside the source, Clang or selected Xcode')
            require(len(cache) < 40000, 'Excessive dependency set')
            cache[path] = (real, sha(real))
        seen.add(cache[path][0])
    if source:
        expected = cfg.FF/obj.parent.relative_to(cfg.OBJ)/source
        require(expected in seen, 'Missing source dependency for '+obj.name)


def inventory(config, recipe, build_date, native=False):
    files = {}
    sizes = {}
    inputs = {}
    text_sizes = {}
    for group in GROUPS:
        root = cfg.OBJ/group
        require(root.is_dir() and root.resolve() == root, 'Unexpected object directory')
        objects = sorted(p for p in root.glob('*.o') if not p.name.startswith('host_'))
        require(objects, 'No compiled objects for '+group)
        for obj in objects:
            name = str(obj.relative_to(cfg.OBJ))
            require(re.fullmatch(r'[A-Za-z0-9_.+-]+\.o', obj.name), 'Unexpected object name')
            dep = root/'.deps'/(obj.name+'.pp')
            for path, limit in ((obj, MAX_OBJECT), (dep, MAX_DEPS)):
                require(path.is_file() and path.resolve() == path and not path.is_symlink()
                        and 0 < path.stat().st_size <= limit, 'Invalid checkpoint input: '+path.name)
                entry = str(path.relative_to(cfg.OBJ))
                sizes[entry] = path.stat().st_size
                require(len(sizes) <= MAX_FILES and sum(sizes.values()) <= MAX_TOTAL,
                        'Raw checkpoint too large')
                files[entry] = sha(path)
            data = obj.read_bytes()
            intel.macho(data, 1)
            if name in PROOF:
                size = code_size(data)
                require(size > 0, 'No executable code in '+name)
                if native:
                    intel.examine(obj, 1)
                    symbols = d.read(cfg.WORK/'clang/bin/llvm-nm', '--defined-only', obj)
                    require(SYMBOLS[PROOF[name]] in symbols, 'Missing defined symbol for '+name)
                text_sizes[name] = size
                print('iOS arm64 object metadata', name, 'text bytes', size, 'SHA256', files[name])
            dependency_inputs(obj, dep, PROOF.get(name), inputs)
    require(set(text_sizes) == set(PROOF) and len({files[name] for name in PROOF}) == len(PROOF),
            'Missing or duplicate Gecko or UIKit proof objects')
    for group in GROUPS:
        for part in ('Makefile', 'backend.mk'):
            p = cfg.OBJ/group/part
            inputs[p] = (p, sha(p))
    dependencies = fingerprint({str(k): (str(p), digest) for k, (p, digest) in inputs.items()})
    print('Compiled objects', len(files)//2, 'raw bytes', sum(sizes.values()),
          'input count', len(inputs), 'input SHA256', dependencies)
    return dict(schema=1, stage='intel-build-1', revision=d.REV, tree=cfg.PATCHED, configuration=config,
                recipe=recipe, buildDate=build_date, sourceRoot=str(cfg.FF), objectRoot=str(cfg.OBJ),
                dependencyDigest=dependencies, textBytes=text_sizes, sizes=sizes, files=files)


def validate_archive(path, digest, expected):
    require(path.is_file() and path.resolve() == path and 0 < path.stat().st_size <= MAX_ARCHIVE
            and d.validhex(digest) and sha(path) == digest, 'Wrong checkpoint file or SHA256')
    with ZipFile(path, 'r') as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)) <= MAX_FILES+1
                and set(names) == {META, *expected['files']}, 'Unexpected or duplicate ZIP members')
        for info in archive.infolist():
            limit = 256*1024 if info.filename == META else expected['sizes'][info.filename]
            require(info.compress_type == ZIP_DEFLATED and not (info.flag_bits & 1)
                    and stat.S_ISREG(info.external_attr >> 16) and 0 < info.file_size <= limit,
                    'Unsafe ZIP entry')
            if info.filename == META:
                require(json.loads(archive.read(info)) == expected, 'Wrong checkpoint metadata')
            else:
                require(info.file_size == limit, 'Truncated checkpoint member')
                with archive.open(info) as stream:
                    actual = hashlib.file_digest(stream, 'sha256').hexdigest()
                require(actual == expected['files'][info.filename], 'Wrong checkpoint member hash')


def pack(config, recipe, build_date):
    metadata = inventory(config, recipe, build_date, native=True)
    PATH.parent.mkdir()
    with ZipFile(PATH, 'x', compression=ZIP_DEFLATED, compresslevel=2) as archive:
        for name in sorted(metadata['files']):
            archive.write(cfg.OBJ/name, arcname=name)
            require(archive.fp.tell() <= MAX_ARCHIVE, 'Compressed checkpoint exceeds budget')
        info = ZipInfo(META)
        info.external_attr = (stat.S_IFREG | 0o600) << 16
        info.compress_type = ZIP_DEFLATED
        archive.writestr(info, json.dumps(metadata, sort_keys=True))
    digest = sha(PATH)
    validate_archive(PATH, digest, metadata)
    print('Verified local cp1 candidate bytes', PATH.stat().st_size)
    return digest


def verify(digest, config, recipe, build_date):
    validate_archive(PATH, digest, inventory(config, recipe, build_date))
