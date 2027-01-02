"""v31: MT5 natijasini signal kartasiga o'tkazish (sof qism)."""
from app.services.mt5_signal_sync import _reason, mt5_r_multiple, _STATUS
from app.core.enums import SignalStatus


def test_r_buy_win_two_r():
    # kirish 2000, SL 1990 (10$ = 100 pip @0.1), pips +200 -> 2R
    t = {"entry": 2000.0, "sl": 1990.0, "pip_size": 0.1, "pips": 200.0}
    assert mt5_r_multiple(t) == 2.0


def test_r_loss_minus_one():
    t = {"entry": 2000.0, "sl": 1990.0, "pip_size": 0.1, "pips": -100.0}
    assert mt5_r_multiple(t) == -1.0


def test_r_zero_when_missing_data():
    assert mt5_r_multiple({"entry": None, "sl": 1990.0, "pip_size": 0.1, "pips": 5}) == 0.0
    assert mt5_r_multiple({"entry": 2000.0, "sl": 2000.0, "pip_size": 0.1, "pips": 5}) == 0.0


def test_status_mapping():
    assert _STATUS["WIN"] == SignalStatus.TP2_HIT
    assert _STATUS["LOSS"] == SignalStatus.SL_HIT
    assert _STATUS["BREAKEVEN"] == SignalStatus.BREAKEVEN


def test_reason_fits_column():
    r = _reason([{"close_reason": "TP-LONG-VERY-LONG-REASON-TEXT"}])
    assert len(r) <= 24
    assert _reason([]) == "MT5 yopildi"
