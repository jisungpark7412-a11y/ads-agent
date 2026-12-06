"""Platform-neutral data model shared by the agent, adapters and recommender."""
from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

Platform = Literal["google", "meta", "reddit", "pinterest"]
PLATFORMS: tuple[Platform, ...] = ("google", "meta", "reddit", "pinterest")


class Objective(str, Enum):
    AWARENESS = "awareness"
    TRAFFIC = "traffic"
    CONVERSIONS = "conversions"
    APP_INSTALLS = "app_installs"


class BidStrategy(str, Enum):
    LOWEST_COST = "lowest_cost"   # auto bidding, no cap
    COST_CAP = "cost_cap"         # target CPA / cost cap
    MANUAL_CPC = "manual_cpc"     # fixed max CPC bid


class CampaignStatus(str, Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    PAUSED = "paused"


class Targeting(BaseModel):
    locations: list[str] = Field(default_factory=lambda: ["US"])
    age_min: int | None = None
    age_max: int | None = None
    interests: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)       # Google search, Pinterest
    communities: list[str] = Field(default_factory=list)    # Reddit subreddits


class Creative(BaseModel):
    headline: str
    body: str
    landing_url: str
    image_url: str | None = None
    call_to_action: str = "Learn more"


class CampaignSpec(BaseModel):
    """What the marketer wants to launch, independent of platform."""
    platform: Platform
    name: str
    objective: Objective
    daily_budget: float = Field(gt=0, description="USD per day")
    bid_strategy: BidStrategy = BidStrategy.LOWEST_COST
    bid_amount: float | None = Field(default=None, description="Max CPC or target CPA in USD")
    target_cpa: float | None = None
    target_roas: float | None = None
    start_date: date | None = None
    end_date: date | None = None
    targeting: Targeting = Field(default_factory=Targeting)
    creatives: list[Creative] = Field(default_factory=list)
    conversion_event: str | None = Field(default=None, description="Conversion event the campaign optimizes for")


class Campaign(BaseModel):
    id: str
    spec: CampaignSpec
    status: CampaignStatus = CampaignStatus.PAUSED
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class DailyMetrics(BaseModel):
    day: date
    impressions: int
    clicks: int
    conversions: float
    spend: float
    revenue: float
    budget: float
    impression_share_lost_budget: float = 0.0  # 0..1, share of auctions lost to budget

    @property
    def ctr(self) -> float:
        return self.clicks / self.impressions if self.impressions else 0.0

    @property
    def cpc(self) -> float:
        return self.spend / self.clicks if self.clicks else 0.0

    @property
    def cpa(self) -> float | None:
        return self.spend / self.conversions if self.conversions else None

    @property
    def roas(self) -> float:
        return self.revenue / self.spend if self.spend else 0.0
