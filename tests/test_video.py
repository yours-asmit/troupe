import json
import shutil
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from swarm import agents, db, director, edit, llm, media, stub, video
from swarm.app import create_app

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg isn't installed")
JPEG = b"\xff\xd8fake"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setenv("STUB_SILENT", "1")


class FakeFal:
    """Speaks fal.ai's queue protocol, so the real client code runs offline."""

    def __init__(self, result=None, submit_status=200, error=None):
        self.result = result or {"images": [{"url": "https://cdn.example/x.jpg"}]}
        self.submit_status, self.error, self.submitted, self.keys_sent_to = submit_status, error, [], set()
        self.polls = 0

    def __call__(self, request):
        url = str(request.url)
        if "authorization" in request.headers:
            self.keys_sent_to.add(request.url.host)
        if request.method == "POST":
            self.submitted.append((url, json.loads(request.content)))
            if self.submit_status != 200:
                return httpx.Response(self.submit_status, json={"detail": [{"msg": "bad image"}]})
            return httpx.Response(200, json={"status_url": media.QUEUE + "j/status", "response_url": media.QUEUE + "j"})
        if url.endswith("/status"):
            self.polls += 1
            if self.polls == 1:
                return httpx.Response(202, json={"status": "IN_QUEUE"})
            return httpx.Response(200, json={"status": "COMPLETED"} | ({"error": self.error} if self.error else {}))
        return httpx.Response(200, json=self.result) if url.startswith(media.QUEUE) else httpx.Response(200, content=JPEG)

    def client(self, budget=1.0):
        return media.FalMedia("secret", budget, httpx.Client(transport=httpx.MockTransport(self)), poll=0)


def test_fal_job_runs_and_is_charged_once(tmp_path):
    fal, out, saved = FakeFal(), tmp_path / "a.jpg", []
    fal.client().image("p", [], out, purpose="video:1", job=media.Job(save=saved.append))
    assert out.read_bytes() == JPEG and media.spend() == pytest.approx(0.08)
    assert saved[0]["response_url"] and saved[-1] is None  # Remembered while running, then cleared.
    assert fal.keys_sent_to == {"queue.fal.run"}  # The key never goes to the file host.


def test_restart_picks_up_a_paid_job_instead_of_buying_it_again(tmp_path):
    fal = FakeFal()
    job = media.Job({"status_url": media.QUEUE + "j/status", "response_url": media.QUEUE + "j"})
    fal.client().image("p", [], tmp_path / "a.jpg", purpose="video:1", job=job)
    assert not fal.submitted and media.spend() == 0


def test_media_cap_stops_before_sending(tmp_path):
    fal = FakeFal()
    with pytest.raises(media.MediaError, match="media cap"):
        fal.client(budget=0.05).image("p", [], tmp_path / "a.jpg", purpose="video:1", job=media.Job())
    assert not fal.submitted


def test_rejected_job_is_not_charged_and_failed_job_is(tmp_path):
    with pytest.raises(media.MediaError, match="bad image"):
        FakeFal(submit_status=422).client().image("p", [], tmp_path / "a.jpg", purpose="v", job=media.Job())
    assert media.spend() == 0
    job = media.Job()
    with pytest.raises(media.MediaError, match="boom"):
        FakeFal(error="boom").client().image("p", [], tmp_path / "a.jpg", purpose="v", job=job)
    assert media.spend() == pytest.approx(0.08) and job.data is None


@needs_ffmpeg
def test_kling_requests_match_the_documented_inputs(tmp_path):
    image, audio = tmp_path / "f.jpg", tmp_path / "a.mp3"
    image.write_bytes(JPEG)
    media.ffmpeg("-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", 3, audio)
    fal = FakeFal(result={"video": {"url": "https://cdn.example/v.mp4"}})
    c = fal.client(budget=5)
    c.animate(image, "push in", 6.2, tmp_path / "s.mp4", purpose="v", job=media.Job())
    c.talk(image, audio, "talk", tmp_path / "t.mp4", purpose="v", job=media.Job())
    (url1, scene), (url2, talk) = fal.submitted
    assert url1.endswith("v2.6/pro/image-to-video") and scene["duration"] == "10" and scene["generate_audio"] is False
    assert scene["start_image_url"].startswith("data:image/jpeg;base64,")
    assert url2.endswith("ai-avatar/v2/standard") and talk["audio_url"].startswith("data:audio/mpeg;base64,")
    assert media.spend() == pytest.approx(0.70 + 3 * 0.0562, abs=.01)


def test_fal_needs_a_key_and_a_cap(monkeypatch):
    monkeypatch.setenv("MEDIA_PROVIDER", "fal")
    monkeypatch.delenv("FAL_KEY", raising=False)
    with pytest.raises(media.MediaError, match="FAL_KEY"):
        media.from_env()
    monkeypatch.setenv("FAL_KEY", "x")
    monkeypatch.delenv("MEDIA_BUDGET_USD", raising=False)
    with pytest.raises(media.MediaError, match="MEDIA_BUDGET_USD"):
        media.from_env()


# Director

def shot(kind="avatar", line="Short line.", **more):
    return {"kind": kind, "line": line, "frame_prompt": "a room", "motion": "", "shows_persona": False} | more


def test_storyboard_rules():
    good = [shot(), shot("scene"), shot("scene"), shot()]
    assert director.problems(good) == []
    assert "Open and close" in director.problems([shot("scene")] + good[:3])[0]
    assert "limit for scene" in director.problems([shot(), shot("scene", "word " * 13), shot("scene"), shot()])[0]
    assert "credential" in director.problems([shot(line="As a licensed therapist, listen.")] + good[1:])[0]


def test_every_picture_of_the_presenter_asks_for_an_invented_adult():
    spec = stub._casting({"card": {"voice": []}})
    for prompt in (director.portrait_prompt(spec), director.frame_prompt(shot(), spec),
                   director.frame_prompt(shot("scene", shows_persona=True), spec)):
        assert "does not resemble any celebrity" in prompt and "at least 25" in prompt


def test_demo_director_passes_its_own_rules_for_every_persona():
    model = llm.from_env()
    for b in stub.sample_cast():
        card, _ = agents.create_persona(model, b["niche"], name=b["name"])
        entries, _ = agents.plan_calendar(model, card)
        spec = director.cast(model, card)
        for entry in entries[:10]:
            post, _ = agents.produce_post(model, card, entry, [])
            director.storyboard(model, card, entry | post, spec)


def test_captions_cover_the_whole_line():
    line = "Regional trains stop in the places express trains only photograph."
    cues = edit.timings(line, 4.0)
    assert " ".join(c[0] for c in cues) == line
    assert cues[0][1] == 0 and cues[-1][2] == pytest.approx(4.0)


# Whole flow

def wait_for(vid, *states):
    for _ in range(1500):
        v = db.one("SELECT * FROM videos WHERE id=?", vid)
        if v["state"] in states:
            return v
        time.sleep(0.02)
    raise AssertionError(f"stuck in {v['state']}: {v['stage']}")


def settle():
    for _ in range(400):
        if not db.one("SELECT 1 AS x FROM runs WHERE state IN ('queued','running')"):
            return
        time.sleep(0.02)
    raise AssertionError("runs never finished")


@pytest.fixture
def client():
    with TestClient(create_app()) as c:
        c.post("/studio/new", data={"niche": "Slow travel", "name": "Odo"})
        settle()
        c.post("/studio/p/1/run", data={"days": 3})
        settle()
        yield c


@needs_ffmpeg
def test_post_to_finished_video(client):
    r = client.post("/studio/post/1/video")
    assert r.url.path == "/studio/video/1"
    wait_for(1, "review", "failed")
    page = client.get("/studio/video/1").text
    assert "Make the video" in page and "To camera" in page and "Cutaway" in page
    client.post("/studio/video/1/render")
    v = wait_for(1, "done", "failed")
    assert v["state"] == "done", v["error"]
    file = media.media_dir() / v["file"]
    assert media.duration(file) == pytest.approx(v["seconds"]) and v["seconds"] > 5
    assert client.get(f"/media/{v['file']}").status_code == 200
    for url in ("/studio/video/1", "/studio/videos", "/studio/p/1", "/studio/post/1", "/studio/costs"):
        assert client.get(url).status_code == 200, url
    client.post("/studio/video/1/delete")
    assert not file.exists()


@needs_ffmpeg
def test_failed_clip_keeps_the_finished_ones(client, monkeypatch):
    client.post("/studio/post/1/video")
    wait_for(1, "review")
    real, broke = media.StubMedia.animate, []

    def flaky(self, *a, **k):
        if not broke:
            broke.append(1)
            raise media.MediaError("Kling is busy.")
        return real(self, *a, **k)
    monkeypatch.setattr(media.StubMedia, "animate", flaky)
    client.post("/studio/video/1/render")
    assert wait_for(1, "failed", "done")["error"] == "Kling is busy."
    before = {s["id"]: s["clip"] for s in db.all("SELECT * FROM shots") if s["clip"]}
    assert len(before) == db.one("SELECT COUNT(*) AS n FROM shots")["n"] - 1
    client.post("/studio/video/1/retry")
    assert wait_for(1, "done", "failed")["state"] == "done"
    after = {s["id"]: s["clip"] for s in db.all("SELECT * FROM shots")}
    assert all(after[k] == v for k, v in before.items())


@needs_ffmpeg
def test_editing_a_shot_only_drops_what_changed(client):
    client.post("/studio/post/1/video")
    wait_for(1, "review")
    s = db.one("SELECT * FROM shots WHERE id=1")
    form = {"line": "A brand new line.", "frame_prompt": s["frame_prompt"], "motion": s["motion"], "action": "save"}
    client.post("/studio/shot/1", data=form)
    new = db.one("SELECT * FROM shots WHERE id=1")
    assert new["line"] == "A brand new line." and new["frame"] == s["frame"]
    r = client.post("/studio/shot/1", data=form | {"line": "As a licensed therapist, trust me."})
    assert r.status_code == 400 and db.one("SELECT line FROM shots WHERE id=1")["line"] == "A brand new line."
    client.post("/studio/shot/1", data=form | {"action": "redraw"})
    wait_for(1, "review")
    assert db.one("SELECT frame FROM shots WHERE id=1")["frame"] not in ("", s["frame"])


def test_restart_marks_running_work_as_retryable(client):
    db.insert("videos", persona_id=1, post_id=1, state="rendering")
    db.update("personas", 1, avatar={"state": "working", "spec": None})
    db.init()
    assert db.one("SELECT state FROM videos")["state"] == "failed"
    assert db.one("SELECT avatar FROM personas")["avatar"]["state"] == "failed"
