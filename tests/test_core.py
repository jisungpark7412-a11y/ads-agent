from datetime import date
from types import SimpleNamespace

import json
import pytest

from ads_agent.adapters import build_mock_platforms
from ads_agent.agent import AdsAgent
from ads_agent.demo import seed_demo_campaigns
from ads_agent.models import CampaignStatus
from ads_agent.proposals import Guardrails, GuardrailError, ProposalStatus, ProposalStore
from ads_agent.recommendations import analyze
from ads_agent.tools import TOOLS, ToolExecutor

TODAY = date(2026, 12, 6)


@pytest.fixture
def env():
    platforms = build_mock_platforms()
    ids = seed_demo_campaigns(platforms, today=TODAY)
    store = ProposalStore(platforms, Guardrails())
    return platforms, ids, store, ToolExecutor(store, today=lambda: TODAY)


SPEC = {"platform": "pinterest", "name": "Spring pins", "objective": "traffic", "daily_budget": 40,
        "creatives": [{"headline": "h", "body": "b", "landing_url": "https://example.com"}]}


def test_recommendations_scale_winner_and_cut_loser(env):
    platforms, ids, *_ = env
    _, recs = analyze(platforms["meta"], ids["winner"], today=TODAY)
    assert [r.kind for r in recs] == ["increase_budget"] and recs[0].suggested == 120
    _, recs = analyze(platforms["google"], ids["loser"], today=TODAY)
    assert {r.kind for r in recs} == {"decrease_bid", "decrease_budget"}
    _, recs = analyze(platforms["reddit"], ids["underdelivering"], today=TODAY)
    assert [r.kind for r in recs] == ["increase_bid"]


def test_propose_does_not_execute_until_approved(env):
    platforms, _, store, ex = env
    out, err = ex.run("propose_campaign", {"spec": SPEC})
    assert not err
    pid = json.loads(out)["proposal_id"]
    assert platforms["pinterest"].list_campaigns() == []
    p = store.approve(pid)
    assert p.status == ProposalStatus.APPROVED
    [c] = platforms["pinterest"].list_campaigns()
    assert c.status == CampaignStatus.PAUSED  # created paused; launch is a separate approval


def test_guardrails(env):
    platforms, ids, store, ex = env
    out, err = ex.run("propose_budget_change", {"platform": "meta", "campaign_id": ids["winner"], "daily_budget": 400})
    assert err and "more than 50%" in json.loads(out)["error"]
    out, err = ex.run("propose_campaign", {"spec": {**SPEC, "daily_budget": 5000}})
    assert err and "cap" in json.loads(out)["error"]
    out, err = ex.run("propose_campaign", {"spec": {**SPEC, "bid_strategy": "manual_cpc", "bid_amount": 1}})
    assert err and "does not support" in json.loads(out)["error"]


def test_no_tool_can_approve():
    names = {t["name"] for t in TOOLS}
    assert not any("approve" in n or n.startswith(("set_", "create_", "launch")) for n in names)


def test_reject_and_double_approve(env):
    _, ids, store, ex = env
    pid = json.loads(ex.run("propose_pause", {"platform": "google", "campaign_id": ids["loser"]})[0])["proposal_id"]
    store.reject(pid)
    with pytest.raises(ValueError):
        store.approve(pid)


# --- agent loop with a scripted fake Claude client -------------------------------------------
def _msg(stop, *blocks):
    return SimpleNamespace(stop_reason=stop, content=list(blocks))


class FakeClient:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        return next(self.responses)


def test_agent_loop_runs_tools_and_returns_text(env):
    _, ids, store, ex = env
    client = FakeClient([
        _msg("tool_use", SimpleNamespace(type="tool_use", id="t1", name="get_performance",
                                         input={"platform": "meta", "campaign_id": ids["winner"]})),
        _msg("tool_use", SimpleNamespace(type="tool_use", id="t2", name="propose_budget_change",
                                         input={"platform": "meta", "campaign_id": ids["winner"], "daily_budget": 120})),
        _msg("end_turn", SimpleNamespace(type="text", text="Proposed P1: raise budget to $120/day. Approve?")),
    ])
    agent = AdsAgent(ex, client=client, today=TODAY)
    reply = agent.send("How is my Meta campaign doing? Scale it if it's working.")
    assert "P1" in reply
    assert [p.id for p in store.pending()] == ["P1"]
    assert client.calls[0]["model"] == "claude-opus-5-5"
    # messages: user, assistant(tool_use t1), user(tool_result t1), ...
    tool_result = agent.messages[2]["content"][0]
    assert tool_result["tool_use_id"] == "t1" and "increase_budget" in tool_result["content"]
