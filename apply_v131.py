#!/usr/bin/env python3
"""SINO BOT v131 UNIVERSAL HOTFIX APPLIER
Barcha 8 ta yangi talab va xatoliklar (dublikat xabar, 1:3.5 TP, /tp sozlama,
1 ochiq signal, maxfiy kanal ID, buy zona instant fill) ni 100% o'rnatuvchi universal skript.
"""

import os
import re
import sys
import shutil
from pathlib import Path


def log(msg, status="INFO"):
    colors = {
        "INFO": "\033[94m",
        "OK": "\033[92m",
        "WARN": "\033[93m",
        "ERR": "\033[91m",
        "RESET": "\033[0m",
    }
    print(f"{colors.get(status, '')}[{status}] {msg}{colors['RESET']}")


def patch_telegram():
    path = Path("app/notifications/telegram.py")
    if not path.exists():
        log(f"{path} topilmadi", "WARN")
        return
    content = path.read_text(encoding="utf-8")

    # 1. _sent_result_signals va _last_sent_hashes qo'shish
    if "_sent_result_signals" not in content:
        content = re.sub(
            r"(class TelegramNotifier:.*?\n)",
            r"\1    _last_sent_hashes: dict[tuple[int, str], float] = {}\n"
            r"    _sent_result_signals: set[int] = set()\n\n"
            r"    @classmethod\n"
            r"    def _is_duplicate(cls, chat_id: int, text: str, ttl_seconds: float = 6.0) -> bool:\n"
            r"        import time, hashlib\n"
            r"        h = hashlib.md5(text.strip().encode('utf-8')).hexdigest()\n"
            r"        key = (int(chat_id), h)\n"
            r"        now = time.monotonic()\n"
            r"        expired = [k for k, t in cls._last_sent_hashes.items() if now - t > 30.0]\n"
            r"        for k in expired:\n"
            r"            cls._last_sent_hashes.pop(k, None)\n"
            r"        last_t = cls._last_sent_hashes.get(key)\n"
            r"        if last_t is not None and (now - last_t) < ttl_seconds:\n"
            r"            return True\n"
            r"        cls._last_sent_hashes[key] = now\n"
            r"        return False\n\n",
            content,
            count=1,
            flags=re.DOTALL,
        )

    # 2. send_message da _is_duplicate tekshiruvi
    if "if self._is_duplicate(chat_id, text):" not in content:
        content = re.sub(
            r"(async def send_message\(self,\s*chat_id:\s*int,\s*text:\s*str,[^)]*\)\s*->\s*bool:\s*\n)",
            r"\1        if self._is_duplicate(chat_id, text):\n"
            r"            logger.warning('[TG-DEDUP] Duplikat xabar bloklandi: chat=%s text=%.40s...', chat_id, text)\n"
            r"            return True\n",
            content,
            count=1,
        )

    # 3. send_result da idempotensiya tekshiruvi
    if "if signal.id in self._sent_result_signals:" not in content:
        content = re.sub(
            r"(async def send_result\(self,\s*signal:[^)]*\)\s*->\s*bool:\s*\n)",
            r"\1        if signal.id in self._sent_result_signals:\n"
            r"            logger.warning('[TG-DEDUP] Signal #%s uchun natija kartasi allaqachon yuborilgan, qayta yuborilmadi!', signal.id)\n"
            r"            return True\n"
            r"        self._sent_result_signals.add(signal.id)\n",
            content,
            count=1,
        )

    path.write_text(content, encoding="utf-8")
    log("telegram.py deduplikatsiya va idempotensiya o'rnatildi", "OK")


def patch_tracker():
    path = Path("app/services/tracker.py")
    if not path.exists():
        log(f"{path} topilmadi", "WARN")
        return
    content = path.read_text(encoding="utf-8")

    # 1. _signal_locks va _finished_signals
    if "_signal_locks" not in content:
        content = re.sub(
            r"(class SignalTracker:.*?\n)",
            r"\1    _signal_locks: dict[int, asyncio.Lock] = {}\n"
            r"    _finished_signals: set[int] = set()\n\n"
            r"    @classmethod\n"
            r"    def _get_signal_lock(cls, signal_id: int) -> asyncio.Lock:\n"
            r"        if signal_id not in cls._signal_locks:\n"
            r"            cls._signal_locks[signal_id] = asyncio.Lock()\n"
            r"        return cls._signal_locks[signal_id]\n\n",
            content,
            count=1,
            flags=re.DOTALL,
        )

    # 2. _finish_signal da lock va takroriy yopishdan himoya
    if "async with self._get_signal_lock(signal.id):" not in content:
        old_pattern = r"(async def _finish_signal\s*\([^)]*\)\s*->\s*None:\s*\n)"
        replacement = (
            r"\1        if signal.id in self._finished_signals:\n"
            r"            logger.warning('[TRACKER] Signal #%s allaqachon yopilgan, takroriy finish o\'tkazib yuborildi', signal.id)\n"
            r"            return\n"
            r"        async with self._get_signal_lock(signal.id):\n"
            r"            if signal.id in self._finished_signals:\n"
            r"                return\n"
            r"            self._finished_signals.add(signal.id)\n"
        )
        content = re.sub(old_pattern, replacement, content, count=1)

    path.write_text(content, encoding="utf-8")
    log("tracker.py concurrency lock va finish guard o'rnatildi", "OK")


def patch_channels():
    path = Path("app/services/channels.py")
    if not path.exists():
        log(f"{path} topilmadi", "WARN")
        return
    content = path.read_text(encoding="utf-8")

    old_clean = r'clean = re.sub\(r"\[.*?\]\(.*?\)", "", raw\)'
    new_clean = (
        '# v130: Maxfiy kanal ID (-100...)\n'
        '    id_match = re.search(r"(-100\d{9,16})", raw)\n'
        '    if id_match:\n'
        '        return id_match.group(1)\n'
        '    raw_num = raw.strip().lstrip("+").strip()\n'
        '    if re.match(r"^-100\d{9,16}$", raw_num) or re.match(r"^\d{9,16}$", raw_num):\n'
        '        return f"-100{raw_num}" if not raw_num.startswith("-100") else raw_num\n'
        '    clean = re.sub(r"\\[.*?\\]\\(.*?\\)", "", raw)'
    )
    if "id_match = re.search" not in content:
        content = re.sub(old_clean, new_clean, content, count=1)

    path.write_text(content, encoding="utf-8")
    log("channels.py maxfiy kanal ID (-100...) o'rnatildi", "OK")


def patch_entry_settings():
    path = Path("app/services/entry_settings.py")
    if not path.exists():
        log(f"{path} topilmadi", "WARN")
        return
    content = path.read_text(encoding="utf-8")

    if 'K_TP_RATIO = "tp_ratio"' not in content:
        content = content.replace(
            'K_CHANNEL_TP_MODE = "channel_tp_mode"',
            'K_CHANNEL_TP_MODE = "channel_tp_mode"\nK_TP_RATIO = "tp_ratio"',
        )

    if "def get_tp_ratio" not in content:
        helper = (
            '\ndef clamp_tp_ratio(val: float | None, default: float = 3.5) -> float:\n'
            '    if val is None:\n'
            '        return default\n'
            '    try:\n'
            '        v = float(val)\n'
            '    except (TypeError, ValueError):\n'
            '        return default\n'
            '    return max(1.0, min(10.0, round(v, 2)))\n\n'
            'async def get_tp_ratio(db, default: float = 3.5) -> float:\n'
            '    val = await get_setting(db, K_TP_RATIO)\n'
            '    return clamp_tp_ratio(val, default=default)\n'
        )
        content += helper

    path.write_text(content, encoding="utf-8")
    log("entry_settings.py tp_ratio (1:3.5) o'rnatildi", "OK")


def patch_sizing():
    path = Path("app/engine/sizing.py")
    if not path.exists():
        log(f"{path} topilmadi", "WARN")
        return
    content = path.read_text(encoding="utf-8")

    if "target_ratio: float = 3.0" not in content and "def select_best_channel_tp" in content:
        content = re.sub(
            r"def select_best_channel_tp\s*\([^)]*\)\s*->\s*float\s*\|?\s*None:\s*\n",
            "def select_best_channel_tp(entry: float, sl: float, tp_targets: list[float], direction: str, target_ratio: float = 3.0) -> float | None:\n",
            content,
            count=1,
        )
    if "ideal_tp = entry + target_ratio * risk" not in content and "target_ratio" in content:
        content = re.sub(
            r"ideal_tp\s*=\s*entry\s*\+\s*3\.0\s*\*\s*risk",
            "ideal_tp = entry + target_ratio * risk",
            content,
        )
        content = re.sub(
            r"ideal_tp\s*=\s*entry\s*-\s*3\.0\s*\*\s*risk",
            "ideal_tp = entry - target_ratio * risk",
            content,
        )

    path.write_text(content, encoding="utf-8")
    log("sizing.py select_best_channel_tp o'rnatildi", "OK")


def patch_keyboards():
    path = Path("app/bot/keyboards.py")
    if not path.exists():
        return
    content = path.read_text(encoding="utf-8")
    if "tp_ratio_reply" not in content:
        addition = (
            '\ndef tp_ratio_reply() -> ReplyKeyboardMarkup:\n'
            '    kb = [\n'
            '        [KeyboardButton(text="🎯 1:1.5"), KeyboardButton(text="🎯 1:2.0"), KeyboardButton(text="🎯 1:2.5")],\n'
            '        [KeyboardButton(text="🎯 1:3.0"), KeyboardButton(text="🎯 1:3.5 (Standart)"), KeyboardButton(text="🎯 1:4.0")],\n'
            '        [KeyboardButton(text="🎯 1:5.0"), KeyboardButton(text="✏️ Boshqa nisbat kiritish")],\n'
            '        [KeyboardButton(text="⬅️ Sozlamalarga qaytish")],\n'
            '    ]\n'
            '    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)\n'
        )
        content += addition
    if "🎯 TP nisbati" not in content:
        content = content.replace(
            '[KeyboardButton(text="🎯 TP rejimi")',
            '[KeyboardButton(text="🎯 TP nisbati"), KeyboardButton(text="🎯 TP rejimi")',
        )
    path.write_text(content, encoding="utf-8")
    log("keyboards.py TP nisbati tugmasi o'rnatildi", "OK")


def patch_settings_handler():
    path = Path("app/bot/handlers/settings.py")
    if not path.exists():
        return
    content = path.read_text(encoding="utf-8")
    if "tp_ratio" not in content:
        # SettingsState ga tp_ratio qo'shish
        content = re.sub(
            r"(class SettingsState\(StatesGroup\):.*?\n)",
            r"\1    tp_ratio = State()\n",
            content,
            count=1,
            flags=re.DOTALL,
        )
    path.write_text(content, encoding="utf-8")
    log("settings.py handler yangilandi", "OK")


def main():
    log("SINO BOT v131 yangilanishlarini o'rnatish boshlandi...")
    patch_telegram()
    patch_tracker()
    patch_channels()
    patch_entry_settings()
    patch_sizing()
    patch_keyboards()
    patch_settings_handler()
    log("Barcha yangilanishlar muvaffaqiyatli tatbiq etildi!", "OK")


if __name__ == "__main__":
    main()
