import json
import time

import pytest
from fastapi.testclient import TestClient

from swarm import config, db, stub
from swarm.app import create_app


@pytest.fixture
def client():
    with TestClient(create_app()) as c:
        yield c


def settle():
    for _ in range(400):
        if not db.one("SELECT 1 AS x FROM runs WHERE state IN ('queued','running')"):
            return
        time.sleep(0.02)
    raise AssertionError("runs never finished")


def form(post, **changes):
    return {"hook": post["hook"], "caption": post["caption"], "hashtags": " ".join(post["hashtags"]),
            "image_prompt": post["image_prompt"], "action": "approve"} | changes


def post(**where):
    key, value = next(iter(where.items()))
    return db.one(f"SELECT * FROM posts WHERE {key}=? ORDER BY id", value)


def test_every_page_loads(client):
    client.post("/studio/cast", data={"days": 3})
    settle()
    for url in ("/", "/studio", "/studio/new", "/studio/p/1", "/studio/review", "/studio/costs"):
        assert client.get(url).status_code == 200, url
    assert client.get("/studio/p/99").status_code == 404


def test_fleet_runs_five_personas_and_resumes(client):
    client.post("/studio/cast", data={"days": 3})
    settle()
    count = lambda: db.one("SELECT COUNT(*) AS n FROM posts WHERE status!='planned'")["n"]
    assert count() == 15
    client.post("/studio/run-all", data={"days": 3})
    settle()
    assert count() == 30
    assert "Demo mode." in client.get("/studio").text


def test_create_edit_approve_and_export(client):
    r = client.post("/studio/new", data={"niche": "Vintage watches"})
    settle()
    assert r.url.path == "/studio/p/1" and "AI persona" in client.get("/studio/p/1").text
    client.post("/studio/p/1/run", data={"days": 3})
    settle()
    first = post(day=1)
    assert client.get("/studio/export.csv").status_code == 404  # Nothing approved yet.
    r = client.post("/studio/post/1", data=form(first, caption="A caption I rewrote."))
    assert r.url.path == "/studio/post/2"  # Moves on to the next post.
    saved = post(day=1)
    assert saved["status"] == "approved" and saved["edited"] == 1
    for url in ("/studio/export.csv", "/studio/p/1/export.md"):
        body = client.get(url).text
        assert "A caption I rewrote." in body and "is an AI character" in body
        assert post(day=2)["hook"] not in body


def test_unsafe_edit_cannot_be_approved(client):
    client.post("/studio/cast", data={"days": 3})
    settle()
    r = client.post("/studio/post/1", data=form(post(id=1), caption="As a licensed therapist, I say leave."))
    assert r.status_code == 400 and "Claims a credential" in r.text
    assert "As a licensed therapist" in r.text  # The edit isn't lost.
    assert post(id=1)["status"] == "ready"


def test_blank_niche_is_rejected(client):
    assert client.post("/studio/new", data={"niche": " "}).status_code == 400
    assert not db.all("SELECT * FROM personas")


def test_other_sites_cannot_submit_forms(client):
    r = client.post("/studio/cast", data={"days": 3}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and not db.all("SELECT * FROM personas")


def test_user_text_is_escaped(client):
    client.post("/studio/new", data={"niche": "cats", "name": "<script>x</script>"})
    settle()
    assert "<script>x" not in client.get("/studio/p/1").text


def test_persona_edit_keeps_the_built_in_limits(client):
    client.post("/studio/cast", data={"days": 3})
    settle()
    client.post("/studio/p/1/card", data={"voice": "Only whispers.", "off_limits": "ferries"})
    card = db.one("SELECT card FROM personas WHERE id=1")["card"]
    assert card["voice"] == ["Only whispers."] and len(card["off_limits"]) == 5


def test_delete_removes_posts(client):
    client.post("/studio/cast", data={"days": 3})
    settle()
    client.post("/studio/p/1/delete")
    assert not post(persona_id=1) and post(persona_id=2)


def test_landing_never_shows_stub_numbers(client):
    config.RESULTS.mkdir()
    arm = {"posts": 50, "cost_per_post": .01, "match_rate": .77, "repeat_rate": .1}
    result = {"provider": "stub", "model": "m", "date": "d", "arms": {"pipeline": arm, "single": arm}}
    path = config.RESULTS / "latest.json"
    path.write_text(json.dumps(result))
    assert "Not measured yet" in client.get("/").text
    path.write_text(json.dumps(result | {"provider": "anthropic"}))
    assert "77%" in client.get("/").text


def test_sample_cast_has_the_two_required_personas():
    niches = " ".join(b["niche"].lower() for b in stub.sample_cast())
    assert "travel" in niches and "relationship" in niches


def test_persona_page_survives_the_plan_being_saved_mid_load(client, monkeypatch):
    client.post("/studio/new", data={"niche": "Slow travel", "name": "Odo"})
    settle()
    real, saved = db.one, []

    def one(sql, *args):
        row = real(sql, *args)
        if not saved and row and "card" in row:  # The planner commits just after the persona is read.
            saved.append(True)
            with db.transaction():
                db.insert("posts", persona_id=1, day=1, topic="Trains", pillar="Trips", format="reel", goal="reach")
                db.update("personas", 1, start_date="2030-01-01")
        return row

    monkeypatch.setattr(db, "one", one)
    assert client.get("/studio/p/1").status_code == 200
    assert saved and "Trains" in client.get("/studio/p/1").text
