import { useCallback, useEffect, useRef, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

// ── Types ──────────────────────────────────────────────────────────────────

interface LogVolumePoint { t: string; count: number }
interface MetricPoint { t: string; [series: string]: number | string }
interface AlertItem { name: string; state: string; labels: Record<string, string>; summary: string }
interface AlertsData { firing: number; pending: number; total: number; items: AlertItem[] }
interface TsdbData { total_series: number; total_label_pairs: number; top_metrics: { name: string; count: number }[] }
interface FacetField { field: string; values: { value: string; count: number }[] }
interface DashboardData {
  log_volume: LogVolumePoint[];
  alerts: AlertsData;
  tsdb_status: TsdbData;
  metric_chart: { query: string; data: MetricPoint[] };
  top_facets: FacetField[];
  time_range: { start: string; end: string };
}
interface Filters { clusters: string[]; namespaces: string[] }
interface LogEntry { ts: string; msg: string; datacenter: string; namespace: string; pod: string; level: string }
interface LogsData { logs: LogEntry[]; query: string; count: number }

// ── Colours ───────────────────────────────────────────────────────────────

const LINE_COLORS = ["#6366f1", "#10b981", "#f59e0b", "#ef4444", "#8b5cf6", "#06b6d4"];

// ── Small shared components ───────────────────────────────────────────────

function Panel({ title, children, className = "" }: { title: string; children: React.ReactNode; className?: string }) {
  return (
    <div className={`bg-gray-900 border border-gray-800 rounded-xl p-4 ${className}`}>
      <h3 className="text-xs font-semibold text-gray-400 uppercase tracking-wider mb-3">{title}</h3>
      {children}
    </div>
  );
}

function EmptyState({ message = "No data" }: { message?: string }) {
  return <div className="flex items-center justify-center h-full text-gray-600 text-sm">{message}</div>;
}

function Select({
  value, onChange, options, placeholder, disabled = false,
}: {
  value: string;
  onChange: (v: string) => void;
  options: string[];
  placeholder: string;
  disabled?: boolean;
}) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      disabled={disabled}
      className="text-sm bg-gray-800 border border-gray-700 rounded-lg px-3 py-1.5 text-gray-200 focus:border-indigo-500 focus:outline-none disabled:opacity-40 disabled:cursor-not-allowed"
    >
      <option value="">{placeholder}</option>
      {options.map((o) => (
        <option key={o} value={o}>{o}</option>
      ))}
    </select>
  );
}

// ── Log Volume Chart ──────────────────────────────────────────────────────

function LogVolumeChart({ data }: { data: LogVolumePoint[] }) {
  if (!data.length) return <EmptyState message="No log data" />;
  return (
    <ResponsiveContainer width="100%" height={180}>
      <BarChart data={data} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="#1f2937" />
        <XAxis dataKey="t" tick={{ fill: "#6b7280", fontSize: 11 }} tickLine={false} />
        <YAxis tick={{ fill: "#6b7280", fontSize: 11 }} tickLine={false} axisLine={false} />
        <Tooltip
          contentStyle={{ background: "#111827", border: "1px solid #374151", borderRadius: 8 }}
          labelStyle={{ color: "#d1d5db" }}
          itemStyle={{ color: "#a5b4fc" }}
        />
        <Bar dataKey="count" fill="#6366f1" radius={[3, 3, 0, 0]} />
      </BarChart>
    </ResponsiveContainer>
  );
}

// ── Alerts Panel ──────────────────────────────────────────────────────────

function AlertsPanel({ data }: { data: AlertsData }) {
  if (!data) return <EmptyState />;

  const stateColor = (s: string) =>
    s === "firing" ? "text-red-400 bg-red-950 border-red-800"
    : s === "pending" ? "text-yellow-400 bg-yellow-950 border-yellow-800"
    : "text-gray-400 bg-gray-800 border-gray-700";

  return (
    <div className="space-y-3 h-full">
      {/* Summary counts */}
      <div className="flex gap-3">
        <div className="flex-1 text-center bg-red-950 border border-red-800 rounded-lg py-2">
          <div className="text-xl font-bold text-red-400">{data.firing}</div>
          <div className="text-xs text-red-600">Firing</div>
        </div>
        <div className="flex-1 text-center bg-yellow-950 border border-yellow-800 rounded-lg py-2">
          <div className="text-xl font-bold text-yellow-400">{data.pending}</div>
          <div className="text-xs text-yellow-600">Pending</div>
        </div>
        <div className="flex-1 text-center bg-gray-800 border border-gray-700 rounded-lg py-2">
          <div className="text-xl font-bold text-gray-300">{data.total}</div>
          <div className="text-xs text-gray-500">Total</div>
        </div>
      </div>

      {/* Alert list */}
      <div className="space-y-1.5 max-h-36 overflow-y-auto">
        {data.items.length === 0 && (
          <p className="text-sm text-emerald-400 text-center py-2">✓ No active alerts</p>
        )}
        {data.items.map((a, i) => (
          <div key={i} className={`flex items-start gap-2 px-2.5 py-1.5 rounded-lg border text-xs ${stateColor(a.state)}`}>
            <span className="shrink-0 font-semibold">{a.state.toUpperCase()}</span>
            <span className="font-mono truncate">{a.name}</span>
            {a.summary && <span className="text-gray-500 truncate">{a.summary}</span>}
          </div>
        ))}
      </div>
    </div>
  );
}

// ── Metric Chart ──────────────────────────────────────────────────────────

function MetricChart({
  data, query, onQueryChange, onApply, loading,
}: {
  data: MetricPoint[];
  query: string;
  onQueryChange: (q: string) => void;
  onApply: () => void;
  loading: boolean;
}) {
  const seriesKeys = data.length > 0
    ? Object.keys(data[0]).filter((k) => k !== "t")
    : [];

  return (
    <div className="space-y-3">
      <div className="flex gap-2">
        <input
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && onApply()}
          placeholder="PromQL / MetricsQL expression"
          className="flex-1 text-sm bg-gray-800 border border-gray-700 rounded-lg px-3 py-1.5 text-gray-200 font-mono focus:border-indigo-500 focus:outline-none"
        />
        <button
          onClick={onApply}
          disabled={loading}
          className="px-4 py-1.5 text-sm bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {loading ? "Loading…" : "Apply"}
        </button>
      </div>

      {!data.length ? (
        <EmptyState message="No metric data" />
      ) : (
        <ResponsiveContainer width="100%" height={200}>
          <LineChart data={data} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#1f2937" />
            <XAxis dataKey="t" tick={{ fill: "#6b7280", fontSize: 11 }} tickLine={false} />
            <YAxis tick={{ fill: "#6b7280", fontSize: 11 }} tickLine={false} axisLine={false} />
            <Tooltip
              contentStyle={{ background: "#111827", border: "1px solid #374151", borderRadius: 8 }}
              labelStyle={{ color: "#d1d5db" }}
            />
            {seriesKeys.length > 1 && <Legend wrapperStyle={{ fontSize: 11, color: "#9ca3af" }} />}
            {seriesKeys.map((key, i) => (
              <Line
                key={key}
                type="monotone"
                dataKey={key}
                stroke={LINE_COLORS[i % LINE_COLORS.length]}
                dot={false}
                strokeWidth={2}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      )}
    </div>
  );
}

// ── TSDB Status ───────────────────────────────────────────────────────────

function TsdbPanel({ data }: { data: TsdbData }) {
  if (!data?.total_series) return <EmptyState />;
  return (
    <div className="space-y-3">
      <div className="flex gap-3">
        <div className="flex-1 text-center bg-indigo-950 border border-indigo-800 rounded-lg py-2">
          <div className="text-lg font-bold text-indigo-400">
            {data.total_series.toLocaleString()}
          </div>
          <div className="text-xs text-indigo-600">Total Series</div>
        </div>
        <div className="flex-1 text-center bg-gray-800 border border-gray-700 rounded-lg py-2">
          <div className="text-lg font-bold text-gray-300">
            {data.total_label_pairs.toLocaleString()}
          </div>
          <div className="text-xs text-gray-500">Label Pairs</div>
        </div>
      </div>
      {data.top_metrics.length > 0 && (
        <div className="space-y-1">
          <p className="text-xs text-gray-500">Top metrics by series count</p>
          {data.top_metrics.map((m, i) => (
            <div key={i} className="flex justify-between text-xs">
              <span className="font-mono text-gray-300 truncate max-w-[70%]">{m.name}</span>
              <span className="text-gray-500">{m.count.toLocaleString()}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ── Top Facets ────────────────────────────────────────────────────────────

function FacetsPanel({ data }: { data: FacetField[] }) {
  const [selected, setSelected] = useState(0);
  if (!data?.length) return <EmptyState message="No log facets" />;

  const field = data[Math.min(selected, data.length - 1)];
  const max = Math.max(...field.values.map((v) => v.count), 1);

  return (
    <div className="space-y-2">
      {/* Field tabs */}
      <div className="flex flex-wrap gap-1">
        {data.map((f, i) => (
          <button
            key={f.field}
            onClick={() => setSelected(i)}
            className={`text-xs px-2 py-0.5 rounded-full border transition-colors ${
              i === selected
                ? "bg-indigo-600 border-indigo-500 text-white"
                : "bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500"
            }`}
          >
            {f.field}
          </button>
        ))}
      </div>
      {/* Bar chart for selected field */}
      <ResponsiveContainer width="100%" height={160}>
        <BarChart
          layout="vertical"
          data={field.values}
          margin={{ top: 0, right: 40, left: 4, bottom: 0 }}
        >
          <XAxis type="number" hide domain={[0, max]} />
          <YAxis
            type="category"
            dataKey="value"
            tick={{ fill: "#9ca3af", fontSize: 11 }}
            tickLine={false}
            axisLine={false}
            width={90}
          />
          <Tooltip
            contentStyle={{ background: "#111827", border: "1px solid #374151", borderRadius: 8 }}
            labelStyle={{ color: "#d1d5db" }}
            itemStyle={{ color: "#a5b4fc" }}
          />
          <Bar dataKey="count" radius={[0, 3, 3, 0]}>
            {field.values.map((_, i) => (
              <Cell key={i} fill={LINE_COLORS[i % LINE_COLORS.length]} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

// ── Logs Panel ────────────────────────────────────────────────────────────

function LogsPanel({ data, loading, error }: { data: LogsData | null; loading: boolean; error?: string }) {
  if (loading) return <div className="flex items-center justify-center h-32 text-gray-500 text-sm animate-pulse">Loading logs…</div>;
  if (error) return <EmptyState message={`Failed to load logs: ${error}`} />;
  if (!data || data.logs.length === 0) return <EmptyState message="No logs found for this selection" />;

  const levelColor = (level: string) => {
    const l = level.toLowerCase();
    if (l === "error" || l === "err" || l === "fatal" || l === "crit") return "text-red-400";
    if (l === "warn" || l === "warning") return "text-yellow-400";
    if (l === "info" || l === "information") return "text-blue-400";
    if (l === "debug") return "text-gray-500";
    return "text-gray-400";
  };

  const fmtTs = (ts: string) => {
    if (!ts) return "—";
    // JS Date only handles up to millisecond precision; strip sub-ms digits
    const normalized = ts.replace(/(\.\d{3})\d+/, "$1");
    const d = new Date(normalized);
    if (isNaN(d.getTime())) return ts;
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  };

  return (
    <div className="space-y-1.5">
      <div className="text-xs text-gray-600 font-mono truncate">Query: {data.query} ({data.count} entries)</div>
      <div className="max-h-72 overflow-y-auto space-y-0.5 font-mono text-xs">
        {data.logs.map((entry, i) => (
          <div key={i} className="flex gap-2 py-0.5 px-1.5 rounded hover:bg-gray-800/60 group">
            <span className="shrink-0 text-gray-600 w-16">{fmtTs(entry.ts)}</span>
            {entry.level && (
              <span className={`shrink-0 w-12 font-semibold ${levelColor(entry.level)}`}>
                {entry.level.toUpperCase().slice(0, 5)}
              </span>
            )}
            {entry.namespace && (
              <span className="shrink-0 text-indigo-400/70 max-w-[10rem] truncate">{entry.namespace}</span>
            )}
            {entry.pod && (
              <span className="shrink-0 text-gray-600 max-w-[12rem] truncate">{entry.pod}</span>
            )}
            <span className="text-gray-300 truncate group-hover:whitespace-normal group-hover:break-all">{entry.msg}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

// ── Main DashboardPage ────────────────────────────────────────────────────

const TIME_RANGES = [
  { label: "15 min", hours: 0.25 },
  { label: "1 hour", hours: 1 },
  { label: "6 hours", hours: 6 },
  { label: "24 hours", hours: 24 },
];

export default function DashboardPage() {
  const [data, setData] = useState<DashboardData | null>(null);
  const [logsData, setLogsData] = useState<LogsData | null>(null);
  const [logsLoading, setLogsLoading] = useState(false);
  const [logsError, setLogsError] = useState("");
  const [filters, setFilters] = useState<Filters>({ clusters: [], namespaces: [] });
  const [loading, setLoading] = useState(false);
  const [nsLoading, setNsLoading] = useState(false);
  const [error, setError] = useState("");

  // Filter state
  const [cluster, setCluster] = useState("");
  const [namespace, setNamespace] = useState("");
  const [hours, setHours] = useState(1);
  const [metricQuery, setMetricQuery] = useState("up");
  const [pendingMetric, setPendingMetric] = useState("up");

  const refreshRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const dataAbortRef = useRef<AbortController | null>(null);
  const logsAbortRef = useRef<AbortController | null>(null);

  const fetchData = useCallback(async () => {
    dataAbortRef.current?.abort();
    dataAbortRef.current = new AbortController();
    const signal = dataAbortRef.current.signal;

    setLoading(true);
    setError("");
    try {
      const params = new URLSearchParams({
        hours: String(hours),
        cluster,
        namespace,
        metric: metricQuery,
        step: hours <= 1 ? "5m" : hours <= 6 ? "15m" : "1h",
      });
      const res = await fetch(`/api/dashboard?${params}`, { signal });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setData(await res.json());
    } catch (e: unknown) {
      if (e instanceof DOMException && e.name === "AbortError") return;
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [hours, cluster, namespace, metricQuery]);

  const fetchLogs = useCallback(async () => {
    logsAbortRef.current?.abort();
    logsAbortRef.current = new AbortController();
    const signal = logsAbortRef.current.signal;

    setLogsLoading(true);
    setLogsError("");
    try {
      const params = new URLSearchParams({ hours: String(hours), cluster, namespace, limit: "100" });
      const res = await fetch(`/api/dashboard/logs?${params}`, { signal });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setLogsData(await res.json());
    } catch (e: unknown) {
      if (e instanceof DOMException && e.name === "AbortError") return;
      setLogsData(null);
      setLogsError(e instanceof Error ? e.message : String(e));
    } finally {
      setLogsLoading(false);
    }
  }, [hours, cluster, namespace]);

  // Load clusters on mount
  useEffect(() => {
    fetch("/api/dashboard/filters")
      .then((r) => r.json())
      .then((f) => setFilters((prev) => ({ ...prev, clusters: f.clusters ?? [] })))
      .catch(() => {});
  }, []);

  // When cluster changes: load its namespaces and clear namespace selection
  useEffect(() => {
    setNamespace("");
    if (!cluster) {
      setFilters((prev) => ({ ...prev, namespaces: [] }));
      return;
    }
    setNsLoading(true);
    fetch(`/api/dashboard/filters?cluster=${encodeURIComponent(cluster)}`)
      .then((r) => r.json())
      .then((f) => setFilters((prev) => ({ ...prev, namespaces: f.namespaces ?? [] })))
      .catch(() => {})
      .finally(() => setNsLoading(false));
  }, [cluster]);

  // Fetch dashboard data on filter change + auto-refresh every 30s
  useEffect(() => {
    fetchData();
    fetchLogs();
    refreshRef.current = setInterval(() => { fetchData(); fetchLogs(); }, 30_000);
    return () => { if (refreshRef.current) clearInterval(refreshRef.current); };
  }, [fetchData, fetchLogs]);

  const applyMetric = () => {
    setMetricQuery(pendingMetric);
    // setMetricQuery causes fetchData to get a new ref → effect re-runs → fetches automatically
  };

  return (
    <div className="h-full overflow-y-auto px-4 py-4 space-y-4">
      {/* Filter bar */}
      <div className="flex flex-wrap items-center gap-2">
        <Select
          value={cluster}
          onChange={setCluster}
          options={filters.clusters}
          placeholder="All clusters"
        />
        <Select
          value={namespace}
          onChange={setNamespace}
          options={filters.namespaces}
          placeholder={
            !cluster
              ? "Select cluster first"
              : nsLoading
              ? "Loading namespaces…"
              : filters.namespaces.length === 0
              ? "No namespace data (node-level)"
              : "All namespaces"
          }
          disabled={!cluster || nsLoading}
        />
        <select
          value={hours}
          onChange={(e) => setHours(Number(e.target.value))}
          className="text-sm bg-gray-800 border border-gray-700 rounded-lg px-3 py-1.5 text-gray-200 focus:border-indigo-500 focus:outline-none"
        >
          {TIME_RANGES.map((r) => (
            <option key={r.hours} value={r.hours}>{r.label}</option>
          ))}
        </select>

        <button
          onClick={() => { fetchData(); fetchLogs(); }}
          disabled={loading}
          className="ml-auto flex items-center gap-1.5 px-3 py-1.5 text-sm bg-gray-800 hover:bg-gray-700 border border-gray-700 text-gray-300 rounded-lg transition-colors disabled:opacity-50"
        >
          <svg className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
          </svg>
          {loading ? "Loading…" : "Refresh"}
        </button>

        {error && <span className="text-xs text-red-400">{error}</span>}
      </div>

      {/* Row 1: Log Volume + Alerts */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <Panel title="Log Volume">
          <LogVolumeChart data={data?.log_volume ?? []} />
        </Panel>
        <Panel title="Alerts">
          <AlertsPanel data={data?.alerts ?? { firing: 0, pending: 0, total: 0, items: [] }} />
        </Panel>
      </div>

      {/* Row 2: Metric Chart */}
      <Panel title="Metric Explorer">
        <MetricChart
          data={data?.metric_chart?.data ?? []}
          query={pendingMetric}
          onQueryChange={setPendingMetric}
          onApply={applyMetric}
          loading={loading}
        />
      </Panel>

      {/* Row 3: TSDB Status + Top Facets */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <Panel title="TSDB Status">
          <TsdbPanel data={data?.tsdb_status ?? { total_series: 0, total_label_pairs: 0, top_metrics: [] }} />
        </Panel>
        <Panel title="Top Log Facets">
          <FacetsPanel data={data?.top_facets ?? []} />
        </Panel>
      </div>

      {/* Row 4: Log Entries */}
      <Panel title={`Log Entries${cluster ? ` — ${cluster}${namespace ? ` / ${namespace}` : ""}` : ""}`}>
        <LogsPanel data={logsData} loading={logsLoading} error={logsError} />
      </Panel>
    </div>
  );
}
