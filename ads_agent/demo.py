"""Sample campaigns with known performance histories, for demos and tests."""
from __future__ import annotations

from datetime import date, timedelta

from .adapters import AdPlatformAdapter, MockAdapter
from .models import (BidStrategy, CampaignSpec, CampaignStatus, Creative, DailyMetrics, Objective, Platform,
                     Targeting)

_CREATIVE = Creative(headline="Spring running sale", body="Up to 30% off trail shoes",
                     landing_url="https://example.com/spring")


def _history(days: int, *, budget: float, spend_ratio: float, conv_per_day: float, rev_per_conv: float,
             lost: float, today: date) -> list[DailyMetrics]:
    out = []
    for i in range(days, 0, -1):
        spend = round(budget * spend_ratio, 2)
        clicks = int(spend / 1.2)
        out.append(DailyMetrics(day=today - timedelta(days=i), impressions=clicks * 80, clicks=clicks,
                                conversions=conv_per_day, spend=spend, revenue=round(conv_per_day * rev_per_conv, 2),
                                budget=budget, impression_share_lost_budget=lost))
    return out


def seed_demo_campaigns(platforms: dict[Platform, AdPlatformAdapter], today: date | None = None) -> dict[str, str]:
    """Create three active campaigns: a budget-limited winner, an overspending loser, and an underdeliverer."""
    today = today or date.today()
    ids = {}
    scenarios = [
        ("winner", "meta", CampaignSpec(platform="meta", name="Spring sale - prospecting", objective=Objective.CONVERSIONS,
                                        daily_budget=100, target_cpa=25, creatives=[_CREATIVE],
                                        targeting=Targeting(interests=["running", "hiking"])),
         dict(spend_ratio=0.99, conv_per_day=6, rev_per_conv=90, lost=0.25)),
        ("loser", "google", CampaignSpec(platform="google", name="Spring sale - search", objective=Objective.CONVERSIONS,
                                         daily_budget=80, bid_strategy=BidStrategy.MANUAL_CPC, bid_amount=2.50,
                                         target_cpa=30, creatives=[_CREATIVE],
                                         targeting=Targeting(keywords=["trail running shoes"])),
         dict(spend_ratio=0.98, conv_per_day=1.6, rev_per_conv=85, lost=0.0)),
        ("underdelivering", "reddit", CampaignSpec(platform="reddit", name="Spring sale - r/running", objective=Objective.TRAFFIC,
                                                   daily_budget=50, bid_strategy=BidStrategy.MANUAL_CPC, bid_amount=0.40,
                                                   creatives=[_CREATIVE],
                                                   targeting=Targeting(communities=["running", "trailrunning"])),
         dict(spend_ratio=0.35, conv_per_day=0.5, rev_per_conv=70, lost=0.0)),
    ]
    for label, platform, spec, hist in scenarios:
        adapter = platforms[platform]
        c = adapter.create_campaign(spec)
        adapter.set_status(c.id, CampaignStatus.ACTIVE)
        if isinstance(adapter, MockAdapter):
            adapter.seed_history(c.id, _history(14, budget=spec.daily_budget, today=today, **hist))
        ids[label] = c.id
    return ids
