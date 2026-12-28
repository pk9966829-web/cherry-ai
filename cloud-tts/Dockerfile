FROM pytorch/pytorch:2.4.1-cuda12.1-cudnn9-runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/model-cache/huggingface \
    TRANSFORMERS_CACHE=/model-cache/huggingface

WORKDIR /srv/cherry-tts
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY model_loader.py runpod_worker.py ./
CMD ["python", "-u", "runpod_worker.py"]
