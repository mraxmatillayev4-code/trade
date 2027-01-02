"""v31: virtual savdo jadvallarini o'chirish (sqlite, idempotent)."""
import asyncio
import pytest

aiosqlite = pytest.importorskip("aiosqlite")
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402


def _run(coro):
    return asyncio.run(coro)


def test_drops_only_paper_tables_and_is_idempotent(tmp_path):
    from app.database import session as S

    async def scenario():
        eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'t.db'}")
        async with eng.begin() as c:
            await c.execute(text("CREATE TABLE paper_accounts (id INTEGER)"))
            await c.execute(text("CREATE TABLE paper_positions (id INTEGER)"))
            await c.execute(text("CREATE TABLE signals (id INTEGER)"))
            await c.execute(text("INSERT INTO signals VALUES (1)"))
        async with eng.begin() as c:
            first = await S.drop_legacy_paper_tables(c)
        async with eng.begin() as c:
            second = await S.drop_legacy_paper_tables(c)
            names = [r[0] for r in (await c.execute(text(
                "SELECT name FROM sqlite_master WHERE type='table'"))).all()]
            kept = (await c.execute(text("SELECT COUNT(*) FROM signals"))).scalar()
        await eng.dispose()
        return first, second, names, kept

    first, second, names, kept = _run(scenario())
    assert set(first) == {"paper_positions", "paper_accounts"}
    assert second == []
    assert "signals" in names and "paper_accounts" not in names
    assert kept == 1


def test_wipe_service_has_no_paper_refs():
    import inspect
    from app.services import wipe_service
    assert "paper" not in inspect.getsource(wipe_service).lower()
