"""Local balance estimates for API providers other than Claude."""

import json
import os
import threading
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


BALANCES_PATH = Path(__file__).resolve().parent / "runs" / "service_balances.json"
_LOCK = threading.Lock()
_MILLION = Decimal("1000000")
_PROVIDERS = ("openai", "brave", "exa")
# Standard processing, USD per million tokens (2026-10-04).
_OPENAI_PRICES = {
    "gpt-6-astra": {"input": "10", "cached": "1", "write": "12.5", "output": "50"},
    "gpt-6-luna": {"input": "0.1", "cached": "0.01", "write": "0.125", "output": "0.5"},
    "text-embedding-3-small": {"input": "0.02", "cached": "0.02", "write": "0.02", "output": "0"},
}
_BRAVE_SEARCH_COST = Decimal("0.005")
_MONTHLY_FREE_CREDITS = {"exa": Decimal("10"), "brave": Decimal("5")}
_BILLING_TIMEZONE = ZoneInfo("America/New_York")


def _empty_entry() -> dict[str, Any]:
    return {"starting_balance_usd": None, "spent_since_start_usd": "0", "calls": 0,
            "last_call_at": None, "updated_at": None, "unpriced_calls": 0}


def _load() -> dict[str, Any]:
    if BALANCES_PATH.exists():
        return json.loads(BALANCES_PATH.read_text(encoding="utf-8"))
    return {}


def _save(data: dict[str, Any]) -> None:
    BALANCES_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = BALANCES_PATH.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, BALANCES_PATH)


def _count(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _refresh_monthly_credit(data: dict[str, Any], provider: str, now: datetime) -> bool:
    """Reset an estimated free balance once per local calendar month."""
    entry = data.get(provider)
    if not entry or entry.get("starting_balance_usd") is None:
        return False
    month = now.astimezone(_BILLING_TIMEZONE).strftime("%Y-%m")
    month_key = f"{provider}_credit_month"
    previous_month = entry.get(month_key)
    if previous_month == month:
        return False
    if previous_month is None:
        # Legacy estimates lack dated per-call costs, so begin automatic resets
        # with the following month instead of replaying past grants.
        entry[month_key] = month
    else:
        entry.update(starting_balance_usd=str(_MONTHLY_FREE_CREDITS[provider]),
                     spent_since_start_usd="0", calls=0, unpriced_calls=0,
                     last_call_at=None, updated_at=now.isoformat(),
                     **{month_key: month})
    return True


def openai_cost(model: str, usage: Any) -> Decimal | None:
    prices = _OPENAI_PRICES.get(model)
    if not prices or not isinstance(usage, dict):
        return None
    input_count = _count(usage.get("input_tokens", usage.get("prompt_tokens")))
    output_count = _count(usage.get("output_tokens", usage.get("completion_tokens")))
    details = usage.get("input_tokens_details") or usage.get("prompt_tokens_details") or {}
    cached = min(input_count, _count(details.get("cached_tokens")))
    write = min(input_count - cached, _count(details.get("cache_write_tokens")))
    regular = input_count - cached - write
    long_context = model.startswith("gpt-6-") and input_count > 272000
    input_multiplier = Decimal("2") if long_context else Decimal("1")
    output_multiplier = Decimal("1.5") if long_context else Decimal("1")
    return (
        (Decimal(regular) * Decimal(prices["input"])
         + Decimal(cached) * Decimal(prices["cached"])
         + Decimal(write) * Decimal(prices["write"])) * input_multiplier
        + Decimal(output_count) * Decimal(prices["output"]) * output_multiplier
    ) / _MILLION


def _record(provider: str, cost: Decimal | None) -> None:
    with _LOCK:
        data = _load()
        if provider in _MONTHLY_FREE_CREDITS:
            _refresh_monthly_credit(data, provider, datetime.now(timezone.utc))
        entry = data.setdefault(provider, _empty_entry())
        if cost is None:
            entry["unpriced_calls"] = int(entry.get("unpriced_calls", 0)) + 1
        else:
            entry["spent_since_start_usd"] = str(Decimal(entry.get("spent_since_start_usd", "0")) + cost)
            entry["calls"] = int(entry.get("calls", 0)) + 1
        entry["last_call_at"] = datetime.now(timezone.utc).isoformat()
        _save(data)


def record_api_response(url: str, payload: dict[str, Any] | None, response: dict[str, Any]) -> None:
    if url.startswith("https://api.openai.com/"):
        model = str(response.get("model") or "")
        if model not in _OPENAI_PRICES:
            model = str((payload or {}).get("model") or model)
        _record("openai", openai_cost(model, response.get("usage")))
    elif url.startswith("https://api.exa.ai/"):
        value = (response.get("costDollars") or {}).get("total")
        try:
            cost = Decimal(str(value)) if value is not None else None
            if cost is not None and (not cost.is_finite() or cost < 0):
                cost = None
        except InvalidOperation:
            cost = None
        _record("exa", cost)
    elif url.startswith("https://api.search.brave.com/res/v1/web/search"):
        _record("brave", _BRAVE_SEARCH_COST)


def _public_entry(entry: dict[str, Any]) -> dict[str, Any]:
    starting = entry.get("starting_balance_usd")
    spent = Decimal(entry.get("spent_since_start_usd", "0"))
    return {
        "starting_balance_usd": starting,
        "spent_since_start_usd": str(spent),
        "estimated_remaining_usd": str(Decimal(starting) - spent) if starting is not None else None,
        "calls": entry.get("calls", 0),
        "unpriced_calls": entry.get("unpriced_calls", 0),
        "last_call_at": entry.get("last_call_at"),
        "updated_at": entry.get("updated_at"),
    }


def get_service_balances() -> dict[str, Any]:
    with _LOCK:
        data = _load()
        now = datetime.now(timezone.utc)
        changed = False
        for provider in _MONTHLY_FREE_CREDITS:
            changed = _refresh_monthly_credit(data, provider, now) or changed
        if changed:
            _save(data)
    return {provider: _public_entry(data.get(provider) or _empty_entry()) for provider in _PROVIDERS}


def set_service_balance(provider: str, value: str) -> dict[str, Any]:
    if provider not in _PROVIDERS:
        raise ValueError("Unknown provider.")
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ValueError("Enter a valid dollar amount.") from None
    if not amount.is_finite() or amount < 0 or amount > Decimal("1000000") or amount.as_tuple().exponent < -2:
        raise ValueError("Enter a nonnegative dollar amount with at most two decimal places.")
    with _LOCK:
        data = _load()
        entry = data.setdefault(provider, _empty_entry())
        entry.update(starting_balance_usd=str(amount), spent_since_start_usd="0", calls=0,
                     unpriced_calls=0, last_call_at=None, updated_at=datetime.now(timezone.utc).isoformat())
        if provider in _MONTHLY_FREE_CREDITS:
            entry[f"{provider}_credit_month"] = datetime.now(_BILLING_TIMEZONE).strftime("%Y-%m")
        _save(data)
    return get_service_balances()[provider]
