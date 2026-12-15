"""入口：uv run python main.py telegram | feishu"""
import logging
import sys

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s"
)
logging.getLogger("httpx").setLevel(logging.WARNING)


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else ""
    if which == "telegram":
        from app.channels.telegram_bot import main as run
    elif which == "feishu":
        from app.channels.feishu_bot import main as run
    else:
        raise SystemExit("用法：uv run python main.py telegram | feishu")
    run()


if __name__ == "__main__":
    main()
