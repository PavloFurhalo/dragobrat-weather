"""Завантаження даних з Open-Meteo (Forecast API + Ensemble API).

Перевірено на живому API (грудень 2026):
- кілька висот в одному запиті: latitude=a,a,a&longitude=b,b,b&elevation=1300,1500,1700 → JSON-список;
- кілька моделей: ключі з суфіксом моделі, напр. temperature_2m_ecmwf_ifs;
  змінні, яких модель не має, приходять масивом null (напр. freezing_level_height у ecmwf_ifs);
- ансамблі: ключі var, var_member01..NN з суфіксом канонічної назви моделі
  (ecmwf_ifs025_ensemble, ncep_gefs025, icon_seamless_eps).
"""
from __future__ import annotations

import logging
import re
import time as _time

import requests

log = logging.getLogger("dragobrat.fetch")

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ENSEMBLE_URL = "https://ensemble-api.open-meteo.com/v1/ensemble"

HOURLY_VARS = [
    "temperature_2m", "apparent_temperature", "precipitation", "rain", "snowfall",
    "snow_depth", "freezing_level_height", "cloud_cover", "cloud_cover_low", "visibility",
    "wind_speed_10m", "wind_gusts_10m", "wind_direction_10m", "weather_code",
    "sunshine_duration", "relative_humidity_2m",
]
DAILY_VARS = ["sunrise", "sunset", "sunshine_duration"]
ENSEMBLE_VARS = ["snowfall", "cloud_cover", "temperature_2m"]
ENSEMBLE_ELEVS = ["mid", "top"]

USER_AGENT = "dragobrat-weather/1.0 (+open-meteo non-commercial)"


class FetchError(Exception):
    def __init__(self, msg: str, status: int | None = None):
        super().__init__(msg)
        self.status = status

    @property
    def is_client_error(self) -> bool:
        return self.status is not None and 400 <= self.status < 500 and self.status != 429


def _get(session: requests.Session, url: str, params: dict, cfg: dict, sleep=_time.sleep):
    fc = cfg.get("forecast", {})
    retries = int(fc.get("retries", 4))
    backoff = float(fc.get("backoff_s", 3))
    timeout = float(fc.get("request_timeout_s", 40))
    last: FetchError | None = None
    for attempt in range(1, retries + 1):
        try:
            r = session.get(url, params=params, timeout=timeout, headers={"User-Agent": USER_AGENT})
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, dict) and data.get("error"):
                    raise FetchError(f"API error: {data.get('reason')}", 400)
                return data
            reason = ""
            try:
                reason = r.json().get("reason", "")
            except Exception:  # noqa: BLE001
                reason = r.text[:200]
            last = FetchError(f"HTTP {r.status_code}: {reason}", r.status_code)
            if last.is_client_error:
                raise last  # 4xx не виправиться повтором
        except FetchError:
            raise
        except (requests.RequestException, ValueError) as e:
            last = FetchError(f"{type(e).__name__}: {e}")
        if attempt < retries:
            wait = backoff * (2 ** (attempt - 1))
            log.warning("Запит до %s не вдався (%s), спроба %d/%d, чекаю %.0f с",
                        url.split("/")[2], last, attempt, retries, wait)
            sleep(wait)
    raise last or FetchError("невідома помилка")


def _elev_params(cfg: dict, keys: list[str]) -> dict:
    loc, el = cfg["location"], cfg["elevations"]
    n = len(keys)
    return {
        "latitude": ",".join([str(loc["latitude"])] * n),
        "longitude": ",".join([str(loc["longitude"])] * n),
        "elevation": ",".join(str(el[k]) for k in keys),
        "timezone": loc["timezone"],
    }


def _as_list(payload) -> list[dict]:
    return payload if isinstance(payload, list) else [payload]


# ───────────────────────── Forecast ─────────────────────────

def parse_forecast(payload, models: list[str], elev_keys: list[str]) -> dict:
    """Розкласти відповідь Forecast API у {models: {m: {elev: {var: [...]}}}}.

    Модель вважається присутньою, якщо хоч одна змінна має не-null значення.
    Відсутні змінні не додаються (аналіз обробляє їх спокійно).
    """
    locs = _as_list(payload)
    if len(locs) != len(elev_keys):
        raise FetchError(f"очікував {len(elev_keys)} локацій, отримав {len(locs)}")
    times = locs[0]["hourly"]["time"]
    out_models: dict[str, dict] = {}
    single = len(models) == 1
    if not single and any(v in locs[0].get("hourly", {}) for v in HOURLY_VARS):
        # Open-Meteo мовчки викидає моделі поза доменом; якщо лишилась одна — суфікси зникають
        # і не зрозуміло, чия це модель. Сигналізуємо 4xx → fetch_forecast запитає поодинці.
        raise FetchError("відповідь без суфіксів моделей (частина моделей поза доменом)", 422)
    for m in models:
        per_elev = {}
        for ek, loc in zip(elev_keys, locs):
            hourly = loc.get("hourly", {})
            if hourly.get("time") != times:
                log.warning("Часова сітка відрізняється для %s/%s — пропускаю", m, ek)
                continue
            vars_ = {}
            for var in HOURLY_VARS:
                vals = hourly.get(f"{var}_{m}")
                if vals is None and single:
                    vals = hourly.get(var)
                if vals is not None and any(v is not None for v in vals):
                    vars_[var] = vals
            if vars_:
                per_elev[ek] = vars_
        if per_elev:
            out_models[m] = per_elev
    daily_src = locs[elev_keys.index("mid")] if "mid" in elev_keys else locs[0]
    daily = daily_src.get("daily", {})
    d_out = {"time": daily.get("time", []), "models": {}}
    for m in models:
        dv = {}
        for var in DAILY_VARS:
            vals = daily.get(f"{var}_{m}")
            if vals is None and single:
                vals = daily.get(var)
            if vals is not None and any(v is not None for v in vals):
                dv[var] = vals
        if dv:
            d_out["models"][m] = dv
    return {"times": times, "models": out_models, "daily": d_out}


def _merge_forecasts(parts: list[dict]) -> dict:
    base = parts[0]
    for p in parts[1:]:
        if p["times"] != base["times"]:
            log.warning("Часова сітка окремої моделі відрізняється — пропускаю її")
            continue
        base["models"].update(p["models"])
        base["daily"]["models"].update(p["daily"]["models"])
        if not base["daily"]["time"]:
            base["daily"]["time"] = p["daily"]["time"]
    return base


def fetch_forecast(cfg: dict, session: requests.Session | None = None, sleep=_time.sleep) -> dict:
    session = session or requests.Session()
    models = list(cfg["forecast"]["models"])
    elev_keys = ["low", "mid", "top"]
    base = _elev_params(cfg, elev_keys) | {
        "past_days": cfg["forecast"].get("past_days", 3),
        "forecast_days": cfg["forecast"].get("days", 10),
        "hourly": ",".join(HOURLY_VARS),
        "daily": ",".join(DAILY_VARS),
    }
    failed: dict[str, str] = {}
    try:
        payload = _get(session, FORECAST_URL, base | {"models": ",".join(models)}, cfg, sleep)
        result = parse_forecast(payload, models, elev_keys)
    except FetchError as e:
        if not e.is_client_error or len(models) == 1:
            raise
        # Одна з моделей може бути недоступна → запитуємо поодинці.
        log.warning("Спільний запит відхилено (%s) — запитую моделі поодинці", e)
        parts = []
        for m in models:
            try:
                p = _get(session, FORECAST_URL, base | {"models": m}, cfg, sleep)
                parts.append(parse_forecast(p, [m], elev_keys))
            except FetchError as me:
                log.error("Модель %s недоступна: %s", m, me)
                failed[m] = str(me)
        if not parts:
            raise FetchError("жодна модель не відповіла")
        result = _merge_forecasts(parts)
    for m in models:
        if m not in result["models"] and m not in failed:
            failed[m] = "немає даних для цієї точки"
            log.warning("Модель %s не повернула даних", m)
    if not result["models"]:
        raise FetchError("жодна модель не повернула даних")
    result["failed_models"] = failed
    result["elevations"] = {k: cfg["elevations"][k] for k in elev_keys}
    log.info("Прогноз: %d год, моделі: %s", len(result["times"]), ", ".join(result["models"]))
    return result


# ───────────────────────── Ensemble ─────────────────────────

_ENS_RE = re.compile(
    r"^(?P<var>" + "|".join(sorted(ENSEMBLE_VARS, key=len, reverse=True)) + r")"
    r"(?:_member(?P<mem>\d+))?(?:_(?P<model>.+))?$"
)


def parse_ensemble(payload, elev_keys: list[str], single_model: str | None = None) -> dict:
    """→ {times, elevations: {elev: {model_suffix: {var: [member_series, ...]}}}}"""
    locs = _as_list(payload)
    if len(locs) != len(elev_keys):
        raise FetchError(f"очікував {len(elev_keys)} локацій, отримав {len(locs)}")
    times = locs[0]["hourly"]["time"]
    if single_model is None and any(v in locs[0].get("hourly", {}) for v in ENSEMBLE_VARS):
        # Модель поза доменом викинута, і суфікси зникли — не вгадуємо, чия це модель
        raise FetchError("ансамбль: відповідь без суфіксів моделей", 422)
    out: dict[str, dict] = {}
    for ek, loc in zip(elev_keys, locs):
        models: dict[str, dict[str, list]] = {}
        for key, vals in loc.get("hourly", {}).items():
            if key == "time":
                continue
            mt = _ENS_RE.match(key)
            if not mt:
                continue
            model = mt.group("model") or single_model
            if not model or not any(v is not None for v in vals):
                continue
            models.setdefault(model, {}).setdefault(mt.group("var"), []).append(vals)
        out[ek] = models
    return {"times": times, "elevations": out}


def fetch_ensemble(cfg: dict, session: requests.Session | None = None, sleep=_time.sleep) -> dict | None:
    """Ансамблі не критичні: при помилці повертаємо None (впевненість рахується без них)."""
    session = session or requests.Session()
    models = list(cfg["forecast"].get("ensemble_models") or {})
    if not models:
        return None
    base = _elev_params(cfg, ENSEMBLE_ELEVS) | {
        "forecast_days": cfg["forecast"].get("days", 10),
        "past_days": 1,  # щоб вікно «свіжого снігу» на сьогодні було повним
        "hourly": ",".join(ENSEMBLE_VARS),
    }
    try:
        payload = _get(session, ENSEMBLE_URL, base | {"models": ",".join(models)}, cfg, sleep)
        res = parse_ensemble(payload, ENSEMBLE_ELEVS, single_model=models[0] if len(models) == 1 else None)
    except FetchError as e:
        if not e.is_client_error or len(models) == 1:
            log.error("Ensemble API недоступне: %s — працюю без ансамблів", e)
            return None
        parts = []
        for m in models:
            try:
                p = _get(session, ENSEMBLE_URL, base | {"models": m}, cfg, sleep)
                parts.append(parse_ensemble(p, ENSEMBLE_ELEVS, single_model=m))
            except FetchError as me:
                log.error("Ансамбль %s недоступний: %s", m, me)
        if not parts:
            return None
        res = parts[0]
        for p in parts[1:]:
            if p["times"] == res["times"]:
                for ek in ENSEMBLE_ELEVS:
                    res["elevations"][ek].update(p["elevations"][ek])
    n = {m: len(v.get("snowfall", [])) for m, v in res["elevations"].get("mid", {}).items()}
    log.info("Ансамблі: %s", ", ".join(f"{m} ({k} членів)" for m, k in n.items()) or "немає")
    return res
