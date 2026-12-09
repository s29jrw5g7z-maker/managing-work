import sqlite3
import time

from conftest import rows  # noqa: F401
from desk import dashboard, db
from desk.config import CONFIG


def _conn():
    c = sqlite3.connect(CONFIG.db_path)
    c.row_factory = sqlite3.Row
    return c


def test_overview_splits_bot_copy_and_sniper():
    db.init_db()
    db.open_position("B", "BOT", 1.0, 0.14, mode="live", agree=5)
    db.open_position("C", "COP", 1.0, 0.14, mode="live", agree=0)
    db.log_exit("B", "BOT", "trailing_stop", 1.2, 20.0, mode="live", size_sol=0.14, gross_pnl_sol=0.028, source="bot")
    db.log_exit("C", "COP", "stop_loss", 0.9, -10.0, mode="live", size_sol=0.14, gross_pnl_sol=-0.014)  # old row
    db.log_exit("S", "SNI", "TP1", 1.7, 71.0, mode="pump", size_sol=0.14, net_pnl_sol=0.1, gross_pnl_sol=0.1)
    ov = dashboard.overview(_conn())
    by = {x["source"]: x for x in ov["today"]}
    assert by["bot"]["n"] == 1 and by["bot"]["win_rate"] == 100
    assert by["kopie"]["n"] == 1 and by["kopie"]["avg_loss_pct"] == -10.0   # inferred from agree=0
    assert by["sniper"]["net_sol"] == 0.1                                     # inferred from mode=pump
    assert ov["total_net_sol"] == round(0.028 - 0.014 + 0.1, 4)
    assert [t["src"] for t in ov["trades_today"]] == ["sniper", "kopie", "bot"]
    lim = {x["name"]: x for x in ov["limits"]}
    assert lim["Totaalverlies-rem"]["used"] == 0 and lim["Totaalverlies-rem"]["max"] == CONFIG.total_loss_limit_pct / 100 * CONFIG.stack_size_sol


def test_total_loss_meter_counts_losses():
    db.init_db()
    db.log_exit("X", "X", "stop_loss", 0.9, -30.0, mode="live", size_sol=0.14, gross_pnl_sol=-0.042, source="bot")
    lim = {x["name"]: x for x in dashboard.overview(_conn())["limits"]}
    assert lim["Totaalverlies-rem"]["used"] == 0.042 and lim["Daglimiet"]["used"] == 0.042


def test_state_carries_overview(monkeypatch):
    db.init_db()
    st = dashboard.build_state()
    assert "overview" in st and len(st["overview"]["limits"]) == 5
