"""First real, bounded Intel Gecko build. The successful configure gate stays immutable."""
import json
import os
from pathlib import Path
import sys
import time

import driver as d
import intel_configure as cfg
import intel_probe as intel
import intel_checkpoint as cp
from driver import fingerprint, read, require, sha, space

REQUEST = '.github/gecko-intel-build-request.json'
WORKFLOW = '.github/workflows/gecko-intel-build.yml'
REFERENCE = 'tools/gecko_ci/intel-config-52055850465.json'
CONFIG = 'db37c14e2b9fa24d244ff81d10a37742d652239bdb059d316fd5c1c38d2e046e'
PREREQS = {
    **cfg.LOCK,
    cfg.REQUEST: '3135f2ca910c3ad60e8c8e2a3f3d2a7b357aef70',
    cfg.WORKFLOW: '110f198e169ff4a0fc1793e15323ade5bd1e5ee8',
    'tools/gecko_ci/intel_configure.py': '63e146bc4f48102ebfedcb15bb2a9c71cc034024',
}
# Use the timestamp of the reviewed configuration for reproducible generated headers.
BUILD_DATE = '20261227042730'
EXPORT = ['pre-export', 'export']
OBJECTS = ['-C', '.', *(group+'/target-objects' for group in cp.GROUPS)]
BUILD = ['mach', '--no-interactive', 'build', '--jobs', '2']


def recipe():
    names = [WORKFLOW, REFERENCE, 'tools/gecko_ci/intel_build.py',
             'tools/gecko_ci/intel_checkpoint.py']
    return fingerprint({name: sha(Path(name)) for name in names})


def body():
    obj = dict(stage='intel-build-1', revision=d.REV, configuration=CONFIG, recipe=recipe(), attempt=1)
    return (json.dumps(obj, separators=(',', ':'))+'\n').encode()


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
            == 'A\t'+REQUEST, 'Only add the initial Intel build request in a separate single commit')
    p = Path(REQUEST)
    expected = body()
    require(p.is_file() and not p.is_symlink() and p.stat().st_size == len(expected)
            and p.read_bytes() == expected and read('git', 'ls-tree', 'HEAD', REQUEST)
            == '100644 blob '+read('git', 'hash-object', '--no-filters', REQUEST)+'\t'+REQUEST,
            'Invalid request bytes or unreviewed recipe')
    for path, oid in PREREQS.items():
        require(read('git', 'rev-parse', 'HEAD:'+path) == oid, 'Prerequisite drift: '+path)


def reference():
    ref = json.loads(Path(REFERENCE).read_text())
    require(fingerprint(ref) == CONFIG and ref['revision'] == d.REV and ref['source'] == cfg.ORIGINAL
            and ref['patched'] == cfg.PATCHED and ref['locks'] == {**d.LOCK, **cfg.LOCK}
            and sha(Path(cfg.__file__)) == ref['gate'] and sha(Path(cfg.WORKFLOW)) == ref['workflow'],
            'Expected the original reviewed configuration from job 160957365536')
    return ref


def same(label, actual, expected):
    if actual != expected:
        changed = sorted(k for k in actual.keys() | expected.keys()
                         if k not in actual or k not in expected or actual[k] != expected[k])
        raise SystemExit(label+' differs from job 160957365536: '+', '.join(changed))


def preflight():
    ref = reference()
    host = cfg.host()
    same('Host/SDK', host, ref['host'])
    require(cfg.mozconfig(host) == ref['mozconfig'], 'Workspace or mozconfig changed')
    cores, memory = (int(read('sysctl', '-n', name)) for name in ('hw.logicalcpu', 'hw.memsize'))
    print('Intel logical CPUs', cores, 'memory bytes', memory, 'make jobs 2, Cargo jobs 1')
    require(cores >= 2 and memory >= 8*d.GIB, 'Need at least two logical CPUs and 8 GiB physical RAM')
    patches = fingerprint(d.sources())
    archives = json.loads(json.dumps(dict(intel.TOOLS, cbindgen=cfg.CBINDGEN)))
    require(patches == ref['patches'] and archives == ref['archives'], 'Patch or tool pins changed')
    space(60)
    require(not cp.PATH.parent.exists() and not cp.PATH.parent.is_symlink(), 'Used checkpoint path')
    cfg.WORK.mkdir()
    paths = d.prepare_patches(cfg.WORK/'normalized')
    cfg.check_release()
    clang, rustc, tools = intel.tools(cfg.WORK)
    tools['cbindgen'] = cfg.extra_tools()
    same('Tool versions', tools, ref['tools'])
    intel.smoke(cfg.WORK, host, clang, rustc)
    env = cfg.build_env(host, clang)
    cfg.checkout(paths)
    verified = cfg.configure(host, env)
    same('Configured target', verified, ref['validated'])
    actual = dict(host=host, tools=tools, archives=archives, python=cfg.PYTHON,
                  revision=d.REV, source=cfg.ORIGINAL, patched=cfg.PATCHED,
                  locks={**d.LOCK, **cfg.LOCK}, patches=patches,
                  mozconfig=cfg.mozconfig(host), validated=verified, gate=sha(Path(cfg.__file__)),
                  workflow=sha(Path(cfg.WORKFLOW)))
    require(fingerprint(actual) == CONFIG, 'Configuration fingerprint mismatch')
    print('Reproduced gpt13-intel-config-v1-'+CONFIG, 'build recipe', recipe())
    env.update(MOZ_BUILD_DATE=BUILD_DATE, RAYON_NUM_THREADS='2')
    return env, ref


def check_outputs():
    # RecursiveMakeBackend writes one source per line. Match Make's suffix/leaf rules.
    for group, minimum in zip(cp.GROUPS, (9, 25), strict=True):
        folder = cfg.OBJ/group
        expected = set()
        for line in (folder/'backend.mk').read_text().splitlines():
            var, sep, names = line.partition(' += ')
            if sep and var in ('CSRCS', 'CPPSRCS', 'CMSRCS', 'CMMSRCS'):
                expected.update(Path(item).stem+'.o' for item in names.split())
        actual = {p.name for p in folder.glob('*.o') if not p.name.startswith('host_')}
        require(len(expected) >= minimum and expected == actual,
                'Configured object list differs for '+group+': '+str(sorted(expected ^ actual)[:10]))
        print(group, len(actual), 'configured device objects present')


def check_configuration(ref, env):
    cfg.check_tree(cfg.FF, cfg.PATCHED)
    require(read('git', 'rev-parse', 'HEAD', cwd=cfg.FF) == d.REV
            and not read('git', 'ls-files', '--others', '--exclude-standard', cwd=cfg.FF)
            and (cfg.FF/'.mozconfig').read_text() == ref['mozconfig'],
            'Unexpected post-build source or mozconfig')
    check_outputs()
    status = json.loads((cfg.OBJ/'config.status.json').read_text())
    same('Post-build configuration', cfg.validate_status(status, ref['host'], env), ref['validated'])


def phase(args, env, deadline, cap):
    space(30)
    remaining = min(cap, int(deadline-time.monotonic()))
    require(remaining > 120, 'Insufficient remaining build time. No checkpoint.')
    start = time.monotonic()
    cfg.guarded([sys.executable, '-B', *BUILD, *args], cfg.FF, remaining, env)
    print('Completed', args, 'seconds', round(time.monotonic()-start, 1))


def compile_slice(env, ref, deadline):
    require(env['CARGO_BUILD_JOBS'] == '1' and env['CARGO_NET_OFFLINE'] == 'true'
            and env['RUSTUP_TOOLCHAIN'] == intel.RUST and env['REYNARD_DISABLE_RUST_LTO'] == '1'
            and env['MOZ_BUILD_DATE'] == BUILD_DATE, 'Unexpected build environment')
    roots = (cfg.OBJ/'root.mk').read_text().splitlines()
    groups = [line.split(':=', 1)[1].split() for line in roots if line.startswith('compile_targets := ')]
    require(len(groups) == 1 and set(OBJECTS[2:]) <= set(groups[0]), 'Missing Gecko make targets')
    for group in cp.GROUPS:
        require((cfg.OBJ/group/'Makefile').is_file() and not list((cfg.OBJ/group).glob('*.o')),
                'Expected a fresh configured object directory for '+group)
    phase(EXPORT, env, deadline, 35*60)
    require((cfg.OBJ/'buildid.h').read_text().split() == ['#define', 'MOZ_BUILDID', BUILD_DATE],
            'Unexpected generated build ID')
    for name in ('GeckoViewRuntimeSupport.h', 'GeckoViewSwiftSupport.h'):
        require(sha(cfg.OBJ/'dist/include/GeckoView'/name) == sha(cfg.FF/'widget/uikit'/name),
                'GeckoView header export failed: '+name)
    phase(OBJECTS, env, deadline, 22*60)
    check_configuration(ref, env)
    space(20)
    require(time.monotonic() < deadline, 'Slice exhausted before object checks. No checkpoint.')
    return cp.pack(CONFIG, recipe(), BUILD_DATE)


def key(digest):
    require(d.validhex(digest), 'Invalid object digest')
    return 'gpt13-intel-build-v1-'+CONFIG+'-'+recipe()+'-cp1-'+digest


def main():
    require(len(sys.argv) == 2 and sys.argv[1] in ('build', 'verify'), 'Expected build or verify')
    request()
    if sys.argv[1] == 'verify':
        require(os.environ.get('CACHE_HIT') == 'true', 'Missing exact cache hit')
        digest = os.environ['CHECKPOINT_SHA']
        require(os.environ['CHECKPOINT_KEY'] == key(digest), 'Unexpected returned cache key')
        cp.verify(digest, CONFIG, recipe(), BUILD_DATE)
        print('Verified exact Intel object checkpoint after cache readback', digest)
        print('No full engine, XUL link, app build, signing, installation or device validation.')
        return
    start = time.monotonic()
    env, ref = preflight()
    digest = compile_slice(env, ref, start+88*60)
    require(Path(REQUEST).read_bytes() == body(), 'Build recipe changed during compilation')
    d.output('sha256', digest)
    d.output('key', key(digest))
    print('Candidate only. Require exact independent cache readback before reuse.')


if __name__ == '__main__':
    main()
