"""
Fetch KPIs for stablcurco3-2 / cpd namespace and write to a timestamped report file.

Sources:
  - VictoriaLogs MCP  → API call volumes, verb/status breakdown, active users
  - VictoriaMetrics MCP (tenant=1000) → pod status, deployments, container
                                         CPU/memory/restarts, PVC inventory

Usage:
    python fetch_kpis.py
    # Output: kpis_stablcurco3-2_cpd_YYYYMMDD_HHMMSS.txt

Note: tenant=1000 must be passed as a tool argument (not just URL param) to
      get the full metric catalog from vcpc-global-select.
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

# ── Credentials ───────────────────────────────────────────────────────────────

VLOGS_URL = (
    "https://vmauth-vcmp-auth-victoria-metrics.apps.vcmp.ws.vici.verizon.com/mcp"
)
VLOGS_TOKEN = (
    "eyJhbGsudyfgaieurygfkhfbvcreuaite76ft34yvdfvkcuayef76tg349fabderufgearhgf"
    "LCJ2ZXJzaW9uIjoiMSIsInN0dWZmIjoxNTE2MjM5MDIyfQ."
    "WLz02mk1B5BUPVSw64Ii4X48fvdCImuNNkL8EyYMVkE"
)

# Base URL only — tenant MUST be passed as a tool argument, not a URL param
VCPC_URL = (
    "https://vmauth-vcmp-auth-victoria-metrics.apps.vcmp.ws.vici.verizon.com/mcp"
)
VCPC_TOKEN = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJrfuis6eygwfd74q349fabderufgearhgf"
    "LCJ2ZXJzaW9uIjoiMSIsInN0dWZmIjoxNTE2MjM5MDIyfQ."
    "WLz02mk1B5BUPVSw64Ii4X48fvdCImuNNkL8EyYMVkE"
)
VCPC_TENANT = "1000"

# ── Target ────────────────────────────────────────────────────────────────────

CLUSTER   = "stablcurco3-2"
NAMESPACE = "cpd"
HOURS     = 24          # look-back window for audit log KPIs

# ── Helpers ───────────────────────────────────────────────────────────────────

def _factory(**kwargs) -> httpx.AsyncClient:
    """Bypass HTTPS_PROXY — MCP servers are internal."""
    for k in ("verify", "proxy", "proxies", "trust_env"):
        kwargs.pop(k, None)
    return httpx.AsyncClient(verify=False, proxy=None, trust_env=False, **kwargs)


def _rfc3339(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(content) -> dict:
    txt = content[0].text if hasattr(content[0], "text") else str(content[0])
    try:
        return json.loads(txt)
    except (json.JSONDecodeError, IndexError):
        return {}


def _fmt_number(n: int | float) -> str:
    return f"{int(n):,}"


def _fmt_bytes(b: float) -> str:
    for unit in ("B", "Ki", "Mi", "Gi", "Ti"):
        if b < 1024:
            return f"{b:.1f} {unit}"
        b /= 1024
    return f"{b:.1f} Pi"


def _pct(part: int, total: int) -> str:
    if total == 0:
        return "  0.0%"
    return f"{100 * part / total:5.1f}%"


def _results(data: dict) -> list[dict]:
    return data.get("data", {}).get("result", [])


def _val(item: dict) -> float:
    try:
        return float(item["value"][1])
    except (KeyError, IndexError, TypeError, ValueError):
        return 0.0


# ── Data fetchers ─────────────────────────────────────────────────────────────

async def fetch_vlogs_kpis(start: str, end: str) -> dict:
    """Fetch audit log KPIs from VictoriaLogs."""
    BASE = f'datacenter:="{CLUSTER}" AND objectRef.namespace:="{NAMESPACE}"'
    headers = {"Authorization": f"Bearer {VLOGS_TOKEN}"}
    result: dict = {}

    async with streamablehttp_client(
        VLOGS_URL, headers=headers, httpx_client_factory=_factory
    ) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()

            # 1. Total volume + hourly breakdown
            hits_resp = _parse(
                (await s.call_tool("hits", {"query": BASE, "start": start, "end": end, "step": "1h"})).content
            )
            hits_data = hits_resp.get("hits", [{}])[0] if hits_resp.get("hits") else {}
            result["total_events"]    = hits_data.get("total", 0)
            result["hourly_ts"]       = hits_data.get("timestamps", [])
            result["hourly_values"]   = hits_data.get("values", [])

            # 2. Field value distributions
            async def fv(field: str, limit: int = 20) -> list[dict]:
                data = _parse(
                    (await s.call_tool("field_values", {
                        "query": BASE, "field": field,
                        "start": start, "end": end, "limit": limit,
                    })).content
                )
                return [v for v in data.get("values", []) if v.get("hits", 0) > 0]

            result["verbs"]        = await fv("verb")
            result["status_codes"] = await fv("responseStatus.code")
            result["stages"]       = await fv("stage")
            result["log_levels"]   = await fv("level")

            # 3. Inventory fields
            async def fv_names(field: str, limit: int = 50) -> list[str]:
                data = _parse(
                    (await s.call_tool("field_values", {
                        "query": BASE, "field": field,
                        "start": start, "end": end, "limit": limit,
                    })).content
                )
                return [v["value"] for v in data.get("values", []) if v.get("value")]

            result["resources"]    = await fv_names("objectRef.resource", 50)
            result["users"]        = await fv_names("user.username", 50)
            result["object_names"] = await fv_names("objectRef.name", 50)

    return result


async def fetch_metrics_kpis() -> dict:
    """Fetch pod/container/deployment KPIs from VictoriaMetrics (tenant=1000)."""
    headers = {"Authorization": f"Bearer {VCPC_TOKEN}"}
    result: dict = {}
    NS = NAMESPACE
    CL = CLUSTER
    T  = VCPC_TENANT

    async def q(query: str) -> list[dict]:
        data = _parse(
            (await s.call_tool("query", {"query": query, "tenant": T})).content
        )
        return _results(data)

    async with streamablehttp_client(
        VCPC_URL, headers=headers, httpx_client_factory=_factory
    ) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()

            # ── Pod phase counts ──────────────────────────────────────────
            phase_counts: dict[str, int] = defaultdict(int)
            for item in await q(f'kube_pod_status_phase{{cluster="{CL}",namespace="{NS}"}}'):
                if _val(item) == 1:
                    phase_counts[item["metric"].get("phase", "Unknown")] += 1
            result["pod_phases"] = dict(phase_counts)
            result["total_pods"] = sum(phase_counts.values())

            # ── Deployment replica health ─────────────────────────────────
            deployments: dict[str, dict] = {}
            for item in await q(f'kube_deployment_spec_replicas{{cluster="{CL}",namespace="{NS}"}}'):
                name = item["metric"].get("deployment", "")
                deployments.setdefault(name, {})["desired"] = int(_val(item))
            for item in await q(f'kube_deployment_status_replicas_available{{cluster="{CL}",namespace="{NS}"}}'):
                name = item["metric"].get("deployment", "")
                deployments.setdefault(name, {})["available"] = int(_val(item))
            for item in await q(f'kube_deployment_status_replicas_unavailable{{cluster="{CL}",namespace="{NS}"}}'):
                name = item["metric"].get("deployment", "")
                deployments.setdefault(name, {})["unavailable"] = int(_val(item))
            result["deployments"] = deployments

            # ── Container restarts (top 30) ───────────────────────────────
            restarts = []
            for item in await q(f'kube_pod_container_status_restarts_total{{cluster="{CL}",namespace="{NS}"}}'):
                v = int(_val(item))
                if v > 0:
                    m = item["metric"]
                    restarts.append({
                        "pod":       m.get("pod", ""),
                        "container": m.get("container", ""),
                        "restarts":  v,
                    })
            result["top_restarts"] = sorted(restarts, key=lambda x: -x["restarts"])[:30]

            # ── Containers in waiting state ───────────────────────────────
            waiting = []
            for item in await q(f'kube_pod_container_status_waiting_reason{{cluster="{CL}",namespace="{NS}"}}'):
                if _val(item) == 1:
                    m = item["metric"]
                    waiting.append({
                        "pod":       m.get("pod", ""),
                        "container": m.get("container", ""),
                        "reason":    m.get("reason", ""),
                    })
            result["waiting_containers"] = waiting

            # ── Last terminated reason ────────────────────────────────────
            terminated = []
            for item in await q(f'kube_pod_container_status_last_terminated_reason{{cluster="{CL}",namespace="{NS}"}}'):
                if _val(item) == 1:
                    m = item["metric"]
                    terminated.append({
                        "pod":       m.get("pod", ""),
                        "container": m.get("container", ""),
                        "reason":    m.get("reason", ""),
                    })
            result["terminated_reasons"] = terminated

            # ── Top CPU consumers (millicores, instant rate) ──────────────
            cpu_items = await q(
                f'sort_desc(node_namespace_pod_container:container_cpu_usage_seconds_total:sum_irate'
                f'{{namespace="{NS}"}})'
            )
            result["top_cpu"] = [
                {
                    "container": item["metric"].get("container", ""),
                    "pod":       item["metric"].get("pod", ""),
                    "cores":     _val(item),
                }
                for item in cpu_items[:20]
            ]

            # ── Top memory consumers (working set) ────────────────────────
            mem_items = await q(
                f'sort_desc(container_memory_working_set_bytes'
                f'{{namespace="{NS}",container!="",container!="POD"}})'
            )
            result["top_memory"] = [
                {
                    "container": item["metric"].get("container", ""),
                    "pod":       item["metric"].get("pod", ""),
                    "bytes":     _val(item),
                }
                for item in mem_items[:20]
            ]

            # ── PVC inventory ─────────────────────────────────────────────
            pvcs = []
            for item in await q(
                f'kube_persistentvolumeclaim_info{{cluster="{CL}",namespace="{NS}"}}'
            ):
                m = item.get("metric", {})
                pvcs.append({
                    "pvc":          m.get("persistentvolumeclaim", ""),
                    "storageclass": m.get("storageclass", ""),
                    "volumename":   m.get("volumename", ""),
                })
            result["pvcs"] = sorted(pvcs, key=lambda x: x["pvc"])

    return result


# ── Report writer ─────────────────────────────────────────────────────────────

def write_report(path: Path, kpis: dict, metrics: dict, start: str, end: str) -> int:
    lines = 0

    def w(line: str = "") -> None:
        nonlocal lines
        path.open("a", encoding="utf-8").write(line + "\n")
        lines += 1

    path.write_text("", encoding="utf-8")

    total = kpis.get("total_events", 0)

    # ── Header ───────────────────────────────────────────────────────────────
    w("╔══════════════════════════════════════════════════════════════════════╗")
    w("║            KPI REPORT — AIOps Monitoring Assistant                  ║")
    w("╚══════════════════════════════════════════════════════════════════════╝")
    w()
    w(f"  Cluster   : {CLUSTER}")
    w(f"  Namespace : {NAMESPACE}")
    w(f"  Period    : {start}  →  {end}  ({HOURS}h)")
    w(f"  Generated : {datetime.now(timezone.utc).isoformat()}")
    w()

    # ── 1. Pod Status ─────────────────────────────────────────────────────────
    w("──────────────────────────────────────────────────────────────────────")
    w("  1. POD STATUS  (source: VictoriaMetrics kube-state-metrics)")
    w("──────────────────────────────────────────────────────────────────────")
    w()
    phases = metrics.get("pod_phases", {})
    total_pods = metrics.get("total_pods", 0)
    w(f"  Total pods : {_fmt_number(total_pods)}")
    w()
    phase_order = ["Running", "Pending", "Succeeded", "Failed", "Unknown"]
    all_phases  = phase_order + [p for p in phases if p not in phase_order]
    if phases:
        w(f"  {'Phase':<12}  {'Count':>6}  {'%':>7}")
        w(f"  {'─'*11}  {'─'*6}  {'─'*7}")
        for phase in all_phases:
            if phase in phases:
                cnt = phases[phase]
                flag = "  ⚠" if phase in ("Pending", "Failed", "Unknown") and cnt > 0 else ""
                w(f"  {phase:<12}  {cnt:>6}  {_pct(cnt, total_pods):>7}{flag}")
    else:
        w("  No data")
    w()

    # ── 2. Deployment Health ──────────────────────────────────────────────────
    deployments = metrics.get("deployments", {})
    w("──────────────────────────────────────────────────────────────────────")
    w("  2. DEPLOYMENT HEALTH")
    w("──────────────────────────────────────────────────────────────────────")
    w()
    if deployments:
        degraded = {n: d for n, d in deployments.items() if d.get("unavailable", 0) > 0}
        healthy  = {n: d for n, d in deployments.items() if d.get("unavailable", 0) == 0}
        w(f"  Total deployments : {len(deployments)}   "
          f"Healthy: {len(healthy)}   Degraded: {len(degraded)}")
        w()
        if degraded:
            w(f"  {'Deployment':<55}  {'Desired':>7}  {'Available':>9}  {'Unavailable':>11}")
            w(f"  {'─'*54}  {'─'*7}  {'─'*9}  {'─'*11}")
            for name, d in sorted(degraded.items()):
                w(f"  {name:<55}  {d.get('desired',0):>7}  {d.get('available',0):>9}  {d.get('unavailable',0):>11}  ⚠")
            w()
        w(f"  {'Deployment':<55}  {'Desired':>7}  {'Available':>9}")
        w(f"  {'─'*54}  {'─'*7}  {'─'*9}")
        for name, d in sorted(deployments.items()):
            w(f"  {name:<55}  {d.get('desired',0):>7}  {d.get('available',0):>9}")
    else:
        w("  No data")
    w()

    # ── 3. Container Restarts ─────────────────────────────────────────────────
    w("──────────────────────────────────────────────────────────────────────")
    w("  3. CONTAINER RESTARTS  (top 30 by restart count)")
    w("──────────────────────────────────────────────────────────────────────")
    w()
    restarts = metrics.get("top_restarts", [])
    if restarts:
        w(f"  {'Container':<35}  {'Pod':<55}  {'Restarts':>8}")
        w(f"  {'─'*34}  {'─'*54}  {'─'*8}")
        for r in restarts:
            w(f"  {r['container']:<35}  {r['pod']:<55}  {r['restarts']:>8}")
    else:
        w("  No restarts recorded")
    w()

    # ── 4. Waiting / Problem Containers ──────────────────────────────────────
    waiting   = metrics.get("waiting_containers", [])
    terminated = metrics.get("terminated_reasons", [])
    w("──────────────────────────────────────────────────────────────────────")
    w("  4. WAITING / PROBLEM CONTAINERS")
    w("──────────────────────────────────────────────────────────────────────")
    w()
    if waiting:
        # Group by reason
        by_reason: dict[str, list] = defaultdict(list)
        for c in waiting:
            by_reason[c["reason"]].append(c)
        for reason, items in sorted(by_reason.items()):
            w(f"  {reason}  ({len(items)})")
            for c in items:
                w(f"    pod={c['pod']}  container={c['container']}")
        w()
    else:
        w("  No containers currently waiting")
        w()
    if terminated:
        by_reason2: dict[str, list] = defaultdict(list)
        for c in terminated:
            by_reason2[c["reason"]].append(c)
        w("  Last terminated reasons:")
        for reason, items in sorted(by_reason2.items()):
            w(f"  {reason}  ({len(items)})")
            for c in items[:5]:
                w(f"    pod={c['pod']}  container={c['container']}")
            if len(items) > 5:
                w(f"    ... and {len(items)-5} more")
        w()

    # ── 5. Top CPU Consumers ──────────────────────────────────────────────────
    w("──────────────────────────────────────────────────────────────────────")
    w("  5. TOP CPU CONSUMERS  (instant rate, cores)")
    w("──────────────────────────────────────────────────────────────────────")
    w()
    cpu_list = metrics.get("top_cpu", [])
    if cpu_list:
        w(f"  {'Container':<35}  {'Pod':<55}  {'Cores':>8}  {'Bar'}")
        w(f"  {'─'*34}  {'─'*54}  {'─'*8}  {'─'*20}")
        max_c = max(c["cores"] for c in cpu_list) or 1
        for c in cpu_list:
            bar = "█" * int(20 * c["cores"] / max_c)
            w(f"  {c['container']:<35}  {c['pod']:<55}  {c['cores']:>8.3f}  {bar}")
    else:
        w("  No data")
    w()

    # ── 6. Top Memory Consumers ───────────────────────────────────────────────
    w("──────────────────────────────────────────────────────────────────────")
    w("  6. TOP MEMORY CONSUMERS  (working set bytes)")
    w("──────────────────────────────────────────────────────────────────────")
    w()
    mem_list = metrics.get("top_memory", [])
    if mem_list:
        w(f"  {'Container':<35}  {'Pod':<55}  {'Memory':>10}  {'Bar'}")
        w(f"  {'─'*34}  {'─'*54}  {'─'*10}  {'─'*20}")
        max_m = max(m["bytes"] for m in mem_list) or 1
        for m in mem_list:
            bar = "█" * int(20 * m["bytes"] / max_m)
            w(f"  {m['container']:<35}  {m['pod']:<55}  {_fmt_bytes(m['bytes']):>10}  {bar}")
    else:
        w("  No data")
    w()

    # ── 7. API Activity Summary ───────────────────────────────────────────────
    w("──────────────────────────────────────────────────────────────────────")
    w("  7. API ACTIVITY SUMMARY  (source: VictoriaLogs audit logs)")
    w("──────────────────────────────────────────────────────────────────────")
    w()
    w(f"  Total audit events (24h)  : {_fmt_number(total)}")
    w()
    ts_list = kpis.get("hourly_ts", [])
    v_list  = kpis.get("hourly_values", [])
    if ts_list and v_list:
        w("  Hourly breakdown:")
        w(f"  {'Hour (UTC)':<25}  {'Events':>10}  {'Bar'}")
        w(f"  {'─' * 24}  {'─' * 10}  {'─' * 30}")
        max_v = max(v_list) if v_list else 1
        for ts, v in zip(ts_list, v_list):
            bar = "█" * int(30 * v / max_v) if max_v else ""
            w(f"  {ts:<25}  {_fmt_number(v):>10}  {bar}")
    w()

    # ── 8. API Verb Distribution ──────────────────────────────────────────────
    w("──────────────────────────────────────────────────────────────────────")
    w("  8. API VERB DISTRIBUTION")
    w("──────────────────────────────────────────────────────────────────────")
    w()
    verbs = sorted(kpis.get("verbs", []), key=lambda x: -x["hits"])
    if verbs:
        w(f"  {'Verb':<15}  {'Count':>10}  {'%':>7}")
        w(f"  {'─' * 14}  {'─' * 10}  {'─' * 7}")
        for v in verbs:
            w(f"  {v['value']:<15}  {_fmt_number(v['hits']):>10}  {_pct(v['hits'], total):>7}")
    else:
        w("  No data")
    w()

    # ── 9. Response Status Codes ──────────────────────────────────────────────
    w("──────────────────────────────────────────────────────────────────────")
    w("  9. RESPONSE STATUS CODES")
    w("──────────────────────────────────────────────────────────────────────")
    w()
    codes = sorted(kpis.get("status_codes", []), key=lambda x: -x["hits"])
    if codes:
        w(f"  {'Code':<8}  {'Meaning':<25}  {'Count':>10}  {'%':>7}")
        w(f"  {'─' * 7}  {'─' * 24}  {'─' * 10}  {'─' * 7}")
        code_meaning = {
            "200": "OK", "201": "Created", "204": "No Content",
            "101": "Switching Protocols", "400": "Bad Request",
            "401": "Unauthorized", "403": "Forbidden", "404": "Not Found",
            "405": "Method Not Allowed", "409": "Conflict",
            "422": "Unprocessable Entity", "429": "Too Many Requests",
            "500": "Internal Server Error", "503": "Service Unavailable",
        }
        for c in codes:
            meaning = code_meaning.get(c["value"], "")
            w(f"  {c['value']:<8}  {meaning:<25}  {_fmt_number(c['hits']):>10}  {_pct(c['hits'], total):>7}")
        errors = sum(c["hits"] for c in codes if c["value"].startswith(("4", "5")))
        w()
        w(f"  Error rate (4xx+5xx) : {_fmt_number(errors)} / {_fmt_number(total)}  ({_pct(errors, total).strip()})")
    else:
        w("  No data")
    w()

    # ── 10. Audit Stages ──────────────────────────────────────────────────────
    stages = kpis.get("stages", [])
    if stages:
        w("──────────────────────────────────────────────────────────────────────")
        w("  10. AUDIT STAGES")
        w("──────────────────────────────────────────────────────────────────────")
        w()
        for st in sorted(stages, key=lambda x: -x["hits"]):
            w(f"  {st['value']:<30}  {_fmt_number(st['hits']):>10}  {_pct(st['hits'], total):>7}")
        w()

    # ── 11. K8s Resources Accessed ────────────────────────────────────────────
    w("──────────────────────────────────────────────────────────────────────")
    w(f"  11. K8s RESOURCES ACCESSED  ({HOURS}h)")
    w("──────────────────────────────────────────────────────────────────────")
    w()
    resources = kpis.get("resources", [])
    if resources:
        cols = 3
        for i in range(0, len(resources), cols):
            row = resources[i:i+cols]
            w("  " + "  ".join(f"{r:<35}" for r in row))
    else:
        w("  No data")
    w()

    # ── 12. Active Service Accounts / Users ───────────────────────────────────
    w("──────────────────────────────────────────────────────────────────────")
    w(f"  12. ACTIVE SERVICE ACCOUNTS / USERS  ({HOURS}h)")
    w("──────────────────────────────────────────────────────────────────────")
    w()
    users = kpis.get("users", [])
    if users:
        for u in users:
            w(f"  {u}")
    else:
        w("  No data")
    w()

    # ── 13. Active K8s Objects ────────────────────────────────────────────────
    obj_names = kpis.get("object_names", [])
    if obj_names:
        w("──────────────────────────────────────────────────────────────────────")
        w(f"  13. ACTIVE K8s OBJECTS  ({HOURS}h)")
        w("──────────────────────────────────────────────────────────────────────")
        w()
        for name in obj_names:
            w(f"  {name}")
        w()

    # ── 14. PVC Inventory ─────────────────────────────────────────────────────
    pvcs = metrics.get("pvcs", [])
    w("──────────────────────────────────────────────────────────────────────")
    w(f"  14. PVC INVENTORY  (source: VictoriaMetrics kube-state-metrics)")
    w("──────────────────────────────────────────────────────────────────────")
    w()
    w(f"  Total PVCs : {len(pvcs)}")
    w()
    if pvcs:
        w(f"  {'PVC Name':<55}  {'StorageClass':<15}  Volume")
        w(f"  {'─' * 54}  {'─' * 14}  {'─' * 36}")
        for pvc in pvcs:
            w(f"  {pvc['pvc']:<55}  {pvc['storageclass']:<15}  {pvc['volumename']}")
    w()

    # ── Footer ────────────────────────────────────────────────────────────────
    w("══════════════════════════════════════════════════════════════════════")
    w(f"  End of report   |   {lines + 2} lines written")
    w("══════════════════════════════════════════════════════════════════════")

    return lines


# ── Entry point ───────────────────────────────────────────────────────────────

async def main() -> None:
    now   = datetime.now(timezone.utc)
    end   = _rfc3339(now)
    start = _rfc3339(now - timedelta(hours=HOURS))

    print(f"Cluster   : {CLUSTER}")
    print(f"Namespace : {NAMESPACE}")
    print(f"Period    : {start}  →  {end}  ({HOURS}h)")
    print()

    print("Fetching audit log KPIs from VictoriaLogs …")
    kpis = await fetch_vlogs_kpis(start, end)
    print(f"  Total events : {_fmt_number(kpis.get('total_events', 0))}")
    print(f"  Verbs found  : {len(kpis.get('verbs', []))}")

    print("Fetching pod/container/deployment KPIs from VictoriaMetrics …")
    metrics = await fetch_metrics_kpis()
    print(f"  Total pods   : {metrics.get('total_pods', 0)}")
    print(f"  Deployments  : {len(metrics.get('deployments', {}))}")
    print(f"  PVCs found   : {len(metrics.get('pvcs', []))}")
    print(f"  Restarts     : {len(metrics.get('top_restarts', []))} containers with restarts")
    print(f"  Waiting      : {len(metrics.get('waiting_containers', []))} containers waiting")

    ts_str   = now.strftime("%Y%m%d_%H%M%S")
    out_path = Path(f"kpis_{CLUSTER}_{NAMESPACE}_{ts_str}.txt")

    print(f"\nWriting report → {out_path} …")
    lines = write_report(out_path, kpis, metrics, start, end)
    print(f"Done — {lines} lines written → {out_path.resolve()}")


if __name__ == "__main__":
    asyncio.run(main())
