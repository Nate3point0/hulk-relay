#!/usr/bin/env python3
"""
HULK Relay CLI v0.1
Command-line interface for work-order management.
"""

import os
import sys
import json
import argparse
import uuid
from pathlib import Path

import requests
import yaml

# --- Configuration ---
RELAY_KEY = os.environ.get("RELAY_KEY", "hulk-relay-dev")
BASE_URL = "http://127.0.0.1:8057"
HEADERS = {"X-Relay-Key": RELAY_KEY}

CONFIG_PATH = Path.home() / "hulk" / "relay" / "config" / "routes.yaml"

def load_routes():
    """Load routing configuration."""
    if not CONFIG_PATH.exists():
        return {}
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f) or {}

def guard_check(source: str = "relay") -> tuple[bool, dict]:
    """Check budget before dispatching to paid models."""
    guard_path = Path.home() / "hulk"
    sys.path.insert(0, str(guard_path))
    try:
        from guard import budget_ok
        return budget_ok(source)
    except ImportError:
        # If guard.py not available, assume OK
        return True, {}

def cmd_create(args):
    """Create a new work order."""
    routes = load_routes()
    route = routes.get("routes", {}).get(args.task_type, routes.get("default", {}))
    
    # Check budget if paid model
    if route.get("paid", False):
        ok, info = guard_check("relay")
        if not ok:
            print(f"BUDGET BLOCKED: {info}")
            sys.exit(1)
    
    # Build chain from route or explicit
    chain = args.chain.split(",") if args.chain else [route.get("model", "local")]
    
    payload = {
        "task": args.task,
        "context_summary": {
            "objective": args.objective or args.task,
            "constraints": args.constraints.split(",") if args.constraints else [],
            "inputs": json.loads(args.inputs) if args.inputs else {}
        },
        "chain": chain
    }
    
    resp = requests.post(f"{BASE_URL}/work-order", headers=HEADERS, json=payload)
    if resp.status_code == 401:
        print("ERROR: Invalid relay key")
        sys.exit(1)
    if resp.status_code != 200:
        print(f"ERROR: {resp.status_code} - {resp.text}")
        sys.exit(1)
    
    data = resp.json()
    print(f"Created: {data['id']}")
    print(f"Status: {data['status']}")
    print(f"Next AI: {data['next_step']['ai']}")
    return data

def cmd_show(args):
    """Show work order details."""
    resp = requests.get(f"{BASE_URL}/work-order/{args.id}", headers=HEADERS)
    if resp.status_code == 404:
        print(f"ERROR: Work order {args.id} not found")
        sys.exit(1)
    if resp.status_code == 401:
        print("ERROR: Invalid relay key")
        sys.exit(1)
    
    data = resp.json()
    print(json.dumps(data, indent=2))

def cmd_list(args):
    """List work orders."""
    url = f"{BASE_URL}/work-orders"
    if args.status:
        url += f"?status={args.status}"
    
    resp = requests.get(url, headers=HEADERS)
    if resp.status_code != 200:
        print(f"ERROR: {resp.status_code}")
        sys.exit(1)
    
    data = resp.json()
    orders = data.get("work_orders", [])
    
    print(f"{'ID':<40} {'Status':<12} {'Current AI':<20} {'Task'}")
    print("-" * 90)
    for wo in orders[:args.limit]:
        task = wo['task'][:40] + "..." if len(wo['task']) > 40 else wo['task']
        print(f"{wo['id']:<40} {wo['status']:<12} {str(wo.get('current_ai', '-')):<20} {task}")

def cmd_next(args):
    """Get next handoff for a work order."""
    # First get current state
    resp = requests.get(f"{BASE_URL}/work-order/{args.id}", headers=HEADERS)
    if resp.status_code == 404:
        print(f"ERROR: Work order {args.id} not found")
        sys.exit(1)
    if resp.status_code == 401:
        print("ERROR: Invalid relay key")
        sys.exit(1)
    
    data = resp.json()
    
    # Check if complete
    if data["status"] == "complete":
        print("Work order is complete. No next step.")
        return
    
    # Build handoff JSON
    next_ai = data["next_step"]["ai"]
    
    # Check budget if next model is paid
    routes = load_routes()
    is_paid = False
    for r in routes.get("routes", {}).values():
        if r.get("model") == next_ai:
            is_paid = r.get("paid", False)
            break
    
    if is_paid:
        ok, info = guard_check("relay")
        if not ok:
            print(f"BUDGET BLOCKED for {next_ai}: {info}")
            # Update work order to blocked
            requests.patch(f"{BASE_URL}/work-order/{args.id}", headers=HEADERS,
                         json={"status": "blocked"})
            sys.exit(1)
    
    handoff = {
        "relay_version": "0.1",
        "handoff_type": "model_transition",
        "work_order": {
            "id": data["id"],
            "task": data["task"],
            "status": data["status"],
            "context_summary": data["context_summary"],
            "outputs_so_far": data["outputs"],
            "next_step": data["next_step"],
            "metrics": data["metrics"]
        },
        "for_ai": next_ai,
        "action_required": data["next_step"]["action"]
    }
    
    print("=" * 60)
    print("HANDOFF JSON — copy this to the next model:")
    print("=" * 60)
    print(json.dumps(handoff, indent=2))
    print("=" * 60)
    
    # Optionally mark in_progress
    if args.claim:
        resp = requests.patch(f"{BASE_URL}/work-order/{args.id}", headers=HEADERS,
                            json={"status": "in_progress", "current_ai": next_ai})
        if resp.status_code == 200:
            print(f"\nClaimed by {next_ai}, status -> in_progress")

def cmd_transition(args):
    """Transition work order to new state."""
    update = {"status": args.status}
    
    if args.current_ai:
        update["current_ai"] = args.current_ai
    
    if args.outputs:
        update["outputs"] = json.loads(args.outputs)
    
    if args.next_ai:
        update["next_step"] = {
            "ai": args.next_ai,
            "action": args.next_action or "continue",
            "context_to_pass": args.context_pass.split(",") if args.context_pass else []
        }
    
    if args.metrics:
        update["metrics"] = json.loads(args.metrics)
    
    resp = requests.patch(f"{BASE_URL}/work-order/{args.id}", headers=HEADERS, json=update)
    if resp.status_code == 409:
        print(f"ERROR: Invalid status transition")
        sys.exit(1)
    if resp.status_code == 404:
        print(f"ERROR: Work order not found")
        sys.exit(1)
    
    data = resp.json()
    print(f"Updated: {data['id']}")
    print(f"Status: {data['status']} -> {args.status}")
    if data.get("current_ai"):
        print(f"Current AI: {data['current_ai']}")

def main():
    parser = argparse.ArgumentParser(description="HULK Relay CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    
    # create
    p_create = sub.add_parser("create", help="Create new work order")
    p_create.add_argument("task", help="Task description")
    p_create.add_argument("--task-type", "-t", default="code", 
                         help="Task type (code, research, verify, summarize)")
    p_create.add_argument("--objective", "-o", help="Detailed objective")
    p_create.add_argument("--constraints", "-c", help="Comma-separated constraints")
    p_create.add_argument("--inputs", "-i", help="JSON inputs")
    p_create.add_argument("--chain", help="Comma-separated model chain")
    
    # show
    p_show = sub.add_parser("show", help="Show work order")
    p_show.add_argument("id", help="Work order ID")
    
    # list
    p_list = sub.add_parser("list", help="List work orders")
    p_list.add_argument("--status", "-s", choices=["pending", "in_progress", "blocked", "complete"])
    p_list.add_argument("--limit", "-n", type=int, default=20)
    
    # next
    p_next = sub.add_parser("next", help="Get next handoff")
    p_next.add_argument("id", help="Work order ID")
    p_next.add_argument("--claim", action="store_true", help="Mark as in_progress")
    
    # transition
    p_trans = sub.add_parser("transition", help="Update work order")
    p_trans.add_argument("id", help="Work order ID")
    p_trans.add_argument("--status", "-s", required=True,
                        choices=["pending", "in_progress", "blocked", "complete"])
    p_trans.add_argument("--current-ai", "-a", help="Current AI model")
    p_trans.add_argument("--outputs", help="JSON outputs update")
    p_trans.add_argument("--next-ai", help="Next AI in chain")
    p_trans.add_argument("--next-action", help="Action for next AI")
    p_trans.add_argument("--context-pass", help="Comma-separated context keys")
    p_trans.add_argument("--metrics", "-m", help="JSON metrics update")
    
    args = parser.parse_args()
    
    # Dispatch
    cmds = {
        "create": cmd_create,
        "show": cmd_show,
        "list": cmd_list,
        "next": cmd_next,
        "transition": cmd_transition
    }
    
    cmds[args.command](args)

if __name__ == "__main__":
    main()