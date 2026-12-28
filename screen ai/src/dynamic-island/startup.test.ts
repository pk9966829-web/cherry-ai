import { reduceIsland, startupDetail, type IslandEvent } from "./state.ts";

function event(patch: Partial<IslandEvent>): IslandEvent {
  return {
    event_id: "1",
    sequence: 1,
    task_id: null,
    parent_task_id: null,
    step_id: null,
    agent_id: null,
    action_name: "desktop.observation.session",
    application: "Windows",
    description: "Screen observation started",
    status: "STARTED",
    visual_state: "OBSERVING",
    progress: null,
    steps_completed: null,
    steps_total: null,
    timestamp: "2026-01-01T00:00:00Z",
    duration: null,
    result: null,
    error: null,
    approval_required: false,
    resumable: false,
    cancellable: false,
    source: "desktop",
    ...patch,
  };
}

const started = reduceIsland([event({})]);
if (started.visual !== "OBSERVING") throw new Error(`expected observing, got ${started.visual}`);

const stopped = reduceIsland([
  event({}),
  event({ event_id: "2", sequence: 2, status: "COMPLETED", visual_state: "SUCCESS", description: "Screen observation stopped" }),
]);
if (stopped.visual !== "IDLE" || stopped.detail !== "Ready") throw new Error("stopping observation did not return the island to ready");

const click = reduceIsland([event({
  event_id: "3",
  sequence: 3,
  task_id: "task",
  action_name: "device.mouse.click",
  status: "COMPLETED",
  visual_state: "SUCCESS",
  description: "Click finished",
})]);
if (click.visual !== "SUCCESS") throw new Error("a finished click should still show its result");

if (startupDetail("starting") === "Ready") throw new Error("startup must not claim Ready");
if (startupDetail("ready") !== "Ready") throw new Error("connected island should say Ready");

console.log("dynamic island startup checks passed");
