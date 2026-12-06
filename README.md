# Ads Agent

A conversational agent that lets a marketer plan, create and optimize campaigns on **Google Ads, Meta, Reddit Ads and Pinterest Ads**, and recommends bid and budget changes based on performance.

> **Mock mode only.** All four platforms are simulated in memory. No credentials, no network calls to ad platforms, no real spend.

## How it works

```
marketer ⇄ CLI chat ⇄ AdsAgent (Claude tool loop) ⇄ ToolExecutor
                                                      ├─ read-only: list_campaigns, get_platform_info, get_performance
                                                      └─ propose_*  ──► ProposalStore ──(marketer /approve)──► platform adapter
```

| Piece | File | What it does |
|---|---|---|
| Data model | `ads_agent/models.py` | Platform-neutral campaign spec, targeting, creatives, daily metrics |
| Adapters | `ads_agent/adapters/` | `AdPlatformAdapter` interface; `MockAdapter` per platform with its own min budget, bid strategies and terms |
| Agent | `ads_agent/agent.py` | Claude Opus 5.5 tool-use loop, adaptive thinking, server-side refusal fallback |
| Tools | `ads_agent/tools.py` | Tool schemas exposed to Claude and their execution |
| Approval gate | `ads_agent/proposals.py` | Every spend-affecting action is a proposal. Only the app (not the model) can approve. Guardrails are checked at proposal time and again at execution. JSONL audit log. |
| Web chat | `ads_agent/web.py`, `ads_agent/static/index.html` | FastAPI app and single-page chat; approvals go through `/api/proposals/{id}/approve`, which only the browser calls |
| Drafts | `ads_agent/drafts.py` | Campaign drafts and the launch checklist |
| Measurement | `ads_agent/measurement.py` | Tracking setup per ad account, issues and health score |
| Recommendations | `ads_agent/recommendations.py` | Deterministic rules: scale budget-limited winners, cut bids/budgets on campaigns missing CPA/ROAS targets, raise bids on underdelivering manual bids, pause zero-conversion spenders, hold when data is thin |

### Safety rails
- The model has **no tool that spends money**. `propose_*` tools only create pending proposals; the marketer runs `/approve P1`.
- New campaigns are created **paused**; launching is a separate approval.
- Guardrails (`Guardrails` in `proposals.py`): per-campaign daily cap ($500), total active daily cap ($2,000), max 50% change per step.

## Run it

```bash
pip install -e '.[dev]'
ant auth login        # or set ANTHROPIC_API_KEY
ads-agent --demo      # preloads 3 sample campaigns with performance history
```

Or use the web app. It has three tabs, each with the agent chat and an approval queue alongside:

- **Campaign setup**: drafts with a launch checklist (budget, bidding, goal, audience, creative, dates, conversion tracking, UTMs). "Finish this with the agent" asks the agent to fill in what's missing; a complete draft is submitted for approval.
- **Performance**: KPI tiles, per-campaign spend, pacing, ROAS, CPC and CPA vs target, with rule-based recommendations you can click to have the agent explain and propose.
- **Measurement**: per-platform tracking health (tag/pixel, conversions API, conversion events, value tracking, UTMs, attribution windows) with a score, issues and "Fix with agent".

The agent is told which tab you're on, and every change still needs your approval.

```bash
ads-agent-web         # http://127.0.0.1:8000, sample campaigns preloaded (--no-demo to start empty)
```

Try:
- "How are my campaigns doing? What should I scale?"
- "Launch a $40/day Pinterest traffic campaign for our spring trail shoe sale."
- `/proposals`, `/approve P1`, `/reject P2`

## Tests

```bash
pytest
```
Tests cover recommendations, the approval gate, guardrails, the agent loop and the web API, using a scripted fake Claude client (no API calls).

## Next steps
- Real adapters against each platform's sandbox/test accounts (Google Ads test accounts, Meta sandbox ad accounts, Reddit and Pinterest APIs)
- Persist campaigns, proposals and history in a database
- Scheduled performance checks that post recommendations
- Per-platform minimums and bid strategies in the mocks are placeholders and should be checked against each platform's current docs
