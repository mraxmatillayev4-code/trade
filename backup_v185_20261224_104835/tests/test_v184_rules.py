import pytest
from datetime import datetime, timezone
from app.services.channel_parse import parse_signal, bare_now
from app.engine.sizing import channel_signal_levels
from app.services import lot_settings as LS
from app.database.models.signal import Signal
from app.notifications.telegram import format_signal_short, format_result_short
from app.services.ai_chain import _GROQ_BLACKLIST


def test_chat_message_rejected():
    text = "Uydi sotb buy krila newsga "
    p = parse_signal(text)
    assert p is None
    assert bare_now(text) is None


def test_missing_sl_rejected():
    res = channel_signal_levels("BUY", 3605.50, None, [], "XAUUSD")
    assert not res["ok"]
    assert "Stop Loss aytilmagan" in res["why"]


def test_valid_signal_pips_tp():
    cfg = LS.cached_parts_config()
    p1 = cfg["p1_pips"]
    p2 = cfg["p2_pips"]
    assert p1 == 40.0
    assert p2 == 80.0

    res = channel_signal_levels("BUY", 3605.50, 3598.00, [], "XAUUSD")
    assert res["ok"]
    assert res["sl"] == 3598.0
    # 1 pip in XAUUSD is 0.1, so +40 pip is +4.00 and +80 pip is +8.00
    assert res["tps"] == [3609.5, 3613.5]
    assert res["tps_src"] == "PIPS"


def test_groq_blacklist_excludes_allam():
    assert any(b in "allam-2-7b" for b in _GROQ_BLACKLIST)
    assert not any(b in "llama-3.3-70b-versatile" for b in _GROQ_BLACKLIST)
    assert not any(b in "llama-3.1-8b-instant" for b in _GROQ_BLACKLIST)


def test_clean_signal_card_no_balance():
    sig = Signal(
        id=1,
        signal_no=5,
        symbol="XAUUSD",
        timeframe="1m",
        direction="BUY",
        entry=3605.50,
        sl=3598.00,
        tp1=3609.50,
        tp2=3613.50,
        source_channel="@gold_signals",
        created_at=datetime.now(timezone.utc),
        result="WIN",
    )
    card = format_signal_short(sig)
    assert "3,605.50" in card
    assert "Stop Loss:</b> 3,598.00" in card
    assert "Lot 1 TP:</b> 3,609.50 (+40 pip)" in card
    assert "Lot 2 TP:</b> 3,613.50 (+80 pip)" in card
    assert "$" not in card  # No dollar signs or balances in card

    res_card = format_result_short(sig)
    assert "SIGNAL №5 — YUTDI" in res_card
    assert "Lot 1:</b> +40 pip" in res_card
    assert "Lot 2:</b> +80 pip" in res_card
    assert "$" not in res_card
    assert "Exness hisobingiz" not in res_card
