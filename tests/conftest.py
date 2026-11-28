"""Settings shared by every test."""

import pytest


@pytest.fixture(autouse=True)
def replay_model_calls(monkeypatch):
    """No test calls a live model: clients replay unless a test says otherwise."""
    monkeypatch.setenv("SYSTFT_MODEL_MODE", "replay")
