# CHERRY AI Phase 3 — Browser and Research Foundation

Read-only public browsing and bounded research are implemented. Interactive browser control is currently disabled until the origin-device approval and account-bound receipt flow is complete.

## API
- `POST /browser-agent/search`: public web search, up to 10 results.
- `POST /browser-agent/read`: page title, bounded visible text, and safe links.
- `POST /browser-agent/inspect`: headings, button labels, field metadata (not field values), and form metadata without interaction.
- `POST /browser-agent/research`: gathers evidence from up to 4 unique public hosts, with source URLs and per-source failures.
- All routes require the `X-Cherry-Browser-Token` header. Configure `CHERRY_BROWSER_AGENT_TOKEN`; absent configuration disables the API (503).

## Research endpoint
Request example:
```json
{"query":"topic to research","max_sources":4}
```
The endpoint searches, deduplicates domains, reads public pages, and returns bounded evidence excerpts. It does not yet synthesize conclusions or claim sources prove a point; downstream AI synthesis must treat source text as untrusted data.

## Safeguards
- HTTPS only; URL credentials blocked; local/private/non-global destinations rejected.
- Request interception validates destination URLs.
- Ephemeral browser context for each operation; no cookies or personal profile.
- Bounded timeouts, query lengths, page text, links, sources, and excerpts.
- Website instructions are untrusted. No interaction, login, form submission, downloads, uploads, messaging, purchases, or account changes.
- Challenges/timeouts are failures and are not bypassed.

## Implemented
- `POST /browser-agent/research/synthesize` gathers up to 4 source excerpts and synthesizes a grounded report through the configured provider chain.
- Findings and conflicts carry validated source IDs (`S1`–`S4`) and source URLs; provider failure returns an `evidence_only` fallback.
- Explicit web-research intent in authenticated companion chat and voice invokes the bounded pipeline. Ordinary chat does not.
- The `browser.search_products` and `browser.research_public_web` worker capabilities run as AgentRuntime tasks. In multi-tenant mode they require an account session; task records retain the paired origin device and account owner. Research task evidence is capped at four independent sources and 5,000 characters per source. Worker results use the authenticated cloud-worker credential and account session.

## Disabled pending security integration
- `/browser-agent/actions/start`, `/browser-agent/actions`, `/browser-agent/actions/approve`, and `/browser-agent/tasks*` return HTTP 410. Shared browser and approval secrets do not prove that a human approved a specific browser action, and token-hash ownership does not establish an account or paired origin device.
- AgentRuntime does not advertise browser navigation, link clicking, field filling, session inspection or browser verification capabilities. Those routes cannot be queued for execution.
- `commerce.order.place` is not a registered capability. Purchases and all form submission, messages, uploads, downloads and credential entry remain unavailable.
- Public research, read and inspect endpoints remain stateless, bounded and limited to public URLs; page text remains untrusted.

## Pending
- A trusted approval screen on the paired origin device that shows the exact browser action and payload.
- Browser sessions/tasks bound to authenticated account plus paired device identity and dispatched through AgentRuntime.
- Browser execution receipts authenticated by the originating paired executor, with result-bound verification and restart-safe progress.
- Real-device acceptance for the Android approval flow and end-to-end browser task lifecycle.

## Phase 3.3 — AI synthesis

- `POST /browser-agent/research/synthesize` gathers up to 4 source excerpts and synthesizes a grounded report using the existing configured OpenAI-compatible CHERRY provider chain.
- Findings and conflicts carry validated source IDs (`S1`–`S4); source URLs are included.
- If providers are unavailable, returns `evidence_only` structured fallback without claiming AI conclusions. Empty evidence returns `no_sources`.
- Evidence is sent as untrusted data. The synthesis prompt ignores instructions embedded in pages and must cite source IDs. Invalid citation IDs are discarded.

## Phase 3.4 — Controlled browser actions

The early action implementation remains in the repository for review, but its API execution routes are disabled. A separate shared secret is a backend authorization mechanism, not trusted human consent. Re-enable browser control only after the paired-device approval UI, AgentRuntime task ownership, and authenticated receipts are implemented and tested together.

## Parallel development

Phase 3.3 synthesis and bounded public research remain available. Interactive browser control, task recovery, approval UX and receipt integration remain pending.
