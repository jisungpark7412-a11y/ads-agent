"""Sample campaigns with known performance histories, for demos and tests."""
from __future__ import annotations

from datetime import date, timedelta

from .adapters import AdPlatformAdapter, MockAdapter
from .drafts import DraftStore
from .measurement import ConversionEvent, MeasurementSetup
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
                                        conversion_event="purchase",
                                        targeting=Targeting(interests=["running", "hiking"])),
         dict(spend_ratio=0.99, conv_per_day=6, rev_per_conv=90, lost=0.25)),
        ("loser", "google", CampaignSpec(platform="google", name="Spring sale - search", objective=Objective.CONVERSIONS,
                                         daily_budget=80, bid_strategy=BidStrategy.MANUAL_CPC, bid_amount=2.50,
                                         target_cpa=30, creatives=[_CREATIVE], conversion_event="purchase",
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


def seed_demo_measurement(platforms: dict[Platform, AdPlatformAdapter]) -> None:
    """One healthy account, one with gaps, one broken, one not set up."""
    setups = {
        "google": MeasurementSetup(platform="google", tag_installed=True, tag_last_seen_hours=0.5, capi_enabled=True,
                                   utm_template="utm_source=google&utm_medium=cpc&utm_campaign={campaignid}",
                                   click_attribution_days=28, view_attribution_days=1,
                                   events=[ConversionEvent(name="purchase", status="active", value_tracking=True, count_7d=84),
                                           ConversionEvent(name="add_to_cart", status="active", count_7d=410)]),
        "meta": MeasurementSetup(platform="meta", tag_installed=True, tag_last_seen_hours=0.2, capi_enabled=False,
                                 utm_template="utm_source=meta&utm_medium=paid_social&utm_campaign={{campaign.name}}",
                                 events=[ConversionEvent(name="purchase", status="active", value_tracking=False, count_7d=42),
                                         ConversionEvent(name="lead", status="not_firing")]),
        "reddit": MeasurementSetup(platform="reddit", tag_installed=False),
        "pinterest": MeasurementSetup(platform="pinterest"),
    }
    for p, setup in setups.items():
        adapter = platforms[p]
        if isinstance(adapter, MockAdapter):
            adapter.measurement = setup


def seed_demo_drafts(drafts: DraftStore) -> None:
    drafts.create("pinterest", name="Spring sale - pins", objective="conversions", daily_budget=40,
                  targeting={"locations": ["US"], "interests": ["trail running", "outdoor gear"]})
