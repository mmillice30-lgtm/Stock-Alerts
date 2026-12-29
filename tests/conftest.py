import pytest

from stockalerts import notify


@pytest.fixture(autouse=True)
def no_earlier_calls(monkeypatch):
    """Placing a call looks up earlier ones; tests must not reach Bland for that."""
    monkeypatch.setattr(notify, "list_calls", lambda since, to=None: [])
