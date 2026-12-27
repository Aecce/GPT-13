"""Separate, request-only Intel smoke test. No engine checkout or cache access."""
import json
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import sys
import tempfile

import driver as arm
from driver import read, run, require, sha, fingerprint, space

REQUEST = '.github/gecko-intel-request.json'
WORKFLOW = '.github/workflows/gecko-intel-probe.yml'
HOST = 'x86_64-apple-darwin'
TARGET = 'aarch64-apple-ios'
RUST = '1.94.1-'+HOST
TOOLS = {
    'clang': ('KEsXrwKHTX-MWIr_V4wRgA',451906269,
              'fd3237ef7cb9785f0d523e29cbae53512cd37e0486180eb0372fdce85f8a2330'),
    'node': ('DOnUxmMEQymUcRMItT5nuQ',39302737,
             '2b6a263c457679cd2d7d5209813b84b9bd8f470d7238a00fb3ee9bc1fd5bd7e5'),
}
# Match the exact canonical request. No environment, URL or shell fields from JSON.
FIRST_REQUEST_BLOB = '1c914a4b923b30adda3f27fb072753df92f0a3a7'
BODY = b'{"stage":"intel-smoke","revision":"c178247e1dfea52241a6b18b18cf3a00f8da935c","attempt":2}\n'


def request():
    e = os.environ
    require(e.get('GITHUB_ACTIONS')=='true' and e.get('RUNNER_ENVIRONMENT')=='github-hosted'
            and e.get('GITHUB_EVENT_NAME')=='push' and e.get('GITHUB_REF')==arm.REF
            and e.get('GITHUB_RUN_ATTEMPT')=='1' and Path(e['GITHUB_WORKSPACE']).resolve()==arm.ROOT,
            'Only the first GitHub-hosted push on validation/ios15 is allowed')
    event = json.loads(Path(e['GITHUB_EVENT_PATH']).read_text())
    require(event['repository']['private'] is False and event['repository']['visibility']=='public'
            and event['deleted'] is False and event['ref']==arm.REF and event['after']==e['GITHUB_SHA'],
            'Unexpected repository, branch or commit')
    require(read('git','rev-list','--parents','-n','1','HEAD').split()==[event['after'],event['before']]
            and read('git','diff','--no-renames','--name-only','HEAD^1','HEAD','--')==REQUEST,
            'Use a single request-only commit after reviewing the probe')
    require(read('git','rev-parse','HEAD^1:'+REQUEST)==FIRST_REQUEST_BLOB,
            'Expected the original Intel request in the parent commit')
    p = Path(REQUEST)
    require(not p.is_symlink() and p.is_file() and p.stat().st_size==len(BODY)
            and p.read_bytes()==BODY and json.loads(BODY)['revision']==arm.REV
            and read('git','ls-tree','HEAD',REQUEST).startswith('100644 blob ')
            and read('git','hash-object','--no-filters',REQUEST)==read('git','rev-parse','HEAD:'+REQUEST),
            'Invalid or modified Intel request')


def host():
    require(platform.system()=='Darwin' and platform.machine()=='x86_64'
            and os.environ.get('RUNNER_ARCH')=='X64'
            and read('uname','-m')=='x86_64'
            and read('sysctl','-n','machdep.cpu.vendor')=='GenuineIntel'
            and read('sysctl','-in','sysctl.proc_translated') in ('','0'),
            'Require native Intel Mac. No Rosetta or ARM-host fallback.')
    for cmd in ('xcrun','curl','rustup','zstd','tar','lipo','xcodebuild'):
        require(shutil.which(cmd), 'Missing '+cmd)
    xc = read('xcodebuild','-version')
    sdk = read('xcrun','--sdk','iphoneos','--show-sdk-version')
    mac = read('xcrun','--sdk','macosx','--show-sdk-version')
    print(xc,'iphoneos',sdk,'macosx',mac)
    require(xc=='Xcode 16.4\nBuild version 16F6' and sdk=='18.5' and mac=='15.5','Review Xcode/SDK drift')
    iosroot = Path(read('xcrun','--sdk','iphoneos','--show-sdk-path'))
    macroot = Path(read('xcrun','--sdk','macosx','--show-sdk-path'))
    require(iosroot.is_dir() and (macroot/'usr/include/xpc/xpc.h').is_file(), 'Missing SDK or XPC headers')
    return dict(host=HOST,target=TARGET,xcode=xc,ios=sdk,mac=mac,iosroot=str(iosroot),macroot=str(macroot),
                sdkBuild=read('xcrun','--sdk','iphoneos','--show-sdk-build-version'),
                hostBuild=read('sw_vers','-buildVersion'))


def fetch(base, name):
    task,size,digest = TOOLS[name]
    archive = base/(name+'.tar.zst')
    tar = base/(name+'.tar')
    url = arm.TC+task+'/artifacts/public/build/'+archive.name
    run('curl','-fsSL','--proto','=https','--proto-redir','=https','--connect-timeout','15',
        '--max-time','240','--max-filesize',size,'-o',archive,url,timeout=250)
    require(archive.stat().st_size==size and sha(archive)==digest, 'Reject mismatched archive: '+name)
    run('zstd','-d',archive,'-o',tar)
    run('tar','-xf',tar,'-C',base)
    tar.unlink()
    archive.unlink()
    return base/name/'bin'/name


def tools(base):
    clang = fetch(base,'clang')
    node = fetch(base,'node')
    for tool in (clang,clang.parent/'clang++',node):
        run('lipo',tool,'-verify_arch','x86_64')
    compiler = read(clang,'--version')
    require(re.search(r'\bclang version 21\.1\.8\b',compiler)
            and read(clang,'-dumpmachine').startswith(HOST), 'Expected native Mozilla Clang 21.1.8')
    require(read(node,'-p','process.platform+"/"+process.arch+"/"+process.version')=='darwin/x64/v22.16.0',
            'Expected macOS x64 Node 22.16.0')
    run('rustup','toolchain','install',RUST,'--profile','minimal','--target',TARGET,
        '--no-self-update',timeout=300)
    rustc = ['rustup','run',RUST,'rustc']
    rust = read(*rustc,'-Vv')
    require('host: '+HOST in rust.splitlines() and 'release: 1.94.1' in rust.splitlines()
            and TARGET in read('rustup','target','list','--installed','--toolchain',RUST).split(),
            'Wrong Rust host or missing iOS stdlib')
    return clang,rustc,dict(clang=compiler,node=read(node,'-v'),rust=rust,
                            cargo=read('rustup','run',RUST,'cargo','-V'))


def macho(data, filetype):
    # Independent of otool output formatting. Thin little-endian 64-bit only.
    require(len(data)>=32,'Truncated Mach-O')
    magic,cpu,sub,kind,ncmd,size,_,_ = struct.unpack_from('<8I',data)
    require((magic,cpu,sub & 0xffffff,kind)==(0xfeedfacf,0x100000c,0,filetype)
            and size<=len(data)-32 and ncmd<=size//8,'Expected plain arm64 object or dylib')
    start = 32
    builds = []
    for _ in range(ncmd):
        require(start+8<=32+size,'Truncated load command')
        cmd,n = struct.unpack_from('<II',data,start)
        require(n>=8 and n%8==0 and start+n<=32+size,'Invalid load command size')
        if cmd==0x32:
            require(n>=24,'Invalid LC_BUILD_VERSION')
            builds.append(struct.unpack_from('<II',data,start+8))
        start += n
    require(start==32+size and builds==[(2,13<<16)],'Expected LC_BUILD_VERSION iOS device min 13.0')


def examine(path, filetype):
    macho(path.read_bytes(),filetype)
    require(read('lipo','-archs',path)=='arm64','Wrong device architecture')
    info = read('xcrun','otool','-l',path)
    builds = [s for s in info.split('Load command ') if 'cmd LC_BUILD_VERSION' in s]
    require(len(builds)==1 and re.search(r'(?im)^\s*platform\s+(IOS|2)\s*$',builds[0])
            and re.search(r'(?m)^\s*minos\s+13\.0(?:\.0)?\s*$',builds[0]),
            'otool failed to confirm iOS 13.0 device platform')
    print(path.name,'arm64',builds[0].strip())


def smoke(base, cfg, clang, rustc):
    flags = ['-target','arm64-apple-ios13.0','-isysroot',cfg['iosroot']]
    cc = base/'check.c'
    cpp = base/'check.cpp'
    rs = base/'check.rs'
    cc.write_text('#include <stdint.h>\nextern uint32_t rust_echo(uint32_t);\n'
                  'uint32_t c_echo(uint32_t x) {return rust_echo(x);}\n')
    cpp.write_text('#include <xpc/xpc.h>\n#include <cstdint>\n')
    rs.write_text('#![no_std]\n#[no_mangle] pub extern "C" fn rust_echo(x:u32)->u32{x}\n')
    cobj,robj,lib = [base/n for n in ('c.o','rust.o','libProbe.dylib')]
    run(clang,*flags,'-c',cc,'-o',cobj)
    examine(cobj,1)
    run(clang.parent/'clang++',*flags,'-fblocks','-std=c++20','-idirafter',
        cfg['macroot']+'/usr/include','-fsyntax-only',cpp)
    env = dict(os.environ,IPHONEOS_DEPLOYMENT_TARGET='13.0',SDKROOT=cfg['iosroot'])
    run(*rustc,'--edition=2021','--crate-type=lib','--emit=obj','--target',TARGET,
        '-C','panic=abort','-C','opt-level=1',rs,'-o',robj,env=env)
    examine(robj,1)
    run('xcrun','--sdk','iphoneos','clang',*flags,'-dynamiclib',cobj,robj,
        '-Wl,-install_name,@rpath/libProbe.dylib','-o',lib)
    examine(lib,6)


def main():
    request()
    cfg = host()
    patches = arm.sources()
    space(40)
    with tempfile.TemporaryDirectory(prefix='.intel-probe-',dir=arm.ROOT) as td:
        base = Path(td)
        arm.prepare_patches(base/'patches')
        refs=read('git','ls-remote','--exit-code',arm.URL,'refs/tags/'+arm.TAG,'refs/tags/'+arm.TAG+'^{}')
        tags={name:rev for rev,name in (line.split() for line in refs.splitlines())}
        ref='refs/tags/'+arm.TAG
        require(tags.get(ref+'^{}',tags.get(ref))==arm.REV,'Firefox tag mismatch')
        clang,rustc,versions = tools(base)
        space(34)
        smoke(base,cfg,clang,rustc)
        manifest=dict(cfg=cfg,versions=versions,archives=TOOLS,source=arm.REV,patches=fingerprint(patches),
                      mozconfig=arm.MOZ,probe=sha(Path(__file__)),driver=sha(Path(arm.__file__)),
                      workflow=sha(Path(WORKFLOW)))
        print(json.dumps(manifest,sort_keys=True))
        print('Diagnostic namespace only:', 'gpt13-intel-smoke-v1-'+fingerprint(manifest))
        print('No cache read/write, Firefox checkout, configure or app build.')


if __name__=='__main__':
    main()
