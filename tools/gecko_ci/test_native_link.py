"""Offline contract checks: real project files, synthetic load tables, no Apple build."""
import copy
import json
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml
import native_link as n
import test_intel_full as fixtures


class Contract(unittest.TestCase):
    def test_actual_spec_and_argv(self):
        spec = yaml.safe_load(n.link_spec())
        original = yaml.safe_load(Path(n.SPEC).read_text())
        self.assertIn('AddGecko.sh', original['targets']['ReynardGPT'].pop('postBuildScripts')[0]['script'])
        self.assertEqual(spec, original)
        self.assertIn('codesign --force', Path('browser/Scripts/AddGecko.sh').read_text())
        self.assertIn('ReportJITStatusForChild', Path('patches/toolkit/library/libxul.symbols.patch').read_text())
        self.assertIn('_ReportJITStatusForChild', n.EXPORTS - n.dist.EXPORTS)
        self.assertIn('mozilla-config.h', Path('browser/GeckoView/Runtime/GeckoRuntimeBridge.mm').read_text())
        query, build = n.commands(Path('temporary'), Path('ReynardGPT.xcodeproj'))
        self.assertEqual(query.count('-target'), 3)
        self.assertEqual(build[-1], 'build')
        self.assertIn('generic/platform=iOS', build)
        for args in (query, build):
            self.assertEqual(args[0], 'xcodebuild')
            self.assertTrue(set(n.UNSIGNED) <= set(args))
            self.assertIn('GECKO_DIST='+str(n.cfg.OBJ/'dist'), args)
            self.assertFalse(set(args).intersection({'archive', 'install', 'test', '-allowProvisioningUpdates'}))
        self.assertEqual(n.TARGETS.keys(), spec['targets'].keys() - {'ReynardGPTUITests'})
        self.assertEqual({d['target'] for d in spec['targets']['ReynardGPT']['dependencies'] if d['embed']},
                         {'Reynard Helper','GeckoView'})

    def test_sdk_and_additional_direct_xul_export(self):
        host = n.full.guard.expected_platform()['host']
        values = [host[k] for k in ('hostBuild','xcode','ios','sdkBuild','iosroot')]
        with patch.object(n.platform,'python_version',return_value=host['python']):
            with patch.object(n,'read',side_effect=values+['\n'.join(n.EXPORTS)]):
                n.apple_inputs(host)
            with patch.object(n,'read',side_effect=values+['\n'.join(n.dist.EXPORTS)]):
                with self.assertRaisesRegex(SystemExit,'ReportJITStatusForChild'):
                    n.apple_inputs(host)
            with patch.object(n,'read',side_effect=values):
                with self.assertRaisesRegex(SystemExit,'sdkBuild'):
                    n.apple_inputs(dict(host,sdkBuild='different'))

    def test_target_sources_and_no_scripts(self):
        checked_in = Path('browser/ReynardGPT.xcodeproj/project.pbxproj').read_text()
        entries = re.findall(r'/\* ([^\n*]+) in Sources \*/ = \{isa = PBXBuildFile;', checked_in)
        sources = n.sources()
        self.assertEqual(sorted(entries), sorted([*set.union(*sources.values()), 'ChineseCompositionCaretTests.swift']))
        objects = {}
        for target, files in sources.items():
            objects[target] = dict(isa='PBXNativeTarget', name=target, buildPhases=[target+' sources'])
            objects[target+' sources'] = dict(isa='PBXSourcesBuildPhase', files=list(files))
            for file in files:
                objects[file] = dict(isa='PBXBuildFile', fileRef=file+' ref')
                objects[file+' ref'] = dict(isa='PBXFileReference', path=file)
        n.verify_project(objects)
        for forbidden in ('PBXShellScriptBuildPhase', 'XCRemoteSwiftPackageReference'):
            with self.assertRaisesRegex(SystemExit,'Unexpected script'):
                n.verify_project(dict(objects, extra=dict(isa=forbidden)))
        objects['GeckoView sources']['files'].remove('GeckoRuntimeBridge.mm')
        with self.assertRaisesRegex(SystemExit,'GeckoView'):
            n.verify_project(objects)

    def test_settings_from_all_three_targets(self):
        spec = yaml.safe_load(n.link_spec())
        root = str(n.cfg.OBJ/'dist')
        rows = []
        for target in n.TARGETS:
            t = spec['targets'][target]
            flags = ' '.join(t['settings']['base']['OTHER_LDFLAGS']).replace('$(GECKO_DIST)', root)
            s = dict(CONFIGURATION='Release', ARCHS=spec['settings']['base']['ARCHS'],
                     PLATFORM_NAME='iphoneos', SDK_NAME='iphoneos18.5', GECKO_DIST=root,
                     SWIFT_VERSION=spec['settings']['base']['SWIFT_VERSION'], APPLICATION_EXTENSION_API_ONLY='YES',
                     IPHONEOS_DEPLOYMENT_TARGET=t['deploymentTarget'], CODE_SIGNING_ALLOWED='NO',
                     CODE_SIGNING_REQUIRED='NO', OTHER_LDFLAGS=flags, LIBRARY_SEARCH_PATHS=root+'/bin',
                     HEADER_SEARCH_PATHS=root+'/include '+root+'/include/GeckoView')
            rows.append(dict(target=target, buildSettings=s))
        self.assertEqual(len(n.settings(rows)['Reynard Helper']), 11)
        for key, value in [('PLATFORM_NAME','iphonesimulator'), ('ARCHS','x86_64'), ('SDK_NAME','iphoneos18.4'),
                           ('IPHONEOS_DEPLOYMENT_TARGET','15.0'), ('CODE_SIGNING_ALLOWED','YES'),
                           ('HEADER_SEARCH_PATHS',root+'/include'), ('LIBRARY_SEARCH_PATHS','/tmp'),
                           ('SWIFT_VERSION','6.0'), ('APPLICATION_EXTENSION_API_ONLY','NO'),
                           ('OTHER_LDFLAGS',flags.replace('-lnss3','')),
                           ('OTHER_LDFLAGS',flags.replace('-Wl,-u,_NSExtensionMain',''))]:
            changed = copy.deepcopy(rows)
            changed[-1]['buildSettings'][key] = value
            with self.subTest(key=key), self.assertRaises(SystemExit):
                n.settings(changed)
        with self.assertRaises(SystemExit):
            n.settings(rows[:-1])

    def test_load_evidence_and_rejections(self):
        fw = '@rpath/GeckoView.framework/GeckoView'
        def command(kind, value, field='name'):
            return f'Load command 0\n     cmd LC_{kind}\n cmdsize 48\n    {field} {value} (offset 24)\n'
        xul = command('LOAD_DYLIB','@rpath/XUL')
        lib = command('LOAD_DYLIB',fw)
        ios = command('LOAD_DYLIB','/usr/lib/libSystem.B.dylib')
        app = command('RPATH','@executable_path/Frameworks','path')
        ext = command('RPATH','@executable_path/../../Frameworks','path')
        for target, raw in [('ReynardGPT',app+xul+lib+ios), ('Reynard Helper',ext+lib),
                            ('GeckoView',app+command('ID_DYLIB',fw)+xul)]:
            self.assertTrue(n.check_loads(target,raw,{'XUL'},set())['imports'])
        for change in [app+lib, app+xul, ext+xul+lib, app+lib+xul.replace('LOAD_DYLIB','LOAD_WEAK_DYLIB'),
                       app+lib+xul+command('CODE_SIGNATURE','invalid'),
                       app+lib+xul+command('LOAD_DYLIB','@rpath/libmissing.dylib'),
                       app+lib+xul+command('LOAD_DYLIB','/usr/lib/../../unknown'),
                       app+lib+xul+command('RPATH',n.dist.DESKTOP_RPATH,'path')]:
            with self.assertRaises(SystemExit):
                n.check_loads('ReynardGPT',change,{'XUL'},set())

    def test_product_paths_platform_and_foreign_symbols(self):
        # Stub Apple tools and the separately tested load parser. Exercise intel_probe on fixture bytes.
        with tempfile.TemporaryDirectory() as td, patch.object(n.dist,'apple_checks') as apple, \
                patch.object(n,'check_loads',return_value={}), patch.object(n,'read') as read:
            app = Path(td).resolve()/'ReynardGPT.app'
            for target, relative in n.TARGETS.items():
                path = app/relative
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(fixtures.synthetic(kind=6 if target == 'GeckoView' else 2))
            read.return_value = '\n'.join(set.union(*n.IMPORTS.values()))
            result = n.products(app, {'XUL'})
            self.assertEqual(result.keys(), n.TARGETS.keys())
            self.assertEqual(apple.call_count,3)
            read.return_value = ''
            with self.assertRaisesRegex(SystemExit,'missing imports'):
                n.products(app, {'XUL'})
            (app/'ReynardGPT').write_bytes(fixtures.synthetic(kind=2,platform=7))
            with self.assertRaisesRegex(SystemExit,'iOS device'):
                n.products(app, {'XUL'})

    def test_current_cli_and_early_deadline(self):
        cmd = [sys.executable, '-B', 'tools/gecko_ci/native_link.py']
        self.assertIn('No Gecko payload', sp.check_output(cmd+['check'], text=True))
        result = sp.run(cmd+['link','--run','1','--proof-sha256','0'*64,'--xcodegen-zip','absent',
                             '--stop-at','0'], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('17 minutes',result.stderr)
        self.assertNotIn('GPT13_NATIVE_LINK_ONLY', result.stdout)
        if sys.platform.startswith('linux'):
            result = sp.run(result.args[:-1]+['4102444800'], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('original Intel Mac', result.stderr)
            self.assertNotIn('GPT13_NATIVE_LINK_ONLY', result.stdout)

    def test_actual_subprocess_failure_and_disk_stop(self):
        with patch.object(n.shutil, 'disk_usage', return_value=type('Usage', (), {'free': 30*n.d.GIB})):
            with self.assertRaises(sp.CalledProcessError) as failure:
                n.compile_app([sys.executable,'-B','-c','raise SystemExit(73)'])
            self.assertEqual(failure.exception.returncode,73)
        with patch.object(n.shutil, 'disk_usage', return_value=type('Usage', (), {'free': 0})):
            with self.assertRaisesRegex(SystemExit,'disk reserve'):
                n.compile_app([sys.executable,'-B','-c','import signal; signal.pause()'])

    def test_wrong_generator_fails_before_extraction(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'xcodegen.zip'
            path.write_bytes(b'wrong')
            with self.assertRaisesRegex(SystemExit, 'pinned XcodeGen'):
                n.project(Path(td), path, '')


class EngineInput(unittest.TestCase):
    def setUp(self):
        # Synthetic Mach-O load commands only. Do not execute the full driver.
        fixtures.setup_dirs(self)
        fixtures.Dist.init_outputs(self)
        fixtures.Dist.populate(self)
        self.config = self.obj/'dist/include/mozilla-config.h'
        self.config.write_text('#define MOZILLA_VERSION "153.0.4"\n')
        full = n.full
        self.head = 'a'*40
        self.proof = self.root/'full-proof.json'
        inputs = {p.name:n.dist.inspect(p,p.name,fixtures.BUILD_ID)
                  for p in [self.xul,*self.bin.glob('*.dylib')]}
        libs = self.bin/'dependentlibs.list'
        link = dict(images=inputs, xulExports=sorted(n.dist.EXPORTS),
                    gkrust=dict(arm64Objects=1,sha256='b'*64), dependentlibsSHA256=n.sha(libs),
                    xulLinkList=dict(count=120, required=list(n.dist.MARKERS), sha256='c'*64),
                    dependentlibs=self.listed, appReleaseBlockers=[],
                    headers={p.name:n.sha(p) for p in (self.obj/'dist/include/GeckoView').iterdir()})
        report = dict(schema='gpt13-intel-full-v1', repository=n.cfg.REPO, head=self.head, run='234',
                      applicationValidated=False, enginePayloadRetained=False, request=json.loads(full.body()),
                      configuration=full.guard.configuration(full.guard.expected_platform()),
                      build=dict(command=full.COMMAND,minimumObservedFreeBytes=full.RESERVE*n.d.GIB),
                      uikitObjects={k:'a'*64 for k in ['ExternalResponseService.o',*map(str,range(24))]},
                      link=link)
        self.proof.write_text(json.dumps(report))
        self.digest = n.sha(self.proof)

    def test_revalidate_actual_files_and_producer(self):
        _,checked = n.engine(self.digest,self.head,'234')
        self.assertEqual(checked['configSHA256'], n.sha(self.config))
        for args in [('0'*64,self.head,'234'),(self.digest,'b'*40,'234'),(self.digest,self.head,'235')]:
            with self.assertRaises(SystemExit):
                n.engine(*args)
        for p in [self.config, self.bin/'dependentlibs.list', self.obj/'dist/include/GeckoView/IOSBootstrap.h',
                  self.xul, self.bin/'libmozglue.dylib']:
            original = p.read_bytes()
            p.write_bytes(b'changed')
            with self.subTest(file=p.name), self.assertRaises(SystemExit):
                n.engine(self.digest,self.head,'234')
            p.write_bytes(original)
        self.xul.unlink()
        with self.assertRaises(FileNotFoundError):
            n.engine(self.digest,self.head,'234')

    def test_no_inventory_substitution_or_symlink_escape(self):
        generated = self.obj/'mozilla-config.h'
        generated.write_text('#define MOZILLA_VERSION "0.1"')
        with self.assertRaisesRegex(SystemExit,'differs from the generated'):
            n.engine(self.digest,self.head,'234')
        generated.unlink()
        extra = self.bin/'libother.dylib'
        extra.write_bytes(b'fixture')
        with self.assertRaisesRegex(SystemExit, 'inventory'):
            n.engine(self.digest,self.head,'234')
        extra.unlink()
        self.config.unlink()
        self.config.symlink_to(self.proof)
        with self.assertRaisesRegex(SystemExit, 'Outside'):
            n.engine(self.digest,self.head,'234')


if __name__ == '__main__':
    print('Offline tests only. All Apple tool output, generated targets and Mach-O files are fixtures.', flush=True)
    unittest.main()
