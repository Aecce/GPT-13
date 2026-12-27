"""Offline tests. No credentials, real GitHub actions, Apple tools or engine payloads."""
import base64
import contextlib
import copy
import io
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

import yaml
import driver as d
import intel_configure as cfg
import intel_dist as dist
import intel_full as full
import read_intel_proof as reader

BUILD_ID = full.guard.BUILD_DATE


def command(kind, text):
    start = 12 if kind == 0x8000001c else 24
    data = text.encode()+b'\0'
    n = (start+len(data)+7) & ~7
    return (struct.pack('<3I', kind, n, start).ljust(start, b'\0')+data).ljust(n, b'\0')


def synthetic(name='XUL', platform=2, minimum=13, sdk=dist.SDK, cpu=0x100000c, sub=0, kind=6,
              linked=4, build=BUILD_ID, size=120, duplicate=False, identity=None,
              imports=None, rpaths=()):
    # Tiny, synthetic load commands for parser checks only. No executable code.
    def segment(seg, offset, count, rights, section=b'', start=0, amount=0):
        n = int(bool(section))
        data = struct.pack('<II16sQQQQIIII', 0x19, 72+80*n, seg, offset, count, offset, count,
                           7, rights, n, 0)
        return data + (struct.pack('<16s16sQQ8I', section, seg, start, amount,
                                   start, 2, 0, 0, 0, 0, 0, 0) if n else b'')
    version = struct.pack('<6I', 0x32, 24, platform, minimum<<16, sdk, 0)
    cmds = [segment(b'__TEXT', 0, 4096, 5, b'__text', 2100, size),
            segment(b'__DATA', 4096, 4096, 3, b'mozbuildid' if build else b'', 4096, 15),
            segment(b'__LINKEDIT', 8192, 32, 1), version, command(0xd, identity or '@rpath/'+name)]
    if duplicate:
        cmds.append(version)
    if imports is None:
        imports = [(dist.LOAD, '/usr/lib/libSystem.B.dylib')]
        if name == 'XUL':
            imports += [(dist.LOAD, '@rpath/libmozglue.dylib'), (dist.LOAD, '@rpath/libnss3.dylib')]
    cmds.extend(command(cmd, dep) for cmd, dep in imports)
    cmds.extend(command(0x8000001c, path) for path in rpaths)
    h = struct.pack('<8I', 0xfeedfacf, cpu, sub, kind, len(cmds), sum(map(len, cmds)), linked, 0)
    data = bytearray((h+b''.join(cmds)).ljust(4096, b'\0')+(build or '').encode().ljust(4096+32, b'\0'))
    data[2100:2104] = b'mock'
    return bytes(data)


def archive(cpu=0x100000c):
    name = b'mock.o\0\0'
    obj = struct.pack('<8I',0xfeedfacf,cpu,0,1,0,0,0,0)
    return b'!<arch>\n'+b'#1/8'.ljust(48)+b'40'.ljust(10)+b'`\n'+name+obj


def setup_dirs(case):
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    case.root = Path(tmp.name).resolve()
    case.ff = case.root/'engine/firefox'
    case.obj = case.ff/'obj-aarch64-apple-ios'
    case.obj.mkdir(parents=True)
    for p in (patch.object(cfg, 'WORK', case.root), patch.object(cfg, 'FF', case.ff),
              patch.object(cfg, 'OBJ', case.obj)):
        p.start()
        case.addCleanup(p.stop)


class Dist(unittest.TestCase):
    def setUp(self):
        print('--- Synthetic Mach-O checks, no Gecko link or Apple runner ---', flush=True)
        setup_dirs(self)
        self.init_outputs()

    def init_outputs(self):
        self.bin = self.obj/'dist/bin'
        self.bin.mkdir(parents=True)
        self.xul = self.bin/'XUL'
        self.linklist = self.obj/dist.LIST
        self.linklist.parent.mkdir(parents=True)
        self.inputs = [*dist.MARKERS, *(f'dir/{n}.o' for n in range(110))]
        self.linklist.write_text('\n'.join('../../../'+item for item in self.inputs))
        (self.linklist.parent/'backend.mk').write_text('XUL_OBJS := XUL.list\nSTATIC_LIBS += libgkrust.a')
        self.initial = dist.before_build()
        self.listed = ['libmozglue.dylib', 'libnss3.dylib', 'XUL']

    def populate(self):
        for rel in self.inputs:
            p = self.obj/rel
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_bytes(b'object')
        (self.obj/'buildid.h').write_text('#define MOZ_BUILDID '+BUILD_ID+'\n')
        rust = self.obj/dist.RUST_ARCHIVE
        rust.parent.mkdir(parents=True)
        rust.write_bytes(archive())
        headers = self.obj/'dist/include/GeckoView'
        headers.mkdir(parents=True)
        for name in ('GeckoViewRuntimeSupport.h', 'GeckoViewSwiftSupport.h', 'IOSBootstrap.h'):
            p = self.ff/('toolkit/xre' if name == 'IOSBootstrap.h' else 'widget/uikit')/name
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_text('header '+name)
            (headers/name).symlink_to(p)
        for name in ('XUL', *sorted(dist.LIBS)):
            (self.bin/name).write_bytes(synthetic(name, build=BUILD_ID if name == 'XUL' else None))
        (self.bin/'dependentlibs.list').write_text('\n'.join(self.listed)+'\n')

    def test_malformed_mach_and_legacy_probes_fail(self):
        for bad in (b'', b'!<arch>\n', synthetic()[:200], synthetic(cpu=0x1000007),
                    synthetic(sub=2), synthetic(kind=1), synthetic(linked=0), synthetic(size=0),
                    synthetic(platform=7), synthetic(minimum=15), synthetic(sdk=0),
                    synthetic().replace(b'mock',b'\0'*4), synthetic(duplicate=True), synthetic(build='20260101000000'), synthetic(build=None),
                    synthetic(imports=[]), synthetic(identity='@rpath/other.dylib'),
                    synthetic()[:32]+struct.pack('<II', 0x19, 0)+synthetic()[40:]):
            self.xul.write_bytes(bad)
            with self.assertRaises(SystemExit):
                dist.inspect(self.xul, 'XUL', BUILD_ID)

    def test_link_proof_and_exports(self):
        self.populate()
        with patch.object(dist,'apple_checks') as native:
            report = dist.verify(self.initial, BUILD_ID)
            self.assertEqual(native.call_count, 10)
            self.assertEqual(set(report['images']), {'XUL', *dist.LIBS})
            self.assertEqual(report['images']['XUL']['buildID'], BUILD_ID)
        good = ['arm64', 'platform IOS\nminos 13.0\nsdk 18.5\n', '\n'.join(dist.EXPORTS)]
        with patch.object(dist,'read',side_effect=good) as tool:
            dist.apple_checks(self.xul,'XUL','llvm-nm')
            self.assertEqual([c.args for c in tool.call_args_list], [
                ('lipo','-archs',self.xul), ('xcrun','vtool','-show-build',self.xul),
                ('llvm-nm','--extern-only','--defined-only','-j',self.xul)])
        for bad in (['x86_64'], ['arm64',good[1].replace('IOS','IOSSIMULATOR')],
                    [*good[:2], '_MainProcessInit']):
            with patch.object(dist,'read',side_effect=bad), self.assertRaises(SystemExit):
                dist.apple_checks(self.xul,'XUL','llvm-nm')

    def test_stale_outputs_missing_targets_and_bad_link_list(self):
        self.xul.write_bytes(b'stale')
        with self.assertRaisesRegex(SystemExit,'Pre-existing'):
            dist.before_build()
        self.xul.unlink()
        good = self.linklist.read_text()
        for bad in ('', good.replace('ExternalResponseService.o','Other.o'),
                    good+'\n../../../../escaped.o', good+'\n'+good.splitlines()[0]):
            self.linklist.write_text(bad)
            with self.assertRaises(SystemExit):
                dist.before_build()
        self.linklist.write_text(good)
        self.populate()
        self.xul.unlink()
        other = self.root/'other'
        other.write_bytes(synthetic())
        self.xul.symlink_to(other)
        with self.assertRaisesRegex(SystemExit,'Outside'):
            dist.verify(self.initial, BUILD_ID)
        (self.bin/'libnss3.dylib').unlink()
        with self.assertRaisesRegex(SystemExit,'library count'):
            dist.verify(self.initial, BUILD_ID)

    def test_mismatched_actual_graph(self):
        self.populate()
        with patch.object(dist,'apple_checks'):
            images = dist.verify(self.initial, BUILD_ID)['images']
        for bad in ([], ['XUL'], self.listed[::-1], ['libnss3.dylib',*self.listed]):
            with self.assertRaises(SystemExit):
                dist.dependencies(images,bad)
        for bad in ('@rpath/missing.dylib', '@loader_path/../../libnss3.dylib',
                    '/tmp/host.dylib', '/usr/lib/../tmp/host.dylib', 'relative'):
            changed = copy.deepcopy(images)
            changed['libnss3.dylib']['imports'].append((0x80000018, bad))
            with self.assertRaises(SystemExit):
                dist.dependencies(changed,self.listed)
        images['XUL']['rpaths'] = [dist.DESKTOP_RPATH]
        self.assertTrue(dist.dependencies(images,self.listed))
        images['XUL']['rpaths'] = ['/opt/homebrew/lib']
        with self.assertRaisesRegex(SystemExit,'run path'):
            dist.dependencies(images,self.listed)

    def test_invalid_static_library(self):
        path = self.obj/'libgkrust.a'
        path.write_bytes(archive())
        self.assertEqual(dist.rust_evidence(path)['arm64Objects'],1)
        for bad in (archive()[:-1], archive(0x1000007), b'!<arch>\n', archive()+b'junk',
                    archive().replace(b'#1/8',b'#1/9'), archive().replace(b'40 ', b'119')):
            path.write_bytes(bad)
            with self.assertRaisesRegex(SystemExit,'gkrust'):
                dist.rust_evidence(path)

    def test_reject_changed_rust_or_header(self):
        self.populate()
        lib = self.obj/dist.RUST_ARCHIVE
        lib.write_bytes(b'missing')
        with self.assertRaisesRegex(SystemExit,'gkrust'):
            dist.verify(self.initial,BUILD_ID)
        lib.write_bytes(archive())
        header = self.obj/'dist/include/GeckoView/IOSBootstrap.h'
        header.unlink()
        header.write_text('wrong')
        with self.assertRaisesRegex(SystemExit,'header'):
            dist.verify(self.initial,BUILD_ID)


def run_records():
    run = dict(id=full.GUARD['run'], run_attempt=1, event='push', path=full.guard.WORKFLOW,
               head_branch='validation/ios15', head_sha=full.GUARD['commit'],
               repository=dict(full_name=cfg.REPO, private=False), head_repository=dict(full_name=cfg.REPO),
               status='completed', conclusion='success')
    job = dict(id=full.GUARD['job'], run_id=run['id'], name='guard', run_attempt=1, head_branch='validation/ios15',
               labels=['macos-15-intel'], head_sha=run['head_sha'], status='completed', conclusion='success',
               steps=[dict(name=full.GUARD_STEP, status='completed', conclusion='success')])
    return run, job


class Gate(unittest.TestCase):
    def test_public_free_once(self):
        doc = yaml.safe_load(Path(full.WORKFLOW).read_text())
        self.assertEqual(full.REQUEST, '.github/gecko-intel-native-link-request.json')
        self.assertEqual(full.ENGINE_REQUEST, '.github/gecko-intel-full-request.json')
        self.assertEqual(full.PREREQS[full.ENGINE_REQUEST], '6fa0ac82e00317011da2d7842fc8e7dea5515115')
        self.assertEqual(doc['on'], {'push':{'branches':['validation/ios15'], 'paths':[full.REQUEST]}})
        self.assertNotIn(full.ENGINE_REQUEST, doc['on']['push']['paths'])
        self.assertEqual(doc['permissions'], {'contents':'read'})
        self.assertEqual(list(doc['jobs']), ['authorize','engine'])
        authorize, engine = doc['jobs'].values()
        self.assertEqual((authorize['runs-on'],engine['runs-on']),('ubuntu-24.04','macos-15-intel'))
        self.assertEqual(engine['needs'],'authorize')
        self.assertEqual(engine['timeout-minutes'],310)
        self.assertEqual(engine['steps'][1]['timeout-minutes'],305)
        self.assertEqual((full.BUDGET,full.PROOF_LIMIT,full.TOTAL_LIMIT),(270*60,280*60,300*60))
        self.assertEqual(engine['env']['DEVELOPER_DIR'],'/Applications/Xcode_16.4.app/Contents/Developer')
        self.assertEqual(engine['steps'][1]['run'].count('tools/gecko_ci/intel_full.py build'),1)
        self.assertIn('github.run_attempt == 1',authorize['if'])
        for job in (authorize,engine):
            self.assertEqual(len(job['steps']),2)
            checkout, step = job['steps']
            self.assertEqual(checkout['with'],{'submodules':False,'persist-credentials':False,'fetch-depth':2})
            self.assertEqual(checkout['uses'],'actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803')
            sp.run(['bash','-n','-c',step['run']],check=True)
        for term in ('actions/cache','upload-artifact','workflow_dispatch','continue-on-error','secrets.',
                     'restore-keys','self-hosted','xcodebuild','codesign','actions: write'):
            self.assertNotIn(term,Path(full.WORKFLOW).read_text())
        self.assertNotIn('GH_TOKEN', str(engine))

    def test_prior_run_must_be_exact(self):
        run,job = run_records()
        full.check_prior_run(run,job)
        for field,value in (('head_sha','f'*40), ('status','in_progress'), ('run_attempt',2),
                            ('conclusion','failure'), ('conclusion','cancelled'), ('id',7)):
            with self.assertRaises(SystemExit):
                full.check_prior_run({**run,field:value},job)
            with self.assertRaises(SystemExit):
                full.check_prior_run(run,{**job,field:value})
        for changes in ({'event':'pull_request'},{'path':'altered'},{'head_branch':'main'}):
            with self.assertRaises(SystemExit):
                full.check_prior_run(dict(run,**changes),job)
        for changes in ({'labels':['macos-15']},{'head_branch':'main'},{'run_id':1},{'steps':[]},
                        {'steps':[dict(job['steps'][0],conclusion='skipped')]}):
            with self.assertRaises(SystemExit):
                full.check_prior_run(run,dict(job,**changes))

    def test_full_recipe_separate(self):
        data = json.loads(full.body())
        self.assertEqual(data['patchedTree'],full.source.TREE)
        self.assertEqual(data['configuration'],full.PROFILE)
        self.assertEqual(data['stage'],'intel-full-unsigned-native')
        self.assertEqual(data['guard'],full.GUARD)
        self.assertEqual(data['attempt'],1)
        self.assertEqual(data['recipe'],full.recipe())
        self.assertNotEqual(data['recipe'],data['guard']['recipe'])
        self.assertNotIn('archive',data)
        with patch.object(full,'PROFILE','0'*64), self.assertRaisesRegex(SystemExit,'Guarded recipe'):
            full.body()


class Event(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root/'repo'
        self.repo.mkdir()
        self.git('init','-q')
        inputs = set((*d.LOCK,*full.PREREQS,*full.guard.RECIPE_FILES,*full.RECIPE,*full.app_inputs(),'engine/release.txt'))
        for name in inputs:
            dest = self.repo/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            if name == full.guard.REQUEST:
                # The public guard request exists on the remote proof commit.
                # The local integration baseline intentionally lacks it.
                dest.write_bytes(full.guard.body())
            elif Path(name).is_dir():
                shutil.copytree(name,dest)
            else:
                shutil.copy2(name,dest)
        self.git('add','-f','.')
        self.git('commit','-qm','reviewed full gate plus existing remote guard request')
        self.request = self.repo/full.REQUEST
        self.request.write_bytes(full.body())
        self.git('add',full.REQUEST)
        self.git('commit','-qm','native request only')
        self.event = dict(repository=dict(full_name=cfg.REPO,private=False,visibility='public'),ref=d.REF,
                          before=self.git('rev-parse','HEAD^'),after=self.git('rev-parse','HEAD'),
                          forced=False,deleted=False,created=False)
        self.record = self.root/'event.json'
        self.out = self.root/'job.out'
        self.env = dict(os.environ,GITHUB_ACTIONS='true',RUNNER_ENVIRONMENT='github-hosted',RUNNER_OS='Linux',
                        GITHUB_EVENT_NAME='push',GITHUB_REF=d.REF,GITHUB_REPOSITORY=cfg.REPO,GITHUB_RUN_ATTEMPT='1',
                        GITHUB_WORKSPACE=str(self.repo),GITHUB_SHA=self.event['after'],GITHUB_RUN_ID='888',
                        GITHUB_EVENT_PATH=str(self.record),GITHUB_OUTPUT=str(self.out),GIT_ALLOW_PROTOCOL='file',
                        RUNNER_TOOL_CACHE=str(self.root/'tools'),PATH=str(self.root)+os.pathsep+os.environ['PATH'])
        self.env.pop('GH_TOKEN',None)
        self.env.pop('GITHUB_TOKEN',None)
        interp = self.root/'tools/Python/3.12.10/x64/bin/python3'
        interp.parent.mkdir(parents=True)
        interp.symlink_to(sys.executable)
        run,job = run_records()
        for name,content in [('runs',run),('jobs',job)]:
            (self.root/name).write_text(json.dumps(content))
        # Never call a network client in this test. Assert the exact read-only endpoints.
        cli = self.root/'gh'
        cli.write_text('''#!/usr/bin/env python3
import sys
from pathlib import Path
assert sys.argv[1:6] == ['api','--hostname','github.com','--method','GET']
assert sys.argv[6:] in (['repos/Aecce/GPT-13/actions/runs/52065465327'],
                         ['repos/Aecce/GPT-13/actions/jobs/160987939440'])
print(Path(__file__).with_name(sys.argv[6].split('/')[-2]).read_text())
''')
        cli.chmod(0o755)

    def git(self,*args):
        return sp.check_output(['git','-c','user.name=Gate fixture','-c','user.email=ci@example.invalid',
                                '-c','commit.gpgsign=false',*args],cwd=self.repo,text=True).strip()

    def execute(self,job='authorize',**extra):
        self.record.write_text(json.dumps(self.event))
        self.out.write_text('')
        doc = yaml.safe_load(Path(full.WORKFLOW).read_text())
        command = doc['jobs'][job]['steps'][1]['run']
        result = sp.run(['bash','-c',command],cwd=self.repo,env={**self.env,**extra},capture_output=True,
                        text=True,timeout=20)
        self.assertNotIn('curl ',result.stdout)
        self.assertFalse((self.repo/cfg.WORK.name).exists())
        if result.returncode:
            self.assertEqual(self.out.read_text(),'')
        return result

    def test_both_workflow_entries(self):
        result = self.execute()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        checked = self.out.read_text().strip().removeprefix('checked=')
        self.assertTrue(d.validhex(checked))
        self.assertIn('matching guard',self.execute('engine',GUARD_CHECKED='0'*64).stderr)
        result = self.execute('engine',GUARD_CHECKED=checked,RUNNER_OS='Linux')
        self.assertNotEqual(result.returncode,0)
        self.assertIn('native Intel',result.stderr)
        self.assertIn('matching guard',self.execute('engine',GUARD_CHECKED=checked,GITHUB_RUN_ID='889').stderr)
        run,job = run_records()
        (self.root/'runs').write_text(json.dumps(dict(run,conclusion=None,status='in_progress')))
        self.assertIn('not verified',self.execute().stderr)
        (self.root/'runs').write_text(json.dumps(run))
        (self.root/'jobs').write_text(json.dumps(dict(job,steps=[])))
        self.assertIn('unsuccessful',self.execute().stderr)

    def test_reject_old_engine_request_and_changed_native_inputs(self):
        original = full.body()
        self.request.write_bytes((self.repo/full.ENGINE_REQUEST).read_bytes())
        self.assertIn('Unapproved request',self.execute().stderr)
        self.request.write_bytes(original)
        for name in [full.NATIVE,'browser/GeckoView/Runtime/GeckoRuntimeBridge.mm',
                     'browser/ReynardGPT/main.swift','browser/Helper/Helper.swift']:
            path = self.repo/name
            before = path.read_bytes()
            path.write_bytes(before+b'\n')
            with self.subTest(path=name):
                self.assertIn('Unapproved request',self.execute().stderr)
            path.write_bytes(before)

    def check_wrong_path(self, expected):
        self.event['after'] = self.git('rev-parse','HEAD')
        self.assertEqual(self.git('diff','--no-renames','--name-status','HEAD^','HEAD'), expected)
        for job in ('authorize','engine'):
            result = self.execute(job,GITHUB_SHA=self.event['after'])
            self.assertNotEqual(result.returncode,0)
            self.assertIn('only the native-link request',result.stderr)

    def test_old_path_addition_cannot_trigger_either_entry(self):
        # Model the old add-only event in the disposable fixture, with valid native bytes.
        native = self.request.read_bytes()
        self.git('switch','-q','--detach',self.event['before'])
        history = self.repo/full.ENGINE_REQUEST
        history.rename(self.root/'original-request')
        self.git('commit','-qam','fixture before historical request')
        self.event['before'] = self.git('rev-parse','HEAD')
        history.write_bytes(native)
        self.git('add',full.ENGINE_REQUEST)
        self.git('commit','-qm','native bytes at historical path')
        self.check_wrong_path('A\t'+full.ENGINE_REQUEST)

    def test_historical_request_cannot_be_replaced_or_mixed(self):
        history = self.repo/full.ENGINE_REQUEST
        history.write_bytes(self.request.read_bytes())
        self.assertIn('Historical engine request changed',self.execute().stderr)
        self.git('commit','--amend','-qam','fixture mixed old and new requests')
        self.check_wrong_path('M\t'+full.ENGINE_REQUEST+'\nA\t'+full.REQUEST)
        self.event['before'] = self.event['after']
        history.write_bytes(history.read_bytes()+b' ')
        self.git('commit','-qam','fixture change only the old request')
        self.check_wrong_path('M\t'+full.ENGINE_REQUEST)

    def test_native_addition_requires_unmodified_predecessor(self):
        base = self.event['before']
        native = self.request.read_bytes()
        history = self.repo/full.ENGINE_REQUEST
        for change, reason in [('bytes','Prerequisite drift'),('mode','Historical engine request changed')]:
            self.git('switch','-q','--detach',base)
            if change == 'bytes':
                history.write_bytes(history.read_bytes()+b' ')
                self.git('add',full.ENGINE_REQUEST)
            else:
                self.git('update-index','--chmod=+x',full.ENGINE_REQUEST)
            self.git('commit','-qm','fixture changed predecessor '+change)
            self.event['before'] = self.git('rev-parse','HEAD')
            self.request.write_bytes(native)
            self.git('add',full.REQUEST)
            self.git('commit','-qm','fixture native request only')
            self.event['after'] = self.git('rev-parse','HEAD')
            self.assertEqual(self.git('diff','--name-status','HEAD^','HEAD'),'A\t'+full.REQUEST)
            for job in ('authorize','engine'):
                result = self.execute(job,GITHUB_SHA=self.event['after'])
                self.assertNotEqual(result.returncode,0)
                self.assertIn(reason,result.stderr)

    def test_event_substitutions(self):
        for extra in ({'GITHUB_RUN_ATTEMPT':'2'},{'RUNNER_ENVIRONMENT':'self-hosted'},
                      {'GITHUB_REF':'refs/heads/main'},{'GITHUB_EVENT_NAME':'pull_request'}):
            self.assertIn('first-attempt',self.execute(**extra).stderr)
        self.event['forced'] = True
        self.assertIn('Invalid public',self.execute().stderr)
        self.event['forced'] = False
        self.event['repository']['private'] = True
        self.assertIn('Invalid public',self.execute().stderr)
        self.event['repository']['private'] = False
        raw = full.body()
        for bad in (raw+b' ',raw.replace(b'"attempt":1',b'"attempt":true'),
                    raw.replace(b'"attempt":1',b'"attempt":1,"attempt":1'),
                    raw.replace(full.source.TREE.encode(),cfg.PATCHED.encode())):
            self.request.write_bytes(bad)
            self.assertIn('Unapproved request',self.execute().stderr)
        self.request.write_bytes(raw)
        (self.repo/full.WORKFLOW).write_text('different')
        self.assertIn('Unapproved request',self.execute().stderr)
        self.git('commit','--amend','-qam','mixed push')
        self.event['after'] = self.git('rev-parse','HEAD')
        self.assertIn('only the native-link request',self.execute(GITHUB_SHA=self.event['after']).stderr)


class NativeContinuation(unittest.TestCase):
    """The Mac, XcodeGen download, compiler and successful native records are fixtures."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.summary = self.root/'summary'
        self.archive = self.root/'xcodegen.zip'
        self.digest = 'b'*64
        self.warnings = ['XUL desktop search path excluded from resolution: '+dist.DESKTOP_RPATH]
        self.approved = full.body()
        env = patch.dict(os.environ, GITHUB_SHA='a'*40, GITHUB_RUN_ID='123', GITHUB_JOB='engine',
                         RUNNER_TEMP=str(self.root), RUNNER_OS='macOS', GITHUB_STEP_SUMMARY=str(self.summary))
        env.start()
        self.addCleanup(env.stop)
        os.environ['GUARD_CHECKED'] = full.binding(self.approved)
        self.report = dict(schema='gpt13-offline-native-link-v1', head='a'*40, run='123',
                           generator=d.TOOLS['xcodegen.zip'][1], inputSHA256=self.digest,
                           engineWarnings=self.warnings, runtimeValidated=False, releaseEligible=False,
                           outputs={k:dict(arch='arm64', platform='IOS', minimum='13.0', sdk='18.5',
                                           bytes=100, sha256='d'*64)
                                    for k in ('ReynardGPT', 'GeckoView', 'Reynard Helper')})

    def test_provision_only_pinned_generator(self):
        self.archive.write_bytes(b'wrong ZIP')
        with patch.object(d,'run') as tool, patch.object(full,'read',return_value='Version: 2.49.1'):
            with self.assertRaisesRegex(SystemExit,'archive changed'):
                full.generator(self.root)
            tool.assert_called_once()
            self.assertEqual(tool.call_args.args[0], 'curl')
            self.assertEqual(tool.call_args.args[-1], d.TOOLS['xcodegen.zip'][0])
            self.assertIn('--max-filesize',tool.call_args.args)
            self.assertIn('--proto-redir',tool.call_args.args)
            with patch.object(full,'sha',return_value=d.TOOLS['xcodegen.zip'][1]):
                self.assertEqual(full.generator(self.root), self.archive)
                self.assertEqual(tool.call_args.args[0],'ditto')

    def test_bind_fresh_digest_release_blockers_and_all_targets(self):
        def validate(report):
            return full.native_result(json.dumps(report),self.digest,self.warnings)
        self.assertEqual(validate(self.report),self.report['outputs'])
        for field, wrong in [('run','124'),('head','f'*40),('inputSHA256','0'*64),('generator','0'*64),
                             ('engineWarnings',[]),('runtimeValidated',True),('releaseEligible',True),
                             ('schema','gpt13-intel-full-v1')]:
            with self.subTest(field=field), self.assertRaises(SystemExit):
                validate(dict(self.report, **{field:wrong}))
        for target in self.report['outputs']:
            bad = copy.deepcopy(self.report)
            bad['outputs'][target]['platform'] = 'IOSSIMULATOR'
            with self.assertRaisesRegex(SystemExit,'Unexpected native product'):
                validate(bad)
            del bad['outputs'][target]
            with self.assertRaisesRegex(SystemExit,'Missing native target'):
                validate(bad)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Exercise only the Linux stop path')
    def test_real_consumer_cannot_run_on_linux(self):
        # Run the actual link entry point. It must stop before any Apple or network tool.
        with contextlib.redirect_stdout(io.StringIO()) as output, self.assertRaises(sp.CalledProcessError):
            full.link_native(self.archive,self.digest,self.warnings,int(time.time())+1200)
        self.assertIn('tools/gecko_ci/native_link.py link',output.getvalue())
        self.assertNotIn('GPT13_NATIVE_LINK_ONLY',output.getvalue())

    def test_stream_and_exit_status(self):
        line = b'GPT13_NATIVE_LINK_ONLY '+json.dumps(self.report).encode()+b'\n'
        stop = int(time.time()) + 1200
        with patch.object(sp,'Popen') as launch, contextlib.redirect_stdout(io.StringIO()) as output:
            child = launch.return_value
            def consume(data, code=0):
                child.stdout = io.BytesIO(data)
                child.poll.return_value = child.wait.return_value = child.returncode = code
                return full.link_native(self.archive,self.digest,self.warnings,stop)
            with self.assertRaisesRegex(SystemExit,'budget'):
                full.link_native(self.archive,self.digest,self.warnings,time.time()+1019)
            launch.assert_not_called()
            self.assertEqual(consume(b'compiler diagnostics\n'+line), self.report['outputs'])
            self.assertEqual(launch.call_args.args[0], [sys.executable,'-B',full.NATIVE,'link','--run','123',
                             '--proof-sha256',self.digest,'--xcodegen-zip',str(self.archive),'--stop-at',str(stop)])
            self.assertIn('compiler diagnostics',output.getvalue())
            self.assertIn(line.decode(),output.getvalue())
            output.seek(0)
            output.truncate()
            for data in (b'no evidence\n',line+line,line[:-1],b'GPT13_NATIVE_LINK_ONLY '+b'x'*200000,
                         b'GPT13_NATIVE_LINK_ONLY {}\n', b'GPT13_NATIVE_LINK_ONLY invalid\n'):
                with self.assertRaises(SystemExit):
                    consume(data)
            with self.assertRaises(sp.CalledProcessError) as error:
                consume(line,65)
            self.assertEqual(error.exception.returncode,65)
            self.assertNotIn('GPT13_NATIVE_LINK_ONLY',output.getvalue())

    def test_same_job_one_attempt_and_no_progress_on_failure(self):
        with patch.object(full.platform,'system',return_value='Darwin'), \
                patch.object(full.platform,'machine',return_value='x86_64'), \
                patch.object(full.platform,'python_version',return_value=cfg.PYTHON), \
                patch.object(full,'generator',return_value=self.archive) as fetch, \
                patch.object(full,'full',return_value=(self.digest,self.warnings)) as producer, \
                patch.object(full,'link_native',return_value=self.report['outputs']) as link, \
                patch.object(full.signal,'alarm') as timer, patch.object(full,'space') as disk, patch.object(d,'run') as check:
            with patch.dict(os.environ,GITHUB_JOB='other'), self.assertRaisesRegex(SystemExit,'original engine'):
                full.build_and_link(self.approved)
            fetch.assert_not_called()
            fetch.side_effect = SystemExit('unavailable')
            with self.assertRaisesRegex(SystemExit,'unavailable'):
                full.build_and_link(self.approved)
            producer.assert_not_called()
            fetch.side_effect = None
            producer.side_effect = SystemExit('incomplete engine')
            with self.assertRaisesRegex(SystemExit,'incomplete engine'):
                full.build_and_link(self.approved)
            link.assert_not_called()
            producer.side_effect = None
            link.side_effect = sp.CalledProcessError(65,['fixture'])
            with self.assertRaises(sp.CalledProcessError):
                full.build_and_link(self.approved)
            stopped = self.summary.read_text()
            self.assertIn('Stopped during unsigned native',stopped)
            self.assertNotIn('## Unsigned native compile',stopped)
            producer.reset_mock()
            link.reset_mock()
            link.side_effect = None
            with patch.object(full.time,'time',return_value=100):
                full.build_and_link(self.approved)
            self.assertEqual(disk.call_args.args, (86,))
            self.assertEqual(check.call_args.args, (sys.executable,'-B',full.NATIVE,'check'))
            producer.assert_called_once_with(self.approved)
            link.assert_called_once_with(self.archive,self.digest,self.warnings,100+300*60)
            self.assertEqual(timer.call_args.args,(0,))
            self.assertFalse(list(self.root.glob('gpt13-native-*')))
            summary = self.summary.read_text()
            for expected in [self.digest, *self.warnings, *self.report['outputs'], 'No release']:
                self.assertIn(expected,summary)


class BuildAndProof(unittest.TestCase):
    def setUp(self):
        setup_dirs(self)
        self.env = dict(CARGO_NET_OFFLINE='true', CARGO_BUILD_JOBS='1', RAYON_NUM_THREADS='2',
                        REYNARD_DISABLE_RUST_LTO='1', RUSTUP_TOOLCHAIN=full.guard.intel.RUST,
                        MOZ_BUILD_DATE=BUILD_ID)
        self.mach = self.ff/'mach'
        self.head = 'a'*40

    def test_executable_argv_and_real_exit(self):
        self.mach.write_text('import json,sys\nfrom pathlib import Path\n'
                             'Path("actual.argv").write_text(json.dumps(sys.argv))\n'
                             'sys.exit(42)\n')
        now = time.monotonic()
        from types import SimpleNamespace
        with patch.object(full,'space'),patch.object(full,'emit') as emit, \
             patch.object(full.shutil,'disk_usage',return_value=SimpleNamespace(free=90*d.GIB)):
            with self.assertRaises(sp.CalledProcessError) as caught:
                full.run_build(self.env,now,now+4000)
            self.assertEqual(caught.exception.returncode,42)
            self.assertEqual(json.loads((self.ff/'actual.argv').read_text()),
                             ['mach','--no-interactive','build','--jobs','2'])
            emit.assert_not_called()
            self.mach.write_text('raise SystemExit(0)\n')
            report = full.run_build(self.env,now,now+4000)
            self.assertEqual(report['command'],full.COMMAND)
            emit.assert_not_called()

    def test_watchdog_kills_real_child(self):
        # This local stand-in is never an actual compiler. Exercise Popen, killpg and wait.
        from types import SimpleNamespace
        self.mach.write_text('import time\ntime.sleep(20)\n')
        healthy = SimpleNamespace(free=90*d.GIB)
        low = SimpleNamespace(free=13*d.GIB)
        original = sp.Popen
        for failure,time_values,free in (('reserve',[1,2],[healthy,low]),
                                         ('time cap',[1,4101],[healthy,healthy])):
            with patch.object(full,'space'),patch.object(full,'time') as clock, \
                 patch.object(full.shutil,'disk_usage',side_effect=free), \
                 patch.object(full,'stop_group',wraps=full.stop_group) as stop:
                clock.monotonic.side_effect = time_values
                with self.assertRaisesRegex(SystemExit,failure):
                    full.run_build(self.env,0,4000)
                stop.assert_called_once()
                self.assertIsNotNone(stop.call_args.args[0].returncode)
                self.assertIs(sp.Popen,original)
        with patch.object(full,'space'),patch.object(sp,'Popen') as launch:
            with self.assertRaisesRegex(SystemExit,'Insufficient remaining'):
                full.run_build(self.env,0,1)
            with self.assertRaisesRegex(SystemExit,'environment drift'):
                full.run_build(dict(self.env,CARGO_BUILD_JOBS='4'),0,1)
            launch.assert_not_called()

    def test_no_success_on_config_build_or_link_failure(self):
        approved = full.body()
        fresh = full.guard.configuration(full.guard.expected_platform())
        with patch.dict(os.environ, GITHUB_SHA=self.head,GITHUB_RUN_ID='123',RUNNER_OS='macOS'):
            os.environ['GUARD_CHECKED'] = full.binding(approved)
            with patch.object(full.platform,'system',return_value='Darwin'), \
                 patch.object(full.platform,'machine',return_value='x86_64'),patch.object(full,'space') as disk, \
                 patch.object(full.guard,'preflight',return_value=(self.env, fresh)) as prepare, \
                 patch.object(dist,'before_build',return_value={}), \
                 patch.object(full,'run_build',return_value={}) as build, \
                 patch.object(full.guard,'verify_status',return_value=fresh['platform']['validated']), \
                 patch.object(full.guard,'verify_objects',return_value={}), \
                 patch.object(dist,'verify',side_effect=SystemExit('missing XUL')) as link, \
                 patch.object(full,'emit') as emit:
                disk.side_effect = SystemExit('disk threshold')
                with self.assertRaisesRegex(SystemExit,'disk threshold'):
                    full.full(approved)
                disk.assert_called_once_with(86)
                prepare.assert_not_called()
                disk.side_effect = None
                prepare.return_value = self.env,{'profile':'wrong'}
                with self.assertRaisesRegex(SystemExit,'configuration differs'):
                    full.full(approved)
                build.assert_not_called()
                prepare.return_value = self.env,fresh
                build.side_effect = sp.CalledProcessError(19,['mach'])
                with self.assertRaises(sp.CalledProcessError):
                    full.full(approved)
                link.assert_not_called()
                build.side_effect = None
                with self.assertRaisesRegex(SystemExit,'missing XUL'):
                    full.full(approved)
                emit.assert_not_called()

    def test_recover_proof_from_timestamped_logs(self):
        # Exercise the driver and log reader together. Apple calls, configuration
        # and generated binaries are synthetic; the subprocess and file reads are real.
        from types import SimpleNamespace
        Dist.init_outputs(self)
        self.mach.write_text('raise SystemExit(0)\n')
        original = full.run_build
        def build(*args):
            report = original(*args)
            Dist.populate(self)
            return report
        summary = self.root/'summary.md'
        request = self.root/'request'
        approved = full.body()
        request.write_bytes(approved)
        fresh = full.guard.configuration(full.guard.expected_platform())
        out = io.StringIO()
        objects = {n:'9'*64 for n in ['ExternalResponseService.o', *(f'{i}.o' for i in range(24))]}
        with patch.dict(os.environ,GITHUB_STEP_SUMMARY=str(summary),GITHUB_SHA=self.head,GITHUB_RUN_ID='123',
                        RUNNER_OS='macOS'),contextlib.redirect_stdout(out), \
             patch.object(full,'REQUEST',str(request)), patch.object(dist,'apple_checks'), \
             patch.object(full.platform,'system',return_value='Darwin'), \
             patch.object(full.platform,'machine',return_value='x86_64'), \
             patch.object(full.shutil,'disk_usage',return_value=SimpleNamespace(free=90*d.GIB)), \
             patch.object(full.guard,'preflight',return_value=(self.env,fresh)) as prepare, \
             patch.object(full,'run_build',side_effect=build) as compile_once, \
             patch.object(full.guard,'verify_status',return_value=fresh['platform']['validated']), \
             patch.object(full.guard,'verify_objects',return_value=objects):
            os.environ['GUARD_CHECKED'] = full.binding(approved)
            digest, blockers = full.full(approved)
            prepare.assert_called_once()
            compile_once.assert_called_once()
        raw = (self.root/'full-proof.json').read_bytes()
        self.assertIn(raw.decode(),summary.read_text())
        self.proof = json.loads(raw)
        self.assertEqual(digest, d.sha(self.root/'full-proof.json'))
        self.assertEqual(blockers, self.proof['link']['appReleaseBlockers'])
        for key in ('uikitObjects','configuration'):
            with self.assertRaises(SystemExit):
                full.verify_proof(dict(self.proof,**{key:{}}))
        forged = copy.deepcopy(self.proof)
        forged['link']['images']['XUL']['platform'] = 'macOS'
        with self.assertRaisesRegex(SystemExit,'device evidence'):
            full.verify_proof(forged)
        lines = [b'2026-12-27T06:00:00Z '+x.encode()+b'\n' for x in out.getvalue().splitlines()
                 if x.startswith('GPT13_FULL_PROOF_')]
        self.assertGreater(len(lines),4)
        log = self.root/'engine.log'
        log.write_bytes(out.getvalue().encode())
        cmd = [sys.executable,'-B','tools/gecko_ci/read_intel_proof.py',log,'--head',self.head,'--run','123']
        self.assertEqual(sp.check_output(cmd),raw)
        def decode(block,head=self.head,run='123'):
            return reader.recover(io.BytesIO(b''.join(block)),head,run)
        self.assertEqual(decode(lines),raw)
        for altered in (lines[:-1], lines+lines, [lines[0],*lines[2:]], [lines[0],lines[2],lines[1],*lines[3:]],
                        [lines[0],lines[1].replace(b'PART 0 ',b'PART 0 A',1),*lines[2:]]):
            with self.assertRaises((SystemExit,ValueError)):
                decode(altered)
        with self.assertRaisesRegex(SystemExit,'identity'):
            decode(lines,head='b'*40)
        with self.assertRaisesRegex(SystemExit,'identity'):
            decode(lines,run='999')
        with self.assertRaisesRegex(SystemExit,'too large'):
            full.emit(dict(self.proof,fixture='B'*(193*1024)))


if __name__ == "__main__":
    unittest.main()
