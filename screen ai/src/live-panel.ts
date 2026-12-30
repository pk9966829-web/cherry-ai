export {};

const API = "http://127.0.0.1:8001";

const statusEl = document.getElementById("status");
const speakEl = document.getElementById("speak");
const heldEl = document.getElementById("held");
const transcriptEl = document.getElementById("transcript") as HTMLInputElement | null;
const checksEl = document.getElementById("checks");

async function post(path: string, body?: unknown) {
  const response = await fetch(API + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(detail || response.statusText);
  }
  return response.json();
}

function render(status: any) {
  if (!statusEl) return;
  const capture = status.capture || {};
  const nemotron = status.nemotron || {};
  statusEl.textContent = [
    status.running ? (status.paused ? "Paused" : `${status.mode || "preview"} watching`) : "Stopped",
    `fps ${capture.fps_emitted ?? 0}/${capture.fps_target ?? 8}`,
    nemotron.reachable
      ? `${nemotron.provider || "planner"} ${nemotron.model}`
      : `Planner unavailable (${nemotron.reason || "offline"})`,
    status.degraded_reason ? `degraded: ${status.degraded_reason}` : "",
    status.timings?.last_ms
      ? `model ${status.timings.last_ms.model ?? "-"}ms · safety ${status.timings.last_ms.safety ?? "-"}ms · exec ${status.timings.last_ms.execution ?? "-"}ms`
      : "",
    status.goal?.goal ? `goal ${status.goal.status}` : "",
  ].filter(Boolean).join(" · ");
  if (speakEl) speakEl.textContent = status.speak || "";
  const suggestionEl = document.getElementById("suggestion");
  if (suggestionEl) suggestionEl.textContent = status.suggestion?.text || "";
  const held = Array.isArray(status.held) ? status.held : [];
  if (heldEl) {
    heldEl.textContent = held.length
      ? `Held for approval: ${held.map((step: any) => step.title || step.capability).join(", ")}`
      : "No actions waiting for approval.";
  }
  const recoveryEl = document.getElementById("recovery");
  if (recoveryEl) {
    recoveryEl.textContent = status.awaiting_user
      ? `Waiting for you: ${status.recovery?.reason || "unexpected dialog"}`
      : (status.recovery?.reason ? `Recovery: ${status.recovery.action} · ${status.recovery.reason}` : "");
  }
  const timelineEl = document.getElementById("timeline");
  if (timelineEl) {
    const events = Array.isArray(status.timeline) ? status.timeline : [];
    timelineEl.textContent = events.map((event: any) => `${event.kind}: ${event.capability || event.speak || event.reason || event.step_id || ""}`).join("\n");
  }
  (window as any).__cherryHeldStepId = held[0]?.step_id || "";
}

async function refresh() {
  try {
    const response = await fetch(API + "/live/status");
    const status = await response.json();
    panelRunning = Boolean(status.running);
    render(status);
    const spoken = String(status.narration?.last || "");
    if (status.transcript?.mid_utterance || status.degraded_reason) stopSpeech();
    else void playNarration(spoken);
  } catch (error) {
    panelRunning = false;
    if (statusEl) statusEl.textContent = "Backend offline at http://127.0.0.1:8001";
  }
}

function clearChecks() {
  if (checksEl) checksEl.textContent = "";
}

document.getElementById("driveBtn")?.addEventListener("click", async () => {
  clearChecks();
  await post("/live/start", { consent: true, mode: "drive", drive_enabled: true });
  const invoke = (window as any).__TAURI__?.core?.invoke;
  if (invoke) {
    await invoke("show_live_overlay");
  }
  await refresh();
});
document.getElementById("startBtn")?.addEventListener("click", async () => {
  clearChecks();
  await post("/live/start", { consent: true, mode: "preview" });
  const invoke = (window as any).__TAURI__?.core?.invoke;
  if (invoke) {
    await invoke("show_live_overlay");
  }
  await refresh();
});
document.getElementById("pauseBtn")?.addEventListener("click", async () => { await post("/live/pause"); await refresh(); });
document.getElementById("resumeBtn")?.addEventListener("click", async () => { await post("/live/resume"); await refresh(); });
document.getElementById("stopBtn")?.addEventListener("click", async () => {
  clearChecks();
  stopSpeech();
  await post("/live/stop");
  const invoke = (window as any).__TAURI__?.core?.invoke;
  if (invoke) await invoke("hide_live_overlay");
  await refresh();
});
document.getElementById("approveBtn")?.addEventListener("click", async () => {
  const stepId = (window as any).__cherryHeldStepId;
  if (!stepId) return;
  await post("/live/approve", { step_id: stepId });
  await refresh();
});

let listenTimer: number | undefined;
document.getElementById("listenBtn")?.addEventListener("click", () => {
  const Speech = (window as any).webkitSpeechRecognition || (window as any).SpeechRecognition;
  if (!Speech) {
    if (statusEl) statusEl.textContent = "This window cannot stream speech; type a partial transcript instead.";
    return;
  }
  const recognition = new Speech();
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.onresult = (event: any) => {
    let text = "";
    let final = false;
    for (let i = event.resultIndex; i < event.results.length; i += 1) {
      text += event.results[i][0].transcript;
      final = final || event.results[i].isFinal;
    }
    if (transcriptEl) transcriptEl.value = text;
    stopSpeech();
    void post("/live/transcript", { text, final });
  };
  recognition.start();
});

transcriptEl?.addEventListener("input", () => {
  window.clearTimeout(listenTimer);
  listenTimer = window.setTimeout(() => {
    stopSpeech();
    void post("/live/transcript", { text: transcriptEl.value, final: false });
  }, 120);
});
transcriptEl?.addEventListener("change", () => {
  void post("/live/transcript", { text: transcriptEl.value, final: true });
});

let muted = false;
let lastSpoken = "";
let currentAudio: HTMLAudioElement | null = null;

function stopSpeech() {
  currentAudio?.pause();
  currentAudio = null;
  window.speechSynthesis?.cancel();
}

async function playNarration(text: string) {
  if (muted || !text || text === lastSpoken) return;
  lastSpoken = text;
  stopSpeech();
  try {
    const response = await fetch(API + "/tts/speak", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, voice: "divya", language: "auto" }),
    });
    if (response.ok) {
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const audio = new Audio(objectUrl);
      const release = () => { URL.revokeObjectURL(objectUrl); };
      audio.addEventListener("ended", release, { once: true });
      audio.addEventListener("error", release, { once: true });
      currentAudio = audio;
      await audio.play();
      return;
    }
  } catch {
    // Fall through to the browser voice when local TTS is unavailable.
  }
  if (window.speechSynthesis) {
    window.speechSynthesis.speak(new SpeechSynthesisUtterance(text));
  }
}

document.getElementById("muteBtn")?.addEventListener("click", () => {
  muted = !muted;
  if (muted) stopSpeech();
  const button = document.getElementById("muteBtn");
  if (button) button.textContent = muted ? "Unmute" : "Mute";
});

document.getElementById("checkBtn")?.addEventListener("click", async () => {
  const response = await fetch(API + "/live/selfcheck");
  const report = await response.json();
  const lines = (report.checks || []).map((item: any) => `${item.ok ? "PASS" : "FAIL"} ${item.name}: ${item.detail}`);
  if (checksEl) checksEl.textContent = lines.join(" · ") || "Self-check returned no results.";
});

document.getElementById("exportBtn")?.addEventListener("click", async () => {
  const response = await fetch(API + "/live/timeline/export");
  const payload = await response.json();
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "cherry-live-timeline.json";
  link.click();
});

async function loadSettings() {
  const response = await fetch(API + "/live/settings");
  const payload = await response.json();
  const settings = payload.settings || {};
  const set = (id: string, value: string) => {
    const input = document.getElementById(id) as HTMLInputElement | null;
    if (input && !input.value) input.value = value || "";
  };
  set("chainInput", settings.VOSI_PROVIDER_CHAIN);
  set("modelInput", settings.VOSI_NVIDIA_MODEL);
  set("visionInput", settings.VOSI_NVIDIA_VISION_MODEL);
  set("asrInput", settings.VOSI_ASR_PROVIDER);
  set("ttsInput", settings.VOSI_TTS_DEVICE);
  set("fpsInput", settings.VOSI_LIVE_FPS);
}

document.getElementById("saveSettingsBtn")?.addEventListener("click", async () => {
  const value = (id: string) => (document.getElementById(id) as HTMLInputElement | null)?.value || "";
  await post("/live/settings", {
    VOSI_PROVIDER_CHAIN: value("chainInput"),
    VOSI_NVIDIA_MODEL: value("modelInput"),
    VOSI_NVIDIA_VISION_MODEL: value("visionInput"),
    VOSI_ASR_PROVIDER: value("asrInput"),
    VOSI_TTS_DEVICE: value("ttsInput"),
    VOSI_LIVE_FPS: value("fpsInput"),
  });
  const status = document.getElementById("settingsStatus");
  if (status) status.textContent = "Settings saved. API keys stay in backend/.env and are not shown here.";
});

let panelRunning = false;
let pollTimer: number | undefined;
document.getElementById("liteBtn")?.addEventListener("click", async () => {
  const button = document.getElementById("liteBtn");
  const turningOff = button?.textContent === "Lite mode on";
  await post("/live/settings", { VOSI_LITE_MODE: turningOff ? "false" : "true" });
  if (button) button.textContent = turningOff ? "Lite mode off" : "Lite mode on";
});

function scheduleNextPoll() {
  window.clearTimeout(pollTimer);
  if (document.hidden) return;
  const delay = panelRunning ? 900 : 3000;
  pollTimer = window.setTimeout(() => { void pollPanel(); }, delay);
}

async function pollPanel() {
  if (document.hidden) return;
  await refresh();
  scheduleNextPoll();
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    window.clearTimeout(pollTimer);
    return;
  }
  armLivePanel();
});

let panelArmed = false;
function armLivePanel() {
  if (panelArmed || document.hidden) return;
  panelArmed = true;
  void loadSettings();
  void pollPanel();
}

// The panel is hidden at startup. Do not poll or load settings until it is shown.
if (!document.hidden) armLivePanel();
