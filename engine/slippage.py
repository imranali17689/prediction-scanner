"""
Liquidity-adjusted (slippage-aware) edge: VWAP fill and effective prices from orderbook depth.
Levels are (price, size); size in contracts (or USD if documented). Prices 0..1.
"""
from __future__ import annotations


def vwap_fill(
    levels: list[tuple[float, float]],
    target_size: float,
) -> tuple[float, float] | None:
    """
    Compute VWAP and filled size for target_size. Levels = [(price, size), ...] in execution order.
    For bids (sell): best first = highest price first. For asks (buy): best first = lowest price first.
    Returns (vwap_price, filled_size) or None if total available depth < target_size.
    """
    if target_size <= 0 or not levels:
        return None
    filled = 0.0
    cost = 0.0
    for price, size in levels:
        if filled >= target_size:
            break
        try:
            p = float(price)
            s = float(size)
        except (TypeError, ValueError):
            continue
        if s <= 0:
            continue
        take = min(s, target_size - filled)
        filled += take
        cost += p * take
    if filled < target_size:
        return None
    if filled <= 0:
        return None
    vwap = cost / filled
    return (round(vwap, 6), round(filled, 6))


def _levels_for_yes_buy(orderbook: dict) -> list[tuple[float, float]] | None:
    """YES buy = lift asks. Return yes_asks_levels sorted by price asc (best ask first)."""
    levels = orderbook.get("yes_asks_levels")
    if isinstance(levels, list) and levels:
        return [(float(p), float(s)) for p, s in levels if s and s > 0]
    return None


def _levels_for_yes_sell(orderbook: dict) -> list[tuple[float, float]] | None:
    """YES sell = hit bids. Return yes_bids_levels sorted by price desc (best bid first)."""
    levels = orderbook.get("yes_bids_levels")
    if isinstance(levels, list) and levels:
        return [(float(p), float(s)) for p, s in levels if s and s > 0]
    return None


def effective_yes_buy_price(
    orderbook: dict,
    target_size: float,
) -> float | None:
    """
    Average fill price for buying target_size YES (lift asks).
    Returns None if depth missing or insufficient.
    """
    levels = _levels_for_yes_buy(orderbook)
    if not levels:
        return None
    result = vwap_fill(levels, target_size)
    return result[0] if result else None


def effective_yes_sell_price(
    orderbook: dict,
    target_size: float,
) -> float | None:
    """
    Average fill price for selling target_size YES (hit bids).
    Returns None if depth missing or insufficient.
    """
    levels = _levels_for_yes_sell(orderbook)
    if not levels:
        return None
    result = vwap_fill(levels, target_size)
    return result[0] if result else None
