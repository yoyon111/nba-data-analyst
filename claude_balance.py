"""Local estimate of Claude API credit remaining for this app's requests."""

import json
import os
import threading
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


BALANCE_PATH = Path(__file__).resolve().parent / "runs" / "claude_balance.json"
_LOCK = threading.Lock()
_MILLION = Decimal("1000000")
# USD per million tokens, from Claude Platform pricing on 2026-10-04.
_PRICES = {
    "claude-opus-5-5": {"input": "4", "output": "20", "cache_5m": "5", "cache_1h": "8", "cache_read": "0.20"},
    "claude-fable-5-1": {"input": "10", "output": "50", "cache_5m": "12.50", "cache_1h": "20", "cache_read": "0.25"},
}


def _load() -> dict[str, Any]:
    if BALANCE_PATH.exists():
        return json.loads(BALANCE_PATH.read_text(encoding="utf-8"))
    return {"starting_balance_usd": None, "spent_since_start_usd": "0", "calls": 0, "last_call_at": None}


def _save(data: dict[str, Any]) -> None:
    BALANCE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = BALANCE_PATH.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, BALANCE_PATH)


def _count(value: Any) -> int:
    try:
        count = int(value or 0)
    except (ValueError, TypeError):
        return 0
    return max(0, count)


def _cost(model: str, usage: dict[str, Any]) -> Decimal | None:
    prices = _PRICES.get(model)
    if not prices:
        return None
    cache = usage.get("cache_creation") or {}
    cache_5m = _count(cache.get("ephemeral_5m_input_tokens"))
    cache_1h = _count(cache.get("ephemeral_1h_input_tokens"))
    cache_total = _count(usage.get("cache_creation_input_tokens"))
    # Older responses may provide only the aggregate cache write count.
    cache_5m += max(0, cache_total - cache_5m - cache_1h)
    counts = {
        "input": _count(usage.get("input_tokens")),
        "output": _count(usage.get("output_tokens")),
        "cache_5m": cache_5m,
        "cache_1h": cache_1h,
        "cache_read": _count(usage.get("cache_read_input_tokens")),
    }
    return sum((Decimal(count) * Decimal(prices[kind]) / _MILLION for kind, count in counts.items()), Decimal("0"))


def record_claude_usage(model: str, usage: Any) -> None:
    if not isinstance(usage, dict):
        return
    amount = _cost(model, usage)
    if amount is None:
        return
    with _LOCK:
        data = _load()
        data["spent_since_start_usd"] = str(Decimal(data.get("spent_since_start_usd", "0")) + amount)
        data["calls"] = int(data.get("calls", 0)) + 1
        data["last_call_at"] = datetime.now(timezone.utc).isoformat()
        _save(data)


def get_claude_balance() -> dict[str, Any]:
    with _LOCK:
        data = _load()
    starting = data.get("starting_balance_usd")
    spent = Decimal(data.get("spent_since_start_usd", "0"))
    remaining = Decimal(starting) - spent if starting is not None else None
    return {
        "starting_balance_usd": starting,
        "spent_since_start_usd": str(spent),
        "estimated_remaining_usd": str(remaining) if remaining is not None else None,
        "calls": data.get("calls", 0),
        "last_call_at": data.get("last_call_at"),
        "updated_at": data.get("updated_at"),
        "pricing_as_of": "2026-10-04",
    }


def set_claude_balance(value: str) -> dict[str, Any]:
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ValueError("Enter a valid dollar amount.") from None
    if not amount.is_finite() or amount < 0 or amount > Decimal("1000000") or amount.as_tuple().exponent < -2:
        raise ValueError("Enter a nonnegative dollar amount with at most two decimal places.")
    with _LOCK:
        data = _load()
        data["starting_balance_usd"] = str(amount)
        data["spent_since_start_usd"] = "0"
        data["calls"] = 0
        data["last_call_at"] = None
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        _save(data)
    return get_claude_balance()
