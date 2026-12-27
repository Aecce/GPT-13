"""Offline, same-job unsigned Xcode link diagnostic. Never invokes mach or packages a runtime."""
import argparse
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import driver as d
import intel_configure as cfg
import intel_dist as dist
import intel_full as full
import intel_probe
from driver import read, require, sha, space

LIMIT = 15 * 60
SPEC = 'browser/project-reynardgpt.yml'
TARGETS = {'ReynardGPT': 'ReynardGPT', 'GeckoView': 'Frameworks/GeckoView.framework/GeckoView',
           'Reynard Helper': 'PlugIns/Reynard Helper.appex/Reynard Helper'}
HEADERS = {'GeckoViewRuntimeSupport.h', 'GeckoViewSwiftSupport.h', 'IOSBootstrap.h'}
EXPORTS = dist.EXPORTS | {'_ReportJITStatusForChild'}
IMPORTS = {'ReynardGPT': {'_ReportJITStatusForChild'}, 'Reynard Helper': {'_XPCConnectionFromNSXPC'},
           'GeckoView': {'_MainProcessInit', '_ChildProcessInit', '_GeckoViewOpenWindow'}}
UNSIGNED = ['CODE_SIGNING_ALLOWED=NO', 'CODE_SIGNING_REQUIRED=NO', 'CODE_SIGN_IDENTITY=',
            'AD_HOC_CODE_SIGNING_ALLOWED=NO']
COPY_PHASE = '''    postBuildScripts:
      - name: Copy Gecko Runtime
        script: sh "${SRCROOT}/Scripts/AddGecko.sh"
        basedOnDependencyAnalysis: false
'''


def link_spec():
    for path in (SPEC, 'browser/Configuration/Reynard.xcconfig', 'browser/Scripts/AddGecko.sh'):
        require(read('git', 'hash-object', '--no-filters', path) == d.LOCK[path], 'Project drift: '+path)
    text = Path(SPEC).read_text()
    require(text.count(COPY_PHASE) == 1, 'Review changed runtime/signing phase')
    return text.replace(COPY_PHASE, '')


def engine(digest, head, run):
    # The full manifest binds this job. Re-read its real link inputs, not just the log.
    manifest = cfg.WORK/'full-proof.json'
    require(manifest.is_file() and manifest.resolve() == manifest and manifest.stat().st_size <= 192*1024
            and d.validhex(digest) and sha(manifest) == digest, 'Missing or changed full-proof.json')
    proof = json.loads(manifest.read_bytes())
    require(proof['schema'] == 'gpt13-intel-full-v1' and proof['repository'] == cfg.REPO
            and re.fullmatch('[0-9a-f]{40}', head) and proof['head'] == head
            and re.fullmatch('[1-9][0-9]*', run) and proof['run'] == run
            and proof['applicationValidated'] is False and proof['enginePayloadRetained'] is False,
            'Wrong full-build producer, commit, run or scope')
    full.verify_proof(proof)
    link = proof['link']
    root = cfg.OBJ/'dist'
    for folder in (root/'bin', root/'include', root/'include/GeckoView'):
        require(folder.is_dir() and folder.resolve() == folder, 'Missing original dist: '+str(folder))
    binary = root/'bin'
    require({'XUL', *(p.name for p in binary.glob('*.dylib'))} == set(link['images']),
            'Different library inventory')
    for name, expected in link['images'].items():
        path = dist.owned(binary/name, cfg.OBJ, 4*d.GIB)
        actual = dist.inspect(path, name, proof['configuration']['buildDate'])
        require(d.fingerprint(actual) == d.fingerprint(expected), 'Engine image changed: '+name)
    table = dist.owned(binary/'dependentlibs.list', cfg.OBJ, 65536)
    require(sha(table) == link['dependentlibsSHA256'] and table.read_text().splitlines() == link['dependentlibs'],
            'Changed dependentlibs.list')
    require(set(link['headers']) == HEADERS, 'Missing GeckoView headers')
    for name in HEADERS:
        p = dist.owned(root/'include/GeckoView'/name, cfg.FF, 1 << 20)
        require(sha(p) == link['headers'][name], 'Changed GeckoView header: '+name)
    # GeckoRuntimeBridge.mm imports this generated header. Swift-only checks do not.
    config = dist.owned(root/'include/mozilla-config.h', cfg.OBJ, 1 << 20)
    if (cfg.OBJ/'mozilla-config.h').exists():
        generated = dist.owned(cfg.OBJ/'mozilla-config.h', cfg.OBJ, 1 << 20)
        require(sha(config) == sha(generated), 'dist header differs from the generated mozilla-config.h')
    version = re.search(r'(?m)^#\s*define\s+MOZILLA_VERSION\s+"([^"\n]+)"', config.read_text())
    require(version, 'mozilla-config.h has no string MOZILLA_VERSION')
    return proof, dict(mozillaVersion=version[1], configSHA256=sha(config))


def apple_inputs(host):
    actual = dict(python=platform.python_version(), hostBuild=read('sw_vers', '-buildVersion'),
                  xcode=read('xcodebuild', '-version'),
                  ios=read('xcrun', '--sdk', 'iphoneos', '--show-sdk-version'),
                  sdkBuild=read('xcrun', '--sdk', 'iphoneos', '--show-sdk-build-version'),
                  iosroot=read('xcrun', '--sdk', 'iphoneos', '--show-sdk-path'))
    for key, value in actual.items():
        require(value == host[key], f'{key}: expected {host[key]!r}, found {value!r}')
    print('Verified host and SDK:', json.dumps(actual, sort_keys=True), flush=True)
    exports = set(read('xcrun', 'nm', '-gjU', cfg.OBJ/'dist/bin/XUL').splitlines())
    require(EXPORTS <= exports, 'Missing XUL exports: '+repr(sorted(EXPORTS-exports)))


def sources():
    return {'ReynardGPT': {p.name for p in Path('browser/ReynardGPT').rglob('*.swift')},
            'GeckoView': {p.name for p in Path('browser/GeckoView').rglob('*.swift')} |
                         {'GeckoRuntimeBridge.mm', 'ExtensionBridge.mm', 'Utils.m'},
            'Reynard Helper': {'Helper.swift', 'main.m'}}


def verify_project(objects):
    forbidden = {'PBXShellScriptBuildPhase', 'PBXLegacyTarget', 'PBXBuildRule',
                 'XCRemoteSwiftPackageReference', 'XCLocalSwiftPackageReference'}
    require(not any(obj['isa'] in forbidden for obj in objects.values()),
            'Unexpected script or package dependency in link project')
    targets = {v['name']: v for v in objects.values() if v['isa'] == 'PBXNativeTarget'}
    for name, expected in sources().items():
        phases = [objects[k] for k in targets[name]['buildPhases']]
        files = [Path(objects[objects[k]['fileRef']]['path']).name
                 for phase in phases if phase['isa'] == 'PBXSourcesBuildPhase' for k in phase['files']]
        require(sorted(files) == sorted(expected), name+': missing, duplicate or unexpected source file')
        print('Generated source count:', name, len(files), flush=True)


def project(work, archive, spec):
    require(archive.is_file() and archive.stat().st_size <= 10_000_000
            and sha(archive) == d.TOOLS['xcodegen.zip'][1], 'Provide the pinned XcodeGen 2.49.1 ZIP offline')
    d.run('ditto', '-x', '-k', archive, work/'gen')
    gen = work/'gen/xcodegen/bin/xcodegen'
    require('2.49.1' in read(gen, 'version'), 'XcodeGen version drift')
    for folder in ('browser', 'tests'):
        shutil.copytree(d.ROOT/folder, work/folder, ignore=shutil.ignore_patterns('*.xcodeproj', '*.xcworkspace'))
    (work/SPEC).write_text(spec)
    d.run(gen, 'generate', '--spec', work/SPEC, '--project', work/'browser',
          '--project-root', work/'browser', cwd=work)
    proj = work/'browser/ReynardGPT.xcodeproj'
    objects = json.loads(read('plutil', '-convert', 'json', '-o', '-', proj/'project.pbxproj'))['objects']
    verify_project(objects)
    return proj


def commands(work, proj):
    common = ['xcodebuild', '-project', proj, '-configuration', 'Release', '-sdk', 'iphoneos',
              '-disableAutomaticPackageResolution', '-skipPackageUpdates',
              'GECKO_DIST='+str(cfg.OBJ/'dist'), 'CURRENT_BUILD=1', *UNSIGNED]
    query = [arg for name in TARGETS for arg in ('-target', name)]
    return (common + query + ['-showBuildSettings', '-json'],
            common + ['-scheme', 'ReynardGPT', '-destination', 'generic/platform=iOS',
                      '-derivedDataPath', work/'derived', '-jobs', '2', 'build'])


def settings(rows):
    require(sorted(row['target'] for row in rows) == sorted(TARGETS), 'Unexpected Xcode targets')
    directory = str(cfg.OBJ/'dist')
    result = {}
    for row in rows:
        target, s = row['target'], row['buildSettings']
        for key, value in dict(CONFIGURATION='Release', ARCHS='arm64', PLATFORM_NAME='iphoneos',
                               SDK_NAME='iphoneos18.5', IPHONEOS_DEPLOYMENT_TARGET='13.0',
                               SWIFT_VERSION='5.0', GECKO_DIST=directory,
                               CODE_SIGNING_ALLOWED='NO', CODE_SIGNING_REQUIRED='NO').items():
            require(s.get(key) == value, f'{target}: unexpected {key}={s.get(key)}')
        if target != 'ReynardGPT':
            require(s.get('APPLICATION_EXTENSION_API_ONLY') == 'YES', target+': extension API check disabled')
        flags = shlex.split(s['OTHER_LDFLAGS'])
        needed = {directory+'/bin/XUL', *('-l'+n[3:-6] for n in dist.LIBS)}
        if target == 'Reynard Helper':
            needed.add('-Wl,-u,_NSExtensionMain')
        require(needed <= set(flags) and directory+'/bin' in shlex.split(s['LIBRARY_SEARCH_PATHS'])
                and {directory+'/include', directory+'/include/GeckoView'} <= set(shlex.split(s['HEADER_SEARCH_PATHS'])),
                target+': wrong XUL, library, header or extension flags')
        result[target] = sorted(needed)
    return result


def check_loads(name, raw, libraries, swift):
    # Verify the links actually recorded by ld. Unused -l inputs may be dead-stripped.
    loads, paths, identity = [], [], []
    for block in raw.split('Load command ')[1:]:
        match = re.search(r'(?m)^\s*cmd\s+(LC_\w+)\s*$', block)
        require(match, name+': unreadable load command')
        cmd = match[1]
        require(cmd not in ('LC_CODE_SIGNATURE', 'LC_DYLD_ENVIRONMENT'), name+': forbidden '+cmd)
        if cmd == 'LC_RPATH' or cmd.endswith('_DYLIB'):
            match = re.search(r'(?m)^\s*(?:path|name)\s+(.+) \(offset \d+\)\s*$', block)
            require(match, name+': no path for '+cmd)
            value = match[1]
            if cmd == 'LC_RPATH':
                paths.append(value)
            elif cmd == 'LC_ID_DYLIB':
                identity.append(value)
            else:
                loads.append((cmd, value))
    fw = '@rpath/GeckoView.framework/GeckoView'
    require(identity == ([fw] if name == 'GeckoView' else []), name+': unexpected install ID')
    base = '@executable_path/../../Frameworks' if name == 'Reynard Helper' else '@executable_path/Frameworks'
    allowed = {base, base+'/GeckoView.framework', '@executable_path/Frameworks',
               '@loader_path/Frameworks', '/usr/lib/swift'}
    if name == 'Reynard Helper':
        allowed.add('@loader_path/../../Frameworks/GeckoView.framework')
    require(base in paths and set(paths) <= allowed, name+': unexpected search paths '+repr(paths))
    expected = {'GeckoView': {'@rpath/XUL'}, 'ReynardGPT': {fw, '@rpath/XUL'}, 'Reynard Helper': {fw}}
    strong = {v for kind, v in loads if kind == 'LC_LOAD_DYLIB'}
    require(expected[name] <= strong, name+': missing strong links '+str(expected[name]-strong))
    local = {'@rpath/'+f for f in (*libraries, *swift)}
    for _, dep in loads:
        system = dep.startswith(('/usr/lib/', '/System/Library/')) and not {'.', '..', ''}.intersection(dep[1:].split('/'))
        require(system or dep == fw or dep in local,
                name+': unreviewed dependency '+dep)
    return dict(imports=loads, rpaths=paths, install=identity)


def products(app, libraries):
    evidence = {}
    swift = {p.name for p in (app/'Frameworks').glob('libswift*.dylib')
             if dist.owned(p, app, 256 << 20) == p}
    for name, relative in TARGETS.items():
        path = dist.owned(app/relative, app, 256 << 20)
        require(path == app/relative, 'Unexpected native executable alias')
        intel_probe.macho(path.read_bytes(), 6 if name == 'GeckoView' else 2)
        dist.apple_checks(path, name, None)  # lipo + vtool for the three native targets
        row = check_loads(name, read('xcrun', 'otool', '-l', path), libraries, swift)
        symbols = set(read('xcrun', 'nm', '-uj', path).splitlines())
        require(IMPORTS[name] <= symbols, name+': missing imports '+repr(sorted(IMPORTS[name]-symbols)))
        evidence[name] = dict(row, requiredImports=sorted(IMPORTS[name]), sha256=sha(path), bytes=path.stat().st_size,
                              arch='arm64', platform='IOS', minimum='13.0', sdk='18.5')
    return evidence


def compile_app(argv):
    print('+', shlex.join(map(str, argv)), flush=True)
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        while proc.poll() is None:
            free = shutil.disk_usage(d.ROOT).free / d.GIB
            require(free >= full.RESERVE, f'Below engine disk reserve: {free:.1f} GiB free')
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, argv)
    finally:
        if proc.poll() is None:
            full.stop_group(proc)


def main(args):
    spec = link_spec()
    if args.mode == 'check':
        print('Locked project inputs verified. No Gecko payload or Apple build checked.')
        return
    started = time.time()
    remaining = args.stop_at-started
    require(remaining >= LIMIT+120, f'Need 17 minutes before the caller deadline, {remaining:.1f}s remain')
    print(f'Caller budget {remaining:.1f}s, native diagnostic limit {LIMIT}s', flush=True)
    signal.alarm(LIMIT)
    require(platform.system() == 'Darwin' and platform.machine() == 'x86_64', 'Need the original Intel Mac workspace')
    space(full.RESERVE+6)
    head = read('git', 'rev-parse', 'HEAD')
    require(Path(full.REQUEST).is_file() and Path(full.REQUEST).read_bytes() == full.body(),
            'Missing or changed producer request: '+full.REQUEST)
    require(not read('git', 'status', '--porcelain', '--', 'browser', 'tests', 'tools/gecko_ci', full.REQUEST),
            'Dirty application or verification sources')
    if os.getenv('GITHUB_ACTIONS'):
        require(os.getenv('GITHUB_SHA') == head and os.getenv('GITHUB_RUN_ID') == args.run
                and os.getenv('GITHUB_REPOSITORY') == cfg.REPO and os.getenv('GITHUB_JOB') == 'engine'
                and os.getenv('GITHUB_RUN_ATTEMPT') == '1' and os.getenv('RUNNER_ENVIRONMENT') == 'github-hosted',
                'Not the original hosted engine job')
    proof, config = engine(args.proof_sha256, head, args.run)
    host = proof['configuration']['platform']['host']
    apple_inputs(host)
    link = proof['link']
    for warning in link['appReleaseBlockers']:
        print('Release remains blocked:', warning, flush=True)
    with tempfile.TemporaryDirectory(prefix='native-link-', dir=cfg.WORK) as temp:
        work = Path(temp)
        query, build = commands(work, project(work, args.xcodegen_zip, spec))
        flags = settings(json.loads(read(*query)))
        print("Verified effective settings for", sorted(flags), flush=True)
        space(full.RESERVE+5)
        compile_app(build)
        output = products(work/'derived/Build/Products/Release-iphoneos/ReynardGPT.app', link['images'])
        space(full.RESERVE)
    report = dict(schema='gpt13-offline-native-link-v1', head=head, run=args.run, inputSHA256=args.proof_sha256,
                  producerHost=host, generated=config, generator=d.TOOLS['xcodegen.zip'][1],
                  exports=sorted(EXPORTS), inputs=flags, outputs=output,
                  engineWarnings=link['appReleaseBlockers'], seconds=round(time.time()-started, 1),
                  runtimeValidated=False, releaseEligible=False)
    print('GPT13_NATIVE_LINK_ONLY', json.dumps(report, sort_keys=True), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    modes.add_parser('check')
    link = modes.add_parser('link')
    link.add_argument('--run', required=True)
    link.add_argument('--proof-sha256', required=True)
    link.add_argument('--xcodegen-zip', type=Path, required=True)
    link.add_argument('--stop-at', type=int, required=True, help='Caller stop time in Unix seconds')
    def stop(signum, frame):
        raise SystemExit('Native diagnostic interrupted (signal '+str(signum)+')')
    for sig in (signal.SIGALRM, signal.SIGTERM):
        signal.signal(sig, stop)
    try:
        main(parser.parse_args())
    except (OSError, KeyError, TypeError, ValueError, subprocess.TimeoutExpired) as exc:
        raise SystemExit('Native link precondition or tool failure: '+str(exc)) from None
    except subprocess.CalledProcessError as exc:
        print('Failed command:', shlex.join(map(str, exc.cmd)), 'exit', exc.returncode, file=sys.stderr)
        raise SystemExit(exc.returncode if exc.returncode > 0 else 1) from None
