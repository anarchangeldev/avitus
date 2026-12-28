"""Failed tests of pytest as annotations of GitHub, grouped by their cause: the log needs a login, these do not."""

import re
import sys
from collections import defaultdict
from pathlib import Path

LONGEST = 3800  # GitHub cuts an annotation at 4 KB and shows ten of a step
MOST = 9

lines = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace").splitlines()
causes: dict[str, list[str]] = defaultdict(list)
for line in lines:
    if found := re.match(r"(?:FAILED|ERROR) (\S+?)(?:\[.*?\])?(?: - (.*))?$", line):
        causes[re.sub(r"\d+", "#", found[2] or "?")[:160]].append(f"{found[1]} - {found[2]}")

report = [line for line in lines[-3:] if re.search(r"\d+ (?:passed|failed|error)", line)]
for examples in sorted(causes.values(), key=len, reverse=True):
    report.append(f"{len(examples)}x {examples[0][:330]}")
    others = sorted({example.split(" - ")[0].split("::")[0] for example in examples[1:]})
    if others:
        report.append(f"     {', '.join(others)[:200]}")

parts = [""]
for line in report:
    if len(parts[-1].encode()) + len(line.encode()) > LONGEST:
        parts.append("")
    parts[-1] += line.replace("%", "%25") + "%0A"
for part in parts[:MOST]:
    print(f"::error::{part}")
