---
name: managed-agents-quickstart
description: Use when the user wants to create, configure or run a Claude Managed Agent (agent, environment, session, event stream), on the Claude API or Google Cloud.
---

# Claude Managed Agents

Sources: https://platform.claude.com/docs/en/managed-agents/overview, https://platform.claude.com/docs/en/managed-agents/quickstart, and the Claude Models on Google Cloud (Anthropic managed) page.
The API is beta and changes. Before writing code that depends on a detail not covered here (tool names, networking fields, auth, event types, platform differences), fetch the relevant page under https://platform.claude.com/docs/en/managed-agents/ and follow it over this file.

## What it is and when to use it

| | Messages API | Managed Agents |
| --- | --- | --- |
| What | Direct model access | Pre-built agent harness on managed infra |
| Best for | Custom loops, fine control | Long-running, async work |

Pick Managed Agents for: tasks running minutes to hours with many tool calls; secure sandboxes with packages and network; self-hosted sandboxes (compliance, data residency) or the whole service self-hosted; stateful sessions (persistent filesystem and history); cron runs via scheduled deployments; not wanting to build your own loop and tool layer. The harness handles prompt caching and compaction.

Built-in tools: bash, file ops (read, write, edit, glob, grep), web search and fetch (optional domain allow/blocklist), MCP servers.

## Core concepts

| Concept | What it is |
| --- | --- |
| Agent | Model, system prompt, tools, MCP servers, skills. Create once, reference by ID. |
| Environment | Where sessions run: Anthropic cloud sandbox or self-hosted sandbox. |
| Session | One running agent instance doing one task. |
| Events | App <-> agent messages over SSE: user turns, tool results, status. Full history is kept server-side and fetchable. |

Flow: create agent -> create environment -> start session -> send events and stream -> steer with more user events or interrupt.

## Beta access and data handling

- Every request needs beta header `managed-agents-2026-04-01` (SDK adds it automatically). Enabled by default on API accounts.
- Endpoints: `/v1/agents`, `/v1/sessions`, `/v1/environments`.
- MCP tunnels and dreaming are a narrower research preview: request access at https://claude.com/form/claude-managed-agents.
- Platforms (all beta): Claude API, Amazon Bedrock, Claude Platform on AWS, Claude Models on Google Cloud (Anthropic managed). Features differ per platform.
- Supported models include claude-fable-5-2, claude-mythos-5-2, claude-opus-5-5, claude-sonnet-5-5, claude-haiku-5-5 and older ones; check the overview page for the full list.
- Not eligible for ZDR or HIPAA BAA (sessions are stateful; transcripts persist until deleted). Exception: self-hosted Managed Agents under Legacy ZDR. Sessions and uploaded files can be deleted via the API. Tell users this before they put sensitive data in.

## Setup checklist (Claude API)

1. Claude Console account.
2. Authenticate, one of:
   - CLI sign-in (recommended locally): `ant auth login` (browser; pick org, then workspace).
   - API key: `export ANTHROPIC_API_KEY="sk-ant-..."` (keys at https://platform.claude.com/keys/api-keys).
   - CI/servers with an identity provider: Workload Identity Federation.
   - If `ANTHROPIC_API_KEY` is set, it wins over the CLI sign-in.
3. Install `ant`:
   - macOS: `brew install anthropics/tap/ant`
   - Linux/WSL: release tarball from https://github.com/anthropics/anthropic-cli/releases, extract `ant` to /usr/local/bin.
   - Source: `go install github.com/anthropics/anthropic-cli/v2/cmd/ant@latest`, add `$(go env GOPATH)/bin` to PATH.
   - Windows: use WSL, and run code there too.
4. `pip install anthropic`.

## 1. Agent file (coding-assistant.md)

```markdown
---
name: Coding Assistant
model: claude-opus-5-5
tools:
  - type: agent_toolset_20260401
    configs:
      - name: web_search
        enabled: false
      - name: web_fetch
        enabled: false
---

You are a helpful coding assistant. Write clean, well-documented code.
```

`agent_toolset_20260401` = prebuilt tools. Give only the tools the task needs.

## 2. Environment file (environment.yaml)

```yaml
# yaml-language-server: $schema=https://platform.claude.com/schemas/ant/beta/environment.json
name: quickstart-env
config:
  type: cloud
  networking:
    type: limited
    allow_package_managers: true
```

Gotcha: under `limited`, `allowed_hosts` also governs web_search and web_fetch (even though they run outside the sandbox). Empty list = they return nothing. Add hosts if the agent needs the web.

## 3. Apply

```bash
ant apply coding-assistant.md environment.yaml
```

IDs are printed and saved to `claude-lock.json`.

## 4. Session and stream (Python)

```python
import anthropic

client = anthropic.Anthropic()
AGENT_ID = "..."        # from claude-lock.json
ENVIRONMENT_ID = "..."  # from claude-lock.json

session = client.beta.sessions.create(
    agent=AGENT_ID,
    environment_id=ENVIRONMENT_ID,
    title="Quickstart session",
)

with client.beta.sessions.events.stream(session.id) as stream:
    # Send the user message only after the stream is open
    client.beta.sessions.events.send(
        session.id,
        events=[{
            "type": "user.message",
            "content": [{"type": "text", "text": "Create a Python script that generates the first 20 Fibonacci numbers and saves them to fibonacci.txt"}],
        }],
    )
    for event in stream:
        match event.type:
            case "agent.message":
                for block in event.content:
                    if block.type == "text":
                        print(block.text, end="")
            case "agent.tool_use":
                print(f"\n[Using tool: {event.name}]")
            case "session.status_idle":
                print("\n\nAgent finished.")
                break
```

Per user event: sandbox provisioned -> Claude picks tools -> tools run in sandbox -> events stream -> `session.status_idle`.

## Stopping a running session

1. Send a `user.interrupt` event. Do not send a `user.message` right after it.
2. Wait for status idle.
3. Archive or delete the session if no longer needed.

Scheduled deployments: pause, update or archive them to stop.

## Claude Models on Google Cloud (Anthropic managed)

Available there (beta): agent configs, async tools, cloud sandboxes, event deltas, GitHub access, memory stores, multiagent orchestration, dynamic workflows, session threads, outcomes, permission policies, scheduled deployments, self-hosted sandboxes, session budgets, vaults. Files API and MCP connector also work (check each feature's Availability section).

Not supported there:
- API keys (incl. Admin keys): use Google Cloud credentials.
- MCP tunnels.
- Memory stores in self-hosted sandboxes (use a cloud environment).
- Prebuilt self-hosted workers in ant CLI and Python/TS/Go SDKs: write your own worker against the Environments Work endpoints (see IAM permissions for environments).
- Linked billing, workload authorization grants.

Access is checked only at creation: revoking an identity's Google Cloud access does NOT stop its running sessions or scheduled deployments. When removing a user or rotating a service account, review and stop what that identity created.

Also on Google Cloud: workspaces, Admin API, usage/cost and rate-limit APIs (only roles/claude.admin can call usage and cost), Compliance API toggle (events aren't recorded while off and can't be recovered), CMEK with Cloud KMS (ask your account rep first), ZDR on request, HIPAA readiness (needs negotiated pricing, a non-ZDR org and roles/claude.admin; permanent once on). Context windows match the Claude API. Rate limits: Console shows "Custom tier"; request more via Rate limits -> Request higher limits (peak input/output TPM per model, excluding cache reads; use case; expected monthly spend in USD; contact email). Ramp limits cap how fast usage can grow.

## How to work with the user

- Ask which platform they're on (Claude API, Bedrock, AWS, Google Cloud) before writing auth code.
- Default to CLI sign-in locally; never ask them to paste a key or credential into chat.
- Write the agent .md and environment.yaml as files, then the runner, and give the exact commands for their machine.
- Start with minimal tools and network access; widen only as needed.
- Anything that spends money, trades, or acts in someone's name: keep a human approval step, and don't make it run unattended (scheduled deployments) unless the user explicitly decides to.
