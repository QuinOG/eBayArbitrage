"""Shared fixtures for inventory, stock and build-planner tests."""
from datetime import datetime, timedelta, timezone


def iso_utc(moment):
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def with_decision(listing, eligible=True, minutes=30, now=None, **extra):
    """Attach a deal_decision shaped like deal_decision.decide() output."""
    now = now or datetime.now(timezone.utc)
    decision = {
        "version": "test",
        "eligible": eligible,
        "reasons": [] if eligible else ["discount_below_minimum"],
        "expires_at": iso_utc(now + timedelta(minutes=minutes)),
        "listing_id": listing.get("item_id", ""),
    }
    decision.update(extra)
    out = dict(listing)
    out["deal_decision"] = decision
    return out
