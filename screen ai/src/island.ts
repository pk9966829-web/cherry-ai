import { motionFor } from "./dynamic-island/animations.ts";
import { reduceIsland, startupDetail, type IslandEvent, type IslandSnapshot, type LinkState } from "./dynamic-island/state.ts";

type Credential = { device_token: string; device_id: string; signing_key_ready?: boolean };
type Approval = { task_id: string; step_id: string; confirmation_digest: string; title?: string; goal?: string };

const root = document.querySelector<HTMLElement>("#island");
const titleNode = document.querySelector<HTMLElement>("#title");
const detailNode = document.querySelector<HTMLElement>("#detail");
const countNode = document.querySelector<HTMLElement>("#count");
const historyNode = document.querySelector<HTMLElement>("#history");
const messageNode = document.querySelector<HTMLElement>("#message");
const controls = document.querySelector<HTMLElement>("#controls");
const expandButton = document.querySelector<HTMLButtonElement>("#expand");

const events: IslandEvent[] = [];
let expanded = false;
let pinned = false;
let credential: Credential | null = null;
let collapseTimer = 0;
let streamGeneration = 0;
let linkState: LinkState = "starting";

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

async function fitWindow(snapshot: IslandSnapshot): Promise<void> {
  const width = expanded ? 420 : 280;
  const height = expanded ? Math.min(520, 168 + snapshot.history.length * 28) : 72;
  try {
    await invoke("set_dynamic_island_size", { width, height });
  } catch {
    /* The window keeps its last size if the desktop shell is not ready. */
  }
}

function render(): void {
  const snapshot = reduceIsland(events);
  const motion = motionFor(snapshot.primary?.action_name, snapshot.primary?.status || "IDLE");
  if (!root || !titleNode || !detailNode || !countNode || !historyNode || !controls) return;
  root.dataset.state = snapshot.visual === "IDLE"
    ? (linkState === "ready" ? "idle" : "connecting")
    : snapshot.visual.toLowerCase();
  root.dataset.motion = snapshot.primary ? motion.motion : "idle";
  root.classList.toggle("expanded", expanded);
  titleNode.textContent = snapshot.primary ? motion.label : "CHERRY AI";
  detailNode.textContent = snapshot.visual === "IDLE" ? startupDetail(linkState) : snapshot.detail;
  countNode.hidden = snapshot.otherCount < 1;
  countNode.textContent = snapshot.otherCount > 0 ? `+${snapshot.otherCount}` : "";
  historyNode.replaceChildren();
  if (expanded) {
    for (const event of snapshot.history.slice(0, 8)) {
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
  paintControls(snapshot);
  void fitWindow(snapshot);
}

function paintControls(snapshot: IslandSnapshot): void {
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
  const tasks = snapshot.active.length ? snapshot.active : snapshot.primary ? [snapshot.primary] : [];
  if (!tasks.length) {
    const idle = document.createElement("p");
    idle.className = "hint";
    idle.textContent = "Actions appear here when CHERRY AI actually runs them. Hiding the Island does not stop them.";
    controls.append(idle);
    return;
  }
  for (const task of tasks) {
    const block = document.createElement("div");
    block.className = "task";
    const heading = document.createElement("p");
    heading.textContent = task.task_id ? `${motionFor(task.action_name, task.status).label} · ${task.task_id.slice(0, 8)}` : motionFor(task.action_name, task.status).label;
    block.append(heading);
    const row = document.createElement("div");
    row.className = "row";
    if (!isDone(task.status) && task.task_id && task.source === "ledger") {
      row.append(button("Pause", () => act("pause", task)));
      row.append(button("Cancel", () => act("cancel", task)));
    }
    if ((task.status === "PAUSED" || task.status === "PAUSE_REQUESTED" || task.resumable) && task.task_id) {
      row.append(button("Resume", () => act("resume", task)));
    }
    if (task.status === "APPROVAL_REQUIRED" && task.source === "ledger" && task.task_id && task.step_id) {
      row.append(button("Approve", () => act("approve", task)));
      row.append(button("Reject", () => act("reject", task)));
    }
    if (isDone(task.status)) {
      row.append(button("Dismiss", () => dismiss(task)));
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

function isDone(status: string): boolean {
  return status === "COMPLETED" || status === "FAILED" || status === "CANCELLED" || status === "REJECTED";
}

function button(label: string, onClick: () => void): HTMLButtonElement {
  const element = document.createElement("button");
  element.type = "button";
  element.textContent = label;
  element.addEventListener("click", (event) => {
    event.stopPropagation();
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
  if (!pinned && event.visual_state !== "IDLE") {
    expanded = true;
    window.clearTimeout(collapseTimer);
    if (event.visual_state === "SUCCESS" || event.visual_state === "ERROR" || event.visual_state === "CANCELLED") {
      collapseTimer = window.setTimeout(() => {
        if (!pinned) {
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
      if (!response.ok) throw new Error("Event stream rejected.");
      linkState = "ready";
      setMessage("");
      render();
      delay = 1000;
      await consume(response, generation);
    } catch {
      linkState = "reconnecting";
      setMessage("Reconnecting to CHERRY AI…");
      render();
    }
    await wait(delay);
    delay = Math.min(delay * 2, 15000);
  }
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

expandButton?.addEventListener("click", () => {
  expanded = !expanded;
  pinned = expanded;
  render();
});

const placeTimer = window.setInterval(() => {
  if (document.hidden) return;
  void invoke("place_dynamic_island", { force: false }).catch(() => undefined);
}, 8000);

window.addEventListener("beforeunload", () => {
  streamGeneration += 1;
  window.clearInterval(placeTimer);
  window.clearTimeout(collapseTimer);
});

render();
streamGeneration += 1;
void connect(streamGeneration);
