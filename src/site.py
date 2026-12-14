"""Генерація статичного сайту (index.html + data.json + статика) у теку site/."""
from __future__ import annotations

import json
import logging
import shutil
from datetime import date, datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from .util import ROOT, fmt_day, fmt_num, fmt_temp

log = logging.getLogger("dragobrat.site")
TEMPLATES = ROOT / "templates"
CHARTJS = {
    "src": "https://cdn.jsdelivr.net/npm/chart.js@4.6.3/dist/chart.umd.min.js",
    "integrity": "sha384-15+MaZPOQzB6LgzespevqKOM2SRE6r5627BhWsFOtm0OQQS0adbw35Gsmt3mxPVE",
}


def _fmt_dt(s: str | None) -> str:
    if not s:
        return "—"
    dt = datetime.fromisoformat(s)
    return f"{fmt_day(dt.date())} {dt:%H:%M}"


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]),
                      undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
    env.filters["temp"] = fmt_temp
    env.filters["num"] = fmt_num
    env.filters["dt"] = _fmt_dt
    env.filters["day"] = lambda s: fmt_day(date.fromisoformat(s))
    env.filters["pct"] = lambda x: "—" if x is None else f"{x:.0f}%"
    return env


def scene_data(data: dict) -> dict:
    """Що потрібно анімованій сцені: схід/захід, свіжий сніг (сила «пухляку»), BLUEBIRD попереду."""
    days = data.get("days") or []
    first = days[0].get("metrics", {}) if days else {}
    return {
        "sun": [[d.get("date"), d.get("sunrise"), d.get("sunset")] for d in days],
        "snow48": first.get("snow_48h_cm") or 0,
        "fresh": first.get("fresh_cm") or 0,
        "bluebird": any(d.get("bluebird") for d in days[:7]),
    }


def build_site(data: dict, cfg: dict, out_dir: str | Path, site_url: str = "") -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    charts_json = json.dumps({"charts": data.get("charts", {}), "generated_at_utc": data.get("generated_at_utc"),
                              "generated_at": data.get("generated_at"),
                              "elevations": data.get("elevations"),
                              "scene": scene_data(data),
                              "thresholds": {"gust_warn": cfg["thresholds"]["wind"]["gust_warn_kmh"],
                                             "gust_stop": cfg["thresholds"]["wind"]["gust_stop_kmh"]}},
                             ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = _env().get_template("index.html.j2").render(
        d=data, links=cfg.get("links", {}), site_url=site_url, charts_json=charts_json, chartjs=CHARTJS,
        watched=set(cfg.get("watched_dates", [])))
    (out / "index.html").write_text(html, encoding="utf-8")
    (out / "data.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for f in ("style.css", "app.js", "scene.js"):
        shutil.copy(TEMPLATES / f, out / f)
    log.info("Сайт зібрано: %s (%d КБ html)", out / "index.html", len(html.encode()) // 1024)
    return out / "index.html"
