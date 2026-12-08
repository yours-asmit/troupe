"""Runs avatars and videos in the background.

A video goes: script and frames, then a stop for your review, then voice, Kling
clips and the edit. Every finished file is recorded on its shot, so a retry only
makes what's missing.
"""
import logging
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import checks, db, director, edit, media
from .llm import LLMError
from .media import Job, MediaError

log = logging.getLogger("swarm")


class Studio:
    def __init__(self, llm, provider):
        self.llm, self.media = llm, provider
        self.pool = ThreadPoolExecutor(3, thread_name_prefix="video")
        self._lock = threading.Lock()

    # Avatars

    def cast(self, persona_id: int, spec: dict | None = None) -> bool:
        """Create the presenter, or redraw them from an edited description."""
        with self._lock:
            avatar = db.one("SELECT avatar FROM personas WHERE id=?", persona_id)["avatar"] or {}
            if avatar.get("state") == "working":
                return False
            avatar |= {"state": "working", "error": ""}
            if spec:
                avatar["spec"] = spec
            db.update("personas", persona_id, avatar=avatar)
        self.pool.submit(self._guard_avatar, persona_id)
        return True

    def _guard_avatar(self, persona_id: int) -> None:
        try:
            self._make_avatar(persona_id)
        except Exception as e:
            p = db.one("SELECT avatar FROM personas WHERE id=?", persona_id)
            if p:
                db.update("personas", persona_id, avatar=p["avatar"] | {"state": "failed", "error": self._explain(e)})

    def _make_avatar(self, persona_id: int) -> dict:
        p = db.one("SELECT * FROM personas WHERE id=?", persona_id)
        avatar = p["avatar"] or {}
        if not avatar.get("spec"):
            avatar["spec"] = director.cast(self.llm, p["card"])
            db.update("personas", persona_id, avatar=avatar)
        name = self._new(persona_id, "portrait", "jpg")
        self.media.image(director.portrait_prompt(avatar["spec"]), [], media.media_dir() / name,
                         purpose=f"avatar:{persona_id}", job=Job())
        avatar |= {"state": "ready", "error": "", "image": name, "source": self.media.name}
        db.update("personas", persona_id, avatar=avatar)
        return avatar

    # Videos

    def start(self, post: dict) -> int:
        with self._lock:
            live = db.one("SELECT id FROM videos WHERE post_id=? AND state!='done' ORDER BY id DESC", post["id"])
            if live:
                return live["id"]  # One unfinished video per post.
            vid = db.insert("videos", persona_id=post["persona_id"], post_id=post["id"], source=self.media.name)
        self.pool.submit(self._guard, vid, self._draft)
        return vid

    def _claim(self, vid: int, state: str, allowed: tuple) -> bool:
        with self._lock:
            if db.one("SELECT state FROM videos WHERE id=?", vid)["state"] not in allowed:
                return False
            db.update("videos", vid, state=state, stage="Waiting for a free slot", error="")
            return True

    def render(self, vid: int) -> None:
        if self._claim(vid, "rendering", ("review",)):
            self.pool.submit(self._guard, vid, self._render)

    def redraw(self, vid: int) -> None:
        if self._claim(vid, "drafting", ("review",)):
            self.pool.submit(self._guard, vid, self._draft)

    def retry(self, vid: int) -> None:
        """Carry on from whichever step failed."""
        shots = self._shots(vid)
        started = any(s["audio"] or s["clip"] for s in shots)
        ready = bool(shots) and all(s["frame"] for s in shots)
        state, work = ("rendering", self._render) if ready and started else ("drafting", self._draft)
        if self._claim(vid, state, ("failed",)):
            self.pool.submit(self._guard, vid, work)

    def _guard(self, vid: int, work) -> None:
        try:
            work(vid)
        except Exception as e:
            if db.one("SELECT id FROM videos WHERE id=?", vid):
                db.update("videos", vid, state="failed", stage="Stopped by an error", error=self._explain(e))

    @staticmethod
    def _explain(e: Exception) -> str:
        if isinstance(e, (MediaError, LLMError)):
            return str(e)
        log.error("video step failed", exc_info=e)
        return f"Unexpected error: {e}"

    def _draft(self, vid: int) -> None:
        media.require_ffmpeg()
        v = db.one("SELECT * FROM videos WHERE id=?", vid)
        persona = db.one("SELECT * FROM personas WHERE id=?", v["persona_id"])
        post = db.one("SELECT * FROM posts WHERE id=?", v["post_id"])
        stage = lambda text: db.update("videos", vid, stage=text, state="drafting")
        avatar = persona["avatar"] or {}
        if not avatar.get("image"):
            stage("Casting the presenter")
            avatar = self._make_avatar(persona["id"])
        if not self._shots(vid):
            stage("Writing the storyboard")
            shots = director.storyboard(self.llm, persona["card"], post, avatar["spec"])
            with db.transaction():
                for i, s in enumerate(shots):
                    db.insert("shots", video_id=vid, pos=i, **s)
        stage("Creating the frames")
        portrait = media.media_dir() / avatar["image"]
        self._each([s for s in self._shots(vid) if not s["frame"]],
                   lambda s: self._frame(s, v["persona_id"], avatar["spec"], portrait))
        db.update("videos", vid, state="review", stage="Frames ready to check")

    def _frame(self, shot, persona_id, spec, portrait) -> None:
        name = self._new(persona_id, "frame", "jpg")
        self.media.image(director.frame_prompt(shot, spec), [portrait] if shot["shows_persona"] else [],
                         media.media_dir() / name, purpose=f"video:{shot['video_id']}", job=self._job(shot))
        db.update("shots", shot["id"], frame=name)

    def _render(self, vid: int) -> None:
        media.require_ffmpeg()
        v = db.one("SELECT videos.*, personas.name, personas.avatar, personas.card FROM videos "
                   "JOIN personas ON personas.id=persona_id WHERE videos.id=?", vid)
        stage = lambda text: db.update("videos", vid, stage=text, state="rendering")
        if director.script_issues(self._shots(vid), v["card"]["off_limits"]):
            raise MediaError("The script breaks a safety rule. Edit the lines, then try again.")
        stage("Recording the voice")
        self._each([s for s in self._shots(vid) if not s["audio"]], lambda s: self._voice(s, v))
        todo = [s for s in self._shots(vid) if not s["clip"]]
        done = [0]

        def make(shot):
            self._clip(shot, v["persona_id"])
            with self._lock:
                done[0] += 1
                stage(f"Filming: {done[0]} of {len(todo)} clips ready")
        if todo:
            stage(f"Filming {len(todo)} clips")
            self._each(todo, make)
        shots = self._shots(vid)
        name = self._new(v["persona_id"], "video", "mp4")
        seconds = edit.assemble(shots, media.media_dir(), v["name"], self.media.is_stub, media.media_dir() / name,
                                lambda n: stage(f"Editing shot {n} of {len(shots)}"))
        db.update("videos", vid, state="done", stage="Finished", file=name, seconds=seconds, source=self.media.name)

    def _voice(self, shot, v) -> None:
        folder = media.media_dir()
        raw, name = folder / self._new(v["persona_id"], "voice-raw", "wav"), self._new(v["persona_id"], "voice", "mp3")
        self.media.speech(shot["line"], v["avatar"]["spec"]["voice"], raw,
                          purpose=f"video:{shot['video_id']}", job=self._job(shot))
        # Small enough to send inline, and never too short for a talking clip.
        media.ffmpeg("-i", raw, "-af", "apad=whole_dur=2.2", "-ac", 1, "-b:a", "96k", folder / name)
        raw.unlink()
        db.update("shots", shot["id"], audio=name)

    def _clip(self, shot, persona_id) -> None:
        folder, name = media.media_dir(), self._new(persona_id, "clip", "mp4")
        job, purpose = self._job(shot), f"video:{shot['video_id']}"
        if shot["kind"] == "avatar":
            self.media.talk(folder / shot["frame"], folder / shot["audio"],
                            f"Speaks naturally to the camera with small head movements. {shot['motion']}",
                            folder / name, purpose=purpose, job=job)
        else:
            self.media.animate(folder / shot["frame"], f"{shot['motion']} Natural, realistic movement.",
                               media.duration(folder / shot["audio"]) + edit.PAD, folder / name, purpose=purpose, job=job)
        db.update("shots", shot["id"], clip=name)

    # Editing

    def edit_shot(self, shot: dict, line: str, frame_prompt: str, motion: str, off_limits: list[str]) -> str | None:
        """Save changes and drop only the files they affect. Returns a problem, if any."""
        new = {"line": " ".join(line.split()), "frame_prompt": frame_prompt.strip(), "motion": motion.strip()}
        limit = director.AVATAR_WORDS if shot["kind"] == "avatar" else director.SCENE_WORDS
        if not new["line"] or not new["frame_prompt"]:
            return "Every shot needs a line and a frame description."
        if len(new["line"].split()) > limit:
            return f"Keep this line to {limit} words, so it fits the shot."
        issues = director.script_issues([new], off_limits)
        if issues:
            return "This can't be used. Fix: " + "; ".join(issues) + "."
        if new["line"] != shot["line"]:
            new |= {"audio": "", "clip": "", "job": None}
        if new["frame_prompt"] != shot["frame_prompt"]:
            new |= {"frame": "", "clip": "", "job": None}
        if new["motion"] != shot["motion"]:
            new |= {"clip": "", "job": None}
        db.update("shots", shot["id"], **new)
        return None

    # Helpers

    def _shots(self, vid: int) -> list[dict]:
        return db.all("SELECT * FROM shots WHERE video_id=? ORDER BY pos", vid)

    def _job(self, shot) -> Job:
        return Job(shot["job"], lambda data: db.update("shots", shot["id"], job=data))

    @staticmethod
    def _new(persona_id: int, kind: str, ext: str) -> str:
        (media.media_dir() / f"p{persona_id}").mkdir(exist_ok=True)
        return f"p{persona_id}/{kind}-{uuid.uuid4().hex[:10]}.{ext}"

    @staticmethod
    def _each(items, work) -> None:
        """Run in parallel and let every shot finish, so one failure doesn't throw
        away clips that are already paid for."""
        if not items:
            return
        with ThreadPoolExecutor(4) as pool:
            futures = [pool.submit(work, i) for i in items]
        for f in futures:
            f.result()


def remaining_cost(shots: list[dict]) -> float:
    """List-price estimate for what this video still needs."""
    total = 0.0
    for s in shots:
        seconds = max(2.2, len(s["line"].split()) / director.WORDS_PER_SECOND)
        if not s["frame"]:
            total += media.PRICE_IMAGE
        if not s["audio"]:
            total += len(s["line"]) * media.PRICE_SPEECH_CHAR
        if not s["clip"]:
            total += (seconds * media.PRICE_TALK_SECOND if s["kind"] == "avatar"
                      else media.clip_length(seconds + edit.PAD) * media.PRICE_ANIMATE_SECOND)
    return total


def delete_files(persona_id: int) -> None:
    shutil.rmtree(media.media_dir() / f"p{persona_id}", ignore_errors=True)
