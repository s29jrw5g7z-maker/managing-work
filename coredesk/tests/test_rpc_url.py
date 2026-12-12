"""SOLANA_RPC_URL typed on a phone: repair the common paste mistakes."""
from desk.config import normalize_rpc_url

FAKE_KEY = "00000000-1111-2222-3333-444444444444"
HELIUS = f"https://mainnet.helius-rpc.com/?api-key={FAKE_KEY}"


def test_default_when_missing_or_empty():
    assert normalize_rpc_url(None) == "https://api.mainnet-beta.solana.com"
    assert normalize_rpc_url("   ") == "https://api.mainnet-beta.solana.com"


def test_full_url_unchanged():
    assert normalize_rpc_url(HELIUS) == HELIUS


def test_spaces_and_quotes_stripped():
    assert normalize_rpc_url(f'  "{HELIUS}"\n') == HELIUS
    assert normalize_rpc_url(f"'{HELIUS}'") == HELIUS


def test_bare_helius_key_becomes_url():
    assert normalize_rpc_url(FAKE_KEY) == HELIUS
    assert normalize_rpc_url(f" {FAKE_KEY} ") == HELIUS


def test_api_key_param_only():
    assert normalize_rpc_url(f"api-key={FAKE_KEY}") == HELIUS


def test_missing_scheme_gets_https():
    assert normalize_rpc_url(f"mainnet.helius-rpc.com/?api-key={FAKE_KEY}") == HELIUS


def test_whole_env_line_pasted():
    assert normalize_rpc_url(f"SOLANA_RPC_URL={HELIUS}") == HELIUS
    assert normalize_rpc_url(f'SOLANA_RPC_URL="{FAKE_KEY}"') == HELIUS
