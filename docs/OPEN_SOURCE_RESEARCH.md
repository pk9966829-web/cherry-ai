# CHERRY AI open-source research notes

**Review date:** 2026-12-18  
**Purpose:** identify patterns that fit Cherry AI's existing Python/FastAPI, SQLite, paired-device, and Playwright architecture without importing a second agent framework wholesale.

## Review scope and limits

This is a source-sampling report, not a claim that every line, branch, issue, dependency, or security advisory in all 18 projects has been audited. GitHub repository metadata was checked for all listed projects. The following implementation files were fetched and read as representative source samples: Browser Use's agent service, Mem0's memory implementation, Aider's base coder, and SWE-agent's agent loop. LangGraph's Pregel package entry point was also sampled; it only re-exports the implementation, so it is not sufficient evidence for a detailed internal design review. Some initially requested paths returned 404 or repository-move responses and are marked for follow-up in the table.

The code change in this branch does not copy upstream source. It connects Cherry AI's existing public research functions to its existing durable, account-scoped worker pipeline.

## Project survey

| Project | Area to learn from | Review result and compatibility decision |
| --- | --- | --- |
| [OpenHands](https://github.com/All-Hands-AI/OpenHands) | Sandboxed coding/computer-use agents | GitHub reported the requested owner path as moved. Canonical repository and license need confirmation before source reuse. No code copied. |
| [Open Interpreter](https://github.com/OpenInterpreter/open-interpreter) | Local computer and code execution | GitHub reported the requested owner path as moved. Canonical repository and license need confirmation before source reuse. No code copied. |
| [OpenClaw](https://github.com/openclaw/openclaw) | Assistant orchestration and tools | MIT in GitHub metadata. Initial candidate source path returned 404, so no implementation claim or code reuse is made. |
| [AutoGPT](https://github.com/Significant-Gravitas/AutoGPT) | Agent workflow platform | GitHub license metadata returned `NOASSERTION`; treat as unresolved until the applicable license file and subproject terms are checked. No code copied. |
| [MetaGPT](https://github.com/FoundationAgents/MetaGPT) | Role-based multi-agent workflows | MIT in repository metadata. No source file was sampled in this pass; follow-up needed before adopting a module. |
| [CrewAI](https://github.com/crewAIInc/crewAI) | Role/task delegation | MIT in repository metadata. No source file was sampled in this pass; follow-up needed before adopting a module. |
| [LangGraph](https://github.com/langchain-ai/langgraph) | Stateful graphs and resumable execution | MIT. Sampled `libs/langgraph/langgraph/pregel/__init__.py`; it re-exports `Pregel` and `NodeBuilder`. Inspect `pregel/main.py` and checkpoint implementations before drawing deeper conclusions. Cherry AI already has SQLite task state, dependencies, retries, checkpoints, and receipts in `backend/agent_runtime.py`. |
| [SuperAGI](https://github.com/TransformerOptimus/SuperAGI) | Agent operations/dashboard | MIT. Repository metadata shows its latest push in 2025; source and dependency health were not audited here. No code copied. |
| [Browser Use](https://github.com/browser-use/browser-use) | Browser task loop and session management | MIT. Sampled `browser_use/agent/service.py`. Its service composes a run loop, model, browser, tool set, and history. Cherry AI's cloud worker has a narrower public-read policy and account-scoped leases; importing the general interaction loop would widen authority and add a large dependency surface. |
| [BrowserGym](https://github.com/ServiceNow/BrowserGym) | Browser-agent evaluation environments | GitHub license metadata returned `NOASSERTION`. The requested source path returned 404. Do not copy or add it until the exact license and relevant package path are reviewed. It may be useful later as an isolated test benchmark, not a production browser executor. |
| [SWE-agent](https://github.com/SWE-agent/SWE-agent) | Coding-agent loop, tools, and trajectory | MIT. Sampled `sweagent/agent/agents.py`, which composes configured models, tool handlers, environment, retry loops, and trajectory/result types. This supports keeping coding execution behind an explicit, isolated executor boundary rather than granting the planner a shell. |
| [Aider](https://github.com/Aider-AI/aider) | Repository maps and code editing | Apache-2.0. Sampled `aider/coders/base_coder.py`; the coder coordinates repo context, edits, linting, and commands. Cherry AI has no reviewed sandboxed coding executor in this change, so no code or dependency was added. |
| [Continue](https://github.com/continuedev/continue) | IDE coding agent and model/tool configuration | Apache-2.0 in metadata. Source was not sampled in this pass. Follow-up needed before integrating its protocol or code. |
| [Letta](https://github.com/letta-ai/letta) | Stateful agent memory | Apache-2.0 in metadata. The proposed source path returned 404, so no implementation claim is made. Cherry AI's current account memory is already opt-in and isolated; evaluate retrieval semantics before changing it. |
| [Mem0](https://github.com/mem0ai/mem0) | Persistent memory and retrieval | Apache-2.0. Sampled `mem0/memory/main.py`, which composes storage, vector-store, embedder, LLM, and ranking factories. Cherry AI currently favors its own account-scoped SQLite lifecycle and deletion controls; no vector database or vendor dependency was introduced. |
| [Haystack](https://github.com/deepset-ai/haystack) | Retrieval and pipeline orchestration | Apache-2.0 in metadata. Source was not sampled in this pass. Consider only if Cherry AI needs a measured retrieval pipeline that its current bounded source collector cannot provide. |
| [Composio](https://github.com/ComposioHQ/composio) | Tool integrations and authentication | MIT in metadata; default branch is `next`. The candidate source path returned 404. Cherry AI's connector code already uses explicit OAuth scopes, account ownership, and confirmation; no toolkit code was copied. |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MCP server/client protocol | MIT in metadata. The candidate source path returned 404. No MCP server/client integration is claimed or added in this branch. |

## Findings that affect this change

1. Cherry AI already has the important persistence and trust primitives for a narrow research task: durable task records, account ownership, paired-origin identity, worker leases, retry limits, and receipt retention controls.
2. `backend/browser_agent_core.py` already searches the public web, reads a small number of distinct public HTTPS sources, and treats web text as untrusted evidence. But `backend/cloud_browser_worker.py` previously only dispatched the Flipkart product-search capability.
3. This branch adds `browser.research_public_web` to the same durable worker path with a maximum of four sources and 5,000 evidence characters per source. It remains read-only. It does not implement general browser interaction or a 10–30 source mission.
4. The upstream projects are architectural references, not plug-and-play modules. Their execution models and dependency trees do not automatically fit Cherry AI's paired-device authorization and account isolation.

## Follow-up research needed

- Resolve the current canonical OpenHands and Open Interpreter repositories and inspect their license files.
- Inspect actual source and license text for the projects whose candidate source paths returned 404 or were not sampled.
- Check dependency advisories, supported runtimes, transitive licenses, and subdirectory-specific terms before adding any upstream package.
- Compare task checkpoint/interrupt semantics in LangGraph and role/task dispatch in CrewAI/MetaGPT with Cherry AI's SQLite task graph before considering an orchestration migration.
- Evaluate BrowserGym only in a disposable test environment; never use benchmark pages as a permission substitute.
