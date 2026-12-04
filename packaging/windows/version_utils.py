"""Version helpers shared by the Windows build script and PyInstaller spec.

A PEP 440 version such as ``0.4.0rc1`` must become a numeric four-part Windows
resource version (``0.4.0.0``), while the full string stays in ProductVersion.
Keeping this in one small module means the build script and the spec cannot
disagree, and it can be unit-tested on any platform.

Usage: python packaging/windows/version_utils.py 0.4.0rc1
"""

from __future__ import annotations

import re
import sys


def numeric_version(value: str) -> str:
    numbers: list[int] = []
    for part in value.replace("-", ".").split("."):
        match = re.match(r"\d+", part)
        if not match:
            break
        numbers.append(int(match.group(0)))
        if len(numbers) == 4:
            break
    while len(numbers) < 4:
        numbers.append(0)
    return ".".join(str(number) for number in numbers[:4])


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: version_utils.py <version>", file=sys.stderr)
        return 2
    print(numeric_version(argv[1]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
