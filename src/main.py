"""Точка входу: python -m src.main [--dry-run]

1) тягне прогноз з Open-Meteo, 2) рахує оцінки, 3) збирає сайт у site/,
4) надсилає алерти в Telegram, 5) зберігає state/state.json.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

from . import alerts as al
from .analyze import analyze
from .charts import overview_png
from . import official as off
from .fetch import FetchError, fetch_ensemble, fetch_forecast
from .site import build_site
from .telegram import Telegram
from .util import ROOT, in_quiet_hours, load_config, now_local, site_url, tz

log = logging.getLogger("dragobrat")
STATE_VERSION = 1


def load_state(path: Path) -> dict:
    try:
        st = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(st, dict):
            raise ValueError("state не є об'єктом")
    except FileNotFoundError:
        st = {}
    except (ValueError, OSError) as e:
        log.warning("state.json пошкоджений (%s) — починаю з чистого", e)
        st = {}
    st.setdefault("version", STATE_VERSION)
    for k in ("sent", "episodes", "prev_days"):
        st.setdefault(k, {})
    return st


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def gh_output(**kv) -> None:
    """Передати значення наступним крокам GitHub Actions."""
    out = os.environ.get("GITHUB_OUTPUT")
    if not out:
        return
    with open(out, "a", encoding="utf-8") as f:
        for k, v in kv.items():
            f.write(f"{k}={v}\n")


def previous_site_data(url: str) -> dict | None:
    """Останні опубліковані дані з сайту — щоб при збої API не лишитись з порожньою сторінкою."""
    if not url:
        return None
    try:
        r = requests.get(url + "data.json", timeout=20)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, dict) and data.get("days"):
                return data
        log.warning("Попередні дані з сайту недоступні: HTTP %s", r.status_code)
    except (requests.RequestException, ValueError) as e:
        log.warning("Попередні дані з сайту недоступні: %s", e)
    return None


def _utc_iso(local: datetime, cfg: dict) -> str:
    return local.replace(tzinfo=tz(cfg)).astimezone(timezone.utc).isoformat(timespec="minutes").replace("+00:00", "Z")


def run(args) -> int:
    cfg = load_config(args.config)
    now = now_local(cfg, args.now)
    url = site_url(cfg)
    state_path = Path(args.state)
    state = load_state(state_path)
    out_dir = Path(args.out)
    png_dir = Path(args.png_dir)
    dry = args.dry_run
    tg = Telegram.from_env()
    quiet = in_quiet_hours(now, cfg)
    log.info("Запуск %s (за Києвом)%s%s", now.isoformat(timespec="minutes"),
             " · DRY-RUN" if dry else "", " · тихі години" if quiet else "")

    # 1. Дані
    data = None
    failure = None
    try:
        if args.raw:
            blob = json.loads(Path(args.raw).read_text(encoding="utf-8"))
            raw, ens, offi = blob["raw"], blob.get("ens"), blob.get("official")
            log.info("Дані з файлу %s", args.raw)
        else:
            raw = fetch_forecast(cfg)
            ens = fetch_ensemble(cfg)
            offi = off.fetch(now.date())   # реальна висота снігу й офіційний лавинний рівень (ЦГМ)
            if args.save_raw:
                Path(args.save_raw).write_text(json.dumps({"raw": raw, "ens": ens, "official": offi}), encoding="utf-8")
        offi = off.merge_with_cache(offi, state.get("official_last"), now.date())
        if offi and not offi.get("from_cache"):
            state["official_last"] = offi
        data = analyze(raw, ens, cfg, now, offi)
        data["generated_at_utc"] = _utc_iso(now, cfg)
        state["last_success"] = data["generated_at"]
    except (FetchError, requests.RequestException) as e:
        failure = str(e)
        log.error("Не вдалося отримати прогноз: %s", e)
    except Exception as e:  # noqa: BLE001 — краще показати старі дані, ніж упасти
        failure = f"{type(e).__name__}: {e}"
        log.exception("Помилка обробки даних")

    if data is None:
        data = previous_site_data(url)
        if data:
            data["stale"] = True
            data["stale_reason"] = "Open-Meteo зараз недоступний — показано останній успішний прогноз."
            log.warning("Показую застарілі дані від %s", data.get("generated_at"))

    # 2. Сайт
    deploy = False
    if data:
        try:
            build_site(data, cfg, out_dir, url)
            deploy = True
        except Exception:  # noqa: BLE001
            log.exception("Не вдалося зібрати сайт")
    else:
        log.error("Немає ні свіжих, ні попередніх даних — сайт не оновлюю")

    # 3. Алерти
    if failure:
        a = al.failure_alert(state, now, failure, state.get("last_success"))
        pending = [a] if a else []
    else:
        al.refresh_episodes(state, data, cfg)
        pending = al.build_alerts(data, state, cfg, now)

    limit = int(cfg["alerts"].get("max_messages_per_run", 6))
    digest = [a for a in pending if a.kind == "digest"]       # дайджест не витісняється лімітом
    rest = [a for a in pending if a.kind != "digest"]
    if len(rest) > limit:
        log.warning("Алертів %d, ліміт %d — решту відкладено на наступний запуск", len(rest), limit)
    pending = rest[:limit] + digest

    if dry:
        print_dry(pending, data, now, quiet, url, png_dir)
    elif quiet:
        log.info("Тихі години — %d алерт(ів) буде надіслано після %s",
                 len(pending), cfg["notifications"]["quiet_hours"]["end"])
    else:
        if pending and not tg.enabled:
            log.warning("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID не задані — повідомлення не надсилаю")
        for a in pending:
            if not tg.enabled:
                break
            png = overview_png(data, png_dir / f"{a.key.replace(':', '_')}.png", a.highlight) if (a.chart and data) else None
            if tg.send(al.with_link(a.text, url), png):
                al.commit(state, a, now)
                log.info("Надіслано: %s", a.key)
            else:
                log.error("Не вдалося надіслати %s — спробую наступного разу", a.key)
        if not failure:
            al.remember_days(state, data)

    # 4. State
    al.prune(state, now.date())
    if dry:
        log.info("DRY-RUN: state.json не змінено")
    else:
        save_state(state_path, state)
    gh_output(deploy=str(deploy).lower(), failure=str(bool(failure)).lower())
    return 0


def print_dry(pending, data, now, quiet, url, png_dir: Path) -> None:
    bar = "═" * 60
    print(f"\n{bar}\nDRY-RUN · {now:%Y-%m-%d %H:%M} · повідомлень: {len(pending)}"
          + (" · (тихі години: у реальному запуску було б відкладено)" if quiet else ""))
    if data:
        print(f"Вердикт: {data['verdict']['text']}")
    print(bar)
    for a in pending:
        png = overview_png(data, png_dir / f"{a.key.replace(':', '_')}.png", a.highlight) if (a.chart and data) else None
        print(f"\n▶ [{a.kind}] {a.key}" + (f"  📎 {png}" if png else ""))
        print(al.with_link(a.text, url))
    if data and data.get("days"):
        p = overview_png(data, png_dir / "overview.png")
        print(f"\nЗагальний графік: {p}")
    print(bar)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Драгобрат Погода: прогноз, сайт, Telegram")
    p.add_argument("--dry-run", action="store_true", help="нічого не слати й не зберігати state, друкувати повідомлення")
    p.add_argument("--config", default=str(ROOT / "config.yaml"))
    p.add_argument("--state", default=str(ROOT / "state" / "state.json"))
    p.add_argument("--out", default=str(ROOT / "site"), help="тека для сайту")
    p.add_argument("--png-dir", default=str(ROOT / "out"), help="тека для PNG-графіків")
    p.add_argument("--now", help="підмінити поточний час (РРРР-ММ-ДДTГГ:ХХ, за Києвом) — для перевірок")
    p.add_argument("--raw", help="взяти дані з файлу замість API (див. --save-raw)")
    p.add_argument("--save-raw", help="зберегти сирі дані API у файл")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
