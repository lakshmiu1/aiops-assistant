# AIOps Monitoring Assistant

An AI-powered monitoring assistant for OpenShift operations teams. It combines real-time metrics, audit/application logs, and cluster events into a natural-language chat interface backed by a ReAct (Reason + Act) LLM loop and Model Context Protocol (MCP) tool orchestration.

---

## Table of Contents

- [Overview](#overview)
- [Architecture](#architecture)
- [Repository Structure](#repository-structure)
- [Backend](#backend)
  - [Configuration](#configuration)
  - [MCP Orchestrator](#mcp-orchestrator)
  - [ReAct Loop (Inference)](#react-loop-inference)
  - [Chat API](#chat-api)
  - [Dashboard API](#dashboard-api)
  - [Context Manager](#context-manager)
- [Frontend](#frontend)
- [Utility Scripts](#utility-scripts)
  - [fetch\_logs.py](#fetch_logspy)
  - [fetch\_kpis.py](#fetch_kpispy)
  - [mcp\_client.py](#mcp_clientpy)
- [VictoriaLogs Field Schema](#victorialogs-field-schema)
- [KPI Report Schema](#kpi-report-schema)
- [Running Locally](#running-locally)
- [API Reference](#api-reference)
- [MCP Tools Reference](#mcp-tools-reference)
  - [VictoriaLogs Tools](#victorialogs-tools-vlogs-server)
  - [VictoriaMetrics Tools](#victoriametrics-tools-vcpc-server-tenant-1000)
- [Tech Stack](#tech-stack)
- [Proxy / Network Notes](#proxy--network-notes)

---

## Overview

Operations teams are flooded with dashboards and alerts. This assistant bridges the gap between "something is wrong" and "here's why, and here's what to fix" by:

- Querying live metrics from VictoriaMetrics via natural language
- Querying logs (audit, journald, application) from VictoriaLogs via natural language
- Correlating signals across metrics, logs, and Kubernetes events
- Proactively detecting resource pressure (CPU spikes, OOM events, throttling)
- Delivering actionable recommendations with specific commands and citations

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                        Presentation Layer                           │
│              React + Vite + Tailwind (dark UI)                      │
│              Chat panel  ·  Dashboard page                          │
└──────────────────────────┬──────────────────────────────────────────┘
                           │ WebSocket  /  HTTP
                           ▼
┌─────────────────────────────────────────────────────────────────────┐
│                   FastAPI Application Layer                         │
│                                                                     │
│  api/chat.py          api/dashboard.py                              │
│  core/context_manager.py   core/tool_router.py                      │
│  llm/prompt_builder.py     llm/inference_client.py                  │
│  servers/orchestrator.py   config.py                                │
└───────────────────────────┬─────────────────────────────────────────┘
                            │ streamable HTTP (MCP)
              ┌─────────────┴──────────────┐
              ▼                            ▼
   ┌─────────────────┐          ┌──────────────────────┐
   │  VictoriaLogs   │          │  VictoriaMetrics     │
   │  MCP Server     │          │  MCP Server (vcpc)   │
   │  (vlogs)        │          │  tenant=1000         │
   └────────┬────────┘          └──────────┬───────────┘
            ▼                              ▼
   VictoriaLogs (logs DB)       VictoriaMetrics (metrics DB)
   audit · journald · app       time-series · alerts · rules
```

### Data Flow

**User-initiated:** User sends a message → backend retrieves session context → prompt builder constructs LLM request with available MCP tools as OpenAI-format tool definitions → LLM reasons and issues tool calls → orchestrator executes them against VictoriaLogs/VictoriaMetrics → results injected back into the LLM loop → final answer streamed token-by-token to the frontend.

---

## Repository Structure

```
opsmonitoring/
│
├── README.md                       # This file
│
├── backend/                        # FastAPI + MCP + ReAct backend
│   ├── main.py                     # App entry point, lifespan, CORS, /health
│   ├── config.py                   # pydantic-settings, reads backend/.env
│   ├── pyproject.toml              # Python deps (uv / hatch)
│   ├── .env.example                # Template — copy to .env and fill in
│   │
│   ├── servers/
│   │   └── orchestrator.py         # MCP tool discovery + per-call connections
│   │
│   ├── llm/
│   │   ├── prompt_builder.py       # ReAct system prompt + MCP→OpenAI tool schema
│   │   └── inference_client.py     # ReAct loop (max 8 iterations), streaming
│   │
│   ├── core/
│   │   ├── context_manager.py      # In-memory sessions, max 50 msgs
│   │   └── tool_router.py          # Bridges LLM tool_call dicts → orchestrator
│   │
│   └── api/
│       ├── chat.py                 # WS /ws/chat/{session_id} + POST /api/chat
│       └── dashboard.py            # GET /api/dashboard + /api/dashboard/filters
│
├── frontend/                       # React + Vite + Tailwind dark UI
│   ├── src/
│   │   ├── App.tsx                 # Session UUID, tab nav (Chat / Dashboard)
│   │   ├── api/ws.ts               # ChatWebSocket class, exponential backoff reconnect
│   │   └── components/
│   │       ├── ChatPanel.tsx       # WebSocket owner, ChatMessage[] state
│   │       ├── MessageList.tsx     # react-markdown + remark-gfm, tool badges, auto-scroll
│   │       ├── MessageInput.tsx    # Textarea, Enter=send, Shift+Enter=newline
│   │       └── DashboardPage.tsx   # Recharts (BarChart, LineChart), filter dropdowns
│   ├── package.json
│   └── vite.config.ts
│
├── fetch_logs.py                   # Standalone: pull logs from vlogs MCP → .log file
├── mcp_client.py                   # Dev reference: explore both MCP servers interactively
├── mcp_client_tools.txt            # Cached tool list output from mcp_client.py
└── test.py                         # Ad-hoc test script
```

---

## Backend

### Configuration

**File:** `backend/config.py`

Reads `backend/.env` via pydantic-settings. Copy `.env.example` to `.env` and fill in values.

```ini
# VictoriaLogs MCP server
VLOGS_URL=https://<vmauth-host>/mcp
VLOGS_TOKEN=<bearer-token>

# VictoriaMetrics MCP server (vcpc-global-select, tenant 1000)
VCPC_URL=https://<vmauth-host>/mcp
VCPC_TOKEN=<bearer-token>
VCPC_TENANT=1000

# LLM (vLLM / OpenAI-compatible)
LLM_BASE_URL=http://localhost:8080/v1
LLM_API_KEY=<key>
LLM_MODEL=<model-name>
LLM_MAX_TOKENS=4096
LLM_TEMPERATURE=0.1

# CORS
CORS_ORIGINS=["http://localhost:5173"]
```

| Setting | Default | Description |
|---|---|---|
| `VLOGS_URL` | — | VictoriaLogs MCP endpoint |
| `VCPC_URL` | — | VictoriaMetrics MCP endpoint |
| `VCPC_TENANT` | `1000` | Tenant ID appended as `?tenant=1000` |
| `LLM_BASE_URL` | `http://localhost:8080/v1` | OpenAI-compatible inference URL |
| `LLM_MODEL` | `default` | Model name passed in each request |
| `LLM_MAX_TOKENS` | `4096` | Max tokens per LLM response |
| `LLM_TEMPERATURE` | `0.1` | Sampling temperature |

---

### MCP Orchestrator

**File:** `backend/servers/orchestrator.py`

Manages connections to both MCP servers (VictoriaLogs `vlogs` and VictoriaMetrics `vcpc`).

**Key design decisions:**

- **Tool index built at startup** via short-lived connections; cached in memory for the app lifetime.
- **Per-call fresh connections** — each `call_tool()` opens, uses, and closes a new MCP session. This avoids `CancelledError` from stale sessions that go idle while the LLM is thinking.
- **Duplicate tool dedup** — if both servers expose a tool with the same name, last-wins (a warning is logged). Because `vcpc` loads after `vlogs`, vcpc tools overwrite vlogs tools when names collide (e.g. `hits`, `field_values`, `facets`). **All log-related tool calls must therefore pass `server="vlogs"` explicitly** — otherwise the query is routed to VictoriaMetrics, which rejects LogsQL syntax with a 422.
- **Proxy bypass** — `httpx_client_factory` sets `proxy=None, trust_env=False` so MCP traffic never hits the corporate proxy (see [Proxy / Network Notes](#proxy--network-notes)).
- On startup, if fewer than 20 tools are loaded, the orchestrator retries up to 3 times (3-second delay between attempts).

**Public API:**

```python
orchestrator.list_all_tools()              # → list[dict]  (name, description, inputSchema)
await orchestrator.call_tool(name, args)   # → list[str]   (text content items)
```

---

### ReAct Loop (Inference)

**File:** `backend/llm/inference_client.py`

Implements the Reason + Act loop over an OpenAI-compatible endpoint (vLLM).

**Loop logic (max 8 iterations):**

1. Make a **non-streaming** call with the current message history and tool definitions.
2. If `finish_reason == "tool_calls"`: extract tool calls, dispatch each via `tool_dispatcher`, append tool results to history, repeat.
3. If `finish_reason == "stop"`: yield the assistant message content directly as tokens (no second LLM call — a redundant second streaming call returned empty because the history already ended with an assistant turn).

**File:** `backend/llm/prompt_builder.py`

- Builds the ReAct system prompt describing the assistant's role and all available tools.
- Converts MCP `inputSchema` → OpenAI `tools` array format for the LLM request.

---

### Chat API

**File:** `backend/api/chat.py`

Exposes two endpoints that share the same `_process_message()` core function.

**WebSocket** `WS /ws/chat/{session_id}`

| Direction | Message shape |
|---|---|
| Client → Server | `{"type": "message", "content": "..."}` |
| Server → Client | `{"type": "tool_start", "tool_name": "...", "args": {...}}` |
| Server → Client | `{"type": "tool_end", "tool_name": "...", "result_preview": "...", "error": false}` |
| Server → Client | `{"type": "token", "content": "..."}` |
| Server → Client | `{"type": "done"}` |
| Server → Client | `{"type": "error", "message": "..."}` |

**REST** `POST /api/chat`

```json
// Request
{"session_id": "uuid", "content": "What is the CPU usage on stablcurco3-2?"}

// Response
{"session_id": "uuid", "response": "...full assistant text..."}
```

---

### Dashboard API

**File:** `backend/api/dashboard.py`

`GET /api/dashboard` — fetches 5 panels in parallel:

| Panel | MCP tool | Description |
|---|---|---|
| Log Volume | `hits` | Log hit counts over time (bar chart) |
| Alerts | VictoriaMetrics alerts tool | Active alert rules |
| Metric Chart | `query_range` | PromQL time-series (line chart) |
| TSDB Status | VictoriaMetrics cardinality tool | Top metric series |
| Top Facets | `facets` | Most frequent field values in logs |

Query parameters:

| Param | Default | Description |
|---|---|---|
| `hours` | `1` | Time range |
| `cluster` | — | Filter by `datacenter` field |
| `namespace` | — | Filter by `kubernetes.namespace` (pod logs) OR `"<ns>/"` phrase (node/journald logs that reference the namespace in message body) |
| `metric` | `up` | PromQL expression |
| `step` | `5m` | Resolution step |

`GET /api/dashboard/filters`

| Request | Response |
|---|---|
| No params | `{"clusters": [...]}` |
| `?cluster=X` | `{"clusters": [...], "namespaces": [...within X...]}` |

Namespace dropdown is disabled in the UI until a cluster is selected (cascading).

---

### Context Manager

**File:** `backend/core/context_manager.py`

- In-memory `dict[session_id → list[message]]`.
- Max 50 messages per session; trims oldest non-system messages when exceeded.
- Always preserves the system message at index 0.

---

## Frontend

| File | Purpose |
|---|---|
| `src/App.tsx` | Generates a `crypto.randomUUID()` session ID on load; renders tab nav (Chat / Dashboard) |
| `src/api/ws.ts` | `ChatWebSocket` class — connects to the backend WS, reconnects with exponential backoff (max 30 s delay) |
| `src/components/ChatPanel.tsx` | Owns the WebSocket instance; maintains `ChatMessage[]` state; handles streaming token and tool events |
| `src/components/MessageList.tsx` | Renders messages with `react-markdown` + `remark-gfm`; shows tool call badges (spinner while running / green check / red error); auto-scrolls on new content |
| `src/components/MessageInput.tsx` | Controlled textarea; Enter = send, Shift+Enter = newline; disabled while a response is streaming |
| `src/components/DashboardPage.tsx` | Fetches `/api/dashboard` and `/api/dashboard/filters`; renders recharts `BarChart` (log volume) and `LineChart` (metrics); cluster → namespace cascading dropdowns; time range selector (15m / 1h / 6h / 24h) |

**Dependencies:**

| Package | Version | Purpose |
|---|---|---|
| react | ^18.3 | UI framework |
| vite | ^6.0 | Build tool / dev server |
| tailwindcss | ^3.4 | Styling (dark theme) |
| react-markdown | ^9.0 | Markdown rendering in chat |
| remark-gfm | ^4.0 | GitHub-flavored markdown tables/code |
| recharts | ^2.13 | Charts in the dashboard |

---

## Utility Scripts

### fetch_logs.py

Standalone script — connects directly to the VictoriaLogs MCP server and writes fetched audit logs to a timestamped file.

**Configure at the top of the file:**

| Constant | Default | Description |
|---|---|---|
| `VLOGS_URL` | vcmp vmauth URL | VictoriaLogs MCP endpoint |
| `VLOGS_TOKEN` | bearer token | Auth token |
| `HOSTNAME` | `stablcurco3-2` | Maps to `datacenter` field in VictoriaLogs |
| `NAMESPACE` | `cpd` | Maps to `objectRef.namespace` in audit logs |
| `MINUTES` | `15` | Look-back window |
| `LOG_LIMIT` | `5000` | Max log entries |

**Run:**

```bash
cd opsmonitoring
python fetch_logs.py
# Output: logs_stablcurco3-2_cpd_YYYYMMDD_HHMMSS.log
```

**How it works:**

1. Computes RFC3339 `start`/`end` from `MINUTES`.
2. Connects to the MCP server via `streamablehttp_client` with bearer auth.
3. Lists available tools; picks the first match from `["query", "hits", ...]`.
4. Calls the `query` tool with LogsQL: `datacenter:="stablcurco3-2" AND objectRef.namespace:="cpd"`.
5. Parses the NDJSON response (one JSON object per line) — handles plain JSON array, JSON object, NDJSON, and plain text.
6. Writes structured lines: `<_time>  <extra-fields>  <_msg>` to the output file.

---

### fetch_kpis.py

Standalone script — pulls KPIs for a cluster/namespace from both VictoriaLogs (audit log analytics) and VictoriaMetrics (PVC inventory) and writes a formatted report to a timestamped `.txt` file.

**Configure at the top of the file:**

| Constant | Default | Description |
|---|---|---|
| `VLOGS_URL` | vcmp vmauth URL | VictoriaLogs MCP endpoint |
| `VLOGS_TOKEN` | bearer token | VictoriaLogs auth token |
| `VCPC_URL` | vcmp vmauth URL + `?tenant=1000` | VictoriaMetrics MCP endpoint |
| `VCPC_TOKEN` | bearer token | VictoriaMetrics auth token |
| `CLUSTER` | `stablcurco3-2` | Maps to `datacenter` label in VictoriaMetrics and `datacenter` field in VictoriaLogs |
| `NAMESPACE` | `cpd` | K8s namespace — `objectRef.namespace` in audit logs, `namespace` label in metrics |
| `HOURS` | `24` | Look-back window |

**Run:**

```bash
cd opsmonitoring
python fetch_kpis.py
# Output: kpis_stablcurco3-2_cpd_YYYYMMDD_HHMMSS.txt
```

**How it works:**

1. Connects to VictoriaLogs and runs `hits`, `field_values` queries against audit logs filtered by `datacenter` and `objectRef.namespace`.
2. Connects to VictoriaMetrics and runs an instant `query` for `kube_persistentvolumeclaim_info`.
3. Writes an 8-section formatted report (see [KPI Report Schema](#kpi-report-schema)).

---

### mcp_client.py

Development reference script — connects to both MCP servers, lists all tools and their input schemas, and optionally calls a tool.

```bash
cd opsmonitoring
python mcp_client.py
```

Connects to:
- `vlogs` — VictoriaLogs MCP (no tenant param)
- `vcpc-global-select` — VictoriaMetrics MCP (`?tenant=1000`)

Use this to explore available tools, verify auth, and test connectivity before starting the backend.

---

## VictoriaLogs Field Schema

All field names below are confirmed from the vcmp VictoriaLogs instance via the `field_names` tool. Hit counts indicate approximate log volume over 24 h.

### Universal fields (present in all ~182M log entries)

| Field | Description | Example |
|---|---|---|
| `_time` | Timestamp (RFC3339) | `2026-03-13T21:03:34.153Z` |
| `_msg` | Log message text | `[INFO] 192.168.1.1 GET /api` |
| `_stream` | Stream selector string | `{host.name="filebeat-qvsbt"}` |
| `_stream_id` | Internal stream ID hash | `0000000000000000e934...` |
| `@version` | Filebeat format version | `1` |
| `event.original` | Raw original event as JSON string (full fidelity) | `{"@timestamp":...}` |
| `datacenter` | Cluster / datacenter name — **use this to filter by cluster** | `stablcurco3-2` |
| `labels.region` | Geographic region | `se` |
| `labels.log.category` | Log source category | `infra`, `os`, `audit` |
| `log.category` | Same as `labels.log.category` | `audit` |
| `log.level` | Severity level | `info`, `warn`, `error` |
| `data_stream.dataset` | Elastic data stream dataset | `generic` (always) |
| `data_stream.namespace` | Elastic data stream namespace — **NOT the K8s namespace** | `default` (always) |
| `data_stream.type` | Elastic data stream type | `logs` (always) |

---

### Node / host routing fields (~121M entries)

| Field | Description | Example |
|---|---|---|
| `labels.node` | Full node FQDN — identifies which node the log came from | `master-0.stablcurco3-2.ws.vici.verizon.com` |
| `host.name` | Filebeat pod name (collector, not source node) | `filebeat-qvsbt` |
| `labels.datacenter` | Datacenter label (subset of logs) | `vcmp` |

---

### Log file tracking fields (~178M entries)

| Field | Description |
|---|---|
| `log.file.path` | Absolute path of the source log file on the node |
| `log.offset` | Byte offset within the source file |
| `log.file.inode` | Inode number of the source file |
| `log.file.fingerprint` | Fingerprint hash for file identity |
| `log.file.device_id` | Device ID of the filesystem |

---

### Kubernetes audit log fields (~109M entries)

These fields appear in API server audit logs (`log.category: audit`).

**Request identity**

| Field | Description | Example |
|---|---|---|
| `auditID` | Unique ID for this audit event | UUID |
| `apiVersion` | Audit event schema version | `audit.k8s.io/v1` |
| `kind` | Always `Event` | `Event` |
| `level` | Audit level | `Metadata`, `Request`, `RequestResponse` |
| `stage` | Processing stage | `ResponseComplete`, `RequestReceived` |
| `requestReceivedTimestamp` | When the API server received the request | RFC3339 |
| `stageTimestamp` | When this stage was recorded | RFC3339 |

**Request details**

| Field | Description | Example |
|---|---|---|
| `verb` | HTTP/API verb | `get`, `list`, `create`, `update`, `delete`, `watch`, `patch` |
| `requestURI` | Full API request path | `/apis/apps/v1/namespaces/cpd/deployments` |
| `userAgent` | Client user agent string | `kubectl/v1.29.0` |
| `sourceIPs` | Client source IP(s) — JSON array string | `["10.75.80.146"]` |

**Target resource (`objectRef.*`)**

| Field | Description | Example |
|---|---|---|
| `objectRef.resource` | K8s resource type | `pods`, `deployments`, `configmaps` |
| `objectRef.namespace` | **K8s namespace — use this to filter audit logs by namespace** | `cpd`, `cpd-operator` |
| `objectRef.name` | Resource name | `my-pod` |
| `objectRef.apiGroup` | API group | `apps`, `batch` |
| `objectRef.apiVersion` | API version | `v1` |
| `objectRef.subresource` | Subresource if applicable | `status`, `log` |
| `objectRef.uid` | Resource UID | UUID |
| `objectRef.resourceVersion` | Resource version | `3848649043` |

**Response**

| Field | Description | Example |
|---|---|---|
| `responseStatus.code` | HTTP response code | `200`, `201`, `404`, `403` |
| `responseStatus.status` | Status string | `Success`, `Failure` |
| `responseStatus.reason` | Reason phrase | `NotFound`, `Forbidden` |
| `responseStatus.message` | Detailed error message | — |
| `responseStatus.details.kind` | Resource kind in error detail | — |
| `responseStatus.details.name` | Resource name in error detail | — |

**Authenticated user (`user.*`)**

| Field | Description | Example |
|---|---|---|
| `user.username` | Authenticated user | `system:serviceaccount:cpd:my-sa` |
| `user.uid` | User UID | — |
| `user.groups` | Group memberships — JSON array string | `["system:serviceaccounts","system:authenticated"]` |
| `user.extra.authentication.kubernetes.io/pod-name` | Source pod name (service account auth) | — |
| `user.extra.authentication.kubernetes.io/pod-uid` | Source pod UID | — |
| `user.extra.authentication.kubernetes.io/node-name` | Source node (node auth) | — |
| `user.extra.authentication.kubernetes.io/credential-id` | Credential ID | — |

**Authorization annotations**

| Field | Description | Example |
|---|---|---|
| `annotations.authorization.k8s.io/decision` | Authorization decision | `allow`, `deny` |
| `annotations.authorization.k8s.io/reason` | RBAC decision reason | `RBAC: allowed by ClusterRoleBinding ...` |
| `annotations.authentication.k8s.io/legacy-token` | Token type hint | — |

---

### Kubernetes pod / application log fields (~60M entries)

These fields appear in pod stdout/stderr logs collected by filebeat.

| Field | Description | Example |
|---|---|---|
| `kubernetes.namespace` | **K8s namespace — present in pod/app logs only. Node-level (journald/kubelet) logs do NOT have this field; the namespace appears in `_msg` as `pod="<ns>/<name>"`.** | `openshift-dns`, `cpd` |
| `kubernetes.namespace_uid` | Namespace UID | UUID |
| `kubernetes.pod.name` | Pod name | `dns-default-69glg` |
| `kubernetes.pod.uid` | Pod UID | UUID |
| `kubernetes.pod.ip` | Pod IP address | `192.168.50.117` |
| `kubernetes.node.name` | Node FQDN | `worker-8.vcmp.ws.vici.verizon.com` |
| `kubernetes.node.hostname` | Node hostname | `worker-8.vcmp.ws.vici.verizon.com` |
| `kubernetes.node.uid` | Node UID | UUID |
| `kubernetes.container.name` | Container name within the pod | `dns` |
| `kubernetes.deployment.name` | Owning deployment | — |
| `kubernetes.replicaset.name` | Owning replicaset | — |
| `kubernetes.statefulset.name` | Owning statefulset | — |
| `kubernetes.daemonset.name` | Owning daemonset | — |
| `kubernetes.job.name` | Owning job | — |
| `stream` | Container output stream | `stdout`, `stderr` |
| `tags` | Log tags — JSON array string | `["coredns"]` |
| `event.dataset` | Elastic event dataset | `coredns.log` |
| `event.module` | Elastic event module | `coredns` |
| `service.type` | Service type | `coredns` |
| `fileset.name` | Filebeat fileset | `log` |

---

### journald / OS log fields (~76M entries)

These fields appear in systemd journal logs (`log.category: os`).

| Field | Description | Example |
|---|---|---|
| `host.hostname` | Host hostname | `worker-3.stablcurco3-2.ws.vici.verizon.com` |
| `journald.pid` | Process ID | `1234` |
| `journald.uid` | User ID that owns the process | `0` |
| `journald.gid` | Group ID | `0` |
| `journald.process.name` | Process name | `kubelet` |
| `journald.process.executable` | Full path to executable | `/usr/bin/kubelet` |
| `journald.process.command_line` | Full command line | — |
| `journald.process.capabilities` | Linux capabilities bitmask | — |
| `journald.host.boot_id` | System boot ID | UUID |
| `systemd.unit` | Systemd unit name | `kubelet.service` |
| `systemd.cgroup` | Cgroup path | — |
| `systemd.slice` | Systemd slice | `system.slice` |
| `systemd.transport` | How journald received the message | `journal`, `syslog` |
| `systemd.invocation_id` | Invocation ID of the unit | UUID |
| `process.pid` | Process PID | — |
| `process.args` | Process arguments | — |
| `process.command_line` | Full command line | — |
| `process.args_count` | Number of arguments | — |
| `user.id` | OS user ID | — |
| `user.group.id` | OS group ID | — |
| `log.syslog.facility.code` | Syslog facility code | `3` |
| `log.syslog.priority` | Syslog priority | `6` |
| `log.syslog.appname` | Syslog application name | `kubelet` |
| `event.kind`, `event.created` | Event metadata | — |
| `dissect.key1/2/3` | Parsed syslog structured fields | — |

---

### DNS log fields (~60M entries)

These fields appear in CoreDNS query logs.

| Field | Description | Example |
|---|---|---|
| `dns.name` | DNS query name | `api.stablcurco3-2.ws.vici.verizon.com.` |
| `dns.type` | Query type | `A`, `AAAA`, `PTR` |
| `dns.class` | DNS class | `IN` |
| `dns.rcode` | Response code | `NOERROR`, `NXDOMAIN`, `SERVFAIL` |
| `dns.proto` | Protocol | `udp`, `tcp` |
| `dns.remote` | Client IP | `192.168.50.25` |
| `dns.port` | Client port | `36142` |
| `dns.id` | Query ID | `33233` |
| `dns.duration` | Query processing duration | `0.000474852s` |
| `dns.level` | Log level | `INFO` |
| `dns.size` | Query message size (bytes) | `123` |
| `dns.rsize` | Response message size (bytes) | `232` |
| `dns.bufsize` | EDNS buffer size | `1232` |
| `dns.do` | DNSSEC OK flag | `false` |
| `dns.rflags` | Response flags | `qr,aa,rd,ra` |

---

### Filtering guide

| Goal | LogsQL filter |
|---|---|
| Logs from a specific cluster | `datacenter:="stablcurco3-2"` |
| Audit logs in a K8s namespace | `objectRef.namespace:="cpd"` |
| Pod/app logs in a K8s namespace | `kubernetes.namespace:="cpd"` |
| Pod + node logs for a namespace | `(kubernetes.namespace:="cpd" OR "cpd/")` |
| Logs from a specific node | `labels.node:~"stablcurco3-2"` |
| Audit logs for a specific verb | `verb:="delete"` |
| Audit logs for a specific resource | `objectRef.resource:="pods"` |
| Audit logs by user | `user.username:~"cpd"` |
| Audit logs denied by RBAC | `annotations.authorization.k8s.io/decision:="deny"` |
| API errors (4xx/5xx) | `responseStatus.code:~"^[45]"` |
| OS/journald logs only | `log.category:="audit"` |
| DNS NXDOMAIN errors | `dns.rcode:="NXDOMAIN"` |
| Cluster + namespace (audit) | `datacenter:="stablcurco3-2" AND objectRef.namespace:="cpd"` |

**Syntax reminders:**
- Exact match: `field:="value"` — required for values containing dashes or dots
- Regex match: `field:~"pattern"`
- Stream selectors `{field="value"}` and phrase-match `field:"value"` **fail** on dash-containing values
- `* AND field:="value"` is **invalid** — `*` is only valid standalone; omit it when any other filter is present
- **Node-level logs (journald/kubelet) have no `kubernetes.namespace` field.** The namespace appears in the message body as `pod="<ns>/<name>"`. To match both pod logs and node logs for a namespace use an OR: `(kubernetes.namespace:="cpd" OR "cpd/")`

---

## KPI Report Schema

`fetch_kpis.py` produces a plain-text report with 8 sections. The schema below describes every field in each section, its source, and how it is derived.

### Report header

| Field | Source | Description |
|---|---|---|
| `Cluster` | Config constant `CLUSTER` | Cluster / datacenter name |
| `Namespace` | Config constant `NAMESPACE` | Kubernetes namespace |
| `Period` | Computed from `HOURS` | RFC3339 start → end timestamps |
| `Generated` | `datetime.now(utc)` | Report generation timestamp |

---

### Section 1 — API Activity Summary

**Source:** VictoriaLogs `hits` tool
**Query:** `datacenter:="<CLUSTER>" AND objectRef.namespace:="<NAMESPACE>"`
**Step:** `1h`

| Field | Type | Description |
|---|---|---|
| `Total audit events` | integer | Sum of all audit log entries in the look-back window |
| `Hour (UTC)` | RFC3339 timestamp | Start of each 1-hour bucket |
| `Events` | integer | Log count within that hour |
| `Bar` | text (█ chars) | Proportional bar scaled to the peak hourly value |

VictoriaLogs `hits` response shape:
```json
{
  "hits": [{
    "fields": {},
    "timestamps": ["2026-03-13T00:00:00Z", "..."],
    "values":     [87856, "..."],
    "total":      2094604
  }]
}
```

---

### Section 2 — API Verb Distribution

**Source:** VictoriaLogs `field_values` tool · **Field:** `verb`

| Field | Type | Description |
|---|---|---|
| `Verb` | string | K8s API verb (`get`, `list`, `create`, `update`, `delete`, `watch`, `patch`) |
| `Count` | integer | Audit events with this verb in the window |
| `%` | float | Percentage of total audit events |

Only verbs with `hits > 0` are included. Sorted by descending count.

---

### Section 3 — Response Status Codes

**Source:** VictoriaLogs `field_values` tool · **Field:** `responseStatus.code`

| Field | Type | Description |
|---|---|---|
| `Code` | string | HTTP response status code |
| `Meaning` | string | Human-readable label |
| `Count` | integer | Audit events with this code |
| `%` | float | Percentage of total audit events |
| `Error rate` | float | Combined % of all 4xx + 5xx responses |

Common codes and what they signal:

| Code | Meaning | Significance |
|---|---|---|
| `200` | OK | Successful read / update |
| `201` | Created | Resource created |
| `204` | No Content | Successful delete |
| `101` | Switching Protocols | `kubectl exec` / `kubectl logs` WebSocket upgrade |
| `403` | Forbidden | RBAC denial — check `annotations.authorization.k8s.io/reason` |
| `404` | Not Found | Missing resource — may indicate stale references or race conditions |
| `409` | Conflict | Optimistic concurrency conflict on update — high rate indicates controller churn |
| `422` | Unprocessable | Admission validation failure |
| `500` | Internal Server Error | API server error |

---

### Section 4 — Audit Stages

**Source:** VictoriaLogs `field_values` tool · **Field:** `stage`

| Field | Type | Description |
|---|---|---|
| `Stage` | string | K8s audit stage name |
| `Count` | integer | Events at this stage |
| `%` | float | Percentage of total |

Stage reference:

| Stage | Description |
|---|---|
| `RequestReceived` | Request received by the API server before auth/authz |
| `ResponseStarted` | Response headers sent; body still streaming (e.g. `watch` calls) |
| `ResponseComplete` | Full response delivered — normal for all completed API calls |
| `Panic` | API server panic during request handling |

---

### Section 5 — K8s Resources Accessed

**Source:** VictoriaLogs `field_values` tool · **Field:** `objectRef.resource`

Lists every Kubernetes resource type that appeared in audit events for the namespace during the window (e.g. `pods`, `deployments`, `secrets`, `configmaps`, `kafkas`, `horizontalpodautoscalers`).

> **Note:** Hit counts are not returned for this field by the server (see [Notes on field_values hit counts](#notes-on-field_values-hit-counts)). Names only.

---

### Section 6 — Active Service Accounts / Users

**Source:** VictoriaLogs `field_values` tool · **Field:** `user.username`

Lists every authenticated principal that made an API call into the namespace. Username formats:

| Format | Identity type |
|---|---|
| `system:serviceaccount:<ns>:<name>` | Kubernetes service account |
| `system:node:<fqdn>` | Kubelet node identity |
| `system:multus:<fqdn>` | Multus CNI node agent |
| `system:ovn-node:<fqdn>` | OVN network node agent |
| `system:kube-scheduler` | Kubernetes scheduler |

> **Note:** Hit counts are not returned for this field.

---

### Section 7 — Active K8s Objects

**Source:** VictoriaLogs `field_values` tool · **Field:** `objectRef.name`

Lists the individual Kubernetes object names that were created, updated, or deleted (e.g. pod names, deployment names, HPA names, secret names, CRD instance names).

> **Note:** Hit counts are not returned for this field.

---

### Section 8 — PVC Inventory

**Source:** VictoriaMetrics `query` tool
**Metric:** `kube_persistentvolumeclaim_info{cluster="<CLUSTER>",namespace="<NAMESPACE>"}`
**Job:** `kube-state-metrics`

| Column | Metric label | Description |
|---|---|---|
| `PVC Name` | `persistentvolumeclaim` | PersistentVolumeClaim name |
| `StorageClass` | `storageclass` | Storage class (e.g. `premium`, `ocs-storagecluster-ceph-rbd`) |
| `Volume` | `volumename` | Bound PersistentVolume name (`pvc-<uuid>`) |

Additional metric labels (not shown in report but available for filtering):

| Label | Description |
|---|---|
| `cluster` | Cluster name |
| `namespace` | Kubernetes namespace |
| `datacenter` | Datacenter (same as `cluster` in this environment) |
| `job` | Always `kube-state-metrics` |
| `endpoint` | Scrape endpoint (`https-main`) |
| `service` | Kubernetes service name |
| `prometheus` | Prometheus instance that scraped this metric |

---

### Notes on field_values hit counts

The VictoriaLogs `field_values` tool returns meaningful hit counts only for **low-cardinality fields** where the server has pre-computed statistics. For high-cardinality fields (`objectRef.name`, `objectRef.resource`, `user.username`), the server returns the list of values with `hits: 0`. The values themselves are accurate — only per-value counts are unavailable.

| Field | Hit counts available? |
|---|---|
| `verb` | Yes |
| `responseStatus.code` | Yes |
| `stage` | Yes |
| `level` | Yes |
| `log.level` | Yes |
| `datacenter` | Yes |
| `objectRef.resource` | No (names only) |
| `user.username` | No (names only) |
| `objectRef.name` | No (names only) |

---

## Running Locally

### Backend

```bash
cd backend

# 1. Copy and fill in credentials
cp .env.example .env
# Edit: VLOGS_URL, VLOGS_TOKEN, VCPC_URL, VCPC_TOKEN, LLM_BASE_URL, LLM_MODEL

# 2. Install dependencies
uv sync

# 3. Start
uv run uvicorn main:app --reload
# Listening on http://localhost:8000

# Verify tools loaded
curl http://localhost:8000/health
# {"status":"ok","tools_count":26}
```

### Frontend

```bash
cd frontend
npm install
npm run dev
# → http://localhost:5173
```

### Debug endpoints

```bash
# Test LLM connectivity
curl http://localhost:8000/debug/llm

# Inspect PAC file proxy resolution
curl http://localhost:8000/debug/pac
```

---

## API Reference

| Method | Path | Description |
|---|---|---|
| `WS` | `/ws/chat/{session_id}` | Streaming chat (WebSocket) |
| `POST` | `/api/chat` | Single-turn chat (REST) |
| `GET` | `/api/dashboard` | 5 dashboard panels fetched in parallel |
| `GET` | `/api/dashboard/logs` | Filterable log entries (`cluster`, `namespace`, `hours`, `limit`) |
| `GET` | `/api/dashboard/filters` | Cluster / namespace dropdown values |
| `GET` | `/api/dashboard/debug/query` | Raw log entries from vlogs (`q`, `hours`, `limit`) |
| `GET` | `/api/dashboard/debug/hits` | Raw hits response from vlogs (`query`, `hours`) |
| `GET` | `/api/dashboard/debug/tools` | All MCP tools loaded at startup |
| `GET` | `/api/dashboard/debug/log-fields` | Field names and stream labels in vlogs (`hours`) |
| `GET` | `/api/dashboard/debug/filters` | Constructed queries + raw panel results for given filters |
| `GET` | `/health` | Liveness check + loaded tool count |
| `GET` | `/debug/llm` | Test direct connectivity to LLM endpoint |
| `GET` | `/debug/pac` | Evaluate PAC file and list proxy entries |

---

## MCP Tools Reference

The assistant has access to tools from two MCP servers. All tool calls go through `servers/orchestrator.py`. Because `vcpc` loads after `vlogs`, any tool with the same name on both servers is won by vcpc — so log-related tool calls always pass `server="vlogs"` explicitly.

---

### VictoriaLogs Tools (`vlogs` server)

These tools query the VictoriaLogs instance. Use LogsQL expressions for the `query` parameter. All time parameters are RFC3339 or Unix epoch.

| Tool | Description | Required params | Key optional params |
|---|---|---|---|
| `query` | Execute a LogsQL expression and return matching log entries (NDJSON, one JSON object per line) | `query`, `start` | `end`, `limit` (default 1000), `timeout` |
| `hits` | Count matching log entries grouped into time buckets — used for bar charts / volume trends | `query`, `start` | `end`, `step` (default `1d`), `field` (group by), `fields_limit` |
| `facets` | Most frequent values per log field across matching logs — used for top-facets panel | `query`, `start`, `end` | `limit`, `max_values_per_field`, `max_value_len`, `keep_const_fields` |
| `field_values` | Unique values + hit counts for a single field — used for namespace / cluster dropdowns | `query`, `start`, `field` | `end`, `limit` |
| `field_names` | All field names present in matching logs, with per-field log counts | `query`, `start` | `end` |
| `stream_field_names` | Log stream field names (index fields) in matching logs | `query`, `start` | `end` |
| `stream_field_values` | Unique values for a stream (index) field | `query`, `start`, `field` | `end` |
| `stream_ids` | `_stream_id` values for matching log streams with per-stream counts | `query`, `start` | `end` |
| `streams` | Log stream selectors for matching logs with per-stream counts | `query`, `start` | `end` |
| `stats_query` | Instant stats query using a LogsQL expression with a `\| stats` pipe, returns Prometheus-compatible result | `query` | `time` |
| `stats_query_range` | Range stats query with a LogsQL + `\| stats` pipe expression, returns Prometheus-compatible result | `query`, `start` | `end`, `step` (default `1d`) |
| `flags` | Lists non-default VictoriaLogs instance flags | — | — |
| `documentation` | Search VictoriaLogs documentation by keyword | `query` | `limit` (default 30) |

**LogsQL syntax quick reference**

| Pattern | Example | Notes |
|---|---|---|
| Exact field match | `datacenter:="stablcurco3-2"` | Required for values with dashes or dots |
| Regex match | `user.username:~"system:node"` | POSIX regex |
| Phrase match | `'pod="aiops-test/'` | Substring search in `_msg`; anchored `pod="ns/` avoids false matches |
| AND / OR | `datacenter:="X" AND kubernetes.namespace:="Y"` | — |
| Standalone wildcard | `*` | Only valid alone — invalid combined with other filters |

---

### VictoriaMetrics Tools (`vcpc` server, tenant 1000)

These tools query the VictoriaMetrics instance via PromQL / MetricsQL. The cluster identifier label is **`datacenter`** (not `cluster`) for all Kubernetes metrics.

| Tool | Description | Required params | Key optional params |
|---|---|---|---|
| `query` | Instant PromQL/MetricsQL query — returns a single-point result per matching series | `query` | `time`, `step`, `timeout`, `trace`, `nocache` |
| `query_range` | Range PromQL/MetricsQL query — returns time-series data over `[start…end]` | `query`, `start` | `end`, `step` (default `5m`), `timeout`, `trace`, `nocache` |
| `alerts` | Active firing/pending alerts via vmalert Alertmanager API (`/api/v1/alerts`). **Note:** this endpoint is empty in this environment — use `query` with `ALERTS{alertstate=~"firing\|pending"}` instead | — | `state` (`firing`/`pending`/`all`), `group`, `limit`, `offset` |
| `rules` | Alerting and recording rules from vmalert | — | `type` (`alert`/`record`), `rule_names`, `rule_groups`, `rule_files`, `filter` (`unhealthy`/`noMatch`), `exclude_alerts` |
| `label_values` | Unique values for a label name — used for cluster/namespace dropdowns | `label_name` | `match` (series selector), `start`, `end`, `limit` |
| `labels` | All label names present in the TSDB | — | `match`, `start`, `end`, `limit` |
| `metrics` | All metric names (`__name__` label values) | — | `match`, `start`, `end`, `limit` |
| `metrics_metadata` | Metric metadata: name, type, help, unit — useful for natural-language query generation | — | `metric`, `search`, `type`, `unit`, `limit` |
| `series` | Time series matching a selector | — | `match`, `start`, `end`, `limit` |
| `tsdb_status` | Cardinality statistics: top metric names / labels / values by series count — used for TSDB Status panel | — | `topN` (default 10), `focusLabel`, `match`, `date`, `extraLabel` |
| `top_queries` | Top queries by frequency, avg duration, or total time | `topN` | `maxLifetime` (default `10m`) |
| `active_queries` | Currently executing queries | — | — |
| `tenants` | List all tenants | — | — |
| `explain_query` | Explain how a MetricsQL expression works | `query` | — |
| `prettify_query` | Format/prettify a MetricsQL expression | `query` | — |
| `metric_statistics` | Usage statistics per metric name: how many times each metric was queried | — | `match_pattern`, `limit`, `le` |
| `documentation` | Search VictoriaMetrics documentation by keyword | `query` | `limit` (default 30) |

**PromQL label reference**

| Label | Applies to | Example |
|---|---|---|
| `datacenter` | All Kubernetes metrics (kube_*, container_*, node_*) — **use this for cluster filtering** | `{datacenter="stablrebco4"}` |
| `namespace` | Pod/container/kube-state metrics | `{datacenter="X", namespace="aiops-test"}` |
| `cluster` | Only a small set of infra exporters (ethtool, lldp, maas, openshift-ingress) | `{cluster="stablrebco4"}` |

**Common PromQL queries used by the dashboard**

| Purpose | Query |
|---|---|
| Firing/pending alerts | `ALERTS{alertstate=~"firing\|pending", datacenter="X"}` |
| All namespaces in a cluster | `kube_pod_status_phase{datacenter="X"}` grouped by `namespace` |
| CPU usage | `rate(container_cpu_usage_seconds_total{datacenter="X"}[5m])` |
| Memory usage | `container_memory_working_set_bytes{datacenter="X"}` |
| Pod restarts | `kube_pod_container_status_restarts_total{datacenter="X"}` |
| Up/down scrape targets | `up{datacenter="X"}` |

---

## Tech Stack

| Layer | Technology |
|---|---|
| Frontend | TypeScript, React 18, Vite 6, Tailwind CSS 3, recharts, react-markdown |
| Backend | Python 3.12+, FastAPI, uv package manager |
| LLM | vLLM / any OpenAI-compatible endpoint (OpenShift AI, LiteLLM, etc.) |
| Tool Protocol | Model Context Protocol (MCP) — streamable HTTP transport |
| Logs | VictoriaLogs + VictoriaLogs MCP Server |
| Metrics | VictoriaMetrics + VictoriaMetrics MCP Server |

---

## Proxy / Network Notes

The corporate environment exports `HTTPS_PROXY=http://proxy.vici.verizon.com:80` in `~/.zshrc`, which is inherited by all shell processes. Both MCP connections and the LLM httpx client **must** bypass it:

```python
httpx.AsyncClient(verify=False, proxy=None, trust_env=False, ...)
```

| Option | Reason |
|---|---|
| `proxy=None` | Explicitly disables proxy for this client instance |
| `trust_env=False` | Prevents httpx from picking up `HTTPS_PROXY` / `ALL_PROXY` from the environment |
| `verify=False` | Internal MCP servers use self-signed TLS certificates |

The LLM endpoint (`dev-aigw-atlas.verizon.com:4000`) is directly reachable — the same bypass pattern is applied there too.

**Do not remove these settings.** Without them, MCP servers return HTTP 403 through the proxy.
