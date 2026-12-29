"""Synthetic CLI tests for report consistency, not device acceptance."""
from pathlib import Path
import subprocess
import sys

checker = Path(__file__).resolve().parents[1] / 'tools/tests/check-preview-report.py'
checks = ['U1 组合字符跨页', 'T5 空白尾页', 'M1 Markdown 样式',
          'H1 静态 HTML 与实体', 'H2 残缺 HTML 仅源码', 'H3 展开超限仅源码',
          'M5 32 KiB 可阅读', 'M6 多 1 字节仅源码']
lines = ['通过 8/8 · 失败 0', '合计 8.00 ms']
for check in checks:
    lines.extend(['通过 · ' + check, '1.00 ms'])
lines += ['SYNTHETIC TIME · SYNTHETIC DEVICE · SYNTHETIC OS',
          '低电量模式关 · 热状态正常',
          '计时含样本构造、解析、分页及核对。未测文件读取、界面绘制和内存占用。']
ok = '\n\n'.join(lines)
failure = ok.replace('通过 8/8 · 失败 0', '通过 7/8 · 失败 1').replace('通过 · H1', '失败 · H1')
cases = [
    ('valid report', ok.encode(), 0),
    ('UTF-8 BOM', bytes([239, 187, 191]) + ok.encode(), 0),
    ('localized date', ok.replace('SYNTHETIC TIME', '29 décembre 2026 à 08:20:00').encode(), 0),
    ('localized decimal comma', ok.replace('8.00 ms', '8,00 ms').replace('1.00 ms', '1,00 ms').encode(), 0),
    ('Arabic decimal digits', ok.replace('8.00 ms', '٨٫٠٠ ms').replace('1.00 ms', '١٫٠٠ ms').encode(), 0),
    ('localized date with middle dot', ok.replace('SYNTHETIC TIME', '2026 · 12 · 29 08:20:00').encode(), 0),
    ('mixed failure', failure.encode(), 1),
    ('CRLF with blanks', ok.replace('\n', '\r\n').encode(), 0),
    ('rounding tolerated', ok.replace('合计 8.00', '合计 7.96').encode(), 0),
    ('bad timing total', ok.replace('合计 8.00', '合计 7.94').encode(), 2),
    ('bad count', ok.replace('通过 8/8', '通过 7/8').encode(), 2),
    ('status mismatch', ok.replace('通过 · H1', '失败 · H1').encode(), 2),
    ('duplicate ID', ok.replace('T5 空白尾页', 'U1 组合字符跨页').encode(), 2),
    ('swapped rows', ok.replace('U1 组合字符跨页', 'TMP').replace('T5 空白尾页', 'U1 组合字符跨页').replace('TMP', 'T5 空白尾页').encode(), 2),
    ('truncated footer', '\n'.join(lines[:-1]).encode(), 2),
    ('summary only', '\n'.join(lines[:-3]).encode(), 2),
    ('malformed duration', ok.replace('1.00 ms', 'NaN ms', 1).encode(), 2),
    ('negative duration', ok.replace('1.00 ms', '-1.00 ms', 1).encode(), 2),
    ('missing metadata', ok.replace('SYNTHETIC DEVICE · SYNTHETIC OS', '').encode(), 2),
    ('extra content', (ok + '\nPRIVATE-MARKER').encode(), 2),
    ('invalid UTF-8', b'\xff', 2),
    ('oversize', b'x' * 8193, 2),
    ('running placeholder', '正在检查内置样本…'.encode(), 2),
]
for name, payload, expect in cases:
    result = subprocess.run([sys.executable, '-B', str(checker)], input=payload, capture_output=True)
    assert result.returncode == expect, (name, result.returncode, result.stdout, result.stderr)
    assert b'PRIVATE-MARKER' not in result.stdout + result.stderr
    assert b'SYNTHETIC' not in result.stdout + result.stderr
    if expect == 1:
        assert b'H1' in result.stdout
    if expect == 0:
        assert b'provenance' in result.stdout
    print('PASS', name, 'exit', result.returncode)
print(f'{len(cases)}/{len(cases)} synthetic CLI cases passed')

# Exercise all combinations of the eight diagnostic checks through the actual CLI.
# A failing report must not be mistaken for success or hide later failed checks.
for mask in range(1 << len(checks)):
    failed = [check[:2] for i, check in enumerate(checks) if mask & (1 << i)]
    report_lines = [f"通过 {len(checks)-len(failed)}/8 · 失败 {len(failed)}", "合计 8.00 ms"]
    for check in checks:
        report_lines.extend([("失败 · " if check[:2] in failed else "通过 · ") + check, "1.00 ms"])
    report_lines += lines[-3:]
    result = subprocess.run([sys.executable, '-B', str(checker)],
                            input="\n".join(report_lines).encode(), capture_output=True)
    assert result.returncode == (1 if failed else 0), (mask, result.returncode)
    assert not result.stderr, (mask, result.stderr)
    first = result.stdout.decode().splitlines()[0]
    expected = ("Complete report; failed checks: " + ", ".join(failed) if failed
                else "Complete report; 8/8 checks reported passing.")
    assert first == expected, (mask, first, expected)
    assert b'SYNTHETIC' not in result.stdout
print(f"{1 << len(checks)}/{1 << len(checks)} complete report status combinations passed")
