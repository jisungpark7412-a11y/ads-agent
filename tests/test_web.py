from fastapi.testclient import TestClient

from ads_agent.adapters import build_mock_platforms
from ads_agent.web import create_app
from fakes import FakeClient, text, tool


def _app(responses):
    platforms = build_mock_platforms()
    fake = FakeClient(responses)
    return TestClient(create_app(demo=True, client=fake, platforms=platforms)), platforms, fake


def test_index_and_state():
    c, *_ = _app([])
    assert "Ads Agent" in c.get("/").text
    s = c.get("/api/state").json()
    assert len(s["campaigns"]) == 3 and s["pending"] == []


def test_chat_proposal_then_approve_updates_budget_and_tells_agent():
    c, platforms, fake = _app([
        lambda kw: tool("propose_budget_change", {"platform": "meta", "campaign_id": "met-0001",
                                                  "daily_budget": 120, "reason": "Beating CPA target"}),
        text("I've proposed P1. Approve it on the right."),
        text("Done, budget is now $120/day."),
    ])
    r = c.post("/api/chat", json={"message": "Scale my Meta campaign"}).json()
    assert "P1" in r["reply"] and [p["id"] for p in r["pending"]] == ["P1"]
    assert platforms["meta"].get_campaign("met-0001").spec.daily_budget == 100  # not yet

    r = c.post("/api/proposals/P1/approve").json()
    assert r["proposal"]["status"] == "approved" and r["pending"] == []
    assert platforms["meta"].get_campaign("met-0001").spec.daily_budget == 120

    assert c.post("/api/proposals/P1/approve").status_code == 409
    assert c.post("/api/proposals/P9/reject").status_code == 404

    c.post("/api/chat", json={"message": "thanks"})
    last_user = fake.calls[-1]["messages"][-2]["content"]  # [-1] is the reply appended after the call
    assert "approved proposal P1" in last_user and "thanks" in last_user


def test_empty_message_rejected():
    c, *_ = _app([])
    assert c.post("/api/chat", json={"message": "  "}).status_code == 400
