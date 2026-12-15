FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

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
