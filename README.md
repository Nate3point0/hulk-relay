# HULK Relay

> Stop copy-pasting context between Claude, ChatGPT, Kimi, and your local Ollama models.  
> Run a **relay race** instead of a marathon of Ctrl+C, Ctrl+V.

## The Problem

You're juggling four different AI models because Claude codes better, Kimi researches deeper, and Ollama is free and local. So you copy the output from one, paste it into the next, add "here's what the previous model said...", and repeat until your context window explodes.

**HULK Relay** replaces that circus with a protocol: compressed handoffs between models via a centralized work order. Each AI sees only what it needs—objective, constraints, previous summary—then passes the baton to the next runner in the chain.

## Architecture

```
┌─────────────┐      ┌──────────────┐      ┌─────────────┐
│   Human     │─────▶│ Relay Server │─────▶│  Dispatch   │
│  (Creates)  │      │   (SQLite)   │      │   Engine    │
└─────────────┘      └──────────────┘      └─────────────┘
                                                  │
              ┌───────────────────────────────────┼───────────────────────────────────┐
              ▼                                   ▼                                   ▼
        ┌──────────┐                        ┌──────────┐                        ┌──────────┐
        │  Claude  │───────────────────────▶│ Kimi K2  │───────────────────────▶│  Ollama  │
        │ (coding) │                        │(research)│                        │(verify)  │
        └──────────┘                        └──────────┘                        └──────────┘
```

1. **Relay Server**: SQLite-backed FastAPI holding work orders (port 8057)
2. **Dispatch**: Python agent that executes `next_step` against the model proxy
3. **Model Proxy**: OpenAI-compatible endpoint routing to Claude/Kimi/Ollama (port 4000)
4. **Work Order**: Immutable JSON handoff with context summaries, not full chat logs

## Quickstart

### 1. Start the Relay Server
```bash
export RELAY_KEY="hulk-relay-dev"
python relay_server.py  # Runs on 127.0.0.1:8057
```

### 2. Create a Work Order
```bash
curl -X POST http://127.0.0.1:8057/work-order \
  -H "X-Relay-Key: hulk-relay-dev" \
  -H "Content-Type: application/json" \
  -d '{
    "task": "Refactor auth module",
    "chain": ["code", "verify"],
    "context_summary": {
      "objective": "Refactor the JWT auth to use Pydantic v2",
      "constraints": ["Keep backward compatibility", "Add tests"],
      "inputs": {"file": "auth.py"}
    },
    "next_step": {
      "ai": "code",
      "action": "Generate refactored code",
      "context_to_pass": ["objective", "constraints", "inputs"]
    }
  }'
# Returns: task-a1b2c3d4-...
```

### 3. Dispatch It
```bash
# Single shot
python dispatch.py task-a1b2c3d4-...

# Or watch mode (polls every 30s)
python dispatch.py --watch --interval 30
```

### 4. Check Status
```bash
curl http://127.0.0.1:8057/work-order/task-a1b2c3d4-... \
  -H "X-Relay-Key: hulk-relay-dev"
```

## Example Lifecycle

A typical "code and verify" workflow:

1. **Create**: Human submits work order with `chain: ["code", "verify"]`, `status: pending`
2. **Dispatch (Watch)**: Picks up order, sees `next_step.ai: "code"`
3. **Routing**: `routes.yaml` maps `"code"` → `claude-code` (paid)
4. **Budget Check**: `guard.py` confirms budget OK
5. **Execution**: Dispatch builds prompt from objective + inputs, calls proxy
6. **Update**: PATCH summary with result, advance `next_step.ai` to `"verify"`, `status: in_progress`
7. **Second Pass**: Dispatch sees `"verify"` → `dolphin-llama3` (local), executes, marks `complete`

No copy-paste. No context window bloat. Just batons.

## Configuration

- `routes.yaml`: Maps task types to models and cost flags
- `guard.py`: Exposes `budget_ok(source: str)` for cost circuit-breaking
- Env vars: `RELAY_KEY`, `LITELLM_MASTER_KEY`, `PROXY_URL`

## Documentation

- [SPEC.md](SPEC.md) — Full protocol specification, schema, and state machine
- [LICENSE](LICENSE) — MIT

## Why v0.1 is Frozen

The v0.1 schema is locked. We add fields in v0.2, v0.3, etc., but we never break existing work orders. Your relay race shouldn't crash because the baton changed shape.

---

*Built for builders who'd rather orchestrate models than babysit chat windows.*