"""Local acceptance checks. Run from a clean committed tree with python3 -B."""
from pathlib import Path
import contextlib
import io
import json
import os
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch
import yaml
import driver as d


class TestCI(unittest.TestCase):
    def test_workflow(self):
        doc = yaml.safe_load(Path('.github/workflows/gecko-manual.yml').read_text())
        self.assertEqual(doc['on'], {'push':{'branches':['validation/ios15'],
                                               'paths':['.github/gecko-ci-request.json']}})
        self.assertNotIn('inputs.stage',str(doc))
        self.assertIn(d.parse_request(Path(d.REQUEST).read_bytes())['stage'],d.MODE)
        self.assertEqual(doc['permissions'],{'contents':'read','actions':'read'})
        job = doc['jobs']['validate']
        self.assertEqual(job['runs-on'],'macos-15')
        self.assertLess(job['timeout-minutes'],360)
        self.assertIn('private == false', job['if'])
        self.assertIn('run_attempt == 1',job['if'])
        self.assertIn("github.ref == 'refs/heads/validation/ios15'",job['if'])
        self.assertIn("github.event_name == 'push'",job['if'])
        self.assertEqual(job['steps'][0]['with']['fetch-depth'],2)
        self.assertEqual([s.get('id') for s in job['steps'][1:4]],[None,'request','gate'])
        self.assertLessEqual(sum(s['timeout-minutes'] for s in job['steps'][1:4]),22)
        for step in job['steps'][4:]:
            self.assertIn('steps.',step['if'])
            self.assertNotIn('preflight',step['if'])
        for step in job['steps']:
            if 'uses' in step:
                self.assertRegex(step['uses'],r'^actions/(checkout|cache/(save|restore))@[a-f0-9]{40}$')
                self.assertNotIn('restore-keys',step['with'])
            else:
                sp.run(['bash','-n','-c',step['run']],check=True)

    def test_schema(self):
        raw = b'{"stage":"preflight","expected":"","archive":""}'
        self.assertEqual(d.parse_request(raw)['stage'],'preflight')
        for bad in (b'null', b'[]', b'{}', b'\xff', b'x'*1025, raw+b'{}',
                    raw.replace(b'"archive":""',b'"archive":null'),
                    raw.replace(b'"stage"',b'"stage":"preflight","stage"'),
                    raw.replace(b'"expected"',b'"extra":0,"expected"'),
                    raw.replace(b'"preflight"',b'"preflight\\nPATH=bad"'),
                    raw.replace(b'"preflight"',b'"compile"')):
            with self.assertRaises(SystemExit):
                d.parse_request(bad)

    def test_driver_entry(self):
        cmd = [sys.executable,'-B',str(d.ROOT/'tools/gecko_ci/driver.py')]
        sp.run(cmd+['audit'],check=True,stdout=sp.DEVNULL)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            event=root/'event'
            out=root/'env'
            outputs=root/'outputs'
            env=dict(os.environ,GITHUB_ACTIONS='true',RUNNER_ENVIRONMENT='github-hosted',
                     GITHUB_EVENT_NAME='push',GITHUB_RUN_ATTEMPT='1',GITHUB_REF=d.REF,
                     GITHUB_EVENT_PATH=str(event),GITHUB_ENV=str(out),GITHUB_OUTPUT=str(outputs),
                     RUNNER_ARCH='X64')
            def run_request(repo, ok, overrides=None, changes=None):
                rev=lambda ref: sp.check_output(['git','rev-parse',ref],cwd=repo,text=True).strip()
                head=rev('HEAD')
                data=dict(repository=dict(visibility='public',private=False),ref=d.REF,
                          after=head,before=rev('HEAD^1'),deleted=False)
                data.update(changes or {})
                event.write_text(json.dumps(data))
                env.update(GITHUB_WORKSPACE=str(repo),GITHUB_SHA=head)
                out.write_text('')
                outputs.write_text('')
                p=sp.run(cmd+['request'],env={**env,**(overrides or {})},cwd=repo,capture_output=True,text=True)
                self.assertEqual(p.returncode==0,ok,p.stdout+p.stderr)
                if not ok:
                    self.assertEqual(out.read_text()+outputs.read_text(),'')
                return p
            # HEAD may be an unrelated app commit. Create the exact request in a disposable clone.
            checkout = root/'checkout'
            sp.run(['git','clone','--quiet','--no-hardlinks','--no-local',str(d.ROOT),checkout],check=True)
            request = checkout/d.REQUEST
            request.write_text(json.dumps(dict(stage='preflight', expected='', archive=''))+
                               ('\n' if request.read_text().endswith('\n\n') else '\n\n'))
            sp.run(['git','-c','user.email=test@example.invalid','-c','user.name=Test',
                    'commit','-qm','preflight','--',d.REQUEST],cwd=checkout,check=True)
            run_request(checkout,True)
            self.assertRegex(out.read_text(),r'^STAGE=preflight\nEXPECTED=\nARCHIVE=\nSTARTED=\d+\n$')
            self.assertEqual(outputs.read_text(),'stage=preflight\n')
            env.update(dict(line.split('=',1) for line in out.read_text().splitlines()))
            p=sp.run(cmd+['gate'],cwd=checkout,env=env,capture_output=True,text=True)
            self.assertIn('Native macos-15 ARM64 required',p.stderr)
            self.assertNotIn('curl ',p.stdout)
            self.assertFalse((checkout/'.gecko-ci').exists())
            for overrides in ({'GITHUB_REF':'refs/heads/main'},{'GITHUB_EVENT_NAME':'workflow_dispatch'},
                              {'GITHUB_RUN_ATTEMPT':'2'}):
                run_request(checkout,False,overrides)
            run_request(checkout,False,changes={'ref':'refs/heads/main'})
            run_request(checkout,False,changes={'deleted':True})
            run_request(checkout,True)
            p=sp.run(cmd+['compile'],cwd=checkout,env=dict(env,STAGE='compile'),capture_output=True,text=True)
            self.assertIn('does not match committed request',p.stderr)
            repo=root/'fixture'
            repo.mkdir()
            def git(*args):
                sp.run(['git','-c','user.email=test@example.invalid','-c','user.name=Test',*args],
                       cwd=repo,check=True)
            git('init','-q','-b','validation/ios15')
            git('commit','--allow-empty','-qm','base')
            request=repo/d.REQUEST
            request.parent.mkdir()
            request.write_text('{"stage":"compile","expected":"'+'a'*64+'","archive":""}')
            git('add',d.REQUEST)
            git('commit','-qm','compile')
            run_request(repo,True)
            self.assertIn('STAGE=compile',out.read_text())
            run_request(repo,False,changes={'before':'0'*40})
            (repo/'noise').write_text('untracked')
            run_request(repo,False)
            request.write_text(request.read_text().replace('compile','resume2').replace('""','"'+'b'*64+'"'))
            run_request(repo,False)
            git('add','.')
            git('commit','-qm','mixed')
            run_request(repo,False)
            git('commit','--allow-empty','-qm','unrelated')
            run_request(repo,False)
            request.write_text('{"stage":"preflight","expected":"","archive":"","bad":true}')
            git('commit','-qam','bad schema')
            run_request(repo,False)

    def test_patches(self):
        with tempfile.TemporaryDirectory() as td:
            tree=Path(td)
            d.run('git','init','-q',tree)
            all_files = d.prepare_patches(tree/'normalized')
            adds = [p for p in all_files if p.read_bytes().splitlines()[1].startswith(b'new file mode')]
            self.assertEqual(len(adds),47)
            d.patches(tree,adds)
            for ext, oid in [('h','d1f82b4'),('mm','dd77a34')]:
                self.assertTrue(d.read('git','hash-object','widget/uikit/GeckoEditableSupport.'+ext,cwd=tree).startswith(oid))
            with self.assertRaises(sp.CalledProcessError):
                d.patches(tree,adds[:1])

    def test_inspect_does_not_fetch(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)/'empty'
            sdk = Path(td)/'sdk'
            (sdk/'usr/include/xpc').mkdir(parents=True)
            (sdk/'usr/include/xpc/xpc.h').touch()
            def simulate(*args,**kwargs):
                if args[0]=='xcodebuild': return 'Xcode 16.4\nBuild version 16F6'
                if args[0]=='sysctl': return '1'
                if args[0]=='git':
                    self.assertEqual(args[1],'ls-remote')
                    return d.REV+' refs/tags/'+d.TAG
                if args[-1]=='--show-sdk-path': return str(sdk)
                return {'iphoneos':'18.5','macosx':'15.5'}[args[2]]
            with patch.multiple(d,WORK=work,STAGE='inspect',read=simulate), \
                 patch.dict(d.ENV,RUNNER_ARCH='ARM64',RUSTUP_TOOLCHAIN='1.94.1',EXPECTED='',ARCHIVE=''), \
                 patch.object(d.sys,'version_info',(3,12)),patch.object(d,'sources',return_value={}), \
                 patch.object(d,'prepare_patches'),patch.object(d,'tools') as tools, \
                 patch.object(d.platform,'system',return_value='Darwin'), \
                 patch.object(d.platform,'machine',return_value='arm64'), \
                 patch.object(d.shutil,'which',return_value=True),patch.object(d.shutil,'disk_usage') as disk:
                disk.return_value.free=14*d.GIB
                with self.assertRaisesRegex(SystemExit,'Insufficient'):
                    d.gate()
                disk.return_value.free=41*d.GIB
                d.gate()
                tools.assert_not_called()

    def test_inputs(self):
        good='a'*64
        for mode,kind in d.MODE.items():
            d.check_inputs(mode, '' if mode in ('inspect','preflight') else good,good if kind else '')
        for args in [('resume2',good,''), ('compile','',''), ('preflight','',good),('link',good,'../a')]:
            with self.assertRaises(SystemExit):
                d.check_inputs(*args)
        self.assertNotEqual(d.key(good,'cp1',good),d.key(good,'cp2',good))
        self.assertNotEqual(d.key(good,'dist',good),d.key('b'*64,'dist',good))

    def test_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            f=Path(td)/'data'
            f.write_text('{}')
            valid=d.sha(f)
            d.verify_archive(f,valid,'true')
            for digest,hit in [(valid,'false'),('b'*64,'true')]:
                with self.assertRaises(SystemExit):
                    d.verify_archive(f,digest,hit)
            with patch.object(d,'STATE',f),patch.dict(d.ENV,EXPECTED='c'*64):
                with self.assertRaisesRegex(SystemExit,'fingerprint'):
                    d.identity()
        with patch.object(d.shutil,'disk_usage') as usage:
            usage.return_value.free=14*d.GIB
            with self.assertRaisesRegex(SystemExit,'Insufficient'):
                d.space(40)


    def test_checkpoint_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work = root/'work'
            ff = work/'engine/firefox'
            tar = root/'cache/engine.tar.zst'
            ff.mkdir(parents=True)
            d.run('git','init','-q',ff)
            (ff/'source').write_text('test')
            d.run('git','add','source',cwd=ff)
            d.run('git','-c','user.email=test@example.invalid','-c','user.name=Test',
                  'commit','-qm','fixture',cwd=ff)
            rev = d.read('git','rev-parse','HEAD',cwd=ff)
            (ff/'.mozconfig').write_text(d.MOZ)
            (ff/'object').write_text('checkpoint fixture')
            with patch.multiple(d,WORK=work,FF=ff,TAR=tar,STATE=work/'gate.json',REV=rev,
                                STAGE='resume2'), patch.object(d,'space'), patch.dict(d.ENV,
                                EXPECTED=d.fingerprint({}),HIT='true',GITHUB_OUTPUT=str(root/'output')):
                d.STATE.write_text('{}')
                d.handoff('cp1')
                d.ENV['ARCHIVE']=d.sha(tar)
                self.assertIn(d.key(d.ENV['EXPECTED'],'cp1',d.ENV['ARCHIVE']),(root/'output').read_text())
                ff.rename(root/'before')
                d.unpack()
                self.assertEqual((ff/'object').read_text(),'checkpoint fixture')
                self.assertFalse(tar.exists())

    def test_failed_compile_never_saved(self):
        with patch.object(d,'identity',return_value={'mac':'SDK'}),patch.object(d,'STAGE','compile'),patch.object(d,'checkout'),\
             patch.object(d,'space'),patch.dict(d.ENV,STARTED=str(int(d.time.time()))),\
             patch.object(d.sp,'Popen') as popen,patch.object(d,'handoff') as save:
            popen.return_value.poll.return_value=23
            popen.return_value.returncode=23
            with self.assertRaisesRegex(SystemExit,'mach failed'):
                d.compile_slice()
            save.assert_not_called()


if __name__=='__main__':
    with contextlib.redirect_stdout(io.StringIO()):
        unittest.main(verbosity=2)
