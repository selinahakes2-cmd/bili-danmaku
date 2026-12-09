/* ======================================================================
 * core.js —— 常量、全局状态、取数封装、格式化
谁都要用，所以排在最前面加载。
 * 本文件由 tools/split_app_js.py 生成，手改请直接改源文件。
 * ====================================================================== */
/* ====================================================================
   B 站弹幕实时采集 —— 前端逻辑
   --------------------------------------------------------------------
   数据流：
     每 2 秒 → /api/status（轮询状态） + /api/stats（统计） + /api/danmaku（最新 60 条）
     每 10 秒 → /api/density（分布图）
   页面本身是静态骨架，所有数字都是这些接口喂进来的。
   ==================================================================== */

const POLL_MS = 2000;          // 列表/统计刷新间隔

const DENSITY_MS = 10000;      // 分布图刷新间隔（变化慢，不用太勤）

const state = {
  keyword: "",
  year: null,                  // 考古时间轴选中的时间段（null = 不过滤）
  bucket: "year",              // 时间轴粒度：year / month
  autoRefresh: true,
  bvid: null,                  // 当前页面在看哪个视频（多视频监控时切换）
  known: new Set(),            // 已经渲染过的弹幕 id，用来做"新增高亮"
  timer: null,
  timerDensity: null,
  densityTimer: null,
};

const $ = (id) => document.getElementById(id);

/* ------------------------------------------------------------------ *
 * 【板块 1】通用工具
 * ------------------------------------------------------------------ */

async function api(path, options) {
  // 多视频：所有 /api 请求自动带上当前 bvid，后端按它过滤
  let url = path;
  if (state.bvid) {
    const joiner = path.includes("?") ? "&" : "?";
    if (!path.includes("bvid=")) url = `${path}${joiner}bvid=${encodeURIComponent(state.bvid)}`;
  }
  const resp = await fetch(url, options);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const err = new Error(data.error || `请求失败 ${resp.status}`);
    err.status = resp.status;
    err.data = data;
    throw err;
  }
  return data;
}

/** 毫秒 → mm:ss */

function mmss(ms) {
  const total = Math.max(0, Math.floor(ms / 1000));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

/** 时间戳（秒）→ "3 分钟前" */

function ago(ts) {
  if (!ts) return "—";
  const diff = Math.floor(Date.now() / 1000) - ts;
  if (diff < 60) return `${Math.max(diff, 0)} 秒前`;
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  return `${Math.floor(diff / 86400)} 天前`;
}

function num(n) {
  return (n ?? 0).toLocaleString("en-US");
}

/* ------------------------------------------------------------------ *
 * 【板块 1b】交互反馈
 *   toast：所有"做了某事"的结果都从这里说，避免只改按钮文字 —— 视线不在
 *          那个按钮上的时候，改了就等于没说。
 *   setConn：取数失败不该只是把 badge 换个颜色，要给一条能点"重试"的横幅；
 *          为了不被一次网络抖动触发，连续失败两次才显示。
 * ------------------------------------------------------------------ */

function toast(message, kind = "ok", ms = 2600) {
  const box = $("toast");
  if (!box) return;
  const item = document.createElement("div");
  item.className = "toast-item " + kind;
  item.textContent = message;
  box.append(item);
  // 最多同时留 3 条，多了挤满屏幕反而看不清
  while (box.children.length > 3) box.firstElementChild.remove();
  setTimeout(() => {
    item.style.transition = "opacity .25s ease";
    item.style.opacity = "0";
    setTimeout(() => item.remove(), 260);
  }, ms);
}

const conn = { fails: 0, shown: false };

function setConn(ok, message) {
  const banner = $("connBanner");
  const text = $("connText");
  if (!banner) return;
  if (ok) {
    conn.fails = 0;
    if (conn.shown) {
      conn.shown = false;
      banner.hidden = true;
      toast("已恢复连接", "ok", 1600);
    }
    return;
  }
  conn.fails += 1;
  if (conn.fails < 2) return;         // 一次失败先放过，多半是抖动
  if (message && text) text.textContent = message;
  if (!conn.shown) {
    conn.shown = true;
    banner.hidden = false;
  }
}

/* ------------------------------------------------------------------ *
 * 【板块 2】视频信息
 *   只加载一次：封面、标题、UP、时长、B 站总弹幕数
 * ------------------------------------------------------------------ */
