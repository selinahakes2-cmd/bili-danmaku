# 弹幕采集与可视化（Flask + MySQL）

[![tests](https://github.com/selinahakes2-cmd/bili-danmaku/actions/workflows/tests.yml/badge.svg)](https://github.com/selinahakes2-cmd/bili-danmaku/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.13-blue.svg)](requirements.txt)
[![在线演示](https://img.shields.io/badge/demo-GitHub%20Pages-2ea44f)](https://selinahakes2-cmd.github.io/bili-danmaku/)

抓取 B 站某个视频的**实时弹幕**，增量存进 MySQL，并用网页实时展示九块可视化。

> **合规边界**：[`docs/合规说明.md`](docs/合规说明.md) —— 抓什么、不抓什么、怎么节流、分发时不能带什么
> **后续演进**：[`docs/项目化路线.md`](docs/项目化路线.md) —— P0 已完成 / P1 待做 / 不建议做的四件事
> **想改代码**：[`CONTRIBUTING.md`](CONTRIBUTING.md) —— 环境、三条界面规则、怎么加数据源/接口、提交前跑什么
> **改了什么**：[`CHANGELOG.md`](CHANGELOG.md) —— 按版本记的口径变更与修复

---

## 0. 三分钟上手

### A. 只想看效果（无需数据库、无需 cookie、不联网）

双击 **`演示模式.cmd`**，浏览器打开 <http://127.0.0.1:5099>

页面数据来自 `demo/api/` 里的冻结快照（17 个接口 + 一份 CSV/ASS 导出），
足够看清九块可视化长什么样。此时页面右上角会标 **「演示快照 / 不联网」**，
`/api/health` 返回 `database: "demo-snapshot"`——不是假装连上了数据库。

### B. 真正采集（需要 MySQL + 可选登录态）

```bat
:: 1) MySQL：WSL 里的 Ubuntu-22.04，一条命令起（首次装好后可跳过）
wsl -d Ubuntu-22.04 -u root service mysql start

:: 2) 登录态（可选，但覆盖率差 13 倍）：粘一次 SESSDATA，DPAPI 加密存在本机
保存登录态.cmd

:: 3) 起服务，浏览器打开 http://127.0.0.1:5000
重启服务.cmd
```

想要开机自启：`开机自启-安装.cmd`（往启动文件夹放一个 258 字节的 cmd，随时可卸载）。

### C. 一行命令都不用跑（纯静态站）

```bat
python tools\make_static_site.py         :: 生成 dist-static/
cd dist-static && python -m http.server 5100
```

`dist-static/` 里没有一行后端代码：页面、脚本、接口快照全在里面，
把整个目录丢到 GitHub Pages / Netlify / 对象存储就能访问，子路径部署也行。
浏览器里那些 `/api/xxx` 请求由 `assets/static-shim.js` 重写到同目录的快照文件，
所以 `static/app.js` 一行都没改。

> `dist-static/` 不进版本库（2.4 MB、随时可再生，已写进 `.gitignore`）。要发布就临时生成一次。

### D. 一条命令起整栈（Docker，不用装 MySQL 也不用 WSL）

```bat
docker compose up -d --build
:: 然后打开 http://127.0.0.1:5000
```

`docker-compose.yml` 起两个容器：`mysql:8.0`（首次启动自动执行 `schema.sql` 建库建表）
和本项目的 app。应用容器 `depends_on: service_healthy`，等 MySQL 真的能连上才启动，
避免 `bootstrap()` 抢跑崩掉。

- 想带登录态：`set BILI_SESSDATA=...` 再 `up`（覆盖率约 1.5% → 约 90%）
- 想换视频：`set BILI_BVID=BVxxxx` 再 `up`
- 想用 DBeaver 连库：宿主机 `3307` 映射到容器 `3306`（避开本机 WSL 的 3306）
- 停止：`docker compose down`（数据在具名卷 `mysql-data` 里，`down` 不会删；
  真要清空用 `down -v`）

> 为什么容器里用 `python app.py` 而不是 gunicorn：`app.py` 自带后台轮询线程，
> 多 worker 会让每支视频被重复抓一遍。要横向扩容得先把轮询拆成独立进程。

---

## 1. 它到底在做什么

```
B 站接口                      本程序                        你的浏览器
────────────────────────────────────────────────────────────────────────
x/web-interface/view   ──►  bili.get_video_info()  ──►  bvid → cid、标题、封面
x/v2/dm/web/seg.so     ──►  bili.fetch_segment()   ──►  protobuf → 弹幕字典
                                  │
                                  ▼
                          db.insert_danmaku()      ──►  MySQL（INSERT IGNORE 去重）
                                  │
                                  ▼
                          Flask /api/danmaku       ──►  网页每 2 秒拉一次
```

三条设计决定：

1. **后台线程轮询，不在请求里抓** —— 请求里抓会让页面卡住，线程持续跑则页面永远只是读库。
2. **主键就是弹幕 id** —— `INSERT IGNORE` 天然去重，重复轮询、并发轮询都不会产生脏数据。
3. **只追新，不覆盖** —— 豆瓣那版是 `DELETE + INSERT`（每次全量覆盖），弹幕是持续增长的流，必须增量。

---

## 2. 目录结构

| 文件 | 作用 |
|---|---|
| `config.py` | 配置：数据库、目标视频、轮询间隔（都可用环境变量覆盖） |
| `bili.py` | 采集层：视频信息 + protobuf 弹幕解析（自己写的 40 行解码器） |
| `db.py` | 存储层：建表、增量插入、统计、分布、日志 |
| `app.py` | 服务层：后台轮询线程 + Flask 路由 |
| `sources.py` | 数据源抽象：`VideoSource` 四个方法，`BiliSource` 委托给 `bili.py`，换平台只用改这里 |
| `templates/index.html` | 页面骨架 |
| `static/style.css` | 深色主题样式（B 站粉 `#fb7299`） |
| `static/js/core.js` | 前端基础：常量、全局 `state`、`api()` 取数封装、时间/数字格式化 |
| `static/js/viz.js` | 所有 canvas 绘制：弹幕瀑布、复现器、3D 星河、词云、情绪曲线、时段热力 |
| `static/js/app.js` | 页面逻辑：各板块 loader、事件绑定、轮询与启动 |
| `schema.sql` | 建表脚本（给 DBeaver 手动执行用，与应用内 DDL 等价） |
| `start.bat` | 双击启动 |
| `tools/` | 开发脚本：抓演示快照、生成静态站、拆分前端 JS（都附带说明） |
| `boot/` | 开机自启 + WSL/MySQL 保活 |
| `tests/` | 56 个单元测试（protobuf 解码、解析、数据源抽象、接口契约） |

> 前端为什么切成三个文件：单个 `app.js` 曾经长到 1676 行，改一处可视化要在一坨里找。
> 三个文件都是经典 `<script>`（不是 ES Module），共享全局作用域、按 core → viz → app 顺序加载，
> `tools/split_app_js.py` 负责拆分、`tools/check_js_split.py` 校验没丢函数也没重复定义。

---

## 3. 启动

```bat
cd /d <项目目录>
start.bat
```

然后浏览器打开 <http://127.0.0.1:5000>。

命令行方式：

```powershell
.\.venv\Scripts\python.exe app.py
```

首次启动会做三件事：建表 → 拉视频信息拿 `cid` → 起轮询线程（每 5 秒一次）。

### 3.1 访问口令（可选，默认关闭）

只有把服务给别人看的时候才需要。设了环境变量就自动启用 HTTP Basic 认证，
没设 = 不启用，本机使用完全不受影响：

```powershell
$env:DOUBAN_USER = "guest"          # 用户名，可省，默认 guest
$env:DOUBAN_PASS = "自己定一个密码"   # 只要非空就启用
.\.venv\Scripts\python.exe app.py
```

浏览器第一次访问会弹原生登录框（用户名填 `guest`，密码填上面那个）。
**所有路径都受保护**，包括 `/static/*` 和所有 `/api/*`。

两条注意：

1. **改环境变量后必须重启**（配置在启动时读一次）。
2. Basic 认证的密码只是 base64，**明文传输**。真要对公网开放，必须套 HTTPS
   （cloudflared 的隧道域名、nginx + 证书都会自动给你 HTTPS），否则等于没加锁。

### 3.2 全量模式（可选，需要你自己的登录态）

不配也能用，只是只能拿到匿名池里那几百条。想让"考古 / 词云 / 情绪"这些统计真正有意义，
就要拿这条视频的**全部历史弹幕**，而那个接口需要登录态：

```powershell
$env:BILI_SESSDATA = "从浏览器 Cookie 里复制的 SESSDATA 值"   # 只在本窗口生效
.\.venv\Scripts\python.exe app.py
```

怎么拿到这个值：浏览器登录 B 站 → F12 → Application/存储 → Cookies → `bilibili.com` → 找 `SESSDATA` → 复制 Value。

四条提醒：

1. **这是你的账号凭据**，等于把登录态借给程序用。只在本机跑，别提交进 git、别贴进聊天/截图。
2. 程序只把它拼成请求头，**不写日志、不进数据库、不回显到页面**（页面上只会显示"全量模式"这个状态）。
3. 值不对/过期不会崩：历史接口返回错误 → 记进 `sync_log.message` → 自动退回池子模式继续追新。
4. 退出登录或在别处改密码会导致它失效，重新取一次即可。

---

## 4. 接口清单

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 页面 |
| GET | `/api/health` | 数据库连通性 + cid |
| GET | `/api/video` | 视频元信息 |
| GET | `/api/danmaku?limit=60&offset=0&keyword=&year=` | 弹幕列表（按发送时间倒序，`year` 可按年份过滤） |
| GET | `/api/stats` | 总数、今日新增、最近 1 分钟、最近一次同步 |
| GET | `/api/density?buckets=60` | 按视频时间轴分桶的条数 |
| GET | `/api/timeline?bucket=year\|month` | 弹幕"考古"时间轴：每个时间段的条数、占比、高级弹幕数、最热一条 |
| GET | `/api/advanced?limit=400` | 高级弹幕的**可绘制参数**（坐标/时长/延迟/透明度/字号，已归一化） |
| GET | `/api/points?limit=2000` | 3D 星河用的轻量点集（只取必要字段） |
| GET | `/api/status` | 轮询线程状态（运行中/同步中/错误） |
| GET | `/api/metrics?hours=24` | 过程指标：近 N 小时的轮次、拉到/新增条数、失败轮次、新增占比、覆盖率；`process` 段是进程内的（重启归零），`window` 段来自 `sync_log`（重启不丢） |
| GET | `/api/syncs` | 最近 10 次同步日志 |
| POST | `/api/sync` | 立即同步一次 |
| GET | `/api/cover?url=` | 封面代理（B 站图床校验 Referer） |
| GET/POST | `/api/watch` | 监控列表 / 添加一个视频（POST `{"bvid":"BV..."}`，会立刻首次同步，返回 201） |
| DELETE | `/api/watch/<bvid>` | 移除监控（只摘掉监控，已入库的弹幕保留） |
| GET | `/api/words?top=60` | 词云：分词后的高频词（已排除刷屏、停用词） |
| GET | `/api/emotion?buckets=40` | 情绪曲线：每桶条数 + 情感均分（−1~+1） |
| GET | `/api/spam?min=5` | 刷屏榜：重复次数最多的内容 Top10 |
| GET | `/api/export.csv` | 导出 CSV（带 BOM，Excel 直接开；时间列 `mm:ss.mmm`） |
| GET | `/api/export.ass` | 导出 ASS 字幕（1920×1080，可直接给播放器/剪辑软件当弹幕轨） |
| GET | `/api/highlights?window=3&top=8` | 名场面定位：滑窗找"弹幕最密 + 说法最杂"的时段，返回分数与代表作 |
| GET | `/api/heatmap?buckets=40` | 看客时段热力：`progress × 小时` 的稀疏网格 |
| GET | `/api/clusters?min_total=3` | 同义刷屏聚类：每簇的代表说法、变体与次数 |

> 从 v2 起，**所有 `/api/*` 都接受 `?bvid=`**：前端切换监控视频时自动带上，不传就是主视频。
> 导出链接同样带 `bvid`，切换视频后会自动跟着变。

---

## 5. 数据库

库沿用 `douban_top100`，四张表：

- `bili_video` —— 一个 BV 号一行（cid、标题、UP、时长、总弹幕数、封面）
- `danmaku` —— 一条弹幕一行，`dmid` 是主键（B 站的弹幕 id）
  - `progress` = 出现在视频第几毫秒
  - `ctime` = 发送时间戳（秒）
  - `color` = 弹幕颜色（RGB 整数）
  - `content` = 给人看的正文（高级弹幕是解析出来的文字）
  - `raw` = 原始内容（高级弹幕的完整 JSON，普通弹幕为 `NULL`）
  - `kind` = `text` / `advanced` / `advanced_path` / `advanced_broken`
  - `spam` = 1 表示被判为刷屏（同一条内容在同一视频里重复 ≥ 8 次）
- `sync_log` —— 每次轮询一行（拉到几条、新增几条、有没有报错）
- `watch_video` —— 监控列表（`bvid` 主键、`cid`、`title`、`enabled`、`added_at`）

> 表结构会在启动时自动补齐：`init_db()` 查 `information_schema`，缺列就 `ALTER TABLE`、缺索引就补索引，老库不用手动迁移。

常用查询：

```sql
SELECT COUNT(*) FROM danmaku;                                  -- 一共收录多少
SELECT * FROM danmaku ORDER BY ctime DESC LIMIT 20;            -- 最新的 20 条
SELECT FLOOR(progress/1000) AS sec, COUNT(*) n
FROM danmaku GROUP BY sec ORDER BY n DESC LIMIT 10;            -- 哪一秒弹幕最密
SELECT * FROM sync_log ORDER BY id DESC LIMIT 20;              -- 轮询记录
```

### DBeaver 连接（两个坑）

1. 主机写 **`127.0.0.1`**，不要写 `localhost` —— 本机 `localhost` 先解析到 IPv6 `::1`，而 MySQL 只监听 IPv4，会连不上。
2. 驱动属性里加 **`allowPublicKeyRetrieval=true`** —— 账号用的是 `caching_sha2_password`，不加这个会报公钥错误。
3. 执行多行 SQL 时：`Ctrl+Enter` 只发光标所在那一条，`Alt+X` 才按分号拆开执行整个脚本。把两条语句一起选中再按 `Ctrl+Enter` 会报 `1064 syntax error`。

---

## 6. 抓取原理（为什么用这个接口）

| 接口 | 结果 |
|---|---|
| `comment.bilibili.com/{cid}.xml` | 只返回 **120 条**（老接口，已截断） |
| `x/v1/dm/list.so?oid={cid}` | 同样只给 **120 条** |
| `x/v2/dm/web/history/seg.so` | 需要登录（`-101 账号未登录`） |
| **`x/v2/dm/web/seg.so`** ✅ | protobuf，实测一次 **326 条**，仍在持续更新 |

`seg.so` 返回的是 `DmSegMobileReply`（protobuf），结构：

```
DmSegMobileReply { repeated DanmakuElem elems = 1 }
DanmakuElem {
  1: id        2: progress(ms)   3: mode      4: fontsize
  5: color     6: mid_hash       7: content   8: ctime(秒)
}
```

`bili.py` 里没有装 protobuf 编译器，而是直接解 wire format：每个字段 = `key + 值`，
`key = (字段号 << 3) | 类型`（0=varint，2=长度前缀），varint 是「每字节 7 位 + 1 位续位」。

---

## 7. 数据清洗（高级弹幕与脏数据）

B 站的弹幕不都是「一句话」，`mode=7` 的高级弹幕正文其实是一段 JSON：

```
14 项：[fromX, fromY, "1-1", alpha, "文字", 0, 0, toX, toY, durMs, delay, 1, 字体, 字号]
15 项：尾部再多一段 "M585,212L585,212" 的 SVG 路径（轨迹弹幕）
```

所以入库前做三件事（都在 `bili.py` 的【板块 4】里）：

1. **内容清洗**：去控制字符、把连续空白压成一个空格、正文截到 200 字
   （`content` 列是 `VARCHAR(200)`，源头不截，MySQL 会直接报错）
2. **高级弹幕解析**：`json.loads` 取第 5 项当正文，原始 JSON 整条存进 `raw`
3. **解析失败的标记**：标 `kind='advanced_broken'`，正文显示「（轨迹弹幕·原始数据不完整）」

`kind` 的四个取值：

| kind | 含义 | 页面上 |
|---|---|---|
| `text` | 普通弹幕 | 正常显示 |
| `advanced` | 高级弹幕（定位/移动） | 前面挂一个 `[高级]` 标签，鼠标悬停看原文 |
| `advanced_path` | 轨迹弹幕（带 SVG 路径） | 标签显示 `[轨迹]` |
| `advanced_broken` | JSON 解析失败（历史数据被截断） | 灰色等宽字体占位 |

> 顺序很重要：**先解析、再截断**。反过来（先 `[:200]` 再 `json.loads`）会把 JSON 腰斩，
> 这批数据就永远解不出来了 —— 本项目早期就是这么坏的 3 条。

**能不能复现高级弹幕？** 能，本项目已经做了（见第 8 节「三个可视化板块」）。
原料就是 `raw` 列里的完整 JSON：坐标归一化（实测坐标系混用 `0.785` 小数和 `0–1000` 千分比）
后按 `dur` / `delay` 做线性补间，canvas 逐帧画出来即可。

---

## 8. 可视化板块

这一版在原「实时弹幕流」之外加了七块，都不是截图或静态图，全是拿库里的数据现算出来的。

### 8.1 弹幕考古 · 这条视频活了多少年

按 `ctime` 分组成「年」或「月」，每段画一条带比例的长度条，右边跟一句该段**最热弹幕**。

- 数据：`GET /api/timeline?bucket=year`，聚合 `n / advanced / avg_len / first_ctime / last_ctime`，
  再用 `ROW_NUMBER() OVER (PARTITION BY 时间段 ORDER BY COUNT(*) DESC, content)` 取每段最热一条。
- 用法：点任意一行 → 下方弹幕流只显示那一段（`/api/danmaku?year=2020`），再点一次取消。
- 本视频实测：2020 年 244 条（占 74.9%，高级 145 条）、2021 年 47、2022 年 15、2023 年 4、2024 年 14、2026 年 2。

### 8.2 高级弹幕复现器

把 `mode=7` 的高级弹幕按它自己的坐标和时间真正画在 canvas 上。

- 数据：`GET /api/advanced` → `bili.advanced_payload()` 把 JSON 拆成
  `text / x0 / y0 / x1 / y1 / dur / delay / alpha / font / size / path`。
- 坐标归一化：`|值| <= 1` 当作已经归一化直接用，否则 `/1000`（B 站两套写法混着来）。
- 播放：`t0 = progress + delay`，`u = (t - t0) / max(dur, 1200)`，位置在 `(x0,y0) → (x1,y1)` 之间插值。
- 三个细节：①打开就停在"最热闹的一秒"（密度最高的那一秒），否则第一眼是空画面；
  ②沿运动方向补两帧残影，字符动画才连贯；③底部一条**密度条**，整段视频哪几秒有戏一目了然。

### 8.3 弹幕星河 · 3D 粒子墙

326 条弹幕排成一条**螺旋塔**：高度 = 在视频里的时间（塔底 00:00、塔顶结束），绕 Y 轴螺旋上升，
颜色 = 弹幕原本的颜色，高级弹幕偏蓝。手写透视投影（绕 Y 再绕 X），画家算法按深度排序。

- 交互：拖拽旋转、滚轮缩放、双击暂停/恢复自转。
- 贴上文字标签时会过滤掉埃及象形字这类"豆腐块"字符，并做重叠检测，避免满屏糊。

### 8.4 名场面定位（v3）

用 3 秒滑窗扫一遍，`score = 条数 × (0.55 + 0.45 × 说法多样性)` —— 同一句话刷满的窗口分数低，
"一堆不同的人在吐槽"的窗口分数高。按分数排序后还会做重叠去重（中心距离 < 窗口 0.9 倍的丢弃）。

- 数据：`GET /api/highlights?window=3&top=8`
- 交互：点一张卡片，下面的复现器直接跳到那一秒开始播。

### 8.5 一键分享卡（v3）

纯前端 canvas 合成 1200×630 的图（不经过后端、不上传任何东西）：标题 + UP + 四个数字 +
左侧贴当前词云 + 右侧名场面前三 + 底部时间戳，`toBlob` 直接下载 `弹幕快照-<bvid>.png`。

### 8.6 看客时段热力（v4）

横轴是视频进度（40 桶）、纵轴是观看时刻 0–23 点，格子越亮 = 那个时段同时刷的人越多。

- 数据：`GET /api/heatmap?buckets=40`，后端 `HOUR(FROM_UNIXTIME(ctime))` 分组，只回稀疏三元组。
- 亮度用 `(n/max)**0.65` 压了一下长尾，否则一个 9 条的格子会把其余全吃掉。

### 8.7 同义刷屏 · 梗聚类（v4）

加空格、换标点、少一个字，本质上还是同一个梗 —— 这一块把它们归堆。

- 做法：`textmine.normalize()` 去掉空格标点并转小写 → `difflib.SequenceMatcher` 算相似度 →
  ≥ 0.72 归为一簇，簇内合计 ≥ 4 条就整簇标 `spam=1`，同时从词云/情绪里剔除。
- 数据：`GET /api/clusters?min_total=3`，每簇给代表说法 + 各种变体及次数。
- 实例（本视频真实结果）：`×6 300`（`300×4 / +300×2`）、`×5 合成玉*50`、
  `×4 Damedame`（`Damadane×2 / 海猫：da me da ne×2`）—— 纯字符串匹配抓不到最后这一组。

### 8.8 动态词云 + 点选过滤（v4）

词云不再是画完就死的静态图：布局只算一次（阿基米德螺旋 + 矩形碰撞检测），之后每帧只改
透明度与缩放，焦点沿时间轴循环移动，复现器在播时词云跟着走。

- 点任意一个词 → 弹幕流立刻只显示含这个词的（清空搜索框恢复）。

### 8.9 复现器录成视频（v4）

`canvas.captureStream(30)` 把复现器画面变成一路视频流，`MediaRecorder` 收流录成视频，
播完自动下载 `弹幕动画-<bvid>.mp4`（浏览器不支持 mp4 时退回 `.webm`，实测 29 秒 ≈ 1.4 MB）。

- 点一次开始，录制中按钮变红脉冲；再点一次提前停止。
- **为什么优先 mp4**：Windows 默认没有 webm 处理器，双击打不开（本机 `assoc .webm` 为空）。
  `pickMime()` 会按 `mp4(avc1) → mp4 → webm(vp9/vp8)` 的顺序挑第一个能用的容器。
- Safari 不支持 `MediaRecorder`，按钮会直接提示不支持。

---

## 9. 已知限制（重要）

1. **未登录只能拿到一个"池子"**：`seg.so` 对匿名请求返回约 300–350 条，而不是全部 21,677 条。
   程序的行为是**只追新**（新弹幕进入这个池子就会被抓走），不做全量历史。
   **想突破这个上限**：设置环境变量 `BILI_SESSDATA`（见 3.2），程序会自动改调 `history/seg.so` 拿全量；
   页面上徽章会从「池子模式」变成「全量模式」。没配或配错也不影响运行 —— 会自动退回池子模式，只把错误记进 `sync_log`。
2. **分片会自适应**（v2）：`segments_for(duration)` 按 6 分钟一片算出要拉几片，最多 12 片
   （`BILI_MAX_SEGMENTS` 可调）。29 秒的视频只拉 1 片、3 分 33 秒的也只要 1 片，
   更长的（比如 1 小时播客）会自动拉到 10 片；某一片失败不会拖垮整轮，只记进 `sync_log.message`。
3. **轮询间隔 5 秒**（`BILI_POLL` 可调）。调太小会被风控返回空包，程序会把错误写进 `sync_log.message`。
4. **复现器只画"有坐标的高级弹幕"**：326 条里只有 172 条是 `mode=7`，且按秒分布很不均匀
   （`[1,8,6,6,10,6,2,8,8,10,18,8,2,4,16,9,6,7,22,9,1,0,1,3,0,9,19,5,1,0]`），
   所以某些秒画面上几乎没东西 —— 那是数据本身稀疏，不是渲染丢帧。
5. 仅供学习研究，不要高频抓取。
6. **刷屏判定是启发式的**：同一条内容在同一视频里重复 ≥ 8 次就算刷屏（阈值写死在 `mark_spam`，可用 `min_count` 改）。
   好处是零依赖、判得快；坏处是"哈哈哈哈哈"这种正常玩梗也会被标 —— 所以被标的弹幕只是**变淡 + 加个标签**，不会删。
7. **覆盖率会标在卡片上（v5）**：`/api/stats` 返回 `coverage = 库内条数 / B 站总数 × 100%`，
   页面第一张卡的副标题会显示「条 · 占 B 站 1.5%」。不标出来很容易把 326 条当成"抓全了"。
8. **静默失效会被抓出来（v5）**：连续 3 轮"一条都没拉到、接口也没报错"时，
   `/api/health` 的 `stale` 变 true，页面状态徽章变红显示「连续 N 轮没数据 · 检查风控/接口」。
   这种情况通常是接口改版或被动风控 —— 不看日志根本发现不了。
9. **日志会自动瘦身（v5）**：`sync_log` 只在"有新弹幕"或"带备注（人工/历史/失败）"时才写，
   每小时还会 `prune_sync_log(days=7)` 删掉 7 天前的记录（之前每 5 秒一条，22 小时就攒了 1,650 行）。

---

## 9.5 v2/v3 新增的玩法

1. **多视频监控** —— 底部「监控列表」里粘贴任意 BV 号回车，程序会取 cid、立刻拉一次，然后加入轮询。
   点某一行就切到那个视频：标题、封面、统计、词云、情绪、考古、星河、导出链接全部跟着换。
2. **词云 + 情绪曲线** —— `textmine.py` 自己写的：jieba 分词 + 停用词 + 词长过滤得到词频；
   情感用"情感词表 + 否定词翻转"（`不好` 判负、`不差` 判正），每到一条新弹幕就把分数除以 `sqrt(命中数)` 归一化。
   「重新计算」按钮会重跑刷屏判定并刷新两块图。
3. **刷屏榜** —— 右侧列出重复次数最多的 Top10，每行显示 `×N` 和原文。
4. **导出** —— `CSV` 给 Excel / pandas，`ASS` 直接丢进播放器或剪辑软件当弹幕轨（`PlayResX 1920`、颜色按 B 站原色转 BGR）。
5. **名场面定位（v3）** —— 自动挑出"哪几秒最值得看"。滑一个 3 秒窗口，统计窗口内条数和"不同说法数"，
   `score = 条数 × (0.55 + 0.45 × 多样性)`：一百人刷同一句是刷屏，三十人说三十句才是真讨论。
   挑完再做一次去重叠，避免 Top8 全挤在同一个高潮点；点卡片会把复现器跳到那一秒。
6. **分享卡（v3）** —— 页面右上「生成分享卡」，纯 canvas 合成 1200×630 的图（标题 + 四个数字 + 词云 + 名场面前三），
   直接下载 PNG，能发群里。不经过后端、不传服务器。
7. **全量模式（v3）** —— 配 `BILI_SESSDATA` 后徽章变「全量模式」，`history/seg.so` 与池子接口一起拉，
   老弹幕一次补齐；没配就是「池子模式」。
8. **录视频（v4）** —— 复现器右上「录视频」，用 `captureStream` + `MediaRecorder` 录成 mp4/webm 下载。
9. **看客时段热力（v4）** —— 横轴视频进度、纵轴观看时刻（0–23 点），一格越亮说明"那个点、那个时段"同时刷的人越多。
10. **同义刷屏 · 梗聚类（v4）** —— 用 `difflib` 把写法不同但意思一样的句子归成一簇
    （`300` / `+300`、`Damedame` / `海猫：da me da ne`），簇内合计 ≥ 4 条就标刷屏。

---

## 10. 测试

纯离线、不联网、不连库，1 秒内跑完（当前 **70 个用例**）：

| 文件 | 用例 | 管什么 |
|---|---|---|
| `test_bili.py` | 6 | protobuf 解码与字段映射 |
| `test_core.py` | 23 | protobuf 解析、分片计算、文本挖掘 |
| `test_sources.py` | 13 | 数据源抽象层：注册表 + 四方法逐参数委托 |
| `test_api_contract.py` | 14 | 接口契约：每个 `/api/*` 都有快照、都返回 200、关键字段名不变 |
| `test_backoff.py` | 14 | 轮询退避与缓存：档位单调/封顶、抖动确定性与边界、`manual` 忽略退避、封面缓存 FIFO |

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

每次 push 和 PR 都会自动跑（`.github/workflows/tests.yml`）：`compileall` 先抓语法错，
再跑全套用例；另有 `docker compose config --quiet` 校验编排文件。本地没有 Docker 也能跑测试。

提交前想先自查：双击 `预提交检查.cmd`（同样的三步，缺 Docker 时第 3 步自动跳过）。

`test_core.py` 覆盖三类最容易悄悄坏掉的东西：

1. **protobuf 解析**（`bili._parse_rows`）—— 测试里手搓 varint/tag 造一段假的 `seg.so` 响应，
   字段号错一位、正文被当成空串、高级弹幕原文被截断，都会立刻报错。
2. **分片计算**（`bili.segments_for`）—— 29 秒必须只请求 1 次；时长异常时不能把分片数算成天文数字。
3. **文本挖掘**（`textmine`）—— 聚类阈值、否定词翻转（`不差` 判正、`不好` 判负）、情绪分桶单位（秒 vs 毫秒）。

`test_api_contract.py` 是后来补的，起因很实在：前端有 18 处依赖 `/api/*`，
但接口改个字段名、少个 key，页面只是某一块静默不显示，测试全绿——这种坏你最晚才发现。
现在它做三件事：路由表里每个无参 GET 必须有演示快照（新增接口忘了做快照立刻红）、
每个接口真的能返回 200 + 合法 JSON、`stats`/`danmaku`/`density`/`highlights`/`status`/`metrics`
的关键字段名被锁住。写的时候它一次抓出 4 个真的问题（`/api/health` 的演示标记没生效、
`stats` 不含 `last_minute`、名场面用的是 `start_ms` 而不是 `progress`、`DELETE /api/watch/<bvid>` 不校验 BV 号）。

> PowerShell 里 `unittest` 把结果写 stderr，终端有时会显示成红色/exit 1，实际 `python` 的退出码是 0（`OK` 就是全过）。

---

## 11. FAQ

**Q：页面数字不动？**
A：看右上角徽章。`运行中（每 5s）` = 线程活着；`错误：…` = 被限流或网络问题，看 `/api/syncs` 里的 message。

**Q：为什么「已收录 326」而「B 站显示总数 21,677」？**
A：见「已知限制 1」——匿名接口只给一个池子。

**Q：换视频怎么改？**
A：两种方式，效果不同：
① 底部「监控列表」粘贴 BV 号回车 —— 新旧视频并存，可以来回切（推荐）；
② `config.py` 改 `BILI_BVID`（或环境变量 `BILI_BVID=BVxxxx`）—— 只影响"主视频"。
弹幕按 `bvid` 分开存，不会串。

**Q：词云里怎么还有英文单词？**
A：jieba 对 `Never`、`gonna` 这类会原样切出来，只要长度 ≥ 2 且不在停用词表里就会进词云。不想要就在 `textmine.STOPWORDS` 里加。

**Q：导出 ASS 播放是乱码/没颜色？**
A：ASS 用 UTF-8 with BOM 输出，多数播放器没问题；个别老播放器要手动选 UTF-8。颜色按 B 站原色 → `{\c&HBBGGRR&}`。

**Q：数据库在哪？**
A：MySQL 8.0.46 跑在 WSL，Windows 侧 3306 由 wslrelay 转发；库 `douban_top100`，账号 `douban`。

---

## 12. 性能与体验优化（2026-12-09）
这一轮不是加功能，是把「跑起来能看」修成「跑得省、出错看得见」。数字都来自本机实测。

### 12.1 轮询从"每 5 秒打满"改成自适应退避

原来 `_poll_loop()` 每 5 秒就对**每一支**监控视频的**每一个分片**各发一次请求：
3 支视频 ≈ 每秒 2 个外部请求、24 小时不停，而新增占比只有 `0.0011`。

现在每支视频各有自己的节奏（`app.py`）：

```python
BACKOFF_STEPS = (5, 15, 45, 120)          # 连续空转就往后撤
backoff_delay(streak, base, steps)        # 纯函数：取 max(base, steps[min(streak, len-1)])
jitter_factor(bvid, spread=0.15)          # crc32(bvid) → 0.85~1.15，确定性错峰、可复现
```

- 抓到新弹幕 → `zero_streak` 归零、立刻回到 5 秒；
- 连续空转 → 5 → 15 → 45 → 120 秒封顶；
- 手动「立即同步一次」传 `manual=True`，**不看退避**，点一下就是真抓。
- 实测：重启后 75 秒内 `polls` 只涨到 4（原先是约 15 次），`/api/status.backoff` 能看到每支视频的 `zero_streak` 与 `next_in`。

### 12.2 覆盖率口径修正

`db.metrics()` 原来分子是**全库**弹幕数、分母只算**启用中**视频 → 已禁用视频的存量被算进分子，
coverage 虚高到 `80.04%`。现在分子加 `bvid IN (SELECT bvid FROM watch_video WHERE enabled = 1)`，
另给一个 `danmaku_all` 表示全库。实测 `danmaku_total 18,780 / danmaku_all 21,310 / coverage 70.76%`。

### 12.3 年份过滤从全表扫改成走索引

`DATE_FORMAT(FROM_UNIXTIME(ctime),'%Y') = %s` 在列上套了函数，`idx_dm_bvid_ctime` 直接用不上。
改成东八区半开区间（`db._year_span()`）：`ctime >= 2025-12-31T16:00Z AND ctime < 2026-12-31T16:00Z`。

`EXPLAIN` 由全表扫变成 `range | key: idx_dm_bvid_ctime | rows: 9111 | Backward index scan | Using index`。

### 12.4 其余四项小修

| 位置 | 问题 | 改法 |
|---|---|---|
| `sync_log` | 只有主键索引，`metrics`/`recent_syncs` 的窗口查询全表扫 | 加 `idx_synclog_bvid_id (bvid, id)`、`idx_synclog_started (started_at)`，`schema.sql` 与现库同步 |
| `_cover_cache` | 超过 200 条 `clear()` 全清，下一批请求全打回上游 | 改 FIFO（`_cover_cache_put` 逐出最老一条） |
| `/api/points` | 超过 2000 条被静默截断，前端不知道 | 多返回 `total` 与 `sampled`，前端可提示"已降采样" |
| `/api/health` | 只有 OK/失败，排查时得翻进程启动时间 | 加 `uptime_seconds`、`polls`、`generated_at` |

### 12.5 前端三件事：别再整页重建、别再静默失败

1. **弹幕流增量渲染**：原来每 2 秒清空重建 60 条 `<li>`——往下翻时滚动会跳，没新数据也白干。
   现在先比顶部 `dmid`：没变就只更新 caption 直接 return；变了则 `prepend` 新条目、裁到 60 条。
   实测 7 秒内 `feed.firstElementChild` 引用完全不变。
2. **出错要看得见**：新增 `toast()`（底部浮层，最多 3 条）与 `#connBanner`（连续失败 2 次才出现，
   带「重试」按钮）；同步完成会报「拉到 N 条，新增 M 条」，移除监控前 `confirm` 提示"已抓到的弹幕会保留"。
3. **看不见就不轮询**：`tick()` 与 `startTimers()` 都判 `document.hidden`，切到别的标签页时停表，
   `visibilitychange` 回来立刻补一次。

窄屏也顺手改了：1100px 两列、700px 仍是两列但压扁卡片、520px 才单列（原先 700px 就单列，
四张卡一屏拉不完）。676px 窄屏截图见 `docs/ui-narrow.png`，桌面版见 `docs/split-js.png`。
