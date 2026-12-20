import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from swarm import config, media
from swarm.app import create_app


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setenv("STUDIO_PASSWORD", "correct-horse-battery")
    monkeypatch.setenv("ALLOWED_HOSTS", "troupe.example")
    monkeypatch.setattr(media.StubMedia, "is_stub", False)  # Stands in for a provider that spends money.
    with TestClient(create_app(), base_url="https://troupe.example") as c:
        yield c


def test_only_the_landing_page_is_public(hosted):
    assert hosted.get("/").status_code == 200
    assert hosted.get("/static/style.css").status_code == 200
    for url in ("/studio", "/studio/costs", "/media/p1/video.mp4", "/static/../studio", "/nothing"):
        assert hosted.get(url).status_code == 401, url
    assert hosted.post("/studio/cast", data={"days": 3}).status_code == 401


def test_studio_password(hosted):
    assert hosted.get("/studio", auth=("me", "wrong")).status_code == 401
    assert hosted.get("/studio", headers={"Authorization": "Basic !!!"}).status_code == 401
    r = hosted.get("/studio", auth=("me", "correct-horse-battery"))
    assert r.status_code == 200 and "no-store" in r.headers["cache-control"]


def test_unknown_hosts_are_refused(hosted):
    assert hosted.get("/", headers={"Host": "evil.example"}).status_code == 400


def test_demo_mode_has_no_sign_in(monkeypatch):
    monkeypatch.setenv("STUDIO_PASSWORD", "correct-horse-battery")
    with TestClient(create_app()) as c:
        for url in ("/", "/studio", "/studio/costs", "/studio/videos"):
            assert c.get(url).status_code == 200, url


def test_real_providers_need_a_password_on_a_public_address(tmp_path):
    env = os.environ | {"HOST": "0.0.0.0", "PORT": "8299", "STUDIO_PASSWORD": "", "LLM_PROVIDER": "stub",
                        "MEDIA_PROVIDER": "fal", "FAL_KEY": "fake", "MEDIA_BUDGET_USD": "1", "SWARM_DB": str(tmp_path / "x.db")}
    run = subprocess.run([sys.executable, "-m", "swarm"], cwd=config.ROOT, env=env, capture_output=True,
                         text=True, timeout=20)
    assert run.returncode and "STUDIO_PASSWORD" in run.stderr
