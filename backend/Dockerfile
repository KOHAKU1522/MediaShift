FROM node:22-bookworm-slim AS node
FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MEDIA_TEMP_DIR=/media-work
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 media && useradd --uid 10001 --gid media --no-create-home media \
    && install -d -m 0700 -o media -g media /media-work
WORKDIR /app
COPY --from=node /usr/local/bin/node /usr/local/bin/node
RUN node --version
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
USER 10001:10001
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --no-access-log --no-proxy-headers"]
