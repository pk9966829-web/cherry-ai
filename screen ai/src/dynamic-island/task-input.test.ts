import { reduceIsland, startupDetail, type IslandEvent } from "./state.ts";
import {
  acknowledgementDetail,
  applyTranscript,
  classifyPlanHttp,
  collapseAllowed,
  createAttempt,
  keyboardAction,
  normalizeInstruction,
  planRequestBody,
  taskControls,
  visibleMode,
  type IslandMode,
} from "./composer.ts";

function event(patch: Partial<IslandEvent>): IslandEvent {
  return {
    event_id: "1",
    sequence: 1,
    task_id: "task-1",
    parent_task_id: null,
    step_id: "step-1",
    agent_id: null,
    action_name: "device.app.launch",
    application: "Windows",
    description: "Opening Google Chrome",
    status: "IN_PROGRESS",
    visual_state: "WORKING",
    progress: null,
    steps_completed: null,
    steps_total: null,
    timestamp: "2026-01-01T00:00:00Z",
    duration: null,
    result: null,
    error: null,
    approval_required: false,
    resumable: false,
    cancellable: true,
    source: "ledger",
    ...patch,
  };
}

function assert(condition: unknown, message: string): void {
  if (!condition) throw new Error(message);
}

const nonce = "a".repeat(32);
const empty = createAttempt("   ", nonce, null);
assert(empty.ok === false && empty.reason === "empty", "empty instruction must not submit");

const first = createAttempt("Open VS Code", nonce, null);
assert(first.ok === true, "a real instruction can start");
if (!first.ok) throw new Error("unreachable");
const duplicate = createAttempt("Open VS Code", "b".repeat(32), first.attempt);
assert(duplicate.ok === false && duplicate.reason === "duplicate", "a second submit while one is in flight is blocked");
assert(planRequestBody(first.attempt).idempotency_key === `island-${nonce}`, "idempotency key is stable for the attempt");
assert(planRequestBody(first.attempt).request === "Open VS Code", "request text is trimmed");
assert(normalizeInstruction("  line\r\n ") === "line", "line endings are normalized");

assert(keyboardAction("Enter", false, true) === "submit", "Enter submits");
assert(keyboardAction("Enter", true, true) === "newline", "Shift+Enter inserts a newline");
assert(keyboardAction("Escape", false, true) === "collapse", "Escape asks to collapse");
assert(keyboardAction("a", false, true) === "none", "typing is not a command");

assert(applyTranscript("", "open downloads") === "open downloads", "speech fills an empty input");
assert(applyTranscript("keep me", "   ") === "keep me", "blank speech does not wipe the draft");

assert(collapseAllowed({ listening: true, submitting: false, approvalVisible: false }) === false, "listening blocks collapse");
assert(collapseAllowed({ listening: false, submitting: true, approvalVisible: false }) === false, "submission blocks collapse");
assert(collapseAllowed({ listening: false, submitting: false, approvalVisible: true }) === false, "approval blocks collapse");
assert(collapseAllowed({ listening: false, submitting: false, approvalVisible: false }) === true, "idle expanded island can collapse");

const offline = classifyPlanHttp(0, null, true);
assert(offline.kind === "rejected" && offline.retrySameKey && offline.message.includes("offline"), "backend offline is not success");
const accepted = classifyPlanHttp(200, {
  success: true,
  task: { task_id: "task-9", goal: "Open VS Code", state: "planned" },
}, false);
assert(accepted.kind === "queued" && accepted.detail.startsWith("Accepted:"), "HTTP 200 planned is acceptance, not success");
assert(acknowledgementDetail("completed", "Open VS Code").startsWith("Completed:"), "completion uses the backend state");
assert(acknowledgementDetail("awaiting_approval", "Open Chrome").startsWith("Approval required:"), "approval state is explicit");
const denied = classifyPlanHttp(401, { detail: "Invalid device." }, false);
assert(denied.kind === "rejected" && denied.retrySameKey === false, "auth failure does not retry the same submission blindly");

const working = reduceIsland([event({})]);
const readySnapshot = reduceIsland([]);
assert(visibleMode({
  expanded: false, listening: false, submitting: false, linkReady: true, snapshot: readySnapshot,
}) === "READY", "compact idle island is ready");
assert(visibleMode({
  expanded: true, listening: false, submitting: false, linkReady: true, snapshot: readySnapshot,
}) === "EXPANDED", "click expands the composer");
assert(visibleMode({
  expanded: true, listening: true, submitting: false, linkReady: true, snapshot: readySnapshot,
}) === "LISTENING", "microphone shows listening");
assert(visibleMode({
  expanded: true, listening: false, submitting: true, linkReady: true, snapshot: readySnapshot,
}) === "THINKING", "submit shows thinking until the backend answers");
assert(visibleMode({
  expanded: true, listening: false, submitting: false, linkReady: true, snapshot: working,
}) === "WORKING", "a live ledger event shows working");

const approval = reduceIsland([event({
  status: "APPROVAL_REQUIRED",
  visual_state: "APPROVAL_REQUIRED",
  description: "Approve opening Chrome",
  approval_required: true,
})]);
assert(visibleMode({
  expanded: true, listening: false, submitting: false, linkReady: true, snapshot: approval,
}) === "APPROVAL_REQUIRED", "approval required is visible");
assert(taskControls(approval.primary!).join(",") === "pause,cancel,approve,reject", "approval exposes approve and reject");

const paused = reduceIsland([event({
  status: "PAUSED",
  visual_state: "WAITING",
  resumable: true,
  description: "Paused before the next step",
})]);
assert(visibleMode({
  expanded: false, listening: false, submitting: false, linkReady: true, snapshot: paused,
}) === "PAUSED", "paused state is visible");
assert(taskControls(paused.primary!).includes("resume"), "resume is offered from a checkpointed pause");

const success = reduceIsland([event({
  status: "COMPLETED",
  visual_state: "SUCCESS",
  description: "Chrome is open",
  result: "Chrome is open",
})]);
assert(visibleMode({
  expanded: false, listening: false, submitting: false, linkReady: true, snapshot: success,
}) === "SUCCESS", "completion comes from a completed event");
assert(taskControls(success.primary!).join(",") === "dismiss", "a finished task can be dismissed");

const failed = reduceIsland([event({
  status: "FAILED",
  visual_state: "ERROR",
  description: "Chrome did not open",
  error: "Chrome was not found",
})]);
assert(visibleMode({
  expanded: true, listening: false, submitting: false, linkReady: true, snapshot: failed,
}) === "ERROR", "failure stays an error");
assert(!taskControls(failed.primary!).includes("pause"), "a failed task is not paused");

const cancelled = reduceIsland([event({
  status: "CANCELLED",
  visual_state: "CANCELLED",
  description: "Cancelled before the next step",
})]);
assert((visibleMode({
  expanded: false, listening: false, submitting: false, linkReady: true, snapshot: cancelled,
}) satisfies IslandMode) === "CANCELLED", "cancel is not reported as success");

assert(startupDetail("needs-pairing") !== "Ready", "unpaired island must not look ready");
assert(working.detail.includes("Opening Google Chrome"), "working detail uses the execution description");

console.log("dynamic island task input checks passed");
