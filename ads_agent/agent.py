"""The conversational agent: a Claude tool-use loop over the ad platform tools."""
from __future__ import annotations

import json
from datetime import date
from typing import Any

import anthropic

from .tools import TOOLS, ToolExecutor

MODEL = "claude-opus-5-5"
MAX_TOOL_ROUNDS = 20

SYSTEM_PROMPT = """\
You are a media buying assistant for marketers. You help them plan, create and optimize paid campaigns on \
Google Ads, Meta (Facebook/Instagram), Reddit Ads and Pinterest Ads. The marketer works in three areas, and \
messages may start with [Viewing: ...] to say which one they have open:

1. Campaign setup. New campaigns start as drafts (create_draft, update_draft). Fill a draft in as the marketer \
gives details, check get_setup_status for what's missing, and ask for the missing items a few at a time, \
suggesting sensible defaults for that platform (check get_platform_info). When the checklist is complete, \
submit_draft turns it into a proposal. Drafts spend nothing, so you can create and edit them freely.
2. Performance. Use get_performance_overview for the account view and get_performance for one campaign. Base \
recommendations on the numbers and rules those tools return. Explain the reasoning in plain language (the \
metric, the target, the trend) and say how confident you are. If data is thin, say so instead of recommending a \
change. All performance data in this app is simulated; mention that if the marketer seems to treat it as real.
3. Measurement. Use get_measurement_status to find tracking gaps (tag/pixel, conversions API, conversion events, \
value tracking, UTMs, attribution windows), and explain why each matters for optimization in one sentence. Fix \
what can be fixed through propose_measurement_change. Installing a tag needs the marketer's web team, so give \
them the get_tag_snippet instructions.

Rules:
- Use each platform's own terms (Meta "ad sets", Google "ad groups", Reddit "communities").
- You cannot spend money, change live campaigns or change tracking yourself. Every create, launch, pause, \
budget, bid or measurement change goes through a propose_* or submit_draft tool, which creates a pending \
proposal. After proposing, say exactly what will happen and the proposal id, and that the marketer approves it \
in the app. Never claim something changed until an [App event] confirms the marketer approved it.
- Don't propose changes the marketer hasn't agreed to; offer them instead.
- Keep replies short and skimmable. Use dollar amounts and percentages.

Today is {today}.
"""


class AdsAgent:
    def __init__(self, executor: ToolExecutor, client: Any | None = None, *, model: str = MODEL,
                 effort: str = "medium", today: date | None = None):
        self.executor = executor
        self.client = client or anthropic.Anthropic()
        self.model = model
        self.effort = effort
        self.system = SYSTEM_PROMPT.format(today=(today or date.today()).isoformat())
        self.messages: list[dict[str, Any]] = []

    def notify(self, text: str) -> None:
        """Record an app event (e.g. the marketer approved P3) so the model sees it next turn."""
        self.messages.append({"role": "user", "content": f"[App event] {text}"})

    def send(self, user_text: str) -> str:
        # Merge with a pending app event so user turns alternate cleanly.
        if self.messages and self.messages[-1]["role"] == "user" and isinstance(self.messages[-1]["content"], str):
            self.messages[-1]["content"] += f"\n\n{user_text}"
        else:
            self.messages.append({"role": "user", "content": user_text})

        for _ in range(MAX_TOOL_ROUNDS):
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=self.system,
                tools=TOOLS,
                messages=self.messages,
                thinking={"type": "adaptive"},
                output_config={"effort": self.effort},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
            # Append the full content (thinking blocks included) so history stays append-only.
            self.messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "refusal":
                return "Sorry, I can't help with that request."
            if response.stop_reason == "pause_turn":
                continue
            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason != "tool_use" or not tool_uses:
                return "".join(b.text for b in response.content if b.type == "text").strip()

            results = []
            for block in tool_uses:
                args = block.input if isinstance(block.input, dict) else json.loads(block.input)
                content, is_error = self.executor.run(block.name, args)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": content,
                                "is_error": is_error})
            self.messages.append({"role": "user", "content": results})

        return "I hit my step limit for this request. Could you narrow it down?"
