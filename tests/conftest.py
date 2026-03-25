"""
Pytest configuration and fixtures for golden replay tests.
Ensures tests never hit the network: fail if socket/real HTTP is used.
"""
import os
import sys

import pytest

# Project root
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Golden snapshot and baseline directory
GOLDEN_DIR = os.path.join(ROOT, "data", "golden")


class BlockNetwork(Exception):
    """Raised when test tries to use network."""


def _block_socket(*args, **kwargs):
    raise BlockNetwork("Tests must not use network. Use replay mode only.")


@pytest.fixture(autouse=True, scope="function")
def no_network(monkeypatch):
    """
    Block socket creation in tests so replay is the only code path.
    Autouse for tests in this package.
    """
    try:
        import socket
        monkeypatch.setattr(socket.socket, "__init__", _block_socket)
    except Exception:
        pass
    # Also block urllib/requests if used
    try:
        import urllib.request
        def block_open(self, req, *a, **kw):
            raise BlockNetwork("Tests must not use network.")
        monkeypatch.setattr(urllib.request.OpenerDirector, "open", block_open)
    except Exception:
        pass
    yield
