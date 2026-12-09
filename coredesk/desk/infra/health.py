"""Which external data sources answered lately. Every fetcher that feeds an agent
or the guard reports here, so a failing API shows up on the dashboard
("Koppelingen") and in the logs instead of silently turning into "0%" or an
abstain nobody can explain (2026-12-09 audit). Error text never contains a URL:
callers pass the source's own sanitised message (RPCError, HeliusError)."""
from __future__ import annotations

import logging
import threading
import time

logger = logging.getLogger("desk.health")

WINDOW = 600.0            # counts cover the last 10 minutes
LOG_EVERY = 300.0         # one warning per source per 5 minutes while it keeps failing

_lock = threading.Lock()
_state: dict[str, dict] = {}


def _entry(name: str) -> dict:
    return _state.setdefault(name, {"ok": [], "fail": [], "last_ok": None, "last_fail": None,
                                    "last_error": "", "logged": 0.0})


def _trim(lst: list, now: float) -> None:
    while lst and now - lst[0] > WINDOW:
        lst.pop(0)


def ok(name: str) -> None:
    now = time.time()
    with _lock:
        e = _entry(name)
        e["ok"].append(now)
        e["last_ok"] = now
        _trim(e["ok"], now)


def fail(name: str, error: str) -> None:
    now = time.time()
    with _lock:
        e = _entry(name)
        e["fail"].append(now)
        e["last_fail"] = now
        e["last_error"] = str(error)[:160]
        _trim(e["fail"], now)
        n_fail, n_ok = len(e["fail"]), len(e["ok"])
        should_log = now - e["logged"] >= LOG_EVERY
        if should_log:
            e["logged"] = now
    if should_log:
        logger.warning("data source %s failing: %d errors, %d ok in 10 min; last: %s", name, n_fail, n_ok, error)


def view(now: float | None = None) -> list[dict]:
    """[{name, ok_n, fail_n, last_error, healthy}] for the last 10 minutes."""
    now = time.time() if now is None else now
    out = []
    with _lock:
        for name, e in sorted(_state.items()):
            _trim(e["ok"], now)
            _trim(e["fail"], now)
            n_ok, n_fail = len(e["ok"]), len(e["fail"])
            healthy = n_fail == 0 or (e["last_ok"] or 0) > (e["last_fail"] or 0)
            out.append({"name": name, "ok_n": n_ok, "fail_n": n_fail, "healthy": healthy,
                        "last_error": e["last_error"] if n_fail else ""})
    return out


def reset() -> None:
    with _lock:
        _state.clear()
