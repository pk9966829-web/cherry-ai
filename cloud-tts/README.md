# CHERRY AI RunPod Serverless TTS worker

A queue-based RunPod Serverless GPU worker for Indic Parler-TTS. The main CHERRY AI backend remains lightweight and does not install PyTorch or model weights.

## Required secrets

Configure these in the RunPod worker template's environment/secrets:

- `HF_TOKEN`: Hugging Face token with access to `ai4bharat/indic-parler-tts`. Accept the gated model conditions on Hugging Face first.
- `CHERRY_TTS_MODEL_ID` (optional; defaults to `ai4bharat/indic-parler-tts`).

The RunPod endpoint API key is used by the CHERRY backend as `CHERRY_TTS_SERVICE_TOKEN`; do not put it in the worker image or source code.

## Deploy

Build this directory as a Docker image and create a **queue-based Serverless endpoint**. Start with GPU VRAM of 24 GB (L4-class or comparable), minimum workers 0, maximum workers 1, and a short idle timeout. Use one worker process per GPU. Model loading runs once in the worker prestart hook, not on each request.

The handler is invoked by RunPod's queue worker protocol. The main backend submits with `/run`, polls `/status/{job_id}`, and receives a JSON result containing base64-encoded WAV audio. This async flow tolerates worker cold starts and avoids the short synchronous result-retention window.

## Main backend configuration

- `CHERRY_TTS_SERVICE_URL=https://api.runpod.ai/v2/<ENDPOINT_ID>`
- `CHERRY_TTS_SERVICE_TOKEN=<RUNPOD_API_KEY>`
- `CHERRY_TTS_TIMEOUT_SECONDS=180`

The backend calls the endpoint's `/runsync` operation and decodes the returned WAV. Keep the endpoint API key only in the main backend secret store.

## Input contract

The handler accepts `text` (max 800 characters), `language`, `speaker` (`auto` or an allowed model-card voice), and `style`. Initial language coverage is Hindi, English, Kannada, Tamil and Telugu. Output is WAV/PCM16. This is request/response synthesis, not native streaming.

## Cost controls

RunPod Serverless bills worker lifecycle time, including startup/model loading and idle timeout. Minimum workers 0 allows scale-to-zero; storage charges may remain separate. Watch endpoint usage and keep maximum workers at 1 during initial evaluation.
