FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HF_HOME=/models HF_HUB_DISABLE_XET=1 \
    LD_LIBRARY_PATH=/usr/local/lib/python3.11/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.11/site-packages/nvidia/cudnn/lib
RUN apt-get update && apt-get install -y --no-install-recommends git build-essential ffmpeg libsndfile1 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY apps/speech/requirements.lock /app/requirements.lock
RUN pip install --no-cache-dir uv==0.13.9 \
    && uv pip install --system --no-cache --no-deps -r requirements.lock
COPY apps/speech/speech_worker /app/speech_worker
RUN useradd --uid 10001 --create-home cadence && mkdir -p /models && chown cadence:cadence /models
USER cadence
EXPOSE 8001
HEALTHCHECK --interval=20s --timeout=5s --start-period=600s --retries=3 \
  CMD python -c "import os,urllib.request; r=urllib.request.Request('http://127.0.0.1:8001/health/ready',headers={'Authorization':'Bearer '+os.environ['VOICE_SPEECH_WORKER_TOKEN']}); urllib.request.urlopen(r,timeout=4)"
CMD ["uvicorn", "speech_worker.app:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "1", "--no-access-log"]
