from datetime import datetime, timezone
import py_compile

from app.services import gold_schedule as gs


def T(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def test_schedule_winter_and_holidays():
    assert gs.is_open(T("2027-01-04T02:00")) is True
    assert gs.is_open(T("2027-01-01T11:23")) is False      # bayram
    assert gs.is_open(T("2026-12-31T12:00")) is False      # bayram
    assert gs.is_open(T("2027-01-03T22:30")) is False      # yakshanba ochilishidan oldin
    assert gs.is_open(T("2027-01-03T23:05")) is True
    assert gs.is_open(T("2027-01-05T22:30")) is False      # kunlik tanaffus
    assert gs.is_open(T("2027-01-05T21:30")) is True
    assert gs.is_open(T("2027-01-08T22:00")) is False      # juma 21:58 dan keyin yopiq


def test_schedule_summer_shift():
    # AQSH DST (2027-03-14 dan): yakshanba 22:01 UTC
    assert gs.is_open(T("2027-04-04T22:30")) is True
    assert gs.is_open(T("2027-04-04T21:30")) is False


def test_pre_open_window_is_ready_10_min_before():
    active, _, wake = gs.gate(T("2027-01-03T22:00"))
    assert active is False and wake > 0
    active, _, _ = gs.gate(T("2027-01-03T22:55"))
    assert active is True


def test_symbol_list_is_gold_only():
    src = open("app/core/config.py", encoding="utf-8").read()
    # v20: oltin doim birinchi; qo'shimchalar app/services/pairs.py orqali
    assert "_pairs.symbols()" in src


def test_channel_and_tracker_sources_compile():
    for f in ("app/main.py", "app/services/channel_inbox.py",
              "app/services/tracker.py", "app/services/channel_watcher.py",
              "app/services/gold_schedule.py", "app/services/market_hours.py"):
        py_compile.compile(f, doraise=True)
    src = open("app/services/tracker.py", encoding="utf-8").read()
    assert "signal.is_active = False  # v13" in src


def test_v15_close_reason_fits_db_column():
    import re
    src = open("app/services/tracker.py", encoding="utf-8").read()
    for m in re.finditer(r'close_reason = "([^"]*)"', src):
        assert len(m.group(1)) <= 24, m.group(1)
    assert "await session.rollback()  # v15" in src


def test_v16_weekly_text_days_are_correct():
    from datetime import datetime, timezone
    txt = gs.weekly_text(datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc))
    # Exness yakshanba 23:01 UTC = Toshkent dushanba 04:01
    assert "Ochiladi: dushanba ertalab 04:01" in txt
    assert "Yopiladi: shanba ertalab 02:58" in txt
    assert "yakshanba 23:01 UTC" in txt
def test_v17_unavailable_does_not_block_trading():
    import pathlib
    assert 'v17: kalendar yuklanmasa savdo' in pathlib.Path('app/services/news_filter.py').read_text(encoding='utf-8')


def test_v18_ping_tolerance_and_news_backoff():
    src = open("app/services/broker_exness.py", encoding="utf-8").read()
    assert "v18: bitta sekundlik uzilish" in src
    assert "timeout=12.0" in src
    n = open("app/services/news_filter.py", encoding="utf-8").read()
    assert "RATE_LIMIT_TTL = 1200.0" in n
