import asyncio
from datetime import datetime, timezone
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from app.database.base import Base
from app.database.models.signal import Signal
from app.database.models.paper import PaperAccount, PaperPosition
from app.core.enums import PaperStatus
from app.paper_trading.engine import PaperEngine
from app.services.tracker import SignalTracker
from app.core.config import Settings
from app.services import lot_settings as LS
from app.services import channel_inbox as CI

async def full_system_test():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    
    Session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    CI.async_session_factory = Session
    pe = PaperEngine()
    CI._paper = pe
    settings = Settings()
    tracker = SignalTracker(pe, settings)
    
    print("================================================================")
    print("TEST 1: KANALNING '+ 60 pips ✔️' XABARI BITIMNI YOPMASLIGI")
    print("================================================================")
    async with Session() as session:
        acc = PaperAccount(user_id=1, initial_balance=1000.0, balance=1000.0)
        session.add(acc)
        sig1 = Signal(
            symbol="XAUUSDT", direction="SELL", entry=3736.50, sl=3741.00,
            tp1=3730.00, tp2=3726.00, tp3=3715.00, score=85.0, confidence=85.0,
            is_active=True, status="OPEN", entry_status="FILLED", timeframe="M5",
            source_channel="JAVA_FX", created_at=datetime.now(timezone.utc)
        )
        session.add(sig1)
        await session.commit()
        
        await pe.open_for_signal(session, sig1, [1])
        open_p = await pe.open_positions(session, signal_id=sig1.id)
        assert len(open_p) == 4, f"Kutilgan: 4 lot, haqiqiy: {len(open_p)}"
        print("1. Signal ochildi: 4 ta lot (2 ta 1-qism, 2 ta 2-qism)")
        
        # Kanal '+ 60 pips ✔️' xabarini tashladi
        res = await CI._run(
            ch={"username": "java_fx"}, text="+ 60 pips ✔️", image_bytes=None,
            msg_id=101, chat_id=-1001234567, title="JAVA FX", username="java_fx",
            grouped_id=None, reply_to=None, require_listed=False
        )
        assert res == "not_signal", f"Kutilgan: not_signal, haqiqiy: {res}"
        open_after_msg = await pe.open_positions(session, signal_id=sig1.id)
        assert len(open_after_msg) == 4, "Bitimlar yopilmasligi shart!"
        print("2. '+ 60 pips ✔️' kelganda bitimlar YOPILMADI! 4 ta lot ham ochiq qoldi!")

    print("\n================================================================")
    print("TEST 2: +50 PIPDA 1-QISMNI YOPISH VA 2-QISMNI BREAKEVENGA SURISH")
    print("================================================================")
    async with Session() as session:
        sig = await session.get(Signal, sig1.id)
        # Narx +40 pipga tushdi (3732.50) -> Hali 50 pip bo'lmadi
        await tracker.live_tick(session, sig, 3732.50)
        p_40 = await pe.open_positions(session, signal_id=sig.id)
        assert len(p_40) == 4, "+40 pipda 4 lot ochiq turishi kerak"
        print("1. +40 pipda (3732.50): Hamma 4 ta lot ochiq turibdi")

        # Narx +55 pipga tushdi (3731.00) -> 1-qism yopilishi va 2-qism BE ga o'tishi kerak!
        await tracker.live_tick(session, sig, 3731.00)
        p_55 = await pe.open_positions(session, signal_id=sig.id)
        assert len(p_55) == 2, f"1-qism yopilgach 2 lot qolishi kerak, haqiqiy: {len(p_55)}"
        for p in p_55:
            assert p.stage == 11, f"2-qism stage=11 bo'lishi kerak, haqiqiy: {p.stage}"
            assert p.sl == 3736.50, f"2-qism SL kirishga surilishi kerak, haqiqiy: {p.sl}"
            assert p.sl_moved_to_be is True, "sl_moved_to_be True bo'lishi kerak"
        
        acc_now = await session.get(PaperAccount, 1)
        assert acc_now.balance == 1010.0, f"Balans 1010.0 bo'lishi kerak, haqiqiy: {acc_now.balance}"
        print(f"2. +50 pipda: 1-qism (2 lot) yopildi! Foyda: +10.00$ naqd qilindi (Balans: {acc_now.balance}$)")
        print(f"3. 2-qism (2 lot) stopi kirish narxiga surildi: SL = {p_55[0].sl} (Breakeven zararsiz)")

    print("\n================================================================")
    print("TEST 3: NARX ORQAGA QAYTGANDA (RETEST) 2-QISMNI 0$ BILAN YOPISH")
    print("================================================================")
    async with Session() as session:
        sig = await session.get(Signal, sig1.id)
        # Narx orqaga qaytib 3736.50 (entry / BE) ga urildi
        await tracker.live_tick(session, sig, 3736.50)
        p_be = await pe.open_positions(session, signal_id=sig.id)
        assert len(p_be) == 0, "BE urilgach barcha lotlar yopilishi kerak"
        
        acc_end = await session.get(PaperAccount, 1)
        sig_end = await session.get(Signal, sig1.id)
        assert acc_end.balance == 1010.0, f"Balans kamaymasligi kerak: {acc_end.balance}"
        assert sig_end.result == "WIN", f"Signal natijasi WIN bo'lishi kerak: {sig_end.result}"
        assert sig_end.close_reason == "1-QISM 50P, 2-QISM BE", f"Kutilgan reason xato: {sig_end.close_reason}"
        print(f"1. Narx kirish narxiga (3736.50) qaytganda 2-qism 0.00$ bilan zararsiz yopildi!")
        print(f"2. Yakuniy hisob balansi: {acc_end.balance}$ (1-qismdan olingan 10$ foyda to'liq saqlandi)")
        print(f"3. Signal yopilish sababi: '{sig_end.close_reason}'")

    print("\n================================================================")
    print("TEST 4: KANALNING HAQIQIY YOPISH BUYRUG'I ('Yopamiz')")
    print("================================================================")
    async with Session() as session:
        sig2 = Signal(
            symbol="XAUUSDT", direction="BUY", entry=3730.00, sl=3725.00,
            tp1=3740.00, tp2=3745.00, tp3=3750.00, score=85.0, confidence=85.0,
            is_active=True, status="OPEN", entry_status="FILLED", timeframe="M5",
            source_channel="JAVA_FX", created_at=datetime.now(timezone.utc)
        )
        session.add(sig2)
        await session.commit()
        await pe.open_for_signal(session, sig2, [1])
        open_2 = await pe.open_positions(session, signal_id=sig2.id)
        assert len(open_2) == 4
        print(f"1. Yangi BUY signali ochildi (4 ta lot)")

        # Kanal haqiqiy yopish buyrug'i yubordi
        res_close = await CI._run(
            ch={"username": "java_fx"}, text="Yopamiz", image_bytes=None,
            msg_id=202, chat_id=-1001234567, title="JAVA FX", username="java_fx",
            grouped_id=None, reply_to=None, require_listed=False
        )
        assert res_close == "closed"
        open_after_close = await pe.open_positions(session, signal_id=sig2.id)
        assert len(open_after_close) == 0
        print("2. 'Yopamiz' kelganda barcha ochiq bitimlar to'g'ri yopildi!")

    print("\n================================================================")
    print("BARCHA VIRTUAL SINOVLAR 100% MUVAFFAQISHLI O'TDI!")
    print("================================================================")

if __name__ == "__main__":
    asyncio.run(full_system_test())
