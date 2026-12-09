# 参与开发

这个项目的边界很窄：**只抓公开的弹幕数据、只在本机跑、不碰用户维度信息**。
动手之前请先读 [`docs/合规说明.md`](docs/合规说明.md)，那里的四条分发约束是硬性的。

## 三分钟把开发环境跑起来

```powershell
# 1. 依赖（Windows 已自带 python 3.13 时可跳过创建虚拟环境的步骤）
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. 跑测试（纯离线，不需要数据库）
.venv\Scripts\python.exe -m unittest discover -s tests -v

# 3. 看界面（两种都行）
.venv\Scripts\python.exe app.py          # 真采集，需要 MySQL
双击 演示模式.cmd                          # 快照回放，什么都不用装
```

没有 MySQL 也能做 90% 的开发：`演示模式.cmd` 用 `demo/api/` 里的快照喂前端，
改 CSS / JS / canvas 都不会碰到数据库。

## 提交前请过一遍

```powershell
双击 预提交检查.cmd
```

它依次做三件事：`compileall`（语法）、70 个单元测试、`docker compose config`
（有 Docker 时才跑）。全绿再提交——CI 也是同样三条。

## 改前端

`static/js/` 是三个经典 `<script>`（不是 ES Module），按 `core → viz → app` 顺序加载：

| 文件 | 放什么 | 不要放什么 |
|---|---|---|
| `core.js` | 常量、全局 `state`、`api()`、格式化、`toast()` | DOM 绑定、画图 |
| `viz.js` | 所有 canvas 绘制（瀑布/复现器/3D/词云/情绪/热力） | 网络请求 |
| `app.js` | 各板块 loader、事件绑定、轮询 | 底层绘图细节 |

三者共享全局作用域，**重名会互相覆盖**。加函数后跑一次
`tools/check_js_split.py` 的思路做自检：`core` 里的名字不要和 `viz`/`app` 撞。

界面的两条不成文规则（都是踩过坑加上的）：

1. **不要整块重建 DOM**。弹幕流原来每 2 秒清空重建 60 条 `<li>`，用户往下翻时滚动会跳；
   现在先比顶部 `dmid`，没变就只更新标题。
2. **失败必须看得见**。静默失败是这项目最难查的 bug —— 用 `toast()` 或 `setConn(false, msg)`，
   让用户知道"数字停住了"而不是"页面坏了"。

## 加一个数据源（换平台）

`app.py` 只认 `sources.SOURCE`，不直接调 `bili.*`。接新平台只要实现四个方法：

```python
class MySource(VideoSource):
    name = "mysite"
    error = MyError

    def get_video_info(self, key=None): ...      # key → {bvid, cid, title, duration, total_danmaku}
    def segments_for(self, duration): ...        # 时长 → [分片索引]
    def sync_once(self, cid, duration=None, progress=None, history=None): ...  # → (rows, pages_ok, errors, history_ok)
    def advanced_payload(self, raw): ...         # 原始负载 → 高级弹幕字典 / None
```

然后在 `sources.get_source()` 里注册，用 `SOURCE=mysite` 启动。
路由、前端、数据库都不用动。`tests/test_sources.py` 里有逐参数委托的现成模板。

## 加一个接口

1. `app.py` 写路由 → 2. `tools/make_demo_snapshot.py` 的 `JSON_ENDPOINTS` 加一行 →
3. 重跑快照 → 4. `tests/test_api_contract.py` 会自动要求"每个无参 GET 都有快照"。

第 4 步是故意的：**新接口忘了做快照，测试立刻红**，而不是等前端某块静默不显示才发现。

## 不要做的事

- ❌ 提交 `.env`、`.sessdata.dpapi`、任何 cookie 值
- ❌ 把项目部署到公网（等于替别人提供抓取服务，风险性质会变）
- ❌ 加代理池、加高频重试、绕 `-412` 风控
- ❌ 抓 `uid` 或任何用户维度数据（`danmaku` 表故意没有 uid 列）
- ❌ 把 `dist-static/` 提交进主干（2.4 MB、可再生成，已加进 `.gitignore`）

## 提交信息怎么写

一句话说清"改了什么、为什么"。涉及性能就说数字，别写"优化了一下"：

```
轮询加自适应退避：空转时 5s→120s，实测 75 秒内请求从约 15 次降到 4 次
修 metrics 覆盖率口径：分子只算启用中视频，80.04% → 70.76%
前端弹幕流改增量渲染：顶部 dmid 没变就不重建 DOM
```
