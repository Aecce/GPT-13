"""One public Intel request. Clean configuration + guarded ObjC++ device objects only."""
import json
import os
from pathlib import Path
import sys
import time

import download_source as guard
import driver as d
import intel_checkpoint as objects
import intel_configure as cfg
import intel_probe as intel
from driver import fingerprint, read, require, sha, space

REQUEST = '.github/gecko-intel-download-guard-request.json'
WORKFLOW = '.github/workflows/gecko-intel-download-guard.yml'
PLATFORM = 'tools/gecko_ci/intel-config-52055850465.json'
PLATFORM_FIELDS = ('host', 'tools', 'archives', 'python', 'validated', 'mozconfig')
PLATFORM_SHA = 'f9732926e7ff64bf86d6707119c69dd04268c6b1d0c2958a9f3e30617ea6f6c8'
PREREQS = {
    **cfg.LOCK,
    'tools/gecko_ci/intel_configure.py': '63e146bc4f48102ebfedcb15bb2a9c71cc034024',
    'tools/gecko_ci/intel_checkpoint.py': 'f4d37545f637e6c69dc2c3d0f180506c3bf2877d',
    PLATFORM: '42107e34ebfa2a798d1b94c03f559a8d1170fc25',
}
TEST = 'tools/gecko_ci/test_download_listener.py'
RECIPE_FILES = (WORKFLOW, guard.OVERLAY, 'tools/gecko_ci/download_source.py',
                'tools/gecko_ci/intel_download_guard.py', 'tools/development/apply-patches.sh',
                TEST, 'tools/gecko_ci/guard/listener.cpp', 'tools/gecko_ci/guard/callbacks.inc')
BUILD_DATE = '20261227052404'
GROUP = 'widget/uikit'
TARGET = GROUP+'/target-objects'
BUILD = ['mach', '--no-interactive', 'build', '--jobs', '2']


def expected_platform():
    # The historical log supplies only expected compiler, SDK and target fields.
    # Neither its old patch tree, its configuration hash nor old objects are inputs.
    report = json.loads(Path(PLATFORM).read_text())
    selected = {k: report[k] for k in PLATFORM_FIELDS}
    require(fingerprint(selected) == PLATFORM_SHA, 'Review Intel toolchain profile drift')
    return selected


def configuration(platform):
    return dict(schema='intel-guard-config-v1', platform=platform,
                revision=d.REV, original=cfg.ORIGINAL, patched=guard.TREE,
                patchManifest=guard.PATCHSET, guardSource=guard.SOURCE_SHA,
                overlay=guard.OVERLAY_SHA, buildDate=BUILD_DATE,
                locks={**d.LOCK, **PREREQS}, sourceDriver=sha(Path(guard.__file__)))


def recipe():
    return fingerprint({name: sha(Path(name)) for name in RECIPE_FILES})


def body():
    approved = dict(stage='intel-download-guard', revision=d.REV, patchedTree=guard.TREE,
                    patchManifest=guard.PATCHSET, configuration=fingerprint(configuration(expected_platform())),
                    recipe=recipe(), attempt=1)
    return (json.dumps(approved, separators=(',', ':'))+'\n').encode()


def request():
    e = os.environ
    require(e.get('GITHUB_ACTIONS') == 'true' and e.get('RUNNER_ENVIRONMENT') == 'github-hosted'
            and e.get('GITHUB_EVENT_NAME') == 'push' and e.get('GITHUB_REF') == d.REF
            and e.get('GITHUB_REPOSITORY') == cfg.REPO and e.get('GITHUB_RUN_ATTEMPT') == '1'
            and Path(e['GITHUB_WORKSPACE']).resolve() == d.ROOT,
            'Only first-attempt hosted validation/ios15 pushes are allowed')
    event = json.loads(Path(e['GITHUB_EVENT_PATH']).read_text())
    repo = event['repository']
    require(repo['full_name'] == cfg.REPO and repo['private'] is False and repo['visibility'] == 'public'
            and all(event[k] is False for k in ('created', 'forced', 'deleted'))
            and event['ref'] == d.REF and event['after'] == e['GITHUB_SHA'], 'Invalid public push')
    require(read('git', 'rev-list', '--parents', '-n', '1', 'HEAD').split()
            == [event['after'], event['before']]
            and read('git', 'diff', '--no-renames', '--name-status', 'HEAD^1', 'HEAD', '--')
            == 'A\t'+REQUEST, 'Only add the guard request in a separate single commit')
    for path, oid in PREREQS.items():
        require(read('git', 'rev-parse', 'HEAD:'+path) == oid, 'Intel prerequisite drift: '+path)
    p = Path(REQUEST)
    expected = body()
    require(p.is_file() and not p.is_symlink() and p.stat().st_size == len(expected)
            and p.read_bytes() == expected and read('git', 'ls-tree', 'HEAD', REQUEST)
            == '100644 blob '+read('git', 'hash-object', '--no-filters', REQUEST)+'\t'+REQUEST,
            'Invalid request, configuration or recipe')
    return expected


def verify_status(host, env):
    guard.verify(cfg.FF)
    require((cfg.FF/'.mozconfig').read_text() == cfg.mozconfig(host), 'Changed mozconfig')
    for name in ('config.status.json', 'config.status', 'Makefile', 'root.mk'):
        path = cfg.OBJ/name
        require(path.is_file() and path.resolve() == path, 'Missing or substituted '+name)
    status = json.loads((cfg.OBJ/'config.status.json').read_text())
    return cfg.validate_status(status, host, env)


def configure(host, env):
    space(30)
    require(not cfg.OBJ.exists() and not cfg.OBJ.is_symlink(), 'Need an empty object directory')
    text = cfg.mozconfig(host)
    with (cfg.FF/'.mozconfig').open('x') as stream:
        stream.write(text)
    (cfg.WORK/'mozbuild').mkdir()
    print(text, flush=True)
    cfg.guarded([sys.executable, '-B', 'mach', '--no-interactive', 'configure'], cfg.FF, 13*60, env)
    return verify_status(host, env)


def preflight():
    expected = expected_platform()
    host = cfg.host()
    require(host == expected['host'] and cfg.mozconfig(host) == expected['mozconfig'],
            'Host build, SDKs or workspace differ from the approved Intel profile')
    cores, memory = (int(read('sysctl', '-n', k)) for k in ('hw.logicalcpu', 'hw.memsize'))
    require(cores >= 2 and memory >= 8*d.GIB, 'Need 2 Intel threads and 8 GiB RAM')
    print('Intel threads', cores, 'memory bytes', memory, 'make jobs 2, Cargo jobs 1')
    archives = json.loads(json.dumps(dict(intel.TOOLS, cbindgen=cfg.CBINDGEN)))
    require(archives == expected['archives'], 'Tool archive drift')
    guard.manifest(d.sources())
    space(48)
    d.run(sys.executable, '-B', TEST, timeout=120)
    cfg.WORK.mkdir()
    patches = d.prepare_patches(cfg.WORK/'normalized')
    cfg.check_release()
    clang, rustc, versions = intel.tools(cfg.WORK)
    versions['cbindgen'] = cfg.extra_tools()
    require(versions == expected['tools'], 'Tool version drift')
    intel.smoke(cfg.WORK, host, clang, rustc)
    env = cfg.build_env(host, clang)
    cfg.checkout(patches)  # pristine release + original 314 patches, still no configure
    guard.apply_overlay(cfg.FF)
    verified = configure(host, env)
    platform = dict(host=host, tools=versions, archives=archives, python=cfg.PYTHON,
                    mozconfig=cfg.mozconfig(host), validated=verified)
    require(platform == expected, 'Fresh configure differs from the reviewed target')
    fresh = configuration(platform)
    require(fingerprint(fresh) == fingerprint(configuration(expected)), 'Configuration drift')
    print(json.dumps(fresh, sort_keys=True))
    print('Verified fresh configuration gpt13-intel-guard-v1-'+fingerprint(fresh))
    env.update(MOZ_BUILD_DATE=BUILD_DATE, RAYON_NUM_THREADS='2')
    return env, fresh


def verify_symbols(defined, undefined):
    require(any('ExternalResponseService' in line and 'GetSingleton' in line
                for line in defined.splitlines()), 'Missing Gecko service symbol')
    names = {line.split()[-1].lstrip('_').partition('$')[0]
             for line in undefined.splitlines() if line.split()}
    require({'mkstemp', 'lstat', 'fstat'} <= names,
            'Missing private creation or descriptor/path identity checks in object')
    require(not names.intersection({'unlink', 'unlinkat', 'remove', 'rename', 'renameat',
                                    'truncate', 'ftruncate'}),
            'Destructive filesystem symbol in guarded translation unit')


def verify_objects():
    folder = cfg.OBJ/GROUP
    sources = {}
    for line in (folder/'backend.mk').read_text().splitlines():
        var, sep, words = line.partition(' += ')
        if sep and var in ('CSRCS', 'CPPSRCS', 'CMSRCS', 'CMMSRCS'):
            for word in words.split():
                name = Path(word).stem+'.o'
                require(name not in sources, 'Duplicate configured source: '+name)
                sources[name] = (var, Path(word).name)
    target = 'ExternalResponseService.o'
    actual = {p.name for p in folder.glob('*.o') if not p.name.startswith('host_')}
    require(len(sources) == 25 and set(sources) == actual and
            sources.get(target) == ('CMMSRCS', Path(guard.SOURCE).name),
            'Require all 25 configured UIKit objects including the guarded ObjC++ source')
    hashes, deps = {}, {}
    for name in sorted(actual):
        obj = folder/name
        dep = folder/'.deps'/(name+'.pp')
        for path, limit in ((obj, objects.MAX_OBJECT), (dep, objects.MAX_DEPS)):
            require(path.is_file() and path.resolve() == path and 0 < path.stat().st_size <= limit,
                    'Missing, linked or oversized compiler output: '+name)
        data = obj.read_bytes()
        intel.macho(data, 1)
        hashes[name] = sha(obj)
        objects.dependency_inputs(obj, dep, sources[name][1], deps)
        if name == target:
            code = objects.code_size(data)
            require(code > 0, 'Empty device code in '+name)
            intel.examine(obj, 1)
            nm = cfg.WORK/'clang/bin/llvm-nm'
            verify_symbols(read(nm, '--defined-only', obj), read(nm, '--undefined-only', obj))
            source = cfg.FF/guard.SOURCE
            require((source, guard.SOURCE_SHA) in deps.values(),
                    'Missing reviewed ObjC++ source digest in compiler dependencies')
            print('ObjC++ proof:', name, 'code bytes', code, 'object SHA256', hashes[name],
                  'source SHA256', guard.SOURCE_SHA, 'dependency record SHA256', sha(dep))
    print('Verified', len(hashes), 'arm64 iOS 13.0 device objects. Inventory SHA256', fingerprint(hashes))
    return hashes


def compile_widget(env, fresh, deadline):
    require(env['MOZ_BUILD_DATE'] == BUILD_DATE and env['CARGO_BUILD_JOBS'] == '1'
            and env['CARGO_NET_OFFLINE'] == 'true' and env['RUSTUP_TOOLCHAIN'] == intel.RUST
            and env['REYNARD_DISABLE_RUST_LTO'] == '1' and env['RAYON_NUM_THREADS'] == '2',
            'Wrong release build environment')
    lines = (cfg.OBJ/'root.mk').read_text().splitlines()
    groups = [line.split(':=', 1)[1].split() for line in lines if line.startswith('compile_targets := ')]
    folder = cfg.OBJ/GROUP
    require(len(groups) == 1 and TARGET in groups[0] and (folder/'Makefile').is_file()
            and not list(folder.glob('*.o')), 'Missing or pre-populated UIKit make target')

    def phase(args, cap):
        space(30)
        start = time.monotonic()
        budget = min(cap, int(deadline-start))
        require(budget > 120, 'Insufficient time for '+str(args))
        cfg.guarded([sys.executable, '-B', *BUILD, *args], cfg.FF, budget, env)
        print('Completed', args, 'seconds', round(time.monotonic()-start, 1))

    phase(['pre-export', 'export'], 12*60)
    require((cfg.OBJ/'buildid.h').read_text().split() == ['#define', 'MOZ_BUILDID', BUILD_DATE],
            'Unexpected generated build ID')
    for name in ('GeckoViewRuntimeSupport.h', 'GeckoViewSwiftSupport.h'):
        require(sha(cfg.OBJ/'dist/include/GeckoView'/name) == sha(cfg.FF/GROUP/name),
                'GeckoView header export failed: '+name)
    require(not list(folder.glob('*.o')), 'Unexpected objects before compile')
    phase(['-C', '.', TARGET], 10*60)
    require(verify_status(fresh['platform']['host'], env) == fresh['platform']['validated'],
            'Target or SDK changed during compilation')
    output = verify_objects()
    space(20)
    require(time.monotonic() < deadline, 'Guard verification exhausted its time budget')
    return output


def main():
    require(len(sys.argv) == 1, 'No parameters accepted')
    start = time.monotonic()
    approved = request()
    env, fresh = preflight()
    require(fingerprint(fresh) == json.loads(approved)['configuration'], 'Unapproved configuration')
    inventory = compile_widget(env, fresh, start+56*60)
    require(Path(REQUEST).read_bytes() == approved == body(), 'Request or build inputs changed')
    print('Verified gpt13-intel-guard-v1-'+fingerprint(fresh), 'tree', guard.TREE,
          'recipe', recipe(), 'inventory', fingerprint(inventory))
    print('No checkpoint, full engine, XUL link, app, signing, installation or runtime validation.')


if __name__ == '__main__':
    main()
