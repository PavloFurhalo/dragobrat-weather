"""Блок «Простими словами» і офіційні дані ЦГМ."""
from datetime import date, datetime, timedelta
from pathlib import Path

from src import official as off
from src.analyze import analyze
from src.plain import cm_text, powder_at
from src.site import build_site

from .conftest import TODAY, dt, make_hourly, make_raw, setv

FIXTURE = Path(__file__).parent / "fixture_gmc_lavina.html"
NOW = datetime(2026, 12, 14, 10, 0)


def parsed():
    return off.parse(off.to_text(FIXTURE.read_bytes().decode("cp1251")), TODAY)


def test_official_parser_reads_depth_levels_and_events():
    r = parsed()
    assert r["snow_depth_cm"] == 96
    assert r["snow_depth_issued"].startswith("2026-12-14")
    assert r["avalanche"]["2026-12-14"]["level"] == 3
    assert r["avalanche"]["2026-12-15"]["level"] == 2
    assert r["avalanche"]["2026-12-14"]["name"] == "значна"
    assert r["events"] and "лавин" in r["events"][0]["text"]


def test_official_cache_used_only_when_fresh():
    cached = {"snow_depth_cm": 90, "snow_depth_issued": "2026-12-12T16:00", "avalanche": {}}
    assert off.merge_with_cache(None, cached, TODAY)["from_cache"] is True
    assert off.merge_with_cache(None, cached, TODAY + timedelta(days=5)) is None
    fresh = parsed()
    assert off.merge_with_cache(fresh, cached, TODAY) is fresh


def test_powder_counts_snow_since_last_thaw(cfg):
    h = make_hourly()
    setv(h, "snowfall", dt(TODAY - timedelta(days=2), 0), dt(TODAY - timedelta(days=2), 10), 1.0)
    assert powder_at(h, dt(TODAY, 9), cfg)["cm"] == 10       # 10 см за ніч, відлиги не було
    # відлига вчора — старий сніг уже не пухляк
    setv(h, "temperature_2m", dt(TODAY - timedelta(days=1), 12), dt(TODAY - timedelta(days=1), 14), 3.0)
    setv(h, "snowfall", dt(TODAY, 2), dt(TODAY, 5), 1.0)
    p = powder_at(h, dt(TODAY, 9), cfg)
    assert p["cm"] == 3 and p["spoiled_at"] is not None


def test_cm_text():
    assert cm_text(0.2) == "0" and cm_text(1.0) == "~1" and cm_text(12.4) == "12"


def test_plain_block_on_site(cfg, tmp_path):
    raw = make_raw(mutate=lambda m, h: setv(h, "snowfall", dt(TODAY, 20), dt(TODAY + timedelta(days=1), 6), 1.0))
    a = analyze(raw, None, cfg, NOW, parsed())
    pl = a["plain"]
    assert [c["title"] for c in pl["cards"]] == ["Сьогодні", "Завтра", "Післязавтра"]
    tom = pl["cards"][1]
    assert tom["new_snow"][0]["cm"] == "10" and not tom["no_new_snow"]   # 20:00–06:00 по 1 см/год
    assert tom["powder_text"] == "10"
    assert pl["cards"][0]["avalanche"]["official"] and pl["cards"][0]["avalanche"]["level"] == 3
    assert pl["headline"].startswith("Сьогодні:")
    assert len(pl["week"]) == 10
    a["generated_at_utc"] = "2026-12-14T08:00Z"
    build_site(a, cfg, tmp_path, "https://u.github.io/r/")
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "Простими словами" in html and "96 см" in html and "Тиждень коротко" in html
    assert "None" not in html


def test_site_without_plain_still_builds(cfg, tmp_path):
    a = analyze(make_raw(), None, cfg, NOW)
    a.pop("plain")
    a["generated_at_utc"] = "2026-12-14T08:00Z"
    build_site(a, cfg, tmp_path, "https://u.github.io/r/")
    assert "Простими словами" not in (tmp_path / "index.html").read_text(encoding="utf-8")
