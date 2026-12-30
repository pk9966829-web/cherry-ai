import type { IslandEvent, IslandSnapshot } from "./state.ts";

/** Visual states the island is allowed to show. Progress is never invented here. */
export type IslandMode =
  | "READY"
  | "EXPANDED"
  | "LISTENING"
  | "THINKING"
  | "WORKING"
  | "APPROVAL_REQUIRED"
  | "PAUSED"
  | "SUCCESS"
  | "ERROR"
  | "CANCELLED";

export type SubmissionAttempt = {
  text: string;
  key: string;
};

export type PlanAck =
  | {
      kind: "queued";
      taskId: string;
      goal: string;
      state: string;
      detail: string;
      retrySameKey: false;
    }
  | {
      kind: "rejected";
      message: string;
      retrySameKey: boolean;
    };

const KEY_RE = /^island-[a-f0-9]{32}$/;

export function normalizeInstruction(text: string): string {
  return text.replace(/\r\n/g, "\n").trim();
}

export function createAttempt(
  text: string,
  nonce: string,
  busy: SubmissionAttempt | null,
): { ok: true; attempt: SubmissionAttempt } | { ok: false; reason: "empty" | "duplicate" | "invalid" } {
  if (busy) return { ok: false, reason: "duplicate" };
  const normalized = normalizeInstruction(text);
  if (!normalized) return { ok: false, reason: "empty" };
  if (normalized.length > 2000) return { ok: false, reason: "invalid" };
  if (!/^[a-f0-9]{32}$/.test(nonce)) return { ok: false, reason: "invalid" };
  const key = `island-${nonce}`;
  if (!KEY_RE.test(key)) return { ok: false, reason: "invalid" };
  return { ok: true, attempt: { text: normalized, key } };
}

export function keyboardAction(
  key: string,
  shift: boolean,
  targetIsInput: boolean,
): "submit" | "newline" | "collapse" | "none" {
  if (key === "Enter" && targetIsInput && shift) return "newline";
  if (key === "Enter" && targetIsInput) return "submit";
  if (key === "Escape") return "collapse";
  return "none";
}

export function applyTranscript(current: string, spoken: string): string {
  const text = spoken.replace(/\s+/g, " ").trim();
  return text || current;
}

export function collapseAllowed(input: {
  listening: boolean;
  submitting: boolean;
  approvalVisible: boolean;
}): boolean {
  return !input.listening && !input.submitting && !input.approvalVisible;
}

export function taskControls(event: Pick<IslandEvent, "status" | "task_id" | "step_id" | "source" | "resumable">): string[] {
  const controls: string[] = [];
  const done = event.status === "COMPLETED" || event.status === "FAILED" || event.status === "CANCELLED" || event.status === "REJECTED";
  if (!done && event.task_id && event.source === "ledger") {
    controls.push("pause", "cancel");
  }
  if ((event.status === "PAUSED" || event.status === "PAUSE_REQUESTED" || event.resumable) && event.task_id) {
    controls.push("resume");
  }
  if (event.status === "APPROVAL_REQUIRED" && event.source === "ledger" && event.task_id && event.step_id) {
    controls.push("approve", "reject");
  }
  if (done) controls.push("dismiss");
  return controls;
}

export function visibleMode(input: {
  expanded: boolean;
  listening: boolean;
  submitting: boolean;
  linkReady: boolean;
  snapshot: IslandSnapshot;
}): IslandMode {
  if (input.listening) return "LISTENING";
  if (input.submitting) return "THINKING";
  const visual = input.snapshot.visual;
  if (visual === "APPROVAL_REQUIRED") return "APPROVAL_REQUIRED";
  if (visual === "ERROR") return "ERROR";
  if (visual === "SUCCESS") return "SUCCESS";
  if (visual === "CANCELLED") return "CANCELLED";
  if (input.snapshot.primary?.status === "PAUSED" || input.snapshot.primary?.status === "PAUSE_REQUESTED") return "PAUSED";
  if (visual === "THINKING" || visual === "PLANNING") return "THINKING";
  if (visual !== "IDLE" && input.snapshot.primary) return "WORKING";
  if (input.expanded) return "EXPANDED";
  return input.linkReady ? "READY" : "READY";
}

/** Map a real /agent/tasks/plan response. Never reports success from a mere HTTP 200. */
export function classifyPlanHttp(
  status: number,
  body: Record<string, unknown> | null,
  networkFailed: boolean,
): PlanAck {
  if (networkFailed) {
    return {
      kind: "rejected",
      message: "CHERRY AI backend is offline. Nothing was submitted.",
      retrySameKey: true,
    };
  }
  const detail = typeof body?.detail === "string" ? body.detail : "";
  if (status === 401) {
    return { kind: "rejected", message: detail || "This PC needs to be paired again.", retrySameKey: false };
  }
  if (status === 403) {
    return { kind: "rejected", message: detail || "This PC is not allowed to create tasks.", retrySameKey: false };
  }
  if (status === 422 || status === 404) {
    return { kind: "rejected", message: detail || "CHERRY AI did not accept that instruction.", retrySameKey: false };
  }
  if (status >= 500 || status === 0) {
    return {
      kind: "rejected",
      message: detail || "CHERRY AI backend is unavailable. The same instruction can be retried.",
      retrySameKey: true,
    };
  }
  const task = body?.task;
  if (status === 200 && body?.success === true && task && typeof task === "object") {
    const record = task as Record<string, unknown>;
    const taskId = typeof record.task_id === "string" ? record.task_id : "";
    const goal = typeof record.goal === "string" ? record.goal : "";
    const state = typeof record.state === "string" ? record.state : "";
    if (!taskId || !state) {
      return { kind: "rejected", message: "CHERRY AI did not return a task identity.", retrySameKey: false };
    }
    return {
      kind: "queued",
      taskId,
      goal,
      state,
      detail: acknowledgementDetail(state, goal),
      retrySameKey: false,
    };
  }
  return {
    kind: "rejected",
    message: detail || "CHERRY AI did not acknowledge the task.",
    retrySameKey: status >= 500,
  };
}

export function acknowledgementDetail(state: string, goal: string): string {
  const summary = goal.trim();
  if (state === "completed") return summary ? `Completed: ${summary}` : "Completed.";
  if (state === "failed") return summary ? `Failed: ${summary}` : "The task failed.";
  if (state === "cancelled") return summary ? `Cancelled: ${summary}` : "The task was cancelled.";
  if (state === "awaiting_approval") return summary ? `Approval required: ${summary}` : "Approval required.";
  if (state === "paused") return summary ? `Paused: ${summary}` : "Paused.";
  if (state === "running" || state === "in_progress") return summary ? `Working: ${summary}` : "Working.";
  return summary ? `Accepted: ${summary}` : "Task accepted. Waiting for the next step.";
}

export function planRequestBody(attempt: SubmissionAttempt): { request: string; idempotency_key: string } {
  return { request: attempt.text, idempotency_key: attempt.key };
}
