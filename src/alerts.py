"""Telegram-алерти: які події варто надіслати і як не дублювати.

Кожен алерт має ключ «тип:дата». У state["sent"][key] зберігається відбиток (fp) того,
що вже надіслали; повтор — лише при суттєвій зміні. Відлига і великий снігопад —
«епізоди» (діапазон дат), щоб на один епізод було одне повідомлення, навіть якщо
прогноз зсуває його на день.
"""
from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .util import fmt_date, fmt_day, fmt_temp, day_name

PRIORITY = {"snow": 1, "wind": 2, "top": 3, "watch": 4, "thaw": 5, "failure": 0, "digest": 9}


@dataclass
class Alert:
    key: str
    kind: str
    text: str
    fp: dict = field(default_factory=dict)
    chart: bool = False
    highlight: str | None = None
    episode: tuple[str, str] | None = None  # (start, end) для епізодних алертів

    @property
    def priority(self) -> int:
        return PRIORITY.get(self.kind, 5)


def esc(s) -> str:
    return html.escape(str(s), quote=False)


def _d(s: str) -> date:
    return date.fromisoformat(s)


def _day_line(d: dict) -> str:
    dd = _d(d["date"])
    flags = " ".join(f["icon"] for f in d["flags"])
    return f"{fmt_day(dd)} — <b>{d['overall']:.1f}</b> {esc(d['label'])} {flags}".rstrip()


def _day_details(d: dict) -> list[str]:
    m = d["metrics"]
    lines = []
    fresh = m.get("fresh_cm") or 0
    lines.append(f"❄️ Свіжий сніг: ~{fresh:.0f} см" if fresh >= 1 else "❄️ Свіжого снігу немає")
    if m.get("cloud_pct") is not None:
        sun = f", сонця {m['sun_h']:.1f} год" if m.get("sun_h") is not None else ""
        lines.append(f"☀️ Хмарність {m['cloud_pct']:.0f}%{sun}")
    lines.append(f"🌡 1500 м: {fmt_temp(m.get('tmin_mid'))}…{fmt_temp(m.get('tmax_mid'))}, "
                 f"1700 м: {fmt_temp(m.get('tmin_top'))}…{fmt_temp(m.get('tmax_top'))}")
    if m.get("gust_max_kmh") is not None:
        lines.append(f"💨 Пориви до {m['gust_max_kmh']:.0f} км/год")
    lines.append(f"🎯 Оцінки: пухляк {d['powder']:.0f} · сонце {d['sun']:.0f} · безпека {d['safety']:.0f}")
    lines.append(f"📊 Впевненість: {esc(d['confidence']['text'])}")
    return lines


def _snapshot(d: dict) -> dict:
    m = d["metrics"]
    return {
        "label": d["label"], "overall": d["overall"], "powder": d["powder"], "sun": d["sun"],
        "safety": d["safety"], "fresh_cm": m.get("fresh_cm"), "cloud_pct": m.get("cloud_pct"),
        "gust": m.get("gust_max_kmh"), "tmax_mid": m.get("tmax_mid"),
        "flags": sorted(f["code"] for f in d["flags"]),
    }


def explain_change(old: dict, new: dict) -> list[str]:
    """Пояснення «чому» змінилась оцінка."""
    why = []

    def num(k, thr, fmt, word):
        a, b = old.get(k), new.get(k)
        if a is not None and b is not None and abs(b - a) >= thr:
            why.append(f"{word}: {fmt(a)} → {fmt(b)}")

    num("fresh_cm", 3, lambda x: f"{x:.0f} см", "свіжий сніг")
    num("cloud_pct", 25, lambda x: f"{x:.0f}%", "хмарність")
    num("gust", 15, lambda x: f"{x:.0f} км/год", "пориви")
    num("tmax_mid", 3, fmt_temp, "max на 1500 м")
    names = {"bluebird": "BLUEBIRD", "crust": "наст/лід", "thaw": "відлига", "wind": "вітер",
             "wind_stop": "штормовий вітер", "avalanche": "лавинний ризик"}
    added = set(new.get("flags", [])) - set(old.get("flags", []))
    removed = set(old.get("flags", [])) - set(new.get("flags", []))
    if added:
        why.append("з'явилось: " + ", ".join(names.get(f, f) for f in sorted(added)))
    if removed:
        why.append("зникло: " + ", ".join(names.get(f, f) for f in sorted(removed)))
    if not why:
        for k, w in (("powder", "пухляк"), ("sun", "сонце"), ("safety", "безпека")):
            a, b = old.get(k), new.get(k)
            if a is not None and b is not None and abs(b - a) >= 1.5:
                why.append(f"{w}: {a:.0f} → {b:.0f}")
    return why or ["дрібні зміни в кількох параметрах"]


def _episodes(days: list[dict], pred, horizon: int) -> list[list[dict]]:
    eps, cur = [], []
    for d in days:
        if d["index"] >= horizon:
            break
        if pred(d):
            if cur and (_d(d["date"]) - _d(cur[-1]["date"])).days > 1:
                eps.append(cur)
                cur = []
            cur.append(d)
        elif cur:
            eps.append(cur)
            cur = []
    if cur:
        eps.append(cur)
    return eps


def _known_episode(state: dict, kind: str, start: str, end: str) -> dict | None:
    s, e = _d(start), _d(end)
    for ep in state.get("episodes", {}).get(kind, []):
        es, ee = _d(ep["start"]), _d(ep["end"])
        if s <= ee + timedelta(days=1) and e >= es - timedelta(days=1):
            return ep
    return None


def _range_text(ep: list[dict]) -> str:
    a, b = _d(ep[0]["date"]), _d(ep[-1]["date"])
    return fmt_day(a) if a == b else f"{fmt_day(a)} – {fmt_day(b)}"


def build_alerts(analysis: dict, state: dict, cfg: dict, now: datetime) -> list[Alert]:
    ac = cfg["alerts"]
    days = analysis.get("days", [])
    sent = state.get("sent", {})
    prev_days = state.get("prev_days", {})
    th = cfg["thresholds"]
    out: list[Alert] = []
    # Сьогодні після закриття схилів уже не актуальне для «їхати»
    live = [d for d in days if not d.get("past_ski")]

    # 1. ТОП / BLUEBIRD у найближчі N днів
    for d in live:
        if d["index"] >= ac["top_days_ahead"]:
            break
        flags = sorted(({"top"} if d["label_key"] == "top" else set()) | ({"bluebird"} if d["bluebird"] else set()))
        if not flags:
            continue
        key = f"top:{d['date']}"
        prev = sent.get(key)
        if prev and not (set(flags) - set(prev["fp"].get("flags", []))):
            continue
        dd = _d(d["date"])
        if d["bluebird"]:
            head = f"💎 <b>BLUEBIRD після снігопаду — {day_name(dd)} {fmt_date(dd)}!</b>\nСвіжий сніг, сонце, без вітру. Їхати!"
        else:
            head = f"🏂 <b>ТОП-день — {day_name(dd)} {fmt_date(dd)}</b>"
        pd_ = prev_days.get(d["date"])
        if pd_ and pd_.get("label") != d["label"] and d["overall"] > pd_.get("overall", 99) and not prev:
            head += f"\n⬆️ Піднявся: {esc(pd_['label'])} {pd_['overall']:.1f} → {esc(d['label'])} {d['overall']:.1f}"
        text = "\n".join([head, "", _day_line(d), *_day_details(d)])
        out.append(Alert(key, "top", text, {"flags": flags, "overall": d["overall"]}, chart=True, highlight=d["date"]))

    # 2. Дати поїздки (watched_dates)
    by_date = {d["date"]: d for d in live}
    for ds in cfg.get("watched_dates", []):
        d = by_date.get(ds)
        if not d:
            continue
        key = f"watch:{ds}"
        snap = _snapshot(d)
        prev = sent.get(key)
        dd = _d(ds)
        if prev is None:
            text = "\n".join([f"👀 <b>Твоя дата {day_name(dd)} {fmt_date(dd)} з'явилась у прогнозі</b>", "",
                              _day_line(d), *_day_details(d)])
            out.append(Alert(key, "watch", text, snap, chart=True, highlight=ds))
            continue
        old = prev["fp"]
        if old.get("label") == snap["label"] and abs(snap["overall"] - old.get("overall", snap["overall"])) < ac["watched_score_change"]:
            continue
        arrow = "📈" if snap["overall"] > old.get("overall", 0) else "📉"
        why = explain_change(old, snap)
        text = "\n".join([
            f"{arrow} <b>Зміна прогнозу на {day_name(dd)} {fmt_date(dd)}</b>",
            f"Було: {esc(old.get('label'))} {old.get('overall', 0):.1f} → стало: <b>{esc(snap['label'])} {snap['overall']:.1f}</b>",
            "", "Чому:", *[f"• {esc(w)}" for w in why], "", *_day_details(d)])
        out.append(Alert(key, "watch", text, snap, chart=True, highlight=ds))

    # 3. Відлига в найближчі N днів — одне повідомлення на епізод
    for ep in _episodes(days, lambda d: d["metrics"].get("thaw"), ac["thaw_days_ahead"]):
        start, end = ep[0]["date"], ep[-1]["date"]
        if _known_episode(state, "thaw", start, end):
            continue
        tmax = max((d["metrics"].get("tmax_top") for d in ep if d["metrics"].get("tmax_top") is not None), default=None)
        fl = max((d["metrics"].get("fl_max_eff_m") or 0 for d in ep), default=0)
        lines = [f"💧 <b>Відлига: {_range_text(ep)}</b>",
                 f"🌡 До {fmt_temp(tmax)} на верху (1700 м)" + (f", нульова ізотерма до ~{fl:.0f} м" if fl else ""),
                 "Сніг стане важким і мокрим, після заморозку — наст/лід.",
                 "Найкраще катання — зранку, поки не розкисло."]
        out.append(Alert(f"thaw:{start}", "thaw", "\n".join(lines), {"start": start, "end": end}, episode=(start, end)))

    # 4. Штормовий вітер (підйомники можуть стояти)
    stop = th["wind"]["gust_stop_kmh"]
    for d in live:
        if d["index"] >= ac["wind_days_ahead"]:
            break
        g = d["metrics"].get("gust_max_kmh")
        if g is None or g <= stop:
            continue
        key = f"wind:{d['date']}"
        if key in sent:
            continue
        dd = _d(d["date"])
        text = "\n".join([f"💨 <b>Штормовий вітер — {day_name(dd)} {fmt_date(dd)}</b>",
                          f"Пориви до <b>{g:.0f} км/год</b> у лижний час — підйомники можуть стояти.",
                          f"Оцінка дня: {d['overall']:.1f} {esc(d['label'])}"])
        out.append(Alert(key, "wind", text, {"gust": round(g)}))

    # 5. Великий снігопад ≥ N см за 48 год + лавинний ризик
    big = ac["big_snow_48h_cm"]
    for ep in _episodes(days, lambda d: (d["metrics"].get("snow_48h_cm") or 0) >= big, ac["big_snow_days_ahead"]):
        start, end = ep[0]["date"], ep[-1]["date"]
        if _known_episode(state, "snow", start, end):
            continue
        peak = max(ep, key=lambda d: d["metrics"].get("snow_48h_cm") or 0)
        av = max((d["metrics"]["avalanche"] for d in ep), key=lambda a: a["level"])
        lines = [f"❄️ <b>Великий снігопад: {_range_text(ep)}</b>",
                 f"До ~{peak['metrics']['snow_48h_cm']:.0f} см за 48 год.",
                 f"⚠️ Лавинний індикатор: <b>{esc(av['name'])}</b> — " + esc("; ".join(av["reasons"])),
                 "Поза трасами — лише з лавинним спорядженням і після перевірки офіційних попереджень "
                 "(Закарпатський ЦГМ, ДСНС). Індикатор грубий, це не офіційний бюлетень.",
                 "🆘 Екстрені служби: 112 / 101"]
        out.append(Alert(f"snow:{start}", "snow", "\n".join(lines), {"start": start, "end": end},
                         chart=True, highlight=peak["date"], episode=(start, end)))

    # 6. Вечірній дайджест
    nc = cfg.get("notifications", {})
    dkey = f"digest:{now.date().isoformat()}"
    if nc.get("daily_digest") and now.hour >= int(nc.get("digest_hour", 18)) and dkey not in sent and days:
        top3 = sorted(live, key=lambda d: (-d["overall"], d["index"]))[:3]
        v = analysis.get("verdict", {})
        lines = ["🗓 <b>Драгобрат: дайджест на 10 днів</b>", ""]
        pl = analysis.get("plain") or {}
        nxt = next((c for c in pl.get("cards", []) if not c.get("closed")), None)
        if nxt:
            new = ", ".join(f"{x['when']} {x['cm']} см" for x in nxt["new_snow"])
            lines += [f"<b>{esc(nxt['title'])} ({esc(nxt['day'])}):</b>",
                      f"❄️ {esc(nxt['powder_label'])}: <b>{esc(nxt['powder_text'])} см</b>",
                      *([("🎿 На трасі зранку (після ратрака): " + " · ".join(
                          f"{esc(r['name'].lower())} {esc(r['piste'])}" for r in nxt["slope"]) + " см")]
                        if nxt.get("slope") else []),
                      ("🌨 Нового снігу не буде" if nxt.get("no_new_snow") else f"🌨 Нападе: {esc(new)}"),
                      f"{nxt['sun'][0]} {esc(nxt['sun'][1])}",
                      f"🌡 {esc(nxt['temp'])}",
                      f"👉 {esc(nxt['advice'])}", ""]
        if pl.get("snow_depth_cm"):
            lines += [f"📏 Снігу на Драгобраті (ЦГМ): {pl['snow_depth_cm']} см", ""]
        lines += [esc(v.get("text", "")), "", "Топ-3 дні:"]
        lines += [f"{i}. {_day_line(d)}" for i, d in enumerate(top3, 1)]
        for ds in cfg.get("watched_dates", []):
            if ds in by_date:
                lines.append(f"👀 Твоя дата: {_day_line(by_date[ds])}")
        if days[0]["metrics"].get("thaw") and not days[0].get("past_ski"):
            lines.append("💧 Зараз відлига — обережно з настом")
        out.append(Alert(dkey, "digest", "\n".join(lines), {}, chart=True))

    out.sort(key=lambda a: a.priority)
    return out


def failure_alert(state: dict, now: datetime, reason: str, last_ok: str | None) -> Alert | None:
    """Не частіше одного повідомлення про збій на добу."""
    key = f"failure:{now.date().isoformat()}"
    if key in state.get("sent", {}):
        return None
    when = last_ok.replace("T", " ") if last_ok else "невідомо"
    text = "\n".join(["⚠️ <b>Не вдалося оновити прогноз</b>",
                      f"Open-Meteo не відповідає: {esc(reason[:200])}",
                      f"Сайт показує дані від {esc(when)}. Спробую на наступному запуску."])
    return Alert(key, "failure", text, {})


def with_link(text: str, site: str) -> str:
    return text + (f'\n\n🔗 <a href="{esc(site)}">Повний прогноз на сайті</a>' if site else "")


def commit(state: dict, alert: Alert, now: datetime) -> None:
    """Позначити алерт як надісланий."""
    state.setdefault("sent", {})[alert.key] = {"at": now.isoformat(timespec="minutes"), "fp": alert.fp}
    if alert.episode:
        kind = alert.kind
        eps = state.setdefault("episodes", {}).setdefault(kind, [])
        eps.append({"start": alert.episode[0], "end": alert.episode[1]})


def refresh_episodes(state: dict, analysis: dict, cfg: dict) -> None:
    """Розширити відомі епізоди, якщо прогноз їх подовжив (щоб не слати повторно)."""
    ac = cfg["alerts"]
    days = analysis.get("days", [])
    preds = {
        "thaw": (lambda d: d["metrics"].get("thaw"), ac["thaw_days_ahead"]),
        "snow": (lambda d: (d["metrics"].get("snow_48h_cm") or 0) >= ac["big_snow_48h_cm"], ac["big_snow_days_ahead"]),
    }
    for kind, (pred, hz) in preds.items():
        for ep in _episodes(days, pred, hz):
            known = _known_episode(state, kind, ep[0]["date"], ep[-1]["date"])
            if known:
                known["start"] = min(known["start"], ep[0]["date"])
                known["end"] = max(known["end"], ep[-1]["date"])


def prune(state: dict, today: date, keep_days: int = 3) -> None:
    cutoff = today - timedelta(days=keep_days)
    sent = state.get("sent", {})
    for k in list(sent):
        try:
            if _d(k.split(":", 1)[1]) < cutoff:
                del sent[k]
        except ValueError:
            pass
    for kind, eps in state.get("episodes", {}).items():
        state["episodes"][kind] = [e for e in eps if _d(e["end"]) >= cutoff]
    pdays = state.get("prev_days", {})
    for k in list(pdays):
        if _d(k) < cutoff:
            del pdays[k]


def remember_days(state: dict, analysis: dict) -> None:
    state["prev_days"] = {d["date"]: {"label": d["label"], "overall": d["overall"]} for d in analysis.get("days", [])}
