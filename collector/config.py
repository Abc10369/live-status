"""配置：全部走环境变量，命令行参数可覆盖。"""
import os

# 直播间 web_rid（live.douyin.com/<web_rid> 里那串数字）
ROOM = os.getenv("ROOM", "615189692839")
ANCHOR_NAME = os.getenv("ANCHOR_NAME", "")

# 数据库（采集进程与 Web 进程共用同一个文件）
DB_PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "live.db"))

# 采样间隔（秒）
INTERVAL = float(os.getenv("INTERVAL", "5"))

# 在线人数走势最多保留多少点（同时限制下发给前端的体积）
MAX_SERIES = int(os.getenv("MAX_SERIES", "1500"))

# 浏览器 UA：必须伪装成桌面 Chrome，否则抖音不推 WebSocket 帧（实测 headless UA 拿不到任何消息）
USER_AGENT = os.getenv("USER_AGENT", (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
))

# 浏览器
HEADLESS = os.getenv("HEADLESS", "1") not in ("0", "false", "False")
USER_DATA_DIR = os.getenv("USER_DATA_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "chrome-profile"))

# 超过这么多秒没有新样本，判定采集已断
STALE_SEC = float(os.getenv("STALE_SEC", "90"))
# 采集进程重启时，距上一场结束不超过这么久，就当作同一场继续记（避免每次重启都切成新场次）
RESUME_SEC = 900
