# AIOps Monitoring Assistant

An AI-powered monitoring assistant for OpenShift operations teams that transforms raw observability data into actionable intelligence. Instead of flooding operators with more alerts, it combines real-time metrics, system logs, cluster events, and pre-correlated incident data into a complete picture of cluster health — and tells you what to do about it.

## Objective

Operations teams today are drowning in dashboards and alerts. This assistant bridges the gap between "something is wrong" and "here's why, and here's what to fix" by:

- Querying live metrics from VictoriaMetrics via natural language
- Querying logs (audit, journald, application) from VictoriaLogs via natural language
- Leveraging Cluster Observability Operator(COO) Incident Detection to receive pre-correlated alert groupings as investigation starting points
- Correlating signals across metrics, logs, Kubernetes events, and grouped incidents
- Proactively detecting resource pressure (CPU spikes, OOM events, throttling)
- Delivering actionable recommendations with specific commands and citations
- Application certificate management

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                        Presentation Layer                           │
│                                                                     │
│              Perses Dashboard + PersAI Chat Plugin                  │
│                    (React / TypeScript)                             │
└──────────────────────────┬──────────────────────────────────────────┘
                           │ WebSocket / HTTP
                           ▼
┌─────────────────────────────────────────────────────────────────────┐
│                       Application Layer                             │
│                                                                     │
│                   PersAI Python Backend (FastAPI)                   │
│                                                                     │
│  ┌──────────────┐  ┌───────────────┐  ┌─────────────────────────┐   │
│  │  Chat API    │  │  MCP Client   │  │  Inference Client       │   │
│  │  Handler     │  │  Orchestrator │  │  (OpenShift AI / vLLM)  │   │
│  └──────┬───────┘  └───────┬───────┘  └────────────┬────────────┘   │
│         │                  │                       │                │
│  ┌──────┴───────┐  ┌──────┴────────┐  ┌───────────┴────────────┐    │
│  │  Context     │  │  Tool Call    │  │  Prompt Builder        │    │
│  │  Manager     │  │  Router       │  │  (ReAct loop)          │    │
│  └──────────────┘  └──────┬────────┘  └────────────────────────┘    │
│                           │                                         │
└───────────────────────────┼─────────────────────────────────────────┘
                            │ stdio / HTTP
         ┌──────────────────┼──────────────────────────────┐
         ▼                  ▼                              ▼
┌──────────────────┐ ┌──────────────────┐ ┌──────────────────────────┐
│ VictoriaMetrics  │ │ VictoriaLogs     │ │ OpenShift MCP            │
│ MCP Server (Go)  │ │ MCP Server (Go)  │ │ Server (Go)              │
│                  │ │                  │ │                          │
│ - query          │ │ - query_logs     │ │ - Pod logs               │
│ - query_range    │ │ - streams        │ │ - Cluster events         │
│ - alerts/rules   │ │ - fields         │ │ - Resource inspection    │
│ - cardinality    │ │ - hits           │ │ - Node metrics           │
│ - metrics        │ │ - facets         │ │ - Helm releases          │
│ - documentation  │ │ - documentation  │ │ - Observability toolset  │
└────────┬─────────┘ └────────┬─────────┘ └─────────┬────────────────┘
         │                    │                      │
         ▼                    ▼                      ▼
┌──────────────────┐ ┌──────────────────┐ ┌──────────────────────────┐
│ VictoriaMetrics  │ │ VictoriaLogs     │ │ OpenShift Clusters (2-3) │
│ (time-series DB) │ │ (log database)   │ │                          │
└──────────────────┘ └──────────────────┘ └──────────────────────────┘

         ┌──────────────────────────────────┐
         │ Incident Detection MCP (optional)│
         │                                  │
         │ - get_incidents                  │
         │ - Pre-correlated alert groupings │
         └───────────────┬──────────────────┘
                         ▼
         ┌──────────────────────────────────┐
         │ Cluster Observability Operator   │
         │ + in-cluster Prometheus          │
         │ + Alertmanager                   │
         └──────────────────────────────────┘
```

### Data Flow

**Reactive (user-initiated):** User asks a question in the chat UI &#8594; Backend retrieves session context &#8594; Prompt builder constructs LLM request with available tools &#8594; LLM reasons and issues tool calls &#8594; MCP orchestrator executes queries in parallel across VictoriaMetrics (metrics), VictoriaLogs (logs), and OpenShift (resources/events) servers &#8594; Results injected back into the LLM loop &#8594; Final answer streamed to the user with citations.

**Incident-enriched (with COO):** When the Incident Detection MCP server is available, the agent can call `get_incidents` to retrieve pre-correlated alert groupings &#8594; COO's temporal correlation engine has already identified which alerts are related and ranked affected components by criticality &#8594; Agent uses these grouped incidents as investigation starting points, querying VictoriaMetrics for underlying metrics, VictoriaLogs for application/audit/journald logs, and OpenShift MCP for events on the affected pods &#8594; Produces an enriched root cause narrative combining algorithmic alert grouping with LLM-driven cross-signal analysis.

**Proactive (automated):** Background scheduler triggers every 5 minutes &#8594; Queries VictoriaMetrics for threshold breaches (CPU >80%, memory pressure, OOM kills) &#8594; Optionally checks COO for active incidents to avoid duplicating already-grouped alerts &#8594; LLM investigates anomalies by pulling correlated logs from VictoriaLogs and events from OpenShift MCP &#8594; Operator receives a notification with root cause analysis and recommended actions.

## Key Features (v1)

| Category | Feature |
|---|---|
| **Data Access** | Live metric queries (VictoriaMetrics), log queries -- audit, journald, application (VictoriaLogs), pod/node inspection, event correlation, pre-correlated incident data (via COO) |
| **Intelligence** | Cross-signal correlation, incident-enriched investigation, contextual recommendations with citations, proactive anomaly detection |
| **UX** | Natural language chat, streaming responses, multi-turn conversations, multi-cluster awareness |
| **Infrastructure** | On-cluster inference (OpenShift AI), MCP-based tool orchestration (4 servers), multi-cluster support |

## Role of Cluster Observability Operator (COO)

The Cluster Observability Operator's Incident Detection feature provides a complementary data source that strengthens the agent's correlation capabilities. Rather than relying solely on the LLM to figure out which alerts are related, COO's temporal correlation engine algorithmically groups co-occurring alerts into incidents and ranks affected components by criticality.

**How COO enhances the agent:**

1. **Alert grouping as investigation seeds** -- `get_incidents` returns pre-correlated alert groups (e.g., "OOMKilled + HighMemoryUsage + PodRestarting are one incident affecting workload-controller"). The agent uses these as starting points instead of discovering correlations from scratch.
2. **Component ranking** -- COO identifies which components (e.g., etcd, ingress, workloads) are most impacted, letting the agent prioritize where to investigate first.
3. **Reduced hallucination risk** -- Alert grouping is algorithmic (not LLM-generated), providing a reliable foundation that the agent enriches with metrics (VictoriaMetrics), logs (VictoriaLogs), and events (OpenShift MCP).
4. **Dual data source coverage** -- COO uses in-cluster Prometheus/Alertmanager while VictoriaMetrics serves as the central metrics store. Together they provide broader observability than either alone.

**Important considerations:**

- COO's Incident Detection MCP server is currently a developer preview and requires OpenShift Lightspeed's custom auth header -- direct integration from a generic MCP client requires adapting the authentication flow
- Incident detection only processes alerts that fire *after* the feature is enabled; it has no historical view
- The agent is designed to work with or without COO -- when unavailable, the LLM performs correlation directly from raw signals

## Tech Stack

| Layer | Technology |
|---|---|
| Frontend | TypeScript, React, Vite (Perses plugin) |
| Backend | Python 3.12+, FastAPI, uv (package manager) |
| LLM Serving | vLLM on OpenShift AI 3.3 (Granite 3.x, Llama 3.x, or Mistral 3) |
| Tool Protocol | Model Context Protocol (MCP) |
| Data Sources | VictoriaMetrics (metrics), VictoriaLogs (logs), OpenShift API (events, resources) |
| MCP Servers | VictoriaMetrics MCP (Go), VictoriaLogs MCP (Go), OpenShift/Kubernetes MCP (Go), Incident Detection MCP (optional) |
| Deployment | OpenShift / Kubernetes |

## Prerequisites & Version Requirements

### Platform

| Component | Minimum Version | Notes |
|---|---|---|
| OpenShift Container Platform | 4.19+ | Required for OpenShift AI 3.x (3.0+ requires OCP 4.19+) |

### Model Serving (OpenShift AI)

| Component | Minimum Version | Notes |
|---|---|---|
| Red Hat OpenShift AI | 3.3 | Part of Red Hat AI 3.3 (Feb 2026). Includes enhanced tool calling for agentic workflows, vLLM inference engine, and model catalog with validated compressed models. |

### MCP Servers

| Component | Version / Source | Notes |
|---|---|---|
| [VictoriaMetrics MCP Server](https://github.com/VictoriaMetrics-Community/mcp-victoriametrics) | Latest release | Metrics: query, query_range, alerts, rules, cardinality, metrics discovery, documentation. Go 1.24+ to build from source; pre-built binaries and Docker images available. |
| [VictoriaLogs MCP Server](https://github.com/VictoriaMetrics-Community/mcp-victorialogs) | Latest release (v1.7.0+) | Logs: query_logs, streams, fields, hits, facets, documentation. Supports audit logs, journald, application logs. Go 1.24+ to build from source; pre-built binaries and Docker images available. |
| [OpenShift/Kubernetes MCP Server](https://github.com/openshift/openshift-mcp-server) | Latest release | Resources: pods, nodes, events, logs, namespaces, Helm, observability toolset. Go-based native binary; also available as npm/pip package and container image. No external dependencies. |
| [Incident Detection MCP Server](https://developers.redhat.com/articles/2025/10/09/integrate-incident-detection-openshift-lightspeed-mcp) | Developer preview | Optional. get_incidents tool for pre-correlated alert groupings. Requires COO 1.2.2+ and OpenShift Lightspeed 1.0.5+. See below. |

**Transport modes supported:** All four MCP servers support stdio, SSE, and streamable HTTP.

### Incident Detection (Optional)

Adds pre-correlated alert grouping via the Cluster Observability Operator. The agent can use grouped incidents as a starting point for deeper investigation across metrics, logs, and events.

| Component | Minimum Version | Notes |
|---|---|---|
| Cluster Observability Operator (COO) | 1.2.2+ (developer preview), 1.3+ (GA) | Incident detection groups related firing alerts into incidents using temporal correlation |
| OpenShift Lightspeed | 1.0.5+ | Required for MCP integration with incident detection |
| OpenShift Container Platform | 4.19+ | Required platform version (matches OpenShift AI 3.x requirement) |
| In-cluster Prometheus + Alertmanager | Default OCP stack | Incident detection uses in-cluster Prometheus, not VictoriaMetrics |

**Limitations:**
- The Incident Detection MCP server is designed for use with OpenShift Lightspeed and requires a custom authentication header (not a generic MCP client)
- Read-only, RBAC-scoped to the logged-in user's permissions
- Only groups alerts that fire *after* feature enablement; historical alerts are not included
- Uses in-cluster Prometheus data, not VictoriaMetrics -- both data sources must be running for full coverage

### Data Sources

| Component | Version | Notes |
|---|---|---|
| VictoriaMetrics | Any (single-node or cluster) | Central metrics store for time-series data; accessed via VictoriaMetrics MCP server |
| VictoriaLogs | Any (single-node or cluster) | Central log store for audit, journald, and application logs; accessed via VictoriaLogs MCP server |
| OpenShift clusters | 2-3 clusters for demo | Multi-cluster metrics flowing to VictoriaMetrics, logs flowing to VictoriaLogs |
