import os

import pytest

os.environ["STUB_DELAY"] = "0"


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    from swarm import config, db
    for key in ("LLM_PROVIDER", "LLM_BUDGET_USD", "LLM_MODEL", "LLM_PRICE_IN", "LLM_PRICE_OUT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SWARM_DB", str(tmp_path / "test.db"))
    monkeypatch.setattr(config, "RESULTS", tmp_path / "results")
    db.init()
