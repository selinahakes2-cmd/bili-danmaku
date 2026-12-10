/* ======================================================================
 * viz.js —— 所有 canvas 可视化的绘制逻辑
六个块：弹幕瀑布背景、高级弹幕复现器、3D 星河、词云、情绪曲线、时段热力。
这里只负责"画"，数据从 app.js 的 loader 传进来。
 * 本文件由 tools/split_app_js.py 生成，手改请直接改源文件。
 * ====================================================================== */
const replay = {
  items: [], duration: 30, t: 0, playing: false, raf: 0, last: 0,
  ready: false, speed: 1,
};

async function loadReplay() {
  const d = await api("/api/advanced?limit=400");
  replay.duration = d.duration || 30;
  replay.items = d.items.map((it) => ({
    ...it,
    t0: it.progress + (it.delay || 0),
    span: Math.max(it.dur || 0, 1200),
  }));
  replay.ready = true;

  // 每秒"画面上有多少条高级弹幕"：用来找最热闹的一秒，也画成底部密度条
  const secs = Math.max(1, Math.ceil(replay.duration));
  replay.hist = new Array(secs).fill(0);
  for (const it of replay.items) {
    const a = Math.max(0, Math.floor(it.t0 / 1000));
    const b = Math.min(secs - 1, Math.floor((it.t0 + it.span) / 1000));
    for (let s = a; s <= b; s += 1) replay.hist[s] += 1;
  }
  // 打开就先停在最热闹的一秒，别让人对着几乎空白的画面以为坏了
  const peak = replay.hist.indexOf(Math.max(...replay.hist));
  replay.t = Math.max(0, peak) * 1000;

  $("replayCount").textContent = `${d.total} 条高级弹幕`;
  updateReplayUi();
  drawStage();
}

function stageCtx() {
  const cv = $("stage");
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth || 640;
  const h = cv.clientHeight || 360;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
  }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w, h };
}

function drawStage() {
  const { ctx, w, h } = stageCtx();
  ctx.clearRect(0, 0, w, h);

  // 背景：安全的"画面"网格 + 中线，让人能感觉到坐标范围
  ctx.strokeStyle = "rgba(255,255,255,.06)";
  ctx.lineWidth = 1;
  for (let i = 1; i < 4; i += 1) {
    ctx.beginPath(); ctx.moveTo((w / 4) * i, 0); ctx.lineTo((w / 4) * i, h); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(0, (h / 4) * i); ctx.lineTo(w, (h / 4) * i); ctx.stroke();
  }

  const t = replay.t;
  let shown = 0;
  for (const it of replay.items) {
    if (t < it.t0 || t > it.t0 + it.span) continue;
    shown += 1;
    const u = it.dur > 0 ? Math.min(1, (t - it.t0) / it.dur) : 0;
    const size = Math.min(34, 10 + it.size * 4);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillStyle = it.color === 16777215
      ? "#ffffff"
      : `#${it.color.toString(16).padStart(6, "0")}`;
    ctx.font = `600 ${size}px "${it.font}", "Microsoft YaHei", sans-serif`;
    ctx.shadowColor = "rgba(0,0,0,.75)";

    // 贴边的字会被画布切掉一半，先把坐标夹回可视区（底部留 14px 给密度条）
    const cx = (v) => Math.max(size * 0.6, Math.min(w - size * 0.6, v));
    const cy = (v) => Math.max(size * 0.7 + 2, Math.min(h - 14 - size * 0.7, v));

    // 残影：沿运动方向回画一两帧，字符弹幕连起来才像"动"的
    if (it.dur > 0 && (it.x1 !== it.x0 || it.y1 !== it.y0)) {
      for (let k = 1; k <= 2; k += 1) {
        const ug = Math.max(0, u - 0.09 * k);
        ctx.globalAlpha = it.alpha * (0.26 / k);
        ctx.shadowBlur = 0;
        ctx.fillText(
          it.text,
          cx((it.x0 + (it.x1 - it.x0) * ug) * w),
          cy((it.y0 + (it.y1 - it.y0) * ug) * h),
        );
      }
    }

    ctx.globalAlpha = it.alpha;
    ctx.shadowBlur = 6;
    const px = cx((it.x0 + (it.x1 - it.x0) * u) * w);
    const py = cy((it.y0 + (it.y1 - it.y0) * u) * h);
    if (it.kind === "advanced_path") {
      ctx.strokeStyle = "rgba(251,114,153,.55)";
      ctx.beginPath();
      ctx.arc(px, py, size * 0.9, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.fillText(it.text, px, py);
    ctx.shadowBlur = 0;
  }
  ctx.globalAlpha = 1;

  // 底部密度条：整段视频哪几秒"有戏"一眼可见，当前秒高亮
  if (replay.hist && replay.hist.length) {
    const stripH = 11;
    const maxN = Math.max(1, ...replay.hist);
    const bw = w / replay.hist.length;
    replay.hist.forEach((n, i) => {
      const bh = Math.max(1.5, (n / maxN) * stripH);
      const on = t >= i * 1000 && t < (i + 1) * 1000;
      ctx.fillStyle = on ? "rgba(251,114,153,.95)" : "rgba(251,114,153,.26)";
      ctx.fillRect(i * bw, h - bh, Math.max(1, bw - 1.2), bh);
    });
  }

  $("stageHint").hidden = shown > 0;
  $("replayCount").textContent =
    `${replay.items.length} 条高级弹幕 · 当前画面 ${shown} 条`;
}

function updateReplayUi() {
  const total = replay.duration * 1000;
  $("replaySeek").value = String(Math.round((replay.t / total) * 1000));
  $("replayTime").textContent = `${mmss(replay.t)} / ${mmss(total)}`;
}

function replayLoop(ts) {
  if (!replay.playing) return;
  if (!replay.last) replay.last = ts;
  const dt = Math.min(ts - replay.last, 120);
  replay.last = ts;
  replay.t += dt * replay.speed;
  const total = replay.duration * 1000;
  if (replay.t >= total) {
    replay.t = total;
    pauseReplay();
  }
  drawStage();
  updateReplayUi();
  replay.raf = requestAnimationFrame(replayLoop);
}

function playReplay() {
  if (!replay.ready) return;
  if (replay.t >= replay.duration * 1000) replay.t = 0;
  replay.playing = true;
  replay.last = 0;
  $("replayBtn").textContent = "暂停";
  replay.raf = requestAnimationFrame(replayLoop);
}

function pauseReplay() {
  replay.playing = false;
  cancelAnimationFrame(replay.raf);
  $("replayBtn").textContent = "播放";
}

/* ------------------------------------------------------------------ *
 * 【板块 11】3D 弹幕墙（弹幕星河）
 *   坐标：x 轴 = 发送时间（这条视频的弹幕从 2020 排到 2026），y/z 轴用哈希散开
 *   投影：手写透视 —— 先绕 Y 轴转、再绕 X 轴转，然后 scale = f/(f+z)
 *   为什么不用 three.js：多一个 600KB 依赖，只为了画 326 个点不划算
 * ------------------------------------------------------------------ */

const nebula = {
  pts: [], rotY: 0.6, rotX: -0.25, zoom: 1, spin: true,
  raf: 0, last: 0, drag: null, ready: false,
};

/** 简单哈希：把 dmid 变成 0~1 的稳定随机数（同一条弹幕每帧位置不变） */

function hash01(n) {
  let x = Math.sin(n * 12.9898) * 43758.5453;
  return x - Math.floor(x);
}

async function loadNebula() {
  const d = await api("/api/points?limit=2000");
  const items = d.items || [];
  const n = items.length;
  // 用"最大 progress"当视频长度，省得再多请求一个接口
  const maxP = items.reduce((a, it) => Math.max(a, it.progress || 0), 0);
  const dur = Math.max(1000, maxP || 29000);
  nebula.pts = items.map((it) => {
    const r1 = hash01(it.dmid);
    const r2 = hash01(it.dmid + 7.7);
    const r3 = hash01(it.dmid + 31.3);
    // 螺旋塔：高度 = 时间轴（越靠上越晚），绕一圈圈转上来，
    // 一眼能看出"弹幕是怎么一股股涌进来的"
    const t = Math.min(1, Math.max(0, (it.progress || 0) / dur));
    const angle = t * Math.PI * 2 * 2.4 + (r1 - 0.5) * 0.9;
    const radius = 0.85 + r2 * 0.38;
    return {
      x: Math.cos(angle) * radius,
      y: (0.5 - t) * 4.2,
      z: Math.sin(angle) * radius,
      color: it.color === 16777215 || it.color === 0 ? null : it.color,
      text: it.content,
      adv: it.kind !== "text",
      big: r3 > 0.93,
    };
  });
  nebula.ready = true;
  $("nebulaCaption").textContent =
    `${n} 颗星 · 拖拽旋转 · 滚轮缩放 · 双击暂停自转`;
  nebulaLoop(0);
}

function nebulaProject(p, w, h) {
  const cy = Math.cos(nebula.rotY), sy = Math.sin(nebula.rotY);
  const cx = Math.cos(nebula.rotX), sx = Math.sin(nebula.rotX);
  // 绕 Y
  let x = p.x * cy - p.z * sy;
  let z = p.x * sy + p.z * cy;
  // 绕 X
  let y = p.y * cx - z * sx;
  z = p.y * sx + z * cx;
  const f = 3.2;                       // 焦距（数越大越"平"）
  const depth = z + 4.2;               // 把点推到相机前方
  const scale = (f / depth) * nebula.zoom;
  return {
    sx: w / 2 + x * scale * (w / 5.6),
    sy: h / 2 + y * scale * (h / 3.6),
    scale,
    depth,
  };
}

function nebulaDraw() {
  const cv = $("nebula");
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth || 640;
  const h = cv.clientHeight || 280;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
  }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  // 竖直的时间轴：塔底 00:00，塔顶 视频结束
  ctx.strokeStyle = "rgba(251,114,153,.16)";
  ctx.lineWidth = 1;
  ctx.setLineDash([3, 5]);
  ctx.beginPath();
  ctx.moveTo(w / 2, h - 18);
  ctx.lineTo(w / 2, 14);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = "rgba(255,255,255,.32)";
  ctx.font = '11px "Microsoft YaHei", sans-serif';
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.fillText("00:00", w / 2 + 8, h - 16);
  ctx.fillText("结束", w / 2 + 8, 16);

  const list = [];
  for (const p of nebula.pts) {
    const s = nebulaProject(p, w, h);
    if (s.depth < 0.6) continue;       // 跑到相机后面的点不画
    list.push({ p, s });
  }
  list.sort((a, b) => b.s.depth - a.s.depth);   // 远的先画（画家算法）

  for (const { p, s } of list) {
    const r = Math.max(0.7, Math.min(4.2, s.scale * 1.9));
    const alpha = Math.max(0.12, Math.min(0.95, 1.15 - s.depth / 5.2));
    ctx.globalAlpha = alpha;
    ctx.beginPath();
    ctx.arc(s.sx, s.sy, r, 0, Math.PI * 2);
    ctx.fillStyle = p.color
      ? `#${p.color.toString(16).padStart(6, "0")}`
      : (p.adv ? "#00a1d6" : "#fb7299");
    ctx.fill();
  }

  // 只给最近、且不太挤的几颗星浮出文字，否则满屏糊
  // 埃及象形字/生僻符号在多数系统里是"豆腐块"，宁可不画
  const hasGlyphRisk = (s) => /[\u{10000}-\u{10FFFF}\u{2F00}-\u{2FDF}]/u.test(s);
  let labels = 0;
  const placed = [];
  const seen = new Set();
  ctx.font = '12px "Microsoft YaHei", sans-serif';
  for (const { p, s } of list) {
    if (labels >= 5) break;
    if (s.depth > 3.0 || s.scale < 0.95) continue;
    if (!p.text || p.text.length > 14) continue;
    if (hasGlyphRisk(p.text)) continue;
    if (seen.has(p.text)) continue;   // 同一句满屏复制的不重复标
    // 轴标（"结束"/"00:00"）在画布上下边缘，别去撞
    if (s.sy < 28 || s.sy > h - 34) continue;
    // 文字统一挂在星星右侧 + 引线：星团密集在中心，
    // 以前居中画字会几家字叠在一起（"生来不能吃躺平"压住"李规"）
    const tw = ctx.measureText(p.text).width;
    const x0 = s.sx + 9;
    const y0 = s.sy - 9;
    const box = [x0 - 5, y0 - 12, x0 + tw + 7, y0 + 4];
    if (placed.some((b) => !(box[2] < b[0] || box[0] > b[2] || box[3] < b[1] || box[1] > b[3]))) continue;
    placed.push(box);
    seen.add(p.text);
    const a = Math.max(0.45, 1.1 - s.depth / 3.4);
    ctx.globalAlpha = a * 0.5;
    ctx.strokeStyle = "#8b93a7";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(s.sx + 3, s.sy);
    ctx.lineTo(x0 - 3, y0 - 4);
    ctx.stroke();
    ctx.globalAlpha = a;
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    ctx.fillStyle = p.color ? `#${p.color.toString(16).padStart(6, "0")}` : "#f2f4f8";
    ctx.fillText(p.text, x0, y0);
    labels += 1;
  }
  ctx.globalAlpha = 1;
}

function nebulaLoop(ts) {
  if (!nebula.raf) nebula.raf = 1;    // 标记在跑
  if (!nebula.last) nebula.last = ts;
  const dt = Math.min(ts - nebula.last, 100);
  nebula.last = ts;
  if (nebula.spin && !nebula.drag) nebula.rotY += dt * 0.00016;
  nebulaDraw();
  nebula.raf = requestAnimationFrame(nebulaLoop);
}

function bindNebula() {
  const cv = $("nebula");
  cv.addEventListener("mousedown", (e) => {
    nebula.drag = { x: e.clientX, y: e.clientY, rotY: nebula.rotY, rotX: nebula.rotX };
  });
  window.addEventListener("mousemove", (e) => {
    if (!nebula.drag) return;
    nebula.rotY = nebula.drag.rotY + (e.clientX - nebula.drag.x) * 0.006;
    nebula.rotX = Math.max(-1.2, Math.min(1.2, nebula.drag.rotX + (e.clientY - nebula.drag.y) * 0.004));
  });
  window.addEventListener("mouseup", () => { nebula.drag = null; });
  cv.addEventListener("wheel", (e) => {
    e.preventDefault();
    nebula.zoom = Math.max(0.5, Math.min(3.5, nebula.zoom * (e.deltaY > 0 ? 0.92 : 1.08)));
  }, { passive: false });
  cv.addEventListener("dblclick", () => { nebula.spin = !nebula.spin; });
}

/* ------------------------------------------------------------------ *
 * 【板块 8】事件绑定与启动
 * ------------------------------------------------------------------ */

const rain = {
  items: [],
  pool: [],
  ctx: null,
  w: 0,
  h: 0,
  running: false,
  last: 0,
};

function rainSetup() {
  const canvas = $("rain");
  if (!canvas) return false;
  rain.ctx = canvas.getContext("2d");
  const resize = () => {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    rain.w = window.innerWidth;
    rain.h = window.innerHeight;
    canvas.width = Math.round(rain.w * dpr);
    canvas.height = Math.round(rain.h * dpr);
    canvas.style.width = rain.w + "px";
    canvas.style.height = rain.h + "px";
    rain.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  };
  resize();
  window.addEventListener("resize", resize);
  return true;
}

function rainSpawn(initial) {
  if (!rain.pool.length) return;
  const text = rain.pool[Math.floor(Math.random() * rain.pool.length)];
  rain.items.push({
    x: Math.random() * rain.w,
    y: initial ? Math.random() * rain.h : -20,
    vy: 14 + Math.random() * 26,
    alpha: 0.03 + Math.random() * 0.06,
    size: 11 + Math.random() * 5,
    color: ["#fb7299", "#00a1d6", "#ffd166", "#c7d0dd"][Math.floor(Math.random() * 4)],
    text,
  });
  if (rain.items.length > 70) rain.items.shift();
}

function rainLoop(ts) {
  if (!rain.running) return;
  const dt = Math.min(0.05, (ts - rain.last) / 1000 || 0.016);
  rain.last = ts;
  const ctx = rain.ctx;
  ctx.clearRect(0, 0, rain.w, rain.h);
  for (const item of rain.items) {
    item.y += item.vy * dt;
    if (item.y > rain.h + 20) {
      item.y = -20;
      item.x = Math.random() * rain.w;
    }
    ctx.globalAlpha = item.alpha;
    ctx.fillStyle = item.color;
    ctx.font = `${item.size}px "Microsoft YaHei", sans-serif`;
    ctx.fillText(item.text, item.x, item.y);
  }
  ctx.globalAlpha = 1;
  if (Math.random() < 0.22) rainSpawn(false);
  requestAnimationFrame(rainLoop);
}

function startRain() {
  if (rain.running || !rainSetup()) return;
  rain.running = true;
  for (let i = 0; i < 18; i += 1) rainSpawn(true);
  requestAnimationFrame((ts) => {
    rain.last = ts;
    rainLoop(ts);
  });
}

/* ------------------------------------------------------------------ *
 * 【板块 10】词云
 *   作用：把最高频的词画成一朵"越大越常出现"的云。
 *   原理：
 *     · 字号按 sqrt(词频) 缩放（线性缩放会让第一名吃掉整个画布）
 *     · 布局用阿基米德螺旋：从中心向外找第一个不重叠的位置
 *     · 用 measureText 量真实宽度，避免中英文混排时框不准
 * ------------------------------------------------------------------ */

const CLOUD_COLORS = ["#fb7299", "#00a1d6", "#ffd166", "#a06cd5", "#4ecdc4", "#ff9f68"];

/* 词云状态：布局只算一次，之后每帧只改透明度/缩放 —— 这样才有"呼吸感" */

const cloud = {
  boxes: [], dur: 30, focus: 0, last: 0, raf: 0, running: false, W: 560, H: 300,
};

async function loadWords() {
  const data = await api("/api/words?top=70");
  const items = data.items || [];
  cloud.dur = Math.max(6, replay.duration || 30);
  layoutCloud(items);
  if (!cloud.running) startCloudLoop();
  const top = items[0];
  $("moodCaption").textContent = top
    ? `${num(data.total)} 条有效弹幕 · 最热词「${top.word}」${top.n} 次`
    : "还没有足够的弹幕";
}

/* 布局：阿基米德螺旋 + 矩形碰撞检测，位置定下来就不再变 */

function layoutCloud(items) {
  const canvas = $("wordcloud");
  if (!canvas) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const W = canvas.clientWidth || 560;
  const H = 300;
  canvas.width = Math.round(W * dpr);
  canvas.height = Math.round(H * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";

  cloud.W = W;
  cloud.H = H;
  cloud.dpr = dpr;
  cloud.boxes = [];

  if (!items.length) {
    ctx.fillStyle = "rgba(255,255,255,.35)";
    ctx.font = '15px "Microsoft YaHei", sans-serif';
    ctx.fillText("还没有数据，点「立即同步一次」", W / 2, H / 2);
    return;
  }

  const maxN = Math.max(...items.map((i) => i.n));
  const minN = Math.min(...items.map((i) => i.n));
  const placedBoxes = [];
  const cx = W / 2;
  const cy = H / 2;

  items.forEach((item, idx) => {
    const weight = maxN === minN ? 0.5 : (item.n - minN) / (maxN - minN);
    const size = 12 + Math.sqrt(weight) * 40;      // 12 ~ 52 px
    ctx.font = `700 ${size}px "Microsoft YaHei", sans-serif`;
    const wpx = ctx.measureText(item.word).width + 8;
    const hpx = size * 1.15;

    let placed = null;
    for (let step = 0; step < 900; step += 1) {
      const t = step * 0.22;
      const radius = 3.2 * t;
      const x = cx + radius * Math.cos(t) * 1.5;
      const y = cy + radius * Math.sin(t);
      const box = { x: x - wpx / 2, y: y - hpx / 2, w: wpx, h: hpx };
      if (box.x < 2 || box.y < 2 || box.x + box.w > W - 2 || box.y + box.h > H - 2) continue;
      const hit = placedBoxes.some((b) => (
        box.x < b.x + b.w && box.x + box.w > b.x && box.y < b.y + b.h && box.y + box.h > b.y
      ));
      if (!hit) { placed = { x, y, box }; break; }
    }
    if (!placed) return;
    placedBoxes.push(placed.box);
    cloud.boxes.push({
      word: item.word,
      n: item.n,
      t: Number(item.t || 0),
      x: placed.x,
      y: placed.y,
      size,
      color: CLOUD_COLORS[idx % CLOUD_COLORS.length],
      weight,
      box: placed.box,
    });
  });
}

/* 每帧：越接近"当前时间焦点"的词越亮、越靠前的还会轻微脉动 */

function drawCloudFrame(now) {
  const canvas = $("wordcloud");
  if (!canvas || !cloud.boxes.length) return;
  const ctx = canvas.getContext("2d");
  ctx.setTransform(cloud.dpr, 0, 0, cloud.dpr, 0, 0);
  ctx.clearRect(0, 0, cloud.W, cloud.H);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";

  const dur = Math.max(1, cloud.dur);
  const win = Math.max(2.5, dur * 0.28);
  cloud.boxes.forEach((box) => {
    let d = Math.abs(box.t - cloud.focus);
    d = Math.min(d, dur - d);                    // 环形距离：结尾和开头也算邻居
    let alpha = d > win ? 0.10 : 0.28 + 0.72 * (1 - d / win);
    let scale = 1;
    if (d < 1.2) {
      scale = 1 + 0.07 * Math.sin(now / 160);
      alpha = 1;
    }
    ctx.globalAlpha = alpha;
    ctx.fillStyle = box.color;
    ctx.font = `700 ${(box.size * scale).toFixed(1)}px "Microsoft YaHei", sans-serif`;
    ctx.fillText(box.word, box.x, box.y);
  });
  ctx.globalAlpha = 1;

  // 右下角标一下"焦点在视频第几秒"，让人明白这是一条时间轴
  ctx.fillStyle = "rgba(255,255,255,.30)";
  ctx.font = '12px "Microsoft YaHei", sans-serif';
  ctx.textAlign = "right";
  ctx.fillText(`当前 ${mmss(cloud.focus * 1000)}`, cloud.W - 8, cloud.H - 10);
  ctx.textAlign = "center";
}

function cloudLoop(ts) {
  if (!cloud.running) return;
  const dt = Math.min(0.05, (ts - cloud.last) / 1000 || 0.016);
  cloud.last = ts;
  // 复现器在播时词云跟着走；否则自己慢慢扫一遍
  if (replay.playing) cloud.focus = replay.t / 1000;
  else cloud.focus = (cloud.focus + dt * 2.2) % Math.max(1, cloud.dur);
  drawCloudFrame(ts);
  cloud.raf = requestAnimationFrame(cloudLoop);
}

function startCloudLoop() {
  cloud.running = true;
  cloud.last = 0;
  cloud.raf = requestAnimationFrame(cloudLoop);
}

/* 点词云上的词 → 弹幕流只看含这个词的 */

function cloudClick(event) {
  const canvas = $("wordcloud");
  if (!canvas || !cloud.boxes.length) return;
  const rect = canvas.getBoundingClientRect();
  const x = ((event.clientX - rect.left) / rect.width) * cloud.W;
  const y = ((event.clientY - rect.top) / rect.height) * cloud.H;
  for (const box of cloud.boxes) {
    const b = box.box;
    if (x >= b.x && x <= b.x + b.w && y >= b.y && y <= b.y + b.h) {
      $("search").value = box.word;
      state.keyword = box.word;
      loadFeed().catch(() => {});
      $("moodCaption").textContent = `已按「${box.word}」过滤弹幕流，清空搜索框可恢复`;
      return;
    }
  }
}

/* ------------------------------------------------------------------ *
 * 【板块 11】情绪曲线
 *   作用：把"每个时间桶的平均情绪"画成一条带面积的曲线。
 *   原理：
 *     · 纵轴 -1 ~ +1，中轴 0；正值填绿、负值填红
 *     · 面积用 lineTo 收口 + fill，比柱状图更像"心跳"
 *     · score 为 null 的桶（没弹幕）直接跳过，曲线断开而不是掉到 0
 * ------------------------------------------------------------------ */

function drawMood(data) {
  const canvas = $("mood");
  if (!canvas) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const W = canvas.clientWidth || 560;
  const H = 300;
  canvas.width = Math.round(W * dpr);
  canvas.height = Math.round(H * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);

  const items = data.items || [];
  const padL = 8;
  const padR = 8;
  const padT = 18;
  const padB = 26;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const mid = padT + plotH / 2;
  const xAt = (i) => padL + (items.length <= 1 ? 0 : (plotW * i) / (items.length - 1));
  const yAt = (score) => mid - score * (plotH / 2) * 0.92;

  ctx.strokeStyle = "rgba(255,255,255,.10)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(padL, mid);
  ctx.lineTo(W - padR, mid);
  ctx.stroke();

  // 音量条：情绪之外，还要看得出"哪一段人多"
  const maxVol = Math.max(1, ...items.map((i) => i.volume));
  const barW = Math.max(2, plotW / Math.max(items.length, 1) - 2);
  items.forEach((item, i) => {
    const h = (item.volume / maxVol) * plotH * 0.36;
    ctx.fillStyle = "rgba(255,255,255,.07)";
    ctx.fillRect(xAt(i) - barW / 2, H - padB - h, barW, h);
  });

  // 曲线 + 面积
  const pts = [];
  items.forEach((item, i) => {
    if (item.score === null || item.score === undefined) return;
    pts.push({ x: xAt(i), y: yAt(item.score), score: item.score });
  });
  if (pts.length > 1) {
    const grad = ctx.createLinearGradient(0, padT, 0, H - padB);
    grad.addColorStop(0, "rgba(78,205,196,.35)");
    grad.addColorStop(0.5, "rgba(78,205,196,.05)");
    grad.addColorStop(1, "rgba(251,114,153,.30)");
    ctx.beginPath();
    ctx.moveTo(pts[0].x, mid);
    for (const p of pts) ctx.lineTo(p.x, p.y);
    ctx.lineTo(pts[pts.length - 1].x, mid);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    ctx.beginPath();
    pts.forEach((p, i) => (i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)));
    ctx.strokeStyle = "#4ecdc4";
    ctx.lineWidth = 2;
    ctx.lineJoin = "round";
    ctx.stroke();

    ctx.fillStyle = "#ffd166";
    for (const p of pts) {
      ctx.beginPath();
      ctx.arc(p.x, p.y, 2.6, 0, Math.PI * 2);
      ctx.fill();
    }
  } else {
    ctx.fillStyle = "rgba(255,255,255,.35)";
    ctx.font = '15px "Microsoft YaHei", sans-serif';
    ctx.textAlign = "center";
    ctx.fillText("还没有足够的弹幕算情绪", W / 2, H / 2);
  }

  ctx.font = '11px "Microsoft YaHei", sans-serif';
  ctx.fillStyle = "rgba(255,255,255,.45)";
  ctx.textAlign = "left";
  ctx.fillText("+1", padL + 2, padT + 4);
  ctx.fillText("-1", padL + 2, H - padB - 2);
  ctx.textAlign = "right";
  ctx.fillText(`${Math.round(data.duration || 0)}s`, W - padR, H - 8);

  const avg = Number(data.average || 0);
  const mood = avg > 0.08 ? "整体偏正向" : avg < -0.08 ? "整体偏负向" : "整体比较平和";
  $("moodHint").textContent = `${mood}（均分 ${avg.toFixed(3)}，${num(data.total)} 条计入）`;
}

/* ------------------------------------------------------------------ *
 * 【板块 12】监控列表 + 刷屏榜
 *   作用：页面底部管理"要盯哪些视频"，并公布刷屏最多的话。
 * ------------------------------------------------------------------ */

function drawHeatmap(d) {
  const canvas = $("heatmap");
  if (!canvas) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const W = canvas.clientWidth || 900;
  const H = 260;
  canvas.width = Math.round(W * dpr);
  canvas.height = Math.round(H * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);

  const padL = 46;
  const padB = 26;
  const padT = 8;
  const cols = d.x_buckets || 40;
  const rows = 24;
  const cw = (W - padL - 8) / cols;
  const ch = (H - padT - padB) / rows;
  const max = Math.max(1, d.max || 1);

  const grid = new Map();
  (d.cells || []).forEach(([x, h, n]) => grid.set(`${x},${h}`, n));

  // 亮度基准：不能用 max（最热一格常是离群值，按它归一其他格子全糊成一色）。
  // 用 P95 当分母，超过它的按满亮算，弱格子才拉得开层次。
  const counts = (d.cells || []).map((c) => c[2]).sort((a, b) => a - b);
  const p95 = counts.length ? counts[Math.floor((counts.length - 1) * 0.95)] : 0;
  const base = Math.max(1, p95);

  // 纵轴：每 3 小时标一次
  ctx.font = '11px "Microsoft YaHei", sans-serif';
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  for (let h = 0; h < rows; h += 1) {
    if (h % 3 !== 0) continue;
    ctx.fillStyle = "rgba(255,255,255,.32)";
    ctx.fillText(`${String(h).padStart(2, "0")}点`, padL - 8, padT + h * ch + ch / 2);
  }
  ctx.textAlign = "center";
  for (let x = 0; x < cols; x += 1) {
    for (let h = 0; h < rows; h += 1) {
      const n = grid.get(`${x},${h}`) || 0;
      if (!n) continue;
      // 先按 P95 归一、再开 1.2 次方：小格子压暗、接近峰值才亮到顶，
      // 这样午休那一段的峰值才会真的"跳"出来
      const k = Math.min(1, Math.pow(n / base, 1.2));
      ctx.fillStyle = `rgba(251,114,153,${(0.06 + k * 0.94).toFixed(3)})`;
      ctx.fillRect(padL + x * cw, padT + h * ch, Math.max(1, cw - 1), Math.max(1, ch - 1));
    }
  }

  // 横轴：4 个时间刻度（两端对齐到画布内侧，别被裁掉）
  ctx.fillStyle = "rgba(255,255,255,.32)";
  ctx.textBaseline = "top";
  for (let i = 0; i <= 4; i += 1) {
    const ms = ((d.x_max_ms || 0) * i) / 4;
    const x = padL + ((W - padL - 8) * i) / 4;
    ctx.textAlign = i === 0 ? "left" : (i === 4 ? "right" : "center");
    ctx.fillText(mmss(ms), i === 4 ? x - 2 : x, H - padB + 6);
  }
  ctx.textAlign = "center";

  const hot = (d.cells || []).slice().sort((a, b) => b[2] - a[2])[0];
  $("heatCaption").textContent = hot
    ? `${num(d.total)} 条 · 最热一格 ${hot[2]} 条（${mmss((hot[0] / cols) * (d.x_max_ms || 0))} · ${hot[1]} 点）`
    : "还没有数据";
  $("heatHint").textContent = hot
    ? "横轴是视频进度，纵轴是观看时刻（0–23 点）；越亮说明那个时段同时刷的人越多。"
    : "横轴是视频进度，纵轴是观看时刻（0–23 点）。";
}

/* ------------------------------------------------------------------ *
 * 【板块 17】同义刷屏 / 梗聚类
 *   作用：把"换个说法刷同一个梗"的弹幕列出来（加空格、换标点、少一个字都算一簇）。
 *   原理：后端按原文聚合 → difflib 相似度聚类 → 簇内合计 ≥4 标刷屏。
 * ------------------------------------------------------------------ */
