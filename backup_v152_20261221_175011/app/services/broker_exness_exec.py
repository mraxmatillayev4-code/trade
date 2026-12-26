"""v138: Exness Direct WebSocket navbat-ijro aylanmasi.

Render yoki Linux muhitidagi bot to'g'ridan-to'g'ri Exness MT5 serveriga ulanib
Navbatdagi OPEN/CLOSE/MODIFY buyruqlarini bajaradi.
Kompyuter o'chiq bo'lsa ham, MetaApi bo'lmasa ham 24/7 ishlaydi.

Eskirgan-buyruq himoyasi: OPEN 5 daqiqadan oshib qolgan bo'lsa — bajarilmasdan
"eskirgan" deb rad etiladi.
"""
from __future__ import annotations

import asyncio
import time

from app.core.logging import get_logger
from app.services import broker as brk
from app.services.broker_exness import ExnessDirectBridge

logger = get_logger("broker_exness_exec")

OPEN_TTL_S = 300.0        # OPEN shu vaqtdan keyin bajarilmaydi (eskirgan deb rad etiladi)
POLL_S = 1.0              # v151: Har 1 soniyada navbat tekshiriladi (tezkor ijro)
REPORT_EVERY_S = 5.0      # v151: Har 5 soniyada balans va pozitsiyalar yangilanadi

_STATE: dict = {"bridge": None, "key": "", "last_report": 0.0}


def _fresh_bridge(cfg: dict) -> ExnessDirectBridge | None:
    global _STATE
    login = cfg.get("login")
    password = brk.get_password(cfg)
    server = cfg.get("server") or "Exness-MT5Trial"
    if not login or not password:
        return None
    key = f"{login}|{password}|{server}"
    if _STATE.get("key") == key and _STATE.get("bridge"):
        return _STATE["bridge"]
    try:
        br = ExnessDirectBridge(int(login), str(password), str(server))
        _STATE = {"bridge": br, "key": key, "last_report": 0.0}
        return br
    except Exception as exc:
        logger.warning("[EXNESS-EXEC] Bridge yaratishda xato: %s", exc)
        return None


async def _maybe_report(session, cfg: dict, bridge: ExnessDirectBridge, items_count: int) -> None:
    """Hisob holatini yangilash (balans, equity, marja, pozitsiyalar)."""
    global _STATE
    now = time.time()
    if items_count == 0 and (now - float(_STATE.get("last_report") or 0.0)) < REPORT_EVERY_S:
        return
    try:
        info = await bridge.account_info()
        if not info:
            return
        poss = await bridge.positions()
        await brk.report(
            session, cfg.get("token") or "",
            balance=float(info.get("balance") or 0.0),
            equity=float(info.get("equity") or 0.0),
            free_margin=float(info.get("free_margin") or 0.0),
            leverage=info.get("leverage"),
            positions=poss,
            bridge_ver="exness-direct-v138",
        )
        _STATE["last_report"] = now
    except Exception as exc:  # noqa: BLE001
        logger.warning("[EXNESS-EXEC] report: %s", exc)


async def _ack_results(session, token: str, results: list[dict]) -> None:
    try:
        await brk.ack(session, token, results)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[EXNESS-EXEC] ack: %s", exc)


async def cycle_once(session) -> int:
    """Bitta aylana: navbatni tekshiradi, Exness'da buyruqlarni ijro etadi."""
    cfg = await brk.load_cfg(session)
    if not brk.is_exness(cfg) or not brk.is_ready(cfg):
        return 0

    bridge = _fresh_bridge(cfg)
    if bridge is None:
        return 0

    out = await brk._load_out(session)
    items = brk.pending_items(out)
    if not items:
        await _maybe_report(session, cfg, bridge, 0)
        return 0

    # Boshqa ko'priklar qayta olmasligi uchun 'sent' belgilanadi
    await brk.pull(session, cfg["token"])
    now = time.time()
    results: list[dict] = []
    n_done = 0

    for it in items:
        act = str(it.get("action") or "").upper()
        created = float(it.get("created_at") or 0.0)

        if act == "OPEN" and now - created > OPEN_TTL_S:
            results.append({"id": it["id"], "error": "ESKIRGAN (5 daqiqadan oshdi) — bajarilmadi"})
            logger.warning("[EXNESS-EXEC] OPEN #%s ESKIRGAN — rad", it["id"])
            continue

        if act == "OPEN":
            res = await bridge.open_market(
                str(it.get("symbol") or "XAUUSD"),
                str(it.get("side") or "BUY"),
                float(it.get("lot") or 0.01),
                sl=float(it.get("sl") or 0.0),
                tp=float(it.get("tp") or 0.0),
                comment=str(it.get("comment") or "SINO"),
            )
            if res.get("ok"):
                results.append({
                    "id": it["id"],
                    "ok": True,
                    "ticket": int(res.get("ticket") or 0),
                    "price": float(res.get("price") or 0.0),
                })
                n_done += 1
            else:
                results.append({"id": it["id"], "error": str(res.get("error") or "Xatolik")})

        elif act == "CLOSE":
            res = await bridge.close_by_comment(
                str(it.get("symbol") or "XAUUSD"),
                str(it.get("comment") or "SINO"),
                lot=float(it.get("lot") or 0.0),
                price=float(it.get("price") or 0.0),
            )
            if res.get("ok"):
                results.append({"id": it["id"], "ok": True, "ticket": 0, "price": float(res.get("price") or 0.0)})
                n_done += 1
            else:
                results.append({"id": it["id"], "ok": False, "error": str(res.get("error") or "Xatolik")})

        elif act == "MODIFY":
            res = await bridge.modify_sl(
                str(it.get("symbol") or "XAUUSD"),
                str(it.get("comment") or "SINO Lot2"),
                lot=float(it.get("lot") or 0.0),
                sl=float(it.get("sl") or 0.0),
            )
            if res.get("ok"):
                results.append({"id": it["id"], "ok": True})
                n_done += 1
            else:
                results.append({"id": it["id"], "ok": False, "error": str(res.get("error") or "Xatolik")})
        else:
            results.append({"id": it["id"], "error": "noma'lum amal"})

    await _ack_results(session, cfg["token"], results)
    await _maybe_report(session, cfg, bridge, len(items))
    logger.info("[EXNESS-EXEC] yakun: %d/%d bajarildi", n_done, len(items))
    return n_done


async def loop(session_factory) -> None:
    """Exness ijro aylanmasi — har POLL_S soniyada fonda ishlaydi."""
    logger.info("[EXNESS-EXEC] aylana ishga tushdi (%s s)", POLL_S)
    while True:
        try:
            async with session_factory() as session:
                await cycle_once(session)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("[EXNESS-EXEC] sikl: %s", exc)
        await asyncio.sleep(POLL_S)
