import json
from pathlib import Path

from desk import agents, copywallets, dashboard
from desk.config import CONFIG
from solders.keypair import Keypair

import pytest
from test_hardening import _req, _server


@pytest.fixture(autouse=True)
def _no_leftover_wallets():
    yield  # other tests expect COPY to follow nobody
    Path(CONFIG.copy_wallets_user_path).unlink(missing_ok=True)
    Path(CONFIG.copy_wallets_path).unlink(missing_ok=True)


def _fresh():
    Path(CONFIG.copy_wallets_user_path).unlink(missing_ok=True)
    Path(CONFIG.copy_wallets_path).write_text("# shipped list\nShip1111111111111111111111111111111111111111  # kol\n")


def test_dashboard_list_overrides_the_shipped_file_and_survives():
    _fresh()
    assert [e["address"] for e in copywallets.entries()] == ["Ship1111111111111111111111111111111111111111"]
    w = str(Keypair().pubkey())
    assert copywallets.add(w, "mijn #wallet\n") is None
    assert copywallets.entries()[-1] == {"address": w, "label": "mijn  wallet"}
    assert agents.load_copy_wallets() == ["Ship1111111111111111111111111111111111111111", w]
    assert copywallets.add(w) == "Deze wallet staat er al in"
    assert copywallets.add("not-a-wallet") == "Geen geldig Solana-adres"
    assert copywallets.add("0OIl" * 10) == "Geen geldig Solana-adres"
    assert copywallets.remove("Ship1111111111111111111111111111111111111111")
    assert agents.load_copy_wallets() == [w]                # the shipped entry stays removed
    assert not copywallets.remove("Ship1111111111111111111111111111111111111111")


def test_list_is_capped(monkeypatch):
    _fresh()
    monkeypatch.setattr(copywallets, "MAX_WALLETS", 2)
    assert copywallets.add(str(Keypair().pubkey())) is None
    assert copywallets.add(str(Keypair().pubkey())) == "Maximaal 2 wallets"


def test_dashboard_endpoint_needs_login_and_header(monkeypatch):
    _fresh()
    token = "phone_" + "z" * 20
    server, base = _server(monkeypatch, token)
    try:
        monkeypatch.setattr(dashboard.time, "sleep", lambda s: None)
        _, headers, _ = _req(base + "/login", data=f"key={token}".encode())
        cookie = {"Cookie": headers["Set-Cookie"].split(";")[0]}
        w = str(Keypair().pubkey())
        body = json.dumps({"action": "add", "address": w, "label": "Sidney"}).encode()
        assert _req(base + "/api/copy-wallets", data=body, headers=cookie)[0] == 401
        code, _, out = _req(base + "/api/copy-wallets", data=body, headers={**cookie, "X-Desk": "1"})
        assert code == 200 and json.loads(out)["ok"] and w in agents.load_copy_wallets()
        code, _, out = _req(base + "/api/copy-wallets", data=b'{"action":"add","address":"x"}',
                            headers={**cookie, "X-Desk": "1"})
        assert code == 400 and json.loads(out)["error"] == "Geen geldig Solana-adres"
        state = json.loads(_req(base + "/api/state", headers=cookie)[2])
        assert any(e["address"] == w for e in state["copy_wallets"])
        code, _, out = _req(base + "/api/copy-wallets", data=json.dumps({"action": "remove", "address": w}).encode(),
                            headers={**cookie, "X-Desk": "1"})
        assert code == 200 and w not in agents.load_copy_wallets()
    finally:
        server.shutdown()


def test_shipped_names_come_from_the_comment_above():
    Path(CONFIG.copy_wallets_path).write_text(
        "# Wallets COPY follows\n#\n# slingoor: +647 SOL\nAddr1111111111111111111111111111111111111111\n"
        "Addr2222222222222222222222222222222222222222\n")
    Path(CONFIG.copy_wallets_user_path).unlink(missing_ok=True)
    assert [e["label"] for e in copywallets.entries()] == ["slingoor", ""]


def test_swap_replaces_flooded_wallets_once_and_respects_later_edits():
    _fresh()
    mine = str(Keypair().pubkey())
    flooded = sorted(copywallets.SWAP_OUT)[0]
    Path(CONFIG.copy_wallets_user_path).write_text(f"{flooded}  # slingoor\n{mine}  # eigen\n")
    assert copywallets.apply_swap()
    got = [e["address"] for e in copywallets.entries()]
    assert flooded not in got and got[0] == mine
    assert got[1:] == [a for a, _ in copywallets.SWAP_IN]
    assert copywallets.add(flooded, "terug") is None          # the user adds one back by hand
    assert not copywallets.apply_swap()                       # a restart does not remove it again
    assert flooded in copywallets.addresses()


def test_swap_leaves_the_shipped_list_alone_when_there_is_no_dashboard_list():
    _fresh()
    assert not copywallets.apply_swap()
    assert not Path(CONFIG.copy_wallets_user_path).exists()


def test_nansen_additions_once_and_keep_old(tmp_path, monkeypatch):
    import dataclasses
    from desk import copywallets
    user = tmp_path / "user.txt"
    monkeypatch.setattr(copywallets, "CONFIG", dataclasses.replace(copywallets.CONFIG, copy_wallets_user_path=str(user)))
    old = "8ZN71XTdVo8yRovnGLmNgW3Tgniw6A4J3JGLvPD686FP"
    user.write_text(f"# applied: {copywallets.SWAP_ID}\n{old}  # mine\n")
    assert copywallets.apply_additions() == 5
    got = copywallets.addresses()
    assert got[0] == old and got[1:] == [a for a, _ in copywallets.ADD_IN]
    assert not copywallets.apply_swap()                 # swap marker kept
    copywallets.remove(copywallets.ADD_IN[0][0])
    assert copywallets.apply_additions() == 0           # removed one stays removed
    assert copywallets.ADD_IN[0][0] not in copywallets.addresses()
    for a, _ in copywallets.ADD_IN:
        assert copywallets.valid_address(a)


def test_drop_bot_like_wallet_once(tmp_path, monkeypatch):
    import dataclasses
    from desk import copywallets
    user = tmp_path / "user.txt"
    monkeypatch.setattr(copywallets, "CONFIG", dataclasses.replace(copywallets.CONFIG, copy_wallets_user_path=str(user)))
    old = "8ZN71XTdVo8yRovnGLmNgW3Tgniw6A4J3JGLvPD686FP"
    bot = next(iter(copywallets.DROP_OUT))
    user.write_text(f"# applied: {copywallets.SWAP_ID}\n# applied: {copywallets.ADD_ID}\n{old}  # mine\n{bot}  # nansen\n")
    assert copywallets.apply_drops() == 1
    assert copywallets.addresses() == [old]
    text = user.read_text()
    assert all(f"applied: {i}" in text for i in (copywallets.SWAP_ID, copywallets.ADD_ID, copywallets.DROP_ID))
    assert copywallets.apply_additions() == 0 and copywallets.apply_swap() is False   # nothing comes back
    assert copywallets.add(bot) is None                  # the user may add it back by hand
    assert copywallets.apply_drops() == 0 and bot in copywallets.addresses()
