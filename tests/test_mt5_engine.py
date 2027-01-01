import asyncio
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(__file__)); sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fake_broker_mt5 import FakeBroker  # noqa: E402
from app.mt5_engine import EngineConfig, GroupConfig, LegState, Side, SignalSpec, Store, TradeEngine, TradeState  # noqa: E402
from app.mt5_engine.models import ClosedInfo  # noqa: E402


def cfg(c1=1, l1=0.01, p1=30.0, c2=1, l2=0.01, p2=50.0, **kw):
    base = dict(tp1=GroupConfig(c1, l1, p1), tp2=GroupConfig(c2, l2, p2),
                missing_grace_ticks=2, modify_max_attempts=3, comment_token=False)
    base.update(kw)
    return EngineConfig(**base)


def sig(sid=1, side=Side.BUY, entry=3000.0, sl=None):
    if sl is None:
        sl = 2990.0 if side == Side.BUY else 3010.0
    return SignalSpec(signal_id=sid, symbol="XAUUSD", side=side, sl=sl,
                      entry_hint=entry, pip_size=0.1, max_deviation_pips=15)


def run(coro):
    return asyncio.run(coro)


def make(broker=None, c=None, path=":memory:", msgs=None):
    b = broker or FakeBroker()
    s = Store(path)
    msgs = msgs if msgs is not None else []
    e = TradeEngine(b, s, c or cfg(), notify=lambda t: msgs.append(t))
    return b, s, e, msgs


def legs_of(store, sid):
    return {l["leg"]: l for l in store.get_legs(sid)}


def grp_legs(store, sid, grp):
    return [l for l in store.get_legs(sid) if l["grp"] == grp]


# ---------------------------------------------------------------- ochish
def test_default_two_legs_tp_from_pips_not_signal():
    b, s, e, _ = make()
    r = run(e.open_signal(sig()))
    assert r["ok"] and r["state"] == "OPEN"
    tps = sorted(round(p.tp, 2) for p in b.positions_map.values())
    assert tps == [3003.0, 3005.0]          # 30 pip va 50 pip (pip=0.1)
    assert all(p.sl == 2990.0 for p in b.positions_map.values())
    assert sorted(p.comment for p in b.positions_map.values()) == ["SINO-1-L1", "SINO-1-L2"]


def test_sell_tp_below_bid():
    b, s, e, _ = make()          # SELL: bid = 2999.8 (FakeBroker)
    run(e.open_signal(sig(side=Side.SELL)))
    tps = sorted(round(p.tp, 2) for p in b.positions_map.values())
    assert tps == [2994.8, 2996.8]


def test_custom_lot_count_and_volumes_and_pips():
    b, s, e, _ = make(c=cfg(c1=3, l1=0.02, p1=40.0, c2=2, l2=0.05, p2=70.0))
    r = run(e.open_signal(sig()))
    assert r["ok"]
    assert len(b.positions_map) == 5
    g1 = [p for p in b.positions_map.values() if p.comment in ("SINO-1-L1", "SINO-1-L2", "SINO-1-L3")]
    assert len(g1) == 3 and all(p.volume == 0.02 and round(p.tp, 2) == 3004.0 for p in g1)
    g2 = [p for p in b.positions_map.values() if p.comment in ("SINO-1-L4", "SINO-1-L5")]
    assert len(g2) == 2 and all(p.volume == 0.05 and round(p.tp, 2) == 3007.0 for p in g2)


def test_single_tp2_only_group_is_allowed():
    b, s, e, _ = make(c=cfg(c1=0, c2=1))
    r = run(e.open_signal(sig()))
    assert r["ok"] and len(b.positions_map) == 1


def test_invalid_config_rejected():
    with pytest.raises(ValueError):
        cfg(c1=0, c2=0).validate()
    with pytest.raises(ValueError):
        cfg(c1=11).validate()
    with pytest.raises(ValueError):
        make(c=cfg(p1=0))


def test_from_settings_maps_lot_settings_keys():
    c = EngineConfig.from_settings({"p1_count": 2, "p1_lot": 0.03, "p1_pips": 25,
                                    "p2_count": 1, "p2_lot": 0.1, "p2_pips": 60, "be_enabled": False})
    assert (c.tp1.count, c.tp1.lot, c.tp1.pips) == (2, 0.03, 25)
    assert (c.tp2.count, c.tp2.lot, c.tp2.pips) == (1, 0.1, 60)
    assert c.be_enabled is False


def test_duplicate_signal_is_ignored_no_extra_orders():
    b, s, e, _ = make()
    run(e.open_signal(sig()))
    n = len(b.orders)
    assert run(e.open_signal(sig())) == {"ok": False, "reason": "duplicate"}
    assert len(b.orders) == n


def test_price_too_far_from_signal_rejects_without_orders():
    b, s, e, _ = make(FakeBroker(price=3010.0))
    r = run(e.open_signal(sig()))
    assert not r["ok"] and b.orders == []
    assert s.get_trade(1)["state"] == TradeState.FAILED.value


def test_timeout_but_executed_does_not_duplicate():
    b = FakeBroker()
    b.plan = ["timeout_executed", "ok"]
    b, s, e, _ = make(b)
    run(e.open_signal(sig()))
    assert len(b.positions_map) == 2
    assert len([o for o in b.orders if o[5] == "SINO-1-L1"]) == 1
    assert legs_of(s, 1)[1]["state"] == LegState.OPEN.value


def test_timeout_not_executed_is_unknown_and_not_retried():
    b = FakeBroker()
    b.plan = ["timeout_not_executed", "ok"]
    b, s, e, msgs = make(b)
    run(e.open_signal(sig()))
    assert len([o for o in b.orders if o[5] == "SINO-1-L1"]) == 1
    assert legs_of(s, 1)[1]["state"] == LegState.UNKNOWN.value
    assert s.get_trade(1)["state"] == TradeState.NEEDS_REVIEW.value
    assert any("noaniq" in m for m in msgs)


def test_unknown_leg_resolved_later_when_position_appears():
    b = FakeBroker()
    b.plan = ["timeout_not_executed", "ok"]
    b, s, e, _ = make(b)
    run(e.open_signal(sig()))
    b._open("XAUUSD", Side.BUY, 0.01, 2990.0, 3003.0, "SINO-1-L1")
    run(e.tick())
    assert legs_of(s, 1)[1]["state"] == LegState.OPEN.value


def test_invalid_stops_fallback_sets_sl_tp_after_open():
    b = FakeBroker()
    b.plan = ["invalid_stops", "ok"]
    b, s, e, _ = make(b)
    run(e.open_signal(sig()))
    l1 = [p for p in b.positions_map.values() if p.comment == "SINO-1-L1"][0]
    assert l1.sl == 2990.0 and round(l1.tp, 2) == 3003.0


def test_fallback_position_closed_if_sl_cannot_be_set():
    b = FakeBroker()
    b.plan = ["invalid_stops", "ok"]
    b.modify_fail_left = 5
    b, s, e, msgs = make(b)
    run(e.open_signal(sig()))
    assert not any(p.comment == "SINO-1-L1" for p in b.positions_map.values())
    assert any("yopildi" in m for m in msgs)


# ---------------------------------------------------- TP1 -> BE -> natija
def test_tp1_hit_moves_tp2_sl_to_entry_and_verifies():
    b, s, e, _ = make()
    run(e.open_signal(sig()))
    legs = legs_of(s, 1)
    b.tp_hit(legs[1]["ticket"])
    run(e.tick())
    tr = s.get_trade(1)
    assert tr["state"] == TradeState.BE_SET.value
    assert b.positions_map[legs[2]["ticket"]].sl == tr["entry"]
    run(e.tick())
    assert s.get_trade(1)["state"] == TradeState.BE_SET.value


def test_be_applies_to_all_tp2_legs_not_tp1_legs():
    b, s, e, _ = make(c=cfg(c1=2, c2=3))
    run(e.open_signal(sig()))
    legs = legs_of(s, 1)
    b.tp_hit(legs[1]["ticket"])
    run(e.tick())
    entry = s.get_trade(1)["entry"]
    for n in (3, 4, 5):   # TP2 guruhi
        assert b.positions_map[legs[n]["ticket"]].sl == entry
    assert b.positions_map[legs[2]["ticket"]].sl == 2990.0  # TP1 guruhining qolgan lotiga tegilmadi


def test_group1_sl_hit_does_not_move_tp2_sl():
    b, s, e, msgs = make()
    run(e.open_signal(sig()))
    legs = legs_of(s, 1)
    b.sl_hit(legs[1]["ticket"])
    run(e.tick())
    assert s.get_trade(1)["state"] == TradeState.BE_SKIPPED.value
    assert b.positions_map[legs[2]["ticket"]].sl == 2990.0
    run(e.tick())
    assert sum("TP1 guruhi TP dan tashqari" in m for m in msgs) == 0  # v11: xabar yo'q


def test_be_disabled_no_move():
    b, s, e, _ = make(c=cfg(be_enabled=False))
    run(e.open_signal(sig()))
    legs = legs_of(s, 1)
    b.tp_hit(legs[1]["ticket"])
    run(e.tick())
    assert b.positions_map[legs[2]["ticket"]].sl == 2990.0


def test_be_retry_after_failed_modify():
    b, s, e, _ = make()
    run(e.open_signal(sig()))
    b.tp_hit(legs_of(s, 1)[1]["ticket"])
    b.modify_fail_left = 1
    run(e.tick())
    assert s.get_trade(1)["state"] == TradeState.TP1_HIT.value
    run(e.tick())
    assert s.get_trade(1)["state"] == TradeState.BE_SET.value


def test_be_gives_up_after_max_attempts_and_flags_review():
    b, s, e, msgs = make()
    run(e.open_signal(sig()))
    b.tp_hit(legs_of(s, 1)[1]["ticket"])
    b.modify_fail_left = 100
    for _ in range(5):
        run(e.tick())
    assert s.get_trade(1)["state"] == TradeState.NEEDS_REVIEW.value
    assert any("QO'LDA" in m for m in msgs)


def test_full_win_receipt_and_pips():
    b, s, e, msgs = make()
    run(e.open_signal(sig()))
    legs = legs_of(s, 1)
    b.tp_hit(legs[1]["ticket"])
    run(e.tick())
    b.tp_hit(legs[2]["ticket"])
    run(e.tick())
    tr = s.get_trade(1)
    assert tr["state"] == TradeState.CLOSED.value and tr["outcome"] == "WIN"
    assert tr["net_profit"] > 0
    assert tr["pips"] == pytest.approx(80.0, abs=0.1)   # v6: jami yig'indi 30+50 (o'rtacha emas)
    n = len(msgs)
    run(e.tick())
    assert len(msgs) == n                                  # takroriy natija yo'q


def test_sell_direction_be():
    b, s, e, _ = make()
    run(e.open_signal(sig(side=Side.SELL)))
    legs = legs_of(s, 1)
    b.tp_hit(legs[1]["ticket"])
    run(e.tick())
    assert b.positions_map[legs[2]["ticket"]].sl == s.get_trade(1)["entry"]


def test_sl_never_loosened_by_be():
    b, s, e, _ = make()
    run(e.open_signal(sig()))
    legs = legs_of(s, 1)
    b.positions_map[legs[2]["ticket"]].sl = 3002.0      # brokerda allaqachon yaxshiroq
    b.tp_hit(legs[1]["ticket"])
    run(e.tick())
    assert b.positions_map[legs[2]["ticket"]].sl == 3002.0


# ---------------------------------------------------- qo'lda tugmalar
def test_manual_close_all_only_touches_exact_signal_comment():
    b, s, e, _ = make()
    run(e.open_signal(sig(sid=1)))
    run(e.open_signal(sig(sid=12)))
    run(e.manual_close_all(1))
    assert sorted(p.comment for p in b.positions_map.values()) == ["SINO-12-L1", "SINO-12-L2"]


def test_manual_be_moves_all_open_legs():
    b, s, e, _ = make(c=cfg(c1=2, c2=1))
    run(e.open_signal(sig()))
    r = run(e.manual_be(1))
    assert r["ok"] and r["modified"] == 3
    assert all(p.sl == s.get_trade(1)["entry"] for p in b.positions_map.values())


def test_manual_close_group1_then_be_on_tp2():
    b, s, e, _ = make(c=cfg(c1=2, c2=2))
    run(e.open_signal(sig()))
    legs = legs_of(s, 1)
    r = run(e.manual_close_group1(1))
    assert r["ok"] and r["closed"] == 2
    assert legs[1]["ticket"] not in b.positions_map and legs[2]["ticket"] not in b.positions_map
    entry = s.get_trade(1)["entry"]
    assert b.positions_map[legs[3]["ticket"]].sl == entry
    assert b.positions_map[legs[4]["ticket"]].sl == entry
    run(e.tick())
    assert legs_of(s, 1)[1]["close_reason"] == "MANUAL"


def test_status_reports_all_legs():
    b, s, e, _ = make(c=cfg(c1=2, c2=1))
    run(e.open_signal(sig()))
    st = run(e.status(1))
    assert st["ok"] and len(st["legs"]) == 3


# ---------------------------------------------------- ishonchlilik
def test_broker_disconnected_tick_changes_nothing():
    b, s, e, _ = make()
    run(e.open_signal(sig()))
    b.tp_hit(legs_of(s, 1)[1]["ticket"])
    b.connected = False
    run(e.tick())
    # v5: uzilishda ham tarixdan TP ko'rinadi (ko'r bo'lmaymiz), lekin BE hali qo'yilmaydi
    assert legs_of(s, 1)[1]["state"] == LegState.CLOSED.value
    assert s.get_trade(1)["state"] == TradeState.TP1_HIT.value
    b.connected = True
    run(e.tick())
    assert s.get_trade(1)["state"] == TradeState.BE_SET.value


def test_position_briefly_missing_is_not_treated_as_closed():
    b, s, e, _ = make(c=cfg())
    run(e.open_signal(sig()))
    t1 = legs_of(s, 1)[1]["ticket"]
    saved = b.positions_map.pop(t1)
    run(e.tick())
    assert legs_of(s, 1)[1]["state"] == LegState.OPEN.value
    b.positions_map[t1] = saved
    run(e.tick())
    assert legs_of(s, 1)[1]["state"] == LegState.OPEN.value


def test_restart_resumes_tracking_from_database():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        b = FakeBroker()
        b, s1, e1, _ = make(b, path=path)
        run(e1.open_signal(sig()))
        legs = legs_of(s1, 1)
        s1.close()
        s2 = Store(path)
        e2 = TradeEngine(b, s2, cfg())
        b.tp_hit(legs[1]["ticket"])
        run(e2.tick())
        assert s2.get_trade(1)["state"] == TradeState.BE_SET.value
        assert run(e2.open_signal(sig()))["reason"] == "duplicate"
        b.tp_hit(legs[2]["ticket"])
        run(e2.tick())
        assert s2.get_trade(1)["state"] == TradeState.CLOSED.value
        s2.close()
    finally:
        os.remove(path)


def test_tp_leg_sends_receipt_immediately_even_when_positions_unreadable():
    msgs = []
    b, s, e, _ = make(msgs=msgs)
    run(e.open_signal(sig()))
    b.tp_hit(legs_of(s, 1)[1]["ticket"])
    b.connected = False          # pozitsiya o'qilmayapti
    run(e.tick())
    assert any("Lot 1 TP1 da yopildi" in m and "Real Exness MT5 kvitansiyasi" in m and "#" in m for m in msgs), msgs
    b.connected = True
    run(e.tick())
    assert s.get_trade(1)["state"] == TradeState.BE_SET.value


def test_comment_has_unique_token_when_enabled():
    b, s, e, _ = make(c=cfg(comment_token=True))
    run(e.open_signal(sig()))
    comments = sorted(p.comment for p in b.positions_map.values())
    assert len(comments) == 2
    assert all(c.startswith("SINO-1-") and c.endswith(("-L1", "-L2")) and len(c) <= 31 for c in comments), comments


def test_v7_no_open_card_no_noise_single_final_card_with_receipt():
    b, s, e, msgs = make()
    run(e.open_signal(sig()))
    assert not any("holat=" in m or "Signal #1 ·" in m for m in msgs), msgs   # ochilish kartasi yo'q
    legs = legs_of(s, 1)
    b.tp_hit(legs[1]["ticket"])
    run(e.tick())
    tp_cards = [m for m in msgs if "Lot 1 TP1 da yopildi" in m]
    assert len(tp_cards) == 1, msgs
    assert "Breakeven" in tp_cards[0] and "Real Exness MT5 kvitansiyasi" in tp_cards[0]   # BE TP kartasi ichida
    b.tp_hit(legs[2]["ticket"])
    run(e.tick())
    run(e.tick())
    finals = [m for m in msgs if "SIGNAL №1 —" in m]
    assert len(finals) == 1, msgs
    f = finals[0]
    assert "Real Exness MT5 kvitansiyasi" in f and "Natija:" in f and "+80 pip" in f
    assert "Lot 1: +30p" in f and "Lot 2: +50p" in f                       # har lot alohida, jami yig'indi
    assert not any("yopilish tarixi topilmadi" in m for m in msgs)
    assert not any("boshqa sabab" in m for m in msgs)


def test_v8_manual_lot2_no_false_be_and_channel_number():
    b, s, e, msgs = make()
    spec = SignalSpec(signal_id=1, symbol="XAUUSD", side=Side.BUY, sl=2990.0, entry_hint=3000.0,
                      pip_size=0.1, max_deviation_pips=15, display_no=15)
    run(e.open_signal(spec))
    legs = legs_of(s, 1)
    # Lot 2 BE dan oldin qo'lda yopiladi (MT5 sababsiz yopilish)
    t2 = legs[2]["ticket"]
    p = b.positions_map.pop(t2)
    b.hist[t2] = ClosedInfo(t2, 3001.0, 1.0, "OTHER")
    b.hist_comment[t2] = p.comment
    b.tp_hit(legs[1]["ticket"])
    run(e.tick())
    run(e.tick())
    assert not any("Breakeven (zararsiz" in m for m in msgs), msgs          # yolg'on BE yo'q
    assert any("BE dan oldin yopilgan" in m for m in msgs), msgs
    finals = [m for m in msgs if "SIGNAL №15 —" in m]                      # kanal raqami
    assert len(finals) == 1, msgs
    assert "QO'LDA" in finals[0] and "TP1 + QO'LDA" in finals[0], finals[0]
    assert not any("№1 " in m or "SIGNAL №1 " in m for m in msgs)
    assert legs_of(s, 1)[1]["ticket"] == legs[1]["ticket"]


def test_v9_tp_is_from_real_fill_price():
    b, s, e, msgs = make()
    run(e.open_signal(sig(sid=1, entry=3000.0)))
    for l in s.get_legs(1):
        fill = l["open_price"]
        want = round(fill + (30 if l["grp"] == 1 else 50) * 0.1, 5)
        assert abs(l["tp"] - want) < 1e-6, (l["leg"], l["tp"], want)
    t = s.get_trade(1)
    assert abs(t["tp1"] - legs_of(s, 1)[1]["tp"]) < 1e-6 and abs(t["tp2"] - legs_of(s, 1)[2]["tp"]) < 1e-6


def test_v10_be_works_even_when_stored_ticket_is_wrong():
    b, s, e, msgs = make()
    run(e.open_signal(sig(sid=1, entry=3000.0)))
    real = {l["leg"]: l["ticket"] for l in s.get_legs(1)}
    # saqlangan lot 2 ticketi noto'g'ri (deal ticket kabi) — BE shunga qaramay ishlashi kerak
    s.update_leg(1, 2, ticket=987654)
    b.tp_hit(real[1])
    run(e.tick())
    run(e.tick())
    lot2 = b.positions_map[real[2]]
    assert abs(lot2.sl - legs_of(s, 1)[2]["open_price"]) < 1e-6, (lot2.sl, msgs)
    assert s.get_trade(1)["state"] == TradeState.BE_SET.value
    assert legs_of(s, 1)[2]["ticket"] == real[2]
    assert any("Breakeven (zararsiz" in m for m in msgs), msgs



def test_v12_market_closed_message_is_explicit():
    import pathlib, py_compile
    src = pathlib.Path("app/services/broker.py").read_text(encoding="utf-8")
    py_compile.compile("app/services/broker.py", doraise=True)
    assert "BOZOR YOPIQ — SIGNAL BAJARILMADI" in src
    assert 'if "Bozor yopiq" in error_msg' in src
