# CHERRY AI open-source license audit

**Review date:** 2026-12-18  
**Source:** GitHub repository API license metadata for the repository default branch. Metadata is a triage signal, not a legal determination. A `NOASSERTION` or missing value is unresolved, and the applicable `LICENSE`, `NOTICE`, file headers, package metadata, and subproject terms must be inspected before reuse.

## Upstream repositories

| Repository | GitHub SPDX metadata | Reuse status in this change |
| --- | --- | --- |
| [OpenHands](https://github.com/All-Hands-AI/OpenHands) | Unresolved: requested repository path returns a move response | No source copied; resolve canonical URL and inspect license. |
| [Open Interpreter](https://github.com/OpenInterpreter/open-interpreter) | Unresolved: requested repository path returns a move response | No source copied; resolve canonical URL and inspect license. |
| [OpenClaw](https://github.com/openclaw/openclaw) | MIT | No source copied. |
| [AutoGPT](https://github.com/Significant-Gravitas/AutoGPT) | `NOASSERTION` | No source copied; inspect root and relevant subproject terms. |
| [MetaGPT](https://github.com/FoundationAgents/MetaGPT) | MIT | No source copied. |
| [CrewAI](https://github.com/crewAIInc/crewAI) | MIT | No source copied. |
| [LangGraph](https://github.com/langchain-ai/langgraph) | MIT | No source copied. |
| [SuperAGI](https://github.com/TransformerOptimus/SuperAGI) | MIT | No source copied. |
| [Browser Use](https://github.com/browser-use/browser-use) | MIT | No source copied. |
| [BrowserGym](https://github.com/ServiceNow/BrowserGym) | `NOASSERTION` | No source copied; verify package-specific license before any use. |
| [SWE-agent](https://github.com/SWE-agent/SWE-agent) | MIT | No source copied. |
| [Aider](https://github.com/Aider-AI/aider) | Apache-2.0 | No source copied; preserve NOTICE obligations if future reuse occurs. |
| [Continue](https://github.com/continuedev/continue) | Apache-2.0 | No source copied; preserve NOTICE obligations if future reuse occurs. |
| [Letta](https://github.com/letta-ai/letta) | Apache-2.0 | No source copied; preserve NOTICE obligations if future reuse occurs. |
| [Mem0](https://github.com/mem0ai/mem0) | Apache-2.0 | No source copied; preserve NOTICE obligations if future reuse occurs. |
| [Haystack](https://github.com/deepset-ai/haystack) | Apache-2.0 | No source copied; preserve NOTICE obligations if future reuse occurs. |
| [Composio](https://github.com/ComposioHQ/composio) | MIT | No source copied. |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MIT | No source copied. |

## Cherry AI repository

GitHub reports no SPDX license for [`pk9966829-web/cherry-ai`](https://github.com/pk9966829-web/cherry-ai) at the time checked. No upstream code was copied in this change and no new third-party dependency was added. The existing Cherry AI repository license status still needs an owner decision before the project broadly accepts outside contributions or redistributes code.

## Dependency and attribution result

- This change calls Cherry AI's existing `browser_agent_core.research_public_web` implementation from the existing worker process.
- The only copied implementation code is the existing Cherry AI source already in the repository; this change does not import or transplant code from the surveyed projects.
- No new production package, license header, or third-party NOTICE file was introduced.
- GitHub's repository SPDX metadata does not prove that every subdirectory or bundled asset has the same license. Do not treat the table as approval for code reuse.

## Required checks before future reuse

1. Resolve the canonical repository URL and pin an exact commit SHA.
2. Read the license text at that commit, plus relevant file headers, `NOTICE`, and subproject/package licenses.
3. Inspect dependency licenses and known vulnerabilities at the exact versions to be pinned.
4. Record the source path, commit SHA, modifications, attribution, and notice obligations in this file.
5. Keep the added component behind Cherry AI's existing account, device, permission, and audit boundaries.
