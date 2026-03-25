"""
Unit tests for Discord alerts. Mock send_discord_alert; no network.
"""
import os
import pytest

# Avoid importing main until we've patched
def _send_alerts_for_accepted(settings, scored_candidates):
    from main import _send_alerts_for_accepted as _impl
    return _impl(settings, scored_candidates)


def test_accepted_high_score_calls_send_discord_alert(monkeypatch):
    """When webhook is configured, accepted opportunity with score >= threshold calls send_discord_alert."""
    calls = []
    def mock_send(url: str, message: str) -> None:
        calls.append((url, message))

    monkeypatch.setattr("main.send_discord_alert", mock_send)
    from config.settings import Settings
    settings = Settings(discord_webhook_url="https://discord.com/api/webhooks/123/abc", alert_score_threshold=0.0)
    scored_candidates = [
        {
            "decision": {
                "accepted": True,
                "score": 1.5,
                "best_edge": 0.02,
                "best_path": "real_two_sided",
                "reject_reason": None,
                "reject_detail": None,
            },
            "poly_market_id": "poly-1",
            "poly_title": "Will X happen?",
            "kalshi_ticker": "TICKER-1",
            "kalshi_title": "Will X happen?",
            "similarity": 0.9,
        },
    ]
    _send_alerts_for_accepted(settings, scored_candidates)
    assert len(calls) == 1
    assert calls[0][0] == "https://discord.com/api/webhooks/123/abc"
    assert "1.50" in calls[0][1] or "1.5" in calls[0][1]
    assert "0.02" in calls[0][1] or "real_two_sided" in calls[0][1]
    assert "Will X happen?" in calls[0][1]
    assert "TICKER-1" in calls[0][1]
    assert "0.9" in calls[0][1]


def test_rejected_does_not_alert(monkeypatch):
    """Rejected opportunity does not call send_discord_alert."""
    calls = []
    def mock_send(url: str, message: str) -> None:
        calls.append((url, message))

    monkeypatch.setattr("main.send_discord_alert", mock_send)
    from config.settings import Settings
    settings = Settings(discord_webhook_url="https://discord.com/api/webhooks/123/abc", alert_score_threshold=0.0)
    scored_candidates = [
        {
            "decision": {
                "accepted": False,
                "score": 2.0,
                "reject_reason": "edge_below_threshold",
                "reject_detail": "low_edge",
            },
            "poly_title": "Will X?",
            "kalshi_ticker": "T1",
            "similarity": 0.8,
        },
    ]
    _send_alerts_for_accepted(settings, scored_candidates)
    assert len(calls) == 0


def test_low_score_does_not_alert(monkeypatch):
    """Accepted but score below threshold does not call send_discord_alert."""
    calls = []
    def mock_send(url: str, message: str) -> None:
        calls.append((url, message))

    monkeypatch.setattr("main.send_discord_alert", mock_send)
    from config.settings import Settings
    settings = Settings(discord_webhook_url="https://discord.com/api/webhooks/123/abc", alert_score_threshold=10.0)
    scored_candidates = [
        {
            "decision": {"accepted": True, "score": 1.0, "best_edge": 0.01, "best_path": "real"},
            "poly_title": "Will X?",
            "kalshi_ticker": "T1",
            "similarity": 0.8,
        },
    ]
    _send_alerts_for_accepted(settings, scored_candidates)
    assert len(calls) == 0


def test_no_webhook_does_not_alert(monkeypatch):
    """When webhook URL is not set, send_discord_alert is not called."""
    calls = []
    def mock_send(url: str, message: str) -> None:
        calls.append((url, message))

    monkeypatch.setattr("main.send_discord_alert", mock_send)
    from config.settings import Settings
    settings = Settings(discord_webhook_url=None, alert_score_threshold=0.0)
    scored_candidates = [
        {"decision": {"accepted": True, "score": 5.0}, "poly_title": "X", "kalshi_ticker": "T", "similarity": 0.9},
    ]
    _send_alerts_for_accepted(settings, scored_candidates)
    assert len(calls) == 0
