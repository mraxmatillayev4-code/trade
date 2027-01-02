"""v31: statistika faqat MT5 kvitansiyalaridan (virtual hisob yo'q)."""
from app.bot import formatting as F
from app.services.mt5_stats import summarize


def _t(outcome, net, pips=0.0):
    return {"outcome": outcome, "net_profit": net, "pips": pips}


def test_summarize_empty():
    s = summarize([])
    assert s["total"] == 0 and s["win_rate"] == 0.0 and s["total_usd"] == 0.0


def test_summarize_counts_and_winrate():
    rows = [_t("WIN", 12.5, 40), _t("WIN", 3.0, 10), _t("LOSS", -5.0, -20), _t("BREAKEVEN", 0.0)]
    s = summarize(rows)
    assert (s["total"], s["wins"], s["losses"], s["breakeven"]) == (4, 2, 1, 1)
    assert s["win_rate"] == 66.67          # zararsiz savdo WR ga kirmaydi
    assert s["total_usd"] == 10.5
    assert s["profit_factor"] == 3.1       # 15.5 / 5
    assert s["total_pips"] == 30.0


def test_summarize_no_losses_profit_factor_zero():
    assert summarize([_t("WIN", 2.0)])["profit_factor"] == 0.0


def test_format_stats_shows_usd_when_given():
    txt = F.format_stats({"total": 2, "wins": 1, "losses": 1, "breakeven": 0,
                          "unfilled": 0, "win_rate": 50.0, "total_usd": -1.25,
                          "profit_factor": 0.5, "account": None, "channels": []})
    assert "Sof natija" in txt and "-1.25 $" in txt
    assert "Jami R" not in txt


def test_format_stats_legacy_r_still_works():
    txt = F.format_stats({"total": 1, "wins": 1, "losses": 0, "breakeven": 0,
                          "unfilled": 0, "win_rate": 100.0, "total_r": 1.5,
                          "profit_factor": 0.0, "account": None, "channels": []})
    assert "Jami R" in txt and "+1.50R" in txt
