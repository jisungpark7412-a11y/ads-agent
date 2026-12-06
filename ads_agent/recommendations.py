"""Rule-based bid and budget recommendations.

The rules are deterministic so every number can be checked. Claude explains
them to the marketer and turns accepted ones into proposals.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel

from .adapters import AdPlatformAdapter
from .models import BidStrategy, Campaign, CampaignStatus, DailyMetrics


class RecommendationConfig(BaseModel):
    lookback_days: int = 7
    min_conversions: float = 10        # below this, data is too thin to act on CPA/ROAS
    budget_step_up: float = 0.20
    budget_step_down: float = 0.20
    bid_step: float = 0.10
    limited_by_budget_threshold: float = 0.10   # avg impression share lost to budget
    cpa_over_target_tolerance: float = 0.30
    roas_headroom: float = 0.20                  # ROAS this far above target counts as "winning"


class PerformanceSummary(BaseModel):
    campaign_id: str
    days: int
    spend: float
    budget_total: float
    impressions: int
    clicks: int
    conversions: float
    revenue: float
    ctr: float
    cpc: float
    cpa: float | None
    roas: float
    pacing: float                    # spend / budget
    lost_to_budget: float            # avg impression share lost to budget


class Recommendation(BaseModel):
    campaign_id: str
    kind: Literal["increase_budget", "decrease_budget", "increase_bid", "decrease_bid", "pause", "hold"]
    current: float | None = None
    suggested: float | None = None
    rationale: str
    confidence: Literal["low", "medium", "high"]


def summarize(campaign_id: str, days: list[DailyMetrics]) -> PerformanceSummary:
    spend = sum(d.spend for d in days)
    clicks = sum(d.clicks for d in days)
    imps = sum(d.impressions for d in days)
    conv = sum(d.conversions for d in days)
    rev = sum(d.revenue for d in days)
    budget = sum(d.budget for d in days)
    return PerformanceSummary(
        campaign_id=campaign_id, days=len(days), spend=round(spend, 2), budget_total=round(budget, 2),
        impressions=imps, clicks=clicks, conversions=round(conv, 1), revenue=round(rev, 2),
        ctr=round(clicks / imps, 4) if imps else 0.0,
        cpc=round(spend / clicks, 2) if clicks else 0.0,
        cpa=round(spend / conv, 2) if conv else None,
        roas=round(rev / spend, 2) if spend else 0.0,
        pacing=round(spend / budget, 2) if budget else 0.0,
        lost_to_budget=round(sum(d.impression_share_lost_budget for d in days) / len(days), 2) if days else 0.0,
    )


def recommend(campaign: Campaign, s: PerformanceSummary, cfg: RecommendationConfig | None = None) -> list[Recommendation]:
    cfg = cfg or RecommendationConfig()
    spec = campaign.spec
    recs: list[Recommendation] = []
    budget = spec.daily_budget

    if s.days == 0 or s.spend == 0:
        return [Recommendation(campaign_id=campaign.id, kind="hold", confidence="low",
                               rationale="No spend in the lookback window yet.")]

    thin = s.conversions < cfg.min_conversions
    cpa_bad = (spec.target_cpa and s.cpa and s.cpa > spec.target_cpa * (1 + cfg.cpa_over_target_tolerance))
    roas_bad = (spec.target_roas and s.roas < spec.target_roas * (1 - cfg.cpa_over_target_tolerance))
    cpa_good = (spec.target_cpa and s.cpa and s.cpa <= spec.target_cpa)
    roas_good = (spec.target_roas and s.roas >= spec.target_roas * (1 + cfg.roas_headroom))
    budget_limited = s.pacing >= 0.9 and s.lost_to_budget >= cfg.limited_by_budget_threshold

    # Scale winners that are capped by budget.
    if not thin and (cpa_good or roas_good) and budget_limited:
        new = round(budget * (1 + cfg.budget_step_up), 2)
        metric = f"CPA ${s.cpa:.2f} vs target ${spec.target_cpa:.2f}" if cpa_good else \
                 f"ROAS {s.roas:.2f} vs target {spec.target_roas:.2f}"
        recs.append(Recommendation(
            campaign_id=campaign.id, kind="increase_budget", current=budget, suggested=new, confidence="high",
            rationale=f"Beating goal ({metric}) while spending {s.pacing:.0%} of budget and losing "
                      f"{s.lost_to_budget:.0%} of impressions to budget."))

    # Rein in losers.
    if not thin and (cpa_bad or roas_bad):
        metric = f"CPA ${s.cpa:.2f} vs target ${spec.target_cpa:.2f}" if cpa_bad else \
                 f"ROAS {s.roas:.2f} vs target {spec.target_roas:.2f}"
        if spec.bid_strategy != BidStrategy.LOWEST_COST and spec.bid_amount:
            new_bid = round(spec.bid_amount * (1 - cfg.bid_step), 2)
            recs.append(Recommendation(campaign_id=campaign.id, kind="decrease_bid", current=spec.bid_amount,
                                       suggested=new_bid, confidence="medium",
                                       rationale=f"Missing goal ({metric}). Lowering the bid should cut cost per result."))
        new = round(budget * (1 - cfg.budget_step_down), 2)
        recs.append(Recommendation(campaign_id=campaign.id, kind="decrease_budget", current=budget, suggested=new,
                                   confidence="medium",
                                   rationale=f"Missing goal ({metric}). Shift spend toward better performers."))

    # Underdelivery on a manual/cost-cap bid: bid is likely too low to win auctions.
    if s.pacing < 0.6 and spec.bid_strategy != BidStrategy.LOWEST_COST and spec.bid_amount and not (cpa_bad or roas_bad):
        new_bid = round(spec.bid_amount * (1 + cfg.bid_step), 2)
        recs.append(Recommendation(campaign_id=campaign.id, kind="increase_bid", current=spec.bid_amount,
                                   suggested=new_bid, confidence="medium",
                                   rationale=f"Only spending {s.pacing:.0%} of budget; the bid is probably too low to win enough auctions."))

    # Spending with nothing to show for it.
    if s.conversions == 0 and s.spend >= 3 * (spec.target_cpa or budget):
        recs.append(Recommendation(campaign_id=campaign.id, kind="pause", confidence="medium",
                                   rationale=f"Spent ${s.spend:.2f} with zero conversions."))

    if not recs:
        why = (f"only {s.conversions:g} conversions in {s.days} days, too few to judge"
               if thin else "performance is on target and not limited by budget")
        recs.append(Recommendation(campaign_id=campaign.id, kind="hold", confidence="low" if thin else "medium",
                                   rationale=f"Hold steady: {why}."))
    return recs


def analyze(adapter: AdPlatformAdapter, campaign_id: str, today: date | None = None,
            cfg: RecommendationConfig | None = None) -> tuple[PerformanceSummary, list[Recommendation]]:
    cfg = cfg or RecommendationConfig()
    today = today or date.today()
    end = today - timedelta(days=1)
    start = end - timedelta(days=cfg.lookback_days - 1)
    campaign = adapter.get_campaign(campaign_id)
    summary = summarize(campaign_id, adapter.get_metrics(campaign_id, start, end))
    if campaign.status != CampaignStatus.ACTIVE and summary.spend == 0:
        return summary, [Recommendation(campaign_id=campaign_id, kind="hold", confidence="low",
                                        rationale="Campaign is not active.")]
    return summary, recommend(campaign, summary, cfg)
