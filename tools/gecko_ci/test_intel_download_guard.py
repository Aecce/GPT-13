"""Offline guard checks. Synthetic Mach-O fixtures do not constitute an Apple build."""
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import yaml
import driver as d
import download_source as guard
import intel_configure as cfg
import intel_download_guard as gate
from test_intel_build import tiny_macho


def workflow():
    return yaml.safe_load(Path(gate.WORKFLOW).read_text())


class GuardInputs(unittest.TestCase):
    def test_expected_configuration_and_upstream_locks(self):
        expected = json.loads(gate.body())
        self.assertEqual(expected['attempt'], 1)
        self.assertEqual(expected['stage'], 'intel-download-guard')
        self.assertEqual(expected['patchedTree'], guard.TREE)
        self.assertEqual(expected['patchManifest'], guard.PATCHSET)
        self.assertEqual(expected['recipe'], gate.recipe())
        ref = json.loads(Path(gate.PLATFORM).read_text())
        self.assertNotEqual(guard.TREE, ref['patched'])
        self.assertNotEqual(guard.PATCHSET, ref['patches'])
        self.assertNotEqual(expected['configuration'], d.fingerprint(ref))
        self.assertEqual(gate.expected_platform()['validated']['RUST_TARGET'], gate.intel.TARGET)
        self.assertNotIn('patched', gate.expected_platform())
        for path, oid in {**d.LOCK, **gate.PREREQS}.items():
            self.assertEqual(d.read('git', 'rev-parse', 'HEAD:'+path), oid)
        upstream = {str(p): d.sha(p) for p in Path('patches').rglob('*.patch')}
        self.assertEqual(len(guard.manifest(upstream)), 315)
        upstream[next(iter(upstream))] = '0'*64
        with self.assertRaisesRegex(SystemExit, 'patch manifest'):
            guard.manifest(upstream)
        with patch.object(guard, 'OVERLAY_SHA', '0'*64), self.assertRaisesRegex(SystemExit, 'substituted'):
            guard.manifest(upstream)

    def test_single_public_manual_step_without_cache(self):
        doc = workflow()
        self.assertEqual(doc['on'], {'push': {'branches': ['validation/ios15'], 'paths': [gate.REQUEST]}})
        self.assertEqual(doc['permissions'], {'contents':'read'})
        self.assertEqual(list(doc['jobs']), ['guard'])
        job = doc['jobs']['guard']
        self.assertEqual(job['runs-on'], 'macos-15-intel')
        self.assertEqual(job['timeout-minutes'], 65)
        for predicate in ("github.repository == 'Aecce/GPT-13'", 'github.event.repository.private == false',
                          "github.ref == '"+d.REF+"'", 'github.run_attempt == 1'):
            self.assertIn(predicate, job['if'])
        checkout, step = job['steps']
        self.assertEqual(checkout['uses'], 'actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803')
        self.assertEqual(checkout['with'], {'persist-credentials':False,'submodules':False,'fetch-depth':2})
        self.assertEqual(step['timeout-minutes'], 60)
        sp.run(['bash','-n','-c',step['run']], check=True)
        for word in ('actions/cache', 'restore-keys', 'upload-artifact', 'gh api', 'GITHUB_TOKEN'):
            self.assertNotIn(word, Path(gate.WORKFLOW).read_text())

    def test_disk_and_profile_fail_before_download(self):
        good = gate.expected_platform()['host']
        with patch.object(cfg, 'host', return_value=dict(good, sdkBuild='different')), \
             patch.object(gate.intel, 'tools') as fetch, patch.object(cfg, 'check_release') as release:
            with self.assertRaisesRegex(SystemExit, 'Host build'):
                gate.preflight()
            fetch.assert_not_called()
            release.assert_not_called()
        with patch.object(cfg, 'host', return_value=good), \
             patch.object(cfg, 'mozconfig', return_value=gate.expected_platform()['mozconfig']), \
             patch.object(gate,'read', side_effect=['4',str(8*d.GIB)]), \
             patch.object(d, 'sources',return_value={}), patch.object(guard,'manifest'), \
             patch.object(gate, 'space', side_effect=SystemExit('disk')) as disk, \
             patch.object(gate.intel,'tools') as fetch, patch.object(cfg,'check_release') as release:
            with self.assertRaisesRegex(SystemExit,'disk'):
                gate.preflight()
            disk.assert_called_once_with(48)
            fetch.assert_not_called()
            release.assert_not_called()

    def test_no_build_when_configuration_drifts(self):
        with patch.object(sys, 'argv', ['gate']), patch.object(gate, 'request', return_value=gate.body()), \
                patch.object(gate,'preflight',return_value=({}, {'patched': cfg.PATCHED})), \
                patch.object(gate,'compile_widget') as build:
            with self.assertRaisesRegex(SystemExit, 'Unapproved configuration'):
                gate.main()
            build.assert_not_called()


class Request(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.repo = root/'checkout'
        self.repo.mkdir()
        self.git('init','-q')
        for name in (*gate.PREREQS, *gate.RECIPE_FILES):
            dest = self.repo/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(name, dest)
        self.git('add','.')
        self.git('commit','-qm','gate')
        self.file = self.repo/gate.REQUEST
        self.file.write_bytes(gate.body())
        self.git('add',gate.REQUEST)
        self.git('commit','-qm','request')
        self.event = dict(repository=dict(full_name=cfg.REPO, private=False,visibility='public'),
                          ref=d.REF,created=False,deleted=False,forced=False,
                          before=self.git('rev-parse','HEAD^'),after=self.git('rev-parse','HEAD'))
        self.payload = root/'push.json'
        interpreter = root/'tools/Python/3.12.10/x64/bin/python3'
        interpreter.parent.mkdir(parents=True)
        interpreter.symlink_to(sys.executable)
        self.env = dict(os.environ, GITHUB_ACTIONS='true', RUNNER_ENVIRONMENT='github-hosted',
                        GITHUB_REF=d.REF,GITHUB_EVENT_NAME='push',GITHUB_REPOSITORY=cfg.REPO,
                        GITHUB_RUN_ATTEMPT='1',GITHUB_WORKSPACE=str(self.repo), RUNNER_ARCH='ARM64',
                        GITHUB_SHA=self.event['after'], GITHUB_EVENT_PATH=str(self.payload),
                        RUNNER_TOOL_CACHE=str(root/'tools'),GIT_ALLOW_PROTOCOL='file')

    def git(self,*args):
        return sp.check_output(['git','-c','user.name=Local fixture','-c','user.email=test@example.invalid',
                                '-c','commit.gpgsign=false',*args],cwd=self.repo,text=True).strip()

    def reject(self,reason,**changes):
        self.payload.write_text(json.dumps(self.event))
        command = workflow()['jobs']['guard']['steps'][1]['run']
        result = sp.run(['bash','-c',command],cwd=self.repo,env={**self.env,**changes},timeout=15,
                        capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn(reason,result.stderr)
        self.assertNotIn('curl ',result.stdout)
        self.assertFalse((self.repo/cfg.WORK.name).exists())

    def test_workflow_entrypoint(self):
        self.reject('Require native Intel Mac')
        for changes in ({'GITHUB_RUN_ATTEMPT':'2'},{'GITHUB_REF':'refs/heads/main'},
                        {'GITHUB_EVENT_NAME':'workflow_dispatch'},{'RUNNER_ENVIRONMENT':'self-hosted'}):
            self.reject('Only first-attempt',**changes)
        self.event['repository']['private']=True
        self.reject('Invalid public push')
        self.event['repository']['private']=False
        self.event['forced']=True
        self.reject('Invalid public push')

    def test_reject_substitution_or_mixed_commit(self):
        data = gate.body()
        for content in (data.replace(guard.TREE.encode(),cfg.PATCHED.encode()),
                        data.replace(b'"attempt":1',b'"attempt":1,"attempt":1'),
                        data.replace(b'"attempt":1',b'"attempt":true'),data+b' ',b'{}'):
            self.file.write_bytes(content)
            self.reject('Invalid request')
        self.file.write_bytes(data)
        (self.repo/gate.WORKFLOW).write_text('changed')
        self.reject('Invalid request')
        self.git('commit','--amend','-qam','mixed')
        self.event['after'] = self.git('rev-parse','HEAD')
        self.reject('Only add the guard request',GITHUB_SHA=self.event['after'])


class ObjectProof(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.ff = self.root/'engine/firefox'
        self.obj = self.ff/'obj-aarch64-apple-ios'
        self.folder = self.obj/gate.GROUP
        self.src = self.ff/gate.GROUP
        self.src.mkdir(parents=True)
        (self.folder/'.deps').mkdir(parents=True)
        for mock in (patch.object(cfg,'WORK',self.root),patch.object(cfg,'FF',self.ff),
                     patch.object(cfg,'OBJ',self.obj),patch.dict(os.environ,DEVELOPER_DIR=str(self.root/'sdk'))):
            mock.start()
            self.addCleanup(mock.stop)
        self.target = self.folder/'ExternalResponseService.o'
        self.record = self.folder/'.deps/ExternalResponseService.o.pp'
        (self.folder/'Makefile').write_text('fixture')
        (self.obj/'root.mk').write_text('compile_targets := '+gate.TARGET+'\n')
        (self.obj/'buildid.h').write_text('#define MOZ_BUILDID '+gate.BUILD_DATE+'\n')
        exports = self.obj/'dist/include/GeckoView'
        exports.mkdir(parents=True)
        for name in ('GeckoViewRuntimeSupport.h','GeckoViewSwiftSupport.h'):
            (self.src/name).write_text('header')
            (exports/name).symlink_to(self.src/name)
        self.env = dict(CARGO_BUILD_JOBS='1',CARGO_NET_OFFLINE='true',RUSTUP_TOOLCHAIN=gate.intel.RUST,
                        REYNARD_DISABLE_RUST_LTO='1',MOZ_BUILD_DATE=gate.BUILD_DATE,RAYON_NUM_THREADS='2')
        self.fresh = gate.configuration(gate.expected_platform())
        self.defined = '000 T __ZN23ExternalResponseService12GetSingletonEv'
        self.undefined = ' U _mkstemp\n U _fstat$INODE64\n U _lstat\n'

    def objects(self):
        rows = []
        for index, name in enumerate(['ExternalResponseService']+['Unit'+str(n) for n in range(24)]):
            src = self.src/(name+'.mm')
            src.write_text('synthetic '+name)
            obj = self.folder/(name+'.o')
            obj.write_bytes(tiny_macho(index))
            (self.folder/'.deps'/(obj.name+'.pp')).write_text(f'{obj.name}: {src}\n')
            rows.append('CMMSRCS += '+src.name+'\n')
        (self.folder/'backend.mk').write_text(''.join(rows))

    def proof(self, correct_hash=True):
        digest = d.sha(self.ff/guard.SOURCE) if correct_hash else guard.SOURCE_SHA
        with patch.object(guard,'SOURCE_SHA',digest),patch.object(gate.intel,'examine') as examine, \
             patch.object(gate,'read',side_effect=[self.defined,self.undefined]) as nm:
            result = gate.verify_objects()
            examine.assert_called_once_with(self.target,1)
            self.assertEqual([c.args[1] for c in nm.call_args_list],['--defined-only','--undefined-only'])
            return result

    def test_darwin_symbols_are_checked(self):
        gate.verify_symbols(self.defined,self.undefined)
        for removed in ['_mkstemp','_fstat','_lstat']:
            with self.assertRaisesRegex(SystemExit,'Missing private'):
                gate.verify_symbols(self.defined,self.undefined.replace(removed,'_other'))
        for name in ('unlink','unlinkat','rename','ftruncate','remove'):
            with self.assertRaisesRegex(SystemExit,'Destructive'):
                gate.verify_symbols(self.defined,self.undefined+' U _'+name+'\n')
        with self.assertRaisesRegex(SystemExit,'service symbol'):
            gate.verify_symbols('T SomeOtherObject',self.undefined)

    def test_reject_substitution(self):
        self.objects()
        self.assertEqual(len(self.proof()),25)
        with self.assertRaisesRegex(SystemExit,'reviewed ObjC'):
            self.proof(False)
        for obj, message in ((tiny_macho(0,platform=7),'iOS device'),
                             (tiny_macho(0,minimum=15),'iOS device'),
                             (tiny_macho(0,zero_code=True),'Empty device code')):
            self.target.write_bytes(obj)
            with self.assertRaisesRegex(SystemExit,message):
                self.proof()
        self.target.write_bytes(tiny_macho(1))
        self.record.write_text('ExternalResponseService.o: '+str(self.src/'Unit0.mm')+'\n')
        with self.assertRaisesRegex(SystemExit,'Missing source dependency'):
            self.proof()
        self.record.unlink()
        with self.assertRaisesRegex(SystemExit,'compiler output'):
            self.proof()
        self.target.unlink()
        with self.assertRaisesRegex(SystemExit,'25 configured'):
            self.proof()

    def test_actual_phase_arguments(self):
        calls = []
        def run(argv,cwd,seconds,env):
            self.assertEqual(cwd,self.ff)
            calls.append((argv,seconds))
        with patch.object(cfg,'guarded',side_effect=run), patch.object(gate,'space'), \
             patch.object(gate,'verify_status',return_value=self.fresh['platform']['validated']), \
             patch.object(gate,'verify_objects',return_value={'proof':'mock'}):
            gate.compile_widget(self.env,self.fresh,time.monotonic()+2000)
            base = [sys.executable,'-B','mach','--no-interactive','build','--jobs','2']
            self.assertEqual(calls,[(base+['pre-export','export'],720),
                                    (base+['-C','.','widget/uikit/target-objects'],600)])
            with self.assertRaisesRegex(SystemExit,'Insufficient time'):
                gate.compile_widget(self.env,self.fresh,time.monotonic()+60)
            self.target.write_bytes(b'stale')
            with self.assertRaisesRegex(SystemExit,'pre-populated'):
                gate.compile_widget(self.env,self.fresh,time.monotonic()+2000)
            self.assertEqual(len(calls),2)

    def test_nonzero_stops_slice(self):
        with patch.object(cfg,'guarded',side_effect=sp.CalledProcessError(2,'mach')) as run, \
             patch.object(gate,'space'),patch.object(gate,'verify_objects') as proof:
            with self.assertRaises(sp.CalledProcessError):
                gate.compile_widget(self.env,self.fresh,time.monotonic()+2000)
            self.assertEqual(run.call_count,1)
            proof.assert_not_called()

    def test_configure_validates_new_tree(self):
        host = gate.expected_platform()['host']
        with patch.object(gate,'space'), patch.object(cfg,'guarded') as run, \
             patch.object(guard,'verify',side_effect=SystemExit('wrong tree')) as tree:
            with self.assertRaisesRegex(SystemExit,'empty object'):
                gate.configure(host,self.env)
            with patch.object(cfg,'OBJ',self.ff/'fresh-obj'), self.assertRaisesRegex(SystemExit,'wrong tree'):
                gate.configure(host,self.env)
            tree.assert_called_once_with(self.ff)
            run.assert_called_once_with([sys.executable,'-B','mach','--no-interactive','configure'],
                                        self.ff,780,self.env)


if __name__ == '__main__':
    unittest.main()
