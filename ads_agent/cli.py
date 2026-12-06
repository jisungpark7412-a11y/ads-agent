"""Terminal chat for the ads agent.

Commands the marketer types (handled by the app, never by the model):
  /proposals          list pending proposals
  /approve P1         approve and execute a proposal
  /reject P1          reject a proposal
  /quit
"""
from __future__ import annotations

import argparse
from pathlib import Path

from .adapters import build_mock_platforms
from .agent import AdsAgent
from .demo import seed_demo_campaigns
from .proposals import Guardrails, ProposalStore
from .tools import ToolExecutor


def main() -> None:
    ap = argparse.ArgumentParser(description="Chat with the ads buying agent (mock platforms, no real spend).")
    ap.add_argument("--demo", action="store_true", help="preload sample campaigns with performance history")
    ap.add_argument("--audit-log", default="audit.jsonl")
    args = ap.parse_args()

    platforms = build_mock_platforms()
    if args.demo:
        seed_demo_campaigns(platforms)
    store = ProposalStore(platforms, Guardrails(), audit_path=Path(args.audit_log))
    agent = AdsAgent(ToolExecutor(store))

    print("Ads agent (mock mode, no real spend). Type /proposals, /approve ID, /reject ID or /quit.\n")
    while True:
        try:
            text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            continue
        if text == "/quit":
            break
        if text == "/proposals":
            pending = store.pending()
            print("\n".join(f"  {p.id}: {p.summary}" for p in pending) or "  (none pending)")
            continue
        if text.startswith(("/approve", "/reject")):
            cmd, _, pid = text.partition(" ")
            try:
                p = store.approve(pid.strip()) if cmd == "/approve" else store.reject(pid.strip())
            except (KeyError, ValueError) as e:
                print(f"  {e}")
                continue
            msg = f"{p.id} {p.status.value}: {p.result or p.summary}"
            print(f"  {msg}")
            agent.notify(f"The marketer {cmd[1:]}d proposal {msg}")
            continue
        print(f"\nagent> {agent.send(text)}\n")


if __name__ == "__main__":
    main()
