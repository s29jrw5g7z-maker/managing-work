"""The wallets COPY follows. The list ships in config/copy_wallets.txt; once
the user adds or removes one from the dashboard, the whole list lives in a
file on the Railway volume (it survives deploys) and that file wins.
Addresses are checked as real Solana public keys; labels are plain text."""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

from .config import CONFIG

MAX_WALLETS = 30
MAX_LABEL = 40
_lock = threading.Lock()


def _parse(text: str) -> list[dict]:
    """'address  # label' per line; '#' lines are comments."""
    out, seen, above = [], set(), ""
    for line in text.splitlines():
        addr, _, label = line.partition("#")
        addr = addr.strip()
        if not addr:
            # the shipped file names a wallet in the comment above it ("# slingoor: +647 SOL ...")
            above = label.split(":", 1)[0].strip() if line.strip().startswith("#") and ":" in label else ""
            continue
        if addr not in seen:
            seen.add(addr)
            out.append({"address": addr, "label": clean_label(label.strip() or above)})
        above = ""
    return out


def entries() -> list[dict]:
    for path in (CONFIG.copy_wallets_user_path, CONFIG.copy_wallets_path):
        p = Path(path)
        if p.exists():
            return _parse(p.read_text())
    return []


def addresses() -> list[str]:
    return [e["address"] for e in entries()]


def valid_address(addr: str) -> bool:
    if not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", addr or ""):
        return False
    from solders.pubkey import Pubkey
    try:
        Pubkey.from_string(addr)
    except ValueError:
        return False
    return True


def clean_label(label: str) -> str:
    return re.sub(r"[\x00-\x1f#]", " ", str(label or "")).strip()[:MAX_LABEL]


def _write(items: list[dict]) -> None:
    p = Path(CONFIG.copy_wallets_user_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Wallets COPY follows, edited from the dashboard. One address per line, '# label' optional."]
    lines += [f"{e['address']}  # {e['label']}" if e["label"] else e["address"] for e in items]
    tmp = p.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n")
    os.replace(tmp, p)


def add(address: str, label: str = "") -> str | None:
    """Adds a wallet; returns an error text for the user, or None."""
    address = (address or "").strip()
    if not valid_address(address):
        return "Geen geldig Solana-adres"
    with _lock:
        items = entries()
        if any(e["address"] == address for e in items):
            return "Deze wallet staat er al in"
        if len(items) >= MAX_WALLETS:
            return f"Maximaal {MAX_WALLETS} wallets"
        items.append({"address": address, "label": clean_label(label)})
        _write(items)
    return None


def remove(address: str) -> bool:
    with _lock:
        items = entries()
        kept = [e for e in items if e["address"] != address]
        if len(kept) == len(items):
            return False
        _write(kept)
    return True
