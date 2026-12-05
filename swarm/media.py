"""Images, voice and video behind one interface, with its own spending cap.

`FalMedia` runs Nano Banana 2, Kokoro and Kling through fal.ai's queue API.
`StubMedia` draws placeholders locally, so the full edit can be tried for free.

A job's URLs are saved as soon as fal accepts it. If the app restarts during a
render, the job is picked up again instead of being paid for twice.
"""
import base64
import mimetypes
import os
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import nullcontext
from pathlib import Path

from . import config, db

# fal.ai list prices in US dollars, read from each model's page in December 2026.
IMAGE, IMAGE_EDIT = "fal-ai/nano-banana-2", "fal-ai/nano-banana-2/edit"
SPEECH = "fal-ai/kokoro/american-english"
TALK = "fal-ai/kling-video/ai-avatar/v2/standard"
ANIMATE = "fal-ai/kling-video/v2.6/pro/image-to-video"
PRICE_IMAGE, PRICE_SPEECH_CHAR = 0.08, 0.02 / 1000
PRICE_TALK_SECOND, PRICE_ANIMATE_SECOND = 0.0562, 0.07

VOICES = {"af_heart": "Warm, higher", "af_bella": "Bright, higher", "af_nicole": "Soft, higher",
          "af_sarah": "Clear, higher", "am_michael": "Warm, lower", "am_fenrir": "Bold, lower",
          "am_puck": "Lively, lower", "am_onyx": "Deep, lower"}
QUEUE = "https://queue.fal.run/"


class MediaError(Exception):
    """A media step failed in a way the user can act on."""


def clip_length(seconds: float) -> int:
    """Kling 2.6 sells 5 and 10 second clips. The edit trims the rest."""
    return 5 if seconds <= 5 else 10


def media_dir() -> Path:
    path = Path(config.db_path()).parent / "media"
    path.mkdir(parents=True, exist_ok=True)
    return path


_one_at_a_time = threading.Lock()


def ffmpeg(*args) -> None:
    cmd, threads = [], os.environ.get("FFMPEG_THREADS")
    for i, arg in enumerate(map(str, args)):
        # Every decoder and the encoder get their own threads, and each thread holds
        # full frames in memory. Small servers need a limit.
        if threads and (arg == "-i" or i == len(args) - 1):
            cmd += ["-threads", threads]
        cmd.append(arg)
    if threads:
        cmd = ["-filter_complex_threads", threads, "-filter_threads", threads] + cmd
    with _one_at_a_time if threads else nullcontext():
        run = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *cmd],
                             capture_output=True, text=True)
    if run.returncode:
        raise MediaError(f"ffmpeg failed: {run.stderr.strip()[-300:]}")


def require_ffmpeg() -> None:
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        raise MediaError("Video needs ffmpeg. Install it with `brew install ffmpeg`, then try again.")


def duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                          str(path)], capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        raise MediaError(f"{path.name} isn't a readable media file.") from None


def spend() -> float:
    return db.one("SELECT COALESCE(SUM(cost_usd),0) AS c FROM media_calls")["c"]


class Job:
    """Where a running request is remembered. Plain by default; the studio passes
    one that saves to the database."""

    def __init__(self, data: dict | None = None, save=lambda data: None):
        self.data, self._save = data, save

    def set(self, data: dict | None) -> None:
        self.data = data
        self._save(data)


class FalMedia:
    name, is_stub = "fal", False

    def __init__(self, key: str, budget: float, client=None, poll: float = 3, timeout: float = 1200):
        import httpx
        self.httpx, self.budget, self.poll, self.timeout = httpx, budget, poll, timeout
        self.client = client or httpx.Client(timeout=120, follow_redirects=True)
        self.auth = {"Authorization": f"Key {key}"}
        self._lock = threading.Lock()

    # The four things the studio needs

    def image(self, prompt: str, refs: list[Path], out: Path, *, purpose: str, job: Job) -> None:
        body = {"prompt": prompt, "aspect_ratio": "9:16", "resolution": "1K", "output_format": "jpeg",
                "num_images": 1, "safety_tolerance": "2"}
        if refs:
            body["image_urls"] = [data_uri(r) for r in refs]
        result = self._run(IMAGE_EDIT if refs else IMAGE, body, PRICE_IMAGE, purpose, "frame", job)
        self._save(result["images"][0]["url"], out)

    def speech(self, text: str, voice: str, out: Path, *, purpose: str, job: Job) -> None:
        result = self._run(SPEECH, {"prompt": text, "voice": voice}, len(text) * PRICE_SPEECH_CHAR,
                           purpose, "voice", job)
        self._save(result["audio"]["url"], out)

    def talk(self, image: Path, audio: Path, prompt: str, out: Path, *, purpose: str, job: Job) -> None:
        result = self._run(TALK, {"image_url": data_uri(image), "audio_url": data_uri(audio), "prompt": prompt},
                           duration(audio) * PRICE_TALK_SECOND, purpose, "talking clip", job)
        self._save(result["video"]["url"], out)

    def animate(self, image: Path, prompt: str, seconds: float, out: Path, *, purpose: str, job: Job) -> None:
        length = clip_length(seconds)
        result = self._run(ANIMATE, {"start_image_url": data_uri(image), "prompt": prompt, "duration": str(length),
                                     "generate_audio": False}, length * PRICE_ANIMATE_SECOND,
                           purpose, "scene clip", job)
        self._save(result["video"]["url"], out)

    # Queue plumbing

    def _run(self, endpoint: str, body: dict, cost: float, purpose: str, role: str, job: Job) -> dict:
        if not job.data:
            job.set(self._submit(endpoint, body, cost, purpose, role))
        deadline = time.monotonic() + self.timeout
        while True:
            status = self._get(job.data["status_url"])
            if status.get("status") == "COMPLETED":
                break
            if time.monotonic() > deadline:
                # The job is kept, so "Try again" goes back to waiting for it.
                raise MediaError(f"The {role} is taking too long. Try again to keep waiting for it.")
            time.sleep(self.poll)
        url = job.data["response_url"]
        if status.get("error"):
            job.set(None)
            raise MediaError(f"The {role} failed: {str(status['error'])[:200]}")
        try:
            result = self._get(url)
        except Rejected:
            job.set(None)  # This result will never be good, so let a retry start over.
            raise
        job.set(None)
        return result

    def _submit(self, endpoint, body, cost, purpose, role) -> dict:
        with self._lock:  # Check and charge together, so parallel shots can't slip past the cap.
            if spend() + cost > self.budget:
                raise MediaError(f"Stopped before going over the ${self.budget:.2f} media cap. "
                                 f"${spend():.2f} is spent. Raise MEDIA_BUDGET_USD to continue.")
            # Counted even if the job later fails, so the cap errs on the safe side.
            row = db.insert("media_calls", provider=self.name, model=endpoint, role=role, purpose=purpose, cost_usd=cost)
        try:
            data = self._check(self.client.post(QUEUE + endpoint, json=body, headers=self.auth))
            urls = {k: data[k] for k in ("status_url", "response_url")}
            if not all(u.startswith(QUEUE) for u in urls.values()):
                raise MediaError("fal.ai returned an unexpected job address.")
            return urls
        except Rejected:
            db.execute("DELETE FROM media_calls WHERE id=?", row)  # Never accepted, so never billed.
            raise
        except self.httpx.HTTPError as e:
            raise MediaError("Lost the connection to fal.ai while sending a job. Try again.") from e

    def _get(self, url: str) -> dict:
        for attempt in range(5):  # Asking again is free, so ride out brief failures.
            try:
                r = self.client.get(url, headers=self.auth)
                if r.status_code < 500:
                    return self._check(r)
            except self.httpx.TransportError:
                pass
            time.sleep(min(self.poll, 2 ** attempt))
        raise MediaError("Lost contact with fal.ai. Try again to pick up where it stopped.")

    @staticmethod
    def _check(r) -> dict:
        if r.status_code in (401, 403):
            raise Rejected("fal.ai refused the key. Check FAL_KEY and your fal.ai balance.")
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", "")
                if isinstance(detail, list):
                    detail = "; ".join(str(d.get("msg", d)) for d in detail)
            except ValueError:
                detail = r.text
            raise Rejected(f"fal.ai rejected the request ({r.status_code}): {str(detail)[:200]}")
        return r.json()

    def _save(self, url: str, out: Path) -> None:
        if not url.startswith("https://"):
            raise MediaError("fal.ai returned an unexpected file address.")
        try:
            r = self.client.get(url)  # Public file link: the key isn't sent.
            r.raise_for_status()
        except self.httpx.HTTPError as e:
            raise MediaError("Couldn't download a finished file from fal.ai.") from e
        part = out.with_suffix(out.suffix + ".part")
        part.write_bytes(r.content)
        part.rename(out)


class Rejected(MediaError):
    """fal.ai answered and said no."""


def data_uri(path: Path) -> str:
    """Sent inline because fal's file links expire, and a portrait may be reused
    weeks later."""
    kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return f"data:{kind};base64,{base64.b64encode(path.read_bytes()).decode()}"


class StubMedia:
    """Local placeholders. Free, and labelled as demo media on the picture itself."""
    name, is_stub, budget = "stub", True, None

    def image(self, prompt, refs, out, *, purpose, job):
        from . import draw
        self._log("frame", purpose)
        draw.demo_frame(prompt, out, person=bool(refs) or "portrait" in prompt.lower()[:40])

    def speech(self, text, voice, out, *, purpose, job):
        self._log("voice", purpose)
        with tempfile.TemporaryDirectory() as tmp:
            mac = shutil.which("say")
            raw = Path(tmp) / ("speech.aiff" if mac else "speech.wav")
            command = ["say", "-o", str(raw), "--", text] if mac else ["espeak-ng", "-s", "155", "-w", str(raw), "--", text]
            spoken = shutil.which(command[0]) and not os.environ.get("STUB_SILENT") and subprocess.run(
                command, capture_output=True).returncode == 0
            if spoken:
                ffmpeg("-i", raw, "-ar", "44100", "-ac", "1", out)
            else:
                ffmpeg("-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", max(1.5, len(text.split()) / 2.6), out)

    def talk(self, image, audio, prompt, out, *, purpose, job):
        from . import draw
        self._log("talking clip", purpose)
        with tempfile.TemporaryDirectory() as tmp:
            mouth = Path(tmp) / "open.png"
            draw.open_mouth(image, mouth)
            ffmpeg("-loop", 1, "-i", image, "-loop", 1, "-i", mouth, "-filter_complex",
                   "[0][1]overlay=enable='gt(mod(t,0.28),0.14)',format=yuv420p", "-t", duration(audio), "-r", 30, out)

    def animate(self, image, prompt, seconds, out, *, purpose, job):
        self._log("scene clip", purpose)
        frames = clip_length(seconds) * 30
        ffmpeg("-i", image, "-vf", f"scale=1440:-2,zoompan=z='1+0.16*on/{frames}':x='(iw-iw/zoom)/2':"
               f"y='(ih-ih/zoom)/2':d={frames}:s=720x1280:fps=30,format=yuv420p", out)

    def _log(self, role, purpose):
        db.insert("media_calls", provider="stub", model="stub", role=role, purpose=purpose, cost_usd=0)


def from_env():
    """Like the text model, paid media is opt-in and needs a cap."""
    name = os.environ.get("MEDIA_PROVIDER", "stub").strip().lower()
    if name == "stub":
        return StubMedia()
    if name != "fal":
        raise MediaError(f"Unknown MEDIA_PROVIDER '{name}'. Use stub or fal.")
    key, budget = os.environ.get("FAL_KEY", "").strip(), config.number("MEDIA_BUDGET_USD")
    if not key:
        raise MediaError("MEDIA_PROVIDER=fal needs FAL_KEY.")
    if not budget or budget <= 0:
        raise MediaError("Set MEDIA_BUDGET_USD before using fal.ai.")
    return FalMedia(key, budget)
