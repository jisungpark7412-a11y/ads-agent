"""In-memory simulated ad platforms. No network calls, no credentials, no spend."""
from __future__ import annotations

import hashlib
import random
from datetime import date, timedelta

from ..measurement import ConversionEvent, MeasurementSetup
from ..models import BidStrategy, Campaign, CampaignSpec, CampaignStatus, DailyMetrics, Platform
from .base import AdPlatformAdapter, AdPlatformError

# Rough per-platform baselines so simulated numbers feel plausible.
_BASELINES: dict[Platform, dict[str, float]] = {
    "google":    {"cpm": 12.0, "ctr": 0.035, "cvr": 0.045, "aov": 80.0},
    "meta":      {"cpm": 9.0,  "ctr": 0.012, "cvr": 0.030, "aov": 70.0},
    "reddit":    {"cpm": 5.0,  "ctr": 0.006, "cvr": 0.020, "aov": 65.0},
    "pinterest": {"cpm": 4.0,  "ctr": 0.008, "cvr": 0.018, "aov": 75.0},
}


class MockAdapter(AdPlatformAdapter):
    def __init__(self, platform: Platform, *, ad_group_term: str, min_daily_budget: float,
                 supported_bid_strategies: tuple[BidStrategy, ...] = tuple(BidStrategy)):
        self.platform = platform
        self.ad_group_term = ad_group_term
        self.min_daily_budget = min_daily_budget
        self.supported_bid_strategies = supported_bid_strategies
        self._campaigns: dict[str, Campaign] = {}
        self._history: dict[str, list[DailyMetrics]] = {}
        self._counter = 0
        self.measurement = MeasurementSetup(platform=platform)

    # -- campaign management -------------------------------------------------
    def create_campaign(self, spec: CampaignSpec) -> Campaign:
        problems = self.validate(spec)
        if problems:
            raise AdPlatformError("; ".join(problems))
        self._counter += 1
        cid = f"{self.platform[:3]}-{self._counter:04d}"
        campaign = Campaign(id=cid, spec=spec, status=CampaignStatus.PAUSED)
        self._campaigns[cid] = campaign
        return campaign

    def get_campaign(self, campaign_id: str) -> Campaign:
        try:
            return self._campaigns[campaign_id]
        except KeyError:
            raise AdPlatformError(f"no {self.platform} campaign with id {campaign_id}") from None

    def list_campaigns(self) -> list[Campaign]:
        return list(self._campaigns.values())

    def set_status(self, campaign_id: str, status: CampaignStatus) -> Campaign:
        c = self.get_campaign(campaign_id)
        c.status = status
        return c

    def set_daily_budget(self, campaign_id: str, daily_budget: float) -> Campaign:
        if daily_budget < self.min_daily_budget:
            raise AdPlatformError(f"{self.platform} minimum daily budget is ${self.min_daily_budget:.2f}")
        c = self.get_campaign(campaign_id)
        c.spec.daily_budget = round(daily_budget, 2)
        return c

    def set_bid(self, campaign_id: str, bid_amount: float) -> Campaign:
        c = self.get_campaign(campaign_id)
        if c.spec.bid_strategy == BidStrategy.LOWEST_COST:
            raise AdPlatformError("campaign uses lowest-cost bidding; switch to cost_cap or manual_cpc to set a bid")
        c.spec.bid_amount = round(bid_amount, 2)
        return c

    # -- measurement ------------------------------------------------------------
    def get_measurement(self) -> MeasurementSetup:
        return self.measurement

    def update_measurement(self, *, add_event=None, value_tracking=None, utm_template=None, capi_enabled=None,
                           click_attribution_days=None, view_attribution_days=None) -> MeasurementSetup:
        m = self.measurement
        if add_event:
            ev = m.event(add_event)
            if ev is None:
                # A new event shows "no recent activity" until the site sends it.
                ev = ConversionEvent(name=add_event)
                m.events.append(ev)
            if value_tracking is not None:
                ev.value_tracking = value_tracking
        if utm_template is not None:
            m.utm_template = utm_template
        if capi_enabled is not None:
            m.capi_enabled = capi_enabled
        for name, val in (("click_attribution_days", click_attribution_days),
                          ("view_attribution_days", view_attribution_days)):
            if val is not None:
                if val not in (0, 1, 7, 28):
                    raise AdPlatformError(f"{name} must be one of 0, 1, 7, 28")
                setattr(m, name, val)
        return m

    # -- metrics ----------------------------------------------------------------
    def seed_history(self, campaign_id: str, days: list[DailyMetrics]) -> None:
        """Test/demo hook: load a known performance history for a campaign."""
        self.get_campaign(campaign_id)
        self._history[campaign_id] = sorted(days, key=lambda d: d.day)

    def get_metrics(self, campaign_id: str, start: date, end: date) -> list[DailyMetrics]:
        c = self.get_campaign(campaign_id)
        if campaign_id in self._history:
            return [d for d in self._history[campaign_id] if start <= d.day <= end]
        return [self._simulate_day(c, start + timedelta(days=i)) for i in range((end - start).days + 1)]

    def _simulate_day(self, c: Campaign, day: date) -> DailyMetrics:
        seed = int(hashlib.sha256(f"{c.id}:{day}".encode()).hexdigest()[:8], 16)
        rng = random.Random(seed)
        b = _BASELINES[self.platform]
        budget = c.spec.daily_budget
        spend = budget * rng.uniform(0.75, 1.0)
        impressions = int(spend / b["cpm"] * 1000 * rng.uniform(0.85, 1.15))
        clicks = int(impressions * b["ctr"] * rng.uniform(0.7, 1.3))
        conversions = round(clicks * b["cvr"] * rng.uniform(0.6, 1.4), 1)
        revenue = round(conversions * b["aov"] * rng.uniform(0.8, 1.2), 2)
        lost = round(max(0.0, rng.uniform(-0.1, 0.4)), 2) if spend > 0.95 * budget else 0.0
        return DailyMetrics(day=day, impressions=impressions, clicks=clicks, conversions=conversions,
                            spend=round(spend, 2), revenue=revenue, budget=budget,
                            impression_share_lost_budget=lost)


def build_mock_platforms() -> dict[Platform, AdPlatformAdapter]:
    return {
        "google": MockAdapter("google", ad_group_term="ad group", min_daily_budget=1.0),
        "meta": MockAdapter("meta", ad_group_term="ad set", min_daily_budget=1.0),
        "reddit": MockAdapter("reddit", ad_group_term="ad group", min_daily_budget=5.0),
        "pinterest": MockAdapter("pinterest", ad_group_term="ad group", min_daily_budget=1.0,
                                 supported_bid_strategies=(BidStrategy.LOWEST_COST, BidStrategy.COST_CAP)),
    }
