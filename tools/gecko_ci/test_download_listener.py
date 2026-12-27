#!/usr/bin/env python3
"""Run real listener methods on synthetic POSIX files. Gecko/JS are test doubles."""
from pathlib import Path
import os
import re
import subprocess as sp
import tempfile
import download_source as source


def snippet(text):
    def block(start, end):
        i = text.index(start)
        return text[i:text.index(end, i)]

    executable = re.sub(r'//[^\n]*|/\*.*?\*/', '', text, flags=re.S)
    if re.search(r'\b(?:unlink(?:at)?|remove|Remove|rename(?:at)?|truncate|ftruncate|'
                 r'CreateUnique|O_TRUNC|PR_TRUNCATE)\s*(?:\(|\b)', executable):
        raise SystemExit('Do not remove, rename, truncate or reopen captures by name')
    return (
        block('bool MatchesCapturedResponse(', 'class ExternalResponseListener final')
        + 'struct ExternalResponseListener {\n'
        + block('  enum class DecisionType', ' private:')
        + block('  enum class CaptureState', '  nsresult DispatchExternalResponse(')
        + block('  nsCOMPtr<nsIFile> mCapturedResponseFile;', '\n};')
        + '\n#include "callbacks.inc"\n};\n'
        + block('NS_IMETHODIMP ExternalResponseListener::OnStartRequest(',
                'NS_IMETHODIMP ExternalResponseListener::GetInterface(')
        + block('bool ExternalResponseListener::HasCurrentCapture()',
                'nsresult ExternalResponseListener::DispatchProgress('))


def main():
    here = Path(__file__).resolve().parent
    root = here.parents[1]
    with tempfile.TemporaryDirectory(prefix='guard-test-') as tmp:
        work = Path(tmp)
        sp.run(['git', 'init', '-q'], cwd=work, check=True)
        for patch in (root/'patches'/(source.SOURCE+'.patch'), root/source.OVERLAY):
            sp.run(['git', 'apply', '--index', '--whitespace=error-all', str(patch)],
                   cwd=work, check=True)
        mm = work / source.SOURCE
        if source.sha(mm) != source.SOURCE_SHA:
            raise SystemExit('Unreviewed capture source')
        print('Testing real C++ listener methods from', source.SOURCE_SHA, flush=True)
        (work/'methods.inc').write_text(snippet(mm.read_text()))
        unit = here/'guard/listener.cpp'
        flags = ['-std=c++20', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                 '-I', tmp, '-I', str(unit.parent)]
        if os.environ.get('GUARD_SANITIZE') == '1':
            flags += ['-fsanitize=address,undefined', '-fno-omit-frame-pointer']
        sp.run([os.environ.get('CXX', 'c++'), *flags, str(unit), '-o', str(work/'listener')],
               cwd=work, check=True, timeout=60)
        sp.run([str(work/'listener')], cwd=work, check=True, timeout=30)


if __name__ == '__main__':
    main()
