# HULK Relay 🤝🤖

**AI-to-AI work handoff protocol. Relay race, not copy-paste.**

Stop manually shuttling context between Claude, Kimi, ChatGPT, and your local models. HULK Relay is a compact work-order format that lets AI agents hand off *finished, structured work* to each other — so multi-model workflows run like a team, not a clipboard.

## The Problem

You use 3+ AI tools. Every handoff means:
- Re-explaining the project from scratch
- Losing decisions, constraints, and context
- Answering the same questions twice
- 20 minutes of prompt archaeology per session

## The Fix

A **work order packet**: goal, current state, decisions made, constraints, artifacts, and the exact next action — compressed into a format any LLM can ingest in one message.

```
WORK ORDER #12
├── Goal: what "done" looks like
├── State: what's built, what broke, what's decided
├── Constraints: budget, stack, brand, non-negotiables
├── Artifacts: files, links, IDs the next agent needs
└── Next Action: ONE clear instruction
```

Receiver agent reads the packet and *continues* — no recap, no re-litigating, no lost context.

## Quickstart

1. Read [`SPEC.md`](SPEC.md) — the full protocol spec
2. Copy the work-order template from [`reference/`](reference/)
3. End every AI session by filling the packet
4. Start the next session (any model) by pasting it

That's it. No server, no dependencies, works with any LLM.

## Who This Is For

- Solo operators running multi-AI workflows (Claude + local Ollama + ChatGPT + Kimi)
- Automation builders handing work between agent runs
- Anyone tired of being the middleware between their own AI tools

## Part of the HULK Stack

HULK Relay is the coordination layer of [HULK](https://github.com/Nate3point0) — a self-hosted, revenue-generating AI business server. Related: [`hulk-skills`](https://github.com/Nate3point0/hulk-skills) — 30+ agent skills that produce and consume these work orders.

## License

MIT — see [LICENSE](LICENSE)

---

*Built in public by a one-person AI operation. If this saves you a session of re-explaining, a ⭐ helps others find it.*
