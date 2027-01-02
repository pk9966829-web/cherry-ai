import { motionFor } from "./dynamic-island/animations.ts";
import {
  applyTranscript,
  classifyPlanHttp,
  collapseAllowed,
  createAttempt,
  keyboardAction,
  normalizeInstruction,
  planRequestBody,
  taskControls,
  visibleMode,
  type SubmissionAttempt,
} from "./dynamic-island/composer.ts";
import { reduceIsland, startupDetail, type IslandEvent, type IslandSnapshot, type LinkState } from "./dynamic-island/state.ts";

type Credential = { device_token: string; device_id: string; signing_key_ready?: boolean };
type Approval = { task_id: string; step_id: string; confirmation_digest: string; title?: string; goal?: string };
type RecognitionInstance = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};
type RecognitionConstructor = new () => RecognitionInstance;

const root = document.querySelector<HTMLElement>("#island");
const titleNode = document.querySelector<HTMLElement>("#title");
const detailNode = document.querySelector<HTMLElement>("#detail");
const countNode = document.querySelector<HTMLElement>("#count");
const historyNode = document.querySelector<HTMLElement>("#history");
const messageNode = document.querySelector<HTMLElement>("#message");
const controls = document.querySelector<HTMLElement>("#controls");
const expandButton = document.querySelector<HTMLButtonElement>("#expand");
const closeButton = document.querySelector<HTMLButtonElement>("#close");
const pill = document.querySelector<HTMLElement>("#pill");
const composer = document.querySelector<HTMLFormElement>("#composer");
const taskInput = document.querySelector<HTMLTextAreaElement>("#task-input");
const micButton = document.querySelector<HTMLButtonElement>("#mic");
const runButton = document.querySelector<HTMLButtonElement>("#run");

const events: IslandEvent[] = [];
let expanded = false;
let pinned = false;
let credential: Credential | null = null;
let collapseTimer = 0;
let streamGeneration = 0;
let linkState: LinkState = "starting";
let attempt: SubmissionAttempt | null = null;
let submitting = false;
let listening = false;
let recognition: RecognitionInstance | null = null;
let retrySameKey = false;

function apiBase(): string {
  try {
    return (localStorage.getItem("cherry_api_base") || "http://127.0.0.1:8001").replace(/\/+$/, "");
  } catch {
    return "http://127.0.0.1:8001";
  }
}

function invoke(command: string, args?: Record<string, unknown>): Promise<unknown> {
  const tauri = (window as Window & { __TAURI__?: { core?: { invoke?: (command: string, args?: Record<string, unknown>) => Promise<unknown> } } }).__TAURI__;
  const caller = tauri?.core?.invoke;
  if (!caller) return Promise.reject(new Error("Desktop commands are available in the CHERRY AI window."));
  return caller(command, args);
}

function setMessage(text: string): void {
  if (messageNode) messageNode.textContent = text;
}

function snapshot(): IslandSnapshot {
  return reduceIsland(events);
}

function approvalVisible(): boolean {
  return snapshot().active.some((event) => event.status === "APPROVAL_REQUIRED");
}

async function fitWindow(current: IslandSnapshot): Promise<void> {
  const width = expanded ? 460 : 300;
  const height = expanded ? Math.min(540, 248 + current.history.length * 28) : 72;
  try {
    await invoke("set_dynamic_island_size", { width, height });
  } catch {
    /* The window keeps its last size if the desktop shell is not ready. */
  }
}

function modeTitle(mode: string, current: IslandSnapshot): string {
  if (mode === "LISTENING") return "Listening";
  if (mode === "THINKING") return "Thinking";
  if (mode === "EXPANDED" || mode === "READY") return "CHERRY AI";
  if (!current.primary) return "CHERRY AI";
  return motionFor(current.primary.action_name, current.primary.status).label;
}

function render(): void {
  const current = snapshot();
  const mode = visibleMode({
    expanded,
    listening,
    submitting,
    linkReady: linkState === "ready",
    snapshot: current,
  });
  const motion = motionFor(current.primary?.action_name, current.primary?.status || "IDLE");
  if (!root || !titleNode || !detailNode || !countNode || !historyNode || !controls) return;
  root.dataset.state = current.visual === "IDLE" ? "idle" : current.visual.toLowerCase();
  root.dataset.mode = mode;
  root.dataset.link = linkState;
  root.dataset.motion = current.primary ? motion.motion : listening ? "listen" : submitting ? "think" : "idle";
  root.classList.toggle("expanded", expanded);
  titleNode.textContent = modeTitle(mode, current);
  if (listening) detailNode.textContent = "Listening… speak the task, then edit or run it.";
  else if (submitting) detailNode.textContent = "Sending the instruction…";
  else if (current.visual === "IDLE") detailNode.textContent = startupDetail(linkState);
  else detailNode.textContent = current.detail;
  countNode.hidden = current.otherCount < 1;
  countNode.textContent = current.otherCount > 0 ? `+${current.otherCount}` : "";
  historyNode.replaceChildren();
  if (expanded) {
    for (const event of current.history.slice(0, 8)) {
      const item = document.createElement("li");
      const label = document.createElement("span");
      label.textContent = `${event.status.replaceAll("_", " ")} · ${event.description}`;
      item.append(label);
      if (event.error) {
        const error = document.createElement("small");
        error.textContent = event.error;
        item.append(error);
      }
      historyNode.append(item);
    }
  }
  controls.hidden = !expanded;
  if (taskInput) taskInput.disabled = submitting;
  if (runButton) runButton.disabled = submitting;
  if (micButton) {
    micButton.disabled = submitting;
    micButton.textContent = listening ? "Stop" : "Mic";
  }
  paintControls(current);
  void fitWindow(current);
}

function paintControls(current: IslandSnapshot): void {
  if (!controls) return;
  controls.replaceChildren();
  const windowRow = document.createElement("div");
  windowRow.className = "row";
  windowRow.append(button("Hide Island", () => {
    void invoke("hide_dynamic_island").catch((error) => {
      setMessage(error instanceof Error ? error.message : "The Island could not be hidden.");
    });
  }));
  windowRow.append(button("Exit CHERRY AI", () => {
    void invoke("exit_cherry_ai").catch((error) => {
      setMessage(error instanceof Error ? error.message : "CHERRY AI could not exit.");
    });
  }));
  controls.append(windowRow);
  const tasks = current.active.length ? current.active : current.primary ? [current.primary] : [];
  if (!tasks.length) {
    const idle = document.createElement("p");
    idle.className = "hint";
    idle.textContent = "Type or speak a task here. It runs through the paired CHERRY AI backend without opening the main window.";
    controls.append(idle);
    return;
  }
  for (const task of tasks) {
    const block = document.createElement("div");
    block.className = "task";
    const heading = document.createElement("p");
    heading.textContent = task.task_id
      ? `${motionFor(task.action_name, task.status).label} · ${task.task_id.slice(0, 8)}`
      : motionFor(task.action_name, task.status).label;
    block.append(heading);
    const row = document.createElement("div");
    row.className = "row";
    for (const control of taskControls(task)) {
      if (control === "pause") row.append(button("Pause", () => act("pause", task)));
      if (control === "cancel") row.append(button("Cancel", () => act("cancel", task)));
      if (control === "resume") row.append(button("Resume", () => act("resume", task)));
      if (control === "approve") row.append(button("Approve", () => act("approve", task)));
      if (control === "reject") row.append(button("Reject", () => act("reject", task)));
      if (control === "dismiss") row.append(button("Dismiss", () => dismiss(task)));
    }
    block.append(row);
    if (task.status === "PAUSE_REQUESTED" || (task.status === "PAUSED" && !task.resumable)) {
      const hint = document.createElement("p");
      hint.className = "hint";
      hint.textContent = "New steps are held. A step already running will finish and is not undone. Resume works only when a checkpoint exists.";
      block.append(hint);
    }
    if (task.status === "APPROVAL_REQUIRED" && task.source !== "ledger") {
      const hint = document.createElement("p");
      hint.className = "hint";
      hint.textContent = "Use the existing CHERRY AI approval for this action. Nothing runs until that approval succeeds.";
      block.append(hint);
    }
    if (task.status === "FAILED") {
      const hint = document.createElement("p");
      hint.className = "hint";
      hint.textContent = task.error || "This step failed. Automatic retry exists only for steps the ledger already marks retryable.";
      block.append(hint);
    }
    controls.append(block);
  }
}

function button(label: string, onClick: () => void): HTMLButtonElement {
  const element = document.createElement("button");
  element.type = "button";
  element.textContent = label;
  element.addEventListener("click", (click) => {
    click.stopPropagation();
    onClick();
  });
  return element;
}

async function readCredential(): Promise<Credential | null> {
  const raw = await invoke("load_agent_device_credential");
  if (!raw) return null;
  const parsed = JSON.parse(String(raw)) as Credential;
  if (!parsed?.device_token || parsed.signing_key_ready === false) return null;
  return parsed;
}

async function send(path: string, body?: unknown): Promise<Record<string, unknown>> {
  if (!credential) throw new Error("Pair this PC before controlling tasks from the island.");
  const response = await fetch(apiBase() + path, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${credential.device_token}`,
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const payload = (await response.json().catch(() => ({}))) as Record<string, unknown>;
  if (!response.ok) throw new Error(String(payload.detail || "The backend rejected this control."));
  return payload;
}

function dismiss(event: IslandEvent): void {
  const index = events.findIndex((item) => item.event_id === event.event_id);
  if (index >= 0) events.splice(index, 1);
  render();
}

async function act(kind: "cancel" | "resume" | "approve" | "reject" | "pause", event: IslandEvent): Promise<void> {
  if (!event.task_id) return;
  const tauri = (window as unknown as { __TAURI__?: { core?: { invoke?: (command: string) => Promise<unknown> } } }).__TAURI__;
  if (kind === "pause" || kind === "cancel") void tauri?.core?.invoke?.("stop_mouse_automation").catch(() => undefined);
  if (kind === "resume") void tauri?.core?.invoke?.("resume_mouse_automation").catch(() => undefined);
  setMessage(kind === "cancel" ? "Cancelling…" : kind === "pause" ? "Requesting pause…" : kind === "resume" ? "Checking checkpoint…" : kind === "approve" ? "Approving…" : "Rejecting…");
  try {
    if (kind === "pause") {
      const payload = await send(`/agent/tasks/${encodeURIComponent(event.task_id)}/pause`);
      setMessage(String(payload.message || "Pause request recorded."));
      return;
    }
    if (kind === "cancel") {
      await send(`/agent/tasks/${encodeURIComponent(event.task_id)}/cancel/device`);
      setMessage("Cancellation was recorded. Steps that already ran were not undone. A step already running may still finish.");
      return;
    }
    if (kind === "resume") {
      await send(`/agent/tasks/${encodeURIComponent(event.task_id)}/resume`);
      setMessage("Resumed from the saved checkpoint.");
      return;
    }
    if (!event.step_id) throw new Error("This approval has no step to confirm.");
    const listed = await fetch(apiBase() + "/agent/tasks/pending-approvals", {
      headers: { Authorization: `Bearer ${credential?.device_token || ""}` },
    });
    const payload = (await listed.json().catch(() => ({}))) as { approvals?: Approval[]; detail?: string };
    if (!listed.ok) throw new Error(String(payload.detail || "Could not load the current approval."));
    const match = (payload.approvals || []).find((item) => item.task_id === event.task_id && item.step_id === event.step_id);
    if (!match || !/^[a-f0-9]{64}$/.test(match.confirmation_digest)) {
      throw new Error("This approval changed. Review it again before deciding.");
    }
    if (kind === "approve") {
      await send(`/agent/tasks/${encodeURIComponent(event.task_id)}/steps/${encodeURIComponent(event.step_id)}/approve-origin`, {
        confirmation_digest: match.confirmation_digest,
      });
      setMessage("Approved. The step can run now.");
    } else {
      await send(`/agent/tasks/${encodeURIComponent(event.task_id)}/steps/${encodeURIComponent(event.step_id)}/reject-origin`);
      setMessage("Rejected. This step will not run.");
    }
  } catch (error) {
    setMessage(error instanceof Error ? error.message : "The control could not be completed.");
  }
}

function accept(event: IslandEvent): void {
  if (events.some((item) => item.event_id === event.event_id)) return;
  events.push(event);
  if (events.length > 80) events.splice(0, events.length - 80);
  const needsAttention = event.status === "APPROVAL_REQUIRED" || event.visual_state === "APPROVAL_REQUIRED";
  if (!pinned && event.visual_state !== "IDLE") {
    expanded = true;
    window.clearTimeout(collapseTimer);
    if (!needsAttention && (event.visual_state === "SUCCESS" || event.visual_state === "ERROR" || event.visual_state === "CANCELLED")) {
      collapseTimer = window.setTimeout(() => {
        if (!pinned && collapseAllowed({ listening, submitting, approvalVisible: approvalVisible() })) {
          expanded = false;
          render();
        }
      }, 4500);
    }
  }
  render();
}

async function consume(response: Response, generation: number): Promise<void> {
  const reader = response.body?.getReader();
  if (!reader) return;
  const decoder = new TextDecoder();
  let buffer = "";
  while (generation === streamGeneration) {
    const chunk = await reader.read();
    if (chunk.done) return;
    buffer += decoder.decode(chunk.value, { stream: true });
    const frames = buffer.split("\n\n");
    buffer = frames.pop() || "";
    for (const frame of frames) {
      const data = frame
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trim())
        .join("\n");
      if (!data) continue;
      accept(JSON.parse(data) as IslandEvent);
    }
  }
}

async function connect(generation: number): Promise<void> {
  let delay = 1000;
  while (generation === streamGeneration) {
    try {
      credential = await readCredential();
      if (!credential) {
        linkState = "needs-pairing";
        render();
        await wait(delay);
        delay = Math.min(delay + 1000, 15000);
        continue;
      }
      linkState = delay === 1000 ? "connecting" : "reconnecting";
      render();
      const response = await fetch(apiBase() + "/agent/action-events/stream", {
        headers: { Authorization: `Bearer ${credential.device_token}`, Accept: "text/event-stream" },
        cache: "no-store",
      });
      if (response.status === 401) {
        linkState = "needs-pairing";
        setMessage("This PC needs to be paired again.");
        render();
        await wait(15000);
        continue;
      }
      if (!response.ok) throw new Error("Event stream rejected.");
      linkState = "ready";
      if (!submitting) setMessage("");
      render();
      delay = 1000;
      await consume(response, generation);
    } catch {
      if (linkState !== "needs-pairing") linkState = "reconnecting";
      if (!submitting) setMessage("Reconnecting to CHERRY AI…");
      render();
    }
    await wait(delay);
    delay = Math.min(delay * 2, 15000);
  }
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function setExpanded(next: boolean): void {
  if (!next && !collapseAllowed({ listening, submitting, approvalVisible: approvalVisible() })) {
    setMessage(listening ? "Stop listening before collapsing." : submitting ? "Wait for the task to be accepted." : "Resolve the approval before collapsing.");
    return;
  }
  if (!next) stopListening();
  expanded = next;
  pinned = next;
  render();
  if (next) {
    void invoke("focus_dynamic_island").catch(() => undefined);
    taskInput?.focus();
  }
}

function nonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return [...bytes].map((value) => value.toString(16).padStart(2, "0")).join("");
}

async function submitInstruction(text: string): Promise<void> {
  const reuse = retrySameKey && attempt && normalizeInstruction(text) === attempt.text;
  const decision = createAttempt(
    text,
    reuse && attempt ? attempt.key.slice("island-".length) : nonce(),
    submitting ? attempt : null,
  );
  if (!decision.ok) {
    setMessage(decision.reason === "empty" ? "Enter an instruction before running it." : decision.reason === "duplicate" ? "That instruction is already being submitted." : "That instruction cannot be submitted.");
    return;
  }
  attempt = decision.attempt;
  submitting = true;
  retrySameKey = false;
  expanded = true;
  pinned = true;
  setMessage("Sending to CHERRY AI…");
  render();
  let networkFailed = false;
  let status = 0;
  let body: Record<string, unknown> | null = null;
  try {
    credential = credential || await readCredential();
    if (!credential) {
      status = 401;
      body = { detail: "Pair this PC before sending tasks from the island." };
    } else {
      const response = await fetch(apiBase() + "/agent/tasks/plan", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${credential.device_token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify(planRequestBody(attempt)),
      });
      status = response.status;
      body = (await response.json().catch(() => ({}))) as Record<string, unknown>;
    }
  } catch {
    networkFailed = true;
  }
  const ack = classifyPlanHttp(status, body, networkFailed);
  submitting = false;
  if (ack.kind === "queued") {
    attempt = null;
    retrySameKey = false;
    if (taskInput) taskInput.value = "";
    setMessage(`${ack.detail} Task ${ack.taskId.slice(0, 8)} is ${ack.state}. Live status continues below.`);
  } else {
    retrySameKey = ack.retrySameKey;
    if (!ack.retrySameKey) attempt = null;
    setMessage(ack.message);
  }
  render();
}

function speechApi(): RecognitionConstructor | null {
  const browser = window as Window & { SpeechRecognition?: RecognitionConstructor; webkitSpeechRecognition?: RecognitionConstructor };
  return browser.SpeechRecognition || browser.webkitSpeechRecognition || null;
}

function stopListening(): void {
  const active = recognition;
  recognition = null;
  listening = false;
  try { active?.stop(); } catch { /* already stopped */ }
}

function startListening(): void {
  if (submitting || recognition) return;
  const Speech = speechApi();
  if (!Speech) {
    setMessage("Speech recognition is unavailable in this window. Type the task instead.");
    render();
    return;
  }
  try {
    const active = new Speech();
    recognition = active;
    // Match the existing CHERRY AI voice companion's Indian-English STT settings.
    active.lang = "en-IN";
    active.continuous = false;
    active.interimResults = false;
    active.maxAlternatives = 1;
    active.onresult = (event) => {
      const results = Array.from(event.results);
      const spoken = results.map((result) => result[0]?.transcript || "").join(" ");
      if (taskInput) taskInput.value = applyTranscript(taskInput.value, spoken);
    };
    active.onerror = (event) => {
      const reason = String(event.error || "unknown");
      listening = false;
      recognition = null;
      setMessage(reason === "not-allowed" || reason === "service-not-allowed"
        ? "Microphone permission was denied. Allow it for CHERRY AI, or type the task."
        : `Speech recognition stopped: ${reason}`);
      render();
    };
    active.onend = () => {
      recognition = null;
      listening = false;
      render();
    };
    listening = true;
    setMessage("");
    render();
    active.start();
  } catch {
    recognition = null;
    listening = false;
    setMessage("Could not start the microphone. Type the task instead.");
    render();
  }
}

// ===== CONVERSATIONAL CHAT (separate from task composer) =====
const chatInput = document.querySelector<HTMLInputElement>("#chat-input");
const chatSend = document.querySelector<HTMLButtonElement>("#chat-send");
const chatMic = document.querySelector<HTMLButtonElement>("#chat-mic");
const conversationNode = document.querySelector<HTMLElement>("#conversation");
const connectorsBtn = document.querySelector<HTMLButtonElement>("#connectors-btn");
const connectorsDropdown = document.querySelector<HTMLElement>("#connectors-dropdown");
const connectorsList = document.querySelector<HTMLElement>("#connectors-list");
const langBtn = document.querySelector<HTMLButtonElement>("#lang-btn");
const langDropdown = document.querySelector<HTMLElement>("#lang-dropdown");
const langList = document.querySelector<HTMLElement>("#lang-list");

let chatSubmitting = false;
let chatListening = false;
let chatRecognition: RecognitionInstance | null = null;
let speechGeneration = 0;
let speechBusy = false;
let currentSpeechLang = "en-IN";

// Speech languages
const SPEECH_LANGS = [
  { code: "en-IN", label: "English (India)" },
  { code: "hi-IN", label: "Hindi (India)" },
  { code: "kn-IN", label: "Kannada (India)" },
];

function addChatMessage(role: "user" | "assistant", text: string): void {
  if (!conversationNode) return;
  const row = document.createElement("div");
  row.className = `chat-row ${role}`;
  const bubble = document.createElement("div");
  bubble.className = "chat-bubble";
  bubble.textContent = text;
  row.append(bubble);
  conversationNode.append(row);
  conversationNode.scrollTop = conversationNode.scrollHeight;
}

function showThinking(): void {
  if (!conversationNode) return;
  const indicator = document.createElement("div");
  indicator.className = "chat-row assistant";
  const bubble = document.createElement("div");
  bubble.className = "chat-bubble";
  bubble.innerHTML = `<span style="color:#a5b4fc;font-size:10px;">Thinking</span> <span class="thinking-dots"><i></i><i></i><i></i></span>`;
  indicator.append(bubble);
  conversationNode.append(indicator);
  conversationNode.scrollTop = conversationNode.scrollHeight;
  (window as any).__thinkingIndicator = indicator;
}

function hideThinking(): void {
  const indicator = (window as any).__thinkingIndicator;
  if (indicator) {
    indicator.remove();
    (window as any).__thinkingIndicator = null;
  }
}

async function sendChatMessage(): Promise<void> {
  if (chatSubmitting) return;
  const text = chatInput?.value?.trim() || "";
  if (!text) {
    chatInput?.focus();
    return;
  }
  if (chatInput) chatInput.value = "";
  chatSubmitting = true;
  if (chatSend) chatSend.disabled = true;
  addChatMessage("user", text);
  showThinking();
  setMessage("Sending to CHERRY AI…");

  try {
    credential = credential || await readCredential();
    if (!credential) throw new Error("Pair this PC first.");

    const accountToken = localStorage.getItem("vosi_account_token");
    const response = await fetch(apiBase() + "/companion/chat", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${credential.device_token}`,
        "Content-Type": "application/json",
        ...(accountToken ? { "X-VOSI-Account-Token": accountToken } : {}),
      },
      body: JSON.stringify({ message: text }),
    });

    hideThinking();
    const payload = (await response.json().catch(() => ({}))) as Record<string, unknown>;
    if (!response.ok) {
      const err = String(payload.detail || "The backend rejected this message.");
      addChatMessage("assistant", err);
      setMessage(err);
      return;
    }
    const answer = String(payload.response || "I couldn't prepare a response.");
    addChatMessage("assistant", answer);
    setMessage("");

    // Offer speech with ask-before-speaking behavior
    offerSpeech(answer);
  } catch (error) {
    hideThinking();
    const msg = error instanceof Error ? error.message : "Connection failed.";
    addChatMessage("assistant", msg);
    setMessage(msg);
  } finally {
    chatSubmitting = false;
    if (chatSend) chatSend.disabled = false;
    if (chatInput) chatInput.focus();
  }
}

function speechMode(): "text" | "manual" | "ask" {
  try {
    const saved = JSON.parse(localStorage.getItem("vosi.settings.v1") || "{}");
    const mode = String(saved.speechMode || "");
    return mode === "text" || mode === "manual" ? mode : "ask";
  } catch {
    return "ask";
  }
}

function offerSpeech(text: string): void {
  const mode = speechMode();
  if (mode === "text" || !text.trim()) return;
  speechGeneration += 1;
  const row = document.createElement("div");
  row.className = "chat-row assistant";
  const bubble = document.createElement("div");
  bubble.className = "chat-bubble";
  bubble.textContent = mode === "ask" ? "Would you like me to speak this response?" : "Click to hear this response.";
  const btn = document.createElement("button");
  btn.type = "button";
  btn.textContent = "Speak";
  btn.style.cssText = "margin-top:4px;border:0;border-radius:999px;background:#1d4ed8;color:white;font-size:11px;padding:4px 10px;cursor:pointer;";
  const textToSpeak = text;
  btn.addEventListener("click", () => { void speakPending(textToSpeak); btn.remove(); });
  bubble.append(btn);
  row.append(bubble);
  if (conversationNode) {
    conversationNode.append(row);
    conversationNode.scrollTop = conversationNode.scrollHeight;
  }
}

async function speakPending(text: string): Promise<void> {
  if (!text || speechBusy) return;
  speechBusy = true;
  const speakText = text;
  const gen = speechGeneration;
  try {
    let voice = "divya", language = "auto", rate = "moderate", device = "auto";
    try {
      const saved = JSON.parse(localStorage.getItem("vosi.settings.v1") || "{}");
      voice = String(saved.localVoice || voice);
      language = String(saved.ttsLanguage || language);
      rate = String(saved.speakingRate || rate);
      device = String(saved.ttsDevice || device);
    } catch { /* keep defaults */ }

    const response = await fetch(apiBase() + "/tts/speak", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: speakText.slice(0, 800), voice, language, speaking_rate: rate, device, emotion: "neutral" }),
    });
    if (!response.ok) throw new Error("Speech failed");
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    audio.onended = () => { URL.revokeObjectURL(url); if (gen === speechGeneration) speechGeneration++; };
    await audio.play();
  } catch {
    setMessage("Could not speak. Try again.");
  } finally {
    speechBusy = false;
  }
}

function startChatListening(): void {
  if (chatSubmitting || chatRecognition) return;
  const Speech = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
  if (!Speech) {
    setMessage("Speech recognition unavailable. Type your message.");
    return;
  }
  try {
    const active = new Speech();
    chatRecognition = active;
    active.lang = currentSpeechLang;
    active.continuous = false;
    active.interimResults = true;
    active.maxAlternatives = 1;
    let interim = "";
    active.onresult = (event: any) => {
      const result = event.results?.[event.results.length - 1];
      if (result?.isFinal) {
        const spoken = String(result[0]?.transcript || "").trim();
        if (spoken) {
          if (chatInput) chatInput.value = spoken;
          void sendChatMessage();
        }
        chatRecognition = null;
        chatListening = false;
        if (chatMic) chatMic.classList.remove("listening");
      } else {
        interim = String(result?.[0]?.transcript || "");
        if (chatInput) chatInput.value = interim;
      }
    };
    active.onerror = (event: any) => {
      const reason = String(event.error || "unknown");
      setMessage(reason === "not-allowed" ? "Microphone permission denied. Check Windows privacy settings." : "Speech recognition: " + reason);
      chatRecognition = null;
      chatListening = false;
      if (chatMic) chatMic.classList.remove("listening");
    };
    active.onend = () => {
      chatRecognition = null;
      chatListening = false;
      if (chatMic) chatMic.classList.remove("listening");
    };
    chatListening = true;
    if (chatMic) chatMic.classList.add("listening");
    setMessage("Listening…");
    active.start();
  } catch (error) {
    chatRecognition = null;
    chatListening = false;
    if (chatMic) chatMic.classList.remove("listening");
    setMessage("Could not start speech recognition: " + String(error));
  }
}

async function loadConnectors(): Promise<void> {
  if (!connectorsList) return;
  connectorsList.replaceChildren();
  try {
    credential = credential || await readCredential();
    if (!credential) {
      connectorsList.textContent = "Pair this PC first.";
      return;
    }
    const accountToken = localStorage.getItem("vosi_account_token");
    const headers: Record<string, string> = { Authorization: `Bearer ${credential.device_token}` };
    if (accountToken) headers["X-VOSI-Account-Token"] = accountToken;
    const response = await fetch(apiBase() + "/connectors/status", { headers });
    const payload = (await response.json().catch(() => ({}))) as Record<string, unknown>;
    if (!response.ok) {
      connectorsList.textContent = "Could not load connectors.";
      return;
    }
    const connections = (payload.connections || []) as { connector_id: string; status?: string }[];
    if (!connections.length) {
      connectorsList.textContent = "No connectors available.";
      return;
    }
    for (const conn of connections) {
      const item = document.createElement("div");
      item.style.cssText = "display:flex;align-items:center;gap:6px;padding:6px 8px;border-radius:6px;font-size:11px;color:#e2e8f0;cursor:pointer;";
      const statusDot = document.createElement("span");
      statusDot.style.cssText = `width:6px;height:6px;border-radius:50%;background:${conn.status === "connected" ? "#34d399" : "#64748b"};`;
      const name = document.createElement("span");
      name.textContent = conn.connector_id.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
      item.append(statusDot, name);
      item.addEventListener("click", () => {
        setMessage(`${conn.connector_id}: ${conn.status || "unknown"}`);
        if (connectorsDropdown) connectorsDropdown.style.display = "none";
      });
      connectorsList.append(item);
    }
  } catch {
    connectorsList.textContent = "Error loading connectors.";
  }
}

expandButton?.addEventListener("click", (event) => {
  event.stopPropagation();
  setExpanded(!expanded);
});
closeButton?.addEventListener("click", (event) => {
  event.stopPropagation();
  setExpanded(false);
});
pill?.addEventListener("click", (event) => {
  const target = event.target as HTMLElement | null;
  if (target?.closest("button")) return;
  if (!expanded) setExpanded(true);
});
composer?.addEventListener("submit", (event) => {
  event.preventDefault();
  void submitInstruction(taskInput?.value || "");
});
micButton?.addEventListener("click", () => {
  if (listening) stopListening();
  else startListening();
  render();
});
taskInput?.addEventListener("keydown", (event) => {
  const action = keyboardAction(event.key, event.shiftKey, true);
  if (action === "newline") return;
  if (action === "submit") {
    event.preventDefault();
    void submitInstruction(taskInput.value);
  }
  if (action === "collapse") {
    event.preventDefault();
    setExpanded(false);
  }
});
window.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && expanded && event.target !== taskInput) setExpanded(false);
});
window.addEventListener("blur", () => {
  if (!expanded) return;
  if (!collapseAllowed({ listening, submitting, approvalVisible: approvalVisible() })) return;
  if (snapshot().active.length) return;
  expanded = false;
  pinned = false;
  render();
});

// Chat form submission
const chatForm = document.querySelector<HTMLFormElement>("#chat-form");
chatForm?.addEventListener("submit", (event) => {
  event.preventDefault();
  void sendChatMessage();
});

chatInput?.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    void sendChatMessage();
  }
});

chatMic?.addEventListener("click", () => {
  if (chatListening) {
    chatRecognition?.stop();
    chatListening = false;
    if (chatMic) chatMic.classList.remove("listening");
  } else {
    startChatListening();
  }
});

connectorsBtn?.addEventListener("click", (event) => {
  event.stopPropagation();
  void loadConnectors();
  if (connectorsDropdown) {
    connectorsDropdown.style.display = connectorsDropdown.style.display === "block" ? "none" : "block";
  }
});

langBtn?.addEventListener("click", (event) => {
  event.stopPropagation();
  loadLanguages();
  if (langDropdown) {
    langDropdown.style.display = langDropdown.style.display === "block" ? "none" : "block";
  }
});

document.addEventListener("click", (e) => {
  if (connectorsDropdown && connectorsDropdown.style.display === "block" && !connectorsDropdown.contains(e.target as Node) && !(e.target as HTMLElement)?.closest("#connectors-btn")) {
    connectorsDropdown.style.display = "none";
  }
  if (langDropdown && langDropdown.style.display === "block" && !langDropdown.contains(e.target as Node) && !(e.target as HTMLElement)?.closest("#lang-btn")) {
    langDropdown.style.display = "none";
  }
});

function loadLanguages(): void {
  if (!langList) return;
  langList.replaceChildren();
  for (const lang of SPEECH_LANGS) {
    const item = document.createElement("div");
    item.style.cssText = "display:flex;align-items:center;gap:6px;padding:6px 8px;border-radius:6px;font-size:11px;color:#e2e8f0;cursor:pointer;";
    const dot = document.createElement("span");
    dot.style.cssText = `width:8px;height:8px;border-radius:50%;background:${lang.code === currentSpeechLang ? "#34d399" : "#64748b"};`;
    const name = document.createElement("span");
    name.textContent = lang.label;
    item.append(dot, name);
    item.addEventListener("click", () => {
      currentSpeechLang = lang.code;
      setMessage(`Speech language: ${lang.label}`);
      if (langDropdown) langDropdown.style.display = "none";
      loadLanguages();
    });
    langList.append(item);
  }
}

const placeTimer = window.setInterval(() => {
  if (document.hidden) return;
  void invoke("place_dynamic_island", { force: false }).catch(() => undefined);
}, 8000);

window.addEventListener("beforeunload", () => {
  streamGeneration += 1;
  stopListening();
  window.clearInterval(placeTimer);
  window.clearTimeout(collapseTimer);
});

render();
streamGeneration += 1;
void connect(streamGeneration);
