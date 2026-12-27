"""Single, bounded, clean Intel build. Never signs, publishes or restores objects."""
import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import driver as d
import download_source as source
import intel_configure as cfg
import intel_download_guard as guard
import intel_dist as dist
from driver import fingerprint, read, require, sha, space

REQUEST = '.github/gecko-intel-native-link-request.json'
ENGINE_REQUEST = '.github/gecko-intel-full-request.json'  # Original engine-only run 52069117530
WORKFLOW = '.github/workflows/gecko-intel-full.yml'
PROFILE = '04d99c9ed00f1b4e5c106b14b34d33c4407cfde7aabb385ee1653348996b0e0e'
GUARD = dict(run=52065465327, job=160987939440,
             commit='371ba9eb28512f0a4969fb8bd17428cb81ca0828',
             recipe='ab2cede9d3b3eb5312519256664b62063250359c5d436c4951f8513f809ac99b')
GUARD_STEP = 'Verify the guarded Firefox tree and compile UIKit for iOS devices'
NATIVE = 'tools/gecko_ci/native_link.py'
PREREQS = {
    **guard.PREREQS,
    ENGINE_REQUEST: '6fa0ac82e00317011da2d7842fc8e7dea5515115',
    NATIVE: '581141aeae9905bef40e9820e8aa8212dc66ec36',
    'tools/gecko_ci/intel_dist.py': '113f195510552234d0a8ad94ae3246896e1636a6',
    guard.REQUEST: '9f21d3cab98ede91b5d5c3c765a3304e5ee5f7ae',
    guard.WORKFLOW: '1b6af9c89c826cd1e44f4a9c8f6e17e551e9ab56',
    'tools/gecko_ci/intel_download_guard.py': 'f4e11827a64b078a8bb10144004ab9e398133017',
    'tools/gecko_ci/download_source.py': 'b11270d70f8646654e7b46d4b9b02ef651b9d9ca',
}
RECIPE = (WORKFLOW, ENGINE_REQUEST, 'tools/gecko_ci/intel_full.py', 'tools/gecko_ci/intel_dist.py', NATIVE,
          'browser/project-reynardgpt.yml', 'browser/Scripts/AddGecko.sh')
COMMAND = ['mach', '--no-interactive', 'build', '--jobs', '2']
# Run 52069117530 took 238m13s from phase 1 to proof, including 13534.3s in mach.
BUDGET = 270*60
PROOF_LIMIT = 280*60
TOTAL_LIMIT = 300*60
RESERVE = 14


def app_inputs():
    # Hash the inputs of the pinned XcodeGen spec, independent of checkout location.
    for root in ('browser/ReynardGPT', 'browser/GeckoView', 'browser/Helper', 'browser/Reynard/Shared',
                 'browser/Compatibility', 'browser/Configuration', 'tests/ReynardGPTUITests'):
        directory = Path(root)
        require(directory.is_dir() and directory.resolve() == d.ROOT/root, 'Missing or linked '+root)
        for item in directory.rglob('*'):
            require(not item.is_symlink(), 'Linked project input: '+str(item))
            if item.is_file():
                yield item.as_posix()


def recipe():
    return fingerprint({name: sha(Path(name)) for name in (*RECIPE, *app_inputs())})


def body():
    expected = json.loads(guard.body())
    require(expected['configuration'] == PROFILE and expected['recipe'] == GUARD['recipe']
            and expected['revision'] == d.REV and expected['patchedTree'] == source.TREE
            and expected['patchManifest'] == source.PATCHSET, 'Guarded recipe or inputs have changed')
    obj = dict(stage='intel-full-unsigned-native', revision=d.REV, patchedTree=source.TREE,
               patchManifest=source.PATCHSET, configuration=PROFILE, guard=GUARD, recipe=recipe(), attempt=1)
    return (json.dumps(obj, separators=(',', ':'))+'\n').encode()


def request():
    e = os.environ
    require(e.get('GITHUB_ACTIONS') == 'true' and e.get('RUNNER_ENVIRONMENT') == 'github-hosted'
            and e.get('GITHUB_EVENT_NAME') == 'push' and e.get('GITHUB_REF') == d.REF
            and e.get('GITHUB_REPOSITORY') == cfg.REPO and e.get('GITHUB_RUN_ATTEMPT') == '1'
            and Path(e['GITHUB_WORKSPACE']).resolve() == d.ROOT,
            'Only a first-attempt hosted validation/ios15 push is authorized')
    event = json.loads(Path(e['GITHUB_EVENT_PATH']).read_text())
    repo = event['repository']
    require(repo['full_name'] == cfg.REPO and repo['private'] is False and repo['visibility'] == 'public'
            and all(event[k] is False for k in ('created', 'forced', 'deleted'))
            and event['ref'] == d.REF and event['after'] == e['GITHUB_SHA'], 'Invalid public push')
    require(read('git', 'rev-list', '--parents', '-n', '1', 'HEAD').split()
            == [event['after'], event['before']]
            and read('git', 'diff', '--no-renames', '--name-status', 'HEAD^1', 'HEAD', '--')
            == 'A\t'+REQUEST, 'Add only the native-link request in its own one-commit push')
    for path, oid in PREREQS.items():
        require(read('git', 'rev-parse', 'HEAD:'+path) == oid, 'Prerequisite drift: '+path)
    history = Path(ENGINE_REQUEST)
    old_blob = PREREQS[ENGINE_REQUEST]
    require(history.is_file() and history.resolve() == d.ROOT/ENGINE_REQUEST
            and read('git', 'ls-tree', 'HEAD', ENGINE_REQUEST) == '100644 blob '+old_blob+'\t'+ENGINE_REQUEST
            and read('git', 'hash-object', '--no-filters', ENGINE_REQUEST) == old_blob,
            'Historical engine request changed')
    require(Path(guard.REQUEST).read_bytes() == guard.body(), 'Guard approval bytes differ')
    p = Path(REQUEST)
    approved = body()
    require(p.is_file() and p.resolve() == d.ROOT/REQUEST and p.stat().st_size == len(approved)
            and p.read_bytes() == approved and read('git', 'ls-tree', 'HEAD', REQUEST)
            == '100644 blob '+read('git', 'hash-object', '--no-filters', REQUEST)+'\t'+REQUEST,
            'Unapproved request or full-link recipe')
    return approved


def check_prior_run(run, job):
    # Verify Actions evidence on an inexpensive Linux runner, before a Mac is allocated.
    require(run['id'] == GUARD['run'] and run['run_attempt'] == 1 and run['event'] == 'push'
            and run['path'] == guard.WORKFLOW and run['head_branch'] == 'validation/ios15'
            and run['repository']['full_name'] == cfg.REPO and run['repository']['private'] is False
            and run['head_repository']['full_name'] == cfg.REPO,
            'Wrong public guard run, workflow, attempt, repository or branch')
    require(job['id'] == GUARD['job'] and job['run_id'] == GUARD['run'] and job['name'] == 'guard'
            and job['run_attempt'] == 1 and job['head_branch'] == 'validation/ios15'
            and job['labels'] == ['macos-15-intel'],
            'Expected the reviewed Intel guard job, not a different run or host')
    for kind, row in (('run', run), ('job', job)):
        require(row['head_sha'] == GUARD['commit'] and row['status'] == 'completed'
                and row['conclusion'] == 'success',
                f"Guard {kind} not verified: {row.get('status')}/{row.get('conclusion')}. Stop.")
    proof = [s for s in job['steps'] if s['name'] == GUARD_STEP]
    require(len(proof) == 1 and proof[0]['status'] == 'completed' and proof[0]['conclusion'] == 'success',
            'Missing or unsuccessful native guard compile step')


def binding(approved):
    return fingerprint(dict(commit=os.environ['GITHUB_SHA'], run=os.environ['GITHUB_RUN_ID'],
                            request=hashlib.sha256(approved).hexdigest(), guard=GUARD))


def authorize(approved):
    require(os.environ.get('RUNNER_OS') == 'Linux', 'Expected hosted Linux prerequisite check')
    source.manifest(d.sources())
    def lookup(endpoint):
        return json.loads(read('gh', 'api', '--hostname', 'github.com', '--method', 'GET',
                               'repos/'+cfg.REPO+'/actions/'+endpoint, timeout=30))
    check_prior_run(lookup('runs/'+str(GUARD['run'])), lookup('jobs/'+str(GUARD['job'])))
    d.output('checked', binding(approved))
    print('Verified prerequisite guard run, job, branch, step and SHA:', GUARD)


def stop_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        os.killpg(proc.pid, 0)
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait(timeout=10)


def run_build(env, started, deadline):
    """Inherit actual compiler diagnostics and keep a five-second hard-stop watchdog."""
    require(env['CARGO_NET_OFFLINE'] == 'true' and env['CARGO_BUILD_JOBS'] == '1'
            and env['RAYON_NUM_THREADS'] == '2' and env['REYNARD_DISABLE_RUST_LTO'] == '1'
            and env['RUSTUP_TOOLCHAIN'] == guard.intel.RUST and env['MOZ_BUILD_DATE'] == guard.BUILD_DATE,
            'Build environment drift')
    space(75)
    now = time.monotonic()
    require(deadline-now >= 60*60, 'Insufficient remaining time to start the full build')
    argv = [sys.executable, '-B', *COMMAND]
    print('+', shlex.join(argv), 'budget(s)', int(deadline-now), flush=True)
    low = initial = shutil.disk_usage(d.ROOT).free
    proc = subprocess.Popen(argv, cwd=cfg.FF, env=env, stdin=subprocess.DEVNULL, start_new_session=True)
    next_report = now
    try:
        while proc.poll() is None:
            free = shutil.disk_usage(d.ROOT).free
            low = min(free, low)
            tick = time.monotonic()
            if tick >= next_report:
                print('Full build elapsed(s)', int(tick-started), 'remaining(s)', int(deadline-tick),
                      'free GiB', round(free/d.GIB, 2), 'lowest GiB', round(low/d.GIB, 2), flush=True)
                next_report = tick+90
            require(free >= RESERVE*d.GIB, 'Below 14 GiB reserve. Stop without saving partial objects.')
            require(tick < deadline, 'Full build time cap reached. No successful link or checkpoint.')
            try:
                proc.wait(timeout=min(5, deadline-tick))
            except subprocess.TimeoutExpired:
                pass
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, argv)
        require(time.monotonic() < deadline, 'Full build finished outside the time budget')
    finally:
        if proc.poll() is None:
            stop_group(proc)
    space(RESERVE)
    return dict(command=COMMAND, elapsedSeconds=round(time.monotonic()-now, 1),
                initialFreeBytes=initial, minimumObservedFreeBytes=low)


def verify_proof(manifest):
    # Recheck scope both before logging and when recovering an archived raw log.
    require(manifest['request'] == json.loads(body())
            and fingerprint(manifest['configuration']) == PROFILE
            and manifest['build']['command'] == COMMAND
            and manifest['build']['minimumObservedFreeBytes'] >= RESERVE*d.GIB,
            'Unexpected request, configuration or build record')
    objects, link = manifest['uikitObjects'], manifest['link']
    require(len(objects) == 25 and 'ExternalResponseService.o' in objects
            and all(d.validhex(value) for value in objects.values()), 'Missing UIKit object evidence')
    require(link['xulExports'] == sorted(dist.EXPORTS) and link['gkrust']['arm64Objects'] > 0
            and d.validhex(link['gkrust']['sha256']) and link['xulLinkList']['count'] >= 100
            and list(link['xulLinkList']['required']) == list(dist.MARKERS)
            and d.validhex(link['xulLinkList']['sha256']) and d.validhex(link['dependentlibsSHA256']),
            'Missing native Rust or linker evidence')
    images = link['images']
    require(dist.dependencies(images, link['dependentlibs']) == link['appReleaseBlockers']
            and images['XUL']['buildID'] == guard.BUILD_DATE, 'Manifest graph or XUL build ID mismatch')
    for name, image in images.items():
        require((image['arch'], image['platform'], image['minOS'], image['sdk'], image['kind'])
                == ('arm64', 'iOS', '13.0', '18.5', 'MH_DYLIB')
                and image['install'] == '@rpath/'+name and 0 < image['textBytes'] < image['bytes']
                and d.validhex(image['sha256']), 'Missing linked device evidence for '+name)


def emit(manifest):
    # Small, recoverable link evidence only. Neither caches nor uploaded binaries.
    data = json.dumps(manifest, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    require(len(data) <= 192*1024, 'Link manifest too large; review the actual inventory')
    verify_proof(manifest)
    digest = hashlib.sha256(data).hexdigest()
    with (cfg.WORK/'full-proof.json').open('xb') as out:
        out.write(data)
    with Path(os.environ['GITHUB_STEP_SUMMARY']).open('a', encoding='utf-8') as out:
        print('## Full Gecko device link evidence\n', file=out)
        print('Engine checkpoint only. See the separate unsigned native link result. No engine payload was uploaded.\n', file=out)
        for warning in manifest['link']['appReleaseBlockers']:
            print('**App release blocked.**', warning, '\n', file=out)
        print('Manifest SHA-256', digest, '\n\n'+'```json\n'+data.decode()+'\n```', file=out)
    encoded = base64.b64encode(data).decode()
    print('GPT13_FULL_PROOF_BEGIN', digest, len(data))
    for n in range(0, len(encoded), 2048):
        print('GPT13_FULL_PROOF_PART', n//2048, encoded[n:n+2048])
    print('GPT13_FULL_PROOF_END', digest, flush=True)
    return digest


def require_mac(approved):
    require(os.environ.get('GUARD_CHECKED') == binding(approved), 'Missing matching guard prerequisite')
    require(os.environ.get('RUNNER_OS') == 'macOS' and platform.system() == 'Darwin'
            and platform.machine() == 'x86_64', 'Need a native Intel GitHub-hosted macOS runner')


def full(approved):
    started = time.monotonic()
    require_mac(approved)
    space(86)
    print('Phase 1: exact toolchain, fresh guarded source and a single mach configure', flush=True)
    env, fresh = guard.preflight()
    require(fingerprint(fresh) == PROFILE, 'Fresh guarded configuration differs from prerequisite')
    before = dist.before_build()
    print('Fresh XUL linker input list:', before, flush=True)
    print('Phase 2: one complete mach build, no partial target or checkpoint', flush=True)
    build = run_build(env, started, started+BUDGET)
    print('Phase 3: recheck source and configuration, UIKit objects, XUL, Rust and dependencies', flush=True)
    require(guard.verify_status(fresh['platform']['host'], env) == fresh['platform']['validated'],
            'Build changed SDK or target')
    inventory = guard.verify_objects()
    link = dist.verify(before, guard.BUILD_DATE)
    require(Path(REQUEST).read_bytes() == approved == body(), 'Request or build recipe changed')
    require(time.monotonic()-started < PROOF_LIMIT, 'Link verification time cap exceeded')
    space(RESERVE)
    report = dict(schema='gpt13-intel-full-v1', repository=cfg.REPO, head=os.environ['GITHUB_SHA'],
                  run=os.environ['GITHUB_RUN_ID'], request=json.loads(approved),
                  configuration=fresh, build=build, uikitObjects=inventory, link=link,
                  applicationValidated=False, enginePayloadRetained=False)
    digest = emit(report)
    print('Full guarded Gecko arm64 iOS link verified. App build, signing and device checks remain.')
    return digest, link['appReleaseBlockers']


def generator(folder):
    # Provision once outside the checkout, before spending hours on Gecko.
    url, digest = d.TOOLS['xcodegen.zip']
    archive = folder/'xcodegen.zip'
    d.run('curl', '-q', '-fsSL', '--proto', '=https', '--proto-redir', '=https',
          '--connect-timeout', '15', '--max-time', '75', '--max-filesize', '10000000',
          '-o', archive, url, timeout=90)
    require(archive.resolve() == archive and 0 < archive.stat().st_size <= 10_000_000
            and sha(archive) == digest, 'XcodeGen archive changed')
    d.run('ditto', '-x', '-k', archive, folder/'check', timeout=30)
    require('2.49.1' in read(folder/'check/xcodegen/bin/xcodegen', 'version', timeout=15),
            'Need the pinned XcodeGen 2.49.1 on Intel')
    return archive


def native_result(record, digest, blockers):
    require(record, 'Missing unsigned native link evidence')
    result = json.loads(record, object_pairs_hook=d.unique_keys)
    require(result['schema'] == 'gpt13-offline-native-link-v1'
            and result['head'] == os.environ['GITHUB_SHA'] and result['run'] == os.environ['GITHUB_RUN_ID']
            and result['inputSHA256'] == digest and result['engineWarnings'] == blockers
            and result['generator'] == d.TOOLS['xcodegen.zip'][1]
            and result['runtimeValidated'] is False and result['releaseEligible'] is False,
            'Wrong native link identity, producer, blockers or scope')
    outputs = result['outputs']
    require(set(outputs) == {'ReynardGPT', 'GeckoView', 'Reynard Helper'}, 'Missing native target')
    for name, output in outputs.items():
        require((output['arch'], output['platform'], output['minimum'], output['sdk'])
                == ('arm64', 'IOS', '13.0', '18.5') and type(output['bytes']) is int
                and 0 < output['bytes'] <= 256 << 20 and d.validhex(output['sha256']),
                'Unexpected native product: '+name)
    return outputs


def link_native(archive, digest, blockers, deadline):
    require(time.time()+17*60 <= deadline, 'Insufficient native budget. Link unverified.')
    argv = [sys.executable, '-B', NATIVE, 'link', '--run', os.environ['GITHUB_RUN_ID'],
            '--proof-sha256', digest, '--xcodegen-zip', str(archive), '--stop-at', str(deadline)]
    print('+', shlex.join(argv), flush=True)
    # Stream the compiler output. Keep only a single bounded result line.
    marker = b'GPT13_NATIVE_LINK_ONLY '
    record = None
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            start_new_session=True)
    try:
        with proc.stdout as out:
            while raw := out.readline(192*1024):
                if raw.startswith(marker):
                    require(record is None and raw.endswith(b'\n'), 'Repeated or oversized native result')
                    record = raw[len(marker):]
                else:
                    print(raw.decode('utf-8', errors='replace'), end='', flush=True)
        if proc.wait():
            raise subprocess.CalledProcessError(proc.returncode, argv)
    finally:
        if proc.poll() is None:
            stop_group(proc)
    try:
        outputs = native_result(record, digest, blockers)
    except (KeyError, ValueError, TypeError, RecursionError) as exc:
        raise SystemExit('Malformed unsigned native link evidence: '+str(exc)) from None
    print((marker+record).decode('utf-8'), end='', flush=True)
    return outputs


def build_and_link(approved):
    require_mac(approved)
    require(os.getenv('GITHUB_JOB') == 'engine' and platform.python_version() == cfg.PYTHON,
            'Need the original engine job and pinned Python')
    temp = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    require(not temp.is_relative_to(d.ROOT), 'Keep tool preparation outside the source tree')
    deadline = int(time.time()) + TOTAL_LIMIT
    stage = 'tool preparation'
    summary = Path(os.environ['GITHUB_STEP_SUMMARY'])
    signal.alarm(TOTAL_LIMIT)
    try:
        with tempfile.TemporaryDirectory(dir=temp, prefix='gpt13-native-') as td:
            space(86)
            d.run(sys.executable, '-B', NATIVE, 'check', timeout=30)
            archive = generator(Path(td))
            stage = 'guarded engine and proof'
            digest, blockers = full(approved)
            stage = 'unsigned native compile and link'
            # The digest comes directly from emit(), not from an old log or a rehash of an unknown file.
            outputs = link_native(archive, digest, blockers, deadline)
        with summary.open('a', encoding='utf-8') as out:
            print('\n## Unsigned native compile and link only\n', file=out)
            print('Engine proof SHA-256', digest, '\n', file=out)
            for name, item in outputs.items():
                print('-', name, 'arm64 iOS 13.0 / SDK 18.5 SHA-256', item['sha256'], file=out)
            for warning in blockers:
                print('\n**Release blocked.**', warning, file=out)
            print('\n**No release.** Runtime resources, signing, installation, device launch, '
                  'login and remote control remain unverified. No payload retained.', file=out)
    except BaseException:
        try:
            with summary.open('a', encoding='utf-8') as out:
                print('\n**Stopped during '+stage+'.** Native link unverified. No release.', file=out)
        except OSError as err:
            print('Unable to append failure summary:', err, file=sys.stderr)
        raise
    finally:
        signal.alarm(0)


def main():
    require(len(sys.argv) == 2 and sys.argv[1] in ('authorize', 'build'), 'Expected authorize or build')
    approved = request()
    if sys.argv[1] == 'authorize':
        authorize(approved)
    else:
        build_and_link(approved)


if __name__ == '__main__':
    def cancelled(signum, frame):
        raise SystemExit('Runner signalled cancellation. No build result.')
    def expired(signum, frame):
        raise SystemExit('Same-runner verification exceeded its 300-minute budget.')
    signal.signal(signal.SIGTERM, cancelled)
    signal.signal(signal.SIGALRM, expired)
    try:
        main()
    except subprocess.CalledProcessError as error:
        print('Command failed', shlex.join(list(map(str, error.cmd))), 'return code', error.returncode,
              'See the originating tool diagnostics above.', file=sys.stderr)
        raise SystemExit(error.returncode if 0 < error.returncode < 256 else 1) from None
