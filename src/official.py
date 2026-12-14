"""Офіційні дані Закарпатського ЦГМ (gmc.uzhgorod.ua/lavina.php):
реальна висота снігу на метеопості Драгобрат, офіційний рівень лавинної небезпеки
для високогір'я східної частини області (де Драгобрат) і донесення про сходження лавин.

Сторінка — текст штормових попереджень у cp1251. Будь-яка помилка → None (сайт працює й без цього).
"""
from __future__ import annotations

import html
import logging
import re
from datetime import date, datetime, timedelta

import requests

log = logging.getLogger("dragobrat.official")
URL = "http://gmc.uzhgorod.ua/lavina.php"
LEVEL_NAMES = {1: "низька", 2: "помірна", 3: "значна", 4: "висока", 5: "дуже висока"}
MONTHS = {"січня": 1, "лютого": 2, "березня": 3, "квітня": 4, "травня": 5, "червня": 6, "липня": 7,
          "серпня": 8, "вересня": 9, "жовтня": 10, "листопада": 11, "грудня": 12}
_ENTRY = re.compile(r"Дата і час випуску:\s*(\d{2}\.\d{2}\.\d{4})\s+(\d{2}:\d{2})")
_DEPTH = re.compile(r"\(\s*Драгобрат\s*\)\s*[-–—]\s*(\d{1,3})\s*см")
_LEVEL = re.compile(r"(\d{1,2})(?:\s*[-–]\s*(\d{1,2}))?\s+(" + "|".join(MONTHS) + r")[^()]*?\((\d)\s*р[іi]вень\)")


def to_text(raw_html: str) -> str:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", raw_html, flags=re.S | re.I)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t)


def split_entries(text: str) -> list[dict]:
    """Записи від найновішого: [{issued: datetime, text: str}]."""
    marks = list(_ENTRY.finditer(text))
    out = []
    for k, m in enumerate(marks):
        end = marks[k + 1].start() if k + 1 < len(marks) else len(text)
        try:
            issued = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%d.%m.%Y %H:%M")
        except ValueError:
            continue
        out.append({"issued": issued, "text": text[m.end():end]})
    out.sort(key=lambda e: e["issued"], reverse=True)
    return out


def _date_for(day: int, month: int, issued: datetime) -> date | None:
    year = issued.year + (1 if month < issued.month - 6 else 0)   # грудень → січень наступного року
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse(text: str, today: date) -> dict:
    entries = split_entries(text)
    res: dict = {"source": URL, "avalanche": {}, "events": []}
    # висота снігу — з найновішого запису, де вона є
    for e in entries:
        m = _DEPTH.search(e["text"])
        if m:
            res["snow_depth_cm"] = int(m.group(1))
            res["snow_depth_issued"] = e["issued"].isoformat(timespec="minutes")
            break
    # офіційний рівень лавинної небезпеки для сходу області; новіший запис перекриває старіший
    for e in reversed(entries):   # від старого до нового
        if "східн" not in e["text"]:
            continue
        for m in _LEVEL.finditer(e["text"]):
            d1, d2, mon, lvl = int(m.group(1)), m.group(2), MONTHS[m.group(3)], int(m.group(4))
            # фрагмент має стосуватись саме сходу (не «західної та центральної»)
            frag = m.group(0)
            if ("захiдн" in frag or "західн" in frag) and "східн" not in frag:
                continue
            for d in range(d1, (int(d2) if d2 else d1) + 1):
                dd = _date_for(d, mon, e["issued"])
                if dd and lvl in LEVEL_NAMES:
                    res["avalanche"][dd.isoformat()] = {"level": lvl, "name": LEVEL_NAMES[lvl],
                                                        "issued": e["issued"].isoformat(timespec="minutes")}
    # донесення про сходження лавин на Драгобраті за останні 2 доби
    for e in entries:
        if e["issued"].date() < today - timedelta(days=2):
            break
        if "Драгобрат" in e["text"] and re.search(r"сходження\s+сн[іi]гової\s+лавини|сх[іi]д\s+сн[іi]гової\s+лавини", e["text"]):
            sent = re.search(r"[^.]*сходження сн[іi]гової лавини[^.]*\.", e["text"])
            res["events"].append({"issued": e["issued"].isoformat(timespec="minutes"),
                                  "text": (sent.group(0).strip() if sent else "На Драгобраті зійшла лавина.")[:300]})
    return res


def fetch(today: date, timeout: float = 20) -> dict | None:
    try:
        r = requests.get(URL, timeout=timeout, headers={"User-Agent": "dragobrat-weather/1.0"})
        if r.status_code != 200:
            log.warning("ЦГМ: HTTP %s", r.status_code)
            return None
        text = to_text(r.content.decode("cp1251", errors="replace"))
        res = parse(text, today)
        log.info("ЦГМ: сніг на Драгобраті %s см, офіційних лавинних прогнозів: %d",
                 res.get("snow_depth_cm", "—"), len(res["avalanche"]))
        return res
    except (requests.RequestException, ValueError) as e:
        log.warning("ЦГМ недоступний: %s", e)
        return None


def merge_with_cache(fresh: dict | None, cached: dict | None, today: date, max_age_days: int = 3) -> dict | None:
    """Свіжі дані або (якщо сайт ЦГМ не відповів) кеш зі state, не старший за max_age_days."""
    if fresh and (fresh.get("snow_depth_cm") is not None or fresh.get("avalanche")):
        return fresh
    if cached and cached.get("snow_depth_issued"):
        issued = datetime.fromisoformat(cached["snow_depth_issued"]).date()
        if (today - issued).days <= max_age_days:
            return cached | {"from_cache": True}
    return None
