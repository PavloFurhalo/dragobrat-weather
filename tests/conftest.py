"""Синтетичні дані для тестів: спокійна морозна погода, яку тести локально змінюють."""
from __future__ import annotations

import copy
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.scoring import Hourly  # noqa: E402
from src.util import load_config  # noqa: E402

TEST_CONFIG = ROOT / "tests" / "config.test.yaml"
START = date(2026, 12, 10)
TODAY = date(2026, 12, 14)
ELEV_DT = {"low": 1.3, "mid": 0.0, "top": -1.3}


@pytest.fixture
def cfg():
    c = load_config(TEST_CONFIG)
    c["watched_dates"] = []
    return c


def base_values(t: datetime, elev: str) -> dict:
    day = 8 <= t.hour <= 16
    temp = -8.0 + ELEV_DT[elev]
    return {
        "temperature_2m": temp, "apparent_temperature": temp - 5, "precipitation": 0.0, "rain": 0.0,
        "snowfall": 0.0, "snow_depth": 0.6, "freezing_level_height": 700.0, "cloud_cover": 15.0,
        "cloud_cover_low": 5.0, "visibility": 30000.0, "wind_speed_10m": 8.0, "wind_gusts_10m": 15.0,
        "wind_direction_10m": 270.0, "weather_code": 1.0, "sunshine_duration": 3600.0 if day else 0.0,
        "relative_humidity_2m": 70.0,
    }


def make_times(start: date = START, days: int = 14) -> list[datetime]:
    t0 = datetime.combine(start, datetime.min.time())
    return [t0 + timedelta(hours=i) for i in range(days * 24)]


def make_hourly(start: date = START, days: int = 14, drop: tuple = ()) -> Hourly:
    times = make_times(start, days)
    data = {e: {} for e in ELEV_DT}
    for e in ELEV_DT:
        rows = [base_values(t, e) for t in times]
        for var in rows[0]:
            if var not in drop:
                data[e][var] = [r[var] for r in rows]
    return Hourly(times, data)


def setv(h: Hourly, var: str, start: datetime, end: datetime, value, elevs=("low", "mid", "top"), per_elev_dt=False):
    """Задати значення змінної на [start, end) для висот. value може бути функцією (t, elev) -> v."""
    for e in elevs:
        s = h.data[e].setdefault(var, [None] * len(h.times))
        for i, t in enumerate(h.times):
            if start <= t < end:
                v = value(t, e) if callable(value) else value
                if per_elev_dt and v is not None:
                    v += ELEV_DT[e]
                s[i] = v


def rain(h: Hourly, start: datetime, end: datetime, mm: float, elevs=("mid",), temp: float = 2.0):
    """Справжній дощ: тепло й волого (мокрий термометр > +1.5°), опади і в precipitation, і в rain."""
    setv(h, "temperature_2m", start, end, temp, elevs=elevs)
    setv(h, "relative_humidity_2m", start, end, 97.0, elevs=elevs)
    setv(h, "precipitation", start, end, mm, elevs=elevs)
    setv(h, "rain", start, end, mm, elevs=elevs)


def dt(d: date, hour: int = 0) -> datetime:
    return datetime.combine(d, datetime.min.time()) + timedelta(hours=hour)


def make_raw(models=("ecmwf_ifs", "dwd_icon_seamless"), start: date = START, days: int = 14,
             mutate=None) -> dict:
    """Сирі дані у форматі fetch.fetch_forecast. mutate(model, Hourly) — змінити дані моделі."""
    times = make_times(start, days)
    out = {"times": [t.isoformat(timespec="minutes") for t in times], "models": {},
           "daily": {"time": [], "models": {}}, "failed_models": {},
           "elevations": {"low": 1300, "mid": 1500, "top": 1700}}
    n_days = days
    out["daily"]["time"] = [(start + timedelta(days=k)).isoformat() for k in range(n_days)]
    for m in models:
        h = make_hourly(start, days)
        if mutate:
            mutate(m, h)
        out["models"][m] = copy.deepcopy(h.data)
        out["daily"]["models"][m] = {
            "sunrise": [f"{(start + timedelta(days=k)).isoformat()}T07:55" for k in range(n_days)],
            "sunset": [f"{(start + timedelta(days=k)).isoformat()}T16:20" for k in range(n_days)],
        }
    return out
