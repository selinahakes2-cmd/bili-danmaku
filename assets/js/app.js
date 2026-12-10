/* ======================================================================
 * app.js —— 页面逻辑：各板块的 loader、事件绑定、轮询与启动
依赖 core.js（工具）与 viz.js（绘制），所以最后加载。
 * 本文件由 tools/split_app_js.py 生成，手改请直接改源文件。
 * ====================================================================== */
async function loadVideo() {
  try {
    const v = await api("/api/video");
    $("title").textContent = v.title || "未知视频";
    $("upName").textContent = v.up_name ? `UP：${v.up_name}` : "—";
    $("duration").textContent = v.duration ? `时长 ${mmss(v.duration * 1000)}` : "—";
    $("statVideo").textContent = num(v.total_danmaku);
    if (v.cover) $("cover").src = "/api/cover?url=" + encodeURIComponent(v.cover);
    $("biliLink").href = `https://www.bilibili.com/video/${v.bvid}`;
    document.title = `${v.title} · 弹幕采集`;
    // 记住当前视频：之后所有 /api 请求和导出链接都带上它
    if (!state.bvid) state.bvid = v.bvid;
    const suffix = `?bvid=${encodeURIComponent(state.bvid)}`;
    $("csvLink").href = "/api/export.csv" + suffix;
    $("assLink").href = "/api/export.ass" + suffix;
  } catch (err) {
    $("title").textContent = "视频信息加载失败：" + err.message;
  }
}

/* ------------------------------------------------------------------ *
 * 【板块 3】统计卡 + 运行状态徽章
 * ------------------------------------------------------------------ */

async function loadStats() {
  const [s, st] = await Promise.all([api("/api/stats"), api("/api/status")]);
  $("statTotal").textContent = num(s.total);
  // 覆盖率：让"326 / 21,677"这种差距一眼看出来，别让人以为抓全了
  if (s.coverage !== null && s.coverage !== undefined) {
    $("statTotalHint").textContent = `条 · 占 B 站 ${s.coverage}%`;
  } else {
    $("statTotalHint").textContent = "条";
  }
  $("statToday").textContent = num(s.today);
  $("statMinute").textContent = num(s.last_min);

  const badge = $("statusBadge");
  if (st.stale) {
    badge.className = "badge err";
    badge.textContent = `连续 ${st.zero_rounds} 轮没数据 · 检查风控/接口`;
  } else if (st.last_error) {
    badge.className = "badge err";
    badge.textContent = "错误：" + String(st.last_error).slice(0, 26);
  } else if (st.state === "polling") {
    badge.className = "badge busy";
    badge.textContent = `同步中（每 ${st.interval}s）`;
  } else if (st.running) {
    badge.className = "badge on";
    badge.textContent = `运行中（每 ${st.interval}s）`;
  } else {
    badge.className = "badge";
    badge.textContent = "已停止";
  }

  const last = st.last_poll ? `上次同步 ${st.last_poll}` : "还没同步过";
  $("footerInfo").textContent =
    `${last} · 本次拉到 ${num(st.last_fetched)} 条 · 新增 ${num(st.last_inserted)} 条 · ` +
    `累计新增 ${num(st.inserted_total)} 条 · 共 ${num(st.polls)} 次轮询`;

  // 池子模式（匿名，只给几百条）vs 全量模式（配了 SESSDATA）vs 演示快照
  const mode = $("modeBadge");
  if (st.demo) {
    // 演示模式：数据来自 demo/api 的冻结快照，不连数据库也不联网
    badge.className = "badge mode demo";
    badge.textContent = "演示快照";
    mode.className = "badge mode demo";
    mode.textContent = "不联网";
    mode.title = "演示模式：页面数据来自本地快照，没有连接数据库，也没有发起任何抓取";
  } else if (st.history) {
    mode.className = "badge mode full";
    mode.textContent = "全量模式";
    mode.title = "已配置登录态，会拉这条视频的全部历史弹幕";
  } else {
    mode.className = "badge mode";
    mode.textContent = "池子模式";
    mode.title = "未配置 BILI_SESSDATA，只能拿到匿名池里的一部分弹幕";
  }
  return st;
}

/* ------------------------------------------------------------------ *
 * 【板块 4】弹幕流
 *   纯 DOM 构建（不用 innerHTML 拼字符串）—— 弹幕内容来自网络，
 *   直接拼字符串等于给自己开一个 XSS 后门。
 *
 *   刷新策略（2026-12 改）：原来是每 2 秒清空再重建 60 条 li。
 *   问题有两个：①用户正在往下翻的时候，整列表被重建，滚动位置会跳；
 *   ②明明没有新弹幕也在重建，纯属白干。
 *   现在：顶部 dmid 没变 → 只更新标题那行字，不碰 DOM；
 *         有新弹幕 → 只往前面插新的那几条（并裁掉末尾）；
 *         用户已经翻到下面 → 只更新计数，等他回到顶部再补。
 * ------------------------------------------------------------------ */

const feedState = { scope: null, top: null, pending: 0 };

function feedNode(item, fresh) {
  const li = document.createElement("li");
  if (fresh) li.classList.add("fresh");

  const at = document.createElement("span");
  at.className = "at";
  at.textContent = mmss(item.progress);

  const text = document.createElement("span");
  text.className = "text";
  text.textContent = item.content;
  // 弹幕自带颜色（B 站是 RGB 整数），纯白/黑色按主题色处理，其余保留原色
  const rgb = item.color || 16777215;
  if (rgb !== 16777215 && rgb !== 0) {
    text.style.color = `#${rgb.toString(16).padStart(6, "0")}`;
  }

  // 高级弹幕（mode=7）在库里存了原始 JSON，正文是解析出来的字，
  // 这里标一个 [高级] 让它和普通弹幕区分开，鼠标悬停能看原文
  const kind = item.kind || "text";
  if (kind !== "text") {
    const tag = document.createElement("i");
    tag.className = "tag-adv";
    tag.textContent = kind === "advanced_path" ? "轨迹" : "高级";
    at.append(" ", tag);
    if (item.raw) li.title = item.raw;
    if (kind === "advanced_broken") text.classList.add("broken");
  }

  // 刷屏标记：同文高频的那几句，压暗 + 标签，避免满屏都是同一句
  if (item.spam) {
    li.classList.add("is-spam");
    const tag = document.createElement("i");
    tag.className = "tag-spam";
    tag.textContent = "刷屏";
    at.append(" ", tag);
  }

  const when = document.createElement("span");
  when.className = "when";
  when.textContent = ago(item.ctime);

  li.append(at, text, when);
  return li;
}

async function loadFeed() {
  const params = new URLSearchParams({ limit: "60" });
  if (state.keyword) params.set("keyword", state.keyword);
  if (state.year) params.set("year", state.year);
  const data = await api("/api/danmaku?" + params.toString());

  const feed = $("feed");
  const scope = `${state.keyword || ""}|${state.year || ""}|${state.bvid || ""}`;
  const items = data.items || [];
  const top = items.length ? items[0].dmid : null;

  $("empty").hidden = items.length > 0;
  const scopeBits = [];
  if (state.year) scopeBits.push(`${state.year} 年`);
  if (state.keyword) scopeBits.push(`“${state.keyword}”`);
  const base = scopeBits.length
    ? `${scopeBits.join(" · ")} 匹配 ${num(data.total)} 条`
    : `共 ${num(data.total)} 条 · 显示最新 ${items.length} 条`;
  $("listCaption").textContent = feedState.pending
    ? `${base} · 上方还有 ${feedState.pending} 条新弹幕`
    : base;

  // 顺手把最近的几十条喂给背景瀑布（截短，避免一行字占满屏）
  rain.pool = items.slice(0, 50).map((i) => String(i.content).slice(0, 14));

  const scopeChanged = feedState.scope !== scope;
  if (!scopeChanged && feedState.top === top) return 0;   // 没新东西，不碰 DOM

  // 正在往下翻：不打断阅读，只记着"上面还有新的"，等回到顶部再补
  const scrolled = window.scrollY > 700;
  if (!scopeChanged && scrolled && feedState.top !== null) {
    const idx = items.findIndex((i) => i.dmid === feedState.top);
    feedState.pending = idx > 0 ? idx : 0;
    return 0;
  }

  let freshCount = 0;
  if (scopeChanged) {
    feed.textContent = "";
    for (const item of items) {
      const isNew = !state.known.has(item.dmid);
      state.known.add(item.dmid);
      if (isNew) freshCount += 1;
      feed.append(feedNode(item, isNew));
    }
  } else {
    // 增量：新弹幕排在旧的第一条之前（列表按 ctime 倒序）
    let stop = items.findIndex((i) => i.dmid === feedState.top);
    if (stop < 0) stop = items.length;          // 旧的顶部已经被挤出这 60 条了
    const fresh = items.slice(0, stop).reverse();   // 反转后按顺序 prepend，最新的在最上
    for (const item of fresh) {
      if (state.known.has(item.dmid)) continue;
      state.known.add(item.dmid);
      freshCount += 1;
      feed.prepend(feedNode(item, true));
    }
    while (feed.children.length > 60) feed.lastElementChild.remove();
  }

  feedState.scope = scope;
  feedState.top = top;
  feedState.pending = 0;
  if (state.known.size > 400) state.known = new Set([...state.known].slice(-200));
  return freshCount;
}

/* ------------------------------------------------------------------ *
 * 【板块 5】分布柱状图
 *   后端给每个时间桶的条数，这里换算成高度百分比
 * ------------------------------------------------------------------ */

async function loadDensity() {
  const d = await api("/api/density?buckets=60");
  const max = Math.max(...d.counts, 1);
  const box = $("density");
  box.textContent = "";
  d.counts.forEach((n, i) => {
    const bar = document.createElement("div");
    bar.className = "bar";
    bar.style.height = `${Math.max((n / max) * 100, n ? 4 : 0.8)}%`;
    bar.dataset.tip = `${mmss(i * d.bucket_ms)} · ${n} 条`;
    box.append(bar);
  });
  $("densityCaption").textContent =
    `视频 ${mmss(d.duration * 1000)}，均分 ${d.buckets} 段，最热闹的一段 ${num(max)} 条`;
}

/* ------------------------------------------------------------------ *
 * 【板块 6】手动同步
 * ------------------------------------------------------------------ */

async function doSync() {
  const btn = $("syncBtn");
  btn.disabled = true;
  const original = btn.textContent;
  btn.textContent = "同步中…";
  try {
    const r = await api("/api/sync", { method: "POST" });
    btn.textContent = r.inserted > 0 ? `新增 ${r.inserted} 条` : "暂无新弹幕";
    toast(
      r.inserted > 0
        ? `同步完成：拉到 ${num(r.fetched)} 条，新增 ${num(r.inserted)} 条`
        : `同步完成：拉到 ${num(r.fetched)} 条，没有新的`,
      r.inserted > 0 ? "ok" : "warn",
    );
    await Promise.all([loadStats(), loadFeed(), loadDensity()]);
  } catch (err) {
    btn.textContent = "失败：" + String(err.message).slice(0, 12);
    toast("同步失败：" + err.message, "err", 4200);
  } finally {
    setTimeout(() => {
      btn.disabled = false;
      btn.textContent = original;
    }, 1800);
  }
}

/* ------------------------------------------------------------------ *
 * 【板块 7】刷新循环
 * ------------------------------------------------------------------ */

async function tick() {
  if (!state.autoRefresh) return;
  if (document.hidden) return;          // 后台标签页不刷新，省请求也省电
  try {
    await Promise.all([loadStats(), loadFeed()]);
    setConn(true);
  } catch (err) {
    $("statusBadge").className = "badge err";
    $("statusBadge").textContent = "连接失败";
    setConn(false, "连不上本地服务，页面上的数字可能已过期。");
  }
}

function startTimers() {
  stopTimers();
  if (document.hidden) return;          // 切到后台后不重建定时器
  state.timer = setInterval(tick, POLL_MS);
  state.timerDensity = setInterval(() => {
    if (!document.hidden) loadDensity().catch(() => {});
  }, DENSITY_MS);
}

function stopTimers() {
  if (state.timer) clearInterval(state.timer);
  if (state.timerDensity) clearInterval(state.timerDensity);
  state.timer = state.timerDensity = null;
}

/* ------------------------------------------------------------------ *
 * 【板块 9】弹幕考古时间轴
 *   后端按年/月聚合，这里画成横向条带：
 *     条带长度 = 该时间段占总量的比例（也按最大值归一化，视觉更明显）
 *     点一下 = 只看那段时间的弹幕（再点取消）
 * ------------------------------------------------------------------ */

async function loadArchive(bucket) {
  if (bucket) state.bucket = bucket;
  const d = await api(`/api/timeline?bucket=${state.bucket}`);
  const box = $("archive");
  box.textContent = "";
  const max = Math.max(...d.items.map((i) => i.n), 1);

  d.items.forEach((it) => {
    const li = document.createElement("li");
    li.className = "arch-row" + (state.year === it.label ? " on" : "");
    li.dataset.label = it.label;

    const label = document.createElement("span");
    label.className = "arch-label";
    label.textContent = it.label;

    const track = document.createElement("span");
    track.className = "arch-track";
    const bar = document.createElement("i");
    bar.style.width = `${Math.max((it.n / max) * 100, 3)}%`;
    bar.style.setProperty("--p", String(it.share));
    track.append(bar);

    const count = document.createElement("span");
    count.className = "arch-n";
    count.textContent = `${num(it.n)} 条`;

    const extra = document.createElement("span");
    extra.className = "arch-extra";
    extra.textContent = it.top ? `最热 “${it.top.content}”` : "";

    li.append(label, track, count, extra);
    if (it.top) {
      li.title = `${it.label}：${num(it.n)} 条，占 ${(it.share * 100).toFixed(1)}%`
        + `\n高级弹幕 ${num(it.advanced)} 条，平均 ${it.avg_len} 字`
        + `\n出现最多的一条：「${it.top.content}」（${it.top.count} 次）`;
    }
    li.addEventListener("click", () => toggleYear(it.label));
    box.append(li);
  });

  const adv = d.items.reduce((s, i) => s + i.advanced, 0);
  $("archCaption").textContent =
    `${d.items.length} 个时间段 · 共 ${num(d.total)} 条 · 高级 ${num(adv)} 条`;
}

function toggleYear(label) {
  state.year = state.year === label ? null : label;
  [...$("archive").children].forEach((li) =>
    li.classList.toggle("on", li.dataset.label === state.year));
  loadFeed().catch(() => {});
  if (state.year) $("archHint").textContent = `正在只看 ${state.year} 年的弹幕，再点一次取消。`;
  else $("archHint").textContent = "点任意一段可以只看那段时间的弹幕，再点一次取消。";
}

/* ------------------------------------------------------------------ *
 * 【板块 10】高级弹幕复现器
 *   原料：/api/advanced 返回的 x0,y0,x1,y1（0~1 归一化坐标）、dur、delay、alpha、color
 *   做法：一个虚拟时钟 t（毫秒），每条弹幕在 [progress+delay, +span] 区间里可见，
 *        位置按 u=(t-t0)/dur 线性插值 —— 和 B 站播放器当年的行为一致。
 *   注意：dur=0 的是"定住不动"的弹幕，给它 1.2 秒展示窗口，否则一帧就没了。
 * ------------------------------------------------------------------ */

function bind() {
  $("syncBtn").addEventListener("click", doSync);

  $("autoRefresh").addEventListener("change", (e) => {
    state.autoRefresh = e.target.checked;
    if (state.autoRefresh) startTimers();
    else stopTimers();
  });

  let timer = null;
  $("search").addEventListener("input", (e) => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      state.keyword = e.target.value.trim();
      loadFeed().catch(() => {});
    }, 300);
  });

  // 考古时间轴：切换粒度
  $("bucketYear").addEventListener("click", () => switchBucket("year"));
  $("bucketMonth").addEventListener("click", () => switchBucket("month"));

  // 复现器：播放/暂停 + 拖动进度
  $("replayBtn").addEventListener("click", () => {
    if (replay.playing) pauseReplay();
    else playReplay();
  });
  $("replaySeek").addEventListener("input", (e) => {
    replay.t = (Number(e.target.value) / 1000) * replay.duration * 1000;
    drawStage();
    updateReplayUi();
  });

  bindNebula();

  // 词云 / 情绪：重算按钮
  $("moodBtn").addEventListener("click", () => {
    $("moodBtn").disabled = true;
    Promise.all([loadWords().catch(() => {}), loadMood().catch(() => {})])
      .finally(() => { $("moodBtn").disabled = false; });
  });

  // 名场面：重新定位
  $("hlBtn").addEventListener("click", () => {
    $("hlBtn").disabled = true;
    loadHighlights().catch(() => {}).finally(() => { $("hlBtn").disabled = false; });
  });

  // 分享卡：纯前端 canvas 合成，不经过后端
  $("shareBtn").addEventListener("click", () => {
    try {
      makeShareCard();
    } catch (err) {
      $("hlCaption").textContent = "生成分享卡失败：" + err.message;
    }
  });

  // 词云：点词过滤弹幕流
  $("wordcloud").addEventListener("click", cloudClick);

  // 复现器：录成视频（再点一次提前停止）
  $("recBtn").addEventListener("click", recordReplay);

  // 热力 / 同义刷屏：重算按钮
  $("heatBtn").addEventListener("click", () => {
    $("heatBtn").disabled = true;
    loadHeatmap().catch(() => {}).finally(() => { $("heatBtn").disabled = false; });
  });
  $("clusterBtn").addEventListener("click", () => {
    $("clusterBtn").disabled = true;
    loadClusters().catch(() => {}).finally(() => { $("clusterBtn").disabled = false; });
  });

  // 监控列表：粘贴 BV 号回车添加
  $("watchInput").addEventListener("keydown", async (event) => {
    if (event.key !== "Enter") return;
    const bvid = event.target.value.trim();
    if (!bvid) return;
    event.target.disabled = true;
    $("watchCaption").textContent = "正在添加…";
    try {
      const res = await api("/api/watch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ bvid }),
      });
      event.target.value = "";
      $("watchCaption").textContent = `已添加：${res.video.title}`;
      toast(`已开始监控：${res.video.title}`, "ok");
      await loadWatch();
    } catch (err) {
      $("watchCaption").textContent = "添加失败：" + err.message;
      toast("添加失败：" + err.message, "err", 3600);
    } finally {
      event.target.disabled = false;
    }
  });
}

function switchBucket(bucket) {
  if (state.bucket === bucket) return;
  state.bucket = bucket;
  $("bucketYear").classList.toggle("on", bucket === "year");
  $("bucketMonth").classList.toggle("on", bucket === "month");
  state.year = null;
  loadArchive().catch(() => {});
}

async function boot() {
  bind();
  await loadVideo().catch(() => {});
  await Promise.all([
    loadStats().catch(() => {}),
    loadFeed().catch(() => {}),
    loadDensity().catch(() => {}),
    loadArchive().catch(() => {}),
    loadReplay().catch(() => {}),
    loadNebula().catch(() => {}),
    loadWords().catch(() => {}),
    loadMood().catch(() => {}),
    loadWatch().catch(() => {}),
    loadSpam().catch(() => {}),
    loadHighlights().catch(() => {}),
    loadHeatmap().catch(() => {}),
    loadClusters().catch(() => {}),
  ]);
  startRain();
  startTimers();

  // 断线横幅上的「重试」：立刻补一次，不等下一个 2 秒
  const retry = $("connRetry");
  if (retry) {
    retry.addEventListener("click", () => {
      retry.disabled = true;
      Promise.all([tick(), loadDensity().catch(() => {})])
        .finally(() => { retry.disabled = false; });
    });
  }

  // 切走标签页就停表，切回来立刻补一次再继续 —— 后台空转纯属浪费
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopTimers();
    } else if (state.autoRefresh) {
      startTimers();
      tick();
    }
  });
}

/* ------------------------------------------------------------------ *
 * 【板块 9】弹幕瀑布背景
 *   作用：页面最底层飘着真实的弹幕文字，一眼就有"直播间"的感觉。
 *   原理：单个全屏 canvas，pointer-events:none 不挡点击；
 *        每条是 {x, y, vy, text, color}，出屏幕就从池子里再取一条。
 *        池子由 loadFeed() 喂（页面加载后才有字可飘）。
 * ------------------------------------------------------------------ */

async function loadMood() {
  const data = await api("/api/emotion?buckets=48");
  drawMood(data);
}

async function loadWatch() {
  const data = await api("/api/watch");
  const list = $("watchList");
  list.textContent = "";
  for (const item of data.items || []) {
    const li = document.createElement("li");
    li.className = "watch-row" + (item.bvid === state.bvid ? " on" : "");

    const btn = document.createElement("button");
    btn.className = "watch-main";
    btn.textContent = item.title || item.bvid;
    btn.title = item.bvid;
    btn.addEventListener("click", () => switchVideo(item.bvid));
    li.append(btn);

    const del = document.createElement("button");
    del.className = "watch-del";
    del.textContent = "移除";
    del.addEventListener("click", async () => {
      // 移除是不可逆的操作（重新添加要再拉一次元数据），先问一句
      if (!window.confirm(`不再监控「${item.title || item.bvid}」？\n已抓到的弹幕会保留。`)) return;
      del.disabled = true;
      try {
        await api(`/api/watch/${item.bvid}`, { method: "DELETE" });
        toast(`已移除：${item.title || item.bvid}`, "warn", 2400);
        await loadWatch();
      } catch (err) {
        del.disabled = false;
        toast("移除失败：" + err.message, "err", 3600);
      }
    });
    li.append(del);
    list.append(li);
  }
  $("watchCaption").textContent = `${(data.items || []).length} 个视频在监控`;
}

async function loadSpam() {
  const data = await api("/api/spam");
  const list = $("spamList");
  list.textContent = "";
  const items = (data.items || []).slice(0, 6);
  if (!items.length) {
    const li = document.createElement("li");
    li.className = "spam-row";
    li.textContent = "暂时没发现刷屏";
    list.append(li);
    return;
  }
  for (const item of items) {
    const li = document.createElement("li");
    li.className = "spam-row";
    const n = document.createElement("b");
    n.textContent = `×${item.n}`;
    const t = document.createElement("span");
    t.textContent = item.content.length > 18 ? item.content.slice(0, 18) + "…" : item.content;
    li.append(n, t);
    list.append(li);
  }
}

/* ------------------------------------------------------------------ *
 * 【板块 13】名场面定位
 *   作用：把"哪几秒最值得看"变成一排卡片，点一下就跳到复现器那一秒。
 *   原理：
 *     · 后端已经滑窗算完，这里只负责画（不在前端重算，免得两处口径不一致）
 *     · 卡片高度条 = score 相对最大值的比例，一眼看出哪段最猛
 *     · 点击 → 设 replay.t = 起点，自动播放并滚到复现器
 * ------------------------------------------------------------------ */

async function loadHighlights() {
  const data = await api("/api/highlights?window=3&top=8");
  const list = $("highlights");
  list.textContent = "";
  const items = data.items || [];
  if (!items.length) {
    const li = document.createElement("li");
    li.className = "hl-row";
    li.textContent = "数据太少，还定位不出名场面（至少要有 4 条非刷屏弹幕）";
    list.append(li);
    $("hlCaption").textContent = "—";
    return;
  }
  const maxScore = Math.max(...items.map((i) => i.score));
  for (const item of items) {
    const li = document.createElement("li");
    li.className = "hl-row";
    li.title = "点一下跳到复现器";

    const time = document.createElement("b");
    time.className = "hl-time";
    time.textContent = mmss(item.start_ms);

    const body = document.createElement("div");
    body.className = "hl-body";
    const meta = document.createElement("span");
    meta.className = "hl-meta";
    meta.textContent = `${item.n} 条 · ${item.uniq} 种说法 · 多样性 ${(item.diversity * 100).toFixed(0)}%`;
    const say = document.createElement("span");
    say.className = "hl-say";
    say.textContent = (item.samples || []).join(" / ") || "（没有可用样本）";
    body.append(meta, say);

    const bar = document.createElement("i");
    bar.className = "hl-bar";
    bar.style.width = `${Math.round((item.score / maxScore) * 100)}%`;

    li.append(time, body, bar);
    li.addEventListener("click", () => jumpReplay(item.start_ms));
    list.append(li);
  }
  $("hlCaption").textContent = `${items.length} 个名场面 · 窗口 ${data.window}s · 已排除刷屏`;
}

function jumpReplay(ms) {
  replay.t = Math.max(0, ms);
  if (!replay.playing) playReplay();
  drawStage();
  updateReplayUi();
  const panel = $("stage").closest(".panel");
  if (panel) panel.scrollIntoView({ behavior: "smooth", block: "center" });
}

/* ------------------------------------------------------------------ *
 * 【板块 14】分享卡
 *   作用：一键把"标题 + 统计 + 词云 + 热词"合成一张图，直接发群里。
 *   原理：
 *     · 全部在 canvas 里画（1200×630，接近 2:1，微信/QQ 都好看）
 *     · 词云不重新算，直接把页面上那块 canvas 用 drawImage 缩放贴上去
 *     · 用 toBlob + a[download] 触发下载，不需要后端参与
 * ------------------------------------------------------------------ */

function makeShareCard() {
  const W = 1200;
  const H = 630;
  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");

  // 背景：深色渐变 + 一层极淡的斜线纹理
  const grad = ctx.createLinearGradient(0, 0, W, H);
  grad.addColorStop(0, "#170f18");
  grad.addColorStop(0.55, "#1d1220");
  grad.addColorStop(1, "#101a24");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = "rgba(251,114,153,.08)";
  ctx.lineWidth = 1;
  for (let x = -H; x < W; x += 26) {
    ctx.beginPath();
    ctx.moveTo(x, H);
    ctx.lineTo(x + H, 0);
    ctx.stroke();
  }

  // 顶部品牌条
  ctx.fillStyle = "#fb7299";
  ctx.fillRect(0, 0, W, 6);
  ctx.fillStyle = "rgba(255,255,255,.55)";
  ctx.font = '600 20px "Microsoft YaHei", sans-serif';
  ctx.textAlign = "left";
  ctx.fillText("弹幕采集 · 数据快照", 48, 56);

  // 标题（太长就截断）
  const title = ($("title").textContent || "").trim();
  ctx.fillStyle = "#fff";
  ctx.font = '700 40px "Microsoft YaHei", sans-serif';
  const shortTitle = title.length > 22 ? title.slice(0, 22) + "…" : title;
  ctx.fillText(shortTitle, 48, 116);

  ctx.fillStyle = "rgba(255,255,255,.45)";
  ctx.font = '18px "Microsoft YaHei", sans-serif';
  ctx.fillText(($("upName").textContent || "—") + " · " + ($("duration").textContent || ""), 48, 152);

  // 四个数字
  const advMatch = ($("replayCount").textContent || "").match(/(\d+)\s*条高级/);
  const stats = [
    ["已收录", $("statTotal").textContent],
    ["高级弹幕", advMatch ? advMatch[1] : "—"],
    ["热词", (($("moodCaption").textContent || "").match(/「(.+?)」/) || [])[1] || "—"],
    ["B 站总数", $("statVideo").textContent],
  ];
  const boxW = 240;
  stats.forEach((s, i) => {
    const x = 48 + i * (boxW + 20);
    ctx.fillStyle = "rgba(255,255,255,.05)";
    ctx.fillRect(x, 190, boxW, 96);
    ctx.fillStyle = "rgba(255,255,255,.45)";
    ctx.font = '15px "Microsoft YaHei", sans-serif';
    ctx.fillText(s[0], x + 16, 218);
    ctx.fillStyle = "#ffd166";
    ctx.font = '700 30px "Microsoft YaHei", sans-serif';
    ctx.fillText(String(s[1]).slice(0, 8), x + 16, 258);
  });

  // 词云：把页面那块 canvas 贴过来（等比缩放到 520 宽、最多 232 高，别压到页脚）
  const cloudCanvas = $("wordcloud");
  if (cloudCanvas && cloudCanvas.width) {
    const cw = 520;
    const ch = Math.min(232, (cloudCanvas.height / cloudCanvas.width) * cw);
    ctx.drawImage(cloudCanvas, 48, 316, cw, ch);
  }

  // 右侧：名场面前三
  ctx.fillStyle = "rgba(255,255,255,.45)";
  ctx.font = '15px "Microsoft YaHei", sans-serif';
  ctx.fillText("名场面", 640, 330);
  const rows = [...document.querySelectorAll("#highlights .hl-row")].slice(0, 3);
  ctx.font = '600 17px "Microsoft YaHei", sans-serif';
  rows.forEach((row, i) => {
    const y = 366 + i * 62;
    const time = (row.querySelector(".hl-time") || {}).textContent || "";
    const meta = (row.querySelector(".hl-meta") || {}).textContent || "";
    const say = (row.querySelector(".hl-say") || {}).textContent || "";
    ctx.fillStyle = "#4ecdc4";
    ctx.fillText(time, 640, y);
    ctx.fillStyle = "rgba(255,255,255,.75)";
    const cut = say.length > 14 ? say.slice(0, 14) + "…" : say;
    ctx.fillText(cut, 706, y);
    ctx.fillStyle = "rgba(255,255,255,.35)";
    ctx.font = '13px "Microsoft YaHei", sans-serif';
    ctx.fillText(meta, 706, y + 20);
    ctx.font = '600 17px "Microsoft YaHei", sans-serif';
  });

  // 底部（压在渐变色带上，保证在词云下方不打架）
  ctx.fillStyle = "rgba(8,8,12,.55)";
  ctx.fillRect(0, H - 46, W, 46);
  ctx.fillStyle = "rgba(255,255,255,.45)";
  ctx.font = '14px "Microsoft YaHei", sans-serif';
  const stamp = new Date().toLocaleString("zh-CN", { hour12: false });
  ctx.fillText(`数据来源 api.bilibili.com · 生成于 ${stamp} · ${(state.bvid || "")}`, 48, H - 17);

  canvas.toBlob((blob) => {
    if (!blob) return;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `弹幕快照-${state.bvid || "video"}.png`;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
  }, "image/png");
}

async function switchVideo(bvid) {
  if (!bvid || bvid === state.bvid) return;
  state.bvid = bvid;
  state.known = new Set();       // 换视频后"新增高亮"要重新算
  state.year = null;
  await loadVideo().catch(() => {});
  await Promise.all([
    loadStats().catch(() => {}),
    loadFeed().catch(() => {}),
    loadDensity().catch(() => {}),
    loadArchive().catch(() => {}),
    loadReplay().catch(() => {}),
    loadNebula().catch(() => {}),
    loadWords().catch(() => {}),
    loadMood().catch(() => {}),
    loadSpam().catch(() => {}),
    loadWatch().catch(() => {}),
    loadHighlights().catch(() => {}),
    loadHeatmap().catch(() => {}),
    loadClusters().catch(() => {}),
  ]);
}

/* ------------------------------------------------------------------ *
 * 【板块 15】复现器录成视频
 *   作用：把 stage 这块 canvas 上的弹幕动画录成 webm，能直接发出去。
 *   原理：
 *     · canvas.captureStream(30) 把画布变成一路视频流（不需要摄像头）
 *     · MediaRecorder 收流 → 录到内存 → 停止时拼成 Blob 下载
 *     · 录制期间强制从头播一遍，并且隐藏"播放/暂停"按钮的闪烁干扰
 *   注意：只有 Chromium / Firefox 支持 webm 录制；Safari 会拿不到 mimeType，直接给出提示。
 * ------------------------------------------------------------------ */

const recorder = { active: false, media: null, chunks: [], mime: "" };

function pickMime() {
  const candidates = [
    "video/mp4;codecs=avc1.42E01E",     // 优先 mp4：Windows 双击就能播
    "video/mp4;codecs=avc1",
    "video/mp4",
    "video/webm;codecs=vp9",
    "video/webm;codecs=vp8",
    "video/webm",
  ];
  return candidates.find((m) => window.MediaRecorder && MediaRecorder.isTypeSupported(m)) || "";
}

function recordReplay() {
  const canvas = $("stage");
  if (!canvas || !replay.ready) return;
  if (recorder.active) {                 // 再点一次 = 提前停止
    stopRecording();
    return;
  }
  const mime = pickMime();
  if (!mime) {
    $("replayCount").textContent = "这台浏览器不支持录制 webm（试试 Chrome / Edge）";
    return;
  }
  let stream;
  try {
    stream = canvas.captureStream(30);
  } catch (err) {
    $("replayCount").textContent = "无法采集画布：" + err.message;
    return;
  }
  recorder.active = true;
  recorder.mime = mime;
  recorder.chunks = [];
  recorder.media = new MediaRecorder(stream, { mimeType: mime, videoBitsPerSecond: 4000000 });
  recorder.media.ondataavailable = (e) => { if (e.data && e.data.size) recorder.chunks.push(e.data); };
  recorder.media.onstop = () => {
    const blob = new Blob(recorder.chunks, { type: mime.split(";")[0] });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    const ext = mime.indexOf("mp4") >= 0 ? "mp4" : "webm";
    a.download = `弹幕动画-${state.bvid || "video"}.${ext}`;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    stream.getTracks().forEach((t) => t.stop());
    recorder.active = false;
    $("recBtn").textContent = "录成视频";
    $("recBtn").classList.remove("recording");
    $("replayCount").textContent = `已保存 ${(blob.size / 1024 / 1024).toFixed(1)} MB`;
  };

  // 从头播，保证录到的是完整一遍
  replay.t = 0;
  playReplay();
  recorder.media.start();
  $("recBtn").textContent = "停止并保存";
  $("recBtn").classList.add("recording");
  $("replayCount").textContent = "录制中…播完自动保存";

  // 播到头自动停
  const total = replay.duration * 1000;
  const wait = setInterval(() => {
    if (!recorder.active) { clearInterval(wait); return; }
    if (!replay.playing || replay.t >= total - 60) {
      clearInterval(wait);
      stopRecording();
    }
  }, 120);
}

function stopRecording() {
  if (recorder.media && recorder.media.state !== "inactive") recorder.media.stop();
}

/* ------------------------------------------------------------------ *
 * 【板块 16】看客时段热力
 *   作用：横轴视频进度、纵轴观看小时，一眼看出"哪一段、几点钟"最热闹。
 *   原理：后端给 (x桶, hour, n) 稀疏三元组，这里按最大计数算亮度铺 40×24 的格子。
 * ------------------------------------------------------------------ */

async function loadHeatmap() {
  const d = await api("/api/heatmap?buckets=40");
  drawHeatmap(d);
}

async function loadClusters() {
  const d = await api("/api/clusters?min_total=3");
  const box = $("clusters");
  box.textContent = "";
  const items = d.items || [];
  $("clusterCaption").textContent = items.length
    ? `${items.length} 簇同义刷屏 · 共 ${num(d.total)} 种说法`
    : "还没有明显的同义刷屏";
  items.slice(0, 8).forEach((c) => {
    const li = document.createElement("li");
    li.className = "cluster-row";

    const head = document.createElement("div");
    head.className = "cluster-head";
    const n = document.createElement("b");
    n.textContent = `×${c.total}`;
    const rep = document.createElement("span");
    rep.className = "cluster-rep";
    rep.textContent = c.rep.length > 24 ? `${c.rep.slice(0, 24)}…` : c.rep;
    head.append(n, rep);

    const vars = document.createElement("div");
    vars.className = "cluster-vars";
    (c.variants || []).forEach((v) => {
      const chip = document.createElement("i");
      chip.className = "chip";
      const text = v.content.length > 18 ? `${v.content.slice(0, 18)}…` : v.content;
      chip.textContent = `${text} ×${v.n}`;
      vars.append(chip);
    });

    li.append(head, vars);
    box.append(li);
  });
}

document.addEventListener("DOMContentLoaded", boot);
