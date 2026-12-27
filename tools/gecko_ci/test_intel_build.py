"""Offline first-slice tests. Synthetic object fixtures are not Gecko compilation evidence."""
import copy
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess as sp
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import yaml
import driver as d
import intel_build as b
import intel_checkpoint as cp
import intel_configure as cfg


def workflow_steps():
    return yaml.safe_load(Path(b.WORKFLOW).read_text())['jobs']['build']['steps']


class TestWorkflow(unittest.TestCase):
    def test_workflow(self):
        doc = yaml.safe_load(Path(b.WORKFLOW).read_text())
        self.assertEqual(doc['on'], {'push': {'branches': ['validation/ios15'], 'paths': [b.REQUEST]}})
        self.assertEqual(doc['permissions'], {'contents': 'read', 'actions': 'read'})
        self.assertEqual(list(doc['jobs']), ['build'])
        job = doc['jobs']['build']
        self.assertEqual(job['runs-on'], 'macos-15-intel')
        self.assertEqual(job['timeout-minutes'], 125)
        for required in ("github.repository == 'Aecce/GPT-13'", 'github.event.repository.private == false',
                         "github.ref == '"+d.REF+"'", 'github.run_attempt == 1'):
            self.assertIn(required, job['if'])
        steps = job['steps']
        self.assertEqual(len(steps), 7)
        self.assertEqual(steps[0]['with'], {'fetch-depth': 2, 'persist-credentials': False,
                                            'submodules': False})
        self.assertEqual(steps[1]['timeout-minutes'], 100)
        self.assertIn('intel_build.py build', steps[1]['run'])
        self.assertEqual([i for i, s in enumerate(steps) if 'GH_TOKEN' in s.get('env', {})], [2])
        self.assertEqual(steps[3]['uses'], 'actions/cache/save@caa296126883cff596d87d8935842f9db880ef25')
        self.assertEqual(steps[5]['uses'], steps[3]['uses'].replace('/save@', '/restore@'))
        self.assertEqual(steps[5]['with'], {**steps[3]['with'], 'fail-on-cache-miss': True})
        self.assertNotIn('restore-keys', steps[5]['with'])
        self.assertIn('cache-matched-key', steps[6]['env']['CHECKPOINT_KEY'])
        self.assertIn('cmp .intel-checkpoint/local.zip .intel-checkpoint/cp1.zip', steps[6]['run'])
        for step in steps:
            if 'run' in step:
                sp.run(['bash', '-n'], input=step['run'], text=True, check=True)

    def test_logged_reference(self):
        report = b.reference()
        self.assertEqual(report['host']['hostBuild'], '24H241')
        self.assertEqual(report['host']['sdkBuild'], '22F76')
        self.assertEqual(report['host']['macBuild'], '24F74')
        self.assertEqual(report['validated']['RUST_TARGET'], 'aarch64-apple-ios')
        self.assertEqual(report['validated']['MOZ_WIDGET_TOOLKIT'], 'uikit')
        self.assertIn('-mios-version-min=13.0', report['validated']['CXX'])
        self.assertEqual(d.fingerprint(report), b.CONFIG)
        altered = copy.deepcopy(report)
        altered['validated']['CC_VERSION'] = '22'
        with self.assertRaisesRegex(SystemExit, 'CC_VERSION'):
            b.same('targets', altered['validated'], report['validated'])
        with patch.object(b, 'CONFIG', '0'*64), self.assertRaisesRegex(SystemExit, 'original reviewed'):
            b.reference()

    def test_quota_and_readback_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'.intel-checkpoint'
            path.mkdir()
            candidate = path/'cp1.zip'
            candidate.write_bytes(b'object')
            steps = workflow_steps()
            quota = 'gh() { echo "$FAKE_USED"; }\n'+steps[2]['run']
            for value, ok in [('0', True), ('4000000000', True), ('7900000000', False),
                              ('-1', False), ('null', False), ('', False), ('999999999999999999', False)]:
                r = sp.run(['bash', '-c', quota], cwd=tmp, capture_output=True,
                           env={**os.environ, 'FAKE_USED': value})
                self.assertEqual(r.returncode == 0, ok, value)
            sp.run(['bash', '-c', steps[4]['run']], cwd=tmp, check=True)
            self.assertFalse(candidate.exists())
            candidate.write_bytes(b'changed')
            # A failed cmp must prevent the verifier from executing.
            proc = sp.run(['bash', '-c', steps[6]['run']], cwd=tmp, capture_output=True,
                          env={**os.environ, 'BUILD_PYTHON': '/usr/bin/true'})
            self.assertNotEqual(proc.returncode, 0)

    def test_cache_key_and_verify(self):
        digest = '1'*64
        key = b.key(digest)
        self.assertEqual(key, 'gpt13-intel-build-v1-'+b.CONFIG+'-'+b.recipe()+'-cp1-'+digest)
        with patch.object(sys, 'argv', ['intel_build.py', 'verify']), patch.object(b, 'request'), \
                patch.dict(os.environ, CACHE_HIT='true', CHECKPOINT_KEY=key, CHECKPOINT_SHA=digest), \
                patch.object(cp, 'verify') as verify:
            b.main()
            verify.assert_called_once_with(digest, b.CONFIG, b.recipe(), b.BUILD_DATE)
            for mismatch in (dict(CACHE_HIT='false'), dict(CHECKPOINT_KEY='gpt13-v1-'+digest),
                             dict(CHECKPOINT_SHA='9'*64), dict(CHECKPOINT_SHA='invalid')):
                with patch.dict(os.environ, mismatch), self.assertRaises(SystemExit):
                    b.main()
            self.assertEqual(verify.call_count, 1)

    def test_fail_before_download(self):
        bad = dict(b.reference()['host'], sdkBuild='changed')
        with patch.object(cfg, 'host', return_value=bad), patch.object(b.intel, 'tools') as tools:
            with self.assertRaisesRegex(SystemExit, 'sdkBuild'):
                b.preflight()
            tools.assert_not_called()


class TestPush(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.repo = root/'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        for name in (*b.PREREQS, b.WORKFLOW, b.REFERENCE,
                     'tools/gecko_ci/intel_build.py', 'tools/gecko_ci/intel_checkpoint.py'):
            dest = self.repo/name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(name, dest)
        self.git('add', '.')
        self.git('commit', '-qm', 'reviewed gate')
        self.request = self.repo/b.REQUEST
        self.request.write_bytes(b.body())
        self.git('add', b.REQUEST)
        self.git('commit', '-qm', 'separate build request')
        self.event = dict(repository=dict(full_name=cfg.REPO, private=False, visibility='public'),
                          ref=d.REF, created=False, forced=False, deleted=False,
                          before=self.git('rev-parse', 'HEAD^'), after=self.git('rev-parse', 'HEAD'))
        self.event_path = root/'push.json'
        self.env = dict(os.environ, GITHUB_ACTIONS='true', RUNNER_ENVIRONMENT='github-hosted',
                        GITHUB_REF=d.REF, GITHUB_RUN_ATTEMPT='1', GITHUB_EVENT_NAME='push',
                        GITHUB_REPOSITORY=cfg.REPO, GITHUB_WORKSPACE=str(self.repo),
                        GITHUB_EVENT_PATH=str(self.event_path), GITHUB_SHA=self.event['after'],
                        RUNNER_ARCH='ARM64', RUNNER_TOOL_CACHE=str(root/'tools'),
                        GITHUB_ENV=str(root/'job-env'))
        python = root/'tools/Python/3.12.10/x64/bin/python3'
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)

    def git(self, *args):
        return sp.check_output(['git', '-c', 'user.name=Fixture', '-c', 'user.email=ci@example.invalid',
                                *args], cwd=self.repo, text=True).strip()

    def reject(self, error, **changes):
        self.event_path.write_text(json.dumps(self.event))
        proc = sp.run(['bash', '-c', workflow_steps()[1]['run']], cwd=self.repo,
                      env={**self.env, **changes}, timeout=15, text=True, capture_output=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(error, proc.stderr)
        self.assertNotIn('curl', proc.stdout)
        self.assertNotIn('ls-remote', proc.stdout)
        self.assertFalse((self.repo/cfg.WORK.name).exists())
        self.assertFalse(Path(self.env['GITHUB_ENV']).exists())

    def test_real_shell_only_initial_push(self):
        self.reject('Require native Intel Mac')
        for changed in [dict(GITHUB_RUN_ATTEMPT='2'), dict(GITHUB_EVENT_NAME='workflow_dispatch'),
                        dict(GITHUB_REF='refs/heads/main'), dict(RUNNER_ENVIRONMENT='self-hosted')]:
            self.reject('Only first-attempt', **changed)
        for k in ('created', 'forced', 'deleted'):
            self.event[k] = True
            self.reject('Invalid public push')
            self.event[k] = False
        self.event['repository']['private'] = True
        self.reject('Invalid public push')

    def test_exact_bytes_recipe_and_single_file(self):
        for bad in (b.body().rstrip(), b.body().replace(b':1}', b':2}'),
                    b.body().replace(b':1}', b':1,"extra":1}'),
                    b.body().replace(b.CONFIG.encode(), b'1'*64)):
            self.request.write_bytes(bad)
            self.reject('Invalid request')
        self.request.write_bytes(b.body())
        (self.repo/b.WORKFLOW).write_text('changed recipe')
        self.reject('Invalid request')
        self.git('commit', '--amend', '-qam', 'mixed commit')
        self.event['after'] = self.git('rev-parse', 'HEAD')
        self.reject('Only add the initial', GITHUB_SHA=self.event['after'])
        self.event['before'] = '0'*40
        self.reject('Only add the initial', GITHUB_SHA=self.event['after'])


def tiny_macho(seed, platform=2, minimum=13, zero_code=False):
    # Synthetic LC_BUILD_VERSION and LC_SEGMENT_64 fixture, not executable Gecko.
    version = struct.pack('<6I', 0x32, 24, platform, minimum << 16, 0, 0)
    segment = struct.pack('<II16sQQQQIIII', 0x19, 152, b'', 0, 4, 208, 4, 7, 7, 1, 0)
    section = struct.pack('<16s16sQQIIIIIIII', b'__text', b'__TEXT', 0,
                          0 if zero_code else 4, 208, 2, 0, 0, 0, 0, 0, 0)
    header = struct.pack('<8I', 0xfeedfacf, 0x100000c, 0, 1, 2, 176, 0, 0)
    return header + version + segment + section + struct.pack('<I', seed)


class TestObjectSlice(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.ff = self.root/'engine/firefox'
        self.obj = self.ff/'obj-aarch64-apple-ios'
        for mock in (patch.object(cfg, 'WORK', self.root), patch.object(cfg, 'FF', self.ff),
                     patch.object(cfg, 'OBJ', self.obj), patch.dict(os.environ, DEVELOPER_DIR=str(self.root/'sdk')),
                     patch.object(cp, 'PATH', self.root/'out/cp1.zip')):
            mock.start()
            self.addCleanup(mock.stop)
        self.params = (b.CONFIG, b.recipe(), b.BUILD_DATE)
        self.env = dict(CARGO_BUILD_JOBS='1', CARGO_NET_OFFLINE='true', RUSTUP_TOOLCHAIN=b.intel.RUST,
                        REYNARD_DISABLE_RUST_LTO='1', MOZ_BUILD_DATE=b.BUILD_DATE)
        for group in cp.GROUPS:
            (self.obj/group/'.deps').mkdir(parents=True)
            (self.ff/group).mkdir(parents=True)
            for makefile in ('Makefile', 'backend.mk'):
                (self.obj/group/makefile).write_text(group)
        (self.obj/'root.mk').write_text('compile_targets := mozglue/misc/target-objects '
                                        'widget/uikit/target-objects\n')
        self.obj1 = self.obj/next(iter(cp.PROOF))

    def export(self):
        (self.obj/'buildid.h').write_text('#define MOZ_BUILDID '+b.BUILD_DATE+'\n')
        dest = self.obj/'dist/include/GeckoView'
        dest.mkdir(parents=True)
        for name in ('GeckoViewRuntimeSupport.h', 'GeckoViewSwiftSupport.h'):
            path = self.ff/'widget/uikit'/name
            path.write_text(name)
            (dest/name).symlink_to(path)

    def objects(self):
        for n, (key, source) in enumerate(cp.PROOF.items()):
            obj = self.obj/key
            obj.write_bytes(tiny_macho(n))
            src = self.ff/Path(key).parent/source
            src.write_text('fixture '+source)
            (obj.parent/'.deps'/(obj.name+'.pp')).write_text(
                f'{obj.name}: {src} \\\n  {obj.parent}/Makefile\n{src}:\n')

    def pack(self):
        with patch.object(cp.intel, 'examine') as examine, \
                patch.object(d, 'read', return_value='\n'.join(cp.SYMBOLS.values())):
            digest = cp.pack(*self.params)
            self.assertEqual(examine.call_count, len(cp.PROOF))
        return digest

    def test_mach_arguments_and_no_full_build(self):
        calls = []

        def fake_guard(cmd, cwd, seconds, env):
            self.assertEqual(cwd, self.ff)
            self.assertIs(env, self.env)
            calls.append((cmd, seconds))
            if len(calls) == 1:
                self.export()
            else:
                self.objects()

        with patch.object(b, 'space'), patch.object(cfg, 'guarded', side_effect=fake_guard), \
                patch.object(b, 'check_configuration') as checked, patch.object(cp, 'pack') as packed:
            b.compile_slice(self.env, {}, time.monotonic()+4000)
            checked.assert_called_once()
            packed.assert_called_once_with(*self.params)
        common = [sys.executable, '-B', 'mach', '--no-interactive', 'build', '--jobs', '2']
        self.assertEqual(calls, [(common+['pre-export', 'export'], 35*60),
                                 (common+['-C', '.', 'mozglue/misc/target-objects',
                                          'widget/uikit/target-objects'], 22*60)])

    def test_all_configured_outputs_required(self):
        for group, count in zip(cp.GROUPS, (18, 25), strict=True):
            root = self.obj/group
            (root/'backend.mk').write_text(''.join(
                f'CMMSRCS += $(srcdir)/nested/p{i}.mm\n' for i in range(count)))
            for i in range(count):
                (root/f'p{i}.o').write_bytes(tiny_macho(i))
        b.check_outputs()
        (root/'p0.o').rename(root/'wrong.o')
        with self.assertRaisesRegex(SystemExit, 'object list differs'):
            b.check_outputs()

    def test_object_failure_never_packs_export_result(self):
        def run(cmd, cwd, seconds, env):
            if cmd[-1] == 'export':
                self.export()
            else:
                raise sp.CalledProcessError(17, cmd)

        with patch.object(b, 'space'), patch.object(cp, 'pack') as pack, \
                patch.object(cfg, 'guarded', side_effect=run):
            with self.assertRaises(sp.CalledProcessError):
                b.compile_slice(self.env, {}, time.monotonic()+5000)
            pack.assert_not_called()

    def test_failures_never_pack(self):
        with patch.object(b, 'space'), patch.object(cp, 'pack') as pack, \
                patch.object(cfg, 'guarded', side_effect=sp.CalledProcessError(42, 'mach')) as command:
            with self.assertRaises(sp.CalledProcessError):
                b.compile_slice(self.env, {}, time.monotonic()+5000)
            with self.assertRaisesRegex(SystemExit, 'Insufficient remaining'):
                b.compile_slice(self.env, {}, time.monotonic()+1)
            (self.obj/'root.mk').write_text('compile_targets := missing\n')
            with self.assertRaisesRegex(SystemExit, 'Missing Gecko'):
                b.compile_slice(self.env, {}, time.monotonic()+5000)
            self.assertEqual(command.call_count, 1)
            pack.assert_not_called()

    def test_success_and_changed_inputs(self):
        self.objects()
        digest = self.pack()
        cp.verify(digest, *self.params)
        with ZipFile(cp.PATH) as archive:
            self.assertEqual(len(archive.namelist()), 2*len(cp.PROOF)+1)
            self.assertFalse(any(n.endswith(('.h', '.cpp', '.mm', '.dylib')) for n in archive.namelist()))
        (self.ff/'widget/uikit/IOSBridge.mm').write_text('changed')
        with self.assertRaisesRegex(SystemExit, 'metadata'):
            cp.verify(digest, *self.params)

    def test_archive_tamper_wrong_key_and_traversal(self):
        self.objects()
        digest = self.pack()
        with self.assertRaisesRegex(SystemExit, 'SHA256'):
            cp.verify('1'*64, *self.params)
        with self.assertRaisesRegex(SystemExit, 'metadata'):
            cp.verify(digest, b.CONFIG, '2'*64, b.BUILD_DATE)
        with ZipFile(cp.PATH, 'a') as archive:
            archive.writestr('../unsafe', b'x')
        with self.assertRaisesRegex(SystemExit, 'members'):
            cp.verify(d.sha(cp.PATH), *self.params)
        self.assertFalse((self.root/'unsafe').exists())

    def test_reject_platform_code_and_symbol_mismatch(self):
        self.objects()
        for data in (b'not an object', tiny_macho(8, platform=7), tiny_macho(8, minimum=15),
                     tiny_macho(8, zero_code=True), tiny_macho(8)[:-2], tiny_macho(1)):
            self.obj1.write_bytes(data)
            with self.assertRaises(SystemExit):
                cp.inventory(*self.params)
        self.obj1.write_bytes(tiny_macho(8))
        with patch.object(cp.intel, 'examine'), patch.object(d, 'read', return_value='unrelated'), \
                self.assertRaisesRegex(SystemExit, 'defined symbol'):
            cp.pack(*self.params)
        self.assertFalse(cp.PATH.exists())

    def test_reject_unsafe_dependency_and_oversize(self):
        self.objects()
        with patch.object(cp, 'MAX_TOTAL', 10), self.assertRaisesRegex(SystemExit, 'too large'):
            cp.inventory(*self.params)
        outside = self.root/'forbidden'
        outside.write_text('unrelated data')
        dep = self.obj1.parent/'.deps'/(self.obj1.name+'.pp')
        dep.write_text(f'{self.obj1.name}: {outside}\n')
        with self.assertRaisesRegex(SystemExit, 'outside'):
            cp.inventory(*self.params)
        dep.rename(self.root/'original')
        dep.symlink_to(outside)
        with self.assertRaisesRegex(SystemExit, 'Invalid checkpoint input'):
            cp.inventory(*self.params)


if __name__ == '__main__':
    unittest.main(verbosity=2)
