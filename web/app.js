(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const CACHE_KEY = "live-status-snapshot-v1";
  const MY_ID = Math.random().toString(36).slice(2);
  const peers = new Map();

  let state = null;
  let etag = "";
  let es = null;
  let isLeader = false;
  let lastCacheAt = 0;

  const bc = ("BroadcastChannel" in window) ? new BroadcastChannel("live-status") : null;

  // ---------- 格式化 ----------

  const fmt = (n) => {
    n = Number(n || 0);
    if (n >= 1e8) return (n / 1e8).toFixed(2) + "亿";
    if (n >= 1e4) return (n / 1e4).toFixed(1) + "万";
    return n.toLocaleString("zh-CN");
  };
  const fmtSigned = (n) => {
    const v = Math.round(Number(n || 0));
    return (v > 0 ? "+" : "") + fmt(v);
  };
  const hhmm = (ts) => new Date(ts * 1000).toLocaleTimeString("zh-CN", {
    hour12: false, hour: "2-digit", minute: "2-digit",
  });
  const mdh = (ts) => new Date(ts * 1000).toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai", hour12: false,
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  });
  const duration = (sec) => {
    sec = Math.max(0, Math.round(sec || 0));
    if (sec < 60) return sec + " 秒";
    const m = Math.floor(sec / 60);
    if (m < 60) return m + " 分钟";
    const h = Math.floor(m / 60);
    return h + " 小时" + (m % 60 ? " " + (m % 60) + " 分" : "");
  };

  // ---------- 缓存（刷新先渲染旧数据） ----------

  function saveCache(payload) {
    const now = Date.now();
    if (now - lastCacheAt < 10000) return;
    lastCacheAt = now;
    try {
      localStorage.setItem(CACHE_KEY, JSON.stringify({ v: 1, savedAt: now, data: payload }));
    } catch (e) { /* 配额满了就算了 */ }
  }

  function loadCache() {
    try {
      const raw = localStorage.getItem(CACHE_KEY);
      if (!raw) return null;
      const box = JSON.parse(raw);
      if (!box || box.v !== 1 || Date.now() - box.savedAt > 3600 * 1000) return null;
      return box.data;
    } catch (e) { return null; }
  }

  // ---------- 状态条 ----------

  function setSync(tone, text) {
    const el = $("syncPill");
    el.textContent = text;
    el.className = "pill" + (tone === "bad" ? " is-bad" : tone === "warn" ? " is-warn" : tone === "ok" ? " is-live" : "");
  }

  // ---------- 渲染 ----------

  function apply(payload) {
    if (!payload || !payload.room) return;
    state = payload;
    render();
    saveCache(payload);
  }

  function render() {
    const p = state;
    if (!p) return;
    const room = p.room || {};
    const m = p.metrics || {};
    const up = p.upstream || {};

    $("liveDot").className = "dot" + (room.is_live ? " is-live" : "");
    const livePill = $("livePill");
    livePill.textContent = room.is_live ? "直播中" : "未开播";
    livePill.className = "pill" + (room.is_live ? " is-live" : "");

    $("anchorName").textContent = room.anchor_name || "未知主播";
    $("roomTitle").textContent = room.title || (room.is_live ? "直播中" : "当前没有开播");
    $("roomMeta").textContent = "房间号 " + (room.room_id || room.web_rid || "—") +
      (p.mode ? " · 采集模式 " + p.mode : "");

    $("kpiOnline").textContent = fmt(room.online_count);
    $("kpiOnlineSub").textContent = p.stale ? "数据已停止更新" : "更新于 " + hhmm(p.server_ts || 0);

    $("kpiPeak").textContent = fmt(m.peak_online);
    $("kpiPeakSub").textContent = "均值 " + fmt(m.avg_online) + " · 峰值/均值 " + (m.peak_avg_pct || 0) + "%";
    $("kpiTotal").textContent = fmt(room.total_users);
    $("kpiTotalSub").textContent = "直播间实时人数，非累计场观";
    $("kpiLikes").textContent = fmt(room.like_count);
    $("kpiLikesSub").textContent = "近 1 分钟 " + fmtSigned(m.like_rate_1m) + " /分";
    const dia = Number(room.diamonds || 0);
    $("kpiDiamond").textContent = dia > 0 ? fmt(dia) : "0";
    $("kpiDiamondSub").textContent = dia > 0
      ? "≈¥" + (Number(room.diamonds_cny) || 0).toLocaleString("zh-CN") + " · " + fmt(m.diamonds_per_min) + " 音浪/分"
      : "未收到礼物推送（音浪需登录态才推）";

    const hasFollowers = Number(room.follower_count) > 0;
    $("kpiFans").textContent = hasFollowers ? fmtSigned(m.fans_gain) : "—";
    $("kpiFansSub").textContent = hasFollowers ? "当前粉丝 " + fmt(room.follower_count) : "页面未暴露粉丝数";
    $("kpiAvg").textContent = fmt(m.avg_online);
    $("kpiAvgSub").textContent = "P50 " + fmt(m.p50_online) + " · P90 " + fmt(m.p90_online);
    $("kpiStay").textContent = m.avg_stay_sec ? duration(m.avg_stay_sec) : "—";
    $("kpiStaySub").textContent = "在线面积 ÷ 场观，非官方值";
    $("kpiMessages").textContent = fmt(up.messages);
    $("kpiMessagesSub").textContent = "帧 " + fmt(up.frames) + " · 礼物包 " + fmt(up.gift_packets);

    drawChart(p.viewer_series || [], m);
    renderSessions(p.sessions || []);
    renderMethods(p.throughput || {});

    if (p.stale) {
      setSync("warn", "数据停滞");
    } else if (up.connected) {
      setSync("ok", "已同步 " + hhmm(p.server_ts || 0));
    } else {
      setSync("warn", "等待采集");
    }
  }

  function renderSessions(sessions) {
    const tbody = $("sessionRows");
    $("sessionCount").textContent = sessions.length ? sessions.length + " 场" : "—";
    if (!sessions.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">暂无历史场次</td></tr>';
      return;
    }
    tbody.innerHTML = sessions.map((s) => {
      const end = s.end_ts || Math.floor(Date.now() / 1000);
      const gain = (s.follower_end || 0) - (s.follower_start || 0);
      const hasFans = (s.follower_end || 0) > 0;
      const live = !s.is_final;
      return "<tr>" +
        "<td>" + mdh(s.start_ts) + (live ? ' <span class="live">直播中</span>' : "") + "</td>" +
        "<td>" + duration(end - s.start_ts) + "</td>" +
        "<td>" + fmt(s.peak_online) + "</td>" +
        "<td>" + fmt(s.avg_online) + "</td>" +
        "<td>" + fmt(s.max_likes) + "</td>" +
        "<td>" + (hasFans ? fmtSigned(gain) : "—") + "</td>" +
        "</tr>";
    }).join("");
  }

  function renderMethods(tp) {
    const list = $("methodList");
    const items = tp.top_methods || [];
    $("methodMeta").textContent = tp.distinct_methods ? tp.distinct_methods + " 种 method" : "—";
    if (!items.length) {
      list.innerHTML = '<li class="empty-cell">等待 WebSocket 帧…</li>';
      return;
    }
    const max = Math.max.apply(null, items.map((it) => it[1])) || 1;
    list.innerHTML = items.map((it) => {
      const pct = Math.max(2, Math.round((it[1] / max) * 100));
      return '<li><span class="name">' + it[0] + '</span>' +
        '<span class="bar"><i style="width:' + pct + '%"></i></span>' +
        '<span class="num">' + fmt(it[1]) + '</span></li>';
    }).join("");
  }

  // ---------- 曲线 ----------

  function drawChart(series, metrics) {
    const canvas = $("chart");
    const empty = $("chartEmpty");
    const pts = series.filter((p) => p && p[1] > 0);
    if (!pts.length) {
      empty.hidden = false;
      const ctx = canvas.getContext("2d");
      ctx && ctx.clearRect(0, 0, canvas.width, canvas.height);
      return;
    }
    empty.hidden = true;

    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const w = rect.width, h = rect.height;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const pad = { l: 52, r: 14, t: 16, b: 26 };
    const iw = w - pad.l - pad.r;
    const ih = h - pad.t - pad.b;
    const values = pts.map((p) => p[1]);
    const maxV = Math.max.apply(null, values);
    const minV = Math.min.apply(null, values);
    const yTop = maxV * 1.1;
    const yBottom = Math.max(0, minV * 0.85);

    const x = (i) => pad.l + (iw * i) / Math.max(pts.length - 1, 1);
    const y = (v) => pad.t + ih - ((v - yBottom) / Math.max(yTop - yBottom, 1)) * ih;

    // 网格
    ctx.strokeStyle = "rgba(255,255,255,.06)";
    ctx.fillStyle = "#6b7684";
    ctx.font = "11px -apple-system, PingFang SC, sans-serif";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let i = 0; i <= 4; i++) {
      const v = yBottom + ((yTop - yBottom) * i) / 4;
      const yy = y(v);
      ctx.beginPath();
      ctx.moveTo(pad.l, yy);
      ctx.lineTo(w - pad.r, yy);
      ctx.stroke();
      ctx.fillText(fmt(Math.round(v)), pad.l - 8, yy);
    }

    // 面积
    const grad = ctx.createLinearGradient(0, pad.t, 0, pad.t + ih);
    grad.addColorStop(0, "rgba(245,198,107,.28)");
    grad.addColorStop(1, "rgba(245,198,107,0)");
    ctx.beginPath();
    ctx.moveTo(x(0), y(values[0]));
    pts.forEach((p, i) => ctx.lineTo(x(i), y(p[1])));
    ctx.lineTo(x(pts.length - 1), pad.t + ih);
    ctx.lineTo(x(0), pad.t + ih);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    // 线
    ctx.beginPath();
    pts.forEach((p, i) => (i ? ctx.lineTo(x(i), y(p[1])) : ctx.moveTo(x(0), y(p[1]))));
    ctx.strokeStyle = "#f5c66b";
    ctx.lineWidth = 1.8;
    ctx.lineJoin = "round";
    ctx.stroke();

    // 峰值标记
    const peakIdx = values.indexOf(maxV);
    ctx.beginPath();
    ctx.arc(x(peakIdx), y(maxV), 3.5, 0, Math.PI * 2);
    ctx.fillStyle = "#fff";
    ctx.fill();
    ctx.fillStyle = "#f5c66b";
    ctx.font = "600 11px -apple-system, PingFang SC, sans-serif";
    ctx.textBaseline = "bottom";
    const peakLabel = "峰值 " + fmt(maxV);
    const labelW = ctx.measureText(peakLabel).width;
    const px = Math.min(Math.max(x(peakIdx), pad.l + labelW / 2), pad.l + iw - labelW / 2);
    ctx.textAlign = "center";
    ctx.fillText(peakLabel, px, y(maxV) - 8);

    // 时间轴
    ctx.fillStyle = "#6b7684";
    ctx.font = "11px -apple-system, PingFang SC, sans-serif";
    ctx.textBaseline = "top";
    ctx.textAlign = "left";
    ctx.fillText(hhmm(pts[0][0]), pad.l, pad.t + ih + 6);
    ctx.textAlign = "right";
    ctx.fillText(hhmm(pts[pts.length - 1][0]), w - pad.r, pad.t + ih + 6);

    const span = pts[pts.length - 1][0] - pts[0][0];
    $("chartMeta").textContent = pts.length + " 点 · 跨度 " + duration(span);
    $("seriesNote").textContent = metrics && metrics.avg_stay_sec
      ? "曲线每 " + Math.max(1, Math.round(span / Math.max(pts.length - 1, 1))) + " 秒一个点；人均停留为估算值（在线面积 ÷ 场观）。"
      : "曲线为原始采样点，未做平滑。";
  }

  // ---------- 数据通道 ----------

  async function fetchSnapshot() {
    try {
      const headers = etag ? { "If-None-Match": etag } : {};
      const res = await fetch("/api/snapshot", { headers, cache: "no-store" });
      if (res.status === 304) return;
      if (!res.ok) {
        if (!state) setSync("bad", "还没有数据");
        return;
      }
      etag = res.headers.get("ETag") || "";
      apply(await res.json());
    } catch (e) {
      if (!state) setSync("bad", "接口不可用");
    }
  }

  function connectStream() {
    if (es) return;
    try {
      es = new EventSource("/api/stream");
    } catch (e) {
      startPolling();
      return;
    }
    es.addEventListener("snapshot", (ev) => {
      window.__got = Date.now();
      try {
        const payload = JSON.parse(ev.data);
        apply(payload);
        if (bc) bc.postMessage({ type: "snap", id: MY_ID, data: payload });
      } catch (e) { /* 忽略坏包 */ }
    });
    es.onopen = () => setSync("ok", "实时推送中");
    // 隧道 / 反代会把 SSE 缓冲住，8 秒收不到任何包就退回轮询
    setTimeout(() => {
      if (window.__got && Date.now() - window.__got < 8000) return;
      if (es) { es.close(); es = null; }
      setSync("warn", "轮询模式（每 5 秒）");
      startPolling();
    }, 8000);
    es.onerror = () => {
      setSync("warn", "重连中…");
      if (es) { es.close(); es = null; }
      setTimeout(() => { if (isLeader) connectStream(); }, 3000);
    };
  }

  function closeStream() {
    if (es) { es.close(); es = null; }
  }

  function startPolling() {
    if (window.__pollTimer) return;
    fetchSnapshot();
    window.__pollTimer = setInterval(() => { if (!es) fetchSnapshot(); }, 5000);
  }

  // ---------- 多标签页只会开一条长连接 ----------

  function becomeLeader() {
    if (isLeader) return;
    isLeader = true;
    connectStream();
  }

  function stepDown() {
    if (!isLeader) return;
    isLeader = false;
    closeStream();
    setSync("warn", "跟随其他标签页");
  }

  function evaluateLeadership() {
    const now = Date.now();
    peers.forEach((seen, id) => { if (now - seen > 6000) peers.delete(id); });
    let smallerAlive = false;
    peers.forEach((_seen, id) => { if (id < MY_ID) smallerAlive = true; });
    if (smallerAlive) stepDown();
    else becomeLeader();
  }

  if (bc) {
    bc.onmessage = (ev) => {
      const msg = ev.data;
      if (!msg || msg.id === MY_ID) return;
      if (msg.type === "hb") {
        peers.set(msg.id, Date.now());
        evaluateLeadership();
      } else if (msg.type === "snap" && msg.data) {
        apply(msg.data);
        setSync("ok", "已同步（其他标签页）");
      }
    };
    const heartbeat = () => { bc.postMessage({ type: "hb", id: MY_ID }); evaluateLeadership(); };
    heartbeat();
    setInterval(heartbeat, 2500);
    setTimeout(evaluateLeadership, 500);
  } else {
    becomeLeader();
  }

  // ---------- 启动 ----------

  const cached = loadCache();
  if (cached) apply(cached);
  fetchSnapshot();
  window.addEventListener("visibilitychange", () => {
    if (!document.hidden) fetchSnapshot();
  });
  window.addEventListener("resize", () => { if (state) drawChart(state.viewer_series || [], state.metrics || {}); });
})();