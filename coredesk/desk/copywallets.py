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

# One-time swap agreed with the user on 9 Dec 2026 ("Graag"): these wallets'
# transaction lists were full of other people's transactions (flooded), so the
# live watcher never saw them trade. They make way for wallets that visibly
# traded on-chain that day. Applied once to the dashboard list on the volume;
# the marker in its header keeps a wallet the user adds back from being removed.
SWAP_ID = "swap-2026-12-09"
SWAP_OUT = {
    "5YRgrP3mjGzrzirYYN5HAQH19cTYREYwGxW6XRJQUzij",  # slingoor
    "ardinRsN1mNYVeoJWTBsWeYeXvuR9UUDGMsCDKpb6AT",  # trunoest
    "DrJ6SnDXkEsPeGdmSs93v5rwWumv5QMvAGSZjAyWSd5o",  # Iced
    "4vw54BmAogeRV3vPKWyFet5yf8DTLcREzdSzx4rw9Ud9",  # decu
    "4Be9CvxqHW6BYiRAxW9Q3xu1ycTMWaL5z8NX4HR3ha7t",  # Mitch
    "6HJetMbdHBuk3mLUainxAPpBpWzDgYbHGTS2TqDAUSX2",  # LJC
    "ESzv76MdjyiaNikq9trqoP2VxyDSxJKxuhL21vKuUWs5",  # Gebruiker 2
}
SWAP_IN = [
    ("kEFiAX3jo5NmemysQov342TZ9mGh6yp92GDRjhA8XDf", "Snelle trader (9 dec)"),
    ("4x5Uti74CuwoM1wRq3gmuMJ3p5qmGNMEbP428Rgb7zTJ", "Actieve trader (9 dec)"),
    ("dmuXAmcXJcdNuK264vsJQNBpVBPAx4JLujBzBMahJ6C", "Grote koper (9 dec)"),
]

# Additions agreed with the user on 9 Dec 2026 ("Alle 5 nieuwe erbij"): Nansen
# Smart Traders in Solana memecoins with a realized profit over the last 30 days.
# Added once to the dashboard list; old wallets stay.
ADD_ID = "nansen-2026-12-09"
ADD_IN = [
    ("2WuidPmbb6f987fttmFid9EAU9LUT22FysYbWACMRM5C", "Nansen: +$56k, 69% win"),
    ("j6a3udbqH1zg119J3NVeqV1oLu7gGNQVLgtKjgNjx8G", "Nansen: +$25k, 67% win"),
    ("7zijPkZvv9Lh3y63AjcuHEoKXFG4tzVVK182kE9s2gt9", "Nansen: +$29k, 37% win"),
    ("FQpu9hW7C5p7irsXYRDHjtBKFc6ooNWni2TX1S6VHxRz", "Nansen notalon: +$33k"),
    ("GeboaDtSBmkcc9CWLGTPp8p7nrfzZS7kfujPzHSPAdZC", "Nansen: +$27k, 57% win"),
]


# Removal agreed with the user on 10 Dec 2026 ("Ja doe"): 7zij... trades over
# 1000 times a month at a 39% hit rate, most likely a bot itself; copying it
# arrives too late. Removed once; the marker keeps a re-added wallet in place.
DROP_ID = "drop-2026-12-10"
DROP_OUT = {"7zijPkZvv9Lh3y63AjcuHEoKXFG4tzVVK182kE9s2gt9"}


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


def _write(items: list[dict], applied: list[str] | None = None) -> None:
    p = Path(CONFIG.copy_wallets_user_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if applied is None:
        old = p.read_text() if p.exists() else ""
        applied = [i for i in (SWAP_ID, ADD_ID, DROP_ID) if f"applied: {i}" in old] or [SWAP_ID]
    lines = ["# Wallets COPY follows, edited from the dashboard. One address per line, '# label' optional."]
    lines += [f"# applied: {i}" for i in applied]
    lines += [f"{e['address']}  # {e['label']}" if e["label"] else e["address"] for e in items]
    tmp = p.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n")
    os.replace(tmp, p)


def apply_swap() -> bool:
    """Applies SWAP_OUT/SWAP_IN once to the dashboard list; True if it changed."""
    p = Path(CONFIG.copy_wallets_user_path)
    with _lock:
        if not p.exists():
            return False
        text = p.read_text()
        if f"applied: {SWAP_ID}" in text:
            return False
        items = [e for e in _parse(text) if e["address"] not in SWAP_OUT]
        have = {e["address"] for e in items}
        items += [{"address": a, "label": label} for a, label in SWAP_IN if a not in have]
        done = [SWAP_ID] + [i for i in (ADD_ID, DROP_ID) if f"applied: {i}" in text]
        _write(items[:MAX_WALLETS], done)
    return True


def apply_additions() -> int:
    """Adds ADD_IN once to the list (dashboard file, or a copy of the shipped one); returns how many were added."""
    p = Path(CONFIG.copy_wallets_user_path)
    with _lock:
        text = p.read_text() if p.exists() else ""
        if f"applied: {ADD_ID}" in text:
            return 0
        items = entries()
        have = {e["address"] for e in items}
        new = [{"address": a, "label": label} for a, label in ADD_IN if a not in have]
        done = [SWAP_ID, ADD_ID]  # the shipped file already reflects the swap
        if p.exists() and f"applied: {SWAP_ID}" not in text:
            done = [ADD_ID]
        done += [DROP_ID] if f"applied: {DROP_ID}" in text else []
        _write((items + new)[:MAX_WALLETS], done)
    return len(new)


def apply_drops() -> int:
    """Removes DROP_OUT once from the list in use; returns how many were removed."""
    p = Path(CONFIG.copy_wallets_user_path)
    with _lock:
        text = p.read_text() if p.exists() else ""
        if f"applied: {DROP_ID}" in text:
            return 0
        items = entries()
        kept = [e for e in items if e["address"] not in DROP_OUT]
        done = [i for i in (SWAP_ID, ADD_ID) if f"applied: {i}" in text] if p.exists() else [SWAP_ID, ADD_ID]
        _write(kept, done + [DROP_ID])
    return len(items) - len(kept)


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
