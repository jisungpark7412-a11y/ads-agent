"""Web chat for the ads agent: chat on the left, campaigns and approvals on the right.

Approvals happen through the /api/proposals endpoints, which the browser calls
when the marketer clicks a button. The model has no way to reach them.
Single-user, in-memory: meant for local demos, not multi-tenant hosting.
"""
from __future__ import annotations

import argparse
import threading
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .adapters import AdPlatformAdapter, build_mock_platforms
from .agent import AdsAgent
from .demo import seed_demo_campaigns, seed_demo_drafts, seed_demo_measurement
from .drafts import DraftStore
from .proposals import Guardrails, ProposalStore
from .tools import ToolExecutor

STATIC = Path(__file__).parent / "static"


VIEWS = {"setup": "Campaign setup", "performance": "Performance", "measurement": "Measurement"}


class ChatIn(BaseModel):
    message: str
    view: str | None = None


def _state(store: ProposalStore, ex: ToolExecutor | None = None) -> dict[str, Any]:
    campaigns = []
    for platform, adapter in store.platforms.items():
        for c in adapter.list_campaigns():
            campaigns.append({"platform": platform, "id": c.id, "name": c.spec.name, "status": c.status.value,
                              "daily_budget": c.spec.daily_budget, "bid_strategy": c.spec.bid_strategy.value,
                              "bid_amount": c.spec.bid_amount})
    out = {"campaigns": campaigns,
           "pending": [{"id": p.id, "platform": p.platform, "summary": p.summary, "reason": p.reason}
                       for p in store.pending()]}
    if ex is not None:
        out["drafts"] = [ex.draft_view(d) for d in ex.drafts.all()]
        out["performance"] = ex.performance_overview()
        out["measurement"] = [ex.measurement_view(p) for p in store.platforms]
    return out


def create_app(*, demo: bool = True, client: Any | None = None,
               platforms: dict[str, AdPlatformAdapter] | None = None, audit_path: Path | None = None) -> FastAPI:
    platforms = platforms or build_mock_platforms()
    drafts = DraftStore()
    if demo:
        seed_demo_campaigns(platforms)
        seed_demo_measurement(platforms)
        seed_demo_drafts(drafts)
    store = ProposalStore(platforms, Guardrails(), audit_path=audit_path)
    ex = ToolExecutor(store, drafts=drafts)
    agent = AdsAgent(ex, client=client)
    lock = threading.Lock()  # one conversation; serialize turns
    app = FastAPI(title="Ads Agent")

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/state")
    def state():
        return _state(store, ex)

    @app.post("/api/chat")
    def chat(body: ChatIn):
        text = body.message.strip()
        if not text:
            raise HTTPException(400, "empty message")
        if body.view in VIEWS:
            text = f"[Viewing: {VIEWS[body.view]}] {text}"
        with lock:
            reply = agent.send(text)
        return {"reply": reply, **_state(store, ex)}

    def _decide(pid: str, approve: bool):
        with lock:
            try:
                p = store.approve(pid) if approve else store.reject(pid)
            except KeyError as e:
                raise HTTPException(404, str(e)) from None
            except ValueError as e:
                raise HTTPException(409, str(e)) from None
            msg = f"{p.id} {p.status.value}: {p.result or p.summary}"
            agent.notify(f"The marketer {'approved' if approve else 'rejected'} proposal {msg}")
        return {"proposal": {"id": p.id, "status": p.status.value, "result": p.result, "summary": p.summary},
                **_state(store, ex)}

    @app.post("/api/proposals/{pid}/approve")
    def approve(pid: str):
        return _decide(pid, True)

    @app.post("/api/proposals/{pid}/reject")
    def reject(pid: str):
        return _decide(pid, False)

    return app


def main() -> None:
    import uvicorn
    ap = argparse.ArgumentParser(description="Web chat for the ads agent (mock platforms, no real spend).")
    ap.add_argument("--no-demo", action="store_true", help="start with no sample campaigns")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--audit-log", default="audit.jsonl")
    args = ap.parse_args()
    uvicorn.run(create_app(demo=not args.no_demo, audit_path=Path(args.audit_log)), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
