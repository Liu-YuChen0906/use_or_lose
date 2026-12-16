FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

# 预装字节官方 douyin-open-cli（用于抖音原生收藏夹同步，失败不阻断镜像构建）
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends curl ca-certificates && \
    (tmp_dir="$(mktemp -d)" && \
     curl -sSL --fail 'https://lf-aihub.douyinpic.com/obj/developer/douyin-open-cli/install.sh' -o "$tmp_dir/install.sh" && \
     sh "$tmp_dir/install.sh" --bin-dir /usr/local/bin && rm -rf "$tmp_dir" || true) && \
    rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .
RUN pip install --no-cache-dir \
    "lark-oapi>=1.9.0" \
    "python-dotenv>=1.2.4" \
    "python-telegram-bot[job-queue]>=21" \
    "segno>=1.6.0" \
    "xiaohongshu-cli>=0.1.0"

COPY main.py .
COPY app/ app/

VOLUME ["/app/data"]

CMD ["python", "main.py", "feishu"]
