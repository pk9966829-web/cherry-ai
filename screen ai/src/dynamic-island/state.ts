export type IslandEvent = {
  event_id: string;
  sequence: number;
  task_id: string | null;
  parent_task_id: string | null;
  step_id: string | null;
  agent_id: string | null;
  action_name: string;
  application: string | null;
  description: string;
  status: string;
  visual_state: string;
  progress: null;
  steps_completed: number | null;
  steps_total: number | null;
  timestamp: string;
  duration: number | null;
  result: string | null;
  error: string | null;
  approval_required: boolean;
  resumable: boolean;
  cancellable: boolean;
  source: string;
};

const ACTIVE = new Set([
  "CREATED",
  "STARTED",
  "IN_PROGRESS",
  "WAITING",
  "APPROVAL_REQUIRED",
  "APPROVED",
  "PAUSE_REQUESTED",
  "PAUSED",
  "RESUME_REQUESTED",
  "CANCELLATION_REQUESTED",
]);

const TERMINAL = new Set(["COMPLETED", "FAILED", "CANCELLED", "REJECTED"]);

export type IslandSnapshot = {
  visual: string;
  title: string;
  detail: string;
  primary: IslandEvent | null;
  otherCount: number;
  history: IslandEvent[];
  active: IslandEvent[];
};

export function isActiveStatus(status: string): boolean {
  return ACTIVE.has(status);
}

export function isTerminalStatus(status: string): boolean {
  return TERMINAL.has(status);
}

export function reduceIsland(events: IslandEvent[]): IslandSnapshot {
  const byId = new Map<string, IslandEvent>();
  for (const event of events) {
    if (!event || typeof event.event_id !== "string") continue;
    byId.set(event.event_id, event);
  }
  const history = [...byId.values()].sort((left, right) => left.sequence - right.sequence).slice(-40);
  const latestByTask = new Map<string, IslandEvent>();
  const looseLatest = new Map<string, IslandEvent>();
  for (const event of history) {
    if (event.task_id) latestByTask.set(event.task_id, event);
    else looseLatest.set(event.action_name, event);
  }
  const activeTasks = [...latestByTask.values()].filter((event) => isActiveStatus(event.status));
  const activeLoose = [...looseLatest.values()].filter((event) => isActiveStatus(event.status));
  const active = [...activeTasks, ...activeLoose];
  const primary = active[active.length - 1] ?? history[history.length - 1] ?? null;
  const observationEnded = Boolean(
    primary
    && primary.action_name === "desktop.observation.session"
    && isTerminalStatus(primary.status)
    && active.length === 0,
  );
  if (!primary || observationEnded) {
    return {
      visual: "IDLE",
      title: "CHERRY AI",
      detail: "Ready",
      primary: null,
      otherCount: 0,
      history: history.slice().reverse(),
      active: [],
    };
  }
  const otherCount = Math.max(0, active.length - 1);
  const visual = !primary
    ? "IDLE"
    : otherCount > 0 && isActiveStatus(primary.status)
      ? "MULTI_AGENT"
      : primary.visual_state || "NOTIFICATION";
  const title = !primary
    ? "CHERRY AI"
    : visual === "LISTENING"
      ? "Listening"
      : visual === "SPEAKING"
        ? "Speaking"
        : visual === "THINKING"
          ? "Thinking"
          : visual === "APPROVAL_REQUIRED"
            ? "Needs approval"
            : visual === "SUCCESS"
              ? "Done"
              : visual === "ERROR"
                ? "Needs attention"
                : visual === "CANCELLED"
                  ? "Cancelled"
                  : visual === "WAITING"
                    ? "Waiting"
                    : visual === "PLANNING"
                      ? "Planning"
                      : visual === "OBSERVING"
                        ? "Observing"
                      : visual === "MULTI_AGENT"
                        ? "Several tasks"
                        : "Working";
  const counts = primary && primary.steps_total
    ? `${primary.steps_completed ?? 0} of ${primary.steps_total} steps`
    : "";
  const detail = primary
    ? [primary.description, counts].filter(Boolean).join(" · ")
    : "Ready";
  return { visual, title, detail, primary, otherCount, history: history.slice().reverse(), active };
}

export type LinkState = "starting" | "connecting" | "ready" | "reconnecting" | "needs-pairing";

export function startupDetail(link: LinkState): string {
  if (link === "ready") return "Ready";
  if (link === "connecting") return "Connecting";
  if (link === "reconnecting") return "Reconnecting";
  if (link === "needs-pairing") return "Pair this PC to show live actions";
  return "Starting";
}
