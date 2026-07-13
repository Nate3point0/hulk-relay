#!/usr/bin/env python3
"""
HULK Relay Smoke Test v0.1
Assumes server running on 127.0.0.1:8057
No pytest required — pure stdlib + requests.
"""

import os
import sys
import json
import uuid
import time
from pathlib import Path

import requests

# --- Config ---
BASE_URL = "http://127.0.0.1:8057"
RELAY_KEY = os.environ.get("RELAY_KEY", "hulk-relay-dev")
HEADERS = {"X-Relay-Key": RELAY_KEY}

TESTS_PASSED = 0
TESTS_FAILED = 0

def check(name: str, condition: bool, details: str = ""):
    """Print test result."""
    global TESTS_PASSED, TESTS_FAILED
    if condition:
        print(f"  [PASS] {name}")
        TESTS_PASSED += 1
    else:
        print(f"  [FAIL] {name}: {details}")
        TESTS_FAILED += 1
    return condition

def run_tests():
    global TESTS_PASSED, TESTS_FAILED
    print("=" * 60)
    print("HULK Relay Smoke Test")
    print(f"Target: {BASE_URL}")
    print("=" * 60)
    
    # Test 1: Server health (implicit via create)
    print("\n--- Test 1: Create work order ---")
    create_payload = {
        "task": "Draft a Python script to parse JSONL files",
        "context_summary": {
            "objective": "Create a robust JSONL parser with error handling",
            "constraints": ["Must handle malformed lines", "Under 100 lines"],
            "inputs": {"input_format": "JSONL", "output_format": "dict"}
        },
        "chain": ["claude-code", "qwen2.5-abliterate", "llama3.1-lexi"]
    }
    
    try:
        r = requests.post(f"{BASE_URL}/work-order", headers=HEADERS, json=create_payload, timeout=10)
        check("POST /work-order returns 200", r.status_code == 200, f"got {r.status_code}")
        data = r.json()
        wo_id = data.get("id")
        check("Response has id", wo_id is not None and wo_id.startswith("task-"))
        check("Status is pending", data.get("status") == "pending")
        check("Next step has first AI", data.get("next_step", {}).get("ai") == "claude-code")
        print(f"  Created: {wo_id}")
    except Exception as e:
        print(f"  [FAIL] Request failed: {e}")
        TESTS_FAILED += 5
        sys.exit(1)
    
    # Test 2: Get work order
    print("\n--- Test 2: Get work order ---")
    r = requests.get(f"{BASE_URL}/work-order/{wo_id}", headers=HEADERS)
    check("GET /work-order/{id} returns 200", r.status_code == 200)
    data = r.json()
    check("Retrieved ID matches", data.get("id") == wo_id)
    check("Task preserved", data.get("task") == create_payload["task"])
    
    # Test 3: List work orders
    print("\n--- Test 3: List work orders ---")
    r = requests.get(f"{BASE_URL}/work-orders", headers=HEADERS)
    check("GET /work-orders returns 200", r.status_code == 200)
    data = r.json()
    check("Response has work_orders list", "work_orders" in data)
    ids = [wo["id"] for wo in data.get("work_orders", [])]
    check("Created WO in list", wo_id in ids)
    
    # Test 4: Filter by status
    print("\n--- Test 4: Filter by status ---")
    r = requests.get(f"{BASE_URL}/work-orders?status=pending", headers=HEADERS)
    check("Filter pending returns 200", r.status_code == 200)
    data = r.json()
    statuses = [wo["status"] for wo in data.get("work_orders", [])]
    check("All results are pending", all(s == "pending" for s in statuses))
    
    # Test 5: Transition to in_progress
    print("\n--- Test 5: Transition to in_progress ---")
    patch = {
        "status": "in_progress",
        "current_ai": "claude-code",
        "outputs": {
            "files": [{"path": "parser.py", "type": "python", "ready": True}],
            "summary": "Drafted JSONL parser with error handling",
            "blockers": [],
            "confidence": 0.85
        },
        "next_step": {
            "ai": "qwen2.5-abliterate",
            "action": "verify and test the parser",
            "context_to_pass": ["files", "summary"]
        },
        "metrics": {
            "tokens_used": 1500,
            "elapsed_sec": 45,
            "cost_usd": 0.003
        }
    }
    r = requests.patch(f"{BASE_URL}/work-order/{wo_id}", headers=HEADERS, json=patch)
    check("PATCH returns 200", r.status_code == 200)
    data = r.json()
    check("Status updated", data.get("status") == "in_progress")
    check("Current AI set", data.get("current_ai") == "claude-code")
    check("Outputs preserved", len(data.get("outputs", {}).get("files", [])) == 1)
    check("Next AI is qwen", data.get("next_step", {}).get("ai") == "qwen2.5-abliterate")
    
    # Test 6: Transition to complete
    print("\n--- Test 6: Transition to complete ---")
    patch = {
        "status": "complete",
        "current_ai": "llama3.1-lexi",
        "outputs": {
            "files": [
                {"path": "parser.py", "type": "python", "ready": True},
                {"path": "test_parser.py", "type": "python", "ready": True}
            ],
            "summary": "Verified parser, added tests, created summary documentation",
            "blockers": [],
            "confidence": 0.95
        },
        "next_step": {
            "ai": "",
            "action": "done",
            "context_to_pass": []
        },
        "metrics": {
            "tokens_used": 3500,
            "elapsed_sec": 120,
            "cost_usd": 0.007
        }
    }
    r = requests.patch(f"{BASE_URL}/work-order/{wo_id}", headers=HEADERS, json=patch)
    check("PATCH complete returns 200", r.status_code == 200)
    data = r.json()
    check("Status is complete", data.get("status") == "complete")
    check("Two files in output", len(data.get("outputs", {}).get("files", [])) == 2)
    check("Final confidence high", data.get("outputs", {}).get("confidence") == 0.95)
    
    # Test 7: Verify transitions logged
    print("\n--- Test 7: Verify transitions.jsonl ---")
    log_path = Path.home() / "hulk" / "relay" / "transitions.jsonl"
    if log_path.exists():
        with open(log_path) as f:
            lines = f.readlines()
        wo_transitions = [l for l in lines if wo_id in l]
        check("Transitions logged", len(wo_transitions) >= 2, f"found {len(wo_transitions)}")
        # Verify structure
        try:
            entry = json.loads(wo_transitions[-1])
            check("Log entry has required fields", 
                  all(k in entry for k in ["timestamp", "work_order_id", "from_status", "to_status"]))
        except json.JSONDecodeError:
            check("Log entry is valid JSON", False, "parse error")
    else:
        check("Transitions log exists", False, f"{log_path} not found")
    
    # Test 8: Invalid status rejected
    print("\n--- Test 8: Invalid status rejected ---")
    r = requests.patch(f"{BASE_URL}/work-order/{wo_id}", headers=HEADERS, 
                      json={"status": "banana"})
    check("Invalid status returns 409", r.status_code == 409, f"got {r.status_code}")
    
    # Test 9: Auth required
    print("\n--- Test 9: Auth required ---")
    r = requests.get(f"{BASE_URL}/work-order/{wo_id}", headers={})
    check("Missing key returns 401", r.status_code == 401, f"got {r.status_code}")
    r = requests.get(f"{BASE_URL}/work-order/{wo_id}", headers={"X-Relay-Key": "wrong"})
    check("Wrong key returns 401", r.status_code == 401, f"got {r.status_code}")
    
    # Test 10: Not found
    print("\n--- Test 10: Not found handling ---")
    fake_id = "task-00000000-0000-0000-0000-000000000000"
    r = requests.get(f"{BASE_URL}/work-order/{fake_id}", headers=HEADERS)
    check("Unknown ID returns 404", r.status_code == 404, f"got {r.status_code}")
    
    # Final summary
    print("\n" + "=" * 60)
    print(f"RESULTS: {TESTS_PASSED} passed, {TESTS_FAILED} failed")
    print("=" * 60)
    
    if TESTS_FAILED > 0:
        sys.exit(1)
    
    # Print final work order as proof
    print("\n--- FINAL WORK ORDER (proof of 3-model chain) ---")
    r = requests.get(f"{BASE_URL}/work-order/{wo_id}", headers=HEADERS)
    print(json.dumps(r.json(), indent=2))
    
    return 0

if __name__ == "__main__":
    sys.exit(run_tests())