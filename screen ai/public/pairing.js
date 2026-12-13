(() => {
    "use strict";
    const trigger = document.getElementById("phone-pair-generate");
    const panel = document.getElementById("phone-pair-code-wrap");
    const statusNode = document.getElementById("phone-pair-status");
    const panelStatus = document.getElementById("pair-panel-status");
    const expiryNode = document.getElementById("phone-pair-expiry");
    const qrNode = document.getElementById("phone-pair-qr");
    const authArea = document.getElementById("pair-auth-area");
    const accountArea = document.getElementById("pair-account-ready");
    const qrArea = document.getElementById("pair-qr-area");
    const modeNode = document.getElementById("pair-auth-mode");
    const emailNode = document.getElementById("pair-auth-email");
    const passwordNode = document.getElementById("pair-auth-password");
    const codeNode = document.getElementById("pair-auth-code");
    const authStatus = document.getElementById("pair-auth-status");
    const authButton = document.getElementById("pair-auth-submit");
    const qrButton = document.getElementById("pair-qr-create");
    const codeButton = document.getElementById("pair-code-create");
    const codeArea = document.getElementById("pair-code-area");
    const codeValue = document.getElementById("pair-code-value");
    const codeExpiry = document.getElementById("pair-code-expiry");
    const requestsList = document.getElementById("pair-requests-list");
    const requestsArea = document.getElementById("pair-requests-area");
    const qrAlternative = document.getElementById("pair-qr-alternative");
    let requestRefreshBusy = false;
    const backendInput = document.getElementById("pair-backend-url");
    let currentRequestId = null;
    let countdownTimer = null;
    let pollingTimer = null;
    let expiresAt = 0;

    if (!trigger || !panel) return;
    if (backendInput) backendInput.value = API_BASE;

    function session() {
        return {
            token: sessionStorage.getItem("cherry_pairing_session") || "",
            email: sessionStorage.getItem("cherry_pairing_email") || ""
        };
    }

    function setStatus(message) {
        if (statusNode) statusNode.textContent = message;
        if (panelStatus) panelStatus.textContent = message;
    }

    function renderAccount() {
        const current = session();
        const signedIn = Boolean(current.token);
        if (authArea) authArea.classList.toggle("hidden", signedIn);
        if (accountArea) accountArea.classList.toggle("hidden", !signedIn);
        if (requestsArea) requestsArea.classList.toggle("hidden", !signedIn);
        const label = document.getElementById("pair-account-email");
        if (label) label.textContent = current.email;
        if (signedIn) setStatus("Signed in. Generate a six-digit code to connect a device; QR is available as an alternative.");
    }

    async function api(path, method, body, needsAuth) {
        const headers = { "Accept": "application/json", "Content-Type": "application/json" };
        if (needsAuth) {
            const token = session().token;
            if (!token) throw new Error("Sign in to your CHERRY AI account first.");
            headers.Authorization = "Bearer " + token;
        }
        const response = await fetch(API_BASE + path, {
            method: method,
            headers: headers,
            body: body ? JSON.stringify(body) : undefined,
            cache: "no-store"
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.detail || "CHERRY AI request failed (HTTP " + response.status + ").");
        return data;
    }

    document.getElementById("pair-backend-save")?.addEventListener("click", () => {
        const value = (backendInput?.value || "").trim().replace(/\/+$/, "");
        try {
            const parsed = new URL(value);
            if (parsed.protocol !== "https:" && parsed.protocol !== "http:") throw new Error();
            const previous = API_BASE;
            API_BASE = value;
            localStorage.setItem("cherry_api_base", value);
            if (previous !== value) {
                sessionStorage.removeItem("cherry_pairing_session");
                sessionStorage.removeItem("cherry_pairing_email");
                stopTimers();
                if (codeArea) codeArea.classList.add("hidden");
                if (qrArea) qrArea.classList.add("hidden");
                if (codeValue) codeValue.textContent = "------";
                if (requestsList) requestsList.replaceChildren();
                renderAccount();
            }
            setStatus("Backend URL saved. Sign in to the selected backend.");
        } catch (_) {
            setStatus("Enter a valid backend URL beginning with http:// or https://.");
        }
    });

    modeNode?.addEventListener("change", () => {
        const mode = modeNode.value;
        if (passwordNode) passwordNode.classList.toggle("hidden", mode === "Verify email");
        if (codeNode) codeNode.classList.toggle("hidden", mode !== "Verify email");
        if (authButton) authButton.textContent = mode;
        if (passwordNode) passwordNode.autocomplete = mode === "Create account" ? "new-password" : "current-password";
    });

    authButton?.addEventListener("click", async () => {
        const mode = modeNode?.value || "Sign in";
        const email = (emailNode?.value || "").trim();
        const password = passwordNode?.value || "";
        const code = (codeNode?.value || "").trim();
        authButton.disabled = true;
        if (authStatus) authStatus.textContent = "Connecting securely…";
        try {
            let data;
            if (mode === "Create account") {
                data = await api("/identity/register", "POST", { email: email, password: password }, false);
                if (modeNode) modeNode.value = "Verify email";
                modeNode?.dispatchEvent(new Event("change"));
            } else if (mode === "Verify email") {
                data = await api("/identity/verify-email", "POST", { email: email, code: code }, false);
                if (modeNode) modeNode.value = "Sign in";
                modeNode?.dispatchEvent(new Event("change"));
            } else {
                data = await api("/identity/login", "POST", { email: email, password: password }, false);
                if (!data.access_token) throw new Error("The backend did not return an account session.");
                sessionStorage.setItem("cherry_pairing_session", data.access_token);
                sessionStorage.setItem("cherry_pairing_email", data.account?.email || email);
                renderAccount();
            }
            if (authStatus) authStatus.textContent = data.message || "Request completed.";
        } catch (error) {
            if (authStatus) authStatus.textContent = String(error.message || error);
        } finally {
            authButton.disabled = false;
        }
    });

    document.getElementById("pair-auth-logout")?.addEventListener("click", async () => {
        try {
            if (session().token) await api("/identity/logout", "POST", {}, true);
        } catch (_) {}
        sessionStorage.removeItem("cherry_pairing_session");
        sessionStorage.removeItem("cherry_pairing_email");
        stopTimers();
        if (qrArea) qrArea.classList.add("hidden");
        if (codeArea) codeArea.classList.add("hidden");
        if (codeValue) codeValue.textContent = "------";
        if (requestsList) requestsList.replaceChildren();
        renderAccount();
    });

    function stopTimers() {
        if (countdownTimer) clearInterval(countdownTimer);
        if (pollingTimer) clearInterval(pollingTimer);
        countdownTimer = null;
        pollingTimer = null;
    }

    async function createQr() {
        if (!session().token) {
            renderAccount();
            return;
        }
        if (qrButton) {
            qrButton.disabled = true;
            qrButton.textContent = "Generating…";
        }
        stopTimers();
        currentRequestId = null;
        if (qrNode) qrNode.innerHTML = "";
        if (qrArea) qrArea.classList.add("hidden");
        if (codeArea) codeArea.classList.add("hidden");
        try {
            const apiUrl = new URL(API_BASE);
            const host = apiUrl.hostname;
            const privateLan = host.startsWith("192.168.") || host.startsWith("10.") ||
                /^172\.(1[6-9]|2[0-9]|3[01])\./.test(host);
            if (apiUrl.protocol !== "https:" && !privateLan) {
                throw new Error("Use a public HTTPS API URL, or your computer's private LAN IP for local Wi-Fi testing. Do not use 127.0.0.1 or public HTTP.");
            }
            const data = await api("/identity/pairing/requests", "POST", { label: "Android phone" }, true);
            if (!data.request_id || !data.qr_payload) throw new Error("The backend returned an incomplete QR pairing request.");
            if (typeof QRCode === "undefined") throw new Error("QR display library did not load. Refresh this page and try again.");
            new QRCode(qrNode, {
                text: JSON.stringify(data.qr_payload),
                width: 280,
                height: 280,
                colorDark: "#07111d",
                colorLight: "#ffffff",
                correctLevel: QRCode.CorrectLevel.M
            });
            currentRequestId = data.request_id;
            expiresAt = Date.now() + 120000;
            if (qrArea) qrArea.classList.remove("hidden");
            setStatus("Scan this QR code in CHERRY AI on Android. An approval email is sent after scanning.");
            const updateCountdown = () => {
                const remaining = Math.max(0, Math.ceil((expiresAt - Date.now()) / 1000));
                if (expiryNode) expiryNode.textContent = "QR expires in " + Math.floor(remaining / 60) + ":" + String(remaining % 60).padStart(2, "0");
                if (remaining === 0 && countdownTimer) {
                    clearInterval(countdownTimer);
                    countdownTimer = null;
                }
            };
            updateCountdown();
            countdownTimer = setInterval(updateCountdown, 500);
            pollingTimer = setInterval(async () => {
                if (!currentRequestId) return;
                try {
                    await refreshPairingRequests();
                    const result = await api("/identity/pairing/requests/" + encodeURIComponent(currentRequestId), "GET", null, true);
                    if (result.state === "exchanged") {
                        setStatus("Connected! Your Android phone is now linked to this account.");
                        stopTimers();
                        currentRequestId = null;
                    } else if (result.state === "pending_approval") {
                        setStatus("Phone scanned. Check your email and explicitly approve the connection.");
                    } else if (result.state === "approved" || result.state === "exchanging") {
                        setStatus("Approved. CHERRY AI is finishing the secure phone connection…");
                    } else if (result.state === "denied" || result.state === "expired" || result.state === "email_failed") {
                        setStatus(result.state === "denied" ? "The connection was denied. No device was linked." : "This QR or approval request expired. Generate a new QR code.");
                        stopTimers();
                        currentRequestId = null;
                    }
                } catch (error) {
                    setStatus(String(error.message || error));
                    stopTimers();
                }
            }, 2000);
        } catch (error) {
            setStatus(String(error.message || error));
        } finally {
            if (qrButton) {
                qrButton.disabled = false;
                qrButton.textContent = "Generate new 2-minute QR";
            }
        }
    }


    async function refreshPairingRequests() {
        if (!session().token || requestRefreshBusy || !requestsList) return;
        requestRefreshBusy = true;
        try {
            const data = await api("/identity/pairing/requests", "GET", null, true);
            requestsList.replaceChildren();
            const requests = Array.isArray(data.requests) ? data.requests : [];
            if (!requests.length) {
                const empty = document.createElement("p");
                empty.className = "text-xs text-slate-500";
                empty.textContent = "No recent connection requests.";
                requestsList.appendChild(empty);
            } else {
            for (const item of requests) {
                const card = document.createElement("div");
                card.className = "rounded-lg border border-white/10 bg-white/[0.03] p-3";
                const heading = document.createElement("div");
                heading.className = "flex flex-wrap items-center justify-between gap-2";
                const name = document.createElement("strong");
                name.className = "text-sm text-white";
                name.textContent = item.device_name || "Android device";
                const state = document.createElement("span");
                state.className = "rounded-full bg-white/10 px-2 py-1 text-[10px] font-semibold uppercase tracking-wide text-cyan-200";
                state.textContent = String(item.state || "unknown").replaceAll("_", " ");
                heading.append(name, state);
                const detail = document.createElement("p");
                detail.className = "mt-1 text-[10px] text-slate-400";
                detail.textContent = (item.method === "code" ? "Six-digit code" : "QR code") + " · " + (item.created_at || "");
                card.append(heading, detail);
                if (item.state === "pending_approval" && item.method === "code") {
                    const actions = document.createElement("div");
                    actions.className = "mt-3 flex gap-2";
                    for (const decision of ["approve", "deny"]) {
                        const button = document.createElement("button");
                        button.type = "button";
                        button.className = decision === "approve"
                            ? "flex-1 rounded-lg bg-emerald-600 px-3 py-2 text-xs font-bold text-white"
                            : "flex-1 rounded-lg border border-rose-400/30 px-3 py-2 text-xs font-bold text-rose-200";
                        button.textContent = decision === "approve" ? "Accept device" : "Decline";
                        button.addEventListener("click", async () => {
                            button.disabled = true;
                            try {
                                await api("/identity/pairing/requests/" + encodeURIComponent(item.request_id) + "/decision",
                                    "POST", { decision }, true);
                                await refreshPairingRequests();
                                setStatus(decision === "approve"
                                    ? "Approved " + (item.device_name || "device") + ". The phone is completing its secure connection."
                                    : "Request declined. No device was connected.");
                            } catch (error) {
                                button.disabled = false;
                                setStatus(String(error.message || error));
                            }
                        });
                        actions.appendChild(button);
                    }
                    card.appendChild(actions);
                } else if (item.state === "exchanged") {
                    const connected = document.createElement("p");
                    connected.className = "mt-2 text-xs text-emerald-300";
                    connected.textContent = "Paired successfully · current access is shown under Linked devices.";
                    card.appendChild(connected);
                } else if (item.state === "pending_code") {
                    const waiting = document.createElement("p");
                    waiting.className = "mt-2 text-xs text-slate-400";
                    waiting.textContent = "Waiting for the device to enter the code.";
                    card.appendChild(waiting);
                } else if (item.state === "approved") {
                    const waiting = document.createElement("p");
                    waiting.className = "mt-2 text-xs text-cyan-200";
                    waiting.textContent = "Accepted. Waiting for the device to finish connecting.";
                    card.appendChild(waiting);
                }
                requestsList.appendChild(card);
            }
            }
            const linkedData = await api("/identity/devices", "GET", null, true);
            const linkedDevices = Array.isArray(linkedData.devices) ? linkedData.devices : [];
            const linkedHeading = document.createElement("div");
            linkedHeading.className = "border-t border-white/10 pt-3 text-xs font-bold uppercase tracking-widest text-slate-300";
            linkedHeading.textContent = "Linked devices";
            requestsList.appendChild(linkedHeading);
            if (!linkedDevices.length) {
                const none = document.createElement("p");
                none.className = "text-xs text-slate-500";
                none.textContent = "No active devices are linked to this account yet.";
                requestsList.appendChild(none);
            }
            for (const device of linkedDevices) {
                const card = document.createElement("div");
                card.className = "flex flex-wrap items-center justify-between gap-3 rounded-lg border border-emerald-400/20 bg-emerald-400/[0.04] p-3";
                const details = document.createElement("div");
                const name = document.createElement("strong");
                name.className = "block text-sm text-white";
                name.textContent = device.label || "CHERRY AI device";
                const meta = document.createElement("span");
                meta.className = "mt-1 block text-[10px] text-slate-400";
                meta.textContent = (device.platform || "device") + " · " + (device.status || "linked");
                details.append(name, meta);
                const revoke = document.createElement("button");
                revoke.type = "button";
                revoke.className = "rounded-lg border border-rose-400/30 px-3 py-2 text-xs font-semibold text-rose-200";
                revoke.textContent = "Revoke";
                revoke.addEventListener("click", async () => {
                    if (!window.confirm("Revoke access for " + (device.label || "this device") + "? The device will need to pair again.")) return;
                    revoke.disabled = true;
                    try {
                        await api("/identity/devices/" + encodeURIComponent(device.device_id), "DELETE", null, true);
                        setStatus("Device access revoked. It must pair again to reconnect.");
                    } catch (error) {
                        setStatus(String(error.message || error));
                        revoke.disabled = false;
                    }
                });
                card.append(details, revoke);
                requestsList.appendChild(card);
            }
        } catch (error) {
            const note = document.createElement("p");
            note.className = "text-xs text-rose-300";
            note.textContent = String(error.message || error);
            requestsList.replaceChildren(note);
        } finally {
            requestRefreshBusy = false;
        }
    }

    async function createCode() {
        if (!session().token) {
            renderAccount();
            return;
        }
        if (codeButton) {
            codeButton.disabled = true;
            codeButton.textContent = "Generating secure code…";
        }
        stopTimers();
        if (qrArea) qrArea.classList.add("hidden");
        if (codeArea) codeArea.classList.add("hidden");
        try {
            const apiUrl = new URL(API_BASE);
            const host = apiUrl.hostname;
            const privateLan = host.startsWith("192.168.") || host.startsWith("10.") ||
                /^172\.(1[6-9]|2[0-9]|3[01])\./.test(host);
            if (apiUrl.protocol !== "https:" && !privateLan) {
                throw new Error("Use a public HTTPS API URL, or your computer's private LAN IP for local Wi-Fi testing. Do not use public HTTP.");
            }
            const data = await api("/identity/pairing/code-requests", "POST", { label: "Android phone" }, true);
            if (!data.request_id || !/^\d{6}$/.test(data.code || "")) {
                throw new Error("The backend returned an invalid pairing code response.");
            }
            if (codeValue) codeValue.textContent = data.code;
            if (codeArea) codeArea.classList.remove("hidden");
            const expiresAt = Date.now() + Math.max(1, Number(data.expires_in_seconds) || 300) * 1000;
            const updateCountdown = () => {
                const remaining = Math.max(0, Math.ceil((expiresAt - Date.now()) / 1000));
                if (codeExpiry) codeExpiry.textContent = remaining
                    ? "Code expires in " + Math.floor(remaining / 60) + ":" + String(remaining % 60).padStart(2, "0")
                    : "Code expired. Generate a new code.";
                if (!remaining && countdownTimer) {
                    clearInterval(countdownTimer);
                    countdownTimer = null;
                }
            };
            updateCountdown();
            countdownTimer = setInterval(updateCountdown, 500);
            setStatus("Code created. Enter it on the Android device; its name will appear here for your approval.");
            await refreshPairingRequests();
            pollingTimer = setInterval(refreshPairingRequests, 2000);
        } catch (error) {
            setStatus(String(error.message || error));
        } finally {
            if (codeButton) {
                codeButton.disabled = false;
                codeButton.textContent = "Generate new six-digit code";
            }
        }
    }

    codeButton?.addEventListener("click", createCode);
    document.getElementById("pair-qr-toggle")?.addEventListener("click", () => {
        if (!qrAlternative) return;
        qrAlternative.classList.toggle("hidden");
        if (!qrAlternative.classList.contains("hidden")) {
            setStatus("QR pairing is optional. Generate a QR code below to use the existing scan-and-email-approval flow.");
        }
    });

    qrButton?.addEventListener("click", createQr);
    trigger.addEventListener("click", () => {
        const opening = panel.classList.contains("hidden");
        panel.classList.toggle("hidden");
        if (opening) {
            renderAccount();
            if (session().token) {
                void createCode();
                void refreshPairingRequests();
            }
        }
    });
    renderAccount();
})();