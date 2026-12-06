"""Tools exposed to Claude, and the code that runs them.

Read-only tools execute immediately. Anything that could spend money only
creates a proposal; the marketer approves it outside the model.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any, Callable

from pydantic import ValidationError

from .adapters import AdPlatformError
from .models import PLATFORMS, CampaignSpec
from .proposals import GuardrailError, ProposalStore
from .recommendations import RecommendationConfig, analyze

_PLATFORM = {"type": "string", "enum": list(PLATFORMS)}
_CAMPAIGN_ID = {"type": "string", "description": "Campaign id as returned by list_campaigns"}
_REASON = {"type": "string", "description": "One sentence on why, shown to the marketer"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_campaigns",
        "description": "List existing campaigns, optionally for one platform, with status, budget and bid.",
        "input_schema": {"type": "object", "properties": {"platform": _PLATFORM}, "additionalProperties": False},
    },
    {
        "name": "get_platform_info",
        "description": "Get a platform's constraints (minimum daily budget, supported bid strategies, naming) "
                       "before drafting a campaign for it.",
        "input_schema": {"type": "object", "properties": {"platform": _PLATFORM}, "required": ["platform"],
                         "additionalProperties": False},
    },
    {
        "name": "get_performance",
        "description": "Get performance for a campaign over the last N days (spend, CTR, CPC, CPA, ROAS, pacing, "
                       "impression share lost to budget) plus rule-based bid and budget recommendations.",
        "input_schema": {"type": "object", "properties": {
            "platform": _PLATFORM, "campaign_id": _CAMPAIGN_ID,
            "lookback_days": {"type": "integer", "minimum": 1, "maximum": 90, "default": 7}},
            "required": ["platform", "campaign_id"], "additionalProperties": False},
    },
    {
        "name": "propose_campaign",
        "description": "Draft a new campaign for the marketer to approve. Nothing is created until they approve. "
                       "Only call this once you have objective, daily budget, targeting and at least one creative.",
        "input_schema": {"type": "object", "properties": {
            "spec": CampaignSpec.model_json_schema(), "reason": _REASON},
            "required": ["spec"], "additionalProperties": False},
    },
    {
        "name": "propose_launch",
        "description": "Propose turning a created (paused) campaign on. Needs marketer approval.",
        "input_schema": {"type": "object", "properties": {"platform": _PLATFORM, "campaign_id": _CAMPAIGN_ID,
                                                          "reason": _REASON},
                         "required": ["platform", "campaign_id"], "additionalProperties": False},
    },
    {
        "name": "propose_pause",
        "description": "Propose pausing a campaign. Needs marketer approval.",
        "input_schema": {"type": "object", "properties": {"platform": _PLATFORM, "campaign_id": _CAMPAIGN_ID,
                                                          "reason": _REASON},
                         "required": ["platform", "campaign_id"], "additionalProperties": False},
    },
    {
        "name": "propose_budget_change",
        "description": "Propose a new daily budget for a campaign. Needs marketer approval.",
        "input_schema": {"type": "object", "properties": {
            "platform": _PLATFORM, "campaign_id": _CAMPAIGN_ID,
            "daily_budget": {"type": "number", "exclusiveMinimum": 0}, "reason": _REASON},
            "required": ["platform", "campaign_id", "daily_budget"], "additionalProperties": False},
    },
    {
        "name": "propose_bid_change",
        "description": "Propose a new bid (max CPC or cost cap) for a campaign. Needs marketer approval.",
        "input_schema": {"type": "object", "properties": {
            "platform": _PLATFORM, "campaign_id": _CAMPAIGN_ID,
            "bid_amount": {"type": "number", "exclusiveMinimum": 0}, "reason": _REASON},
            "required": ["platform", "campaign_id", "bid_amount"], "additionalProperties": False},
    },
    {
        "name": "list_pending_proposals",
        "description": "List proposals still waiting for the marketer's approval.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


class ToolExecutor:
    def __init__(self, store: ProposalStore, today: Callable[[], date] = date.today):
        self.store = store
        self.platforms = store.platforms
        self.today = today

    def run(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        """Run a tool. Returns (json_result, is_error)."""
        handler = getattr(self, f"_t_{name}", None)
        if handler is None:
            return json.dumps({"error": f"unknown tool {name}"}), True
        try:
            return json.dumps(handler(**args), default=str), False
        except (AdPlatformError, GuardrailError, ValidationError, KeyError, TypeError, ValueError) as e:
            return json.dumps({"error": str(e)}), True

    # -- read-only ------------------------------------------------------------------
    def _t_list_campaigns(self, platform: str | None = None):
        out = []
        for p, adapter in self.platforms.items():
            if platform and p != platform:
                continue
            for c in adapter.list_campaigns():
                out.append({"platform": p, "id": c.id, "name": c.spec.name, "status": c.status.value,
                            "objective": c.spec.objective.value, "daily_budget": c.spec.daily_budget,
                            "bid_strategy": c.spec.bid_strategy.value, "bid_amount": c.spec.bid_amount,
                            "target_cpa": c.spec.target_cpa, "target_roas": c.spec.target_roas})
        return {"campaigns": out}

    def _t_get_platform_info(self, platform: str):
        a = self.platforms[platform]
        return {"platform": platform, "ad_group_term": a.ad_group_term, "min_daily_budget": a.min_daily_budget,
                "supported_bid_strategies": [s.value for s in a.supported_bid_strategies],
                "guardrails": self.store.guardrails.model_dump()}

    def _t_get_performance(self, platform: str, campaign_id: str, lookback_days: int = 7):
        summary, recs = analyze(self.platforms[platform], campaign_id, today=self.today(),
                                cfg=RecommendationConfig(lookback_days=lookback_days))
        return {"summary": summary.model_dump(), "recommendations": [r.model_dump() for r in recs]}

    def _t_list_pending_proposals(self):
        return {"pending": [p.model_dump(mode="json") for p in self.store.pending()]}

    # -- proposals (never execute) -----------------------------------------------
    def _proposed(self, p):
        return {"proposal_id": p.id, "status": "pending_approval", "summary": p.summary,
                "note": "Not executed. Show this to the marketer; they approve it in the app."}

    def _t_propose_campaign(self, spec: dict, reason: str = ""):
        s = CampaignSpec.model_validate(spec)
        summary = (f"Create {s.platform} campaign '{s.name}' ({s.objective.value}), ${s.daily_budget:.2f}/day, "
                   f"{s.bid_strategy.value}" + (f" ${s.bid_amount:.2f}" if s.bid_amount else "") +
                   f", {len(s.creatives)} creative(s). Created paused.")
        p = self.store.propose(s.platform, "create_campaign", summary=summary,
                               params={"spec": s.model_dump(mode="json")}, reason=reason)
        return self._proposed(p)

    def _t_propose_launch(self, platform: str, campaign_id: str, reason: str = ""):
        c = self.platforms[platform].get_campaign(campaign_id)
        p = self.store.propose(platform, "launch_campaign", campaign_id=campaign_id, reason=reason,
                               summary=f"Launch {platform} campaign {campaign_id} '{c.spec.name}' at ${c.spec.daily_budget:.2f}/day")
        return self._proposed(p)

    def _t_propose_pause(self, platform: str, campaign_id: str, reason: str = ""):
        self.platforms[platform].get_campaign(campaign_id)
        p = self.store.propose(platform, "pause_campaign", campaign_id=campaign_id, reason=reason,
                               summary=f"Pause {platform} campaign {campaign_id}")
        return self._proposed(p)

    def _t_propose_budget_change(self, platform: str, campaign_id: str, daily_budget: float, reason: str = ""):
        c = self.platforms[platform].get_campaign(campaign_id)
        p = self.store.propose(platform, "set_daily_budget", campaign_id=campaign_id, reason=reason,
                               params={"daily_budget": daily_budget},
                               summary=f"Change {campaign_id} daily budget ${c.spec.daily_budget:.2f} -> ${daily_budget:.2f}")
        return self._proposed(p)

    def _t_propose_bid_change(self, platform: str, campaign_id: str, bid_amount: float, reason: str = ""):
        c = self.platforms[platform].get_campaign(campaign_id)
        old = f"${c.spec.bid_amount:.2f}" if c.spec.bid_amount else "auto"
        p = self.store.propose(platform, "set_bid", campaign_id=campaign_id, reason=reason,
                               params={"bid_amount": bid_amount},
                               summary=f"Change {campaign_id} bid {old} -> ${bid_amount:.2f}")
        return self._proposed(p)
