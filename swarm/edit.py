"""The cutting room: trims every shot to its voice line, adds captions and the AI
label, then joins the shots with hard cuts."""
import math
import tempfile
from pathlib import Path

from . import draw
from .media import duration, ffmpeg

PAD = 0.18   # A breath after each line, so cuts don't clip words.
FPS = 30


def chunks(line: str, longest: int = 20) -> list[str]:
    """Split a line into short captions, breaking at punctuation where it can."""
    out, now = [], ""
    for word in line.split():
        if now and (len(now) + 1 + len(word) > longest or now[-1] in ".,!?;:"):
            out.append(now)
            now = word
        else:
            now = f"{now} {word}".strip()
    return out + [now] if now else out


def timings(line: str, seconds: float) -> list[tuple[str, float, float]]:
    """Share the voice time between captions by length. Close, not word-exact."""
    parts = chunks(line)
    total, at, out = sum(len(p) + 2 for p in parts), 0.0, []
    for p in parts:
        end = at + seconds * (len(p) + 2) / total
        out.append((p, at, end))
        at = end
    return out


def cut_shot(shot: dict, clip: Path, audio: Path, label: Path, zoom: float, tmp: Path, out: Path) -> None:
    spoken = duration(audio)
    length = math.ceil((spoken + PAD) * FPS) / FPS  # Whole frames, so picture and sound end together.
    inputs, steps = ["-i", clip, "-i", audio, "-i", label], []
    w, h = round(draw.W * zoom / 2) * 2, round(draw.H * zoom / 2) * 2
    steps.append(f"[0:v]fps={FPS},scale={w}:{h}:force_original_aspect_ratio=increase,"
                 f"crop={draw.W}:{draw.H}:(iw-{draw.W})/2:(ih-{draw.H})/3,setsar=1,"
                 f"tpad=stop_mode=clone:stop_duration={length:.3f}[v0]")
    steps.append("[v0][2:v]overlay[v1]")
    last = "v1"
    for i, (text, start, end) in enumerate(timings(shot["line"], spoken)):
        png = tmp / f"cap-{shot['pos']}-{i}.png"
        draw.caption(text, png)
        inputs += ["-i", png]
        steps.append(f"[{last}][{i + 3}:v]overlay=enable='between(t,{start:.3f},{end - 0.001:.3f})'[c{i}]")
        last = f"c{i}"
    steps.append(f"[{last}]fps={FPS},format=yuv420p[v]")
    steps.append(f"[1:a]aresample=48000,aformat=channel_layouts=stereo,apad=whole_dur={length:.3f}[a]")
    ffmpeg(*inputs, "-filter_complex", ";".join(steps), "-map", "[v]", "-map", "[a]", "-t", f"{length:.3f}",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", 19, "-video_track_timescale", FPS * 512,
           # Uncompressed sound until the final mix: joining AAC parts adds a gap at every cut.
           "-c:a", "pcm_s16le", out)


def assemble(shots: list[dict], folder: Path, name: str, demo: bool, out: Path, on_shot=lambda n: None) -> float:
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        label = tmp / "label.png"
        draw.ai_label(name, demo, label)
        parts, talking = [], 0
        for n, s in enumerate(shots, 1):
            on_shot(n)
            # Punch in on every other talking shot, so cuts back to the presenter feel deliberate.
            zoom = 1.12 if s["kind"] == "avatar" and talking % 2 else 1.0
            talking += s["kind"] == "avatar"
            part = tmp / f"part-{n}.mov"
            cut_shot(s, folder / s["clip"], folder / s["audio"], label, zoom, tmp, part)
            parts.append(part)
        listing = tmp / "list.txt"
        listing.write_text("".join(f"file '{p}'\n" for p in parts))
        final = tmp / "final.mp4"
        ffmpeg("-f", "concat", "-safe", 0, "-i", listing, "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
               "-ar", 48000, "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
               "-metadata", f"comment=AI-generated video. {name} is a fictional AI persona.", final)
        # tmp may be on another disk, so copy beside the target before swapping it in.
        part = out.with_suffix(".part")
        part.write_bytes(final.read_bytes())
        part.rename(out)
    return duration(out)
