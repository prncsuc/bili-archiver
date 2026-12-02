FROM denoland/deno:bin-2.9.8 AS deno
FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=deno /deno /usr/local/bin/deno
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 BA_HOST=0.0.0.0 \
    BA_DATA_DIR=/data BA_DOWNLOAD_DIR=/downloads BA_ALLOWED_ROOTS=/downloads \
    BA_AUTO_UPDATE=0 BA_MIN_FREE_GB=2 HOME=/data DENO_DIR=/data/.cache/deno
EXPOSE 8791
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8791/health',timeout=4)"
CMD ["python","-m","app.server"]
