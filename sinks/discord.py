"""
Discord webhook alert sink. Fail gracefully: log warning on error, do not crash the run.
"""
import json
import logging
import urllib.error
import urllib.request

logger = logging.getLogger(__name__)

MAX_MESSAGE_LENGTH = 1500


def send_discord_alert(webhook_url: str, message: str) -> None:
    """
    Send a plain-text message to a Discord webhook. Truncates to MAX_MESSAGE_LENGTH.
    On any exception or HTTP error, logs a warning and returns without raising.
    """
    if not webhook_url or not webhook_url.strip():
        return
    url = webhook_url.strip()
    text = (message or "").strip()
    if len(text) > MAX_MESSAGE_LENGTH:
        text = text[: MAX_MESSAGE_LENGTH - 3] + "..."
    try:
        data = json.dumps({"content": text}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            if resp.status not in (200, 204):
                logger.warning("Discord webhook returned status %s", resp.status)
    except urllib.error.HTTPError as e:
        logger.warning("Discord webhook HTTP error: %s %s", e.code, e.reason)
    except urllib.error.URLError:
        logger.warning("Discord webhook request failed (URL error)")
    except Exception as e:
        logger.warning("Discord webhook failed: %s", type(e).__name__)
