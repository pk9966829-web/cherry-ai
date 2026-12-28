# CHERRY AI — RunPod Serverless Flex TTS

This directory contains the GPU worker for `ai4bharat/indic-parler-tts`.
It is deployed as a RunPod Serverless queue-based endpoint with Flex workers,
not as a permanently running HTTP server.

## Request flow

1. CHERRY AI submits a job to
   `POST https://api.runpod.ai/v2/{ENDPOINT_ID}/run`.
2. RunPod starts a Flex worker when needed and queues the job.
3. `runpod_worker.py` validates the bounded input, calls the model loader,
   and returns WAV bytes as base64 JSON.
4. The backend polls `GET /status/{JOB_ID}`, validates the result, and
   decodes the WAV.
5. After the endpoint idle timeout, Flex scales the worker to zero.

The RunPod API key and endpoint ID are backend-only configuration. Never
send the API key to Android, desktop, or browser clients.

## Build the worker image

Build from the repository root:

```bash
docker build -f cloud-tts/Dockerfile -t YOUR_DOCKERHUB_USER/cherry-ai-indic-tts:stage2 cloud-tts
docker push YOUR_DOCKERHUB_USER/cherry-ai-indic-tts:stage2
```

The image starts `python -u runpod_worker.py`, the RunPod queue handler.

## Create the RunPod endpoint

In the RunPod console:

1. Open **Serverless → New Endpoint → Custom Docker**.
2. Select the pushed image and choose a queue-based **Flex** endpoint.
3. Start with **0 minimum workers** and **1 maximum worker**.
4. Set the shortest practical idle timeout and a bounded execution timeout.
5. Add `HF_TOKEN` as a **secret environment variable** on the RunPod endpoint.
   The model repository requires accepting its Hugging Face access conditions;
   first accept them with the Hugging Face account that owns this token. Never
   put this token in the Docker image, source code, client app, or Git history.
6. Enable FlashBoot/model caching where available and verify that the
   model weights are cached before relying on this optimization.
7. Keep active workers disabled / minimum workers at zero for scale-to-zero.
8. Select a GPU only after confirming available VRAM and measuring model
   load and generation time on a test deployment.

## Configure the CHERRY AI backend

Set these environment variables on the backend service only:

- `RUNPOD_API_KEY`: RunPod API key with endpoint request access.
- `RUNPOD_TTS_ENDPOINT_ID`: endpoint ID shown in RunPod.
- `RUNPOD_TTS_TIMEOUT_SECONDS`: total submit/poll deadline (default 360).
- `RUNPOD_TTS_POLL_INTERVAL_SECONDS`: polling interval (default 1.5).

Do not commit the API key to Git or include it in the mobile app. The existing
paired-device authentication on `/tts/speak` remains required.

## Billing controls

Flex workers scale to zero and are billed per second while a worker is
running. Billing includes worker startup/model loading, job execution, and
the post-job idle window. Persistent storage may be billed separately.
Keep minimum workers at zero, maximum workers at one for the first trial,
set execution timeouts, and configure spending limits and alerts before
sending live requests.

## Tests

Unit tests mock model inference and the RunPod HTTP API. They do not require
a RunPod account, GPU, or paid deployment:

```bash
cd cloud-tts
pip install -r requirements-test.txt
pytest -q
```

Mocked tests do not prove real audio quality or cloud latency. Before
production, test actual Hindi, English, and Kannada audio and record
cold-start time, generation time, output size, and billed worker seconds.
