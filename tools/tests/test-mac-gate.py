"""Linux contract tests only. No Swift compiler or network."""
from pathlib import Path
import os
import runpy
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT/'tools/tests'
project = runpy.run_path(str(TOOLS/'mac-project.py'))


class GateTests(unittest.TestCase):
    def test_workflow(self):
        wf = yaml.safe_load((ROOT/'.github/workflows/macos-validation.yml').read_text())
        self.assertEqual(wf['on']['push']['branches'], ['validation/ios15'])
        job = wf['jobs']['swift']
        self.assertEqual(job['runs-on'], 'macos-15-intel')
        self.assertEqual(job['timeout-minutes'],10)
        checkout, gate, native = job['steps']
        self.assertIs(checkout['with']['submodules'],False)
        self.assertIs(checkout['with']['persist-credentials'],False)
        self.assertEqual(checkout['with']['sparse-checkout'].splitlines(), [
            'browser', 'tests', 'tools/tests', 'patches/widget/uikit', 'patches/toolkit/xre'])
        for path in ('browser/**', 'engine/firefox', 'patches/widget/uikit/**',
                     'patches/toolkit/xre/**', 'tests/**'):
            self.assertIn(path, wf['on']['push']['paths'])
        self.assertEqual(native['run'].splitlines(), [
            'set -euo pipefail', 'python3 -B tests/check-gecko-delegates.py',
            'python3 -B tests/typecheck-native-app.py --fetch'])
        self.assertEqual(gate['run'],'bash tools/tests/validate-macos.sh .')
        self.assertNotIn('.github/gecko-ci-request.json', wf['on']['push']['paths'])

    def test_membership(self):
        root = ROOT/'browser/ReynardGPT'
        app = [s.name for s in root.rglob('*.swift')]
        objects = {}
        for name, files in [('ReynardGPT',app),('GeckoView',['ExtensionBridge.mm']),
                            ('Reynard Helper',['main.m','Helper.swift'])]:
            objects[name] = dict(isa='PBXNativeTarget',name=name,buildPhases=[name+'-phase','script'])
            objects[name+'-phase'] = dict(isa='PBXSourcesBuildPhase',files=files)
            objects['script'] = dict(isa='PBXShellScriptBuildPhase',shellScript='AddGecko.sh')
            for f in files:
                objects[f] = dict(isa='PBXBuildFile',fileRef=f+'-ref')
                objects[f+'-ref'] = dict(isa='PBXFileReference',path=f)
        verify = project['verify_sources']
        verify(objects,root)
        app.remove('GPTHTMLPreview.swift')
        with self.assertRaisesRegex(SystemExit,'GPTHTMLPreview'):
            verify(objects,root)
        app.extend(['GPTHTMLPreview.swift']*2)
        with self.assertRaisesRegex(SystemExit,'GPTHTMLPreview'):
            verify(objects,root)

    def test_shell_entry(self):
        with tempfile.TemporaryDirectory(prefix='mac gate ') as temp:
            base = Path(temp)
            log = base/'log'
            def stub(name,body):
                p = base/name
                p.write_text('#!/bin/bash\nset -eu\necho "$0 $*" >> "$LOG"\n'+body)
                p.chmod(0o700)
            stub('xcodebuild','printf "Xcode 16.4\\nBuild version 16F6\\n"')
            stub('xcrun',r"""
case "$*" in
 *--show-sdk-path) echo "$TMPDIR" ;;
 *--show-sdk-version) echo "$VERSION" ;;
 *-typecheck*) if [[ "$*" == *"$FAIL_TARGET"* ]]; then exit 37; fi ;;
 *-o\ *)
    printf '#!/bin/sh\nexit 0\n' > "${!#}"
    chmod +x "${!#}" ;;
esac
""")
            # Do not let any project test reach real networking or an SDK.
            stub('python3','exit 46')
            def invoke(version='18.5',target='never'):
                log.write_text('')
                p = subprocess.run(['bash','tools/tests/validate-macos.sh','.'], cwd=ROOT,
                    env=dict(os.environ,PATH=temp+':/usr/bin:/bin',LOG=str(log),TMPDIR=temp,
                             FAIL_TARGET=target,VERSION=version),text=True,capture_output=True)
                self.assertNotIn('XcodeGen settings passed',p.stdout)
                self.assertFalse(list(base.glob('swift-check.*')))
                return p.returncode,log.read_text()
            rc,logdata = invoke('17.0')
            self.assertEqual(rc,69)
            self.assertNotIn('-typecheck',logdata)
            rc,logdata = invoke(target='ios15.0')
            self.assertEqual(rc,37)
            self.assertNotIn('ios13.0',logdata)
            rc,logdata = invoke(target='ios13.0')
            self.assertEqual(rc,37)
            self.assertNotIn('mac-project.py',logdata)
            rc,logdata = invoke()
            self.assertEqual(rc,46)
            self.assertIn('mac-project.py',logdata)
            self.assertIn('GPTBrowserViewController.swift',logdata)
            checks = [line for line in logdata.splitlines() if '-typecheck' in line]
            self.assertEqual(len(checks),2)
            for s,version in zip(checks,['15.0','13.0']):
                self.assertIn('-target arm64-apple-ios'+version,s)
                for swift in ['GPTHTMLPreview','GPTMarkdownPreview','GPTTextPreview','GPTTextViewController']:
                    self.assertIn(swift+'.swift',s)

if __name__ == '__main__':
    unittest.main(verbosity=2)
