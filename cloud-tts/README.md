# CHERRY AI Cloud TTS worker

This directory contains the isolated GPU inference service for
`ai4bharat/indic-parler-tts`. The main CHERRY AI backend does not install
PyTorch, Transformers, or the model.

## Runtime contract

- `POST /v1/speak`: accepts text, language, speaker, and style; returns WAV.
- `GET /health`: returns model readiness metadata, never credentials.
- `CHERRY_TTS_SERVICE_TOKEN`: required bearer token for every synthesis request.
- Model weights are loaded lazily once per worker process and reused.
- A worker handles one generation at a time by default. Busy requests receive
  HTTP 429 so the caller can retry instead of exhausting GPU memory.
- Text is limited to 800 characters. WAV responses are not cached.
- Generation is request/response, not token- or audio-streaming.

## Build and run

Build from the repository root:

```bash
docker build -f cloud-tts/Dockerfile -t cherry-ai-cloud-tts cloud-tts
```

Run with an independently generated high-entropy service token:

```bash
docker run --rm --gpus all -p 8000:8000 \
  -e CHERRY_TTS_SERVICE_TOKEN='replace-with-a-long-random-secret' \
  -e CHERRY_TTS_MODEL_ID='ai4bharat/indic-parler-tts' \
  -v cherry-tts-model-cache:/model-cache \
  cherry-ai-cloud-tts
```

Configure the CHERRY AI backend with the private HTTPS service URL and the
same service token using `CHERRY_TTS_URL` and
`CHERRY_TTS_SERVICE_TOKEN`. Do not put the service token in client apps or
commit it to the repository. Keep the inference service private and expose it
only through an authenticated HTTPS ingress or private network.

## GPU deployment and cost controls

Deploy this container only to a CUDA GPU-backed container runtime; the worker refuses CPU inference by default (set `CHERRY_TTS_ALLOW_CPU=true` only for local development). Keep one
inference process per GPU initially, cap request concurrency at one, set an
execution timeout, and scale workers to zero when the selected platform
supports scale-to-zero. Model download/startup time and any worker idle grace
period may be billable depending on the provider; persistent model-cache
storage may be billed separately. Configure provider spending limits and
alerts before enabling public traffic.

This is a generic HTTP worker image. A provider-specific serverless job
handler / polling adapter is not included yet; do not deploy it as a RunPod
Serverless endpoint until that adapter is added. It can run on a private
GPU container service or a GPU pod that supports inbound HTTPS.

## Tests

The server tests mock model generation and do not download model weights or
require a GPU:

```bash
cd cloud-tts
pip install -r requirements-test.txt
pytest -q
```
