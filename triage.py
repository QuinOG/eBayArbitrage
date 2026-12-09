"""
Persistent triage state for the Deal Scanner (data/triage.json).

Tracks:
  - dismissed: {item_id: {"price": float, "title": str, "at": float}}
    If a seller later drops the price below the dismissed price, the listing
    automatically resurfaces.
  - bought: {item_id: {"price": float, "title": str, "at": float, "inventory_ids": [...]}}
"""

import json
import math
import os
import threading
import time

TRIAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "triage.json")
_LOCK = threading.RLock()


def _safe_price(price):
    if isinstance(price, bool):
        raise ValueError("Price must be a number.")
    try:
        val = float(price if price not in (None, "") else 0.0)
    except (TypeError, ValueError):
        raise ValueError("Price must be a number.")
    if not math.isfinite(val) or val < 0:
        raise ValueError("Price must be a finite number of 0 or more.")
    return round(val, 2)


def load_triage(path=None):
    path = TRIAGE_FILE if path is None else path
    with _LOCK:
        if not os.path.exists(path):
            return {"dismissed": {}, "bought": {}}
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {"dismissed": {}, "bought": {}}
            return {
                "dismissed": data.get("dismissed") if isinstance(data.get("dismissed"), dict) else {},
                "bought": data.get("bought") if isinstance(data.get("bought"), dict) else {},
            }
        except (OSError, json.JSONDecodeError):
            return {"dismissed": {}, "bought": {}}


def save_triage(state, path=None):
    path = TRIAGE_FILE if path is None else path
    with _LOCK:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp, path)


def dismiss_listing(item_id, price=0.0, title="", path=None):
    item_id = str(item_id or "").strip()
    if not item_id:
        raise ValueError("Missing item_id.")
    clean_price = _safe_price(price)
    with _LOCK:
        state = load_triage(path)
        state["dismissed"][item_id] = {
            "price": clean_price,
            "title": str(title or "")[:200],
            "at": time.time(),
        }
        save_triage(state, path)
        return state


def restore_listing(item_id, path=None):
    item_id = str(item_id or "").strip()
    with _LOCK:
        state = load_triage(path)
        state["dismissed"].pop(item_id, None)
        state["bought"].pop(item_id, None)
        save_triage(state, path)
        return state


def mark_bought(item_id, price=0.0, title="", inventory_ids=None, path=None):
    item_id = str(item_id or "").strip()
    if not item_id:
        raise ValueError("Missing item_id.")
    clean_price = _safe_price(price)
    with _LOCK:
        state = load_triage(path)
        state["dismissed"].pop(item_id, None)
        state["bought"][item_id] = {
            "price": clean_price,
            "title": str(title or "")[:200],
            "inventory_ids": list(inventory_ids or []),
            "at": time.time(),
        }
        save_triage(state, path)
        return state


def is_hidden(item_id, current_price, state):
    """True if listing is bought, or dismissed at <= current_price (price drops resurface)."""
    if not item_id:
        return False
    if item_id in state.get("bought", {}):
        return True
    dis = state.get("dismissed", {}).get(item_id)
    if not dis:
        return False
    try:
        prev_price = float(dis.get("price", 0.0))
        cur = float(current_price)
        if prev_price > 0 and cur < prev_price - 0.01:
            return False  # seller dropped the price; resurface!
    except (TypeError, ValueError):
        pass
    return True
