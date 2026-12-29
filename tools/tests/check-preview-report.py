#!/usr/bin/env python3
"""Validate a copied offline preview report, locally, via UTF-8 stdin.

Usage: python3 -B tools/tests/check-preview-report.py < report.txt
Exit 0 = structurally complete, 8/8; 1 = complete with failed checks;
2 = invalid/incomplete report. This checks consistency, not device provenance.
No report content is echoed: the output contains only fixed messages or check IDs.
"""
import re
import sys

MAX_BYTES = 8192
CHECKS = (
    "U1 组合字符跨页", "T5 空白尾页", "M1 Markdown 样式",
    "H1 静态 HTML 与实体", "H2 残缺 HTML 仅源码", "H3 展开超限仅源码",
    "M5 32 KiB 可阅读", "M6 多 1 字节仅源码",
)
DISCLAIMER = "计时含样本构造、解析、分页及核对。未测文件读取、界面绘制和内存占用。"


class InvalidReport(ValueError):
    pass


def hundredths_ms(line):
    match = re.fullmatch(r"(\d{1,12})[.,\u066B](\d{2}) ms", line)
    if not match:
        raise InvalidReport("invalid timing field")
    return int(match[1]) * 100 + int(match[2])


def validate(raw):
    if len(raw) > MAX_BYTES:
        raise InvalidReport("report exceeds size limit")
    try:
        lines = [line.strip() for line in raw.decode("utf-8-sig").splitlines()
                 if line.strip()]
    except UnicodeDecodeError:
        raise InvalidReport("report is not UTF-8") from None

    if len(lines) != 2 + 2 * len(CHECKS) + 3:
        raise InvalidReport("missing, extra, or incomplete report lines")
    heading = re.fullmatch(r"通过 ([0-8])/8 · 失败 ([0-8])", lines[0])
    if not heading or not lines[1].startswith("合计 "):
        raise InvalidReport("invalid summary")
    total = hundredths_ms(lines[1][len("合计 "):])
    failed = []
    times = []
    for index, expected in enumerate(CHECKS):
        label, duration = lines[2 + 2 * index:4 + 2 * index]
        if label == "失败 · " + expected:
            failed.append(expected[:2])
        elif label != "通过 · " + expected:
            raise InvalidReport("unexpected check label or order")
        times.append(hundredths_ms(duration))
    if int(heading[1]) != len(CHECKS) - len(failed) or int(heading[2]) != len(failed):
        raise InvalidReport("summary does not match check rows")
    # Independently rounded durations and total can differ by up to 0.045 ms.
    if sum(times) > total + 5:
        raise InvalidReport("check durations exceed total beyond rounding")

    fields = lines[-3].rsplit(" · ", 2)
    if len(fields) != 3 or not all(field.strip() for field in fields):
        raise InvalidReport("missing completion/device fields")
    if not re.fullmatch(r"低电量模式[开关] · 热状态(?:正常|略高|较高|严重|未知)", lines[-2]):
        raise InvalidReport("missing battery/thermal fields")
    if lines[-1] != DISCLAIMER:
        raise InvalidReport("missing measurement disclaimer")
    return failed


def main():
    try:
        failed = validate(sys.stdin.buffer.read(MAX_BYTES + 1))
    except InvalidReport as error:
        print("Invalid report:", error, file=sys.stderr)
        return 2
    if failed:
        print("Complete report; failed checks:", ", ".join(failed))
        print("Report consistency only; device provenance and UI unverified.")
        return 1
    print("Complete report; 8/8 checks reported passing.")
    print("Report consistency only; device provenance and UI unverified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
