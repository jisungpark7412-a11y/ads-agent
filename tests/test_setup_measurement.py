import json
from datetime import date

import pytest

from ads_agent.adapters import build_mock_platforms
from ads_agent.demo import seed_demo_campaigns, seed_demo_drafts, seed_demo_measurement
from ads_agent.drafts import DraftStore
from ads_agent.proposals import ProposalStore
from ads_agent.tools import ToolExecutor

TODAY = date(2026, 12, 6)


@pytest.fixture
def ex():
    platforms = build_mock_platforms()
    seed_demo_campaigns(platforms, today=TODAY)
    seed_demo_measurement(platforms)
    drafts = DraftStore()
    seed_demo_drafts(drafts)
    return ToolExecutor(ProposalStore(platforms), today=lambda: TODAY, drafts=drafts)


def run(ex, name, **args):
    out, err = ex.run(name, args)
    return json.loads(out), err


def test_draft_to_proposal(ex):
    d, _ = run(ex, "get_setup_status", draft_id="D1")
    d = d["drafts"][0]
    assert d["progress"] < 100 and "Creative" in d["missing"]

    out, err = run(ex, "submit_draft", draft_id="D1")
    assert err and "Missing" in out["error"]

    # Pinterest has no tag in the demo, so a conversions draft can't complete until tracking exists
    d, _ = run(ex, "update_draft", draft_id="D1", fields={
        "bid_strategy": "lowest_cost", "target_cpa": 30, "start_date": "2026-12-10",
        "conversion_event": "checkout",
        "add_creative": {"headline": "Trail shoes", "body": "30% off", "landing_url": "https://example.com/?utm_source=pinterest"}})
    assert d["missing"] == ["Conversion tracking"]

    ex.platforms["pinterest"].measurement.tag_installed = True
    ex.platforms["pinterest"].update_measurement(add_event="checkout")
    d, _ = run(ex, "get_setup_status", draft_id="D1")
    assert d["drafts"][0]["progress"] == 100

    out, err = run(ex, "submit_draft", draft_id="D1")
    assert not err and out["status"] == "pending_approval"
    ex.store.approve(out["proposal_id"])
    [c] = ex.platforms["pinterest"].list_campaigns()
    assert c.spec.conversion_event == "checkout" and c.spec.daily_budget == 40

    out, err = run(ex, "update_draft", draft_id="D1", fields={"name": "x"})
    assert err and "already submitted" in out["error"]


def test_targeting_merges_and_bad_fields_error(ex):
    d, _ = run(ex, "update_draft", draft_id="D1", fields={"targeting": {"keywords": ["trail shoes"]}})
    audience = next(i for i in d["checklist"] if i["key"] == "audience")["detail"]
    assert "trail running" in audience and "trail shoes" in audience
    out, err = run(ex, "update_draft", draft_id="D1", fields={"objective": "world_domination"})
    assert err


def test_measurement_status_and_change(ex):
    m, _ = run(ex, "get_measurement_status")
    scores = {a["platform"]: a["score"] for a in m["accounts"]}
    assert scores["google"] == 100 and scores["reddit"] == 0
    meta = next(a for a in m["accounts"] if a["platform"] == "meta")
    assert {i["item"] for i in meta["issues"]} == {"event:lead", "event:purchase", "capi"}

    out, err = run(ex, "propose_measurement_change", platform="meta", add_event="purchase", value_tracking=True,
                   capi_enabled=True)
    assert not err
    assert ex.platforms["meta"].measurement.capi_enabled is False  # not until approved
    ex.store.approve(out["proposal_id"])
    m = ex.platforms["meta"].measurement
    assert m.capi_enabled and m.event("purchase").value_tracking and len(m.events) == 2

    out, err = run(ex, "propose_measurement_change", platform="meta")
    assert err


def test_bad_attribution_window_fails_on_approve(ex):
    out, _ = run(ex, "propose_measurement_change", platform="google", click_attribution_days=14)
    p = ex.store.approve(out["proposal_id"])
    assert p.status.value == "failed" and "must be one of" in p.result


def test_performance_overview(ex):
    o, _ = run(ex, "get_performance_overview")
    assert o["simulated"] and len(o["campaigns"]) == 3
    kinds = {c["id"]: [r["kind"] for r in c["recommendations"]] for c in o["campaigns"]}
    assert kinds["met-0001"] == ["increase_budget"]
    assert o["totals"]["spend"] == pytest.approx(sum(c["spend"] for c in o["campaigns"]), abs=0.05)
