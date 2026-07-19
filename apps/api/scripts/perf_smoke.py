"""Load smoke for POST /query — the truth about where the query path spends
time under concurrency.

The canonical harness is infra/k6/query_smoke.js. This is the dependency-free
fallback (k6 is a standalone binary and was not installable in the build
environment): it seeds a TEAM-plan workspace with an ingested corpus, then
drives `concurrency` simultaneous /query calls with httpx and reports the real
P50/P95/P99. Same intent as the k6 script — measure, do not optimize.

Assumes the API and worker are already running against the dev databases with
FORGELOOP_LLM_PROVIDER=canned (so the numbers reflect OUR pipeline, not an
LLM). Run via scripts that set that up, or `make k6-smoke`.
"""

import asyncio
import statistics
import sys
import time
from pathlib import Path

import httpx

API = "http://localhost:8000"
ORG = "org_perf"
HEADERS = {"X-Dev-Org-Id": ORG, "X-Dev-User-Id": "user_perf", "X-Dev-Role": "owner"}
CORPUS = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "corpus"

TOTAL_REQUESTS = 300
CONCURRENCY = 50


async def _set_team_plan() -> None:
    # Webhook-free: write the entitlement row directly (test/seed helper path).
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.db import get_sessionmaker
    from app.models import Organization, OrgBilling

    async with get_sessionmaker()() as session:
        await session.execute(pg_insert(Organization).values(id=ORG).on_conflict_do_nothing())
        values = {"plan": "team", "status": "active", "seats": 5}
        await session.execute(
            pg_insert(OrgBilling)
            .values(org_id=ORG, **values)
            .on_conflict_do_update(index_elements=[OrgBilling.org_id], set_=values)
        )
        await session.commit()


async def _seed_workspace(client: httpx.AsyncClient) -> str:
    workspace_id = (
        await client.post("/workspaces", json={"name": "perf", "mode": "docs_qa"})
    ).json()["id"]
    upload = await client.post(
        f"/workspaces/{workspace_id}/documents",
        files={"file": ("aurora_station.md", (CORPUS / "aurora_station.md").read_bytes())},
    )
    assert upload.status_code == 202, upload.text
    document_id = upload.json()["id"]
    for _ in range(120):
        doc = (await client.get(f"/workspaces/{workspace_id}/documents/{document_id}")).json()
        if doc["status"] == "ready":
            return str(workspace_id)
        assert doc["status"] != "failed", doc["error"]
        await asyncio.sleep(0.5)
    raise RuntimeError("document never ingested (is the worker running?)")


async def _run_load(workspace_id: str) -> None:
    latencies: list[float] = []
    errors = 0
    sem = asyncio.Semaphore(CONCURRENCY)

    async with httpx.AsyncClient(base_url=API, headers=HEADERS, timeout=60.0) as client:
        async def one() -> None:
            nonlocal errors
            async with sem:
                start = time.perf_counter()
                try:
                    r = await client.post(
                        f"/workspaces/{workspace_id}/query",
                        json={"question": "How is the station powered?"},
                    )
                    latencies.append((time.perf_counter() - start) * 1000)
                    if r.status_code != 200:
                        errors += 1
                except Exception:
                    errors += 1

        wall_start = time.perf_counter()
        await asyncio.gather(*(one() for _ in range(TOTAL_REQUESTS)))
        wall = time.perf_counter() - wall_start

    latencies.sort()

    def pct(p: float) -> float:
        return latencies[min(len(latencies) - 1, int(len(latencies) * p))]

    print("\n=== /query load smoke (canned provider; local single-node) ===")
    print(f"requests={TOTAL_REQUESTS} concurrency={CONCURRENCY} errors={errors}")
    print(f"throughput={TOTAL_REQUESTS / wall:.1f} req/s over {wall:.1f}s")
    print(f"p50={statistics.median(latencies):.0f}ms  p95={pct(0.95):.0f}ms  p99={pct(0.99):.0f}ms")
    print(f"min={latencies[0]:.0f}ms  max={latencies[-1]:.0f}ms")


async def main() -> None:
    await _set_team_plan()
    async with httpx.AsyncClient(base_url=API, headers=HEADERS, timeout=60.0) as client:
        workspace_id = await _seed_workspace(client)
    await _run_load(workspace_id)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (httpx.ConnectError, RuntimeError) as exc:
        print(f"perf smoke could not run: {exc}", file=sys.stderr)
        sys.exit(1)
