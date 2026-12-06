"""Measurement setup per ad account: tag/pixel, server-side conversions API, conversion events, UTMs, attribution."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .models import Platform

TAG_NAMES: dict[Platform, str] = {"google": "Google tag (gtag.js)", "meta": "Meta Pixel",
                                  "reddit": "Reddit Pixel", "pinterest": "Pinterest Tag"}
CAPI_NAMES: dict[Platform, str] = {"google": "Enhanced conversions", "meta": "Conversions API",
                                   "reddit": "Reddit Conversions API", "pinterest": "Pinterest Conversions API"}
DEFAULT_UTM = "utm_source={platform}&utm_medium=paid_social&utm_campaign={{campaign_name}}"

EventStatus = Literal["active", "no_recent_activity", "not_firing"]


class ConversionEvent(BaseModel):
    name: str                                  # e.g. "purchase", "lead", "add_to_cart"
    status: EventStatus = "no_recent_activity"
    value_tracking: bool = False               # sends revenue/value
    count_7d: int = 0


class MeasurementSetup(BaseModel):
    platform: Platform
    tag_installed: bool = False
    tag_last_seen_hours: float | None = None
    capi_enabled: bool = False
    events: list[ConversionEvent] = Field(default_factory=list)
    utm_template: str | None = None
    click_attribution_days: int = 7
    view_attribution_days: int = 1

    def event(self, name: str) -> ConversionEvent | None:
        return next((e for e in self.events if e.name == name), None)

    def issues(self) -> list[dict]:
        """Problems ranked by severity, each with a plain-language fix."""
        out = []
        tag = TAG_NAMES[self.platform]
        if not self.tag_installed:
            out.append({"severity": "critical", "item": "tag", "message": f"{tag} is not installed on the site",
                        "fix": f"Install the {tag} on every page (ask the agent for the snippet)."})
        elif self.tag_last_seen_hours is not None and self.tag_last_seen_hours > 24:
            out.append({"severity": "serious", "item": "tag",
                        "message": f"{tag} hasn't fired in {self.tag_last_seen_hours:.0f} hours",
                        "fix": "Check that the tag is still on the site and not blocked by a consent banner."})
        if not self.events:
            out.append({"severity": "critical", "item": "events", "message": "No conversion events are set up",
                        "fix": "Add at least one conversion event, such as purchase or lead."})
        for e in self.events:
            if e.status == "not_firing":
                out.append({"severity": "serious", "item": f"event:{e.name}",
                            "message": f"'{e.name}' event is not firing",
                            "fix": f"Check the '{e.name}' event code on the confirmation page."})
            if e.name == "purchase" and not e.value_tracking:
                out.append({"severity": "warning", "item": f"event:{e.name}",
                            "message": "Purchases are tracked without order value",
                            "fix": "Send order value so ROAS can be measured and optimized."})
        if not self.capi_enabled:
            out.append({"severity": "warning", "item": "capi",
                        "message": f"{CAPI_NAMES[self.platform]} is off",
                        "fix": "Server-side events recover conversions lost to browsers and ad blockers."})
        if not self.utm_template:
            out.append({"severity": "warning", "item": "utm", "message": "No UTM template",
                        "fix": "Add UTMs so analytics can attribute traffic to this platform."})
        return out

    def score(self) -> int:
        """0-100 health score; critical -40, serious -20, warning -10."""
        penalty = {"critical": 40, "serious": 20, "warning": 10}
        return max(0, 100 - sum(penalty[i["severity"]] for i in self.issues()))


def tag_snippet(platform: Platform, account_id: str = "MOCK-123") -> str:
    """Placeholder install snippet. Real snippets come from each platform's events manager."""
    return (f"<!-- {TAG_NAMES[platform]} (mock placeholder for account {account_id}). "
            f"Copy the real snippet from the {platform} ads manager and paste it before </head> on every page. -->")
