"""v74: BROKER ULANISHI (MetaTrader 5 — demo va real).

Bot Render'da (Linux) ishlaydi, MT5 terminal esa foydalanuvchining Windows
kompyuterida. Shuning uchun aloqa "ko'prik" (bridge) orqali:
  • bot  -> navbatga buyruq qo'yadi (OPEN / CLOSE);
  • kompyuterdagi `mt5_bridge.py` navbatni olib (pull), MT5 da bajarib,
    natijani qaytaradi (ack) va hisob holatini yuboradi (report).

Ma'lumot SystemLog ichida saqlanadi (kanallar/statistika kabi):
  component "broker"     -> ulanish sozlamalari (kind/login/parol/server/token)
  component "broker_out" -> buyruqlar navbati va natijalari
"""
from __future__ import annotations

import base64
import json
import secrets
import time
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.database.models.system import SystemLog

logger = get_logger(__name__)

COMPONENT = "broker"
OUT_COMPONENT = "broker_out"

KINDS = ("demo", "real")
ACTIONS = ("OPEN", "CLOSE", "MODIFY")
OUT_CAP = 200          # navbatda saqlanadigan oxirgi buyruqlar
RESEND_AFTER = 120.0   # sekund: yuborilgan, lekin tasdiqlanmagan buyruq qayta yuboriladi
STALE_AFTER = 120.0    # sekund: shu vaqtdan ko'p javob bo'lmasa — "aloqa yo'q"


# ------------------------------------------------------------------ yordamchi
async def _load(session: AsyncSession, component: str) -> dict:
    row = await session.scalar(
        select(SystemLog).where(SystemLog.component == component)
        .order_by(SystemLog.id.desc()).limit(1)
    )
    if not row or not row.message:
        return {}
    try:
        data = json.loads(row.message)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


async def _save(session: AsyncSession, component: str, data: dict) -> None:
    payload = json.dumps(data, ensure_ascii=False)
    row = await session.scalar(
        select(SystemLog).where(SystemLog.component == component)
        .order_by(SystemLog.id.desc()).limit(1)
    )
    if row:
        row.message = payload
    else:
        session.add(SystemLog(level="INFO", component=component, message=payload))
    await session.commit()


def new_token() -> str:
    return secrets.token_hex(12)


def _enc(pwd: str) -> str:
    return base64.b64encode((pwd or "").encode("utf-8")).decode()


def _dec(enc: str) -> str:
    try:
        b = base64.b64decode((enc or "").encode())
        d = b.decode("utf-8")
        if base64.b64encode(d.encode("utf-8")).decode() == enc:
            return d
        return enc
    except Exception:  # noqa: BLE001
        return enc


def get_password(cfg: dict | None) -> str:
    """Parolni qaytaradi (agar bazada base64 shifrlangan bo'lsa ochib beradi)."""
    if not cfg:
        return ""
    raw = str(cfg.get("password") or "")
    if not raw:
        return ""
    dec = _dec(raw)
    return dec if dec else raw


def mask_login(login: str | None) -> str:
    s = str(login or "")
    if len(s) <= 4:
        return s or "—"
    return s[:2] + "*" * (len(s) - 4) + s[-2:]


def kind_label(kind: str | None) -> str:
    return "DEMO (sinov hisobi)" if (kind or "").lower() != "real" else "REAL (haqiqiy hisob)"


# ------------------------------------------------------------------ sozlama
async def load_cfg(session: AsyncSession) -> dict:
    return await _load(session, COMPONENT)


async def save_cfg(session: AsyncSession, *, kind: str, login: str, password: str,
                   server: str, user_id: int | None = None, label: str = "") -> dict:
    """Broker ma'lumotlarini saqlaydi (parol base64 — fon ko'rinishida)."""
    old = await load_cfg(session)
    k = (kind or "demo").lower()
    cfg = {
        "kind": k if k in KINDS else "demo",
        "login": str(login or "").strip(),
        "password": _enc(password or ""),
        "server": str(server or "").strip(),
        "label": str(label or "").strip(),
        "token": old.get("token") or new_token(),
        "user_id": int(user_id if user_id is not None else (old.get("user_id") or 0)),
        "created_at": old.get("created_at") or datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "status": "kutish",
        "last_seen": 0.0,
        "balance": float(old.get("balance") or 0.0),
        "equity": float(old.get("equity") or 0.0),
        "positions": [],
        "bridge_ver": str(old.get("bridge_ver") or ""),
        "last_error": "",
    }
    await _save(session, COMPONENT, cfg)
    logger.info("[BRK] ulanish saqlandi: %s login=%s", cfg["kind"], mask_login(cfg["login"]))
    return cfg


async def clear(session: AsyncSession) -> None:
    await _save(session, COMPONENT, {})
    logger.info("[BRK] ulanish o'chirildi")


async def rotate_token(session: AsyncSession) -> str:
    cfg = await load_cfg(session)
    if not cfg:
        return ""
    cfg["token"] = new_token()
    cfg["updated_at"] = datetime.now(timezone.utc).isoformat()
    await _save(session, COMPONENT, cfg)
    return cfg["token"]


def creds(cfg: dict) -> dict:
    """Ko'prikka beriladigan ma'lumot (parol ochiq — faqat token bilan olinadi)."""
    return {
        "kind": cfg.get("kind") or "demo",
        "login": cfg.get("login") or "",
        "password": _dec(cfg.get("password") or ""),
        "server": cfg.get("server") or "",
        "symbol_suffix": cfg.get("symbol_suffix") or "",
    }


def is_ready(cfg: dict | None) -> bool:
    cfg = cfg or {}
    if cfg.get("provider") == "exness":
        return bool(cfg.get("login") and cfg.get("password") and cfg.get("server"))
    if cfg.get("provider") == "metaapi":
        return bool(cfg.get("api_token") and cfg.get("account_id"))
    return bool(cfg.get("token") and cfg.get("login") and cfg.get("password"))


def is_metaapi(cfg: dict | None) -> bool:
    return str((cfg or {}).get("provider") or "") == "metaapi"


def is_exness(cfg: dict | None) -> bool:
    return str((cfg or {}).get("provider") or "") == "exness"


async def save_cfg_exness(session: AsyncSession, *, kind: str, login: str | int, password: str,
                          server: str, user_id: int | None = None, label: str = "Exness",
                          balance: float | None = None, equity: float | None = None,
                          free_margin: float | None = None, leverage: int | None = None,
                          **extra) -> dict:
    """v138: Exness (bulut / MT5 Direct) ma'lumotlarini saqlaydi."""
    old = await load_cfg(session)
    k = (kind or "demo").lower()
    if not user_id:
        try:
            from app.core.config import get_settings
            stg = get_settings()
            for a in (stg.admin_id_list or []):
                if str(a).isdigit() and int(a) > 0:
                    user_id = int(a)
                    break
        except Exception:
            pass
    cfg = {
        "provider": "exness",
        "kind": k if k in KINDS else "demo",
        "login": str(login or "").strip(),
        "password": _enc(password or ""),
        "server": str(server or "").strip(),
        "label": str(label or "Exness").strip(),
        "token": old.get("token") or new_token(),
        "user_id": int(user_id if user_id is not None else (old.get("user_id") or 0)),
        "created_at": old.get("created_at") or datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "status": "ulangan",
        "auto_trade": bool(old.get("auto_trade", True)),
        "last_seen": time.time(),
        "balance": float(balance if balance is not None else (old.get("balance") or 0.0)),
        "equity": float(equity if equity is not None else (old.get("equity") or old.get("balance") or 0.0)),
        "free_margin": float(free_margin if free_margin is not None else (old.get("free_margin") or old.get("balance") or 0.0)),
        "leverage": int(leverage if leverage is not None else (old.get("leverage") or 100)),
        "positions": [],
        "bridge_ver": "exness-direct",
        "last_error": "",
    }
    await _save(session, COMPONENT, cfg)
    logger.info("[BRK] Exness saqlandi: %s login=%s server=%s", cfg["kind"], mask_login(cfg["login"]), cfg["server"])
    return cfg


async def notify_broker_error(error_msg: str, *, symbol: str = "", side: str = "",
                              lot: float = 0.0, balance: float = 0.0,
                              margin_needed: float = 0.0, free_margin: float = 0.0,
                              login: str = "", server: str = "") -> None:
    """Hisobda mablag' yetarli bo'lmaganda yoki broker rad etganda Telegramga ogohlantirish yuborish."""
    try:
        from app.services.channel_inbox import tell_admin
        if "Bozor yopiq" in error_msg:
            # v12: bozor yopiq — lot/balans haqida chalg'itmaymiz
            await tell_admin(
                "⏸ <b>BOZOR YOPIQ — SIGNAL BAJARILMADI</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                + (f"🪙 Juftlik: <b>{symbol} {side}</b>\n" if symbol else "")
                + (f"📦 Lot: <b>{lot:.2f}</b>\n" if lot > 0 else "")
                + "🚫 Sabab: Exness XAUUSD hozir savdoga yopiq.\n"
                + "🕒 Ochilish (UTC): yakshanba 23:01 dan, har kuni 21:58–23:00 tanaffus, "
                  "juma 21:58 da yopiladi. Bayram kunlari jadval o'zgaradi.\n"
                + "ℹ️ Pozitsiya ochilmadi, hisobga hech narsa tegmadi."
            )
            return
        lines = [
            "⚠️ <b>BROKER OGOHLANTIRISH — LOT OCHILMADI!</b>",
            "━━━━━━━━━━━━━━━━━━━━",
        ]
        if login:
            lines.append(f"🏦 Hisob: <code>{mask_login(login)}</code> ({server or 'Exness'})")
        if symbol:
            lines.append(f"🪙 Juftlik: <b>{symbol} {side}</b>")
        if lot > 0:
            lines.append(f"📦 Lot hajmi: <b>{lot:.2f} lot</b>")
        if balance > 0:
            lines.append(f"💵 Hisob balansi: <b>{balance:,.2f}$</b>")
        if free_margin > 0:
            lines.append(f"🛡 Erkin marja: <b>{free_margin:,.2f}$</b>")
        if margin_needed > 0:
            lines.append(f"🛑 Kerakli marja: <b>~{margin_needed:,.2f}$</b>")
        lines.append(f"❌ <b>Sabab:</b> {error_msg}")
        lines.append("\n💡 <i>Hisobingizni to'ldiring yoki «⚙️ Lot sozlamalari» bo'limidan lot hajmini/sonini kamaytiring.</i>")
        await tell_admin("\n".join(lines))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[BRK] notify error: %s", exc)


async def notify_balance_change(*, kind: str, amount: float, new_balance: float,
                                login: str = "", server: str = "", comment: str = "",
                                ticket: int = 0, user_id: int | None = None) -> None:
    """v154: Depozit yoki mablag' yechishda admin/user Telegramiga avtomatik AI xabari yuborish."""
    try:
        from app.services.channel_inbox import tell_admin
        from app.core.timeuz import format_tashkent
        now_uz = format_tashkent(datetime.now(timezone.utc))
        acc_str = mask_login(login)
        ticket_str = f"\n🎟 <b>Ticket:</b> <code>#{ticket}</code>" if ticket > 0 else ""
        comm_str = f"\n📝 <b>Izoh:</b> <i>{comment}</i>" if comment else ""
        if kind == "deposit":
            text = (
                f"💰 <b>EXNESS HISOBINGIZGA PUL KIRITILDI (DEPOZIT)!</b> 📥\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"➕ <b>Kiritilgan summa:</b> <b>+{amount:,.2f} USD</b>\n"
                f"💵 <b>Yangi balans:</b> <b>{new_balance:,.2f} USD</b>\n"
                f"🏦 <b>Hisob:</b> <code>{acc_str}</code> ({server or 'Exness'})"
                f"{ticket_str}{comm_str}\n"
                f"⏱ <b>Vaqt:</b> {now_uz}\n\n"
                f"🤖 <i>AI xabari: Hisobingiz muvaffaqiyatli to'ldirildi. Yangi balans hisobga olingan holda risk menejmenti va avto-savdo yangilandi!</i> ✨"
            )
        else:
            text = (
                f"💸 <b>EXNESS HISOBINGIZDAN PUL YECHILDI (CHIQARISH)!</b> 📤\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"➖ <b>Yechilgan summa:</b> <b>-{amount:,.2f} USD</b>\n"
                f"💵 <b>Yangi balans:</b> <b>{new_balance:,.2f} USD</b>\n"
                f"🏦 <b>Hisob:</b> <code>{acc_str}</code> ({server or 'Exness'})"
                f"{ticket_str}{comm_str}\n"
                f"⏱ <b>Vaqt:</b> {now_uz}\n\n"
                f"🤖 <i>AI xabari: Hisobingizdan mablag' yechib olish qayd etildi. Xavfsizlik uchun qolgan balans ({new_balance:,.2f}$) nazorat ostida.</i> 🛡"
            )
        await tell_admin(text, user_id=user_id)
        logger.info("[BRK] notify_balance_change yuborildi: kind=%s, amt=%.2f, user_id=%s", kind, amount, user_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[BRK] notify_balance_change: %s", exc)


async def save_cfg_metaapi(session: AsyncSession, *, kind: str, api_token: str,
                           account_id: str, user_id: int | None = None,
                           label: str = "MetaAPI") -> dict:
    """v119: MetaAPI (bulut) ta'minotchi ma'lumotlarini saqlaydi."""
    old = await load_cfg(session)
    k = (kind or "demo").lower()
    cfg = {
        "provider": "metaapi",
        "kind": k if k in KINDS else "demo",
        "api_token": str(api_token or "").strip(),
        "account_id": str(account_id or "").strip(),
        "login": str(old.get("login") or ""),
        "password": str(old.get("password") or ""),
        "server": str(old.get("server") or ""),
        "label": str(label or "MetaAPI").strip(),
        "token": old.get("token") or new_token(),
        "user_id": int(user_id if user_id is not None else (old.get("user_id") or 0)),
        "created_at": old.get("created_at") or datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "status": "kutish",
        # MetaAPI doimiy "ulangan" — real holat report bilan keladi
        "last_seen": 0.0,
        "balance": float(old.get("balance") or 0.0),
        "equity": float(old.get("equity") or 0.0),
        "positions": [],
        "bridge_ver": str(old.get("bridge_ver") or "") + ("|metaapi" if old.get("bridge_ver") else "metaapi"),
        "last_error": "",
    }
    await _save(session, COMPONENT, cfg)
    logger.info("[BRK] MetaAPI saqlandi: %s acc=%s", cfg["kind"], cfg["account_id"][:8] + "…")
    return cfg


def owner_id(cfg: dict | None) -> int:
    try:
        uid = int((cfg or {}).get("user_id") or 0)
        if uid > 0:
            return uid
    except (TypeError, ValueError):
        pass
    try:
        from app.core.config import get_settings
        stg = get_settings()
        for a in (stg.admin_id_list or []):
            if str(a).isdigit() and int(a) > 0:
                return int(a)
    except Exception:
        pass
    return 0


def link_state(cfg: dict | None) -> str:
    """Aloqa holati: 'ulangan' / 'aloqa yo`q' / 'ulanmagan'."""
    cfg = cfg or {}
    if not cfg.get("login"):
        return "ulanmagan"
    seen = float(cfg.get("last_seen") or 0.0)
    threshold = 120.0 if is_exness(cfg) else STALE_AFTER
    if seen and (time.time() - seen) <= threshold:
        return "ulangan"
    if seen:
        return "aloqa yo'q"
    return "ulanmoqda..." if is_exness(cfg) else "ko'prik kutilmoqda"


def status_text(cfg: dict | None) -> str:
    from app.core.timeuz import format_tashkent

    cfg = cfg or {}
    ex = is_exness(cfg)
    meta = is_metaapi(cfg)
    if not cfg.get("login") and not (meta and cfg.get("account_id")):
        return ("🏦 <b>BROKER ULANMAGAN</b>\n"
                "Ulash uchun: /broker yoki «🏦 Broker» tugmasi.")
    st = link_state(cfg)
    icon = {"ulangan": "🟢", "aloqa yo'q": "🟠",
            "ko'prik kutilmoqda": "🟡", "ulanmoqda...": "🟡"}.get(st, "⚪️")
    if ex:
        title = "🏦 <b>BROKER — ⚡️ Exness Direct (Bulut)</b>"
        login_ln = (f"Hisob: <code>{mask_login(cfg.get('login'))}</code> · Server: <code>{cfg.get('server') or 'Exness-MT5Trial'}</code>\n"
                    "☁️ <i>Bulutda to'g'ridan-to'g'ri (Kompyuter va MetaApi shart emas)</i>")
    elif meta:
        title = "🏦 <b>BROKER — ☁️ MetaAPI (bulut)</b>"
        login_ln = (f"Account: <code>{str(cfg.get('account_id') or '')[:8]}…</code>"
                    " · Kompyuter shart emas")
    else:
        title = "🏦 <b>BROKER (MetaTrader 5)</b>"
        login_ln = f"Login: <code>{mask_login(cfg.get('login'))}</code> · Server: {cfg.get('server') or '—'}"
    lines = [
        title,
        "━━━━━━━━━━━━━━━━",
        f"Hisob turi: <b>{kind_label(cfg.get('kind'))}</b>",
        login_ln,
        f"{icon} Aloqa: <b>{st}</b>",
    ]
    if cfg.get("last_seen"):
        try:
            _seen_dt = datetime.fromtimestamp(float(cfg["last_seen"]), tz=timezone.utc)
            lines.append(f"⏱ Oxirgi aloqa: {format_tashkent(_seen_dt)}")
        except Exception:  # noqa: BLE001
            pass
    if cfg.get("balance") is not None and cfg.get("balance") != "":
        lines.append(f"💵 Balans: <b>{float(cfg['balance']):,.2f}$</b>")
        lines.append(f"📊 Equity: <b>{float(cfg.get('equity') or cfg['balance']):,.2f}$</b>")
    if cfg.get("free_margin") is not None and cfg.get("free_margin") != "":
        lines.append(f"🛡 Erkin marja: <b>{float(cfg['free_margin']):,.2f}$</b>")
    if cfg.get("leverage"):
        lines.append(f"⚡️ Yelkasi (Leverage): <b>1:{cfg.get('leverage')}</b>")
    pos = cfg.get("positions") or []
    if pos:
        lines.append(f"📂 Ochiq pozitsiyalar: <b>{len(pos)} ta</b>")
    pend = int(cfg.get("pending") or 0)
    if pend:
        lines.append(f"📤 Kutilayotgan buyruq: <b>{pend} ta</b>")
    if cfg.get("last_error"):
        lines.append(f"⚠️ Ogohlantirish: <code>{str(cfg['last_error'])[:140]}</code>")
    return "\n".join(lines)


async def get_live_broker_price(session: AsyncSession, symbol: str = "XAUUSD") -> dict | None:
    """v138+: Agar Exness broker ulangan bo'lsa, undan jonli/oxirgi narxni oladi."""
    import asyncio
    cfg = await load_cfg(session)
    if not is_exness(cfg) or not is_ready(cfg):
        return None
    try:
        from app.services.broker_exness_exec import _STATE, _fresh_bridge
        bridge = None
        if _STATE.get("bridge") and _STATE["bridge"].client and _STATE["bridge"].client.is_connected:
            bridge = _STATE["bridge"]
        else:
            bridge = _fresh_bridge(cfg)
        return await asyncio.wait_for(bridge.get_price(symbol), timeout=6.0)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[BRK] get_live_broker_price xatosi: %s", exc)
        return None


async def get_broker_candles_df(session: AsyncSession, symbol: str = "XAUUSD", timeframe: str = "1m", count: int = 30):
    """v138+: Agar Exness broker ulangan bo'lsa, undan shamlarni oladi."""
    import asyncio
    cfg = await load_cfg(session)
    if not is_exness(cfg) or not is_ready(cfg):
        return None
    try:
        from app.services.broker_exness_exec import _STATE, _fresh_bridge
        bridge = None
        if _STATE.get("bridge") and _STATE["bridge"].client and _STATE["bridge"].client.is_connected:
            bridge = _STATE["bridge"]
        else:
            bridge = _fresh_bridge(cfg)
        return await asyncio.wait_for(bridge.get_candles_df(symbol, timeframe=timeframe, count=count), timeout=6.0)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[BRK] get_broker_candles_df: %s", exc)
        return None


# ------------------------------------------------------------------ navbat
async def _load_out(session: AsyncSession) -> dict:
    data = await _load(session, OUT_COMPONENT)
    items = data.get("items")
    return {"seq": int(data.get("seq") or 0), "items": items if isinstance(items, list) else []}


async def _save_out(session: AsyncSession, data: dict) -> None:
    items = list(data.get("items") or [])
    if len(items) > OUT_CAP:
        data = {"seq": data.get("seq") or 0, "items": items[-OUT_CAP:]}
    await _save(session, OUT_COMPONENT, data)


async def enqueue(session: AsyncSession, action: str, **fields) -> int:
    """Buyruqni navbatga qo'yadi (OPEN / CLOSE). id qaytaradi."""
    act = str(action or "").upper()
    if act not in ACTIONS:
        logger.warning("[BRK] noma'lum amal: %s", action)
        return 0
    try:
        from app.services.exness_trader import exness_owned
        if exness_owned(await load_cfg(session)):
            logger.info("[BRK] Exness yangi mt5_engine boshqaradi — eski navbat %s e'tiborsiz", act)
            return 0
    except Exception as exc:  # noqa: BLE001
        logger.debug("[BRK] owned tekshiruv: %s", exc)
    out = await _load_out(session)
    out["seq"] = int(out.get("seq") or 0) + 1
    item = {
        "id": out["seq"],
        "action": act,
        "created_at": time.time(),
        "state": "new",
        "attempts": 0,
        "ticket": 0,
        "price": 0.0,
        "error": "",
    }
    for k, v in (fields or {}).items():
        if v is not None:
            item[k] = v
    out["items"].append(item)
    await _save_out(session, out)
    logger.info("[BRK] navbatga: %s #%s %s", act, item["id"], fields)
    return int(item["id"])


def _sort_key(item: dict) -> float:
    try:
        return float(item.get("created_at") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def pending_items(out: dict, *, resend_after: float = RESEND_AFTER) -> list[dict]:
    """Hali bajarilmagan buyruqlar (yuborilgani eskirgan bo'lsa qayta yuboriladi)."""
    now = time.time()
    res: list[dict] = []
    for it in out.get("items") or []:
        st = str(it.get("state") or "new")
        if st in ("done", "failed"):
            continue
        if st == "sent" and (now - float(it.get("sent_at") or 0.0)) < resend_after:
            continue
        res.append(it)
    res.sort(key=_sort_key)
    return res[:20]


async def pull(session: AsyncSession, token: str) -> dict:
    """Ko'prik navbatni oladi (token bilan). Shu payt buyruqlar 'sent' bo'ladi."""
    cfg = await load_cfg(session)
    if not is_ready(cfg) or not token or token != cfg.get("token"):
        return {"ok": False, "error": "token noto'g'ri"}
    out = await _load_out(session)
    items = pending_items(out)
    now = time.time()
    ids = {int(i["id"]) for i in items}
    for it in out["items"]:
        if int(it.get("id") or 0) in ids:
            it["state"] = "sent"
            it["sent_at"] = now
            it["attempts"] = int(it.get("attempts") or 0) + 1
    if ids:
        await _save_out(session, out)
    return {
        "ok": True,
        "server_time": now,
        "creds": creds(cfg),
        "items": [dict(i) for i in items],
    }


async def ack(session: AsyncSession, token: str, results: list[dict]) -> dict:
    """Ko'prik natijalarni qaytaradi: ticket / narx / xato."""
    cfg = await load_cfg(session)
    if not is_ready(cfg) or not token or token != cfg.get("token"):
        return {"ok": False, "error": "token noto'g'ri"}
    out = await _load_out(session)
    by_id = {int(i.get("id") or 0): i for i in out["items"]}
    done = err = 0
    for r in results or []:
        try:
            rid = int(r.get("id") or 0)
        except (TypeError, ValueError):
            continue
        it = by_id.get(rid)
        if not it:
            continue
        if r.get("ok"):
            it["state"] = "done"
            it["ticket"] = int(r.get("ticket") or 0)
            it["price"] = float(r.get("price") or 0.0)
            it["error"] = ""
            done += 1
        else:
            it["state"] = "failed"
            it["error"] = str(r.get("error") or "")[:160]
            err += 1
    await _save_out(session, out)
    if done or err:
        logger.info("[BRK] natija: %d bajarildi, %d xato", done, err)
    return {"ok": True, "done": done, "failed": err}


async def report(session: AsyncSession, token: str, **data) -> dict:
    """Ko'prikdan hisob holati (balans/equity/pozitsiyalar/xato)."""
    cfg = await load_cfg(session)
    if not is_ready(cfg) or not token or token != cfg.get("token"):
        return {"ok": False, "error": "token noto'g'ri"}
    cfg["last_seen"] = time.time()
    cfg["status"] = "ulangan"
    if "balance" in data:
        cfg["balance"] = float(data.get("balance") or 0.0)
    if "equity" in data:
        cfg["equity"] = float(data.get("equity") or 0.0)
    if "free_margin" in data:
        cfg["free_margin"] = float(data.get("free_margin") or 0.0)
    if "leverage" in data:
        cfg["leverage"] = data.get("leverage")
    if "positions" in data:
        pos = data.get("positions") or []
        cfg["positions"] = pos if isinstance(pos, list) else []
    if "bridge_ver" in data:
        cfg["bridge_ver"] = str(data.get("bridge_ver") or "")[:20]
    cfg["last_error"] = str(data.get("error") or "")[:200]
    await _save(session, COMPONENT, cfg)
    return {"ok": True}


async def summary(session: AsyncSession) -> dict:
    """Qisqa holat (bot kartasi uchun)."""
    cfg = await load_cfg(session)
    out = await _load_out(session)
    cfg = dict(cfg or {})
    cfg["pending"] = len(pending_items(out))
    cfg["queue"] = len(out.get("items") or [])
    return cfg
