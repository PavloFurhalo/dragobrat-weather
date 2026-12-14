"""Регресійні тести на знахідки code review."""
from datetime import datetime, timedelta

import pytest

from src import alerts as al
from src.analyze import analyze, build_hourly
from src.fetch import FetchError, parse_ensemble
from src.scoring import avalanche_level, day_metrics

from .conftest import TODAY, dt, make_hourly, make_raw, setv
from .test_alerts import analysis, empty_state, mkday


def test_evening_does_not_recommend_today(cfg):
    def mut(m, h):   # сьогодні BLUEBIRD, решта днів хмарні
        setv(h, "snowfall", dt(TODAY - timedelta(days=1), 20), dt(TODAY, 6), 1.8)
        setv(h, "cloud_cover", dt(TODAY + timedelta(days=1), 0), dt(TODAY + timedelta(days=14), 0), 90.0)
    raw = make_raw(mutate=mut)
    morning = analyze(raw, None, cfg, datetime(2026, 12, 14, 7, 0))
    evening = analyze(raw, None, cfg, datetime(2026, 12, 14, 18, 30))
    assert morning["verdict"]["best_date"] == TODAY.isoformat()
    assert evening["verdict"]["best_date"] != TODAY.isoformat()
    out = al.build_alerts(evening, empty_state(), cfg, datetime(2026, 12, 14, 18, 30))
    assert not any(a.key == f"top:{TODAY}" for a in out)
    digest = next(a for a in out if a.kind == "digest")
    assert "1. Пн 14.12" not in digest.text


def test_showers_count_as_rain(cfg):
    def mut(m, h):   # злива: precipitation є, rain = 0, снігу немає
        setv(h, "precipitation", dt(TODAY, 10), dt(TODAY, 13), 1.0, elevs=("mid",))
        setv(h, "temperature_2m", dt(TODAY, 10), dt(TODAY, 13), 3.0, elevs=("mid",))
        setv(h, "relative_humidity_2m", dt(TODAY, 10), dt(TODAY, 13), 97.0, elevs=("mid",))
    cons, _, _ = build_hourly(make_raw(mutate=mut), cfg)
    m = day_metrics(cons, TODAY, cfg)
    assert m["rain_ski_mm"] == pytest.approx(3.0)


def test_snow_is_not_counted_as_liquid(cfg):
    def mut(m, h):   # 0.7 см/год снігу = 1 мм/год води
        setv(h, "snowfall", dt(TODAY, 10), dt(TODAY, 13), 0.7)
        setv(h, "precipitation", dt(TODAY, 10), dt(TODAY, 13), 1.0)
    cons, _, _ = build_hourly(make_raw(mutate=mut), cfg)
    assert (day_metrics(cons, TODAY, cfg)["rain_ski_mm"] or 0) == pytest.approx(0)


def test_model_ending_mid_day_excluded_from_spread(cfg):
    cut = TODAY + timedelta(days=6)

    def mut(m, h):
        setv(h, "snowfall", dt(TODAY, 0), dt(TODAY + timedelta(days=14), 0), 0.5)
        if m == "dwd_icon_seamless":
            for e in h.data:
                for var in h.data[e]:
                    s = h.data[e][var]
                    for i, t in enumerate(h.times):
                        if t >= dt(cut, 4):
                            s[i] = None
    a = analyze(make_raw(mutate=mut), None, cfg, datetime(2026, 12, 14, 12, 0))
    day = next(d for d in a["days"] if d["date"] == cut.isoformat())
    assert set(day["per_model"]) == {"ecmwf_ifs"}
    assert not any("снігу" in r for r in day["confidence"]["reasons"])
    icon = a["charts"]["daily"]["snow_by_model"]["DWD ICON"]
    idx = a["charts"]["daily"]["dates"].index(cut.isoformat())
    assert icon[idx] is None and icon[idx - 1] == pytest.approx(24.0)   # 12 «модельних» см при −8° = 24 см


def test_wind_direction_circular_mean(cfg):
    h = make_hourly()
    setv(h, "wind_direction_10m", dt(TODAY, 9), dt(TODAY, 17), lambda t, e: 350.0 if t.hour % 2 else 10.0)
    wd = day_metrics(h, TODAY, cfg)["wind_dir"]
    assert wd < 5 or wd > 355


def test_avalanche_warming_to_exact_zero(cfg):
    av = cfg["thresholds"]["avalanche"]
    base = {"snow_48h_cm": 25, "gust_48h_max_kmh": 10, "warming_c": 8.0, "rain_48h_mm": 0}
    assert avalanche_level(base | {"warming_to_c": 0.0}, av)["name"] == "високий"


def test_crust_rain_window_is_72h(cfg):
    h = make_hourly()
    setv(h, "rain", dt(TODAY - timedelta(days=3), 9), dt(TODAY - timedelta(days=3), 10), 1.0, elevs=("mid",))
    assert day_metrics(h, TODAY, cfg)["crust"] is False      # дощ 73 год тому — поза вікном
    h2 = make_hourly()
    setv(h2, "rain", dt(TODAY - timedelta(days=3), 10), dt(TODAY - timedelta(days=3), 11), 1.0, elevs=("mid",))
    assert day_metrics(h2, TODAY, cfg)["crust"] is True


def test_unsuffixed_ensemble_triggers_fallback():
    loc = {"hourly": {"time": ["2026-12-14T00:00"], "snowfall": [0.0], "snowfall_member01": [1.0]}}
    with pytest.raises(FetchError) as e:
        parse_ensemble([loc, loc], ["mid", "top"])
    assert e.value.is_client_error


def test_downgrade_not_called_rise(cfg):
    st = empty_state()
    st["prev_days"] = {mkday(3)["date"]: {"label": "ТОП", "overall": 9.4}}
    out = al.build_alerts(analysis([mkday(3, 8.3, "top", bluebird=True)]), st, cfg, datetime(2026, 12, 14, 12, 30))
    assert "Піднявся" not in out[0].text


def test_digest_survives_message_limit(cfg, tmp_path, monkeypatch):
    import json

    from src import main as main_mod
    from .conftest import TEST_CONFIG
    cfg_path = tmp_path / "c.yaml"
    cfg_path.write_text(TEST_CONFIG.read_text().replace("max_messages_per_run: 6", "max_messages_per_run: 1"))

    def mut(m, h):   # два BLUEBIRD-дні → 2 top-алерти + дайджест
        for k in (2, 4):
            d = TODAY + timedelta(days=k)
            setv(h, "snowfall", dt(d - timedelta(days=1), 20), dt(d, 6), 1.5)
    rawp = tmp_path / "raw.json"
    rawp.write_text(json.dumps({"raw": make_raw(mutate=mut), "ens": None}))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "y")
    sent = []
    monkeypatch.setattr(main_mod.Telegram, "send", lambda self, t, p=None: sent.append(t) or True)
    main_mod.main(["--config", str(cfg_path), "--state", str(tmp_path / "s.json"), "--out", str(tmp_path / "site"),
                   "--png-dir", str(tmp_path / "png"), "--raw", str(rawp), "--now", "2026-12-14T18:40"])
    assert len(sent) == 2 and "дайджест" in sent[-1]
