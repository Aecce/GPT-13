"""Offline Intel gate regressions. No remote operations or real SDK required."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import yaml
import intel_configure as g


class TestWorkflow(unittest.TestCase):
    def test_only_configure(self):
        doc = yaml.safe_load(Path(g.WORKFLOW).read_text())
        self.assertEqual(doc['on'], {'push': {'branches': ['validation/ios15'],
                                              'paths': [g.REQUEST]}})
        self.assertEqual(doc['permissions'], {'contents': 'read'})
        self.assertEqual(list(doc['jobs']), ['configure'])
        job = doc['jobs']['configure']
        self.assertEqual(job['runs-on'], 'macos-15-intel')
        self.assertEqual(job['timeout-minutes'], 55)
        self.assertIn('github.event.repository.private == false', job['if'])
        self.assertIn("github.ref == '"+g.common.REF+"'", job['if'])
        self.assertIn('github.run_attempt == 1', job['if'])
        self.assertEqual(len(job['steps']), 2)
        checkout, gate = job['steps']
        self.assertEqual(checkout['uses'], 'actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803')
        self.assertEqual(checkout['with'], {'fetch-depth': 2, 'persist-credentials': False,
                                            'submodules': False})
        self.assertEqual(gate['timeout-minutes'], 50)
        self.assertEqual(gate['run'].splitlines()[-1], 'exec "$python" -B tools/gecko_ci/intel_configure.py')
        sp.run(['bash', '-n'], input=gate['run'], text=True, check=True)

    def test_pins(self):
        self.assertEqual(json.loads(g.BODY), dict(stage='intel-configure', revision=g.common.REV,
                                                  patchedTree=g.PATCHED, attempt=1))
        self.assertEqual(g.common.LOCK['NOTICE.md'], '75150e5f8c177949bd8abd16abce8f15b34a272f')
        self.assertEqual(g.common.LOCK['patches'], '1b7f47f5d31252a31565e5313feb6d46b3251464')
        for path, oid in {**g.common.LOCK, **g.LOCK}.items():
            self.assertEqual(g.read('git', 'rev-parse', 'HEAD:'+path), oid)
        self.assertEqual(g.intel.HOST, 'x86_64-apple-darwin')
        self.assertEqual(g.intel.RUST, '1.94.1-x86_64-apple-darwin')
        self.assertEqual(g.intel.TARGET, 'aarch64-apple-ios')
        self.assertEqual(g.CBINDGEN[0:2], ('WFBMM4wvRGObt-GkDFW84A', 1889859))
        self.assertIn('/Volumes/Outside', Path('tools/development/build-gecko.sh').read_text())


class TestRequest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root/'checkout'
        self.repo.mkdir()
        self.git('init', '-q')
        for name in (*g.LOCK, g.WORKFLOW, 'tools/gecko_ci/intel_configure.py'):
            path = self.repo/name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(name, path)
        self.git('add', '.')
        self.git('commit', '-qm', 'reviewed gate')
        self.request = self.repo/g.REQUEST
        self.request.write_bytes(g.BODY)
        self.git('add', g.REQUEST)
        self.git('commit', '-qm', 'request only')
        self.event = dict(repository=dict(full_name=g.REPO, private=False, visibility='public'),
                          ref=g.common.REF, created=False, forced=False, deleted=False,
                          before=self.git('rev-parse', 'HEAD^'), after=self.git('rev-parse', 'HEAD'))
        self.event_path = self.root/'push.json'
        self.env = dict(os.environ, GITHUB_ACTIONS='true', RUNNER_ENVIRONMENT='github-hosted',
                        GITHUB_REF=g.common.REF, GITHUB_RUN_ATTEMPT='1', GITHUB_EVENT_NAME='push',
                        GITHUB_REPOSITORY=g.REPO, GITHUB_WORKSPACE=str(self.repo),
                        GITHUB_EVENT_PATH=str(self.event_path), GITHUB_SHA=self.event['after'],
                        RUNNER_ARCH='ARM64', RUNNER_TOOL_CACHE=str(self.root/'toolcache'))
        # Run the literal workflow shell on a deliberately ineligible host.
        python = self.root/'toolcache/Python/3.12.10/x64/bin/python3'
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        self.shell = yaml.safe_load(Path(g.WORKFLOW).read_text())['jobs']['configure']['steps'][1]['run']

    def git(self, *args):
        return sp.check_output(['git', '-c', 'user.name=Fixture', '-c', 'user.email=ci@example.invalid',
                                *args], cwd=self.repo, text=True).strip()

    def reject(self, expected, **overrides):
        self.event_path.write_text(json.dumps(self.event))
        proc = sp.run(['bash', '-c', self.shell], cwd=self.repo, env={**self.env, **overrides},
                      capture_output=True, text=True, timeout=15)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(expected, proc.stderr)
        self.assertNotIn('curl', proc.stdout)
        self.assertNotIn('ls-remote', proc.stdout)
        self.assertFalse((self.repo/g.WORK.name).exists())

    def test_shell_entrypoint_and_push_limits(self):
        self.reject('Require native Intel Mac')
        for bad in [dict(GITHUB_RUN_ATTEMPT='2'), dict(GITHUB_REF='refs/heads/main'),
                    dict(GITHUB_EVENT_NAME='workflow_dispatch'), dict(GITHUB_REPOSITORY='fork/GPT-13'),
                    dict(RUNNER_ENVIRONMENT='self-hosted')]:
            self.reject('Only the first hosted', **bad)
        for k in ('created', 'forced', 'deleted'):
            self.event[k] = True
            self.reject('Reject private')
            self.event[k] = False
        self.event['repository']['private'] = True
        self.reject('Reject private')
        self.event['repository']['private'] = False
        self.event['before'] = '0'*40
        self.reject('Add only')

    def test_body_and_single_file(self):
        for bad in (g.BODY.rstrip(), g.BODY.replace(b':1}', b':2}'),
                    g.BODY.replace(b':1}', b':1,"extra":0}'), g.BODY.replace(b':1}', b':1,"attempt":1}'),
                    g.BODY.replace(g.PATCHED.encode(), b'0'*40), g.intel.BODY):
            self.request.write_bytes(bad)
            self.reject('canonical Intel configure request')
        self.request.write_bytes(g.BODY)
        (self.repo/'unexpected').write_text('unrelated')
        self.git('add', 'unexpected')
        self.git('commit', '--amend', '-qm', 'mixed change')
        self.event['after'] = self.git('rev-parse', 'HEAD')
        self.reject('Add only', GITHUB_SHA=self.event['after'])

    def test_old_request_cannot_retrigger(self):
        self.request.write_bytes(g.BODY + b'\n')
        self.git('commit', '-qam', 'not an addition')
        self.event['before'] = self.event['after']
        self.event['after'] = self.git('rev-parse', 'HEAD')
        self.reject('Add only', GITHUB_SHA=self.event['after'])


class TestGate(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(iosroot='/SDK/iPhoneOS18.5.sdk', macroot='/SDK/MacOSX15.5.sdk')
        with patch.object(g, 'read', side_effect=lambda *args: '/rust/bin/'+args[-1]), \
                patch.dict(os.environ, {'GITHUB_TOKEN': 'not-a-credential', 'MOZ_AUTOMATION': '1',
                                        'RUSTFLAGS': 'unsafe', 'SDKROOT': '/wrong'}):
            self.env = g.build_env(self.cfg, g.WORK/'clang/bin/clang')

    def test_environment_and_config(self):
        for k in ('GITHUB_TOKEN', 'MOZ_AUTOMATION', 'RUSTFLAGS', 'SDKROOT'):
            self.assertNotIn(k, self.env)
        self.assertEqual(self.env['MACH_BUILD_PYTHON_NATIVE_PACKAGE_SOURCE'], 'none')
        self.assertEqual(self.env['UV_OFFLINE'], '1')
        self.assertEqual(self.env['CARGO_NET_OFFLINE'], 'true')
        self.assertEqual(self.env['RUSTUP_TOOLCHAIN'], g.intel.RUST)
        self.assertEqual(self.env['CFLAGS'], '-idirafter '+self.cfg['macroot']+'/usr/include')
        self.assertEqual(self.env['CXXFLAGS'], self.env['CFLAGS'])
        self.assertEqual(self.env['REYNARD_DISABLE_RUST_LTO'], '1')
        self.assertEqual(self.env['MOZBUILD_STATE_PATH'], str(g.WORK/'mozbuild'))
        text = g.mozconfig(self.cfg)
        self.assertTrue(text.startswith(g.common.MOZ))
        self.assertIn('--disable-bootstrap\n', text)
        self.assertIn('--with-ios-sdk='+self.cfg['iosroot']+'\n', text)
        self.assertIn('--with-macos-sdk='+self.cfg['macroot']+'\n', text)
        self.assertIn('--with-libclang-path='+str(g.WORK/'clang/lib')+'\n', text)
        self.assertIn('MOZ_OBJDIR=@TOPSRCDIR@/obj-aarch64-apple-ios\n', text)

    def test_synthetic_config_status(self):
        s = dict(HOST_CPU_ARCH='x86_64', HOST_OS_ARCH='Darwin', TARGET_CPU='aarch64',
                 TARGET_OS='iOS', TARGET_KERNEL='Darwin', RUST_HOST_TARGET='x86_64-apple-darwin',
                 RUST_TARGET='aarch64-apple-ios', MOZ_BUILD_APP='mobile/ios', MOZ_WIDGET_TOOLKIT='uikit',
                 MOZ_WEBRTC='1', MOZ_OPTIMIZE='1', CC_TYPE='clang', HOST_CC_TYPE='clang',
                 CC_VERSION='21.1.8', HOST_CC_VERSION='21.1.8', MACOS_SDK_DIR=self.cfg['macroot'],
                 IPHONEOS_SDK_DIR=self.cfg['iosroot'], MOZ_LIBCLANG_PATH=str(g.WORK/'clang/lib'),
                 IPHONEOS_IS_SIMULATOR='')
        for k in ('OS_CFLAGS', 'OS_CXXFLAGS'):
            s[k] = ['-idirafter', self.cfg['macroot']+'/usr/include']
        for k in ('CBINDGEN', 'NODEJS', 'RUSTC', 'CARGO'):
            s[k] = self.env[k]
        for k in ('CC', 'CXX'):
            s[k] = (self.env[k]+' -isysroot '+self.cfg['iosroot']
                    +' --target=aarch64-apple-ios -mios-version-min=13.0')
            s['HOST_'+k] = self.env['HOST_'+k]+' -isysroot '+self.cfg['macroot']
        status = dict(topobjdir=str(g.OBJ), topsrcdir=str(g.FF), substs=s)
        self.assertEqual(g.validate_status(status, self.cfg, self.env)['RUST_TARGET'], g.intel.TARGET)
        for k, value in dict(HOST_CPU_ARCH='aarch64', TARGET_OS='OSX', MOZ_WIDGET_TOOLKIT='cocoa',
                             IPHONEOS_IS_SIMULATOR='1', ENABLE_TESTS='1', MOZ_DEBUG='1',
                             RUST_TARGET='aarch64-apple-ios-sim', CC_VERSION='22.0.0',
                             CC=s['CC'].replace('13.0', '18.4'), CXX=s['CXX'].replace('ios', 'ios-sim'),
                             HOST_CC=s['CC'], NODEJS='/wrong', CBINDGEN='/wrong', RUSTC='/wrong',
                             MACOS_SDK_DIR=self.cfg['iosroot'], OS_CFLAGS=[]).items():
            bad = copy.deepcopy(status)
            bad['substs'][k] = value
            with self.subTest(k=k), self.assertRaises(SystemExit):
                g.validate_status(bad, self.cfg, self.env)

    def test_guard_stops_on_error_or_budget(self):
        with tempfile.TemporaryDirectory() as td, patch.object(g, 'space'), \
                patch.object(g.shutil, 'disk_usage', return_value=SimpleNamespace(free=48*g.common.GIB)):
            g.guarded([sys.executable, '-c', 'pass'], td, 5)
            with self.assertRaises(sp.CalledProcessError) as fail:
                g.guarded([sys.executable, '-c', 'raise SystemExit(42)'], td, 5)
            self.assertEqual(fail.exception.returncode, 42)
            with self.assertRaisesRegex(SystemExit, 'timed out'):
                g.guarded([sys.executable, '-c', 'import time; time.sleep(30)'], td, 0.1)
            with patch.object(g.shutil, 'disk_usage', return_value=SimpleNamespace(free=1)):
                with self.assertRaisesRegex(SystemExit, 'reserve'):
                    g.guarded([sys.executable, '-c', 'import time; time.sleep(30)'], td, 5)

    def test_low_disk_before_tools(self):
        with patch.object(sys, 'argv', ['intel_configure.py']), patch.object(g, 'request'), \
                patch.object(g, 'host'), patch.object(g.common, 'sources'), \
                patch.object(g.shutil, 'disk_usage', return_value=SimpleNamespace(free=47*g.common.GIB)), \
                patch.object(g.intel, 'tools') as tools, patch.object(g, 'checkout') as checkout:
            with self.assertRaisesRegex(SystemExit, 'Insufficient free disk'):
                g.main()
            tools.assert_not_called()
            checkout.assert_not_called()

    def test_initial_source_fail_closed(self):
        with patch.object(g, 'read', return_value='0'*40), patch.object(g.common, 'patches') as apply:
            with self.assertRaisesRegex(SystemExit, 'incorrect source'):
                g.apply_checked(g.FF, [])
            apply.assert_not_called()
        with patch.object(g, 'read', return_value='0'*40):
            with self.assertRaisesRegex(SystemExit, 'index tree'):
                g.check_tree(g.FF, g.PATCHED)

    def test_only_mach_configure(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            ff = work/'firefox'
            ff.mkdir()
            with patch.object(g, 'WORK', work), patch.object(g, 'FF', ff), \
                    patch.object(g, 'OBJ', ff/g.OBJ.name), patch.object(g, 'space'), \
                    patch.object(g, 'guarded') as guard, patch.object(g, 'check_tree'), \
                    patch.object(g, 'read', return_value=''):
                with self.assertRaisesRegex(SystemExit, 'Incomplete configure'):
                    g.configure(self.cfg, self.env)
                guard.assert_called_once_with([sys.executable, '-B', 'mach', '--no-interactive',
                                               'configure'], ff, 13*60, self.env)


if __name__ == '__main__':
    unittest.main(verbosity=2)
