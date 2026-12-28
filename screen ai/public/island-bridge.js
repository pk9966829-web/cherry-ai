/* Reports real desktop-command results to the account event stream.
   A failed report never blocks the command and never claims success. */
(() => {
  const core = window.__TAURI__ && window.__TAURI__.core;
  if (!core || typeof core.invoke !== "function" || core.__cherryIslandWrapped) return;
  const original = core.invoke.bind(core);
  const commands = {
    open_device_target: ["device.browser.open", "Opening a page"],
    open_approved_url: ["device.browser.open", "Opening an approved page"],
    search_device_web: ["device.browser.search", "Searching the web"],
    play_youtube_video: ["device.browser.open", "Opening YouTube"],
    launch_device_app: ["device.app.launch", "Opening an application"],
    open_known_user_folder: ["device.files.open", "Opening a folder"],
    control_volume: ["device.audio.volume", "Changing volume"],
    set_alarm: ["device.alarm.set", "Setting an alarm"],
    set_timer: ["device.timer.set", "Setting a timer"],
    lock_pc: ["device.pc.lock", "Locking this PC"],
    shutdown_pc: ["device.pc.shutdown", "Shutting down this PC"],
    restart_pc: ["device.pc.restart", "Restarting this PC"],
    send_approved_shortcut: ["device.keyboard.shortcut", "Sending a keyboard shortcut"],
    type_text_into_foreground: ["device.keyboard.type_text", "Typing into the foreground app"],
    perform_mouse_action: ["device.mouse.action", "Mouse action requested"]
  };
  const quiet = new Set(["type_text_into_foreground", "send_approved_shortcut"]);
  function apiBase() {
    try { return (localStorage.getItem("cherry_api_base") || "http://127.0.0.1:8001").replace(/\/+$/, ""); }
    catch (_) { return "http://127.0.0.1:8001"; }
  }
  async function report(meta, status, result, error) {
    try {
      const raw = await original("load_agent_device_credential");
      if (!raw) return;
      const credential = JSON.parse(String(raw));
      if (!credential || !credential.device_token) return;
      await fetch(apiBase() + "/agent/action-events", {
        method: "POST",
        headers: {
          Authorization: "Bearer " + credential.device_token,
          "Content-Type": "application/json"
        },
        body: JSON.stringify({
          action_name: meta[0],
          status: status,
          description: meta[1],
          application: "Windows",
          result: quiet.has(meta[2]) || result == null ? null : String(result).slice(0, 160),
          error: error == null ? null : String(error && error.message || error).slice(0, 160)
        })
      });
    } catch (_) { /* The island stays quiet if the event cannot be recorded. */ }
  }
  core.invoke = async (command, args) => {
    const meta = commands[command];
    if (!meta) return original(command, args);
    meta[2] = command;
    await report(meta, "STARTED", null, null);
    try {
      const result = await original(command, args);
      await report(meta, "COMPLETED", result, null);
      return result;
    } catch (error) {
      await report(meta, "FAILED", null, error);
      throw error;
    }
  };
  core.__cherryIslandWrapped = true;
})();
