"""Second RPC (SOLANA_RPC_URL_2): reads the first RPC cannot answer (rate
limit, 5xx, dropped connection) go to the second; writes never do; errors
never carry a URL (a Helius URL holds the API key)."""
import asyncio
import dataclasses

import httpx

from desk import rpc
from desk.config import PUBLIC_RPC, fallback_rpc_url, normalize_rpc_url

KEY1 = "00000000-1111-2222-3333-444444444444"
FIRST = f"https://mainnet.helius-rpc.com/?api-key={KEY1}"
SECOND = "https://solana-mainnet.g.alchemy.com/v2/SECRETKEY2"


def _setup(monkeypatch, second=SECOND):
    monkeypatch.setattr(rpc, "RATE_LIMIT_WAITS", (0, 0))
    monkeypatch.setattr(rpc, "CONFIG", dataclasses.replace(rpc.CONFIG, solana_rpc_url=FIRST, solana_rpc_url_2=second))
    rpc.FALLBACK_USED["n"] = 0


def _run(handler, method="getSlot"):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await rpc._rpc(client, method, [])
    return asyncio.run(go())


def test_config_defaults():
    assert fallback_rpc_url(FIRST, None) == PUBLIC_RPC                 # free public RPC as second by default
    assert fallback_rpc_url(PUBLIC_RPC, None) == ""                    # never the same one twice
    assert fallback_rpc_url(FIRST, "off") == ""
    assert fallback_rpc_url(FIRST, f" '{SECOND}' ") == SECOND
    assert fallback_rpc_url(FIRST, KEY1) == ""                         # same Helius key as the first
    assert normalize_rpc_url(f"SOLANA_RPC_URL_2={SECOND}") == SECOND


def test_rate_limited_read_goes_to_second(monkeypatch):
    _setup(monkeypatch)
    seen = []

    def handler(request):
        seen.append(request.url.host)
        if "helius" in request.url.host:
            return httpx.Response(429)
        return httpx.Response(200, json={"result": 9})

    assert _run(handler) == 9
    assert seen[-1] == "solana-mainnet.g.alchemy.com" and rpc.FALLBACK_USED["n"] == 1


def test_dropped_connection_goes_to_second(monkeypatch):
    _setup(monkeypatch)

    def handler(request):
        if "helius" in request.url.host:
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, json={"result": 3})

    assert _run(handler) == 3


def test_both_busy_fails_closed_without_urls(monkeypatch):
    _setup(monkeypatch)
    try:
        _run(lambda r: httpx.Response(429))
    except rpc.RPCError as exc:
        text = str(exc)
        assert "429" in text and KEY1 not in text and "SECRETKEY2" not in text and "://" not in text
    else:
        raise AssertionError("expected RPCError")


def test_both_down_fails_closed_without_urls(monkeypatch):
    _setup(monkeypatch)

    def handler(request):
        raise httpx.ConnectError(f"cannot reach {request.url}", request=request)

    try:
        _run(handler)
    except rpc.RPCError as exc:
        assert KEY1 not in str(exc) and "SECRETKEY2" not in str(exc)
    else:
        raise AssertionError("expected RPCError")


def test_write_goes_to_second_only_when_the_first_refuses_it(monkeypatch):
    """2026-12-11: Helius answered 429 to every sendTransaction (rent reclaim failed)."""
    _setup(monkeypatch)
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        if "helius" in request.url.host:
            return httpx.Response(429)
        return httpx.Response(200, json={"result": "SIG"})

    assert _run(handler, method="sendTransaction") == "SIG"
    assert hosts[0] == "mainnet.helius-rpc.com" and hosts[-1] == "solana-mainnet.g.alchemy.com"


def test_write_with_a_dropped_connection_is_never_resent_elsewhere(monkeypatch):
    _setup(monkeypatch)
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        if "helius" in request.url.host:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json={"result": "SIG"})

    try:
        _run(handler, method="sendTransaction")
        raise AssertionError("must raise")
    except rpc.RPCError:
        pass
    assert hosts and all("helius" in h for h in hosts)


def test_real_rpc_error_is_not_retried_elsewhere(monkeypatch):
    _setup(monkeypatch)
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(200, json={"error": {"code": -32602, "message": "invalid param"}})

    try:
        _run(handler)
    except rpc.RPCError as exc:
        assert "invalid param" in str(exc)
    assert all("helius" in h for h in hosts)    # an answer is an answer: fail closed, no second opinion


def test_no_second_configured_keeps_old_behaviour(monkeypatch):
    _setup(monkeypatch, second="")
    try:
        _run(lambda r: httpx.Response(429))
    except rpc.RPCError as exc:
        assert "429" in str(exc)


THIRD = "https://solana-mainnet.core.chainstack.com/SECRETKEY3"


def test_comma_list_of_reserves(monkeypatch):
    assert fallback_rpc_url(FIRST, f"{SECOND}, {THIRD},{SECOND}") == f"{SECOND},{THIRD}"   # order kept, no doubles
    assert fallback_rpc_url(FIRST, f"{KEY1},{THIRD}") == THIRD                              # the first RPC is dropped
    _setup(monkeypatch, second=f"{SECOND},{THIRD}")
    seen = []

    def handler(request):
        seen.append(request.url.host)
        if "chainstack" in request.url.host:
            return httpx.Response(200, json={"result": 7})
        return httpx.Response(429)

    assert _run(handler) == 7
    assert list(dict.fromkeys(seen)) == ["mainnet.helius-rpc.com", "solana-mainnet.g.alchemy.com",
                                         "solana-mainnet.core.chainstack.com"]
    assert seen[-1] == "solana-mainnet.core.chainstack.com"


def test_rate_limited_rpc_is_skipped_for_a_while(monkeypatch):
    _setup(monkeypatch)
    seen = []

    def handler(request):
        seen.append(request.url.host)
        if "helius" in request.url.host:
            return httpx.Response(429)
        return httpx.Response(200, json={"result": 1})

    _run(handler)
    first_round = seen.count("mainnet.helius-rpc.com")
    seen.clear()
    _run(handler)
    _run(handler)
    assert first_round >= 1 and "mainnet.helius-rpc.com" not in seen      # paused: no wasted calls
    st = rpc._stat(FIRST)
    assert st["pause"] == rpc.COOL_START and st["busy"] == 1


def test_pause_doubles_and_resets(monkeypatch):
    _setup(monkeypatch)
    rpc._cool(FIRST)
    rpc._cool(FIRST)
    assert rpc._stat(FIRST)["pause"] == 2 * rpc.COOL_START
    for _ in range(10):
        rpc._cool(FIRST)
    assert rpc._stat(FIRST)["pause"] == rpc.COOL_MAX
    rpc._healthy(FIRST)
    assert rpc._stat(FIRST)["pause"] == 0 and rpc._stat(FIRST)["until"] == 0


def test_write_goes_to_first_even_when_paused(monkeypatch):
    _setup(monkeypatch)
    rpc._cool(FIRST)
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(200, json={"result": "SIG"})

    assert _run(handler, method="sendTransaction") == "SIG"
    assert hosts == ["mainnet.helius-rpc.com"]


def test_all_paused_still_asks_the_first(monkeypatch):
    _setup(monkeypatch)
    rpc._cool(FIRST)
    rpc._cool(SECOND)
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(200, json={"result": 5})

    assert _run(handler) == 5 and hosts == ["mainnet.helius-rpc.com"]


def test_dead_key_goes_to_reserve(monkeypatch):
    _setup(monkeypatch)

    def handler(request):
        if "helius" in request.url.host:
            return httpx.Response(401)
        return httpx.Response(200, json={"result": 4})

    assert _run(handler) == 4


def test_health_rows_show_hosts_never_urls_or_keys(monkeypatch):
    _setup(monkeypatch, second=f"{SECOND},{THIRD}")

    def handler(request):
        if "helius" in request.url.host:
            return httpx.Response(429)
        return httpx.Response(200, json={"result": 1})

    _run(handler)
    rows = rpc.health_rows()
    text = repr(rows)
    assert [r["name"] for r in rows] == ["RPC mainnet.helius-rpc.com (hoofd)", "RPC solana-mainnet.g.alchemy.com",
                                         "RPC solana-mainnet.core.chainstack.com"]
    assert rows[0]["state"] == "oud" and "overgeslagen" in rows[0]["note"] and rows[1]["state"] == "vers"
    assert rows[2]["state"] == "onbekend"
    assert KEY1 not in text and "SECRETKEY" not in text and "://" not in text


def test_sniper_reads_use_the_same_chain(monkeypatch):
    from desk import fastclimb
    _setup(monkeypatch)

    def handler(request):
        if "helius" in request.url.host:
            return httpx.Response(429)
        return httpx.Response(200, json={"result": {"value": 1}})

    async def go():
        sn = fastclimb.LiveExecutor.__new__(fastclimb.LiveExecutor)
        sn.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            return await sn.rpc("getAccountInfo", ["X"])
        finally:
            await sn.client.aclose()
    assert asyncio.run(go()) == {"value": 1}


def test_sniper_stream_falls_back_to_reserve_websocket(monkeypatch):
    from desk import fastclimb
    _setup(monkeypatch, second=f"{SECOND},{THIRD}")
    monkeypatch.setattr(fastclimb, "CONFIG", rpc.CONFIG)
    ex = fastclimb.FastClimbSniperEngine.__new__(fastclimb.FastClimbSniperEngine)
    assert ex._ws_url(0).startswith("wss://mainnet.helius-rpc.com")          # the first RPC first
    assert ex._ws_url(1) == "wss://solana-mainnet.g.alchemy.com/v2/SECRETKEY2"  # Alchemy serves logsSubscribe
    assert ex._ws_url(2).startswith("wss://solana-mainnet.core.chainstack.com")
    assert ex._ws_url(3).startswith("wss://mainnet.helius-rpc.com")          # and round again


def test_rpc_that_refuses_a_method_is_skipped_for_that_method_only(monkeypatch):
    """2026-12-11: PublicNode answered 403 'Indexed requests require a personal token' to
    getTokenLargestAccounts and was then paused for every read, blockhash included."""
    pn, pocket = "https://solana-rpc.publicnode.com", "https://solana.api.pocket.network"
    _setup(monkeypatch, second=f"{pn},{pocket}")
    seen = []

    def handler(request):
        host = request.url.host
        method = __import__("json").loads(request.content)["method"]
        seen.append((host, method))
        if "helius" in host:
            return httpx.Response(429)
        if "publicnode" in host and method == "getTokenLargestAccounts":
            return httpx.Response(403, json={"error": {"code": -32602, "message": "Indexed requests require a personal token"}})
        return httpx.Response(200, json={"result": host})

    assert _run(handler, "getTokenLargestAccounts") == "solana.api.pocket.network"
    assert rpc._stat(pn)["until"] == 0.0                                # not paused
    seen.clear()
    assert _run(handler, "getLatestBlockhash") == "solana-rpc.publicnode.com"   # still used for other reads
    seen.clear()
    assert _run(handler, "getTokenLargestAccounts") == "solana.api.pocket.network"
    assert ("solana-rpc.publicnode.com", "getTokenLargestAccounts") not in seen  # skipped for an hour


def test_declined_by_every_reserve_still_fails_closed(monkeypatch):
    _setup(monkeypatch, second="https://solana.api.pocket.network")

    def handler(request):
        if "helius" in request.url.host:
            return httpx.Response(429)
        return httpx.Response(200, json={"error": {"code": -32010, "message": "Tokenkeg excluded from account secondary indexes"}})

    try:
        _run(handler, "getTokenAccountsByOwner")
        raise AssertionError("must raise")
    except rpc.RPCError:
        pass


def test_a_real_error_answer_is_not_mistaken_for_a_refusal(monkeypatch):
    _setup(monkeypatch)

    def handler(request):
        return httpx.Response(200, json={"error": {"code": -32602, "message": "Invalid param: WrongSize"}})

    try:
        _run(handler, "getAccountInfo")
        raise AssertionError("must raise")
    except rpc.RPCError:
        pass
