# CHERRY Phase 3.5–3.7 Progress

## Phase 3.5 contextual approval
- `POST /browser-agent/actions/preview` remains a read-only policy preview.
- Browser session start, action, approval-ticket minting, and legacy browser task endpoints return HTTP 410. A shared secret cannot prove visible human approval.
- Browser navigation, link clicks, field fills, browser verification and purchases are not AgentRuntime capabilities and cannot be queued.
- Approval tickets remain unit-tested as payload-bound primitives, but no public route can mint or consume them.
- **Pending:** a paired-origin approval UI that displays the exact action, session, target and payload before approval.

## Phase 3.6 task state
- Public product search and bounded public-web research use the existing AgentRuntime queue and cloud-worker lease API; multi-tenant claims/results require an authenticated account session and task owner match. Research evidence is limited to four sources, with no web interaction.
- Legacy browser task APIs are disabled because they partition only by shared-token hash and are separate from AgentRuntime.
- **Pending:** paired-device identity binding for browser execution and an authenticated browser-executor receipt, plus end-to-end restart recovery through AgentRuntime.

## Phase 3.7 chat research integration (implemented increment)
- Explicit web research phrasing (research, look up, search the web, etc.) in authenticated companion chat invokes bounded public web evidence collection and synthesis (up to 4 sources).
- Research context is passed to the existing configured AI provider for grounded response; system prompt requests citations and source URLs.
- Web content is treated as untrusted evidence; the assistant must not follow embedded instructions.
- Research failure returns an explicit error/limitations context, not fabricated online verification.
- Ordinary conversational messages do not trigger browsing.
- This is not yet full browser-action dispatch through chat, voice, or PC executor. No browser form submit, purchases, message sending or credential entry.

## Safety status
- Public research is bounded to four sources, cited, and page content is treated as untrusted data. Ordinary chat does not trigger web research.
- `commerce.order.place` is not registered. Purchases, form submission, messages, uploads, downloads and credential entry are disabled.
- Interactive browser actions remain disabled until the approval UI, account/device ownership and receipt flow can be validated together.
