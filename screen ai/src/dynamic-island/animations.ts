import registry from "./capability-animations.json";

export type MotionDefinition = {
  motion: string;
  label: string;
  success: string;
  failure: string;
  integrated: boolean;
};

const actions = registry.actions as Record<string, MotionDefinition>;
const fallback = registry.fallback as MotionDefinition;

export function motionFor(actionName: string | null | undefined, status: string): MotionDefinition {
  const entry = (actionName && actions[actionName]) || fallback;
  if (status === "COMPLETED" || status === "APPROVED") return { ...entry, label: entry.success };
  if (status === "FAILED" || status === "REJECTED") return { ...entry, label: entry.failure, motion: entry.integrated ? entry.motion : "fallback" };
  if (status === "CANCELLED" || status === "CANCELLATION_REQUESTED") return { ...entry, motion: "cancel", label: "Cancelled" };
  if (status === "APPROVAL_REQUIRED") return { ...entry, motion: "approval", label: "Needs approval" };
  if (status === "PAUSE_REQUESTED") return { ...entry, motion: "paused", label: "Pause requested" };
  if (status === "PAUSED") return { ...entry, motion: "paused", label: "Paused" };
  if (status === "RESUME_REQUESTED") return { ...entry, motion: entry.motion, label: "Resuming" };
  return entry;
}

export function definedButUnusedMotions(): string[] {
  return [...registry.defined_but_unused];
}
