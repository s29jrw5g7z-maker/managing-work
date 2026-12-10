"""Leaked-key scan for coredesk (GitHub Actions and by hand): looks through every
tracked file under coredesk/ for things that look like a real key. Prints only the
file, line and kind of key, never the matched text. Exit 1 on a hit.

Run from the repo root or coredesk/: python coredesk/tools/secret_scan.py"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

PATTERNS = {
    "Helius-key": re.compile(r"api-key=([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"),
    "Anthropic-key": re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"),
    "Alchemy-key": re.compile(r"alchemy\.com/v2/([A-Za-z0-9_-]{20,})"),
    "GitHub-token": re.compile(r"\b(?:ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40,})"),
    "Solana-keypair-array": re.compile(r"\[\s*\d{1,3}(?:\s*,\s*\d{1,3}){63}\s*\]"),
    "SOLANA_PRIVATE_KEY-value": re.compile(r"SOLANA_PRIVATE_KEY\s*[=:]\s*['\"]?[1-9A-HJ-NP-Za-km-z]{60,}"),
}
# Obvious test placeholders are allowed (tests use them to prove keys are masked).
PLACEHOLDER = re.compile(r"^(?:0{8}-1{4}-2{4}-3{4}-4{12}|[0-]+|SECRETKEY\w*|x+)$", re.I)


def tracked_files(root: Path) -> list[Path]:
    out = subprocess.run(["git", "ls-files", "-z", "--", "coredesk"], cwd=root, capture_output=True, check=True)
    return [root / p for p in out.stdout.decode().split("\0") if p]


def scan(root: Path) -> list[str]:
    hits = []
    for path in tracked_files(root):
        if path.suffix in (".png", ".jpg", ".jpeg", ".gif", ".ico", ".db", ".pyc"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for kind, pat in PATTERNS.items():
                for m in pat.finditer(line):
                    value = m.group(1) if m.groups() else m.group(0)
                    if not PLACEHOLDER.match(value):
                        hits.append(f"{path.relative_to(root)}:{n}: mogelijk {kind}")
    return hits


def main() -> int:
    root = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                               check=True).stdout.strip())
    hits = scan(root)
    for h in hits:
        print(h)
    print(f"secret scan: {len(hits)} verdachte regel(s)")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
