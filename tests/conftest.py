"""Shared pytest configuration."""

import os
import socket

import pytest

DEFAULT_EMULATOR_HOST = "localhost:8080"


def _emulator_reachable(timeout: float = 0.5) -> bool:
    """Return True if something is listening at the Firestore emulator address."""
    host, _, port = os.environ.get("FIRESTORE_EMULATOR_HOST", DEFAULT_EMULATOR_HOST).partition(":")
    try:
        with socket.create_connection((host, int(port or 8080)), timeout=timeout):
            return True
    except OSError:
        return False


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip tests marked ``emulator`` when the Firestore emulator is not running.

    Without this, those tests retry against a dead port and hang for minutes.
    """
    emulator_items = [item for item in items if item.get_closest_marker("emulator")]
    if not emulator_items or _emulator_reachable():
        return
    skip = pytest.mark.skip(
        reason="Firestore emulator not reachable (firebase emulators:start --only firestore)"
    )
    for item in emulator_items:
        item.add_marker(skip)
