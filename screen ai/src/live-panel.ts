export {};

const API = "http://127.0.0.1:8001";

const statusEl = document.getElementById("status");
const speakEl = document.getElementById("speak");
const heldEl = document.getElementById("held");
const transcriptEl = document.getElementById("transcript") as HTMLInputElement | null;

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
  const held = Array.isArray(status.held) ? status.held : [];
  if (heldEl) {
    heldEl.textContent = held.length
      ? `Held for approval: ${held.map((step: any) => step.title || step.capability).join(", ")}`
      : "No actions waiting for approval.";
  }
  (window as any).__cherryHeldStepId = held[0]?.step_id || "";
}

async function refresh() {
  try {
    const response = await fetch(API + "/live/status");
    render(await response.json());
  } catch (error) {
    if (statusEl) statusEl.textContent = "Backend offline at http://127.0.0.1:8001";
  }
}

document.getElementById("driveBtn")?.addEventListener("click", async () => {
  await post("/live/start", { consent: true, fps: 8, mode: "drive", drive_enabled: true });
  const invoke = (window as any).__TAURI__?.core?.invoke;
  if (invoke) {
    await invoke("show_live_overlay");
  }
  await refresh();
});
document.getElementById("startBtn")?.addEventListener("click", async () => {
  await post("/live/start", { consent: true, fps: 8, mode: "preview" });
  const invoke = (window as any).__TAURI__?.core?.invoke;
  if (invoke) {
    await invoke("show_live_overlay");
  }
  await refresh();
});
document.getElementById("pauseBtn")?.addEventListener("click", async () => { await post("/live/pause"); await refresh(); });
document.getElementById("resumeBtn")?.addEventListener("click", async () => { await post("/live/resume"); await refresh(); });
document.getElementById("stopBtn")?.addEventListener("click", async () => {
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
    void post("/live/transcript", { text, final });
  };
  recognition.start();
});

transcriptEl?.addEventListener("input", () => {
  window.clearTimeout(listenTimer);
  listenTimer = window.setTimeout(() => {
    void post("/live/transcript", { text: transcriptEl.value, final: false });
  }, 120);
});
transcriptEl?.addEventListener("change", () => {
  void post("/live/transcript", { text: transcriptEl.value, final: true });
});

void refresh();
window.setInterval(() => { void refresh(); }, 400);
