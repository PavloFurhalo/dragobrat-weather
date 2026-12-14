"""PNG-графіки для Telegram (matplotlib, без GUI)."""
from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from .util import fmt_date, day_name  # noqa: E402

log = logging.getLogger("dragobrat.charts")

# Темна палітра (перевірена валідатором на поверхні #111a24)
SURFACE = "#111a24"
INK = "#efefef"
INK2 = "#9c9c9c"
GRID = "#2a3542"
SNOW = "#338ced"
LABEL_COLORS = {"top": "#0aac23", "ok": "#338ced", "meh": "#fbb315", "bad": "#dc3c3d"}


def _style(ax):
    ax.set_facecolor(SURFACE)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=INK2, labelsize=9)
    ax.yaxis.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)


def overview_png(analysis: dict, path: str | Path, highlight: str | None = None) -> Path | None:
    """Загальна оцінка по днях (кольором мітки) + свіжий сніг. Підсвічує обраний день."""
    days = analysis.get("days") or []
    if not days:
        return None
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    x = list(range(len(days)))
    labels = [f"{day_name(date.fromisoformat(d['date']), True)}\n{fmt_date(date.fromisoformat(d['date']))}" for d in days]
    scores = [d["overall"] for d in days]
    snow = [d["metrics"].get("fresh_cm") or 0 for d in days]

    fig, (a1, a2) = plt.subplots(2, 1, figsize=(8, 5.2), dpi=130, sharex=True,
                                 gridspec_kw={"height_ratios": [3, 2], "hspace": 0.28})
    fig.patch.set_facecolor(SURFACE)
    for ax in (a1, a2):
        _style(ax)

    colors = [LABEL_COLORS[d["label_key"]] for d in days]
    bars = a1.bar(x, scores, width=0.68, color=colors, edgecolor=SURFACE, linewidth=2)
    a1.set_ylim(0, 12.6)
    a1.set_yticks([0, 4, 6, 8, 10])
    a1.set_title("Драгобрат — оцінка дня (0–10) і свіжий сніг", color=INK, fontsize=12, loc="left", pad=24)
    for i, (b, d) in enumerate(zip(bars, days)):
        txt = f"{d['overall']:.1f}"
        if d["bluebird"]:
            txt += "\n★BB"
        a1.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.2, txt, ha="center", va="bottom",
                color=INK, fontsize=8.5, fontweight="bold" if d["date"] == highlight else "normal")
        if d["date"] == highlight:
            b.set_edgecolor(INK)
            b.set_linewidth(2.2)
    # легенда міток
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in LABEL_COLORS.values()]
    a1.legend(handles, ["ТОП ≥8", "Норм 6–8", "Так собі 4–6", "Не їдь <4"], loc="lower right",
              ncol=4, fontsize=7.5, frameon=False, labelcolor=INK2, bbox_to_anchor=(1, 0.99),
              borderaxespad=0.2)

    sb = a2.bar(x, snow, width=0.68, color=SNOW, edgecolor=SURFACE, linewidth=2)
    a2.set_ylabel("см", color=INK2, fontsize=9)
    a2.set_ylim(0, max(10, max(snow) * 1.3))
    for b, v in zip(sb, snow):
        if v >= 1:
            a2.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.3, f"{v:.0f}", ha="center",
                    va="bottom", color=INK, fontsize=8)
    a2.set_xticks(x)
    a2.set_xticklabels(labels, color=INK2, fontsize=8)
    a2.set_title("Свіжий сніг (до 16:00 дня), см", color=INK2, fontsize=9.5, loc="left")
    fig.savefig(path, facecolor=SURFACE, bbox_inches="tight")
    plt.close(fig)
    return path
