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


def test_write_never_goes_to_second(monkeypatch):
    _setup(monkeypatch)
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(429)

    try:
        _run(handler, method="sendTransaction")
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
