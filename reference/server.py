#!/usr/bin/env python3
"""
HULK Relay Protocol Server v0.1
FastAPI server for AI work-order handoff between models.
Port: 8057
"""

import os
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, List, Literal

from fastapi import FastAPI, HTTPException, Header, Query
from pydantic import BaseModel, Field
import uvicorn

# --- Configuration ---
RELAY_KEY = os.environ.get("RELAY_KEY", "hulk-relay-dev")
DB_PATH = Path.home() / "hulk" / "relay" / "work-orders.db"
LOG_PATH = Path.home() / "hulk" / "relay" / "transitions.jsonl"
CONFIG_DIR = Path.home() / "hulk" / "relay" / "config"

# --- Ensure directories exist ---
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
CONFIG_DIR.mkdir(parents=True, exist_ok=True)

# --- Database Setup ---
def init_db():
    conn = sqlite3.connect(str(DB_PATH))
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS work_orders (
            id TEXT PRIMARY KEY,
            data TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            status TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_status ON work_orders(status)
    """)
    conn.commit()
    conn.close()

def log_transition(work_order_id: str, from_status: str, to_status: str, 
                   from_ai: Optional[str], to_ai: Optional[str], 
                   triggered_by: str = "system"):
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "work_order_id": work_order_id,
        "from_status": from_status,
        "to_status": to_status,
        "from_ai": from_ai,
        "to_ai": to_ai,
        "triggered_by": triggered_by
    }
    with open(LOG_PATH, "a") as f:
        f.write(json.dumps(entry, separators=(",", ":")) + "\n")

# --- Pydantic Models ---
class ContextSummary(BaseModel):
    objective: str = ""
    constraints: List[str] = []
    inputs: dict = {}

class FileOutput(BaseModel):
    path: str = ""
    type: str = ""
    ready: bool = False

class Outputs(BaseModel):
    files: List[FileOutput] = []
    summary: str = ""
    blockers: List[str] = []
    confidence: float = 0.0

class NextStep(BaseModel):
    ai: str = ""
    action: str = ""
    context_to_pass: List[str] = []

class Metrics(BaseModel):
    tokens_used: int = 0
    elapsed_sec: int = 0
    cost_usd: float = 0.0

class WorkOrderBase(BaseModel):
    task: str
    context_summary: ContextSummary = Field(default_factory=ContextSummary)
    chain: List[str] = []

class WorkOrderCreate(WorkOrderBase):
    pass

class WorkOrderUpdate(BaseModel):
    status: Optional[str] = None
    current_ai: Optional[str] = None
    context_summary: Optional[ContextSummary] = None
    outputs: Optional[Outputs] = None
    next_step: Optional[NextStep] = None
    metrics: Optional[Metrics] = None

class WorkOrderResponse(BaseModel):
    id: str
    created_at: str
    task: str
    status: str
    current_ai: Optional[str]
    chain: List[str]
    context_summary: ContextSummary
    outputs: Outputs
    next_step: NextStep
    metrics: Metrics

# --- FastAPI App ---
app = FastAPI(title="HULK Relay", version="0.1.0")

def verify_key(x_relay_key: Optional[str] = Header(None)):
    if x_relay_key != RELAY_KEY:
        raise HTTPException(status_code=401, detail="Invalid relay key")
    return x_relay_key

# --- API Endpoints ---

@app.post("/work-order", response_model=WorkOrderResponse)
def create_work_order(wo: WorkOrderCreate, key: Optional[str] = Header(None, alias="X-Relay-Key")):
    verify_key(key)
    
    now = datetime.now(timezone.utc).isoformat()
    wo_id = f"task-{uuid.uuid4()}"
    
    # Build full work order
    full_wo = {
        "id": wo_id,
        "created_at": now,
        "task": wo.task,
        "status": "pending",
        "current_ai": None,
        "chain": wo.chain,
        "context_summary": wo.context_summary.model_dump(),
        "outputs": {
            "files": [],
            "summary": "",
            "blockers": [],
            "confidence": 0.0
        },
        "next_step": {
            "ai": wo.chain[0] if wo.chain else "",
            "action": "awaiting_pickup",
            "context_to_pass": []
        },
        "metrics": {
            "tokens_used": 0,
            "elapsed_sec": 0,
            "cost_usd": 0.0
        }
    }
    
    # Store in DB
    conn = sqlite3.connect(str(DB_PATH))
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO work_orders (id, data, created_at, updated_at, status) VALUES (?, ?, ?, ?, ?)",
        (wo_id, json.dumps(full_wo), now, now, "pending")
    )
    conn.commit()
    conn.close()
    
    # Log transition
    log_transition(wo_id, "none", "pending", None, None, "create")
    
    return WorkOrderResponse(**full_wo)

@app.get("/work-order/{wo_id}", response_model=WorkOrderResponse)
def get_work_order(wo_id: str, key: Optional[str] = Header(None, alias="X-Relay-Key")):
    verify_key(key)
    
    conn = sqlite3.connect(str(DB_PATH))
    cursor = conn.cursor()
    cursor.execute("SELECT data FROM work_orders WHERE id = ?", (wo_id,))
    row = cursor.fetchone()
    conn.close()
    
    if not row:
        raise HTTPException(status_code=404, detail="Work order not found")
    
    data = json.loads(row[0])
    return WorkOrderResponse(**data)

@app.patch("/work-order/{wo_id}", response_model=WorkOrderResponse)
def update_work_order(wo_id: str, update: WorkOrderUpdate, 
                      key: Optional[str] = Header(None, alias="X-Relay-Key")):
    verify_key(key)
    
    conn = sqlite3.connect(str(DB_PATH))
    cursor = conn.cursor()
    cursor.execute("SELECT data, status FROM work_orders WHERE id = ?", (wo_id,))
    row = cursor.fetchone()
    
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Work order not found")
    
    data = json.loads(row[0])
    old_status = row[1]
    
    # Validate status transition
    valid_statuses = ["pending", "in_progress", "blocked", "complete"]
    if update.status and update.status not in valid_statuses:
        conn.close()
        raise HTTPException(status_code=409, detail=f"Invalid status: {update.status}")
    
    # Apply updates
    if update.status:
        data["status"] = update.status
    if update.current_ai is not None:
        data["current_ai"] = update.current_ai
    if update.context_summary:
        data["context_summary"] = update.context_summary.model_dump()
    if update.outputs:
        data["outputs"] = update.outputs.model_dump()
    if update.next_step:
        data["next_step"] = update.next_step.model_dump()
    if update.metrics:
        data["metrics"] = update.metrics.model_dump()
    
    now = datetime.now(timezone.utc).isoformat()
    data["updated_at"] = now
    
    # Update DB
    cursor.execute(
        "UPDATE work_orders SET data = ?, updated_at = ?, status = ? WHERE id = ?",
        (json.dumps(data), now, data["status"], wo_id)
    )
    conn.commit()
    conn.close()
    
    # Log transition if status changed
    if update.status and update.status != old_status:
        log_transition(wo_id, old_status, update.status, 
                      data.get("current_ai"), 
                      update.next_step.ai if update.next_step else None,
                      "patch")
    
    return WorkOrderResponse(**data)

@app.get("/work-orders")
def list_work_orders(
    status: Optional[str] = Query(None),
    key: Optional[str] = Header(None, alias="X-Relay-Key")
):
    verify_key(key)
    
    conn = sqlite3.connect(str(DB_PATH))
    cursor = conn.cursor()
    
    if status:
        if status not in ["pending", "in_progress", "blocked", "complete"]:
            conn.close()
            raise HTTPException(status_code=400, detail="Invalid status filter")
        cursor.execute("SELECT data FROM work_orders WHERE status = ? ORDER BY created_at DESC", (status,))
    else:
        cursor.execute("SELECT data FROM work_orders ORDER BY created_at DESC")
    
    rows = cursor.fetchall()
    conn.close()
    
    return {"work_orders": [json.loads(r[0]) for r in rows]}

@app.on_event("startup")
async def startup():
    init_db()

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8057)