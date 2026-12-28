# CHERRY AI Cloud TTS

A separate GPU inference service for Indic Parler-TTS. The main CHERRY AI backend must not install PyTorch or model weights.

## Required runtime secrets

- `CHERRY_TTS_SERVICE_TOKEN`: long random service-to-service bearer secret. Use a different secret from all CHERRY account/device tokens.
- `HF_TOKEN`: Hugging Face token with access to the gated `ai4bharat/indic-parler-tts` model. Accept the model access conditions on Hugging Face before deploying.
- Optional `CHERRY_TTS_MODEL_ID` (defaults to `ai4bharat/indic-parler-tts`).
- Optional `CHERRY_TTS_MAX_CONCURRENCY` (defaults to 1; maximum 2).

## Deploy

Build this directory as a Docker image on a CUDA-capable GPU worker with at least 16 GB VRAM recommended for initial evaluation. Configure the two secrets above in the provider's secret manager. Expose port 8000 over HTTPS and restrict ingress to the CHERRY backend where the provider supports it.

The model loads once during worker startup. A worker is not ready until model loading completes. Use one Uvicorn worker per GPU process; multiple workers would each load another copy of the model.

## API

- `GET /health`: readiness only; never returns secrets.
- `POST /speak`: requires `Authorization: Bearer <CHERRY_TTS_SERVICE_TOKEN>`; JSON fields: `text` (max 800 chars), `language`, `speaker` (or `auto`), and `style`.

Supported initial language set: Hindi, English, Kannada, Tamil and Telugu. Speaker names are restricted to model-card voices for each language. Audio is returned as WAV/PCM16. This is request/response synthesis, not native streaming.

## Cost and scaling

Use a scale-to-zero/Flex worker with minimum active workers 0 and maximum workers 1 for the first test. Model cold-start and idle-shutdown time are billable on serverless platforms. Keep model caching/storage policy explicit and monitor usage limits.
