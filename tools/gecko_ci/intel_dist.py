"""Read-only proof of Firefox device libraries. No framework or app is assembled."""
from pathlib import Path
import os
import re
import struct

import driver as d
import intel_configure as cfg
import intel_probe as intel
from driver import read, require, sha

# Pinned project-reynardgpt.yml links these for GeckoView, the app and the helper.
LIBS = {'lib'+name+'.dylib' for name in
        ('mozglue', 'nss3', 'freebl3', 'softokn3', 'lgpllibs', 'mozavcodec',
         'mozavutil', 'gkcodecs', 'mozinference')}
EXPORTS = {'_XRE_GetBootstrap', '_MainProcessInit', '_ChildProcessInit', '_GeckoViewOpenWindow'}
LOAD = 0xC
IMPORTS = {LOAD, 0x80000018, 0x8000001F, 0x20, 0x80000023}
# Present in the pinned Darwin link flags even for UIKit. Never use this path
# to satisfy any dependency. Record it for the separate, stricter app audit.
DESKTOP_RPATH = '@executable_path/../Frameworks/ChannelPrefs.framework'
IOS13 = 13 << 16
SDK = 18 << 16 | 5 << 8
RUST_ARCHIVE = intel.TARGET+'/release/libgkrust.a'
LIST = 'toolkit/library/build/XUL.list'
MARKERS = ('widget/uikit/ExternalResponseService.o', 'widget/uikit/nsWindow.o',
           'widget/uikit/IOSBridge.o', 'toolkit/library/buildid.o')


def owned(path, root, limit):
    # Firefox installs via internal symlinks. Follow only regular files inside
    # the specified fresh object directory (or source tree for exported headers).
    real = path.resolve(strict=True)
    require(real.is_relative_to(root) and real.is_file() and 0 < real.stat().st_size <= limit,
            'Outside, empty or oversized build input: '+str(path))
    return real


def inspect(path, name, build_id):
    """Parse bounded load commands. Read up to 16 MiB of table and 64 bytes of build ID."""
    label = name+': '
    with path.open('rb') as stream:
        size = os.fstat(stream.fileno()).st_size
        h = stream.read(32)
        require(len(h) == 32, label+'truncated header')
        magic, cpu, sub, kind, ncmd, length, flags, _ = struct.unpack('<8I', h)
        require((magic, cpu, sub, kind) == (0xfeedfacf, 0x100000c, 0, 6) and flags & 4,
                label+'expected a linked thin plain arm64 MH_DYLIB')
        require(0 < ncmd <= 16384 and 8*ncmd <= length <= min(size-32, 16 << 20),
                label+'invalid load table')
        data = stream.read(length)
        require(len(data) == length, label+'short command read')
        pos = 0
        version = identity = text = build = None
        segments, imports, paths = {}, [], []
        for _ in range(ncmd):
            require(pos+8 <= length, label+'missing load command')
            cmd, n = struct.unpack_from('<II', data, pos)
            end = pos+n
            require(n >= 8 and n % 8 == 0 and end <= length, label+'bad load command bounds')
            if cmd == 0x32:  # LC_BUILD_VERSION
                require(n >= 24 and version is None, label+'duplicate or short build version')
                platform, minimum, sdk, tools = struct.unpack_from('<4I', data, pos+8)
                require(n == 24+tools*8 and (platform, minimum, sdk) == (2, IOS13, SDK),
                        label+f'need iOS device 13.0 / SDK 18.5, got {platform} {minimum:#x} {sdk:#x}')
                version = ('iOS', '13.0', '18.5')
            elif cmd in (0x24, 0x25, 0x2f, 0x30, 0xe, 0x80000028, 0x27):
                raise SystemExit(label+'unexpected legacy platform, executable or environment command')
            elif cmd == 0x19:  # LC_SEGMENT_64
                require(n >= 72, label+'truncated segment')
                seg = data[pos+8:pos+24].split(b'\0', 1)[0]
                off, count, _, prot, sections = struct.unpack_from('<QQIII', data, pos+40)
                require(n == 72+80*sections and off+count <= size and seg not in segments,
                        label+'invalid or duplicate segment')
                segments[seg] = (off, off+count, prot)
                for at in range(pos+72, end, 80):
                    sect, owner, _, amount, start = struct.unpack_from('<16s16sQQI', data, at)
                    sect = sect.rstrip(b'\0')
                    if (seg, sect) == (b'__TEXT', b'__text') or sect == b'mozbuildid':
                        require(owner.rstrip(b'\0') == seg and start >= 32+length and amount > 0
                                and off <= start < start+amount <= off+count, label+'bad section extent')
                        if sect == b'__text':
                            require(text is None and prot & 4, label+'missing executable code')
                            stream.seek(start)
                            require(any(stream.read(min(amount, 256))), label+'empty executable code')
                            text = amount
                        else:
                            require(build is None and seg in (b'__DATA', b'__DATA_CONST')
                                    and 15 <= amount <= 64, label+'bad build ID section')
                            stream.seek(start)
                            value = stream.read(amount)
                            require(value == build_id.encode().ljust(amount, b'\0'), label+'wrong MOZ_BUILD_DATE')
                            build = build_id
            elif cmd in IMPORTS or cmd in (0xd, 0x8000001c):
                start = 12 if cmd == 0x8000001c else 24
                require(n > start, label+'short load name command')
                offset, = struct.unpack_from('<I', data, pos+8)
                require(start <= offset < n, label+'invalid name offset')
                stop = data.find(b'\0', pos+offset, end)
                require(pos+offset < stop <= pos+offset+1024, label+'invalid string length')
                value = data[pos+offset:stop].decode('ascii')
                require(value.isprintable() and '\\' not in value, label+'invalid path')
                if cmd == 0xd:  # LC_ID_DYLIB
                    require(identity is None and value == '@rpath/'+name, label+'unexpected install name '+value)
                    identity = value
                elif cmd == 0x8000001c:
                    paths.append(value)
                else:
                    imports.append((cmd, value))
            elif cmd & 0x80000000 and cmd not in (0x80000022, 0x80000033, 0x80000034):
                raise SystemExit(label+f'unknown required dyld command {cmd:#x}')
            pos = end
    require(pos == length and version and identity and text and imports, label+'missing metadata, code or imports')
    require(b'__TEXT' in segments and b'__LINKEDIT' in segments, label+'missing linked segments')
    a, b, _ = segments[b'__TEXT']
    c, e, _ = segments[b'__LINKEDIT']
    require(a == 0 and 32+length < b <= c < e <= size, label+'invalid linked segment bounds')
    if name == 'XUL':
        require(build == build_id, 'XUL: missing generated mozbuildid section')
    return dict(arch='arm64', platform=version[0], minOS=version[1], sdk=version[2],
                kind='MH_DYLIB', install=identity, textBytes=text, bytes=size,
                imports=imports, rpaths=paths, buildID=build, sha256=sha(path))


def dependencies(images, listed):
    """Audit every copied dylib, including libraries loaded later with dlopen."""
    require({'XUL', *LIBS} <= images.keys(), 'Missing required linked Firefox libraries')
    require(len({image['sha256'] for image in images.values()}) == len(images),
            'Duplicate binary substituted under another name')
    graph = {}
    blockers = []
    for name, image in images.items():
        for path in image['rpaths']:
            if path == DESKTOP_RPATH and name == 'XUL':
                blockers.append('XUL desktop search path excluded from resolution: '+path)
            else:
                require(path in ('@loader_path', '@executable_path/Frameworks', '/usr/lib/swift'),
                        name+': unexpected run path '+path)
        graph[name] = set()
        for kind, dep in image['imports']:
            if dep.startswith(('/System/Library/', '/usr/lib/')):
                require(all(p not in ('', '.', '..') for p in dep[1:].split('/')),
                        name+': invalid system dependency '+dep)
                continue
            # The app and extension each copy the same flat set of engine
            # libraries into Frameworks. Do not consult the host filesystem.
            prefix, sep, leaf = dep.partition('/')
            require(prefix in ('@rpath', '@loader_path') and sep and '/' not in leaf and leaf in images
                    and leaf != name and images[leaf]['install'] == '@rpath/'+leaf,
                    name+': unresolved local dependency '+dep)
            if kind == LOAD:
                graph[name].add(leaf)
    reached, pending = set(), ['XUL']
    while pending:
        name = pending.pop()
        if name not in reached:
            reached.add(name)
            pending.extend(graph[name])
    require({'libmozglue.dylib', 'libnss3.dylib'} <= reached,
            'XUL does not link mozglue and NSS')
    require(listed and listed[-1] == 'XUL' and len(listed) == len(set(listed))
            and set(listed) == reached, 'dependentlibs.list differs from actual strong XUL dependencies')
    return blockers


def apple_checks(binary, name, nm):
    require(read('lipo', '-archs', binary) == 'arm64', name+': lipo arm64 check failed')
    metadata = read('xcrun', 'vtool', '-show-build', binary)
    for field, matcher in (('platform', 'IOS'), ('minos', r'13\.0(?:\.0)?'), ('sdk', r'18\.5(?:\.0)?')):
        values = re.findall(r'(?im)^\s*'+field+r'\s+(\S+)\s*$', metadata)
        require(len(values) == 1 and re.fullmatch(matcher, values[0], re.I),
                f'{name}: vtool {field} mismatch {values}')
    if name == 'XUL':
        exported = set(read(nm, '--extern-only', '--defined-only', '-j', binary).splitlines())
        require(EXPORTS <= exported, 'XUL missing iOS exports: '+str(sorted(EXPORTS-exported)))
        print('XUL required public entry points:', sorted(EXPORTS))


def link_list(obj, before):
    path = owned(obj/LIST, obj, 16 << 20)
    items = path.read_text().splitlines()
    require(100 <= len(items) <= 200000, 'Unexpected XUL link input count')
    targets = set()
    for item in items:
        require(not os.path.isabs(item) and item.endswith('.o'), 'Invalid XUL object path')
        target = Path(os.path.normpath(path.parent/item))
        require(target.is_relative_to(obj) and target not in targets, 'External or duplicate XUL input')
        targets.add(target)
    for marker in MARKERS:
        target = obj/marker
        require(target in targets, 'Missing XUL link input: '+marker)
        if before:
            require(not target.exists() and not target.is_symlink(), 'Stale link object: '+marker)
        else:
            owned(target, obj, 256 << 20)
    backend = owned(path.parent/'backend.mk', obj, 32 << 20).read_text()
    require('XUL.list' in backend and 'libgkrust.a' in backend,
            'XUL backend must include the object list and Rust static library')
    return dict(count=len(items), sha256=sha(path), required=MARKERS)


def before_build():
    obj = cfg.OBJ
    bin_dir = obj/'dist/bin'
    for path in (obj/RUST_ARCHIVE, bin_dir/'XUL', bin_dir/'dependentlibs.list',
                 *bin_dir.glob('*.dylib'), *(obj/'widget/uikit').glob('*.o')):
        require(not path.exists() and not path.is_symlink(), 'Pre-existing build output: '+str(path))
    return link_list(obj, True)


def rust_evidence(path):
    """Count native arm64 objects without unpacking a possibly multi-GiB staticlib."""
    size = path.stat().st_size
    offset, members, native = 8, 0, 0
    with path.open('rb') as f:
        require(f.read(8) == b'!<arch>\n', 'Wrong gkrust archive format')
        while offset < size:
            f.seek(offset)
            h = f.read(60)
            require(len(h) == 60 and h[-2:] == b'`\n' and h[48:58].strip().isdigit()
                    and members < 200000, 'Malformed gkrust member header')
            count = int(h[48:58])
            # Darwin ar stores the padded filename at the start of each member.
            length = h[3:16].strip() if h.startswith(b'#1/') else b'0'
            require(length.isdigit() and int(length) <= min(count, 65536)
                    and offset+60+count <= size, 'Malformed gkrust member length')
            f.seek(int(length), 1)
            header = f.read(min(32, count-int(length)))
            if header[:4] == b'\xcf\xfa\xed\xfe':
                require(len(header) == 32 and struct.unpack_from('<III', header, 4) == (0x100000c, 0, 1),
                        'Unexpected native gkrust member architecture or file type')
                native += 1
            offset += 60+count+(count % 2)
            members += 1
    require(offset == size and native > 0, 'Missing native arm64 gkrust objects')
    print('Rust staticlib members', members, 'arm64 objects', native)
    return dict(bytes=size, sha256=sha(path), members=members, arm64Objects=native)


def verify(initial_list, build_id):
    obj = cfg.OBJ
    binary = obj/'dist/bin'
    require(binary.resolve(strict=True) == binary, 'Expected local Firefox dist/bin')
    require(link_list(obj, False) == initial_list, 'Changed XUL link list during build')
    buildid = owned(obj/'buildid.h', obj, 4096)
    require(buildid.read_text().split() == ['#define', 'MOZ_BUILDID', build_id], 'Wrong generated build ID')
    rust = owned(obj/RUST_ARCHIVE, obj, 12*d.GIB)
    archive = rust_evidence(rust)
    headers = {}
    for folder, name in (('widget/uikit', 'GeckoViewRuntimeSupport.h'),
                         ('widget/uikit', 'GeckoViewSwiftSupport.h'), ('toolkit/xre', 'IOSBootstrap.h')):
        header = owned(obj/'dist/include/GeckoView'/name, cfg.FF, 1 << 20)
        headers[name] = sha(header)
        require(headers[name] == sha(cfg.FF/folder/name), 'Wrong exported header: '+name)
    files = [binary/'XUL', *sorted(binary.glob('*.dylib'))]
    require(1+len(LIBS) <= len(files) <= 64, 'Missing or excessive engine library count')
    names = {p.name for p in files}
    require(LIBS <= names, 'Missing required libraries: '+str(sorted(LIBS-names)))
    images = {}
    for path in files:
        name = path.name
        require(re.fullmatch(r'[a-zA-Z0-9_+.-]{1,128}', name), 'Unsafe library name')
        real = owned(path, obj, 4*d.GIB)
        image = inspect(real, name, build_id)
        apple_checks(real, name, cfg.WORK/'clang/bin/llvm-nm')
        print('Linked iOS arm64 13.0', name, 'text', image['textBytes'], 'SHA256', image['sha256'])
        images[name] = image
    depfile = owned(binary/'dependentlibs.list', obj, 65536)
    listed = depfile.read_text().splitlines()
    blockers = dependencies(images, listed)
    for message in blockers:
        print('::warning::Application release blocked pending independent run-path review. '+message)
    return dict(images=images, xulLinkList=initial_list, xulExports=sorted(EXPORTS), headers=headers,
                gkrust=archive, dependentlibs=listed,
                dependentlibsSHA256=sha(depfile), appReleaseBlockers=blockers)
