import os
import requests

from app.logging import get_logger

logger = get_logger(__name__)
DEBUG = os.getenv("DEBUG_POLY") == "1"


def get_orderbook(token_id: str) -> dict:
    """
    Get the Polymarket orderbook for a specific token_id via CLOB API.
    Endpoint: GET /book
    """
    url = "https://clob.polymarket.com/book"
    params = {"token_id": token_id}
    if DEBUG:
        logger.debug("[POLY DEBUG] URL=%s params=%s", url, params)

    r = requests.get(url, params=params, timeout=15)

    if DEBUG:
        logger.debug("[POLY DEBUG] final URL=%s status_code=%s content-type=%s", r.url, r.status_code, r.headers.get("content-type", ""))
        logger.debug("[POLY DEBUG] response.text (first 300 chars): %r", r.text[:300])

    r.raise_for_status()
    return r.json()
