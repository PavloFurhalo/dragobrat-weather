/* Драгобрат Погода — зимова сцена: гори, небо за часом доби й хмарністю,
   сніг за прогнозом (інтенсивність і вітер), бордисти карвять пухляк.
   Усе малюється на canvas, без зовнішніх картинок. */
(function () {
  "use strict";

  var dataEl = document.getElementById("chart-data");
  if (!dataEl) return;
  var raw = JSON.parse(dataEl.textContent);
  var H = (raw.charts && raw.charts.hourly) || {};
  var SC = raw.scene || { sun: [], snow48: 0, fresh: 0, bluebird: false };

  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var stored = null;
  try { stored = localStorage.getItem("dragobrat-anim"); } catch (e) { /* приватний режим */ }
  var animOn = stored ? stored === "on" : !reduceMotion;
  var mobile = window.innerWidth < 700;
  var DPR = Math.min(window.devicePixelRatio || 1, 2);

  // ───────────── Погода «зараз» за київським часом ─────────────
  var kyiv = new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Kyiv", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date()).replace(" ", "T");
  var todayIso = kyiv.slice(0, 10);
  var nowMin = +kyiv.slice(11, 13) * 60 + +kyiv.slice(14, 16);
  var idx = -1, T = H.t || [];
  for (var i = 0; i < T.length; i++) if (T[i].slice(0, 13) <= kyiv.slice(0, 13)) idx = i;
  function at(arr, dflt) { return arr && idx >= 0 && arr[idx] != null ? arr[idx] : dflt; }
  var W_NOW = {
    snow: at(H.snow, 0), wind: at(H.wind, 5), wdir: at(H.wdir, 270), cloud: at(H.cloud, 30),
    cloudLow: at(H.cloud_low, 10), temp: at(H.t_top, null)
  };
  function toMin(hhmm) { return hhmm ? +hhmm.slice(0, 2) * 60 + +hhmm.slice(3, 5) : null; }
  var sunrise = 7 * 60 + 50, sunset = 16 * 60 + 20;
  (SC.sun || []).forEach(function (s) {
    if (s[0] === todayIso) { sunrise = toMin(s[1]) || sunrise; sunset = toMin(s[2]) || sunset; }
  });
  var mode = nowMin < sunrise - 35 || nowMin > sunset + 35 ? "night"
    : (Math.abs(nowMin - sunrise) <= 35 || Math.abs(nowMin - sunset) <= 35) ? "dusk" : "day";
  var overcast = Math.min(1, Math.max(0, (W_NOW.cloud - 35) / 55));          // 0 ясно … 1 суцільно
  var fog = Math.min(1, Math.max(0, (W_NOW.cloudLow - 50) / 45));            // низькі хмари на хребтах
  var powder = Math.max(0.35, Math.min(1.3, Math.max(SC.snow48 || 0, SC.fresh || 0) / 18));
  var snowRate = Math.max(0, W_NOW.snow || 0);                               // см/год
  // куди зносить сніг: вітер «звідки» → рух «куди»; схід праворуч
  var windRad = (W_NOW.wdir || 0) * Math.PI / 180;
  var drift = -Math.sin(windRad) * Math.min(W_NOW.wind || 0, 60) * 1.4;     // px/с

  // ───────────── Утиліти ─────────────
  function rng(seed) {
    return function () {
      seed |= 0; seed = seed + 0x6D2B79F5 | 0;
      var t = Math.imul(seed ^ seed >>> 15, 1 | seed);
      t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
      return ((t ^ t >>> 14) >>> 0) / 4294967296;
    };
  }
  function lerp(a, b, t) { return a + (b - a) * t; }
  function mix(c1, c2, t) {
    var a = parseInt(c1.slice(1), 16), b = parseInt(c2.slice(1), 16);
    var r = Math.round(lerp(a >> 16, b >> 16, t)), g = Math.round(lerp(a >> 8 & 255, b >> 8 & 255, t)),
      bl = Math.round(lerp(a & 255, b & 255, t));
    return "rgb(" + r + "," + g + "," + bl + ")";
  }
  // мʼяка біла «пухнаста» точка — спрайт для снігу й пилу
  var dot = document.createElement("canvas");
  dot.width = dot.height = 64;
  (function () {
    var c = dot.getContext("2d"), g = c.createRadialGradient(32, 32, 0, 32, 32, 32);
    g.addColorStop(0, "rgba(255,255,255,1)");
    g.addColorStop(0.45, "rgba(255,255,255,0.75)");
    g.addColorStop(1, "rgba(255,255,255,0)");
    c.fillStyle = g; c.fillRect(0, 0, 64, 64);
  })();

  // Палітри
  var PAL = {
    day:   { skyTop: "#2c6cb6", skyBot: "#a8cdee", far: "#a9bfd8", mid: "#7f9cbd", near: "#58779b", cap: "#ffffff",
             tree: "#1e4038", slopeTop: "#f3f8fd", slopeBot: "#c9d8ea", groove: "rgba(96,124,165,0.38)" },
    dusk:  { skyTop: "#1e2a55", skyBot: "#f09a63", far: "#7d7fa6", mid: "#5d6390", near: "#3f4876", cap: "#ffe3d2",
             tree: "#1a2b33", slopeTop: "#f1dcd8", slopeBot: "#9ea6c8", groove: "rgba(80,86,140,0.38)" },
    night: { skyTop: "#040a16", skyBot: "#1c2f4f", far: "#2d4263", mid: "#223552", near: "#182841", cap: "#cdd9ea",
             tree: "#0d1a22", slopeTop: "#9fb4cf", slopeBot: "#4c6283", groove: "rgba(20,35,62,0.45)" }
  };
  var GREY = { skyTop: "#5b6878", skyBot: "#b9c3ce" };
  var P = PAL[mode];

  // ───────────── Сцена в шапці ─────────────
  var hero = document.querySelector(".hero");
  var cv = document.getElementById("scene");
  if (!hero || !cv) return;
  var ctx = cv.getContext("2d");
  var bg = document.createElement("canvas"), bctx = bg.getContext("2d");
  var Wd = 0, Ht = 0, horizon = 0, kScale = 1, stars = [], clouds = [], flakes = [], riders = [], puffs = [];
  var heroVisible = true;

  function resize() {
    var r = hero.getBoundingClientRect();
    Wd = Math.max(320, Math.round(r.width)); Ht = Math.max(260, Math.round(r.height));
    [cv, bg].forEach(function (c) { c.width = Wd * DPR; c.height = Ht * DPR; });
    cv.style.width = Wd + "px"; cv.style.height = Ht + "px";
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0); bctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    // схил починається одразу під текстом шапки, гори виглядають з-за нижнього краю тексту
    var wrap = hero.querySelector(".wrap");
    var textBottom = wrap ? wrap.getBoundingClientRect().bottom - r.top : Ht * 0.5;
    horizon = Math.min(Ht - 140, Math.max(Ht * 0.4, textBottom + 26));
    kScale = Math.max(0.9, Math.min(1.8, (Ht - horizon) / 185));     // більший схил — більші райдери
    hero.style.setProperty("--shade", Math.round(textBottom + 10) + "px");
    paintBackground();
    initFlakes();
  }

  function ridge(rand, baseY, amp, rough, step) {
    var pts = [], phase = rand() * 10, f1 = 0.004 + rand() * 0.003, f2 = 0.011 + rand() * 0.006;
    for (var x = -20; x <= Wd + 20; x += step) {
      var y = baseY - amp * (0.55 * Math.sin(x * f1 + phase) + 0.3 * Math.sin(x * f2 + phase * 2.1) +
        rough * (rand() - 0.5));
      pts.push([x, y]);
    }
    return pts;
  }
  function fillRidge(c, pts, colTop, colBot, capColor, capDepth) {
    var minY = Math.min.apply(null, pts.map(function (p) { return p[1]; }));
    var g = c.createLinearGradient(0, minY, 0, horizon + 10);
    g.addColorStop(0, capColor); g.addColorStop(Math.min(0.95, capDepth), colTop); g.addColorStop(1, colBot);
    c.beginPath(); c.moveTo(pts[0][0], horizon + 40);
    pts.forEach(function (p) { c.lineTo(p[0], p[1]); });
    c.lineTo(pts[pts.length - 1][0], horizon + 40); c.closePath();
    c.fillStyle = g; c.fill();
  }
  function spruce(c, x, y, h, col, snowCol) {
    var w = h * 0.42;
    c.fillStyle = col;
    for (var k = 0; k < 4; k++) {
      var ty = y - h + k * h * 0.22, tw = w * (0.45 + k * 0.2);
      c.beginPath(); c.moveTo(x, ty); c.lineTo(x - tw, ty + h * 0.34); c.lineTo(x + tw, ty + h * 0.34); c.closePath(); c.fill();
      c.strokeStyle = snowCol; c.lineWidth = Math.max(1, h * 0.05);
      c.beginPath(); c.moveTo(x - tw * 0.85, ty + h * 0.31); c.lineTo(x - tw * 0.2, ty + h * 0.27); c.stroke();
    }
    c.fillStyle = "#2b1d16"; c.fillRect(x - h * 0.04, y - h * 0.05, h * 0.08, h * 0.08);
  }

  function paintBackground() {
    var c = bctx, rand = rng(1921);
    var skyTop = mix(P.skyTop, GREY.skyTop, mode === "night" ? overcast * 0.35 : overcast * 0.85);
    var skyBot = mix(P.skyBot, GREY.skyBot, mode === "night" ? overcast * 0.25 : overcast * 0.8);
    var g = c.createLinearGradient(0, 0, 0, horizon);
    g.addColorStop(0, skyTop); g.addColorStop(1, skyBot);
    c.fillStyle = g; c.fillRect(0, 0, Wd, Ht);

    // зорі / місяць / сонце
    stars = [];
    if (mode === "night" && overcast < 0.85) {
      for (var s = 0; s < (mobile ? 70 : 140); s++) stars.push({ x: rand() * Wd, y: rand() * horizon * 0.85,
        r: rand() * 1.2 + 0.3, p: rand() * 6.28, sp: 0.6 + rand() * 1.6 });
      glow(c, Wd * 0.82, horizon * 0.25, 42, "rgba(220,230,255,0.25)");
      c.fillStyle = "#f4f1e6"; c.beginPath(); c.arc(Wd * 0.82, horizon * 0.25, 13, 0, 6.29); c.fill();
      c.fillStyle = skyTop; c.beginPath(); c.arc(Wd * 0.82 + 6, horizon * 0.25 - 3, 11, 0, 6.29); c.fill();
    } else if (mode !== "night" && overcast < 0.7) {
      var sy = mode === "dusk" ? horizon * 0.72 : horizon * 0.28;
      glow(c, Wd * 0.8, sy, 90, mode === "dusk" ? "rgba(255,170,110,0.55)" : "rgba(255,244,214,0.6)");
      c.fillStyle = mode === "dusk" ? "#ffd2a1" : "#fff8e7";
      c.beginPath(); c.arc(Wd * 0.8, sy, 16, 0, 6.29); c.fill();
    }

    // три пасма Свидовця: дальнє, середнє, ближнє (висота — від місця над схилом)
    var room = Math.min(horizon * 0.62, 230);
    fillRidge(c, ridge(rand, horizon - room * 0.5, room * 0.55, 0.1, 14), P.far, P.mid, P.cap, 0.38);
    fillRidge(c, ridge(rand, horizon - room * 0.2, room * 0.38, 0.16, 10), P.mid, P.near, P.cap, 0.32);
    // туман у долинах, коли низька хмарність
    if (fog > 0) {
      var fg = c.createLinearGradient(0, horizon - 90, 0, horizon + 5);
      fg.addColorStop(0, "rgba(200,212,226,0)"); fg.addColorStop(1, "rgba(200,212,226," + (0.75 * fog) + ")");
      c.fillStyle = fg; c.fillRect(0, horizon - 90, Wd, 95);
    }
    fillRidge(c, ridge(rand, horizon + 6, Math.max(14, room * 0.1), 0.25, 8), P.near, P.near, P.cap, 0.2);

    // схил
    var sg = c.createLinearGradient(0, horizon, 0, Ht);
    sg.addColorStop(0, P.slopeTop); sg.addColorStop(1, P.slopeBot);
    c.fillStyle = sg;
    c.beginPath(); c.moveTo(0, horizon + 4);
    for (var x = 0; x <= Wd; x += 20) c.lineTo(x, horizon + 4 + 5 * Math.sin(x * 0.012));
    c.lineTo(Wd, Ht); c.lineTo(0, Ht); c.closePath(); c.fill();
    // мʼякі заструги: короткі нерівні дуги, гуртом — як вітрові хвилі на снігу
    c.lineCap = "round";
    for (var k = 0; k < (mobile ? 26 : 60); k++) {
      var py = rand(), yy = horizon + 12 + py * py * (Ht - horizon - 12);
      var len = (40 + rand() * 120) * (0.4 + py), x0 = rand() * Wd;
      c.strokeStyle = mode === "night" ? "rgba(255,255,255," + (0.04 + rand() * 0.05) + ")"
        : "rgba(255,255,255," + (0.25 + rand() * 0.35) + ")";
      c.lineWidth = 0.8 + py * 1.4;
      c.beginPath(); c.moveTo(x0, yy);
      c.quadraticCurveTo(x0 + len / 2, yy - (2 + rand() * 4) * (0.5 + py), x0 + len, yy + rand() * 2);
      c.stroke();
      c.strokeStyle = "rgba(90,115,150," + (mode === "night" ? 0.12 : 0.1) + ")";
      c.beginPath(); c.moveTo(x0 + 3, yy + 2); c.quadraticCurveTo(x0 + len / 2, yy, x0 + len - 3, yy + 2 + rand() * 2); c.stroke();
    }
    // смереки по краях схилу (центр вільний для райдерів)
    var snowOnTree = mode === "night" ? "rgba(205,217,234,0.8)" : "rgba(255,255,255,0.95)";
    var trees = [];
    for (var t = 0; t < (mobile ? 9 : 18); t++) {
      var side = rand() < 0.5 ? rand() * 0.2 : 0.8 + rand() * 0.2;
      var depth = rand();
      trees.push({ x: side * Wd, y: horizon + 6 + depth * (Ht - horizon) * 0.55, h: 18 + depth * 46 });
    }
    trees.sort(function (a, b) { return a.y - b.y; }).forEach(function (tr) { spruce(c, tr.x, tr.y, tr.h, P.tree, snowOnTree); });

    clouds = [];
    var nClouds = Math.round(2 + overcast * 6);
    for (var q = 0; q < nClouds; q++) clouds.push({ x: rand() * Wd, y: 15 + rand() * horizon * 0.45,
      w: 90 + rand() * 140, sp: 3 + rand() * 6 });
  }

  function glow(c, x, y, r, col) {
    var g = c.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, col); g.addColorStop(1, "rgba(255,255,255,0)");
    c.fillStyle = g; c.beginPath(); c.arc(x, y, r, 0, 6.29); c.fill();
  }

  // ───────────── Сніг у шапці ─────────────
  function initFlakes() {
    var base = (Wd * Ht) / (mobile ? 9000 : 7000);
    var n = Math.round(base * (0.35 + Math.min(1.7, snowRate * 1.3)));
    n = Math.min(n, mobile ? 120 : 240);
    flakes = [];
    var r = rng(7);
    for (var k = 0; k < n; k++) flakes.push(newFlake(r(), r() * Ht, r));
  }
  function newFlake(xr, y, r) {
    r = r || Math.random;
    var z = r();
    return { x: xr * Wd, y: y, z: z, s: 1 + z * 2.6, v: 18 + z * 42, ph: r() * 6.3 };
  }
  function drawFlakes(dt, time) {
    for (var k = 0; k < flakes.length; k++) {
      var f = flakes[k];
      f.y += f.v * dt; f.x += (drift * (0.4 + f.z) + Math.sin(time * 0.8 + f.ph) * 8) * dt;
      if (f.y > Ht + 6) { f.y = -6; f.x = Math.random() * Wd; }
      if (f.x > Wd + 8) f.x = -8; else if (f.x < -8) f.x = Wd + 8;
      ctx.globalAlpha = 0.45 + f.z * 0.5;
      var d = f.s * 2.4;
      ctx.drawImage(dot, f.x - d / 2, f.y - d / 2, d, d);
    }
    ctx.globalAlpha = 1;
  }

  // ───────────── Бордисти ─────────────
  var OUTFITS = [
    { jacket: "#e76624", pants: "#1d3557", board: "#338ced", helmet: "#f4f4f4" },
    { jacket: "#00a888", pants: "#2b2d42", board: "#e24d8b", helmet: "#222831" },
    { jacket: "#d28e05", pants: "#3a2e5c", board: "#0aac23", helmet: "#f4f4f4" },
    { jacket: "#9887ef", pants: "#1b263b", board: "#eb6263", helmet: "#e9ecef" }
  ];
  var riderSeq = 0;
  function newRider(delay) {
    var o = OUTFITS[riderSeq++ % OUTFITS.length];
    return {
      o: o, t: -delay, dur: 7.5 + Math.random() * 2.5, phase: Math.random() * 6.28,
      turns: 2.2 + Math.random() * 1.2, cx: 0.35 + Math.random() * 0.3, amp: 0.16 + Math.random() * 0.08,
      trail: [], prevDx: 0, fade: 1
    };
  }
  function riderState(r, t) {
    var p = Math.pow(Math.max(0, Math.min(1, t)), 1.55);       // перспектива: прискорюється до нас
    var s = (0.22 + 1.05 * p) * kScale;
    var y = horizon + 14 + (Ht + 70 - horizon) * p;
    var ang = 6.283 * r.turns * t + r.phase;
    var x = Wd * r.cx + Wd * r.amp * (0.35 + p) * Math.sin(ang);
    return { x: x, y: y, s: s, ang: ang, p: p };
  }
  function updateRider(r, dt) {
    r.t += dt / r.dur;
    if (r.t < 0) return;
    if (r.t > 1.08) {   // поїхав за кадр — старий слід тане, новий райдер зверху
      oldTrails.push({ pts: r.trail, a: 1 });
      var nr = newRider(0.15 + Math.random() * 0.6);
      for (var k in nr) r[k] = nr[k];
      return;
    }
    var st = riderState(r, r.t), st2 = riderState(r, r.t + 0.004);
    var dx = (st2.x - st.x), dy = (st2.y - st.y);
    r.heading = Math.atan2(dx, dy);                              // 0 — прямо вниз схилом
    var curv = -Math.sin(st.ang);                               // бік, у який повертаємо
    r.lean = curv * 0.38 * Math.min(1, 0.4 + st.p);
    r.st = st;
    r.trail.push({ x: st.x, y: st.y + 2 * st.s, s: st.s });
    if (r.trail.length > 260) r.trail.shift();
    // пил з-під дошки: найбільше в дузі, в зовнішній бік повороту
    var carve = Math.abs(Math.sin(st.ang));
    var n = (mobile ? 1.4 : 2.4) * powder * (0.3 + carve) * (0.4 + st.s);
    if (Math.sign(dx) !== Math.sign(r.prevDx) && st.p > 0.05) n += (mobile ? 12 : 22) * powder * st.s;  // вершина дуги
    r.prevDx = dx;
    var out = -Math.sign(curv) || 1;
    for (var k2 = 0; k2 < n; k2++) emitPuff(st, out);
  }
  function emitPuff(st, out) {
    if (puffs.length > (mobile ? 320 : 650)) return;
    var s = st.s;
    puffs.push({
      x: st.x + out * (8 + Math.random() * 14) * s, y: st.y + (Math.random() * 4 - 2) * s,
      vx: out * (40 + Math.random() * 120) * s + (Math.random() - 0.5) * 30 * s,
      vy: -(50 + Math.random() * 170) * s * (0.6 + powder * 0.5),
      life: 0.7 + Math.random() * 1.0, age: 0, size: (4 + Math.random() * 9) * s, g: 260 * s
    });
  }
  function drawPuffs(dt) {
    for (var k = puffs.length - 1; k >= 0; k--) {
      var q = puffs[k];
      q.age += dt;
      if (q.age > q.life) { puffs.splice(k, 1); continue; }
      q.vy += q.g * dt * 0.55; q.vx *= 0.985; q.vy *= 0.985;
      q.x += (q.vx + drift * 0.6) * dt; q.y += q.vy * dt;
      var a = 1 - q.age / q.life, d = q.size * (1 + q.age * 1.8);
      ctx.globalAlpha = a * 0.85;
      ctx.drawImage(dot, q.x - d / 2, q.y - d / 2, d, d);
    }
    ctx.globalAlpha = 1;
  }
  var oldTrails = [];
  function drawTrail(pts, alpha) {
    if (pts.length < 2) return;
    ctx.lineCap = "round";
    for (var k = 1; k < pts.length; k++) {
      var a = pts[k - 1], b = pts[k];
      ctx.globalAlpha = alpha * Math.min(1, k / 30 + 0.2);
      ctx.strokeStyle = P.groove; ctx.lineWidth = 9 * b.s;
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
      ctx.strokeStyle = "rgba(255,255,255,0.55)"; ctx.lineWidth = 1.4 * b.s;
      ctx.beginPath(); ctx.moveTo(a.x, a.y - 4 * b.s); ctx.lineTo(b.x, b.y - 4 * b.s); ctx.stroke();
    }
    ctx.globalAlpha = 1;
  }
  function roundRect(c, x, y, w, h, r) {
    c.beginPath(); c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + h, r); c.arcTo(x + w, y + h, x, y + h, r);
    c.arcTo(x, y + h, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath();
  }
  function limb(c, pts, w, col) {
    c.strokeStyle = col; c.lineWidth = w; c.lineCap = "round"; c.lineJoin = "round";
    c.beginPath(); c.moveTo(pts[0][0], pts[0][1]);
    for (var k = 1; k < pts.length; k++) c.lineTo(pts[k][0], pts[k][1]);
    c.stroke();
  }
  function drawRider(r, time) {
    if (!r.st || r.t < 0) return;
    var st = r.st, o = r.o, c = ctx;
    c.save(); c.translate(st.x, st.y); c.scale(st.s, st.s);
    // тінь
    c.fillStyle = mode === "night" ? "rgba(5,10,25,0.35)" : "rgba(60,80,120,0.25)";
    c.beginPath(); c.ellipse(4, 3, 30, 6, 0, 0, 6.29); c.fill();
    // дошка (поперек схилу, крутиться за курсом)
    c.save(); c.rotate(r.heading * 0.55);
    roundRect(c, -27, -4, 54, 8, 4); c.fillStyle = o.board; c.fill();
    c.fillStyle = "rgba(0,0,0,0.35)"; c.fillRect(-14, -4, 6, 8); c.fillRect(8, -4, 6, 8);   // кріплення
    c.restore();
    // у пухляку дошку видно лише частково — снігова «хвиля» біля ніг
    if (powder > 0.5) {
      c.globalAlpha = Math.min(0.7, powder * 0.5);
      for (var k = -2; k <= 2; k++) c.drawImage(dot, k * 12 - 10, -5, 20, 11);
      c.globalAlpha = 1;
    }
    // тіло нахилене всередину дуги
    c.rotate(r.lean);
    var bob = Math.sin(time * 6 + r.phase) * 0.8;
    limb(c, [[-10, -3], [-15, -16 + bob], [-6, -28]], 7, o.pants);
    limb(c, [[10, -3], [14, -16 + bob], [6, -28]], 7, o.pants);
    roundRect(c, -11, -52, 22, 27, 8); c.fillStyle = o.jacket; c.fill();
    c.strokeStyle = "rgba(0,0,0,0.25)"; c.lineWidth = 1.2;
    c.beginPath(); c.moveTo(0, -50); c.lineTo(0, -28); c.stroke();
    // руки для балансу: внутрішня ближче до снігу
    var inner = r.lean > 0 ? 1 : -1;
    limb(c, [[-9, -47], [-21, -40], [-28 + (inner < 0 ? 2 : 0), -31 + (inner < 0 ? 9 : 0)]], 6, o.jacket);
    limb(c, [[9, -47], [21, -40], [28 - (inner > 0 ? 2 : 0), -31 + (inner > 0 ? 9 : 0)]], 6, o.jacket);
    c.fillStyle = "#1b1b1b";
    c.beginPath(); c.arc(-28 + (inner < 0 ? 2 : 0), -31 + (inner < 0 ? 9 : 0), 3.4, 0, 6.29); c.fill();
    c.beginPath(); c.arc(28 - (inner > 0 ? 2 : 0), -31 + (inner > 0 ? 9 : 0), 3.4, 0, 6.29); c.fill();
    // шолом і маска
    c.fillStyle = o.helmet; c.beginPath(); c.arc(0, -60, 8.5, 0, 6.29); c.fill();
    var gg = c.createLinearGradient(-7, 0, 7, 0);
    gg.addColorStop(0, "#ff9f43"); gg.addColorStop(0.5, "#ee5a9b"); gg.addColorStop(1, "#5f6dff");
    roundRect(c, -7.5, -62, 15, 6, 3); c.fillStyle = gg; c.fill();
    c.fillStyle = "rgba(255,255,255,0.6)"; c.fillRect(-5, -61, 4, 1.2);
    c.restore();
  }

  // ───────────── Кадр ─────────────
  var last = 0, running = false, rafId = 0;
  function frame(ts) {
    var time = ts / 1000, dt = Math.min(0.05, last ? time - last : 0.016);
    last = time;
    ctx.drawImage(bg, 0, 0, Wd, Ht);
    // зорі мерехтять
    for (var k = 0; k < stars.length; k++) {
      var s = stars[k];
      ctx.globalAlpha = 0.35 + 0.65 * Math.abs(Math.sin(time * s.sp + s.p));
      ctx.fillStyle = "#fff"; ctx.fillRect(s.x, s.y, s.r, s.r);
    }
    ctx.globalAlpha = 1;
    // хмари пливуть
    for (var q = 0; q < clouds.length; q++) {
      var cl = clouds[q];
      cl.x += (cl.sp + drift * 0.15) * dt;
      if (cl.x - cl.w > Wd) cl.x = -cl.w; if (cl.x + cl.w < 0) cl.x = Wd + cl.w;
      ctx.globalAlpha = mode === "night" ? 0.12 + overcast * 0.2 : 0.35 + overcast * 0.4;
      for (var b = 0; b < 5; b++) ctx.drawImage(dot, cl.x + (b - 2) * cl.w * 0.22 - cl.w * 0.3, cl.y - cl.w * 0.16 + (b % 2) * 6, cl.w * 0.6, cl.w * 0.32);
    }
    ctx.globalAlpha = 1;
    // сліди
    for (var j = oldTrails.length - 1; j >= 0; j--) {
      oldTrails[j].a -= dt / 3;
      if (oldTrails[j].a <= 0) { oldTrails.splice(j, 1); continue; }
      drawTrail(oldTrails[j].pts, oldTrails[j].a);
    }
    riders.forEach(function (r) { updateRider(r, dt); drawTrail(r.trail, 1); });
    // дальній райдер малюється першим
    riders.slice().sort(function (a, b) { return (a.st ? a.st.y : 0) - (b.st ? b.st.y : 0); })
      .forEach(function (r) { drawRider(r, time); });
    drawPuffs(dt);
    drawFlakes(dt, time);
    if (running) rafId = requestAnimationFrame(frame);
  }

  function staticFrame() {
    // стоп-кадр: райдер посеред дуги з хмарою пилу
    riders = [newRider(0)];
    var r = riders[0];
    r.phase = 1.2; r.cx = 0.5;
    for (var k = 0; k < 70; k++) updateRider(r, r.dur / 110);
    for (var j = 0; j < 30; j++) { puffs.forEach(function (q) { q.age += 0.004; }); }
    var keep = running; running = false;
    frame(performance.now());
    running = keep;
  }

  function start() {
    if (running || !animOn || !heroVisible || document.hidden) return;
    running = true; last = 0; rafId = requestAnimationFrame(frame);
  }
  function stop() { running = false; cancelAnimationFrame(rafId); }

  riders = [newRider(0), newRider(0.45)];
  resize();
  if (animOn) start(); else staticFrame();

  var rt;
  window.addEventListener("resize", function () {
    clearTimeout(rt);
    rt = setTimeout(function () { resize(); if (!animOn) staticFrame(); }, 150);
  });
  document.addEventListener("visibilitychange", function () { document.hidden ? stop() : start(); });
  if ("IntersectionObserver" in window) {
    new IntersectionObserver(function (es) {
      heroVisible = es[0].isIntersecting;
      heroVisible ? start() : stop();
    }).observe(hero);
  }

  // ───────────── Сніг на всій сторінці (позаду карток) ─────────────
  var pc = document.getElementById("page-snow"), pctx = pc && pc.getContext("2d");
  var pf = [], pRun = false, pLast = 0, pW = 0, pH = 0;
  function pResize() {
    if (!pc) return;
    pW = window.innerWidth; pH = window.innerHeight;
    pc.width = pW * DPR; pc.height = pH * DPR; pc.style.width = pW + "px"; pc.style.height = pH + "px";
    pctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    var n = Math.min(mobile ? 45 : 90, Math.round((pW * pH) / 16000 * (0.5 + Math.min(1.5, snowRate))));
    pf = [];
    for (var k = 0; k < n; k++) pf.push({ x: Math.random() * pW, y: Math.random() * pH, z: Math.random(), ph: Math.random() * 6.3 });
  }
  function pFrame(ts) {
    var t = ts / 1000, dt = Math.min(0.05, pLast ? t - pLast : 0.016);
    pLast = t;
    pctx.clearRect(0, 0, pW, pH);
    for (var k = 0; k < pf.length; k++) {
      var f = pf[k];
      f.y += (14 + f.z * 30) * dt; f.x += (drift * (0.3 + f.z * 0.6) + Math.sin(t * 0.7 + f.ph) * 6) * dt;
      if (f.y > pH + 5) { f.y = -5; f.x = Math.random() * pW; }
      if (f.x > pW + 5) f.x = -5; else if (f.x < -5) f.x = pW + 5;
      pctx.globalAlpha = 0.25 + f.z * 0.45;
      var d = 2.5 + f.z * 4;
      pctx.drawImage(dot, f.x - d / 2, f.y - d / 2, d, d);
    }
    if (pRun) requestAnimationFrame(pFrame);
  }
  function pStart() { if (pc && animOn && !pRun && !document.hidden) { pRun = true; pLast = 0; pc.hidden = false; requestAnimationFrame(pFrame); } }
  function pStop() { pRun = false; }
  if (pc) {
    pResize();
    window.addEventListener("resize", pResize);
    document.addEventListener("visibilitychange", function () { document.hidden ? pStop() : pStart(); });
    if (animOn) pStart(); else pc.hidden = true;
  }

  // ───────────── Перемикач анімацій ─────────────
  var btn = document.getElementById("anim-toggle");
  function syncBtn() {
    if (!btn) return;
    btn.setAttribute("aria-pressed", animOn ? "true" : "false");
    btn.textContent = animOn ? "❄️ Анімації: так" : "❄️ Анімації: ні";
    document.documentElement.classList.toggle("no-anim", !animOn);
  }
  if (btn) {
    btn.hidden = false;
    btn.addEventListener("click", function () {
      animOn = !animOn;
      try { localStorage.setItem("dragobrat-anim", animOn ? "on" : "off"); } catch (e) { /* ок */ }
      if (animOn) { start(); pStart(); } else { stop(); pStop(); if (pc) pc.hidden = true; staticFrame(); }
      syncBtn();
    });
  }
  syncBtn();

  // ───────────── Підпис «зараз на Драгобраті» ─────────────
  var chip = document.getElementById("now-chip");
  if (chip && idx >= 0) {
    var dirs = ["Пн", "ПнСх", "Сх", "ПдСх", "Пд", "ПдЗх", "Зх", "ПнЗх"];
    var parts = [];
    if (W_NOW.temp != null) parts.push((W_NOW.temp > 0 ? "+" : W_NOW.temp < 0 ? "−" : "") + Math.abs(Math.round(W_NOW.temp)) + "° на 1700 м");
    parts.push(snowRate >= 0.1 ? "сніг " + snowRate.toFixed(1) + " см/год" : (W_NOW.cloud < 30 ? "ясно" : W_NOW.cloud < 75 ? "хмарно з проясненнями" : "хмарно"));
    parts.push("вітер " + dirs[Math.round(((W_NOW.wdir || 0) % 360) / 45) % 8] + " " + Math.round(W_NOW.wind || 0) + " км/год");
    chip.textContent = "Зараз на Драгобраті: " + parts.join(" · ");
    chip.hidden = false;
  }

  // ───────────── Картки зʼявляються плавно ─────────────
  var cards = document.querySelectorAll(".card");
  if (animOn && "IntersectionObserver" in window) {
    document.documentElement.classList.add("reveal-ready");
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } });
    }, { rootMargin: "0px 0px -8% 0px" });
    cards.forEach(function (c) { io.observe(c); });
  }
})();
