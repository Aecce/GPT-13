"""Run from a fresh checkout. No release, signing or automatic retry."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import signal
import subprocess as sp
import sys
import time

ROOT = Path.cwd().resolve()
WORK = ROOT / '.gecko-ci'
FF = WORK / 'engine/firefox'
DIST = FF / 'obj-aarch64-apple-ios/dist'
THEME = FF / 'toolkit/mozapps/extensions/default-theme'
TAR = ROOT / '.handoff/engine.tar.zst'
STATE = WORK / 'gate.json'
ENV = os.environ
STAGE = ENV.get('STAGE', '')
GIB = 1024**3
TAG = 'FIREFOX_153_0_4_RELEASE'
REV = 'c178247e1dfea52241a6b18b18cf3a00f8da935c'
URL = 'https://github.com/mozilla-firefox/firefox.git'
LOCK = {
    'patches': '1b7f47f5d31252a31565e5313feb6d46b3251464',
    'tools/development/build-gecko.sh': 'c1da3018dfa3efa624586fd221567751e42ba442',
    'browser/project-reynardgpt.yml': '6472f546ec91016c1531210ed5ca51ac213ce7cc',
    'browser/Configuration/Reynard.xcconfig': '7ce9584f1a733e44df7d410521b22970893b81f5',
    'browser/Scripts/AddGecko.sh': 'b57339b2d37ac6b436956e4d88fb128d2d10e886',
    'LICENSE': 'f288702d2fa16d3cdf0035b15a9fcbc552cd88e7',
    'LICENSE.firefox': 'd0a1fa1482eea82e19510e7920cbe3a03e41f691',
    'NOTICE.md': '75150e5f8c177949bd8abd16abce8f15b34a272f',
}
TC = 'https://firefox-ci-tc.services.mozilla.com/api/queue/v1/task/'
TOOLS = {
    'clang.tar.zst': (TC+'KoZC94zsRnyGFnUOqI7EJQ/artifacts/public/build/clang.tar.zst',
                      'debe5376a64f39d4d07f11b0a79962f53ba410a1ed86a099bc56e950c969a691'),
    'node.tar.zst': (TC+'Vv_I7frIQyGsOpzveKLrmg/artifacts/public/build/node.tar.zst',
                     'fa51ab131e47a3fd254d15a1c7d4f5bea0c1bf4be91021241fb16d9811751d68'),
    'xcodegen.zip': ('https://github.com/yonaskolb/XcodeGen/releases/download/2.49.1/xcodegen.zip',
                      '85a9fc411a8d0c1679093b9cd56f6cc4d6b360758eb8a0819cc730e10730f63b'),
}
MODE = {'inspect':'', 'preflight':'', 'compile':'', 'resume2':'cp1', 'resume3':'cp2',
        'link':'dist', 'bundle':'dist'}
MOZ = """ac_add_options --enable-application=mobile/ios
ac_add_options --target=aarch64-apple-ios
ac_add_options --enable-ios-target=13.0
ac_add_options --enable-webrtc
ac_add_options --enable-optimize
ac_add_options --enable-release
ac_add_options --enable-rust-simd
ac_add_options --without-wasm-sandboxed-libraries
ac_add_options --disable-debug
ac_add_options --disable-tests
"""
CLANG = WORK/'clang/bin/clang'
NODE = WORK/'node/bin/node'
PROJECT = WORK/'browser/ReynardGPT.xcodeproj'
APP = WORK/'derived/Build/Products/Release-iphoneos/ReynardGPT.app'
NOTICES = ('LICENSE', 'LICENSE.firefox', 'NOTICE.md')


def require(ok, reason):
    if not ok:
        raise SystemExit(reason)


def run(*args, cwd=ROOT, capture=False, timeout=180, **kwargs):
    args = list(map(str, args))
    print('+', shlex.join(args if len(args)<100 else args[:4]), '...' if len(args)>=100 else '')
    result = sp.run(args, cwd=cwd, stdin=sp.DEVNULL, check=True, timeout=timeout,
                    stdout=sp.PIPE if capture else None, text=True, **kwargs)
    if capture:
        return result.stdout.strip()


def read(*args, **kwargs):
    return run(*args, capture=True, **kwargs)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1024*1024), b''):
            h.update(b)
    return h.hexdigest()


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def output(name, value):
    print(name, value)
    with open(ENV['GITHUB_OUTPUT'], 'a') as f:
        print(name+'='+value, file=f)


def validhex(s):
    return re.fullmatch('[0-9a-f]{64}', s) is not None


def check_inputs(stage, expected, archive):
    require(stage in MODE, 'Unknown stage')
    require((expected == '' if stage in ('inspect','preflight') else validhex(expected)),
            'Use a successful preflight fingerprint for this branch')
    require(validhex(archive) if MODE[stage] else archive == '',
            'Provide a trusted prior archive SHA256 only for resume/link/bundle')


def key(fp, kind, digest):
    return f'gpt13-v1-{fp}-{kind}-{digest}'


def space(required):
    free = shutil.disk_usage(ROOT).free / GIB
    print(f'Available {free:.1f} GiB, required {required} GiB')
    require(free >= required, 'Insufficient free disk. Stop here. Do not delete SDKs or user files.')


def sources():
    require((ROOT/'engine/release.txt').read_text().strip()==TAG, 'Wrong Firefox release')
    for path, oid in LOCK.items():
        require(read('git','rev-parse','HEAD:'+path)==oid, 'Lock mismatch: '+path)
    link = read('git','ls-tree','HEAD','engine/firefox')
    if link:
        require(link.split()[:3]==['160000','commit',REV], 'Firefox gitlink mismatch')
    else:
        print('No gitlink in exported mirror. Require both immutable commit and remote release tag.')
    require(not read('git','status','--porcelain','--untracked-files=all'), 'Use a clean checkout')
    files = sorted((ROOT/'patches').rglob('*.patch'))
    require(len(files)==314 and all(not p.is_symlink() for p in files), 'Expected 314 regular patches')
    digest_map = {str(p.relative_to(ROOT)):sha(p) for p in files}
    require(fingerprint(digest_map)=='231b2cb3b02f35332547cbe83efdc52f746469c4bc6cac2831a743deea55a0a5',
            'Unexpected bytes in patch set')
    return digest_map


def tools():
    for name, (url, digest) in TOOLS.items():
        dest = WORK/name
        run('curl','--fail','--silent','--show-error','--location','--proto','=https',
            '--max-time','360','-o',dest,url,timeout=380)
        require(sha(dest)==digest, 'Tool digest mismatch: '+name)
        if name.endswith('.zip'):
            run('ditto','-x','-k',dest,WORK/'gen')
        else:
            run('zstd','-d',dest,'-o',WORK/'tool.tar')
            run('tar','-xf',WORK/'tool.tar','-C',WORK)
            (WORK/'tool.tar').unlink()
        dest.unlink()
    for binary in (CLANG,CLANG.parent/'clang++',NODE):
        run('lipo',binary,'-verify_arch','arm64')
    compiler = read(CLANG,'--version')
    node = read(NODE,'-v')
    require(re.search(r'clang version 21\.',compiler) and 'arm64' in compiler.replace('aarch64','arm64'),
            'Require native Mozilla Clang 21')
    require(node.startswith('v22.') and read(NODE,'-p','process.arch')=='arm64', 'Require arm64 Node 22')
    run('rustup','toolchain','install','1.94.1','--profile','minimal','--target','aarch64-apple-ios',
        '--no-self-update',timeout=420)
    rust = read('rustc','-Vv')
    require('host: aarch64-apple-darwin' in rust and 'release: 1.94.1' in rust and
            'aarch64-apple-ios' in read('rustup','target','list','--installed').split(), 'Rust target missing')
    return dict(clang=compiler,node=node,rust=rust,cargo=read('cargo','-V'))


def project():
    binaries = [p for p in (WORK/'gen').rglob('xcodegen') if p.is_file() and os.access(p,os.X_OK)]
    require(len(binaries)==1, 'Review XcodeGen archive layout')
    gen = binaries[0]
    require('2.49.1' in read(gen,'version'), 'XcodeGen mismatch')
    for name in ('browser','tests'):
        shutil.copytree(ROOT/name, WORK/name, symlinks=True)
    # Separate linking from copying/signing the runtime. Only change the isolated copy.
    spec = WORK/'browser/project-reynardgpt.yml'
    text = spec.read_text()
    start = text.index('    postBuildScripts:')
    end = text.index('    settings:', start)
    require('AddGecko.sh' in text[start:end], 'Unexpected post-build phase')
    spec.write_text(text[:start]+text[end:])
    run(gen,'generate','--spec',spec,'--project',spec.parent,'--project-root',spec.parent,cwd=WORK)
    data = json.loads(read('plutil','-convert','json','-o','-',PROJECT/'project.pbxproj'))['objects']
    targets = {t['name']:t for t in data.values() if t['isa']=='PBXNativeTarget'}
    required = {'ReynardGPT':['GPTTextPreview.swift','GPTTextViewController.swift','main.swift'],
                'GeckoView':['ExtensionBridge.mm'], 'Reynard Helper':['Helper.swift','main.m']}
    for name in required:
        phases = [data[p] for p in targets[name]['buildPhases']]
        require(all(p['isa']!='PBXShellScriptBuildPhase' for p in phases), 'Unexpected shell phase')
        paths = [data[data[f]['fileRef']]['path'] for p in phases if p['isa']=='PBXSourcesBuildPhase'
                 for f in p['files']]
        for item in required[name]:
            require(sum(Path(s).name==item for s in paths)==1, name+' missing source '+item)
        if name=='ReynardGPT':
            for path in (WORK/'browser/ReynardGPT').rglob('*.swift'):
                require(sum(Path(s).name==path.name for s in paths)==1,'Missing or duplicate '+path.name)
        settings = read('xcodebuild','-project',PROJECT,'-target',name,'-configuration','Release',
                        '-sdk','iphoneos','-showBuildSettings')
        for k,v in [('IPHONEOS_DEPLOYMENT_TARGET','13.0'),('ARCHS','arm64')]:
            require(re.search(r'(?m)^\s*'+k+' = '+re.escape(v)+r'\s*$',settings), name+' unexpected '+k)
        print(name, 'arm64 iphoneos deployment 13.0',len(paths),'sources')


def gate():
    expected, digest = ENV.get('EXPECTED',''), ENV.get('ARCHIVE','')
    check_inputs(STAGE, expected, digest)
    patches = sources()
    print('Source lock:', REV, 'patches:', len(patches), fingerprint(patches))
    print('Host:', platform.system(), platform.machine(), 'free GiB:', shutil.disk_usage(ROOT).free/GIB)
    require(platform.system()=='Darwin' and platform.machine()=='arm64' and
            ENV.get('RUNNER_ARCH')=='ARM64' and read('sysctl','-n','hw.optional.arm64')=='1',
            'Native macos-15 ARM64 required. Intel validation cannot build this toolchain.')
    require(ENV.get('RUSTUP_TOOLCHAIN')=='1.94.1' and not WORK.exists() and not TAR.parent.exists(),
            'Expected empty hosted workspace and pinned Rust toolchain')
    require(sys.version_info[:2] == (3,12), 'Use cached native Python 3.12')
    xc = read('xcodebuild','-version')
    ios = read('xcrun','--sdk','iphoneos','--show-sdk-path')
    mac = read('xcrun','--sdk','macosx','--show-sdk-path')
    versions = {s:read('xcrun','--sdk',s,'--show-sdk-version') for s in ('iphoneos','macosx')}
    print(xc,versions,ios,mac)
    require(xc=='Xcode 16.4\nBuild version 16F6' and versions=={'iphoneos':'18.5','macosx':'15.5'},
            'Select Xcode 16.4 (16F6) with iOS 18.5 and macOS 15.5 SDKs')
    require((Path(mac)/'usr/include/xpc/xpc.h').is_file(), 'Missing XPC compatibility header')
    for cmd in ('gh','curl','rustup','zstd','git','tar','ditto','plutil','lipo','xcrun'):
        require(shutil.which(cmd), 'Runner missing '+cmd)
    prepare_patches(WORK/'normalized')
    space(14 if STAGE in ('link','bundle') else 40)
    refs = read('git','ls-remote','--exit-code',URL,'refs/tags/'+TAG,'refs/tags/'+TAG+'^{}')
    refs = {r:v for v,r in (s.split() for s in refs.splitlines())}
    require(refs.get('refs/tags/'+TAG+'^{}',refs.get('refs/tags/'+TAG))==REV, 'Remote tag moved')
    if STAGE=='inspect':
        print('Source metadata, SDK and free space passed. No engine tools, source checkout or compile.')
        return
    versions.update(tools())
    project()
    smoke = WORK/'check.cpp'
    smoke.write_text('#include <stdint.h>\n#include <xpc/xpc.h>\nint main(){return 0;}\n')
    run(CLANG.parent/'clang++','-target','arm64-apple-ios13.0','-isysroot',ios,
        '-idirafter',mac+'/usr/include','-std=c++20','-fsyntax-only',smoke)
    (WORK/'check.rs').write_text('pub fn check() -> usize { 1 }')
    run('rustc','--target','aarch64-apple-ios','--crate-type','lib',WORK/'check.rs','-o',WORK/'check.rlib')
    # Only engine-affecting inputs enter the key. App-only edits can link the same dist.
    info = dict(rev=REV,tag=TAG,locks=LOCK,tools=TOOLS,versions=versions,xc=xc,
                mac=mac,ios=ios,root=str(ROOT),os=read('sw_vers','-buildVersion'),
                sdkBuild=read('xcrun','--sdk','iphoneos','--show-sdk-build-version'),
                python=sys.version,executable=sys.executable,config=MOZ,patches=fingerprint(patches),
                driver=sha(Path(__file__)),workflow=sha(ROOT/'.github/workflows/gecko-manual.yml'))
    fp = fingerprint(info)
    print(json.dumps(info,sort_keys=True))
    require(not expected or expected==fp,'Environment changed. Review a fresh preflight before building.')
    space(8 if STAGE in ('link','bundle') else 34)
    STATE.write_text(json.dumps(info))
    output('fingerprint',fp)
    if MODE[STAGE]:
        output('restore',key(fp,MODE[STAGE],digest))
    if STAGE=='preflight':
        print('Preflight only. No Firefox checkout or compilation.')


def identity():
    facts = json.loads(STATE.read_text())
    require(fingerprint(facts)==ENV['EXPECTED'],'Gate fingerprint mismatch')
    return facts


def patches(directory, paths):
    # Single atomic patch batch; no 3-way fallback and no prompt.
    require(paths, 'Empty patch set')
    run('git','apply','--check','--index','--whitespace=nowarn',*paths,cwd=directory)
    run('git','apply','--index','--whitespace=nowarn',*paths,cwd=directory)
    require(not read('git','ls-files','-u',cwd=directory), 'Unresolved conflicts')
    print('Patched source tree:',read('git','write-tree',cwd=directory))


def checkout():
    space(34)
    FF.mkdir(parents=True)
    run('git','init','-q',cwd=FF)
    run('git','remote','add','origin',URL,cwd=FF)
    ref = 'refs/tags/'+TAG
    run('git','fetch','--no-tags','--depth=1','origin',ref+':'+ref,cwd=FF,timeout=1800)
    require(read('git','rev-parse',TAG+'^{commit}',cwd=FF)==REV,'Fetched wrong Firefox revision')
    run('git','checkout','--detach',REV,cwd=FF,timeout=600)
    require(read('git','rev-parse','HEAD',cwd=FF)==REV and
            not read('git','status','--porcelain',cwd=FF),'Dirty/incorrect source')
    patches(FF,prepare_patches(WORK/'normalized'))
    for ext, prefix in [('h','d1f82b4'),('mm','dd77a34')]:
        require(read('git','hash-object','widget/uikit/GeckoEditableSupport.'+ext,cwd=FF).startswith(prefix),
                'Corrected patch content mismatch')
    (FF/'.mozconfig').write_text(MOZ)


def check_binary(path, maximum=(15,0)):
    require(read('lipo','-archs',path)=='arm64','Unexpected slices in '+str(path))
    meta = read('xcrun','vtool','-show-build',path)
    m = re.search(r'minos\s+(\d+)\.(\d+)',meta)
    require(re.search(r'platform\s+IOS\s',meta) and m and tuple(map(int,m.groups()))<=maximum,
            'Wrong platform or deployment minimum: '+str(path))


def dist_check():
    for p in (DIST/'include/GeckoView',THEME,DIST/'bin/XUL'):
        require(p.exists(),'Missing '+str(p))
    for lib in ['mozglue','nss3','freebl3','softokn3','lgpllibs','mozavcodec','mozavutil','gkcodecs','mozinference']:
        require((DIST/f'bin/lib{lib}.dylib').exists(),'Missing lib'+lib)
    for p in [DIST/'bin/XUL',*sorted((DIST/'bin').glob('*.dylib'))]:
        check_binary(p)


def verify_archive(path, digest, hit):
    require(hit=='true' and validhex(digest) and path.is_file() and not path.is_symlink()
            and sha(path)==digest, 'Cache missing, inexact or corrupted. Never use fallback keys.')


def unpack():
    identity()
    verify_archive(TAR,ENV['ARCHIVE'],ENV.get('HIT'))
    require(not FF.exists(),'Refuse to overlay an existing source tree')
    # Only restore digest-reviewed output from this workflow in the same trusted branch.
    run('bash','-euo','pipefail','-c','zstd -dc "$1" | tar -xpf - -C "$2"',
        'unpack',TAR,WORK,timeout=1200)
    meta = json.loads((WORK/'handoff.json').read_text())
    require(meta['fingerprint']==ENV['EXPECTED'] and meta['kind']==MODE[STAGE], 'Wrong checkpoint stage')
    TAR.unlink()
    if MODE[STAGE]=='dist':
        dist_check()
    else:
        require(read('git','rev-parse','HEAD',cwd=FF)==REV and
                read('git','write-tree',cwd=FF)==meta['tree'] and (FF/'.mozconfig').read_text()==MOZ,
                'Wrong source, patched index or mozconfig')


def handoff(kind):
    space(10)
    meta = dict(fingerprint=ENV['EXPECTED'],kind=kind,tree=read('git','write-tree',cwd=FF))
    (WORK/'handoff.json').write_text(json.dumps(meta))
    TAR.parent.mkdir(exist_ok=True)
    is_dist = kind=='dist'
    paths = [DIST/'bin',DIST/'include',THEME] if is_dist else [FF]
    args = ['tar','-chf' if is_dist else '-cf','-','handoff.json',*[str(p.relative_to(WORK)) for p in paths]]
    run('bash','-euo','pipefail','-c',
        'out=$1; shift; COPYFILE_DISABLE=1 "$@" | zstd -3 -T2 -o "$out"',
        'pack',TAR,*args,cwd=WORK,timeout=1500)
    require(TAR.stat().st_size<=8*GIB,'Checkpoint exceeds free handoff budget. Stop.')
    space(2 + TAR.stat().st_size/GIB)
    digest = sha(TAR)
    print('Kind:',kind,'archive SHA256 (usable only after verified cache save):',digest)
    output('key',key(ENV['EXPECTED'],kind,digest))


def compile_slice():
    facts = identity()
    if STAGE=='compile':
        checkout()
    else:
        require((WORK/'handoff.json').is_file() and (FF/'.mozconfig').read_text()==MOZ,
                'Missing validated checkpoint')
    space(12)
    flags = '-idirafter '+facts['mac']+'/usr/include'
    env = dict(ENV,CC=str(CLANG),CXX=str(CLANG)+'++',HOST_CC=str(CLANG),HOST_CXX=str(CLANG)+'++',
               NODEJS=str(NODE),PATH=str(NODE.parent)+':'+ENV['PATH'],CFLAGS=flags,CXXFLAGS=flags,
               REYNARD_DISABLE_RUST_LTO='1',CARGO_BUILD_JOBS='1',MOZBUILD_STATE_PATH=str(WORK/'mozbuild'),
               MOZ_NOSPAM='1',MACH_NO_TERMINAL_FOOTER='1')
    deadline = int(ENV['STARTED'])+280*60
    require(time.time()<deadline-300, 'Insufficient remaining compile budget')
    cmd = [sys.executable,'mach','build','--jobs','2']
    print('+',shlex.join(cmd),flush=True)
    proc = sp.Popen(cmd,cwd=FF,env=env,stdin=sp.DEVNULL,start_new_session=True)
    while proc.poll() is None:
        free = shutil.disk_usage(ROOT).free
        if time.time()>=deadline or free<11*GIB:
            try:
                os.killpg(proc.pid,signal.SIGTERM)
            except ProcessLookupError:
                pass
            for _ in range(90):
                proc.poll()
                try:
                    os.killpg(proc.pid,0)
                except ProcessLookupError:
                    break
                time.sleep(1)
            else:
                os.killpg(proc.pid,signal.SIGKILL)
                raise SystemExit('Unclean stop. No checkpoint saved.')
            require(free>=11*GIB,'Disk reserve reached. Do not rerun on this image.')
            require(STAGE!='resume3','Third slice exhausted. No automatic retries.')
            handoff('cp1' if STAGE=='compile' else 'cp2')
            return
        time.sleep(5)
    require(proc.returncode==0,f'mach failed ({proc.returncode}). No checkpoint saved.')
    dist_check()
    handoff('dist')


def quota():
    identity()
    # Leave a conservative margin for compression overhead, cache accounting and other jobs.
    response = read('gh','api','repos/'+ENV['GITHUB_REPOSITORY']+'/actions/cache/usage')
    used = json.loads(response)['active_caches_size_in_bytes']
    size = TAR.stat().st_size
    print('Active cache bytes:',used,'handoff bytes:',size)
    require(0<=used and used+size<=9_000_000_000,
            'Free cache budget unavailable. Stop; do not increase paid quota or evict unrelated data.')


def link():
    identity()
    dist_check()
    space(5)
    run('xcodebuild','-project',PROJECT,'-scheme','ReynardGPT','-configuration','Release',
        '-sdk','iphoneos','-destination','generic/platform=iOS','-derivedDataPath',WORK/'derived',
        '-jobs','2','ARCHS=arm64','CURRENT_BUILD='+ENV['GITHUB_RUN_NUMBER'],'CURRENT_VERSION=0.1.26',
        'CODE_SIGNING_ALLOWED=NO','CODE_SIGNING_REQUIRED=NO','build',timeout=1900)
    for binary in ('ReynardGPT','PlugIns/Reynard Helper.appex/Reynard Helper',
                   'Frameworks/GeckoView.framework/GeckoView'):
        check_binary(APP/binary)
    print('Unsigned link verified. No signing, installation or runtime validation.')


def bundle():
    identity()
    space(3)
    # A diagnostic tar with separate inputs, never an IPA or an altered signed app.
    info = WORK/'diagnostic'
    info.mkdir()
    for name in NOTICES:
        shutil.copyfile(ROOT/name,info/name)
    shutil.copyfile(STATE,info/'engine.json')
    (info/'commit.txt').write_text(read('git','rev-parse','HEAD')+'\n'+ENV['ARCHIVE']+'\n')
    result = WORK/'unsigned-diagnostics.tar'
    run('tar','-chf',result,'diagnostic',APP.relative_to(WORK),
        (DIST/'bin').relative_to(WORK),THEME.relative_to(WORK),cwd=WORK)
    listing = set(read('tar','-tf',result).splitlines())
    require(all('diagnostic/'+s in listing for s in NOTICES) and
            str((APP/'ReynardGPT').relative_to(WORK)) in listing and
            str((DIST/'bin/XUL').relative_to(WORK)) in listing, 'Incomplete diagnostics')
    print('Ephemeral unsigned diagnostics only, SHA256:', sha(result))


REQUEST = '.github/gecko-ci-request.json'
REF = 'refs/heads/validation/ios15'


def unique_keys(pairs):
    require(len(dict(pairs)) == len(pairs), 'Duplicate request key')
    return dict(pairs)


def parse_request(raw):
    require(0 < len(raw) <= 1024, 'Invalid request length')
    try:
        obj = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_keys)
    except (ValueError, RecursionError):
        raise SystemExit('Expected a UTF-8 JSON request')
    require(isinstance(obj, dict) and set(obj) == {'stage', 'expected', 'archive'}
            and all(isinstance(v, str) for v in obj.values()), 'Invalid request schema')
    check_inputs(obj['stage'], obj['expected'], obj['archive'])
    return obj


def committed_request():
    require(ENV.get('GITHUB_ACTIONS')=='true' and ENV.get('RUNNER_ENVIRONMENT')=='github-hosted'
            and ENV.get('GITHUB_EVENT_NAME')=='push' and ENV.get('GITHUB_RUN_ATTEMPT')=='1'
            and ENV.get('GITHUB_REF')==REF and Path(ENV['GITHUB_WORKSPACE']).resolve()==ROOT,
            'Requires first hosted push to validation/ios15')
    event = json.loads(Path(ENV['GITHUB_EVENT_PATH']).read_text())
    require(event['repository']['visibility']=='public' and event['repository']['private'] is False,
            'Public repository only')
    require(event['ref']==REF and event['deleted'] is False and
            event['after']==ENV['GITHUB_SHA']==read('git','rev-parse','HEAD'), 'Wrong push or checkout')
    path = ROOT / REQUEST
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 1024
            and read('git','ls-tree','HEAD',REQUEST).startswith('100644 blob ')
            and read('git','hash-object','--no-filters',REQUEST)==read('git','rev-parse','HEAD:'+REQUEST),
            'Require an unchanged committed request file')
    obj = parse_request(path.read_bytes())
    parent = read('git','rev-parse','HEAD^1')
    changed = read('git','diff','--name-only','--no-renames',parent,'HEAD','--').splitlines()
    require(REQUEST in changed,'HEAD must explicitly change the request')
    if obj['stage']!='preflight':
        require(event['before']==parent and changed==[REQUEST] and
                read('git','rev-list','--parents','-n','1','HEAD').split()==[event['after'],parent],
                'Push exactly one non-merge request-only commit for this stage')
    return obj


def main():
    if sys.argv[1:]==['audit']:
        print('Patch SHA256:',fingerprint(sources()))
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            prepare_patches(Path(td))
        return
    obj = committed_request()
    if sys.argv[1:]==['request']:
        require(not read('git','status','--porcelain','--untracked-files=all'), 'Use a clean checkout')
        values = ''.join(f'{k.upper()}={obj[k]}\n' for k in ('stage','expected','archive'))
        with open(ENV['GITHUB_ENV'],'a') as out:
            out.write(values+f'STARTED={int(time.time())}\n')
        output('stage',obj['stage'])
        return
    require(all(ENV.get(k.upper())==v for k,v in obj.items()), 'Stage does not match committed request')
    steps = {'gate':gate}
    if STAGE in ('compile','resume2','resume3'):
        steps.update(compile=compile_slice, quota=quota)
    if MODE[STAGE]:
        steps['unpack']=unpack
    if STAGE in ('link','bundle'):
        steps['link']=link
    if STAGE=='bundle':
        steps['bundle']=bundle
    require(len(sys.argv)==2 and sys.argv[1] in steps, 'Invalid operation for stage')
    steps[sys.argv[1]]()


def prepare_patches(dest):
    dest.mkdir(parents=True, exist_ok=True)
    files = []
    fixed = set()
    allowed = {'widget/uikit/GeckoEditableSupport.'+ext for ext in ('h','mm')}
    for path in sorted((ROOT/'patches').rglob('*.patch')):
        name = str(path.relative_to(ROOT/'patches'))[:-6]
        header, rest = path.read_bytes().split(b'\n',1)
        normal = f'diff --git a/{name} b/{name}'.encode()
        if name in allowed:
            require(header==f'diff --git a/engine/firefox/{name} b/engine/firefox/{name}'.encode()
                    and b'+++ b/'+name.encode()+b'\n' in rest, 'Review patch normalization: '+name)
            path = dest/path.name
            path.write_bytes(normal+b'\n'+rest)
            fixed.add(name)
        else:
            require(header==normal, 'Unexpected target '+name)
        files.append(path)
    require(fixed==allowed and len(files)==314, 'Unexpected patch set')
    lines = read('git','apply','--numstat',*files).splitlines()
    require(len(lines)==len(files),'Patch count mismatch')
    print('314 patch headers parsed, two locked path corrections only')
    return files


if __name__=='__main__':
    main()
