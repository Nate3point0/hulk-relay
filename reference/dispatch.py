#!/usr/bin/env python3
"""
HULK Relay Dispatch v0.2
The underdog's execution engine for multi-model relay races.
No copy-paste. Just handoffs.
"""

import os
import sys
import json
import time
import logging
import argparse
import subprocess
import urllib.request
import urllib.error
from pathlib import Path
from typing import Optional, Dict, Any, Tuple

import yaml

# Configuration
RELAY_HOST = os.getenv("RELAY_HOST", "127.0.0.1")
RELAY_PORT = int(os.getenv("RELAY_PORT", "8057"))
RELAY_URL = f"http://{RELAY_HOST}:{RELAY_PORT}"
PROXY_URL = os.getenv("PROXY_URL", "http://localhost:4000/v1/chat/completions")
ROUTES_PATH = os.path.expanduser("~/hulk/relay/config/routes.yaml")
GUARD_DIR = os.path.expanduser("~/hulk")
LOG_DIR = os.path.expanduser("~/hulk/relay/logs")
LOG_PATH = os.path.join(LOG_DIR, "dispatch.log")


def get_relay_key() -> str:
    """X-Relay-Key from env or default."""
    return os.getenv("RELAY_KEY", "hulk-relay-dev")


def get_master_key() -> str:
    """LITELLM_MASTER_KEY from env, plist, or desperation."""
    key = os.getenv("LITELLM_MASTER_KEY")
    if key:
        return key
    
    # Try PlistBuddy for the proxy launchd env
    plist_path = os.path.expanduser("~/Library/LaunchAgents/com.hulk.proxy.plist")
    if os.path.exists(plist_path):
        try:
            result = subprocess.run(
                ["/usr/libexec/PlistBuddy", "-c", 
                 "Print :EnvironmentVariables:LITELLM_MASTER_KEY", plist_path],
                capture_output=True, text=True, check=True
            )
            key = result.stdout.strip()
            if key:
                return key
        except Exception:
            pass
    
    return "sk-hulk-local"  # Last resort


def setup_logging():
    """Ensure logs directory exists and configure logging."""
    os.makedirs(LOG_DIR, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s | %(levelname)s | %(message)s',
        handlers=[
            logging.FileHandler(LOG_PATH),
            logging.StreamHandler(sys.stdout)
        ]
    )


def load_routes() -> Dict[str, Any]:
    """Load task_type -> model mappings from routes.yaml."""
    if not os.path.exists(ROUTES_PATH):
        logging.error(f"routes.yaml not found at {ROUTES_PATH}")
        return {}
    
    with open(ROUTES_PATH, 'r') as f:
        data = yaml.safe_load(f)
    
    return data.get("routes", {})


def check_budget() -> Tuple[bool, Dict]:
    """Ask guard.py if we can afford the paid models."""
    if GUARD_DIR not in sys.path:
        sys.path.insert(0, GUARD_DIR)
    
    try:
        import guard
        return guard.budget_ok("relay")
    except Exception as e:
        logging.error(f"Guard module failed: {e}")
        return False, {"error": str(e)}


def relay_headers() -> Dict[str, str]:
    return {
        "X-Relay-Key": get_relay_key(),
        "Content-Type": "application/json"
    }


def fetch_work_order(wo_id: str) -> Optional[Dict]:
    """GET /work-order/{id}"""
    url = f"{RELAY_URL}/work-order/{wo_id}"
    req = urllib.request.Request(url, headers=relay_headers())
    
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        logging.error(f"HTTP {e.code} fetching {wo_id}: {e.read().decode()}")
        return None
    except Exception as e:
        logging.error(f"Network error fetching {wo_id}: {e}")
        return None


def fetch_in_progress_orders() -> list:
    """GET /work-orders?status=in_progress"""
    url = f"{RELAY_URL}/work-orders?status=in_progress"
    req = urllib.request.Request(url, headers=relay_headers())
    
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            # Handle both list and {items: [...]} formats
            if isinstance(data, list):
                return data
            return data.get("items", []) or data.get("work_orders", [])
    except Exception as e:
        logging.error(f"Failed to fetch in_progress orders: {e}")
        return []


def patch_work_order(wo_id: str, payload: Dict) -> bool:
    """PATCH /work-order/{id} with partial updates."""
    url = f"{RELAY_URL}/work-order/{wo_id}"
    data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(url, data=data, headers=relay_headers(), method="PATCH")
    
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status == 200
    except urllib.error.HTTPError as e:
        logging.error(f"HTTP {e.code} patching {wo_id}: {e.read().decode()}")
        return False
    except Exception as e:
        logging.error(f"Failed to patch {wo_id}: {e}")
        return False


def build_prompt(work_order: Dict, route_key: str) -> str:
    """
    Construct prompt from objective + context_to_pass fields + action.
    """
    wo = work_order.get("work_order", {})
    ctx = wo.get("context_summary", {})
    nxt = wo.get("next_step", {})
    outs = wo.get("outputs", {})
    
    parts = []
    
    # Primary objective
    obj = ctx.get("objective", "Complete the assigned task.")
    parts.append(f"OBJECTIVE: {obj}")
    
    # Pull requested context fields
    for key in nxt.get("context_to_pass", []):
        value = None
        
        if key == "summary":
            value = outs.get("summary")
        elif key == "files":
            files = outs.get("files", [])
            value = [f["path"] for f in files if f.get("ready")]
        else:
            # Try inputs first, then outputs
            value = ctx.get("inputs", {}).get(key)
            if value is None:
                value = outs.get(key)
        
        if value is not None:
            parts.append(f"{key.upper()}: {value}")
    
    # The specific instruction
    action = nxt.get("action", "Process the above and produce output.")
    parts.append(f"ACTION: {action}")
    
    return "\n\n".join(parts)


def call_proxy(model: str, prompt: str) -> Tuple[Optional[str], int, float]:
    """
    POST to OpenAI-compatible proxy.
    Returns (content, tokens_used, cost_usd).
    """
    headers = {
        "Authorization": f"Bearer {get_master_key()}",
        "Content-Type": "application/json"
    }
    
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "max_tokens": 2000
    }
    
    data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(PROXY_URL, data=data, headers=headers, method="POST")
    
    try:
        with urllib.request.urlopen(req, timeout=420) as resp:
            result = json.loads(resp.read().decode('utf-8'))
            content = result["choices"][0]["message"]["content"]
            usage = result.get("usage", {})
            tokens = usage.get("total_tokens", 0)
            # Proxy may return cost in usage or top-level
            cost = usage.get("cost", 0.0)
            return content, tokens, cost
    except Exception as e:
        logging.error(f"Proxy call failed: {e}")
        return None, 0, 0.0


def advance_chain(wo: Dict) -> Tuple[str, str, Optional[str]]:
    """
    Determine next state based on chain position.
    Returns (new_status, new_action, next_ai).
    """
    wo_data = wo.get("work_order", wo)
    chain = wo_data.get("chain", [])
    current_ai = wo_data.get("next_step", {}).get("ai")
    
    if not chain or current_ai not in chain:
        # No chain or unknown position - we're done
        return "complete", "done", current_ai
    
    idx = chain.index(current_ai)
    if idx + 1 < len(chain):
        return "in_progress", "continue", chain[idx + 1]
    else:
        return "complete", "done", current_ai


def execute_single(wo_id: str, routes: Dict):
    """Execute one step of a work order."""
    logging.info(f"Dispatching work order: {wo_id}")
    
    wo = fetch_work_order(wo_id)
    if not wo:
        logging.error(f"Could not fetch {wo_id}")
        return
    
    wo_data = wo.get("work_order", wo)
    current_ai = wo_data.get("next_step", {}).get("ai")
    
    if not current_ai:
        logging.warning(f"No next_step.ai set for {wo_id}")
        return
    
    # Resolve route: next_step.ai may be a task_type key or a literal model name
    route_config = routes.get(current_ai)
    if not route_config:
        route_config = next((r for r in routes.values()
                             if isinstance(r, dict) and r.get("model") == current_ai), None)
    if not route_config:
        # Not in routes.yaml: treat as a direct local model name, unpaid
        route_config = {"model": current_ai, "paid": False}
    
    model_name = route_config.get("model")
    is_paid = route_config.get("paid", False)
    
    # Budget gate for paid models
    if is_paid:
        ok, info = check_budget()
        if not ok:
            err = f"Budget gate closed: {info}"
            logging.warning(err)
            patch_work_order(wo_id, {
                "status": "blocked",
                "outputs": {"blockers": [err]}
            })
            return
    
    # Execute
    prompt = build_prompt(wo, current_ai)
    logging.info(f"Calling {model_name} (paid={is_paid})")
    
    content, tokens, cost = call_proxy(model_name, prompt)
    if content is None:
        err = "Model call failed or returned empty"
        patch_work_order(wo_id, {
            "status": "blocked",
            "outputs": {"blockers": [err]}
        })
        return
    
    # Prepare updates
    # Truncate result to 300 chars for summary
    truncated = content[:297] + "..." if len(content) > 300 else content
    current_summary = wo_data.get("outputs", {}).get("summary", "")
    new_summary = (current_summary + "\n\n" + truncated).strip() if current_summary else truncated
    
    current_tokens = wo_data.get("metrics", {}).get("tokens_used", 0)
    current_cost = wo_data.get("metrics", {}).get("cost_usd", 0.0)
    
    new_status, new_action, next_ai = advance_chain(wo)
    
    update_payload = {
        "status": new_status,
        "outputs": {
            "summary": new_summary,
            "blockers": [],  # Clear blockers on success
            "confidence": 0.85,  # Could parse from response someday
            "files": wo_data.get("outputs", {}).get("files", [])
        },
        "next_step": {
            "ai": next_ai,
            "action": new_action,
            "context_to_pass": wo_data.get("next_step", {}).get("context_to_pass", [])
        },
        "metrics": {
            "tokens_used": current_tokens + tokens,
            "elapsed_sec": wo_data.get("metrics", {}).get("elapsed_sec", 0),  # Server tracks this
            "cost_usd": current_cost + cost
        }
    }
    
    if patch_work_order(wo_id, update_payload):
        logging.info(f"Success: {wo_id} -> {new_status} (next: {next_ai})")
    else:
        logging.error(f"Failed to update {wo_id}")


def watch_loop(interval: int):
    """Poll and execute eligible in_progress orders."""
    logging.info(f"Watch mode engaged. Polling every {interval}s.")
    
    while True:
        try:
            routes = load_routes()
            if not routes:
                logging.warning("No routes loaded, skipping cycle")
                time.sleep(interval)
                continue
            
            orders = fetch_in_progress_orders()
            logging.debug(f"Found {len(orders)} in_progress orders")
            
            for order in orders:
                try:
                    wo_data = order.get("work_order", {})
                    next_ai = wo_data.get("next_step", {}).get("ai")
                    wo_id = wo_data.get("id")
                    
                    if not wo_id:
                        continue
                    
                    # Only execute if next_ai matches a known route
                    if next_ai in routes:
                        execute_single(wo_id, routes)
                    else:
                        logging.debug(f"Skipping {wo_id}: {next_ai} not in routes")
                        
                except Exception as e:
                    logging.error(f"Error processing order: {e}")
                    # Never crash the watch loop
            
        except Exception as e:
            logging.error(f"Watch loop error: {e}")
        
        time.sleep(interval)


def main():
    setup_logging()
    logging.info("HULK Relay Dispatch v0.2 starting up")
    
    parser = argparse.ArgumentParser(
        description="Execute HULK Relay work orders. Run a relay race, not a copy-paste marathon."
    )
    parser.add_argument("work_order_id", nargs="?", help="Single work order ID to execute")
    parser.add_argument("--watch", action="store_true", help="Watch mode: poll for in_progress orders")
    parser.add_argument("--interval", type=int, default=30, help="Poll interval in seconds (default: 30)")
    
    args = parser.parse_args()
    
    if args.watch:
        watch_loop(args.interval)
    elif args.work_order_id:
        routes = load_routes()
        if routes:
            execute_single(args.work_order_id, routes)
        else:
            logging.error("Cannot execute: routes.yaml not loaded")
            sys.exit(1)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()