"""
Dashboard API — pre-fetches data from MCP tools for dashboard panels.

GET /api/dashboard
  Query params:
    hours=1         time range in hours (default 1)
    cluster=""      filter by cluster label / log field
    namespace=""    filter by namespace within the selected cluster
    metric="up"     PromQL query for the metric chart
    step="5m"       step for query_range and hits

GET /api/dashboard/filters
  Without ?cluster   → returns {clusters: [...]}
  With    ?cluster=X → returns {clusters: [...], namespaces: [...within X...]}
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Query

from servers.orchestrator import orchestrator

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/dashboard")


# ── Helpers ───────────────────────────────────────────────────────────────────

def _rfc3339(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _time_range(hours: float) -> tuple[str, str]:
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)
    return _rfc3339(start), _rfc3339(end)


def _parse(result: list[str]) -> object:
    if not result:
        return None
    try:
        return json.loads(result[0])
    except (json.JSONDecodeError, IndexError):
        return result[0] if result else None


async def _call(tool: str, args: dict, *, server: str | None = None, timeout: float = 10.0) -> object:
    try:
        raw = await asyncio.wait_for(orchestrator.call_tool(tool, args, server=server), timeout=timeout)
        log.info("Tool %r → %d items; preview: %s", tool, len(raw), (raw[0][:300] if raw else "<empty>"))
        return _parse(raw)
    except asyncio.TimeoutError:
        log.warning("Dashboard tool %r timed out after %.1fs", tool, timeout)
        return None
    except Exception as exc:
        log.warning("Dashboard tool %r failed: %s", tool, exc)
        return None


def _metric_query(base: str, cluster: str, namespace: str) -> str:
    """Inject cluster / namespace label filters into a PromQL expression.
    vcpc metrics use 'datacenter' as the cluster identifier (not 'cluster').
    """
    filters: list[str] = []
    if cluster:
        filters.append(f'datacenter="{cluster}"')
    if namespace:
        filters.append(f'namespace="{namespace}"')
    if not filters:
        return base
    label_str = ",".join(filters)
    if "{" in base:
        return base.rstrip().rstrip("}") + f",{label_str}}}"
    return f"{base}{{{label_str}}}"


def _log_query(base: str, cluster: str, namespace: str) -> str:
    """
    Build a LogsQL expression using exact-match field filters (field:="value").
    The := operator matches the full field value as a literal string, which
    correctly handles values containing dashes, dots, and other punctuation.
    Stream selectors {field="value"} only work for indexed stream labels —
    cluster/namespace here are regular fields so := is the right operator.
    """
    parts = []
    if base and base != "*":
        parts.append(base)
    if cluster:
        parts.append(f'datacenter:="{cluster}"')
    if namespace:
        # kubernetes.namespace covers pod logs; the pod="ns/name" phrase covers kubelet/node logs
        # where the field is empty. Use 'pod="ns/' to anchor to namespace start and avoid
        # substring matches (e.g. "test/" matching "aiops-test/").
        parts.append(f'(kubernetes.namespace:="{namespace}" OR objectRef.namespace:="{namespace}" OR \'pod="{namespace}/\')')
    return " AND ".join(parts) if parts else "*"


# ── Normalisers ───────────────────────────────────────────────────────────────

def _norm_log_volume(raw: object) -> list[dict]:
    """
    VictoriaLogs hits response shape:
    {"hits": [{"fields": {}, "timestamps": [...], "values": [...], "total": N}]}
    timestamps and values are parallel arrays — zip them into chart points.
    """
    if not isinstance(raw, dict):
        return []
    series_list = raw.get("hits", [])
    if not series_list:
        return []
    # Merge all series (usually just one when no field grouping) by timestamp
    merged: dict[str, int] = {}
    for series in series_list:
        timestamps = series.get("timestamps", [])
        values = series.get("values", [])
        for ts, val in zip(timestamps, values):
            try:
                label = datetime.fromisoformat(ts.replace("Z", "+00:00")).strftime("%H:%M")
            except Exception:
                label = ts
            merged[label] = merged.get(label, 0) + int(val)
    return [{"t": t, "count": c} for t, c in merged.items()]


def _norm_metric_chart(raw: object) -> list[dict]:
    if not isinstance(raw, dict):
        return []
    result_list = raw.get("data", {}).get("result", [])
    if not isinstance(result_list, list):
        return []
    merged: dict[int, dict] = {}
    for series in result_list:
        if not isinstance(series, dict):
            continue
        labels = series.get("metric", {})
        name = labels.get("__name__") or labels.get("job") or str(labels)[:40]
        for point in series.get("values", []):
            try:
                ts, val = point[0], point[1]
                ts = int(ts)
                if ts not in merged:
                    merged[ts] = {"t": datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%H:%M")}
                merged[ts][name] = float(val)
            except (ValueError, TypeError, IndexError):
                continue
    return [merged[k] for k in sorted(merged)]


def _norm_alerts(raw: object) -> dict:
    """
    Normalise alerts from a PromQL ALERTS{} instant query result (vcpc `query` tool).

    Why not the dedicated `alerts` MCP tool?
    The `alerts` tool queries the Alertmanager HTTP API (/api/v1/alerts). In this
    environment Alertmanager either is not reachable via MCP or returns empty.
    The `ALERTS` time series is recorded directly by VictoriaMetrics from alerting
    rules and reliably returns all active/pending alerts with full label data.

    To switch back to Alertmanager in the future:
      1. Replace the `query` call below with:
           _call("alerts", {"state": "all", "limit": 200})
      2. Replace this normaliser body with the Alertmanager format:
           alerts = raw.get("data", {}).get("alerts", raw.get("alerts", []))
           for a in alerts:
               items.append({
                   "name": a.get("labels", {}).get("alertname", "?"),
                   "state": a.get("status", {}).get("state", "unknown"),
                   "severity": a.get("labels", {}).get("severity", ""),
                   "namespace": a.get("labels", {}).get("namespace", ""),
                   "labels": a.get("labels", {}),
                   "summary": a.get("annotations", {}).get("summary", ""),
               })
    """
    items: list[dict] = []
    if not isinstance(raw, dict):
        return {"firing": 0, "pending": 0, "total": 0, "items": []}
    results = raw.get("data", {}).get("result", [])
    for r in results:
        if not isinstance(r, dict):
            continue
        labels = r.get("metric", {})
        name = labels.get("alertname", "?")
        state = labels.get("alertstate", "unknown")
        # Skip Watchdog — it's a heartbeat alert, always firing, not actionable
        if name == "Watchdog":
            continue
        items.append({
            "name": name,
            "state": state,
            "severity": labels.get("severity", ""),
            "namespace": labels.get("namespace", ""),
            "labels": labels,
            "summary": "",
        })
    firing = sum(1 for a in items if a["state"] == "firing")
    pending = sum(1 for a in items if a["state"] == "pending")
    return {"firing": firing, "pending": pending, "total": len(items), "items": items}


def _norm_tsdb(raw: object) -> dict:
    if not isinstance(raw, dict):
        return {}
    data = raw.get("data", raw)
    return {
        "total_series": data.get("totalSeries", data.get("total_series", 0)),
        "total_label_pairs": data.get("totalLabelValuePairs", 0),
        "top_metrics": [
            {"name": e.get("name", ""), "count": e.get("value", 0)}
            for e in data.get("seriesCountByMetricName", [])[:8]
        ],
    }


_FACET_SKIP = {
    # VictoriaLogs internal / low-value metadata fields
    "stream", "stream_id", "_stream", "_stream_id",
    "time", "_time", "timestamp",
    "dissect_key2", "dissect_key1",
    "eventcreated", "event.created",
    "log.offset", "log.file.path",
    "input_type", "source", "type",
}


def _norm_facets(raw: object) -> list[dict]:
    if isinstance(raw, dict):
        raw = raw.get("fields", raw.get("facets", []))
    if not isinstance(raw, list):
        return []
    out = []
    for f in raw:  # scan all returned fields, not just first 5
        field_name = f.get("name", f.get("field_name", ""))
        if not field_name or field_name in _FACET_SKIP or field_name.startswith(("_", "journald.", "dissect.")):
            continue
        values = [
            {"value": v.get("value", v.get("field_value", "")), "count": int(v.get("hits", v.get("count", 0)))}
            for v in f.get("values", [])[:6]
        ]
        if values:
            out.append({"field": field_name, "values": values})
        if len(out) == 5:
            break
    return out


def _extract_label_values(raw: object) -> list[str]:
    if isinstance(raw, dict):
        return sorted(str(v) for v in raw.get("data", []) if v)
    if isinstance(raw, list):
        return sorted(str(v) for v in raw if v)
    return []


def _extract_query_namespaces(raw: object) -> list[str]:
    """Extract unique namespace label values from a PromQL instant_query result."""
    if not isinstance(raw, dict):
        return []
    return [r["metric"]["namespace"] for r in raw.get("data", {}).get("result", []) if r.get("metric", {}).get("namespace")]


def _extract_field_values(raw: object) -> list[str]:
    if isinstance(raw, dict):
        raw = raw.get("values", [])
    if isinstance(raw, list):
        return sorted(e.get("value", "") for e in raw if e.get("value"))
    return []


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("")
async def get_dashboard(
    hours: float = Query(default=1.0, ge=0.1, le=168),
    cluster: str = Query(default=""),
    namespace: str = Query(default=""),
    metric: str = Query(default="up"),
    step: str = Query(default="5m"),
):
    start, end = _time_range(hours)

    m_query = _metric_query(metric, cluster, namespace)
    l_query = _log_query("*", cluster, namespace)

    log_vol_raw, alerts_raw, tsdb_raw, metric_raw, facets_raw = await asyncio.gather(
        _call("hits", {"query": l_query, "start": start, "end": end, "step": step}, server="vlogs"),
        _call("query", {"query": _metric_query("ALERTS{alertstate=~'firing|pending'}", cluster, namespace)}, server="vcpc"),
        _call("tsdb_status", {}),
        _call("query_range", {"query": m_query, "start": start, "end": end, "step": step}),
        _call("facets", {"query": l_query, "start": start, "end": end, "limit": 6}, server="vlogs", timeout=20.0),
    )

    return {
        "log_volume": _norm_log_volume(log_vol_raw),
        "alerts": _norm_alerts(alerts_raw),
        "tsdb_status": _norm_tsdb(tsdb_raw),
        "metric_chart": {"query": m_query, "data": _norm_metric_chart(metric_raw)},
        "top_facets": _norm_facets(facets_raw),
        "time_range": {"start": start, "end": end},
    }


@router.get("/logs")
async def get_logs(
    hours: float = Query(default=1.0, ge=0.1, le=168),
    cluster: str = Query(default=""),
    namespace: str = Query(default=""),
    limit: int = Query(default=100, ge=1, le=500),
):
    """Return recent log entries matching the given cluster/namespace filters."""
    start, end = _time_range(hours)
    l_query = _log_query("*", cluster, namespace)
    raw = await orchestrator.call_tool("query", {"query": l_query, "start": start, "end": end, "limit": limit}, server="vlogs")
    entries: list[dict] = []
    if raw:
        for line in raw:
            for ndjson_line in (line or "").splitlines():
                ndjson_line = ndjson_line.strip()
                if not ndjson_line:
                    continue
                try:
                    obj = json.loads(ndjson_line)
                    if not isinstance(obj, dict):
                        entries.append({"ts": "", "msg": str(obj), "datacenter": "", "namespace": "", "pod": "", "level": ""})
                        continue
                    entries.append({
                        "ts": obj.get("_time", obj.get("timestamp", "")),
                        "msg": obj.get("_msg", obj.get("message", str(obj))),
                        "datacenter": obj.get("datacenter", obj.get("cluster", "")),
                        "namespace": obj.get("kubernetes.namespace", obj.get("objectRef.namespace", "")),
                        "pod": obj.get("kubernetes.pod.name", obj.get("pod", "")),
                        "level": obj.get("level", obj.get("severity", "")),
                    })
                except (json.JSONDecodeError, ValueError):
                    if ndjson_line:
                        entries.append({"ts": "", "msg": ndjson_line, "datacenter": "", "namespace": "", "pod": "", "level": ""})
    return {"logs": entries, "query": l_query, "count": len(entries)}


@router.get("/debug/tools")
async def debug_tools():
    """List all tools discovered from MCP servers — shows names, descriptions, and input schemas."""
    return {"tools": orchestrator.list_all_tools()}


@router.get("/debug/query")
async def debug_query(hours: float = Query(default=1.0), q: str = Query(default="*"), limit: int = Query(default=5)):
    """Return raw MCP query (log entries) response for debugging — shows actual field names."""
    start, end = _time_range(hours)
    try:
        raw = await orchestrator.call_tool("query", {"query": q, "start": start, "end": end, "limit": limit}, server="vlogs")
    except Exception as exc:
        return {"error": str(exc), "raw": None}
    # Parse NDJSON so the response is readable JSON
    entries = []
    for block in (raw or []):
        for line in (block or "").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                entries.append({"_raw": line})
    return {"count": len(entries), "entries": entries, "raw_blocks": raw}


@router.get("/debug/facets")
async def debug_facets(
    cluster: str = Query(default=""),
    namespace: str = Query(default=""),
    hours: float = Query(default=1.0),
):
    """Return raw facets response — shows which fields vlogs returns before skip filtering."""
    start, end = _time_range(hours)
    q = _log_query("*", cluster, namespace)
    try:
        raw = await asyncio.wait_for(
            orchestrator.call_tool("facets", {"query": q, "start": start, "end": end, "limit": 6}, server="vlogs"),
            timeout=20.0,
        )
    except Exception as exc:
        return {"query": q, "error": str(exc), "raw": None, "parsed": None}
    parsed = _parse(raw)
    return {"query": q, "raw": raw, "parsed": parsed}


@router.get("/debug/hits")
async def debug_hits(hours: float = Query(default=1.0), query: str = Query(default="*")):
    """Return raw MCP hits response for debugging."""
    start, end = _time_range(hours)
    raw = await orchestrator.call_tool("hits", {"query": query, "start": start, "end": end, "step": "5m"}, server="vlogs")
    return {"raw": raw}


@router.get("/debug/vcpc-query")
async def debug_vcpc_query(q: str = Query(default="group by (namespace) (kube_pod_info)")):
    """Run an arbitrary PromQL instant query against vcpc and return the raw result."""
    try:
        raw = await asyncio.wait_for(orchestrator.call_tool("query", {"query": q}, server="vcpc"), timeout=20.0)
    except asyncio.TimeoutError:
        return {"error": "timed out", "raw": None}
    except Exception as exc:
        return {"error": str(exc), "raw": None}
    parsed = _parse(raw)
    namespaces = _extract_query_namespaces(parsed)
    return {"query": q, "namespaces": namespaces, "raw": raw}


@router.get("/debug/label-values")
async def debug_label_values(
    cluster: str = Query(default=""),
    label: str = Query(default="namespace"),
):
    """Return raw label_values response from vcpc for a given cluster and label."""
    args: dict = {"label_name": label, "limit": 200}
    if cluster:
        args["match"] = f'{{datacenter="{cluster}"}}'
    try:
        raw = await asyncio.wait_for(
            orchestrator.call_tool("label_values", args),
            timeout=35.0,
        )
    except asyncio.TimeoutError:
        return {"error": "timed out", "raw": None}
    except Exception as exc:
        return {"error": str(exc), "raw": None}
    parsed = _parse(raw)
    return {"args": args, "raw": raw, "parsed_type": type(parsed).__name__, "parsed": parsed}


@router.get("/debug/field-values")
async def debug_field_values(
    cluster: str = Query(default=""),
    field: str = Query(default="kubernetes.namespace"),
    hours: float = Query(default=6.0),
):
    """Return raw field_values response from vlogs for a given cluster and field."""
    start, end = _time_range(hours)
    query = f'datacenter:="{cluster}"' if cluster else "*"
    try:
        raw = await asyncio.wait_for(
            orchestrator.call_tool("field_values", {"query": query, "field": field, "start": start, "end": end, "limit": 50}, server="vlogs"),
            timeout=35.0,
        )
    except asyncio.TimeoutError:
        return {"error": "timed out", "raw": None}
    except Exception as exc:
        return {"error": str(exc), "raw": None}
    parsed = _parse(raw)
    return {"raw": raw, "parsed_type": type(parsed).__name__, "parsed": parsed}


@router.get("/debug/log-fields")
async def debug_log_fields(hours: float = Query(default=1.0)):
    """Show all field names and stream field names present in logs."""
    start, end = _time_range(hours)
    fields_raw, stream_fields_raw, cluster_field_raw, cluster_stream_raw = await asyncio.gather(
        _call("field_names", {"query": "*", "start": start, "end": end, "limit": 50}, server="vlogs"),
        _call("stream_field_names", {"query": "*", "start": start, "end": end}, server="vlogs"),
        _call("field_values", {"query": "*", "field": "cluster", "start": start, "end": end, "limit": 20}, server="vlogs"),
        _call("stream_field_values", {"query": "*", "field": "cluster", "start": start, "end": end, "limit": 20}, server="vlogs"),
    )
    return {
        "field_names": fields_raw,
        "stream_field_names": stream_fields_raw,
        "cluster_via_field_values": cluster_field_raw,
        "cluster_via_stream_field_values": cluster_stream_raw,
    }


@router.get("/debug/filters")
async def debug_filters(
    cluster: str = Query(default=""),
    namespace: str = Query(default=""),
    metric: str = Query(default="up"),
    hours: float = Query(default=1.0),
):
    """Show the constructed queries and raw hits/metric results for given filters."""
    start, end = _time_range(hours)
    m_query = _metric_query(metric, cluster, namespace)
    l_query = _log_query("*", cluster, namespace)

    hits_raw, metric_raw = await asyncio.gather(
        _call("hits", {"query": l_query, "start": start, "end": end, "step": "5m"}, server="vlogs"),
        _call("query_range", {"query": m_query, "start": start, "end": end, "step": "5m"}),
    )

    return {
        "constructed": {"log_query": l_query, "metric_query": m_query},
        "hits_raw": hits_raw,
        "metric_series_count": len((metric_raw or {}).get("data", {}).get("result", [])),
    }


@router.get("/filters")
async def get_filters(cluster: str = Query(default="")):
    """
    Clusters: union of vcpc (metrics) + vlogs (logs) — catches clusters that
              have logs but no metrics and vice-versa.
    Namespaces: vcpc only — vlogs namespace fields are unreliable for
                node-level clusters (empty field on all entries).

    Without ?cluster   → returns available clusters only.
    With    ?cluster=X → also returns namespaces within that cluster.
    """
    cl_start, cl_end = _time_range(6)
    # Use a wider window for namespace discovery so infrequently-active namespaces
    # (e.g. aiops-test on logs-only clusters like stablrebco4) are not missed.
    ns_start, ns_end = _time_range(48)

    if cluster:
        cl_metric_raw, cl_log_raw, ns_vcpc_raw, ns_k8s_raw, ns_audit_raw, ns_pod_raw = await asyncio.gather(
            _call("label_values", {"label_name": "cluster", "limit": 100}),
            _call("field_values", {"query": "*", "field": "datacenter", "start": cl_start, "end": cl_end, "limit": 100}, server="vlogs"),
            _call("label_values", {
                "label_name": "namespace",
                "match": f'{{datacenter="{cluster}"}}',
                "limit": 500,
            }, timeout=30.0),
            _call("field_values", {
                "query": f'datacenter:="{cluster}"',
                "field": "kubernetes.namespace",
                "start": ns_start, "end": ns_end, "limit": 500,
            }, server="vlogs", timeout=30.0),
            _call("field_values", {
                "query": f'datacenter:="{cluster}"',
                "field": "objectRef.namespace",
                "start": ns_start, "end": ns_end, "limit": 500,
            }, server="vlogs", timeout=30.0),
            # kube_pod_info catches namespaces that have pod metrics but don't appear
            # in label_values (e.g. aiops-test on stablrebco4)
            _call("query", {
                "query": f'group by (namespace) (kube_pod_status_phase{{datacenter="{cluster}"}})',
            }, server="vcpc", timeout=15.0),
        )
        namespaces = sorted(
            ns for ns in set(
                _extract_label_values(ns_vcpc_raw)
                + _extract_field_values(ns_k8s_raw)
                + _extract_field_values(ns_audit_raw)
                + _extract_query_namespaces(ns_pod_raw)
            )
            if ns and not ns.startswith(("openshift-debug-", "openshift-must-gather-"))
        )
    else:
        cl_metric_raw, cl_log_raw = await asyncio.gather(
            _call("label_values", {"label_name": "cluster", "limit": 100}),
            _call("field_values", {"query": "*", "field": "datacenter", "start": cl_start, "end": cl_end, "limit": 100}, server="vlogs"),
        )
        namespaces = []

    clusters = sorted(set(_extract_label_values(cl_metric_raw) + _extract_field_values(cl_log_raw)))
    return {"clusters": clusters, "namespaces": namespaces}
