"""Спільні допоміжні функції: конфіг, час, українські назви, коди погоди."""
from __future__ import annotations

import logging
import math
import os
from datetime import date, datetime, time
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("dragobrat")

WEEKDAYS = ["понеділок", "вівторок", "середа", "четвер", "пʼятниця", "субота", "неділя"]
WEEKDAYS_SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"]

# WMO weather codes → (емодзі, опис)
WEATHER_CODES = {
    0: ("☀️", "ясно"),
    1: ("🌤", "переважно ясно"),
    2: ("⛅", "мінлива хмарність"),
    3: ("☁️", "хмарно"),
    45: ("🌫", "туман"),
    48: ("🌫", "туман з інеєм"),
    51: ("🌦", "слабка мряка"),
    53: ("🌦", "мряка"),
    55: ("🌧", "сильна мряка"),
    56: ("🌧", "крижана мряка"),
    57: ("🌧", "сильна крижана мряка"),
    61: ("🌧", "слабкий дощ"),
    63: ("🌧", "дощ"),
    65: ("🌧", "сильний дощ"),
    66: ("🧊", "крижаний дощ"),
    67: ("🧊", "сильний крижаний дощ"),
    71: ("🌨", "слабкий сніг"),
    73: ("🌨", "сніг"),
    75: ("❄️", "сильний сніг"),
    77: ("🌨", "снігова крупа"),
    80: ("🌦", "слабкі зливи"),
    81: ("🌧", "зливи"),
    82: ("⛈", "сильні зливи"),
    85: ("🌨", "снігові зливи"),
    86: ("❄️", "сильні снігові зливи"),
    95: ("⛈", "гроза"),
    96: ("⛈", "гроза з градом"),
    99: ("⛈", "сильна гроза з градом"),
}

WIND_DIRS = ["Пн", "ПнСх", "Сх", "ПдСх", "Пд", "ПдЗх", "Зх", "ПнЗх"]


def load_config(path: str | Path | None = None) -> dict:
    path = Path(path) if path else ROOT / "config.yaml"
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    cfg["watched_dates"] = [str(d) for d in (cfg.get("watched_dates") or [])]
    return cfg


def tz(cfg: dict) -> ZoneInfo:
    return ZoneInfo(cfg["location"]["timezone"])


def now_local(cfg: dict, override: str | None = None) -> datetime:
    """Поточний місцевий час без tzinfo (як і часи в Open-Meteo з timezone=...)."""
    if override:
        return datetime.fromisoformat(override).replace(tzinfo=None)
    return datetime.now(tz(cfg)).replace(tzinfo=None, microsecond=0)


def parse_hhmm(s: str) -> time:
    h, m = str(s).split(":")
    return time(int(h), int(m))


def in_quiet_hours(now: datetime, cfg: dict) -> bool:
    q = (cfg.get("notifications") or {}).get("quiet_hours") or {}
    if not q:
        return False
    start, end = parse_hhmm(q["start"]), parse_hhmm(q["end"])
    t = now.time()
    if start <= end:
        return start <= t < end
    return t >= start or t < end  # через північ


def site_url(cfg: dict) -> str:
    url = (cfg.get("site_url") or os.environ.get("SITE_URL") or "").strip()
    if not url:
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        if "/" in repo:
            owner, name = repo.split("/", 1)
            if name.lower() == f"{owner.lower()}.github.io":
                url = f"https://{owner.lower()}.github.io/"
            else:
                url = f"https://{owner.lower()}.github.io/{name}/"
    if url and not url.endswith("/"):
        url += "/"
    return url


def fmt_date(d: date) -> str:
    return f"{d.day:02d}.{d.month:02d}"


def day_name(d: date, short: bool = False) -> str:
    return (WEEKDAYS_SHORT if short else WEEKDAYS)[d.weekday()]


def fmt_day(d: date, short: bool = True) -> str:
    return f"{day_name(d, short)} {fmt_date(d)}"


def fmt_temp(t: float | None) -> str:
    if t is None:
        return "—"
    v = round(t)
    if v == 0:
        return "0°"
    return f"{'+' if v > 0 else '−'}{abs(v)}°"


def fmt_num(x: float | None, nd: int = 0, unit: str = "") -> str:
    if x is None:
        return "—"
    s = f"{x:.{nd}f}".replace("-", "−")
    return f"{s}{unit}"


def wind_dir(deg: float | None) -> str:
    if deg is None:
        return "—"
    return WIND_DIRS[int(((deg % 360) + 22.5) // 45) % 8]


def weather_info(code: float | None) -> tuple[str, str]:
    if code is None:
        return ("·", "немає даних")
    return WEATHER_CODES.get(int(code), ("·", f"код {int(code)}"))


def clean(values: Iterable) -> list[float]:
    """Лише числові, не-None, не-NaN значення."""
    out = []
    for v in values:
        if v is None:
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if not math.isnan(f):
            out.append(f)
    return out


def mean(values: Iterable) -> float | None:
    v = clean(values)
    return sum(v) / len(v) if v else None


def vmax(values: Iterable) -> float | None:
    v = clean(values)
    return max(v) if v else None


def vmin(values: Iterable) -> float | None:
    v = clean(values)
    return min(v) if v else None


def vsum(values: Iterable) -> float | None:
    v = clean(values)
    return sum(v) if v else None


def percentile(values: Iterable, p: float) -> float | None:
    v = sorted(clean(values))
    if not v:
        return None
    if len(v) == 1:
        return v[0]
    k = (len(v) - 1) * p / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def circular_mean(values: Iterable) -> float | None:
    v = clean(values)
    if not v:
        return None
    s = sum(math.sin(math.radians(x)) for x in v)
    c = sum(math.cos(math.radians(x)) for x in v)
    return (math.degrees(math.atan2(s, c)) + 360) % 360


def clamp(x: float, lo: float = 0.0, hi: float = 10.0) -> float:
    return max(lo, min(hi, x))


def r1(x: float | None) -> float | None:
    return None if x is None else round(x, 1)
