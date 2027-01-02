"""v30: pastki menyu tartibi va statistika/signal formati testlari.

aiogram/DB talab qilinmaydi: menu_layout va formatting sof modullar.
"""
from app.bot import formatting as F
from app.bot import menu_layout as L


def _flat(rows):
    return [t for row in rows for t in row]


def test_removed_buttons_are_gone_for_admin_and_user():
    for is_admin in (False, True):
        texts = _flat(L.rows_for(is_admin))
        assert "📚 Strategiyalar" not in texts
        assert "ℹ️ Ma'lumot" not in texts


def test_no_duplicate_buttons_and_max_two_per_row():
    for is_admin in (False, True):
        rows = L.rows_for(is_admin)
        texts = _flat(rows)
        assert len(texts) == len(set(texts))
        assert all(1 <= len(r) <= 2 for r in rows)


def test_admin_rows_only_for_admin():
    user_texts = set(_flat(L.rows_for(False)))
    admin_texts = set(_flat(L.ADMIN_ROWS))
    assert user_texts.isdisjoint(admin_texts)
    assert user_texts <= set(_flat(L.rows_for(True)))


def test_related_buttons_are_side_by_side():
    rows = L.rows_for(True)
    pairs = set()
    for r in rows:
        if len(r) == 2:
            pairs.add(frozenset(r))
    assert frozenset(("🔥 Signallar", "📈 Statistika")) in pairs       # natija
    assert frozenset(("🔎 Jonli kuzatuv", "🗓 Hisobotlar")) in pairs    # kuzatuv
    assert frozenset(("⚙️ Sozlamalar", "📰 Yangiliklar")) in pairs       # sozlama
    assert frozenset(("📡 Kanallar", "🔐 Access (ro'yxat)")) in pairs    # admin boshqaruv


def test_progress_bar_bounds():
    assert F.progress_bar(0) == "░" * 10
    assert F.progress_bar(100) == "█" * 10
    assert F.progress_bar(50) == "█" * 5 + "░" * 5
    assert F.progress_bar(-5) == "░" * 10
    assert F.progress_bar(999) == "█" * 10


def test_format_stats_contains_key_numbers():
    txt = F.format_stats({
        "total": 14, "wins": 9, "losses": 5, "breakeven": 0, "unfilled": 2,
        "win_rate": 64.28, "total_r": 4.2, "profit_factor": 1.86,
        "account": None, "channels": [],
    })
    assert "Win rate: 64.3%" in txt
    assert "9 ✅" in txt and "5 🛑" in txt
    assert "+4.20R" in txt
    assert "Profit factor" in txt
    assert "Kirilmagan" in txt
    assert txt.count("<pre>") == txt.count("</pre>") == 1


def test_format_stats_escapes_channel_and_shows_account():
    txt = F.format_stats({
        "total": 1, "wins": 1, "losses": 0, "win_rate": 100.0,
        "total_r": 1.0, "profit_factor": 0.0,
        "account": {"login": "123", "server": "Exness-MT5", "balance": 1000.5, "equity": 1001},
        "channels": [{"name": "<Alpha>&Co", "wins": 1, "losses": 0}],
    })
    assert "&lt;Alpha&gt;&amp;Co" in txt
    assert "$1,000.50" in txt and "$1,001.00" in txt
    # statistika jadvali + kanallar jadvali = 2 ta <pre> blok
    assert txt.count("<pre>") == txt.count("</pre>") == 2


def test_format_stats_length_limit():
    chans = [{"name": "x" * 50, "wins": 1, "losses": 1} for _ in range(100)]
    txt = F.format_stats({"total": 1, "wins": 1, "losses": 0, "win_rate": 100.0,
                          "total_r": 1.0, "profit_factor": 1.0, "channels": chans})
    assert len(txt) <= F.TG_LIMIT


def test_format_signals_empty_and_net():
    assert "Hozircha signallar yo'q" in F.format_signals([], {})
    items = [{
        "num_icon": "1️⃣", "d_icon": "🟢", "pair": "XAUUSD", "direction": "BUY",
        "no": "№12", "status_line": "🎯 Holati: TP", "price_line": "📥 Kirish: 1",
        "time_str": "02.01 12:10", "channel": "Alpha",
    }]
    txt = F.format_signals(items, {"tp_pips": 100, "tp_count": 2, "sl_pips": 40, "sl_count": 1})
    assert "XAUUSD BUY" in txt and "№12" in txt
    assert "+60 pip" in txt
    assert "Sof natija: +60 pip" in txt
    assert txt.count("<pre>") == txt.count("</pre>") == 1


def test_format_signals_negative_net_and_limit():
    items = [{
        "num_icon": "1.", "d_icon": "🔴", "pair": "XAUUSD", "direction": "SELL",
        "no": "", "status_line": "🛑 Holati: SL " * 5, "price_line": "📥 " + "9" * 200,
        "time_str": "x", "channel": "c" * 20,
    }] * 30
    txt = F.format_signals(items, {"tp_pips": 10, "tp_count": 1, "sl_pips": 50, "sl_count": 3})
    assert "-40 pip" in txt
    assert len(txt) <= F.TG_LIMIT
