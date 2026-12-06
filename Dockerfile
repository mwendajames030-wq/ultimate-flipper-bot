FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Africa/Nairobi \
    PYTHONPATH=/app

WORKDIR /app

COPY requirements-bot-linux.txt .
RUN pip install --no-cache-dir -r requirements-bot-linux.txt

COPY config.py main.py ./
COPY core ./core
COPY strategy ./strategy
COPY scripts ./scripts

RUN mkdir -p /app/logs /app/state

CMD ["python", "main.py", "--max-seconds", "0"]
