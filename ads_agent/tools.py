"""Tools exposed to Claude, and the code that runs them.

Read-only tools execute immediately. Anything that could spend money only
creates a proposal; the marketer approves it outside the model.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any, Callable

from pydantic import BaseModel, ValidationError

from .adapters import AdPlatformError
from .drafts import DraftStore, checklist, progress
from .measurement import tag_snippet
from .models import PLATFORMS, BidStrategy, CampaignSpec, Creative, Objective, Targeting
from .proposals import GuardrailError, ProposalStore
from .recommendations import RecommendationConfig, analyze

_PLATFORM = {"type": "string", "enum": list(PLATFORMS)}
_CAMPAIGN_ID = {"type": "string", "description": "Campaign id as returned by list_campaigns"}
_REASON = {"type": "string", "description": "One sentence on why, shown to the marketer"}



class DraftFields(BaseModel):
    """Fields to set on a draft. Omit anything unknown; targeting is merged, add_creative appends one creative."""
    name: str | None = None
    objective: Objective | None = None
    daily_budget: float | None = None
    bid_strategy: BidStrategy | None = None
    bid_amount: float | None = None
    target_cpa: float | None = None
    target_roas: float | None = None
    start_date: str | None = None
    end_date: str | None = None
    targeting: Targeting | None = None
    add_creative: Creative | None = None
    conversion_event: str | None = None


_FIELDS = DraftFields.model_json_schema()
_DRAFT_ID = {"type": "string", "description": "Draft id, e.g. D1"}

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
    # -- campaign setup (drafts) --------------------------------------------------
    {
        "name": "get_setup_status",
        "description": "List campaign drafts with their setup checklist (what's done, what's missing) and % complete.",
        "input_schema": {"type": "object", "properties": {"draft_id": _DRAFT_ID}, "additionalProperties": False},
    },
    {
        "name": "create_draft",
        "description": "Start a campaign draft with whatever the marketer has told you so far. Drafts spend nothing "
                       "and need no approval.",
        "input_schema": {"type": "object", "properties": {"platform": _PLATFORM, "fields": _FIELDS},
                         "required": ["platform"], "additionalProperties": False},
    },
    {
        "name": "update_draft",
        "description": "Fill in or change fields on a draft as the marketer gives you details.",
        "input_schema": {"type": "object", "properties": {"draft_id": _DRAFT_ID, "fields": _FIELDS},
                         "required": ["draft_id", "fields"], "additionalProperties": False},
    },
    {
        "name": "submit_draft",
        "description": "When every checklist item is done, turn the draft into a create-campaign proposal for the "
                       "marketer to approve.",
        "input_schema": {"type": "object", "properties": {"draft_id": _DRAFT_ID, "reason": _REASON},
                         "required": ["draft_id"], "additionalProperties": False},
    },
    # -- performance ----------------------------------------------------------------
    {
        "name": "get_performance_overview",
        "description": "Performance across all live campaigns: totals plus per-campaign spend, CPA, ROAS, pacing and "
                       "recommendations. Use get_performance for one campaign in depth.",
        "input_schema": {"type": "object", "properties": {
            "lookback_days": {"type": "integer", "minimum": 1, "maximum": 90, "default": 7}},
            "additionalProperties": False},
    },
    # -- measurement ----------------------------------------------------------------
    {
        "name": "get_measurement_status",
        "description": "Measurement setup per platform: tag/pixel, server-side conversions API, conversion events, "
                       "UTM template, attribution windows, plus issues with fixes and a 0-100 health score.",
        "input_schema": {"type": "object", "properties": {"platform": _PLATFORM}, "additionalProperties": False},
    },
    {
        "name": "get_tag_snippet",
        "description": "Get install instructions for a platform's tag/pixel to give to the marketer's web team.",
        "input_schema": {"type": "object", "properties": {"platform": _PLATFORM}, "required": ["platform"],
                         "additionalProperties": False},
    },
    {
        "name": "propose_measurement_change",
        "description": "Propose a measurement change: add a conversion event (optionally with value tracking), set "
                       "the UTM template, turn the conversions API on, or change attribution windows (0, 1, 7 or 28 "
                       "days). Needs marketer approval.",
        "input_schema": {"type": "object", "properties": {
            "platform": _PLATFORM,
            "add_event": {"type": "string", "description": "Event name, e.g. purchase, lead, add_to_cart"},
            "value_tracking": {"type": "boolean"},
            "utm_template": {"type": "string"},
            "capi_enabled": {"type": "boolean"},
            "click_attribution_days": {"type": "integer", "enum": [0, 1, 7, 28]},
            "view_attribution_days": {"type": "integer", "enum": [0, 1, 7, 28]},
            "reason": _REASON},
            "required": ["platform"], "additionalProperties": False},
    },
    {
        "name": "list_pending_proposals",
        "description": "List proposals still waiting for the marketer's approval.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


class ToolExecutor:
    def __init__(self, store: ProposalStore, today: Callable[[], date] = date.today,
                 drafts: DraftStore | None = None):
        self.store = store
        self.drafts = drafts if drafts is not None else DraftStore()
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

    # -- campaign setup ---------------------------------------------------------------
    def draft_view(self, d):
        items = checklist(d, self.platforms[d.platform])
        return {"id": d.id, "platform": d.platform, "name": d.name, "progress": progress(items),
                "submitted_as": d.proposal_id, "checklist": items,
                "missing": [i["label"] for i in items if not i["done"]]}

    def _t_get_setup_status(self, draft_id: str | None = None):
        drafts = [self.drafts.get(draft_id)] if draft_id else self.drafts.all()
        return {"drafts": [self.draft_view(d) for d in drafts]}

    @staticmethod
    def _fields(fields: dict | None) -> dict:
        return DraftFields.model_validate(fields or {}).model_dump(mode="json", exclude_none=True, exclude_unset=True)

    def _t_create_draft(self, platform: str, fields: dict | None = None):
        if platform not in self.platforms:
            raise ValueError(f"unknown platform {platform}")
        return self.draft_view(self.drafts.create(platform, **self._fields(fields)))

    def _t_update_draft(self, draft_id: str, fields: dict):
        return self.draft_view(self.drafts.update(draft_id, **self._fields(fields)))

    def _t_submit_draft(self, draft_id: str, reason: str = ""):
        d = self.drafts.get(draft_id)
        view = self.draft_view(d)
        if view["missing"]:
            raise ValueError(f"{d.id} is not complete. Missing: {', '.join(view['missing'])}")
        out = self._t_propose_campaign(d.to_spec().model_dump(mode="json"), reason=reason)
        self.drafts.mark_submitted(d.id, out["proposal_id"])
        return out

    # -- performance ------------------------------------------------------------------
    def performance_overview(self, lookback_days: int = 7):
        rows, totals = [], {"spend": 0.0, "revenue": 0.0, "conversions": 0.0, "clicks": 0, "impressions": 0}
        for platform, adapter in self.platforms.items():
            for c in adapter.list_campaigns():
                summary, recs = analyze(adapter, c.id, today=self.today(),
                                        cfg=RecommendationConfig(lookback_days=lookback_days))
                if summary.spend == 0:
                    continue
                for k in totals:
                    totals[k] += getattr(summary, k)
                rows.append({"platform": platform, "id": c.id, "name": c.spec.name, "status": c.status.value,
                             "daily_budget": c.spec.daily_budget, "target_cpa": c.spec.target_cpa,
                             "target_roas": c.spec.target_roas, **summary.model_dump(exclude={"campaign_id"}),
                             "recommendations": [r.model_dump() for r in recs if r.kind != "hold"]})
        t = totals
        return {"lookback_days": lookback_days, "simulated": True,
                "totals": {"spend": round(t["spend"], 2), "revenue": round(t["revenue"], 2),
                           "conversions": round(t["conversions"], 1),
                           "cpa": round(t["spend"] / t["conversions"], 2) if t["conversions"] else None,
                           "roas": round(t["revenue"] / t["spend"], 2) if t["spend"] else None,
                           "ctr": round(t["clicks"] / t["impressions"], 4) if t["impressions"] else None},
                "campaigns": rows}

    def _t_get_performance_overview(self, lookback_days: int = 7):
        return self.performance_overview(lookback_days)

    # -- measurement ------------------------------------------------------------------
    def measurement_view(self, platform: str):
        m = self.platforms[platform].get_measurement()
        return {**m.model_dump(), "score": m.score(), "issues": m.issues()}

    def _t_get_measurement_status(self, platform: str | None = None):
        return {"accounts": [self.measurement_view(p) for p in self.platforms if not platform or p == platform]}

    def _t_get_tag_snippet(self, platform: str):
        return {"platform": platform, "snippet": tag_snippet(platform)}

    def _t_propose_measurement_change(self, platform: str, reason: str = "", **changes):
        changes = {k: v for k, v in changes.items() if v is not None}
        if not changes:
            raise ValueError("no changes given")
        parts = []
        if "add_event" in changes:
            parts.append(f"add '{changes['add_event']}' event" + (" with value tracking" if changes.get("value_tracking") else ""))
        elif "value_tracking" in changes:
            raise ValueError("value_tracking needs add_event to name the event")
        if "utm_template" in changes:
            parts.append(f"set UTM template to {changes['utm_template']}")
        if "capi_enabled" in changes:
            parts.append(("turn on" if changes["capi_enabled"] else "turn off") + " conversions API")
        if "click_attribution_days" in changes or "view_attribution_days" in changes:
            parts.append(f"attribution {changes.get('click_attribution_days', '-')}-day click / "
                         f"{changes.get('view_attribution_days', '-')}-day view")
        p = self.store.propose(platform, "update_measurement", params=changes, reason=reason,
                               summary=f"{platform} measurement: " + "; ".join(parts))
        return self._proposed(p)
