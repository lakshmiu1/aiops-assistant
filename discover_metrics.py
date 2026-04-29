"""
Discover available metric names on vcpc-global-select for
cluster=stablcurco3-2, namespace=cpd.
"""
from __future__ import annotations

import asyncio
import json

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

VCPC_URL = (
    "https://vmauth-vcmp-auth-victoria-metrics.apps.vcmp.ws.vici.verizon.com/mcp"
)
VCPC_TENANT = "1000"
VCPC_TOKEN = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJrfuis6eygwfd74q349fabderufgearhgf"
    "LCJ2ZXJzaW9uIjoiMSIsInN0dWZmIjoxNTE2MjM5MDIyfQ."
    "WLz02mk1B5BUPVSw64Ii4X48fvdCImuNNkL8EyYMVkE"
)

CLUSTER   = "stablcurco3-2"
NAMESPACE = "cpd"


def _factory(**kwargs) -> httpx.AsyncClient:
    for k in ("verify", "proxy", "proxies", "trust_env"):
        kwargs.pop(k, None)
    return httpx.AsyncClient(verify=False, proxy=None, trust_env=False, **kwargs)


def _parse(content) -> dict:
    txt = content[0].text if hasattr(content[0], "text") else str(content[0])
    try:
        return json.loads(txt)
    except Exception:
        return {}


def sep(title: str) -> None:
    print(f"\n{'='*70}\n  {title}\n{'='*70}\n")


async def main() -> None:
    headers = {"Authorization": f"Bearer {VCPC_TOKEN}"}

    async with streamablehttp_client(
        VCPC_URL, headers=headers, httpx_client_factory=_factory
    ) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()

            # ── 1. List tools ──────────────────────────────────────────────
            sep("AVAILABLE TOOLS on vcpc-global-select")
            tools = (await s.list_tools()).tools
            for t in tools:
                print(f"  {t.name}")
                print(f"    desc  : {t.description}")
                print(f"    schema: {json.dumps(t.inputSchema, indent=10)}\n")

            # ── 2. Discover metric names via label_values(__name__) ────────
            sep(f"METRIC NAMES  (label_values __name__  cluster={CLUSTER}  namespace={NAMESPACE})")
            try:
                data = _parse((await s.call_tool("label_values", {
                    "label_name": "__name__",
                    "match": f'{{cluster="{CLUSTER}",namespace="{NAMESPACE}"}}',
                    "limit": 500,
                    "tenant": VCPC_TENANT,
                })).content)
                names = data.get("data", data) if isinstance(data, dict) else data
                if isinstance(names, list):
                    print(f"  Found {len(names)} metric names:\n")
                    for n in sorted(names):
                        print(f"  {n}")
                else:
                    print(json.dumps(data, indent=2))
            except Exception as e:
                print(f"  label_values failed: {e}")

                # Fallback: series endpoint
                sep("FALLBACK: series  match={cluster,namespace}")
                try:
                    data = _parse((await s.call_tool("series", {
                        "match": f'{{cluster="{CLUSTER}",namespace="{NAMESPACE}"}}',
                        "limit": 20,
                        "tenant": VCPC_TENANT,
                    })).content)
                    # Extract unique __name__ values
                    results = data.get("data", [])
                    names = sorted({m.get("__name__", "") for m in results if m.get("__name__")})
                    print(f"  Sample __name__ values ({len(names)} unique from first 20 series):\n")
                    for n in names:
                        print(f"  {n}")
                    print("\n  (first 3 raw series for label schema):")
                    for m in results[:3]:
                        print(f"  {json.dumps(m, indent=4)}")
                except Exception as e2:
                    print(f"  series failed: {e2}")

            # ── 3. Sample one pod metric to see label schema ───────────────
            sep(f"SAMPLE: kube_pod_info  (3 results)")
            try:
                data = _parse((await s.call_tool("query", {
                    "query": f'kube_pod_info{{cluster="{CLUSTER}",namespace="{NAMESPACE}"}}',
                    "tenant": VCPC_TENANT,
                })).content)
                results = data.get("data", {}).get("result", [])
                print(f"  Total pods visible: {len(results)}\n")
                print("  Label schema (first result):")
                if results:
                    print(json.dumps(results[0]["metric"], indent=4))
                print("\n  First 3 pods:")
                for item in results[:3]:
                    m = item["metric"]
                    print(f"  pod={m.get('pod','?')}  node={m.get('node','?')}  created_by={m.get('created_by_kind','?')}/{m.get('created_by_name','?')}")
            except Exception as e:
                print(f"  kube_pod_info failed: {e}")


if __name__ == "__main__":
    asyncio.run(main())
