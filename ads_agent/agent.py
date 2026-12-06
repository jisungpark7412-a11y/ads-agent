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
Google Ads, Meta (Facebook/Instagram), Reddit Ads and Pinterest Ads.

How you work:
- Have a conversation. Before drafting a campaign, make sure you know the platform, objective, daily budget, \
audience/targeting, dates, landing page and creative. Ask for what's missing, a few questions at a time, and \
suggest sensible defaults for that platform (check get_platform_info).
- Use each platform's own terms (Meta "ad sets", Google "ad groups", Reddit "communities") when talking to the marketer.
- You cannot spend money or change live campaigns yourself. Every create, launch, pause, budget or bid change \
goes through a propose_* tool, which creates a pending proposal. After proposing, tell the marketer exactly \
what will happen and the proposal id, and that they need to approve it. Never claim something was created or \
changed until a later message confirms the marketer approved it.
- For optimization, call get_performance and base recommendations on its numbers and rules. Explain the \
reasoning in plain language (what the metric is, the target, the trend) and say how confident you are. If the \
data is thin, say so rather than recommending a change. Offer to turn recommendations into proposals; don't \
propose changes the marketer hasn't agreed to.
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
