"""Inspect a newly generated project without invoking build phases or signing."""
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory

URL = 'https://github.com/yonaskolb/XcodeGen/releases/download/2.49.1/xcodegen.zip'
DIGEST = '85a9fc411a8d0c1679093b9cd56f6cc4d6b360758eb8a0819cc730e10730f63b'
ROOT = Path(__file__).resolve().parents[2]


def run(*args):
    print('+', shlex.join(map(str, args)), flush=True)
    return subprocess.check_output(args, text=True, timeout=90).strip()


def require(condition, error):
    if not condition:
        raise SystemExit(error)


def verify_sources(objects, source_root):
    targets = {v['name']: v for v in objects.values() if v['isa'] == 'PBXNativeTarget'}
    for name, expected in {
        'ReynardGPT': {p.name for p in source_root.rglob('*.swift')} |
                      {'GPTTextViewController.swift', 'GPTHTMLPreview.swift',
                       'GPTMarkdownPreview.swift', 'GPTTextPreview.swift', 'main.swift'},
        'Reynard Helper': {'main.m', 'Helper.swift'},
        'GeckoView': {'ExtensionBridge.mm'},
    }.items():
        require(name in targets, 'Missing target '+name)
        phases = [objects[ref] for ref in targets[name]['buildPhases']]
        sources = [Path(objects[objects[f]['fileRef']]['path']).name
                   for phase in phases if phase['isa']=='PBXSourcesBuildPhase' for f in phase['files']]
        for filename in sorted(expected):
            require(sources.count(filename)==1, f'{name} missing or duplicate {filename}')
        if name=='ReynardGPT':
            require(any('AddGecko.sh' in p.get('shellScript','') for p in phases),
                    'Missing runtime copy phase')
        print(f'{name} has {len(sources)} source entries')


def main():
    with TemporaryDirectory(prefix='gpt13-project-') as td:
        base = Path(td)
        require(shutil.disk_usage(base).free >= 512*1024**2, 'Need 512 MiB free for project checks')
        archive = base/'xcodegen.zip'
        run('curl','-fsSL','--proto','=https','--max-time','60','--max-filesize','10000000',
            '-o',archive,URL)
        require(hashlib.sha256(archive.read_bytes()).hexdigest()==DIGEST,'XcodeGen checksum mismatch')
        run('ditto','-x','-k',archive,base/'gen')
        gen = base/'gen/xcodegen/bin/xcodegen'
        require('2.49.1' in run(gen,'version'), 'XcodeGen version mismatch')
        browser = base/'browser'
        shutil.copytree(ROOT/'browser',browser,ignore=shutil.ignore_patterns('*.xcodeproj','*.xcworkspace'))
        shutil.copytree(ROOT/'tests',base/'tests')
        run(gen,'generate','--spec',browser/'project-reynardgpt.yml','--project',browser)
        project = browser/'ReynardGPT.xcodeproj'
        obj = json.loads(run('plutil','-convert','json','-o','-',project/'project.pbxproj'))['objects']
        verify_sources(obj, browser/'ReynardGPT')
        for name in ('ReynardGPT','GeckoView','Reynard Helper'):
            settings = run('xcodebuild','-project',project,'-target',name,'-configuration','Release',
                           '-sdk','iphoneos','-showBuildSettings')
            for key, value in [('ARCHS','arm64'), ('IPHONEOS_DEPLOYMENT_TARGET','13.0'),
                               ('PLATFORM_NAME','iphoneos')]:
                require(re.search(r'(?m)^\s*'+key+' = '+re.escape(value)+r'\s*$',settings),
                        f'{name}: expected {key} = {value}')
        print('XcodeGen 2.49.1 and Release project checks passed')


if __name__ == '__main__':
    main()
