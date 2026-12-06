"""Campaign drafts and the setup checklist that drives them to completion.

Drafts live in the app, not on the ad platform, so editing them spends nothing
and needs no approval. A complete draft is submitted as a create_campaign proposal.
"""
from __future__ import annotations

import itertools
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from .adapters import AdPlatformAdapter
from .models import BidStrategy, CampaignSpec, Creative, Objective, Platform, Targeting


class Draft(BaseModel):
    id: str
    platform: Platform
    name: str | None = None
    objective: Objective | None = None
    daily_budget: float | None = None
    bid_strategy: BidStrategy | None = None
    bid_amount: float | None = None
    target_cpa: float | None = None
    target_roas: float | None = None
    start_date: str | None = None
    end_date: str | None = None
    targeting: Targeting = Field(default_factory=lambda: Targeting(locations=[]))
    creatives: list[Creative] = Field(default_factory=list)
    conversion_event: str | None = None
    proposal_id: str | None = None   # set once submitted for approval
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def to_spec(self) -> CampaignSpec:
        data = self.model_dump(exclude={"id", "proposal_id", "updated_at"}, exclude_none=True)
        return CampaignSpec.model_validate(data)


def checklist(d: Draft, adapter: AdPlatformAdapter) -> list[dict[str, Any]]:
    """Each item: key, label, done, detail. Order is the order a marketer would fill them in."""
    m = adapter.get_measurement()
    t = d.targeting
    needs_bid = d.bid_strategy in (BidStrategy.COST_CAP, BidStrategy.MANUAL_CPC)
    good_creatives = [c for c in d.creatives if c.headline and c.body and c.landing_url]
    is_conv = d.objective == Objective.CONVERSIONS
    ev = m.event(d.conversion_event) if d.conversion_event else None
    utm_ok = bool(m.utm_template) or any("utm_" in c.landing_url for c in good_creatives)

    items = [
        ("name", "Campaign name", bool(d.name), d.name or "Not set"),
        ("objective", "Objective", d.objective is not None, d.objective.value if d.objective else "Not set"),
        ("budget", "Daily budget", bool(d.daily_budget and d.daily_budget >= adapter.min_daily_budget),
         f"${d.daily_budget:.2f}/day" if d.daily_budget else f"Not set (minimum ${adapter.min_daily_budget:.2f})"),
        ("bidding", "Bid strategy", d.bid_strategy is not None and (not needs_bid or bool(d.bid_amount))
         and (d.bid_strategy in adapter.supported_bid_strategies),
         (d.bid_strategy.value + (f" ${d.bid_amount:.2f}" if d.bid_amount else (" (needs a bid amount)" if needs_bid else "")))
         if d.bid_strategy else "Not set"),
        ("goal", "Target CPA or ROAS", bool(d.target_cpa or d.target_roas) or not is_conv,
         f"CPA ${d.target_cpa:.2f}" if d.target_cpa else f"ROAS {d.target_roas:.1f}" if d.target_roas
         else ("Needed to judge performance" if is_conv else "Optional for this objective")),
        ("locations", "Locations", bool(t.locations), ", ".join(t.locations) or "Not set"),
        ("audience", "Audience", bool(t.interests or t.keywords or t.communities),
         ", ".join(t.interests + t.keywords + [f"r/{c}" for c in t.communities]) or "Add interests, keywords or communities"),
        ("creative", "Creative", bool(good_creatives),
         f"{len(good_creatives)} ready" if good_creatives else "Needs headline, body and landing URL"),
        ("schedule", "Start date", bool(d.start_date), d.start_date or "Not set"),
        ("conversion", "Conversion tracking", (not is_conv) or (m.tag_installed and ev is not None),
         ("Not needed for this objective" if not is_conv else
          "Tag not installed" if not m.tag_installed else
          f"Optimizing for '{ev.name}' ({ev.status.replace('_', ' ')})" if ev else "Pick a conversion event")),
        ("utm", "UTM tracking", utm_ok, "Set" if utm_ok else "No UTM template or UTM parameters"),
    ]
    return [{"key": k, "label": label, "done": bool(done), "detail": detail} for k, label, done, detail in items]


def progress(items: list[dict[str, Any]]) -> int:
    return round(100 * sum(i["done"] for i in items) / len(items))


class DraftStore:
    def __init__(self):
        self._drafts: dict[str, Draft] = {}
        self._ids = itertools.count(1)

    def create(self, platform: Platform, **fields) -> Draft:
        d = Draft(id=f"D{next(self._ids)}", platform=platform)
        return self.update(d.id, _new=d, **fields)

    def update(self, draft_id: str, _new: Draft | None = None, **fields) -> Draft:
        d = _new or self.get(draft_id)
        if d.proposal_id and _new is None:
            raise ValueError(f"{d.id} was already submitted as {d.proposal_id}; create a new draft to change it")
        merged = d.model_dump()
        for k, v in fields.items():
            if v is None:
                continue
            if k == "targeting":
                merged["targeting"] = {**merged["targeting"], **v}
            elif k == "add_creative":
                merged["creatives"] = merged["creatives"] + [v]
            else:
                merged[k] = v
        merged["updated_at"] = datetime.now(timezone.utc)
        try:
            new = Draft.model_validate(merged)
        except ValidationError as e:
            raise ValueError(str(e)) from None
        self._drafts[new.id] = new
        return new

    def get(self, draft_id: str) -> Draft:
        if draft_id not in self._drafts:
            raise KeyError(f"no draft {draft_id}")
        return self._drafts[draft_id]

    def all(self) -> list[Draft]:
        return list(self._drafts.values())

    def mark_submitted(self, draft_id: str, proposal_id: str) -> None:
        self._drafts[draft_id] = self.get(draft_id).model_copy(update={"proposal_id": proposal_id})
