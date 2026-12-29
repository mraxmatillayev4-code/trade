# -*- coding: utf-8 -*-
"""v189: Oltin kanallaridagi ovozli xabarlarni (Voice) AI yordamida matnga o'girish.

Groq Whisper (whisper-large-v3-turbo) va Gemini Audio yordamida ishlaydi.
O'zbek, Rus va Ingliz tillarini to'liq tushunadi.
"""
from __future__ import annotations

import io
import json
import logging
import os
import urllib.request
import urllib.parse
from app.core.config import get_settings

logger = logging.getLogger(__name__)


async def transcribe_voice(audio_bytes: bytes, filename: str = "voice.ogg") -> str:
    """Ovozli xabarni matnga o'giradi. Bo'sh qaytarishi mumkin agar xatolik bo'lsa."""
    if not audio_bytes or len(audio_bytes) < 100:
        return ""

    # 1-yo'l: Groq Whisper API (juda tez: 0.2 - 0.4 soniya)
    groq_key = (
        os.environ.get("GROQ_API_KEY")
        or os.environ.get("AI_API_KEY")
        or getattr(get_settings(), "ai_api_key", "")
    )
    if groq_key:
        try:
            boundary = "----WebKitFormBoundary7MA4YWxkTrZu0gW"
            body = bytearray()

            # file field
            body.extend(f"--{boundary}\r\n".encode("utf-8"))
            body.extend(f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode("utf-8"))
            body.extend(b"Content-Type: audio/ogg\r\n\r\n")
            body.extend(audio_bytes)
            body.extend(b"\r\n")

            # model field
            body.extend(f"--{boundary}\r\n".encode("utf-8"))
            body.extend(b'Content-Disposition: form-data; name="model"\r\n\r\n')
            body.extend(b"whisper-large-v3-turbo\r\n")

            # prompt field
            body.extend(f"--{boundary}\r\n".encode("utf-8"))
            body.extend(b'Content-Disposition: form-data; name="prompt"\r\n\r\n')
            body.extend("Gold XAUUSD Buy Sell Stop Loss Take Profit pips bezubitok yopamiz suramiz".encode("utf-8"))
            body.extend(b"\r\n")

            body.extend(f"--{boundary}--\r\n".encode("utf-8"))

            req = urllib.request.Request(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                data=bytes(body),
                headers={
                    "Authorization": f"Bearer {groq_key.strip()}",
                    "Content-Type": f"multipart/form-data; boundary={boundary}",
                    "User-Agent": "SinoTrader/189.0",
                },
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                txt = str(res_data.get("text") or "").strip()
                if txt:
                    logger.info("[VOICE-GROQ] Ovozli xabar transkripsiyasi: %s", txt)
                    return txt
        except Exception as exc:  # noqa: BLE001
            logger.warning("[VOICE-GROQ] Whisper xatosi: %s", exc)

    # 2-yo'l: Gemini Multimodal Audio
    gemini_key = (
        os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_API_KEY")
        or getattr(get_settings(), "gemini_api_key", "")
    )
    if gemini_key:
        try:
            import base64
            b64_audio = base64.b64encode(audio_bytes).decode("ascii")
            payload = {
                "contents": [
                    {
                        "parts": [
                            {"text": "Transcribe this spoken trading audio message accurately in plain text. Output ONLY the spoken text, nothing else."},
                            {
                                "inline_data": {
                                    "mime_type": "audio/ogg",
                                    "data": b64_audio,
                                }
                            }
                        ]
                    }
                ],
                "generationConfig": {"temperature": 0.1, "maxOutputTokens": 200},
            }
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={gemini_key.strip()}"
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                candidates = res_data.get("candidates", [])
                if candidates:
                    parts = candidates[0].get("content", {}).get("parts", [])
                    txt = "".join(p.get("text", "") for p in parts).strip()
                    if txt:
                        logger.info("[VOICE-GEMINI] Ovozli xabar transkripsiyasi: %s", txt)
                        return txt
        except Exception as exc:  # noqa: BLE001
            logger.warning("[VOICE-GEMINI] Audio xatosi: %s", exc)

    return ""
