"""'Klaar voor live?' on the dashboard (2026-12-10, user: "een bericht of de
bot/agents weer live aan kunnen en wanneer het veilig is om nog wat geld er op
te zetten"). Read-only: it never changes a setting, it only adds up what the
dashboard already knows. Fail closed: an unknown value counts as not ready.

"Veilig om bij te storten" means only that the bot can use a deposit right
away (own RPC answers, data sources work, no brake is on). It is never advice
that a deposit is wise: memecoins can go to zero."""
from __future__ import annotations

from urllib.parse import urlparse

from .config import CONFIG

PUBLIC_RPC_HOSTS = {"api.mainnet-beta.solana.com"}


def _check(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail}


def readiness(*, live: bool, free_sol: float | None, next_buy: float | None, wallet_value: float | None,
              health_rows: list[dict], sniper_status: str | None, kill: str | None, paused: bool,
              goal_hit: bool, floor_hit: bool, main_rpc: dict | None = None) -> dict:
    """main_rpc: the first row of rpc.health_rows(), the main RPC's own answers. Its state counts
    too (2026-12-11: Helius answered 429 to everything while this said "ok", because the reads
    went through the reserves and every data source looked healthy)."""
    host = urlparse(CONFIG.solana_rpc_url or "").hostname or ""
    rpc_rows = [h for h in health_rows if "RPC" in h["name"] or "Helius" in h["name"]]
    rpc_bad = [h for h in rpc_rows if not h.get("healthy")]
    if main_rpc and main_rpc.get("state") in ("fout", "oud"):
        rpc_bad = [{"name": "hoofd-RPC", "last_error": "geeft 429 of fouten; de bot leest via de gratis "
                    "reserves, de houderscheck wacht op een nieuwe key in SOLANA_RPC_URL"}] + rpc_bad
    other_bad = [h for h in health_rows if not h.get("healthy") and h not in rpc_rows]

    tech = [
        _check("Eigen RPC", host not in PUBLIC_RPC_HOSTS and not rpc_bad,
               "publieke RPC: zet je eigen RPC-link (bv. Alchemy of QuickNode) in Railway (SOLANA_RPC_URL)" if host in PUBLIC_RPC_HOSTS
               else (f"{rpc_bad[0]['name']}: {rpc_bad[0].get('last_error') or 'fouten'}" if rpc_bad
                     else "antwoordt")),
        _check("Databronnen", not other_bad,
               "alles antwoordt" if not other_bad else ", ".join(h["name"] for h in other_bad[:3]) + " geven fouten"),
        _check("Sniper", (not CONFIG.fastclimb) or sniper_status == "RUNNING",
               "staat uit" if not CONFIG.fastclimb else ("draait" if sniper_status == "RUNNING"
                                                          else f"draait niet ({sniper_status or 'onbekend'})")),
        _check("Geen rem", not (kill or paused or goal_hit or floor_hit),
               kill or ("gepauzeerd" if paused else ("doel gehaald, gepauzeerd" if goal_hit
                        else ("vloer geraakt, gepauzeerd" if floor_hit else "geen rem actief")))),
        _check("Live handelen aan", live, "LIVE" if live else "papier"),
    ]
    tech_ok = all(c["ok"] for c in tech)
    money_ok = free_sol is not None and bool(next_buy) and free_sol >= next_buy
    from .status import floor_spent  # a floor already hit (pause lifted) no longer guards anything
    floor_room = (None if wallet_value is None or CONFIG.floor_stop_sol <= 0 or floor_spent()
                  else wallet_value - CONFIG.floor_stop_sol)
    money = _check("Genoeg SOL voor een trade", money_ok,
                   "saldo onbekend" if free_sol is None else
                   f"{free_sol:.3f} SOL vrij, een trade vraagt {next_buy:.3f}" if next_buy else
                   f"{free_sol:.3f} SOL vrij: te weinig voor een trade")
    checks = tech + [money]
    if tech_ok and money_ok:
        verdict, short = "klaar", "Bot en agents kunnen live handelen"
    elif tech_ok:
        verdict, short = "geld", "Techniek werkt: de bot wacht alleen nog op SOL"
    else:
        first = next(c for c in tech if not c["ok"])
        verdict, short = "nee", f"Nog niet klaar: {first['name']} ({first['detail']})"
    if tech_ok:
        deposit = "Bijstorten kan nu: de bot gebruikt het meteen. Of het verstandig is, is jouw keuze (memecoins kunnen naar nul)."
    else:
        deposit = "Nog niet bijstorten: eerst moet de techniek werken, anders blijft het geld stil staan."
    if floor_room is not None and floor_room < (next_buy or 0.16):
        where = f"{floor_room:.3f} SOL boven" if floor_room >= 0 else f"{-floor_room:.3f} SOL onder"
        deposit += f" Let op: de wallet staat {where} de vloer van {CONFIG.floor_stop_sol:.2f} SOL."
    return {"verdict": verdict, "short": short, "deposit": deposit, "deposit_ok": tech_ok, "checks": checks}
