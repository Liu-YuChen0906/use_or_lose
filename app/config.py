"""所有可调参数集中在这里。产品节奏 = 配置，不写死在代码里。"""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent

# —— 产品节奏 ——
# 收藏多久后"到期"，被拎出来追问（默认 7 天）
EXPIRE_SECONDS = int(os.getenv("EXPIRE_SECONDS", 7 * 24 * 3600))
# 被追问后，多久不理就直接销毁（默认 24 小时）
GRACE_SECONDS = int(os.getenv("GRACE_SECONDS", 24 * 3600))
# 第 N 次追问时，「留下」按钮要等几秒才出现（逼你先看一眼）
# 下标 = 已经续命的次数；超出长度的取最后一个
KEEP_UNLOCK_SECONDS = [
    int(x) for x in os.getenv("KEEP_UNLOCK_SECONDS", "5,30,30").split(",")
]
# 续命几次之后，必须写一句理由才能留下
REASON_REQUIRED_AFTER = int(os.getenv("REASON_REQUIRED_AFTER", 2))
# 调度器多久扫一次到期项
TICK_SECONDS = int(os.getenv("TICK_SECONDS", 30))

# —— 分类 ——
DEFAULT_CATEGORIES = ["面经", "简历", "技巧", "行业", "其他"]
MAX_CATEGORIES = 10
# 列表页每页几条
PAGE_SIZE = 5

# —— 存储 ——
DB_PATH = os.getenv("DB_PATH", str(ROOT / "data" / "saves.db"))

# —— 渠道凭证 ——
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
# 国内访问 Telegram 需要代理，例如 http://127.0.0.1:7890
TELEGRAM_PROXY = os.getenv("TELEGRAM_PROXY", "")
FEISHU_APP_ID = os.getenv("FEISHU_APP_ID", "")
FEISHU_APP_SECRET = os.getenv("FEISHU_APP_SECRET", "")

# —— 抖音官方 CLI（可选，用于抓取公开视频逐字稿 & 同步收藏夹） ——
DOUYIN_CLI_BIN = os.getenv("DOUYIN_CLI_BIN", "douyin-open-cli")
DOUYIN_CLI_TIMEOUT = int(os.getenv("DOUYIN_CLI_TIMEOUT", 20))
DOUYIN_SYNC_SECONDS = int(os.getenv("DOUYIN_SYNC_SECONDS", 60))
BILI_SYNC_SECONDS = int(os.getenv("BILI_SYNC_SECONDS", 60))

# —— LLM 30 秒精华压缩（预留开关，默认关闭；待接入第三方视频解析 + 云端 ASR 后开启） ——
ENABLE_DIGEST = os.getenv("ENABLE_DIGEST", "false").lower() in ("1", "true", "yes")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat")
LLM_TIMEOUT = int(os.getenv("LLM_TIMEOUT", 30))
