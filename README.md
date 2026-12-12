# 直播间实时看板（骨架）

一个不用任何第三方数据服务、自己采集抖音直播间的实时看板：在线人数曲线、峰值、场观、点赞速率、涨粉、人均停留估算、消息吞吐，外加历史场次归档。

- 后端：Python 标准库（HTTP + SSE + SQLite），**不装框架就能跑**
- 采集：无头 Chromium 被动接收直播间 WebSocket 帧 + 页面文本采样
- 前端：一个 HTML + 一个 CSS + 一个 JS，曲线用 canvas 手绘

![预览](docs/preview.png)

## 1. 三分钟跑起来（假数据）

不接直播间也能先把整套链路跑通，看板立刻有数据：

```bash
# 终端 A：造 40 分钟历史 + 持续模拟
python3 collector/collector.py --mock --backfill 480 --interval 5 --frames

# 终端 B：起看板
python3 app/main.py --port 8787
```

打开 <http://127.0.0.1:8787>，应当看到曲线和 KPI。想看测试是否通过：

```bash
python3 -m unittest tests.test_proto -v
```

## 2. 接真实直播间

```bash
python3 -m pip install playwright
python3 -m playwright install chromium

# 第一次建议开界面：可能要在浏览器里过一次滑块验证
python3 collector/collector.py --room 615189692839 --headful

# 验证过了以后就可以无头常驻
python3 collector/collector.py --room 你的房间号
```

`--room` 是 `https://live.douyin.com/<这串数字>` 里的 web_rid。登录态和 Cookie 存在 `data/chrome-profile/`，下次启动直接复用，别删这个目录。

## 3. 目录结构

```
collector/
  collector.py     采集主循环：开浏览器、挂 WS 帧、定时采样、写库
  proto.py         手写 protobuf 解封装（PushFrame → Response → Message），零依赖
  messages.py      从业务消息里抽在线人数/场内人数/点赞（字段号实测，见第 9 节）
  page_scrape.py   从页面文本里抠在线人数/点赞/场观/标题
  aggregator.py    采样点聚合：峰值、分位、速率、场次统计
  field_probe.py   探测业务消息的字段号，用于扩展精确解析
  config.py / numbers.py
app/main.py        HTTP 服务：/api/snapshot、/api/stream(SSE)、/api/history、/healthz
web/               index.html + app.css + app.js
store.py           SQLite 建表与读写（采集端和 Web 端共用）
proto/douyin.proto 信封三层的 proto 定义，给需要 protoc 的场景参考
tests/             不依赖浏览器的单元测试（造帧 → 解码 → 聚合 → 正则抽取）
```

数据流：

```
Chromium(真实页面) ─ WebSocket帧 ─▶ proto.py 解出 method ─▶ 计数器
        └─ 页面文本 ─▶ page_scrape ─▶ 在线/点赞/场观 ─▶ aggregator ─▶ SQLite ─▶ HTTP/SSE ─▶ 浏览器
```

为什么不自己连 WS：签名参数（`signature`/`X-Bogus`）和心跳 ack 由页面 JS 负责，你只被动收帧，平台改签名算法时你不用跟着改。代价是必须常驻一个浏览器进程（约 400 MB 内存/房间）。

## 4. 指标口径（别当成官方数据）

| 指标 | 算法 |
|---|---|
| 实时在线 | 优先取 WebSocket 里的精确值；页面文案只有「10万+」这种封顶值，仅作兜底 |
| 峰值 / 均值 | 采样点最大 / 按时间加权的在线面积 ÷ 时长 |
| P50 / P90 | 采样点分位 |
| 点赞速率 | 相邻采样点差分折算每分钟 |
| 涨粉 | 场次起止粉丝数差 |
| 场内观众 | 消息里的实时场内人数，**不是累计场观** |
| 人均停留（估） | 在线面积 ÷ 场观；只有场观明显大于在线人数时才计算，否则显示「—」 |
| 互动消息 | 解出的 method 计数，只统计条数，不落原始内容 |

## 5. 想加更多指标

业务消息体默认只做 method 计数。要取礼物名、PK 比分这类字段，先现测字段号：

```bash
python3 collector/field_probe.py --room 615189692839 --method WebcastRoomUserSeqMessage --seconds 60
```

输出是 `field 2 varint 542859` 这样的字段表，把字段号写进自己的解析函数，在 `handle_frame` 里按 method 分发即可。**不要照抄网上的旧 proto**，字段号随客户端版本会变。

## 6. 部署

```bash
cp .env.example .env      # 改 ROOM
docker compose up -d --build
```

单机裸跑也行，两个 systemd 单元：

```ini
# /etc/systemd/system/live-collector.service
[Unit]
Description=live room collector
After=network-online.target

[Service]
WorkingDirectory=/opt/douyin-live-status
Environment=ROOM=615189692839
ExecStart=/usr/bin/python3 collector/collector.py
Restart=always
RestartSec=5
MemoryMax=1G

[Install]
WantedBy=multi-user.target
```

对外用 Caddy 反代（`Caddyfile.example`），SSE 那条必须 `flush_interval -1`，否则浏览器会一批一批地收到事件。上 CDN 时要给 `/api/stream` 设 `no-store`，别缓存流。

## 7. 已知限制

- **页面改版会打脸**：在线人数靠文本正则，改版就抓不到。看到「数据停滞」先打开 `--headful` 看页面长什么样，改 `page_scrape.py` 里的正则。
- **平台限流**：大场次平台本身会抽样下发，你的数字只能是实采下限。
- **验证/风控**：无头环境容易吃验证码，靠持久化 profile 减少触发；真被拦了只能人工过一次。
- **字段漂移**：`field_probe.py` 就是为这个准备的，解析失败率突增先怀疑版本变了。
- **单机单房间**：一个浏览器一个房间，多房间要拆多进程，共用一份 SQLite（WAL 支持一写多读）。
- **合规**：网页接口不在开放平台许可范围内，自己做看板自己看问题不大，做成对外产品有风险；对外展示必须隐去用户 ID、给昵称打码，不要公开主播收入类数据。要商业化就走抖音开放平台的直播数据/小玩法能力，拿主播授权。

## 8. 排错

| 现象 | 先看这里 |
|---|---|
| 页面 404 / 空白 | `data/api.log`，以及 `/healthz` 返回的 `state_age_sec` |
| 有页面但数字不动 | 采集进程是否在跑；`sqlite3 data/live.db 'select count(*) from samples'` |
| 在线一直是 0 | `page_scrape.py` 的正则没匹配上，`--headful` 打开看文本 |
| 启动就崩 | `python3 -m playwright install --with-deps chromium` 是否装全 |
| 内存涨 | `docker-compose.yml` 的 `shm_size` 调到 1gb；单房间超 1G 就该拆进程 |
## 9. 实测记录（2026-12-12，真实直播间）

这几条是踩过的坑，照抄网上的旧资料会卡很久：

1. **必须伪装桌面 UA**。Playwright 默认的 headless UA 能打开页面、能看到在线人数文案，但**一条 WebSocket 帧都收不到**。设置 `user_agent=...Chrome/124...` 之后帧立刻开始来。`collector/config.py` 里的 `USER_AGENT` 就是干这个的。
2. **payloadType 不是 `pb`**，线上实际是 `msg`。用它做过滤器会把所有消息丢掉。
3. **PushFrame.payload 是 gzip**，要先解压再解析 Response，否则会报 `unsupported wire type 7`。
4. **在线人数页面显示是封顶的**「10万+」，精确值只在 `WebcastRoomStatsMessage` 里：字段 5（等于字段 9），每秒推一次，实测 46～50 万区间正常波动。
5. **点赞取页面文本**更准（「5094.4万本场点赞」），`WebcastRoomUserSeqMessage` 字段 7 有时是旧值。
6. **`WebcastRoomUserSeqMessage` 字段 3 不是累计场观**，它和当前在线人数几乎相等，所以别拿它算人均停留，这就是上面「显示 —」的原因。

实测结果：单房间 110 秒采集到 3377 条消息、246 帧，在线 46.1 万，点赞 5094 万，均值 47.0 万 < 峰值 47.7 万，口径自洽。

## 10. 静态托管 + 本机推送（推荐组合）

> 实测结论：**GitHub Actions 的机器采集不了**。它是海外机房 IP，抖音不给它推 WebSocket 帧
> （45 秒 0 帧），所以 `status.yml` 已移除。正确做法：采集留在能访问抖音的机器上，
> 只把结果推给免费的 Pages。

```
python3 collector/collector.py --room <房间号> --chrome-path /usr/bin/chromium &
python3 app/main.py --port 8787 &
GH_TOKEN=<token> python3 tools/publish.py     # 建议每 5 分钟跑一次
```

`tools/publish.py` 读本机 `/api/snapshot`，写 `docs/data/latest.json`、`history.json`，
用 GitHub Contents API 提交，Pages 一分钟内自动重新发布；网址永久固定。

## 10b. 早先的 GitHub Actions 方案（已被上面的方案取代）

不用买服务器、不用开电脑，只要一个 GitHub 账号。原理是让 GitHub 的免费机器每 10 分钟替你跑一次采集，把结果提交成 JSON，页面是纯静态的，直接由 Pages 托管。

**代价**：不是秒级实时，而是每 10 分钟一个点（Actions 定时任务在高峰期还会延迟几分钟）。看趋势够用，追秒级波动不够。

### 手机上的操作

1. 手机浏览器打开 github.com → 右上角 + → New repository → 名字随便（如 `live-status`）→ **选 Public**（私有仓库的 Actions 分钟数会超额）→ Create。
2. 进仓库 → Add file → Upload files → 把本项目**解压后的所有文件和文件夹**传上去（`.github` 这个隐藏文件夹一定要带上，它是定时任务本体）→ Commit。
3. 仓库 Settings → Actions → General → 拉到最下面 Workflow permissions → 选 **Read and write permissions** → Save。
4. 仓库 Settings → Pages → Source 选 **Deploy from a branch** → Branch 选 `main`、目录选 **`/docs`** → Save。
5. 回到 Actions 标签 → 左侧 `live-status` → 右侧 **Run workflow** 手动跑一次（不用等 10 分钟）。
6. 一两分钟后访问 `https://你的用户名.github.io/live-status/`，手机上就能看。

换直播间：Settings → Secrets and variables → Actions → Variables → New variable，名字 `ROOM_ID`，值填房间号（就是 `live.douyin.com/` 后面那串数字）。

### 本地验证快照模式

```bash
python3 tools/snapshot.py --room 615189692839 --seconds 45 --chrome-path /usr/bin/chromium
cd docs && python3 -m http.server 8788
# 手机/浏览器打开 http://127.0.0.1:8788
```

`docs/data/latest.json` 是最近一次结果，`docs/data/history.json` 是趋势数组（默认保留 288 个点）。仓库里已经带了 3 个示例点，第一次跑完会被真实数据覆盖。

### 想要真正的秒级实时怎么办

必须有一台常开的机器跑 `app/main.py`（SSE 推送 + 每 5 秒采样）。免费的路子有 Oracle Cloud 永久免费额度（需要信用卡验证），或者就用手机 Termux —— 但 Termux 息屏就断，只能当玩具。
