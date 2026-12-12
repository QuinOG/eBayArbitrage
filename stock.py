"""
Transactional stock reservations and unit lifecycle for data/inventory.json.

Every mutation runs under inventory._LOCK, which is reentrant within a process
and holds an OS file lock across processes, then writes the whole inventory
with one atomic os.replace. Two builds therefore cannot reserve the same unit,
even from the web server and a worker at the same time.

Unit buckets (lifecycle_summary):
  ordered   stage "ordered"     bought, not yet in hand. Not plannable.
  received  stage "received"    in hand, not bench tested. Plannable, flagged untested.
  tested    stage "tested"      passed a bench test. Plannable.
  failed    stage "failed"      failed a bench test. Never plannable.
  returned  stage "returned"    sent back to the seller. Never plannable.
  reserved  active reservation lines on available rows.
  installed status "in_build"   (inventory.add_build / commit()).
  sold      status "sold"       (inventory.update_build status="sold").

Public API
  reserve(build_key, allocations, reservation_id=None, expires_at=None, note="", path=None, now=None)
  release(build_key=None, reservation_id=None, path=None) -> int
  commit(build_key, build_id, path=None) -> [allocated item ids]
  list_reservations(build_key=None, path=None, items=None, now=None) -> [line]
  set_stage(item_id, stage, qty=None, test_result=None, notes=None, path=None) -> dict
  receive(item_id, qty=None, path=None) / record_test(item_id, passed, notes="", qty=None, path=None)
  mark_returned(item_id, qty=None, notes=None, path=None)
  lifecycle_summary(items, now=None) -> dict
  return_queue(items, today=None) -> [row]
All raise ValueError for invalid requests; nothing is written when they do.
"""

import time
import uuid
from datetime import date

import inventory

# Allowed stage transitions. "returned" is reachable from any in-hand stage.
_TRANSITIONS = {
    "ordered": {"received", "returned"},
    "received": {"tested", "failed", "returned"},
    "tested": {"failed", "returned"},
    "failed": {"returned"},
    "returned": set(),
}
_UNUSABLE_STAGES = ("failed", "returned")


def _find(items, item_id):
    for idx, it in enumerate(items):
        if it.get("id") == item_id:
            return idx, it
    raise ValueError(f"Inventory item '{item_id}' not found.")


def _line(item, r):
    return {
        "reservation_id": r.get("id"),
        "build_key": r.get("build_key"),
        "item_id": item.get("id"),
        "name": item.get("name"),
        "category": item.get("category"),
        "qty": int(r.get("qty") or 0),
        "created_at": r.get("created_at"),
        "expires_at": r.get("expires_at"),
        "note": r.get("note") or "",
    }


def _prune_expired(items, now=None):
    for it in items:
        if it.get("reservations"):
            it["reservations"] = inventory.active_reservations(it, now)


def list_reservations(build_key=None, path=None, items=None, now=None):
    """Active reservation lines, optionally for one build_key."""
    items = inventory.load_inventory(path) if items is None else items
    out = []
    for it in items:
        for r in inventory.active_reservations(it, now):
            if build_key is None or r.get("build_key") == build_key:
                out.append(_line(it, r))
    return out


def reserve(build_key, allocations, reservation_id=None, expires_at=None, note="", path=None, now=None):
    """
    Hold units for a planned build, all-or-nothing.

    allocations: [{"id": item_id, "qty": n}] or [item_id, ...].
    reservation_id: optional idempotency key. Repeating a call with the same
      id returns the existing reservation without reserving again.
    expires_at: optional ISO-8601 UTC time after which the hold lapses.
    Only available rows in stage received/tested/ordered can be reserved.
    Returns {"reservation_id", "build_key", "lines": [{"item_id", "qty"}]}.
    """
    build_key = str(build_key or "").strip()
    if not build_key:
        raise ValueError("A build key is required to reserve stock.")
    allocs = inventory._normalize_allocations(allocations)
    if not allocs:
        raise ValueError("Choose at least one inventory item to reserve.")
    if expires_at is not None and inventory.parse_utc_iso(expires_at) is None:
        raise ValueError("Reservation expiry must be an ISO-8601 UTC timestamp.")
    merged = {}
    for a in allocs:
        merged[a["id"]] = merged.get(a["id"], 0) + a["qty"]
    rid = str(reservation_id or uuid.uuid4().hex[:12])

    with inventory._LOCK:
        items = inventory.load_inventory(path)
        _prune_expired(items, now)
        existing = [l for it in items for l in (_line(it, r) for r in it.get("reservations") or []) if l["reservation_id"] == rid]
        if existing:
            if any(l["build_key"] != build_key for l in existing):
                raise ValueError("That reservation id belongs to another build.")
            return {"reservation_id": rid, "build_key": build_key,
                    "lines": [{"item_id": l["item_id"], "qty": l["qty"]} for l in existing]}

        for item_id, qty in merged.items():
            _, it = _find(items, item_id)
            stage = it.get("stage") or inventory.DEFAULT_STAGE
            if stage in _UNUSABLE_STAGES:
                raise ValueError(f"'{it['name']}' is {stage} and cannot be reserved.")
            free = inventory.free_quantity(it, now=now)
            if free < qty:
                raise ValueError(f"Only {free} of '{it['name']}' are free to reserve.")

        created = time.time()
        for item_id, qty in merged.items():
            _, it = _find(items, item_id)
            it.setdefault("reservations", []).append({
                "id": rid,
                "build_key": build_key,
                "qty": qty,
                "created_at": created,
                "expires_at": expires_at,
                "note": str(note or "")[:200],
            })
        inventory.save_inventory(items, path)
    return {"reservation_id": rid, "build_key": build_key,
            "lines": [{"item_id": i, "qty": q} for i, q in merged.items()]}


def release(build_key=None, reservation_id=None, path=None):
    """Drop reservation lines by build_key and/or reservation_id. Returns lines released."""
    if not build_key and not reservation_id:
        raise ValueError("Give a build key or reservation id to release.")
    released = 0
    with inventory._LOCK:
        items = inventory.load_inventory(path)
        for it in items:
            kept = []
            for r in it.get("reservations") or []:
                match = (build_key is None or r.get("build_key") == build_key) and (
                    reservation_id is None or r.get("id") == reservation_id
                )
                if match:
                    released += 1
                else:
                    kept.append(r)
            if it.get("reservations"):
                it["reservations"] = kept
        if released:
            inventory.save_inventory(items, path)
    return released


def commit(build_key, build_id, path=None):
    """
    Install every unit reserved under build_key into build_id (status in_build).
    Returns the allocated inventory item ids. Raises ValueError and writes
    nothing if the reservation is gone or a unit is no longer available.
    """
    with inventory._LOCK:
        lines = list_reservations(build_key, path=path)
        if not lines:
            raise ValueError(f"No active reservation for '{build_key}'.")
        items = inventory.load_inventory(path)
        for l in lines:
            _, it = _find(items, l["item_id"])
            if (it.get("stage") or inventory.DEFAULT_STAGE) not in inventory.PLANNABLE_STAGES:
                raise ValueError(f"'{it['name']}' is {it.get('stage')} and cannot be installed yet.")
        allocs = {}
        for l in lines:
            allocs[l["item_id"]] = allocs.get(l["item_id"], 0) + l["qty"]
        ids, _cost, _names = inventory.allocate_inventory_for_build(
            build_id, [{"id": i, "qty": q} for i, q in allocs.items()], inv_path=path, reservation_key=build_key
        )
        return ids


def _split_row(items, idx, qty):
    """Split qty units off items[idx] into a new row (inserted after it). Returns the new row."""
    cur = items[idx]
    if qty >= cur["quantity"]:
        return cur
    free = inventory.free_quantity(cur) if (cur.get("status") or "available") == "available" else cur["quantity"]
    if free < qty:
        raise ValueError(f"Only {free} unreserved unit(s) of '{cur['name']}' can change stage.")
    cur["quantity"] -= qty
    new = {**cur, "id": uuid.uuid4().hex[:10], "quantity": qty, "reservations": []}
    items.insert(idx + 1, new)
    return new


def set_stage(item_id, stage, qty=None, test_result=None, notes=None, path=None):
    """
    Move a row (or qty units split off it) to a new lifecycle stage.

    Moving to failed/returned drops the row's reservations and, for an
    installed row, unlinks it from its build. Returns
    {"item", "released_reservations": [line], "affected_builds": [build_id]}.
    """
    stage = str(stage or "").strip().lower()
    if stage not in inventory.STAGES:
        raise ValueError(f"Stage must be one of: {', '.join(inventory.STAGES)}.")
    with inventory._LOCK:
        items = inventory.load_inventory(path)
        idx, cur = _find(items, item_id)
        current = cur.get("stage") or inventory.DEFAULT_STAGE
        if stage != current and stage not in _TRANSITIONS.get(current, set()):
            raise ValueError(f"Cannot move '{cur['name']}' from {current} to {stage}.")
        if cur.get("status") == "sold":
            raise ValueError(f"'{cur['name']}' is sold.")
        if qty is not None:
            try:
                qty = int(qty)
            except (TypeError, ValueError):
                raise ValueError("Quantity must be a whole number.")
            if qty < 1 or qty > cur["quantity"]:
                raise ValueError(f"Quantity must be between 1 and {cur['quantity']}.")
            row = _split_row(items, idx, qty)
        else:
            row = cur

        released = []
        affected = []
        if stage in _UNUSABLE_STAGES:
            released = [_line(row, r) for r in row.get("reservations") or []]
            row["reservations"] = []
            if row.get("status") == "in_build":
                affected.append(row.get("build_id"))
                row["status"] = "available"
                row["build_id"] = None
        row["stage"] = stage
        if test_result is not None:
            row["test_result"] = test_result
        if notes:
            row["notes"] = (str(row.get("notes") or "") + " " + str(notes)).strip()[:400]
        inventory.save_inventory(items, path)
    return {"item": row, "released_reservations": released, "affected_builds": [b for b in affected if b]}


def receive(item_id, qty=None, path=None):
    return set_stage(item_id, "received", qty=qty, path=path)


def record_test(item_id, passed, notes="", qty=None, path=None):
    """Record a bench test result. A failure releases the unit's reservations."""
    result = {"status": "pass" if passed else "fail", "notes": str(notes or "")[:400], "tested_at": time.time()}
    return set_stage(item_id, "tested" if passed else "failed", qty=qty, test_result=result, path=path)


def mark_returned(item_id, qty=None, notes=None, path=None):
    return set_stage(item_id, "returned", qty=qty, notes=notes, path=path)


def lifecycle_summary(items, now=None):
    """Unit counts per lifecycle bucket. 'free' = unreserved, plannable units."""
    out = {k: 0 for k in ("ordered", "received", "tested", "failed", "returned", "reserved", "installed", "sold", "free")}
    for it in items or []:
        qty = int(it.get("quantity") or 0)
        status = it.get("status") or "available"
        stage = it.get("stage") or inventory.DEFAULT_STAGE
        if status == "sold":
            out["sold"] += qty
            continue
        if status == "in_build":
            out["installed"] += qty
            continue
        out[stage] += qty
        reserved = inventory.reserved_quantity(it, now=now)
        out["reserved"] += reserved
        if stage in inventory.PLANNABLE_STAGES:
            out["free"] += max(0, qty - reserved)
    return out


def return_queue(items, today=None):
    """
    In-hand rows still inside a return window and not yet tested, ordered by
    return_deadline (soonest first). Each row gets days_left.
    """
    today = today or date.today()
    out = []
    for it in items or []:
        if (it.get("status") or "available") == "sold":
            continue
        if (it.get("stage") or inventory.DEFAULT_STAGE) not in ("ordered", "received"):
            continue
        deadline = it.get("return_deadline")
        if not deadline:
            continue
        try:
            d = date.fromisoformat(str(deadline)[:10])
        except ValueError:
            continue
        out.append({**it, "days_left": (d - today).days})
    out.sort(key=lambda r: (r["days_left"], r.get("name") or ""))
    return out
