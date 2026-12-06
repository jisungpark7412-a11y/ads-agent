"""Spend-affecting changes are proposed by the agent and approved by a human.

The model can create proposals but has no tool to approve them. Approval comes
only from the marketer through the app (e.g. the CLI `/approve` command), and
guardrails are re-checked at execution time.
"""
from __future__ import annotations

import itertools
import json
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .adapters import AdPlatformAdapter, AdPlatformError
from .models import CampaignSpec, CampaignStatus, Platform

Action = Literal["create_campaign", "launch_campaign", "pause_campaign", "set_daily_budget", "set_bid",
                 "update_measurement"]


class Guardrails(BaseModel):
    max_daily_budget_per_campaign: float = 500.0
    max_total_daily_budget: float = 2000.0
    max_change_pct: float = 0.5  # largest single budget/bid change allowed, as a fraction


class ProposalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    FAILED = "failed"


class Proposal(BaseModel):
    id: str
    platform: Platform
    action: Action
    campaign_id: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    summary: str
    reason: str = ""
    status: ProposalStatus = ProposalStatus.PENDING
    result: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class GuardrailError(Exception):
    pass


class ProposalStore:
    def __init__(self, platforms: dict[Platform, AdPlatformAdapter], guardrails: Guardrails | None = None,
                 audit_path: Path | None = None):
        self.platforms = platforms
        self.guardrails = guardrails or Guardrails()
        self.audit_path = audit_path
        self._proposals: dict[str, Proposal] = {}
        self._ids = itertools.count(1)

    # -- creation (called from agent tools) -------------------------------------
    def propose(self, platform: Platform, action: Action, *, summary: str, campaign_id: str | None = None,
                params: dict[str, Any] | None = None, reason: str = "") -> Proposal:
        p = Proposal(id=f"P{next(self._ids)}", platform=platform, action=action, campaign_id=campaign_id,
                     params=params or {}, summary=summary, reason=reason)
        self.check_guardrails(p)  # reject obviously out-of-bounds proposals early
        self._proposals[p.id] = p
        self._audit("proposed", p)
        return p

    def pending(self) -> list[Proposal]:
        return [p for p in self._proposals.values() if p.status == ProposalStatus.PENDING]

    def get(self, proposal_id: str) -> Proposal:
        if proposal_id not in self._proposals:
            raise KeyError(f"no proposal {proposal_id}")
        return self._proposals[proposal_id]

    # -- human decisions (called from the app, never from the model) -----------
    def approve(self, proposal_id: str) -> Proposal:
        p = self.get(proposal_id)
        if p.status != ProposalStatus.PENDING:
            raise ValueError(f"{p.id} is already {p.status.value}")
        try:
            self.check_guardrails(p)
            p.result = self._execute(p)
            p.status = ProposalStatus.APPROVED
        except (GuardrailError, AdPlatformError) as e:
            p.status = ProposalStatus.FAILED
            p.result = str(e)
        self._audit(p.status.value, p)
        return p

    def reject(self, proposal_id: str) -> Proposal:
        p = self.get(proposal_id)
        if p.status != ProposalStatus.PENDING:
            raise ValueError(f"{p.id} is already {p.status.value}")
        p.status = ProposalStatus.REJECTED
        self._audit("rejected", p)
        return p

    # -- guardrails ---------------------------------------------------------------
    def _active_daily_total(self, exclude_campaign: str | None = None) -> float:
        total = 0.0
        for adapter in self.platforms.values():
            for c in adapter.list_campaigns():
                if c.status == CampaignStatus.ACTIVE and c.id != exclude_campaign:
                    total += c.spec.daily_budget
        return total

    def check_guardrails(self, p: Proposal) -> None:
        g = self.guardrails
        adapter = self.platforms[p.platform]
        if p.action == "create_campaign":
            spec = CampaignSpec.model_validate(p.params["spec"])
            if spec.daily_budget > g.max_daily_budget_per_campaign:
                raise GuardrailError(f"daily budget ${spec.daily_budget:.2f} exceeds the per-campaign cap "
                                     f"of ${g.max_daily_budget_per_campaign:.2f}")
            problems = adapter.validate(spec)
            if problems:
                raise GuardrailError("; ".join(problems))
        elif p.action == "launch_campaign":
            c = adapter.get_campaign(p.campaign_id)
            if self._active_daily_total(c.id) + c.spec.daily_budget > g.max_total_daily_budget:
                raise GuardrailError(f"launching would exceed the total daily cap of ${g.max_total_daily_budget:.2f}")
        elif p.action == "set_daily_budget":
            c = adapter.get_campaign(p.campaign_id)
            new = float(p.params["daily_budget"])
            old = c.spec.daily_budget
            if new > g.max_daily_budget_per_campaign:
                raise GuardrailError(f"${new:.2f}/day exceeds the per-campaign cap of ${g.max_daily_budget_per_campaign:.2f}")
            if abs(new - old) / old > g.max_change_pct:
                raise GuardrailError(f"change from ${old:.2f} to ${new:.2f} is more than {g.max_change_pct:.0%} in one step")
            if c.status == CampaignStatus.ACTIVE and self._active_daily_total(c.id) + new > g.max_total_daily_budget:
                raise GuardrailError(f"would exceed the total daily cap of ${g.max_total_daily_budget:.2f}")
        elif p.action == "set_bid":
            c = adapter.get_campaign(p.campaign_id)
            new = float(p.params["bid_amount"])
            old = c.spec.bid_amount
            if old and abs(new - old) / old > g.max_change_pct:
                raise GuardrailError(f"bid change from ${old:.2f} to ${new:.2f} is more than {g.max_change_pct:.0%} in one step")

    # -- execution ------------------------------------------------------------------
    def _execute(self, p: Proposal) -> str:
        adapter = self.platforms[p.platform]
        if p.action == "create_campaign":
            c = adapter.create_campaign(CampaignSpec.model_validate(p.params["spec"]))
            return f"created {p.platform} campaign {c.id} (paused; launch it separately)"
        if p.action == "launch_campaign":
            adapter.set_status(p.campaign_id, CampaignStatus.ACTIVE)
            return f"{p.campaign_id} is now active"
        if p.action == "pause_campaign":
            adapter.set_status(p.campaign_id, CampaignStatus.PAUSED)
            return f"{p.campaign_id} is now paused"
        if p.action == "set_daily_budget":
            c = adapter.set_daily_budget(p.campaign_id, float(p.params["daily_budget"]))
            return f"{c.id} daily budget is now ${c.spec.daily_budget:.2f}"
        if p.action == "set_bid":
            c = adapter.set_bid(p.campaign_id, float(p.params["bid_amount"]))
            return f"{c.id} bid is now ${c.spec.bid_amount:.2f}"
        if p.action == "update_measurement":
            m = adapter.update_measurement(**p.params)
            return f"{p.platform} measurement updated (health {m.score()}/100)"
        raise ValueError(f"unknown action {p.action}")

    def _audit(self, event: str, p: Proposal) -> None:
        if not self.audit_path:
            return
        line = {"ts": datetime.now(timezone.utc).isoformat(), "event": event, "proposal": p.model_dump(mode="json")}
        with self.audit_path.open("a") as f:
            f.write(json.dumps(line) + "\n")
