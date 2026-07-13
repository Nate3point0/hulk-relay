# HULK Relay Protocol Specification v0.1

## Overview

The HULK Relay Protocol standardizes handoffs between AI models (Claude, Kimi, Ollama, etc.) using immutable, append-only work orders. Instead of copying full conversation histories, models pass compressed context summaries through a centralized relay server.

**Core Principle**: *Never re-read the full chat. Read the summary, execute your step, append your result.*

## Work Order Schema

### Root Object

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `work_order` | Object | Yes | Container for all fields |

### Work Order Fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `id` | String (UUID) | Yes | `task-[uuid]` format |
| `created_at` | ISO8601 | Yes | Creation timestamp |
| `task` | String | Yes | One-line objective |
| `status` | Enum | Yes | `pending`, `in_progress`, `blocked`, `complete` |
| `current_ai` | String\|null | No | Model currently holding the baton |
| `chain` | Array<String> | Yes | Ordered list of task types/models |
| `context_summary` | Object | Yes | Compressed input state |
| `outputs` | Object | Yes | Accumulated results |
| `next_step` | Object | Yes | Routing instruction |
| `metrics` | Object | Yes | Token/cost tracking |

### context_summary

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `objective` | String | Yes | Clear statement of goal |
| `constraints` | Array<String> | Yes | Limitations (may be empty) |
| `inputs` | Object | Yes | Key-value task inputs |

### outputs

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `files` | Array | Yes | Output file manifests |
| `files[].path` | String | Yes | Relative path |
| `files[].type` | String | Yes | MIME type or ext |
| `files[].ready` | Boolean | Yes | Ready for next step? |
| `summary` | String | Yes | Accumulated text results |
| `blockers` | Array<String> | Yes | Blocking issues (empty if none) |
| `confidence` | Number | Yes | 0.0–1.0 score |

### next_step

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `ai` | String | Yes | Task type key from routes.yaml |
| `action` | String | Yes | Instruction for this AI |
| `context_to_pass` | Array<String> | Yes | Keys to include from previous outputs |

### metrics

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `tokens_used` | Integer | Yes | Cumulative token count |
| `elapsed_sec` | Integer | Yes | Processing time |
| `cost_usd` | Number | Yes | Estimated spend |

## Status State Machine

```
pending ──▶ in_progress ──▶ complete
    │            │
    └────────────┴──▶ blocked
```

**Allowed Transitions**:
- `pending` → `in_progress`: Dispatch begins execution
- `pending` → `blocked`: Pre-validation fails
- `in_progress` → `complete`: Chain finished successfully
- `in_progress` → `blocked`: Execution error or budget exceeded
- `blocked` → `in_progress`: Manual retry (clear blockers first)
- `blocked` → `complete`: Not allowed (must retry first)

## Authentication

All endpoints require the `X-Relay-Key` header.

```
X-Relay-Key: hulk-relay-dev
```

The server validates against `RELAY_KEY` environment variable (default: `hulk-relay-dev`).

## Transition Log Format

`transitions.jsonl` (append-only):

```json
{"ts": "2026-01-15T09:23:01Z", "wo_id": "task-xxx", "from": "pending", "to": "in_progress", "actor": "dispatch", "meta": {"model": "claude-code"}}
{"ts": "2026-01-15T09:23:45Z", "wo_id": "task-xxx", "from": "in_progress", "to": "complete", "actor": "dispatch", "meta": {"tokens": 450}}
```

Fields:
- `ts`: ISO8601 timestamp
- `wo_id`: Work order ID
- `from`: Previous status
- `to`: New status
- `actor`: System component (dispatch, human, guard)
- `meta`: Arbitrary JSON context

## Routing Configuration

`routes.yaml` format:

```yaml
routes:
  <task_type>:
    model: <openai-model-id>
    paid: <boolean>
    description: <string>

default:
  model: <fallback-model>
  paid: false
```

Example:
```yaml
routes:
  code:
    model: claude-code
    paid: true
    description: "Code generation and refactoring"
  verify:
    model: dolphin-llama3
    paid: false
    description: "Local verification"

default:
  model: phi3.5
  paid: false
```

The `dispatch` engine maps `next_step.ai` to a `task_type` key in this file.

## Versioning Policy

- **v0.1**: Frozen. No breaking changes. Schema is locked.
- **v0.x**: Additive changes only. New optional fields may be added to the schema, but required fields and existing field semantics remain stable.
- **v1.0**: Will be declared when the protocol graduates from "underdog experiment" to "production standard."

Work orders created under v0.1 will remain valid for all v0.x releases.

## Cost Circuit Breaking

Before executing any `paid: true` route, `dispatch` calls:

```python
from guard import budget_ok
ok, info = budget_ok("relay")
```

If `ok` is `False`, the work order is PATCHed to `blocked` with `outputs.blockers` containing `info`.

## Model Proxy Interface

`dispatch` communicates with models via an OpenAI-compatible endpoint:

```
POST /v1/chat/completions
Authorization: Bearer <LITELLM_MASTER_KEY>
```

Request:
```json
{
  "model": "<from-routes.yaml>",
  "messages": [{"role": "user", "content": "<constructed-prompt>"}],
  "temperature": 0.2,
  "max_tokens": 2000
}
```

Response `choices[0].message.content` is appended to the work order summary.

## Compression Philosophy

Full chat logs are an anti-pattern for multi-model workflows. The Relay Protocol enforces:

1. **Summarization**: Each step appends a ≤300 char summary, not full output
2. **Context Selection**: `context_to_pass` explicitly declares what the next model needs
3. **Immutable History**: Previous steps are referenced, not re-executed

This keeps context windows small and costs predictable.

---

*Specification Version: v0.1 (Frozen)*  
*Protocol: HULK Relay*  
*Tone: Underdog engineering*