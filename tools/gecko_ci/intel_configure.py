"""One reviewed Intel configure request. No Gecko build, cache or publication."""
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import signal
import subprocess
import sys
import time

import driver as common
import intel_probe as intel
from driver import ROOT, fingerprint, read, require, run, sha, space

REQUEST = '.github/gecko-intel-configure-request.json'
WORKFLOW = '.github/workflows/gecko-intel-configure.yml'
REPO = 'Aecce/GPT-13'
ORIGINAL = '67a42390d152b075ec56ffe52db381fc1d1564c8'
PATCHED = '35aebec439d1d8f810fec5b5cfed9f50255dd7ff'
LOCK = {
    'tools/gecko_ci/driver.py': 'e9add3f0d56673e50a9b8c4eeab0cb1f5a5b8bb5',
    'tools/gecko_ci/intel_probe.py': '292e825fa4ea57a291cb4250c9123d35abc680cf',
    intel.REQUEST: 'd0f633965a3a09d7970f655adc34c3f3cd982a9e',
}
BODY = (b'{"stage":"intel-configure","revision":"c178247e1dfea52241a6b18b18cf3a00f8da935c",'
        b'"patchedTree":"35aebec439d1d8f810fec5b5cfed9f50255dd7ff","attempt":1}\n')
CBINDGEN = ('WFBMM4wvRGObt-GkDFW84A', 1889859,
            '6640731a5e05c61652f1fe3d8a9188aba0ac6b7f7e4dec3b6c3bcc41a78f884b')
LIBCLANG_SHA = '18c11b8da356d7bb316f7f9a81bbaa52e24052e000b9113401954ad767f24c74'
CBINDGEN_SHA = 'b3754bff85ef28a729c5eea1490f9492584bd70f9665077d4841dbd380faa918'
WORK = ROOT / '.gecko-intel-configure'
FF = WORK / 'engine/firefox'
OBJ = FF / 'obj-aarch64-apple-ios'
PYTHON = '3.12.10'
RESERVE = 14


def request():
    e = os.environ
    require(e.get('GITHUB_ACTIONS') == 'true' and e.get('RUNNER_ENVIRONMENT') == 'github-hosted'
            and e.get('GITHUB_EVENT_NAME') == 'push' and e.get('GITHUB_REF') == common.REF
            and e.get('GITHUB_REPOSITORY') == REPO and e.get('GITHUB_RUN_ATTEMPT') == '1'
            and Path(e['GITHUB_WORKSPACE']).resolve() == ROOT,
            'Only the first hosted validation/ios15 push for '+REPO+' is authorized')
    event = json.loads(Path(e['GITHUB_EVENT_PATH']).read_text())
    repo = event['repository']
    require(repo['full_name'] == REPO and repo['private'] is False and repo['visibility'] == 'public'
            and all(event[k] is False for k in ('forced', 'created', 'deleted'))
            and event['ref'] == common.REF and event['after'] == e['GITHUB_SHA'],
            'Reject private, forced, creation, deletion or mismatched push')
    require(read('git', 'rev-list', '--parents', '-n', '1', 'HEAD').split()
            == [event['after'], event['before']]
            and read('git', 'diff', '--no-renames', '--name-status', 'HEAD^1', 'HEAD', '--')
            == 'A\t'+REQUEST, 'Add only the first configure request in its own single commit')
    p = Path(REQUEST)
    require(not p.is_symlink() and p.is_file() and p.stat().st_size == len(BODY)
            and p.read_bytes() == BODY and json.loads(BODY)['revision'] == common.REV
            and json.loads(BODY)['patchedTree'] == PATCHED
            and read('git', 'ls-tree', 'HEAD', REQUEST)
            == '100644 blob '+read('git', 'hash-object', '--no-filters', REQUEST)+'\t'+REQUEST,
            'Require the canonical Intel configure request')
    for path, oid in LOCK.items():
        require(read('git', 'rev-parse', 'HEAD:'+path) == oid, 'Intel prerequisite drift: '+path)


def guarded(argv, cwd, seconds, env=None):
    """Hard failure on timeout, low disk or nonzero exit, including child processes."""
    cmd = list(map(str, argv))
    print('+', shlex.join(cmd), 'budget(s)', seconds, flush=True)
    stop = time.monotonic() + seconds
    space(RESERVE)
    proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, env=env,
                            start_new_session=True)
    try:
        while proc.poll() is None:
            require(shutil.disk_usage(ROOT).free >= RESERVE * common.GIB,
                    'Below 14 GiB reserve, stop without deleting files')
            left = stop - time.monotonic()
            require(left > 0, 'Stage timed out: '+cmd[0])
            try:
                proc.wait(timeout=min(left, 5))
            except subprocess.TimeoutExpired:
                continue
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, cmd)
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    pass
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
    space(RESERVE)


def host():
    cfg = intel.host()
    print('Host Python', sys.executable, platform.python_version())
    require(platform.python_version() == PYTHON and sys.implementation.name == 'cpython',
            'Review Python drift. Require native CPython '+PYTHON)
    require(all(shutil.which(name) for name in ('make', 'git', 'perl', 'bash')),
            'Missing macOS host build tools')
    require(not any(c.isspace() for c in str(WORK)+cfg['macroot']+cfg['iosroot']),
            'Firefox cannot use paths containing whitespace')
    require(not WORK.exists() and not WORK.is_symlink(), 'Require an unused Intel work directory')
    cfg.update(python=platform.python_version(),
               macBuild=read('xcrun', '--sdk', 'macosx', '--show-sdk-build-version'))
    return cfg


def extra_tools():
    task, size, digest = CBINDGEN
    archive = WORK/'cbindgen.tar.zst'
    url = common.TC+task+'/artifacts/public/build/'+archive.name
    run('curl', '-fsSL', '--proto', '=https', '--proto-redir', '=https', '--connect-timeout',
        '15', '--max-time', '90', '--max-filesize', size, '-o', archive, url, timeout=100)
    require(archive.stat().st_size == size and sha(archive) == digest, 'cbindgen archive mismatch')
    tar = WORK/'cbindgen.tar'
    run('zstd', '-d', archive, '-o', tar)
    run('tar', '-xf', tar, '-C', WORK, 'cbindgen/cbindgen')
    cb = WORK/'cbindgen/cbindgen'
    lib = WORK/'clang/lib/libclang.dylib'
    for path, expected in ((cb, CBINDGEN_SHA), (lib, LIBCLANG_SHA)):
        require(path.is_file() and not path.is_symlink() and sha(path) == expected,
                'Wrong host binary: '+path.name)
        run('lipo', path, '-verify_arch', 'x86_64')
    version = read(cb, '--version')
    require(version == 'cbindgen 0.29.4', 'Unexpected cbindgen release')
    run(sys.executable, '-I', '-B', '-c',
        'import ctypes,sys; ctypes.CDLL(sys.argv[1]).clang_getAddressSpace', lib)
    return version


def check_release():
    ref = 'refs/tags/'+common.TAG
    refs = read('git', 'ls-remote', '--exit-code', common.URL, ref, ref+'^{}', timeout=90)
    tags = {name: rev for rev, name in (line.split() for line in refs.splitlines())}
    require(tags.get(ref+'^{}', tags.get(ref)) == common.REV, 'Firefox release tag drift')


def check_tree(ff, expected):
    require(read('git', 'write-tree', cwd=ff) == expected, 'Unexpected Firefox index tree')
    run('git', 'diff', '--quiet', '--', cwd=ff)


def apply_checked(ff, paths):
    require(read('git', 'rev-parse', 'HEAD', cwd=ff) == common.REV
            and read('git', 'rev-parse', 'HEAD^{tree}', cwd=ff) == ORIGINAL
            and not read('git', 'status', '--porcelain', '--untracked-files=all', cwd=ff),
            'Unclean Firefox checkout or incorrect source revision')
    check_tree(ff, ORIGINAL)
    common.patches(ff, paths)
    check_tree(ff, PATCHED)
    changed = read('git', 'diff', '--cached', '--no-renames', '--name-only', 'HEAD', '--',
                   cwd=ff).splitlines()
    targets = sorted(str(p.relative_to(ROOT/'patches'))[:-6]
                     for p in (ROOT/'patches').rglob('*.patch'))
    require(len(changed) == 314 and sorted(changed) == targets, 'Unexpected patched file list')
    print('Verified', common.REV, ORIGINAL, '->', PATCHED, '314 targets', fingerprint(targets))


def checkout(paths):
    space(40)
    FF.mkdir(parents=True)
    run('git', 'init', '-q', cwd=FF)
    run('git', 'config', 'core.autocrlf', 'false', cwd=FF)
    run('git', 'remote', 'add', 'origin', common.URL, cwd=FF)
    ref = 'refs/tags/'+common.TAG
    guarded(['git', 'fetch', '--no-tags', '--depth=1', 'origin', ref+':'+ref], FF, 16*60)
    require(read('git', 'rev-parse', ref+'^{commit}', cwd=FF) == common.REV
            and read('git', 'rev-parse', ref+'^{tree}', cwd=FF) == ORIGINAL
            and read('git', 'rev-parse', '--is-shallow-repository', cwd=FF) == 'true'
            and read('git', 'rev-list', '--count', common.REV, cwd=FF) == '1',
            'Require the pinned, depth-one Firefox release')
    guarded(['git', 'checkout', '--quiet', '--detach', common.REV], FF, 7*60)
    space(20)
    apply_checked(FF, paths)


def mozconfig(cfg):
    return (common.MOZ
            + 'ac_add_options --disable-bootstrap\n'
            + 'ac_add_options --with-macos-sdk='+cfg['macroot']+'\n'
            + 'ac_add_options --with-ios-sdk='+cfg['iosroot']+'\n'
            + 'ac_add_options --with-libclang-path='+str(WORK/'clang/lib')+'\n'
            + 'mk_add_options MOZ_OBJDIR=@TOPSRCDIR@/'+OBJ.name+'\n')


def build_env(cfg, clang):
    # Mach, configure.py and Rust need the selected host tools, not the Actions runtime.
    env = {k: os.environ[k] for k in ('HOME', 'TMPDIR', 'USER', 'LOGNAME', 'SHELL',
           'RUSTUP_HOME', 'CARGO_HOME', 'DEVELOPER_DIR') if k in os.environ}
    flags = '-idirafter '+cfg['macroot']+'/usr/include'
    node = WORK/'node/bin/node'
    rust = {tool.upper(): read('rustup', 'which', '--toolchain', intel.RUST, tool)
            for tool in ('rustc', 'cargo')}
    env.update(rust, CC=str(clang), CXX=str(clang)+'++', HOST_CC=str(clang),
               HOST_CXX=str(clang)+'++', NODEJS=str(node), CBINDGEN=str(WORK/'cbindgen/cbindgen'),
               CFLAGS=flags, CXXFLAGS=flags, REYNARD_DISABLE_RUST_LTO='1',
               RUSTUP_TOOLCHAIN=intel.RUST, CARGO_BUILD_JOBS='1', CARGO_NET_OFFLINE='true',
               PATH=os.pathsep.join([str(Path(sys.executable).parent), str(node.parent),
                                     str(clang.parent), os.environ['PATH']]),
               MOZBUILD_STATE_PATH=str(WORK/'mozbuild'), MOZCONFIG=str(FF/'.mozconfig'),
               GIT_TERMINAL_PROMPT='0', MACH_BUILD_PYTHON_NATIVE_PACKAGE_SOURCE='none',
               PIP_NO_INDEX='1', UV_OFFLINE='1', DISABLE_TELEMETRY='1',
               PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1', PYTHONUNBUFFERED='1',
               MOZ_NOSPAM='1', MACH_NO_TERMINAL_FOOTER='1', LC_ALL='en_US.UTF-8')
    return env


def validate_status(status, cfg, env):
    require(status.get('topobjdir') == str(OBJ) and status.get('topsrcdir') == str(FF),
            'Unexpected configure source or object directory')
    values = status['substs']
    required = dict(HOST_CPU_ARCH='x86_64', HOST_OS_ARCH='Darwin',
                    TARGET_CPU='aarch64', TARGET_OS='iOS', TARGET_KERNEL='Darwin',
                    RUST_HOST_TARGET=intel.HOST, RUST_TARGET=intel.TARGET,
                    MOZ_BUILD_APP='mobile/ios', MOZ_WIDGET_TOOLKIT='uikit',
                    MOZ_WEBRTC='1', MOZ_OPTIMIZE='1',
                    CC_TYPE='clang', HOST_CC_TYPE='clang', CC_VERSION='21.1.8',
                    HOST_CC_VERSION='21.1.8')
    for k, expected in required.items():
        require(values.get(k) == expected, 'Wrong configure result '+k+': '+str(values.get(k)))
    for k in ('ENABLE_TESTS', 'MOZ_DEBUG', 'IPHONEOS_IS_SIMULATOR'):
        require(values.get(k) in (None, ''), 'Unexpected configure feature: '+k)
    paths = dict(MACOS_SDK_DIR=cfg['macroot'], IPHONEOS_SDK_DIR=cfg['iosroot'],
                 MOZ_LIBCLANG_PATH=str(WORK/'clang/lib'))
    paths.update({k: env[k] for k in ('CBINDGEN', 'RUSTC', 'CARGO', 'NODEJS')})
    for k, path in paths.items():
        require(values.get(k) == path, 'Wrong configured path: '+k)
    for k in ('OS_CFLAGS', 'OS_CXXFLAGS'):
        require(values.get(k, [])[-2:] == ['-idirafter', cfg['macroot']+'/usr/include'],
                'Missing XPC header fallback: '+k)
    for k in ('CC', 'CXX', 'HOST_CC', 'HOST_CXX'):
        cmd = shlex.split(values[k])
        require(cmd and cmd[0] == env[k], 'Wrong configured compiler: '+k)
        sdk = cfg['macroot' if k.startswith('HOST_') else 'iosroot']
        require(cmd.count('-isysroot') == 1 and cmd[cmd.index('-isysroot')+1:][:1] == [sdk],
                'Wrong configured sysroot: '+k)
        if not k.startswith('HOST_'):
            require([v for v in cmd if v.startswith('--target=')] == ['--target='+intel.TARGET]
                    and [v for v in cmd if v.startswith('-mios-version-min=')]
                    == ['-mios-version-min=13.0'], 'Unexpected iOS compiler flags: '+k)
    return {k: values[k] for k in (*required, *paths, 'CC', 'CXX', 'HOST_CC', 'HOST_CXX',
                                     'OS_CFLAGS', 'OS_CXXFLAGS')}


def configure(cfg, env):
    space(20)
    require(not OBJ.exists() and not OBJ.is_symlink(), 'Object directory must be new')
    text = mozconfig(cfg)
    with (FF/'.mozconfig').open('x') as stream:
        stream.write(text)
    (WORK/'mozbuild').mkdir()
    print(text, flush=True)
    guarded([sys.executable, '-B', 'mach', '--no-interactive', 'configure'], FF, 13*60, env)
    check_tree(FF, PATCHED)
    require(not read('git', 'ls-files', '--others', '--exclude-standard', cwd=FF),
            'Unexpected source files generated during configure')
    require((FF/'.mozconfig').read_text() == text, 'mozconfig changed during configure')
    status = OBJ/'config.status.json'
    require(status.is_file() and not status.is_symlink()
            and (OBJ/'config.status').is_file() and (OBJ/'Makefile').is_file(),
            'Incomplete configure output in '+str(OBJ))
    return validate_status(json.loads(status.read_text()), cfg, env)


def main():
    require(len(sys.argv) == 1, 'No arguments allowed')
    request()
    cfg = host()
    digests = common.sources()
    space(48)
    WORK.mkdir()
    paths = common.prepare_patches(WORK/'normalized')
    check_release()
    clang, rustc, versions = intel.tools(WORK)
    versions['cbindgen'] = extra_tools()
    intel.smoke(WORK, cfg, clang, rustc)
    env = build_env(cfg, clang)
    checkout(paths)
    verified = configure(cfg, env)
    manifest = dict(host=cfg, tools=versions, archives=dict(intel.TOOLS, cbindgen=CBINDGEN),
                    python=PYTHON, revision=common.REV, source=ORIGINAL, patched=PATCHED,
                    locks=dict(common.LOCK, **LOCK), patches=fingerprint(digests),
                    mozconfig=mozconfig(cfg), validated=verified, gate=sha(Path(__file__)),
                    workflow=sha(Path(WORKFLOW)))
    print(json.dumps(manifest, sort_keys=True))
    print('Verified configuration:', 'gpt13-intel-config-v1-'+fingerprint(manifest))
    print('Stopped before Gecko build. No cache, app link, signing or publication.')


if __name__ == '__main__':
    main()
