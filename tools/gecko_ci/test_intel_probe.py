"""Offline test of the isolated probe; uses no SDK or remote service."""
import json
import os
from pathlib import Path
import struct
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml
import intel_probe as ip


def sample(platform=2, minimum=13, kind=1):
    return struct.pack('<14I',0xfeedfacf,0x100000c,0,kind,1,24,0,0,0x32,24,platform,minimum<<16,0,0)


class TestIntel(unittest.TestCase):
    def test_isolation(self):
        doc=yaml.safe_load(Path(ip.WORKFLOW).read_text())
        self.assertEqual(doc['on'],{'push':{'branches':['validation/ios15'],'paths':[ip.REQUEST]}})
        job=doc['jobs']['probe']
        self.assertEqual(job['runs-on'],'macos-15-intel')
        self.assertEqual(doc['permissions'],{'contents':'read'})
        self.assertFalse(job['steps'][0]['with']['submodules'])
        self.assertNotIn('cache@',str(job))
        self.assertLess(job['timeout-minutes'],20)
        for name, (task,size,digest) in ip.TOOLS.items():
            self.assertTrue(ip.arm.validhex(digest))
            self.assertNotIn(digest,str(ip.arm.TOOLS))
            self.assertNotIn(task,str(ip.arm.TOOLS))

    def test_driver_entry(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            repo=root/'repo'
            sp.run(['git','clone','--quiet','--no-local',str(ip.arm.ROOT),repo],check=True)
            def git(*args):
                return sp.check_output(['git','-c','user.name=Test','-c','user.email=test@example.invalid',
                                        *args],cwd=repo,text=True).strip()
            original = ip.BODY.replace(b',"attempt":2', b'')
            if (repo/ip.REQUEST).read_bytes()!=original:
                (repo/ip.REQUEST).write_bytes(original)
                git('commit','-qam','fixture setup')
            before=git('rev-parse','HEAD')
            (repo/ip.REQUEST).write_bytes(ip.BODY)
            git('add',ip.REQUEST)
            git('commit','-qm','request','--allow-empty','--',ip.REQUEST)
            after=git('rev-parse','HEAD')
            event=root/'push.json'
            event.write_text(json.dumps(dict(before=before,after=after,ref=ip.arm.REF,deleted=False,
                                             repository={'visibility':'public','private':False})))
            env=dict(os.environ,GITHUB_ACTIONS='true',RUNNER_ENVIRONMENT='github-hosted',
                     GITHUB_REF=ip.arm.REF,GITHUB_RUN_ATTEMPT='1',GITHUB_EVENT_NAME='push',
                     GITHUB_WORKSPACE=str(repo),GITHUB_EVENT_PATH=str(event),GITHUB_SHA=after,
                     RUNNER_ARCH='ARM64')
            def check(error):
                proc=sp.run([sys.executable,'-B','tools/gecko_ci/intel_probe.py'],env=env,
                            cwd=repo,text=True,capture_output=True)
                self.assertNotEqual(proc.returncode,0)
                self.assertIn(error,proc.stderr)
                self.assertNotIn('curl',proc.stdout)
            check('Require native Intel Mac')
            env['GITHUB_RUN_ATTEMPT']='2'
            check('Only the first GitHub-hosted')
            env['GITHUB_RUN_ATTEMPT']='1'
            for bad in (original, ip.BODY.replace(b':2}',b':3}'),
                        ip.BODY.replace(b':2}',b':2,"extra":true}'), ip.BODY.rstrip()):
                (repo/ip.REQUEST).write_bytes(bad)
                check('Invalid or modified Intel request')
            env['GITHUB_REF']='refs/heads/main'
            check('Only the first GitHub-hosted')

    def test_lipo_subprocess_argv(self):
        # Exercise both tools() loops with real subprocess argv, including paths with spaces.
        # No network or compiler invocation. Refuse the exact bad CI call shape.
        with tempfile.TemporaryDirectory(prefix='lipo fixture ') as td:
            root=Path(td)
            log=root/'argv'
            stub=root/'lipo'
            stub.write_text('#!/bin/sh\n'
                            'test "$#" = 3 && test "$2" = -verify_arch || exit 64\n'
                            'printf "%s\\n" "$@" >> "$LOG"\n'
                            'exit "${FAIL:-0}"\n')
            stub.chmod(0o700)
            clang=root/'clang/bin/clang'
            node=root/'node/bin/node'
            class StopBeforeCompiler(Exception):
                pass
            with patch.dict(os.environ,PATH=td,LOG=str(log),FAIL='0'):
                bad=sp.run(['lipo','-verify_arch','x86_64',clang])
                self.assertEqual(bad.returncode,64)
                for module, arch, args in [(ip,'x86_64',(root,)),(ip.arm,'arm64',())]:
                    with patch.object(ip,'fetch',side_effect=[clang,node,clang,node]), \
                         patch.multiple(ip.arm,TOOLS={},CLANG=clang,NODE=node), \
                         patch.object(module,'read',side_effect=StopBeforeCompiler):
                        log.write_text('')
                        with self.assertRaises(StopBeforeCompiler):
                            module.tools(*args)
                        paths=(clang,clang.parent/'clang++',node)
                        self.assertEqual(log.read_text().splitlines(),
                                         [arg for path in paths for arg in (str(path),'-verify_arch',arch)])
                        with patch.dict(os.environ,FAIL='9'),self.assertRaises(sp.CalledProcessError) as exc:
                            module.tools(*args)
                        self.assertEqual(exc.exception.returncode,9)

    def test_translated_process(self):
        with patch.object(ip.platform,'system',return_value='Darwin'), \
             patch.object(ip.platform,'machine',return_value='x86_64'), \
             patch.dict(ip.os.environ,RUNNER_ARCH='X64'), \
             patch.object(ip,'read',side_effect=['x86_64','GenuineIntel','1']):
            with self.assertRaisesRegex(SystemExit,'Rosetta'):
                ip.host()

    def test_macho(self):
        ip.macho(sample(),1)
        ip.macho(sample(kind=6),6)
        for bad in (b'',sample()[:-1],sample(7),sample(1),sample(minimum=15),sample(kind=6)):
            with self.assertRaises(SystemExit):
                ip.macho(bad,1)
        with tempfile.TemporaryDirectory() as td:
            f=Path(td)/'c.o'
            f.write_bytes(sample())
            for platform in ('IOS','2','IOSSIMULATOR'):
                info=f'Load command 0\n cmd LC_BUILD_VERSION\n platform {platform}\n minos 13.0\n'
                with patch.object(ip,'read',side_effect=['arm64',info]):
                    if platform=='IOSSIMULATOR':
                        with self.assertRaises(SystemExit):ip.examine(f,1)
                    else:ip.examine(f,1)

    def test_bad_archive_never_extracted(self):
        with tempfile.TemporaryDirectory() as td, patch.object(ip,'run') as run, \
             patch.dict(ip.TOOLS,clang=('fixture',3,'0'*64)):
            (Path(td)/'clang.tar.zst').write_bytes(b'bad')
            with self.assertRaisesRegex(SystemExit,'mismatched archive'):ip.fetch(Path(td),'clang')
            run.assert_called_once()

    def test_low_disk_never_fetches(self):
        with patch.object(ip,'request'),patch.object(ip,'host'),patch.object(ip.arm,'sources'), \
             patch.object(ip.shutil,'disk_usage') as disk,patch.object(ip,'fetch') as get:
            disk.return_value.free=14*ip.arm.GIB
            with self.assertRaisesRegex(SystemExit,'Insufficient'):ip.main()
            get.assert_not_called()

    def test_smoke_commands(self):
        with tempfile.TemporaryDirectory() as td, patch.object(ip,'run') as run, \
             patch.object(ip,'examine') as verify:
            root=Path(td)
            ip.smoke(root,dict(iosroot='IOS',macroot='Mac'),root/'clang',['rustc'])
            self.assertIn('arm64-apple-ios13.0',run.call_args_list[0].args)
            rust=run.call_args_list[2]
            self.assertIn('aarch64-apple-ios',rust.args)
            self.assertEqual(rust.kwargs['env']['IPHONEOS_DEPLOYMENT_TARGET'],'13.0')
            self.assertIn('-dynamiclib',run.call_args_list[3].args)
            self.assertEqual([r.args[1] for r in verify.call_args_list],[1,1,6])


if __name__=='__main__':
    unittest.main(verbosity=2)
