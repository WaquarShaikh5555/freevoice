# Standalone backend container build: docker build -f backend/Dockerfile backend
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=7860 \
    MODEL_DIR=/data/models \
    TMP_DIR=/data/tmp \
    HF_HOME=/data/hf \
    ENABLE_WETEXT=false

RUN apt-get update \
    && apt-get install -y --no-install-recommends libsndfile1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home freevoice

WORKDIR /app
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
COPY --chown=freevoice:freevoice app /app/app
RUN mkdir -p /data/models /data/tmp /data/hf \
    && chown -R freevoice:freevoice /data

USER freevoice
EXPOSE 7860
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860"]
