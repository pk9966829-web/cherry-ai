FROM pytorch/pytorch:2.4.1-cuda12.1-cudnn9-runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/model-cache/huggingface \
    TRANSFORMERS_CACHE=/model-cache/huggingface

WORKDIR /srv/cherry-tts
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py model_loader.py ./
EXPOSE 8000
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
