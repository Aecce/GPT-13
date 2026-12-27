"""Active downstream engine input. Keep the upstream patchset and old proof immutable."""
from pathlib import Path

import driver as d
import intel_configure as cfg
from driver import ROOT, fingerprint, read, require, run, sha

SOURCE = 'widget/uikit/ExternalResponseService.mm'
OVERLAY = 'tools/gecko_ci/guard/ExternalResponseService.mm.diff'
OVERLAY_SHA = 'c76a94ad9a80e5b37ceef7acad317f308a36726e9864132d953cb5adb256cf70'
UPSTREAM = 'b005b279ef7b626f2833617574cd7bbbb4ee9781'
BLOB = '643275f13265d2eaccdc1a58e6295409b3dbceaa'
SOURCE_SHA = 'e177ce6ad19cc0a8ee60389ad970fae31e10982fc95c388e8d62941cf418a5c2'
PATCHSET = 'cd10c65b642f402132d94fcb66d083ddf8b789a5a387e82846a82bf6c9850670'
TREE = '0c3b3e4793e27b32763c438496a87b51d02884ce'


def manifest(upstream):
    # Hash the 314 unmodified upstream patch files by their canonical paths,
    # then the single downstream delta. Normalization stays in a scratch dir.
    path = ROOT / OVERLAY
    require(path.is_file() and path.resolve() == path and sha(path) == OVERLAY_SHA
            and not read('git', 'status', '--porcelain', '--untracked-files=all',
                         '--', str(Path(OVERLAY).parent))
            and read('git', 'ls-files', '--stage', '--', OVERLAY)
            == '100644 '+read('git', 'hash-object', '--no-filters', OVERLAY)+' 0\t'+OVERLAY,
            'Missing, dirty or substituted downstream capture guard')
    entries = {**upstream, OVERLAY: OVERLAY_SHA}
    require(len(upstream) == 314 and len(entries) == 315 and fingerprint(entries) == PATCHSET,
            'Unexpected active Firefox patch manifest')
    require(read('git', 'apply', '--numstat', '--', OVERLAY).split('\t')[2:] == [SOURCE],
            'Unexpected guard target')
    return entries


def verify(ff):
    cfg.check_tree(ff, TREE)
    target = ff / SOURCE
    require(read('git', 'rev-parse', 'HEAD', cwd=ff) == d.REV
            and read('git', 'rev-parse', ':'+SOURCE, cwd=ff) == BLOB
            and target.is_file() and target.resolve() == target and sha(target) == SOURCE_SHA
            and not read('git', 'ls-files', '-u', cwd=ff)
            and not read('git', 'ls-files', '--others', '--exclude-standard', cwd=ff),
            'Unverified Firefox revision, capture source or extra files')


def apply_overlay(ff):
    cfg.check_tree(ff, cfg.PATCHED)
    delta = ROOT / OVERLAY
    require(read('git', 'rev-parse', 'HEAD', cwd=ff) == d.REV
            and read('git', 'rev-parse', ':'+SOURCE, cwd=ff) == UPSTREAM
            and delta.resolve() == delta and sha(delta) == OVERLAY_SHA,
            'Wrong upstream capture, revision or downstream patch')
    args = ['--index', '--whitespace=error-all', '--', delta]
    run('git', 'apply', '--check', *args, cwd=ff)
    run('git', 'apply', *args, cwd=ff)
    verify(ff)
    require(read('git', 'diff', '--cached', '--no-renames', '--name-status',
                 cfg.PATCHED, '--', cwd=ff) == 'M\t'+SOURCE,
            'The downstream guard must change exactly one existing source')
    print('Verified active engine:', TREE, 'patch manifest:', PATCHSET, 'source:', SOURCE_SHA)


def apply_local(ff, temporary):
    require(read('git', 'rev-parse', 'HEAD', cwd=ff) == d.REV, 'incorrect source revision')
    upstream = {p.relative_to(ROOT).as_posix(): sha(p)
                for p in (ROOT/'patches').rglob('*.patch') if p.is_file() and p.resolve() == p}
    manifest(upstream)
    cfg.apply_checked(ff, d.prepare_patches(temporary))
    apply_overlay(ff)
