FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements-web.txt lovemusic_core.py web_server.py ./
COPY web ./web

RUN python -m pip install --requirement requirements-web.txt

RUN mkdir -p downloads/edited \
    && chown -R 1000:1000 /app

USER 1000:1000

VOLUME ["/app/downloads"]

EXPOSE 8000

CMD ["sh", "-c", "python web_server.py --host 0.0.0.0 --port ${PORT:-8000}"]
