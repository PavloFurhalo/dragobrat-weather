"""Мінімальний клієнт Telegram Bot API (тільки надсилання)."""
from __future__ import annotations

import logging
import os
import time as _time
from pathlib import Path

import requests

log = logging.getLogger("dragobrat.telegram")
CAPTION_LIMIT = 1024
TEXT_LIMIT = 4096


class Telegram:
    def __init__(self, token: str | None, chat_id: str | None, session: requests.Session | None = None,
                 sleep=_time.sleep):
        self.token = (token or "").strip()
        self.chat_id = (chat_id or "").strip()
        self.session = session or requests.Session()
        self.sleep = sleep

    @classmethod
    def from_env(cls) -> "Telegram":
        return cls(os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID"))

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    def _post(self, method: str, data: dict, files: dict | None = None, retries: int = 3) -> bool:
        url = f"https://api.telegram.org/bot{self.token}/{method}"
        for attempt in range(1, retries + 1):
            try:
                if files:
                    # файл треба відкривати заново на кожну спробу
                    with open(files["photo"], "rb") as fh:
                        r = self.session.post(url, data=data, files={"photo": fh}, timeout=60)
                else:
                    r = self.session.post(url, data=data, timeout=30)
                body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
                if r.status_code == 200 and body.get("ok"):
                    return True
                desc = body.get("description", r.text[:200])
                if r.status_code == 429:
                    wait = int(body.get("parameters", {}).get("retry_after", 5))
                    log.warning("Telegram просить зачекати %d с", wait)
                    self.sleep(min(wait, 60))
                    continue
                if 400 <= r.status_code < 500:
                    # токен не логуємо
                    log.error("Telegram %s відхилив запит: %s %s", method, r.status_code, desc)
                    return False
                log.warning("Telegram %s: HTTP %s %s (спроба %d)", method, r.status_code, desc, attempt)
            except requests.RequestException as e:
                log.warning("Telegram %s: мережева помилка %s (спроба %d)", method, type(e).__name__, attempt)
            self.sleep(2 * attempt)
        return False

    def send_message(self, text: str) -> bool:
        return self._post("sendMessage", {
            "chat_id": self.chat_id, "text": text[:TEXT_LIMIT], "parse_mode": "HTML",
            "disable_web_page_preview": "true"})

    def send_photo(self, path: str | Path, caption: str = "") -> bool:
        return self._post("sendPhoto", {"chat_id": self.chat_id, "caption": caption[:CAPTION_LIMIT],
                                        "parse_mode": "HTML"}, files={"photo": str(path)})

    def send(self, text: str, photo: str | Path | None = None) -> bool:
        """Текст + необов'язкове фото. Довгий текст іде окремим повідомленням після фото."""
        if not photo:
            return self.send_message(text)
        if len(text) <= CAPTION_LIMIT:
            return self.send_photo(photo, text)
        if not self.send_photo(photo, ""):
            log.warning("Фото не надіслалось — шлю лише текст")
        return self.send_message(text)
