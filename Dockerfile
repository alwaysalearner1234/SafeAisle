# ---------- dashboard build ----------
FROM node:20-alpine AS dashboard
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci --no-audit --no-fund || npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- runtime ----------
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=12000

RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg libglib2.0-0 libgl1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt requirements-full.txt ./
RUN pip install -r requirements.txt

# optional heavy CV stack (YOLOv8 + boxmot); the app falls back automatically
ARG INSTALL_FULL_STACK=0
RUN if [ "$INSTALL_FULL_STACK" = "1" ]; then pip install -r requirements-full.txt; fi

COPY . .
COPY --from=dashboard /ui/dist ./frontend/dist

# bake the synthetic demo clips into the image so Demo Mode is plug-and-play
RUN python -m cv_pipeline.generate_sample_videos

EXPOSE 12000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:12000/api/health')" || exit 1

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "12000"]
