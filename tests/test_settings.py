"""
Tests for config.settings: defaults and CLI override behavior.
Offline; no network.
"""
import argparse

import pytest

from config.settings import (
    DEFAULT_MIN_SIMILARITY,
    DEFAULT_TRADE_SIZES,
    DEFAULT_MAX_SLIPPAGE_BPS,
    Settings,
    default_settings,
    apply_settings_cli,
)


def test_settings_default_min_similarity():
    s = default_settings()
    assert s.min_similarity == DEFAULT_MIN_SIMILARITY
    assert s.min_similarity == 0.65


def test_settings_cli_override_min_similarity():
    s = default_settings()
    args = argparse.Namespace(
        min_similarity=0.8,
        min_edge_bps=None,
        min_liquidity_usd=None,
        max_spread_bps=None,
        alert_score_threshold=None,
        strategy=None,
    )
    out = apply_settings_cli(s, args)
    assert out.min_similarity == 0.8
    assert s.min_similarity == 0.65  # original unchanged


def test_settings_cli_not_passed_keeps_default():
    s = default_settings()
    args = argparse.Namespace(
        min_similarity=None,
        min_edge_bps=None,
        min_liquidity_usd=None,
        max_spread_bps=None,
        alert_score_threshold=None,
        strategy=None,
    )
    out = apply_settings_cli(s, args)
    assert out.min_similarity == s.min_similarity
    assert out.min_edge_bps == s.min_edge_bps
    assert out.min_liquidity_usd == s.min_liquidity_usd


def test_settings_edge_and_spread_decimal():
    s = default_settings()
    assert s.edge_threshold_decimal() == -1.0
    assert s.max_spread_decimal() == 0.20


def test_settings_default_trade_sizes_and_slippage():
    s = default_settings()
    assert s.trade_sizes == DEFAULT_TRADE_SIZES
    assert s.max_slippage_bps == DEFAULT_MAX_SLIPPAGE_BPS


def test_settings_cli_override_trade_sizes_and_max_slippage_bps():
    s = default_settings()
    args = argparse.Namespace(
        min_similarity=None,
        min_edge_bps=None,
        trade_sizes="25,50,100,200",
        max_slippage_bps=300,
        discord_webhook=None,
    )
    out = apply_settings_cli(s, args)
    assert out.trade_sizes == (25.0, 50.0, 100.0, 200.0)
    assert out.max_slippage_bps == 300
