/* Драгобрат Погода — графіки (Chart.js) і перевірка свіжості даних */
(function () {
  "use strict";
  var raw = JSON.parse(document.getElementById("chart-data").textContent);

  // ── Перевірка свіжості: найбільша пауза між запусками ~12 год (+ затримки cron),
  //    тож попереджаємо, лише якщо даним понад 15 год ──
  var gen = raw.generated_at_utc ? new Date(raw.generated_at_utc) : null;
  var serverStale = document.querySelector(".stale:not(#stale-js)");
  if (gen && !serverStale && (Date.now() - gen.getTime()) / 36e5 > 15) {
    var el = document.getElementById("stale-js");
    el.textContent = "⚠️ Дані застаріли, оновлено: " +
      gen.toLocaleString("uk-UA", { timeZone: "Europe/Kyiv", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    el.hidden = false;
  }

  // ── «Сьогодні» і «зараз» за київським часом у момент перегляду, а не генерації ──
  var kyivNow = new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Kyiv", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date()).replace(" ", "T");
  var todayIso = kyivNow.slice(0, 10);
  var hourKey = kyivNow.slice(0, 13);
  document.querySelectorAll(".card[data-date]").forEach(function (c) {
    var dd = c.getAttribute("data-date");
    var tag = c.querySelector(".today-tag");
    if (tag) tag.hidden = dd !== todayIso;
    if (dd < todayIso) c.classList.add("past");
  });
  // погодинна таблиця: ховаємо години, що вже минули
  document.querySelectorAll("tr[data-t]").forEach(function (r) {
    if (r.getAttribute("data-t").slice(0, 13) < hourKey) r.hidden = true;
  });
  document.querySelectorAll("tr.dayrow[data-day]").forEach(function (r) {
    if (r.getAttribute("data-day") < todayIso) {
      var n = r.nextElementSibling, anyVisible = false;
      while (n && !n.classList.contains("dayrow")) { if (!n.hidden) anyVisible = true; n = n.nextElementSibling; }
      r.hidden = !anyVisible;
    }
  });

  if (!window.Chart || !raw.charts || !raw.charts.hourly) return;

  // Категоріальна палітра (темна тема, перевірена на CVD): фіксований порядок
  var S = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"];
  var WARN = "#fbb315", CRIT = "#dc3c3d", GRID = "#22303d", INK2 = "#9caab8";
  var WD = ["Нд", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб"];

  Chart.defaults.color = INK2;
  Chart.defaults.borderColor = GRID;
  Chart.defaults.font.family = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
  Chart.defaults.font.size = 11;
  Chart.defaults.maintainAspectRatio = false;
  Chart.defaults.animation = false;
  Chart.defaults.plugins.legend.position = "bottom";
  Chart.defaults.plugins.legend.labels.boxWidth = 12;
  Chart.defaults.plugins.legend.labels.boxHeight = 3;
  Chart.defaults.plugins.tooltip.mode = "index";
  Chart.defaults.plugins.tooltip.intersect = false;
  Chart.defaults.interaction = { mode: "index", intersect: false };

  function dayOf(iso) {
    var p = iso.slice(0, 10).split("-");
    var d = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2]));
    return WD[d.getUTCDay()] + " " + p[2] + "." + p[1];
  }
  function fmt(v, unit) { return v == null ? "—" : (Math.round(v * 10) / 10).toString().replace("-", "−") + unit; }

  var H = raw.charts.hourly, D = raw.charts.daily;
  var T = H.t;
  var narrow = window.innerWidth < 600;
  var dayStep = narrow ? 2 : 1;
  var nowIdx = -1;
  for (var i = 0; i < T.length; i++) if (T[i].slice(0, 13) <= hourKey) nowIdx = i;
  if (nowIdx === T.length - 1 && T[T.length - 1].slice(0, 13) < hourKey) nowIdx = -1;  // поза графіком

  // Вертикальна лінія «зараз» / «сьогодні»
  var nowLine = {
    id: "nowLine",
    afterDatasetsDraw: function (chart, _a, opts) {
      if (opts.index == null || opts.index < 0) return;
      var x = chart.scales.x.getPixelForValue(opts.index);
      if (opts.offset) x -= (chart.scales.x.getPixelForValue(1) - chart.scales.x.getPixelForValue(0)) / 2;
      var ctx = chart.ctx, a = chart.chartArea;
      ctx.save();
      ctx.strokeStyle = "#cfd8e3"; ctx.lineWidth = 1; ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(x, a.top); ctx.lineTo(x, a.bottom); ctx.stroke();
      ctx.setLineDash([]); ctx.fillStyle = "#cfd8e3"; ctx.font = "10px system-ui";
      ctx.fillText(opts.text || "зараз", x + 4, a.top + 10);
      ctx.restore();
    }
  };
  Chart.register(nowLine);

  var hourlyX = {
    ticks: {
      autoSkip: false, maxRotation: 0,
      callback: function (v, i) {
        if (T[i].slice(11, 13) !== "00") return "";
        var dIdx = Math.round((new Date(T[i].slice(0, 10)) - new Date(T[0].slice(0, 10))) / 864e5);
        return dIdx % dayStep === 0 ? dayOf(T[i]) : "";
      }
    },
    grid: { color: function (c) { return c.tick && T[c.index] && T[c.index].slice(11, 13) === "00" ? GRID : "transparent"; } }
  };
  var hourlyTooltip = {
    callbacks: { title: function (items) { var t = T[items[0].dataIndex]; return dayOf(t) + " " + t.slice(11, 16); } }
  };

  function line(label, data, color, extra) {
    var ds = { label: label, data: data, borderColor: color, backgroundColor: color, borderWidth: 2,
      pointRadius: 0, pointHoverRadius: 4, tension: 0.25, spanGaps: true };
    for (var k in extra || {}) ds[k] = extra[k];
    return ds;
  }
  function ref(label, value, color, n) {
    var arr = []; for (var i = 0; i < n; i++) arr.push(value);
    return line(label, arr, color, { borderDash: [6, 4], borderWidth: 1.5, pointHoverRadius: 0, tension: 0 });
  }
  function hourlyChart(id, datasets, yOpts, unit) {
    var el = document.getElementById(id);
    if (!el) return;
    new Chart(el, {
      type: "line",
      data: { labels: T, datasets: datasets },
      options: {
        scales: { x: hourlyX, y: yOpts || {} },
        plugins: {
          nowLine: { index: nowIdx },
          tooltip: { callbacks: { title: hourlyTooltip.callbacks.title,
            label: function (c) { return c.dataset.label + ": " + fmt(c.parsed.y, unit); } } }
        }
      }
    });
  }

  var el = raw.elevations || { low: 1300, mid: 1500, top: 1700 };
  var th = raw.thresholds || { gust_warn: 40, gust_stop: 60 };

  // 1. Температура
  hourlyChart("c-temp", [
    line(el.low + " м", H.t_low, S[0]),
    line(el.mid + " м", H.t_mid, S[1]),
    line(el.top + " м", H.t_top, S[2])
  ], { grid: { color: function (c) { return c.tick && c.tick.value === 0 ? "#5d6d7e" : GRID; } } }, "°");

  // 2. Нульова ізотерма
  hourlyChart("c-fl", [
    line("Нульова ізотерма", H.fl, S[0]),
    ref("верх " + el.top + " м", el.top, WARN, T.length)
  ], { beginAtZero: true }, " м");

  // 3. Пориви
  hourlyChart("c-wind", [
    line("Пориви (середнє моделей)", H.gust, S[0]),
    line("Пориви (найгірша модель)", H.gust_max_model, S[1], { borderWidth: 1.5 }),
    ref(th.gust_warn + " — некомфортно", th.gust_warn, WARN, T.length),
    ref(th.gust_stop + " — підйомники можуть стояти", th.gust_stop, CRIT, T.length)
  ], { beginAtZero: true }, " км/год");

  // 4. Хмарність
  hourlyChart("c-cloud", [
    line("Загальна", H.cloud, S[0]),
    line("Низька", H.cloud_low, S[1])
  ], { min: 0, max: 100 }, "%");

  // 5. Сніговий покрив
  var depthNames = Object.keys(H.snow_depth || {});
  if (depthNames.length) {
    hourlyChart("c-depth", depthNames.map(function (n, i) { return line(n, H.snow_depth[n], S[i % S.length]); }),
      { beginAtZero: true }, " см");
  } else {
    var f = document.getElementById("fig-depth"); if (f) f.hidden = true;
  }

  // Денні графіки
  var dayX = { ticks: { maxRotation: 0, autoSkip: true,
    callback: function (v, i) { return D.labels[i]; } }, grid: { display: false } };
  function barChart(id, datasets, unit, yOpts) {
    var c = document.getElementById(id);
    if (!c) return;
    new Chart(c, {
      type: "bar",
      data: { labels: D.labels, datasets: datasets },
      options: {
        scales: { x: dayX, y: yOpts || { beginAtZero: true } },
        datasets: { bar: { borderRadius: 4, borderSkipped: "start", categoryPercentage: 0.8, barPercentage: 0.9 } },
        plugins: {
          nowLine: { index: D.dates.indexOf(todayIso), offset: true, text: "сьогодні →" },
          tooltip: { callbacks: { label: function (c) { return c.dataset.label + ": " + fmt(c.parsed.y, unit); } } }
        }
      }
    });
  }

  // 6. Сніг по днях за моделями
  var models = Object.keys(D.snow_by_model || {});
  barChart("c-snow", models.map(function (n, i) {
    return { label: n, data: D.snow_by_model[n], backgroundColor: S[i % S.length], borderColor: "#111a24", borderWidth: 1 };
  }), " см");

  // 7. Сонце
  barChart("c-sun", [{ label: "Годин сонця (лижний час)", data: D.sun_h, backgroundColor: S[3] }], " год",
    { beginAtZero: true, suggestedMax: 7 });
})();
