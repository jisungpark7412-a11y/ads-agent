"""The interface every ad platform adapter implements.

The agent only ever talks to this interface. Real adapters (Google Ads API,
Meta Marketing API, Reddit Ads API, Pinterest Ads API) map the neutral model
onto each platform's objects; the mock adapter simulates them.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date

from ..measurement import MeasurementSetup
from ..models import BidStrategy, Campaign, CampaignSpec, CampaignStatus, DailyMetrics, Platform


class AdPlatformError(Exception):
    pass


class AdPlatformAdapter(ABC):
    platform: Platform
    #: What the platform calls the level under a campaign (shown to the marketer).
    ad_group_term: str = "ad group"
    min_daily_budget: float = 1.0
    supported_bid_strategies: tuple[BidStrategy, ...] = tuple(BidStrategy)

    def validate(self, spec: CampaignSpec) -> list[str]:
        """Return human-readable problems with a spec for this platform (empty if valid)."""
        problems = []
        if spec.daily_budget < self.min_daily_budget:
            problems.append(f"{self.platform} requires a daily budget of at least ${self.min_daily_budget:.2f}")
        if spec.bid_strategy not in self.supported_bid_strategies:
            problems.append(f"{self.platform} does not support bid strategy '{spec.bid_strategy.value}'")
        if spec.bid_strategy in (BidStrategy.COST_CAP, BidStrategy.MANUAL_CPC) and not spec.bid_amount:
            problems.append(f"bid strategy '{spec.bid_strategy.value}' needs a bid_amount")
        if not spec.creatives:
            problems.append("at least one creative is required")
        return problems

    @abstractmethod
    def create_campaign(self, spec: CampaignSpec) -> Campaign: ...

    @abstractmethod
    def get_campaign(self, campaign_id: str) -> Campaign: ...

    @abstractmethod
    def list_campaigns(self) -> list[Campaign]: ...

    @abstractmethod
    def set_status(self, campaign_id: str, status: CampaignStatus) -> Campaign: ...

    @abstractmethod
    def set_daily_budget(self, campaign_id: str, daily_budget: float) -> Campaign: ...

    @abstractmethod
    def set_bid(self, campaign_id: str, bid_amount: float) -> Campaign: ...

    @abstractmethod
    def get_metrics(self, campaign_id: str, start: date, end: date) -> list[DailyMetrics]: ...

    # -- measurement --------------------------------------------------------------
    @abstractmethod
    def get_measurement(self) -> MeasurementSetup: ...

    @abstractmethod
    def update_measurement(self, *, add_event: str | None = None, value_tracking: bool | None = None,
                           utm_template: str | None = None, capi_enabled: bool | None = None,
                           click_attribution_days: int | None = None,
                           view_attribution_days: int | None = None) -> MeasurementSetup: ...
