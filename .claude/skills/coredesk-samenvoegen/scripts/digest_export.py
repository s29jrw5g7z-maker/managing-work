"""Digest of a claude.ai data export: the user's own messages and the project
instructions that mention a keyword, with anything that looks like a secret removed.

Usage: python3 digest_export.py <export.zip | export-folder> [--keywords a,b,c] [--max-chars 400]
Tolerant of format changes: it walks the JSON instead of relying on one schema."""
import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

SECRET_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"(api[-_]?key=)[^&\s\"']+", re.I),
    re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{80,90}\b"),      # Solana private key (base58, ~88 chars)
    re.compile(r"\[(\s*\d{1,3}\s*,){63}\s*\d{1,3}\s*\]"),  # 64-byte keypair as a JSON array
    re.compile(r"\b[0-9a-fA-F]{40,}\b"),
]


def redact(text: str) -> str:
    for p in SECRET_PATTERNS:
        text = p.sub(lambda m: (m.group(1) if p.groups else "") + "[weggehaald]", text)
    return text


def load(src: Path) -> dict:
    out = {}
    if src.suffix == ".zip":
        with zipfile.ZipFile(src) as z:
            for n in z.namelist():
                if n.endswith((".json",)):
                    out[Path(n).name] = json.loads(z.read(n))
    else:
        for f in src.glob("*.json"):
            out[f.name] = json.loads(f.read_text(encoding="utf-8"))
    return out


def text_of(msg: dict) -> str:
    if isinstance(msg.get("text"), str) and msg["text"].strip():
        return msg["text"]
    parts = [c.get("text", "") for c in msg.get("content") or [] if isinstance(c, dict)]
    return "\n".join(p for p in parts if p)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--keywords", default="coredesk,sniper,railway,wallet,helius,trade")
    ap.add_argument("--max-chars", type=int, default=400)
    a = ap.parse_args()
    kws = [k.strip().lower() for k in a.keywords.split(",") if k.strip()]
    data = load(Path(a.src))
    hit = lambda s: any(k in s.lower() for k in kws)

    convs = data.get("conversations.json") or []
    print(f"# Export: {len(convs)} gesprekken, trefwoorden: {', '.join(kws)}\n")
    for c in sorted(convs, key=lambda c: c.get("created_at") or ""):
        msgs = c.get("chat_messages") or []
        whole = (c.get("name") or "") + " " + " ".join(text_of(m) for m in msgs)
        if not hit(whole):
            continue
        print(f"## {c.get('name') or '(zonder titel)'} ({(c.get('created_at') or '')[:16]})")
        for m in msgs:
            if m.get("sender") != "human":
                continue
            t = redact(text_of(m)).strip().replace("\n", " ")
            if t:
                print(f"- {(m.get('created_at') or '')[:16]} {t[:a.max_chars]}")
        print()

    projects = data.get("projects.json") or []
    for p in projects:
        blob = json.dumps(p, ensure_ascii=False)
        if not hit(blob):
            continue
        print(f"## Project: {p.get('name')}")
        if p.get("description"):
            print(f"- beschrijving: {redact(p['description'])[:a.max_chars]}")
        if p.get("prompt_template"):
            print(f"- instructies: {redact(p['prompt_template']).replace(chr(10), ' ')[:a.max_chars * 3]}")
        for d in p.get("docs") or []:
            print(f"- bestand: {d.get('filename')}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
