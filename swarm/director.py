"""Two more agents: casting (who is on camera) and the director (which shots)."""
from typing import Literal

from pydantic import BaseModel

from . import checks, media
from .agents import HOUSE_RULES, MAX_REWRITES, describe
from .llm import LLMError

MIN_SHOTS, MAX_SHOTS = 4, 8
WORDS_PER_SECOND = 2.6
AVATAR_WORDS, SCENE_WORDS = 28, 12   # A 12-word line fits a 5-second Kling clip.

# Appended in code to every picture of the persona.
FICTIONAL = ("This is an invented adult, at least 25 years old, who does not resemble any celebrity, public figure "
             "or other real person. Ordinary everyday clothing. No text, logos or watermarks.")
REALISM = ("Photorealistic vertical phone footage, natural skin texture, natural window or daylight, "
           "believable everyday setting.")


class Casting(BaseModel):
    appearance: str
    wardrobe: str
    setting: str
    voice: Literal["af_heart", "af_bella", "af_nicole", "af_sarah", "am_michael", "am_fenrir", "am_puck", "am_onyx"]


class Shot(BaseModel):
    kind: Literal["avatar", "scene"]
    line: str
    frame_prompt: str
    motion: str
    shows_persona: bool


class Storyboard(BaseModel):
    shots: list[Shot]


def cast(llm, card: dict) -> dict:
    voices = "\n".join(f"- {k}: {v}" for k, v in media.VOICES.items())
    system = f"""You cast the on-camera presenter for an AI influencer persona.
{HOUSE_RULES}

Invent a fictional adult who suits the persona. Describe them so an image model draws the same person
every time: age (25 or older), build, face shape, skin tone, hair, and two memorable details such as
glasses or freckles. Avoid stereotypes. Never name or hint at a real person, even if the persona's name
or niche suggests one. appearance, wardrobe and setting are one sentence each. The setting is a
believable place to film. Pick the voice that suits the persona:
{voices}"""
    data, _ = llm.complete("casting", system, describe(card), Casting, purpose="video", ctx={"card": card})
    return data.model_dump()


def portrait_prompt(spec: dict) -> str:
    return (f"Portrait, waist up, facing the camera, relaxed, mouth closed. {spec['appearance']} {spec['wardrobe']} "
            f"Setting: {spec['setting']} {REALISM} {FICTIONAL}")


def frame_prompt(shot: dict, spec: dict) -> str:
    if shot["kind"] == "avatar":
        return ("The same person as the reference image, with an identical face, hair and clothes, framed chest up, "
                f"looking into the camera with the mouth closed. {REALISM} {FICTIONAL} Scene: {shot['frame_prompt']}")
    if shot["shows_persona"]:
        return (f"The same person as the reference image, with an identical face and hair. {REALISM} {FICTIONAL} "
                f"Scene: {shot['frame_prompt']}")
    return f"{REALISM} No recognisable people, text, logos or watermarks. Scene: {shot['frame_prompt']}"


def problems(shots: list[dict], off_limits: list[str] = ()) -> list[str]:
    found = []
    if not MIN_SHOTS <= len(shots) <= MAX_SHOTS:
        found.append(f"Use {MIN_SHOTS} to {MAX_SHOTS} shots, not {len(shots)}.")
    if shots and (shots[0]["kind"] != "avatar" or shots[-1]["kind"] != "avatar"):
        found.append("Open and close on an avatar shot.")
    if not any(s["kind"] == "scene" for s in shots):
        found.append("Add at least one scene shot to cut to.")
    for i, s in enumerate(shots, 1):
        limit = AVATAR_WORDS if s["kind"] == "avatar" else SCENE_WORDS
        n = len(s["line"].split())
        if not n:
            found.append(f"Shot {i} has no line.")
        elif n > limit:
            found.append(f"Shot {i} has {n} words. The limit for {s['kind']} shots is {limit}.")
    return found + [f"{issue} (in the script)." for issue in script_issues(shots, off_limits)]


def script_issues(shots, off_limits=()) -> list[str]:
    text = " ".join(f"{s['line']} {s['frame_prompt']} {s['motion']}" for s in shots)
    return checks.safety_issues({"hook": "", "caption": text}, off_limits)


def storyboard(llm, card: dict, post: dict, spec: dict) -> list[dict]:
    system = f"""You direct 20 to 35 second vertical videos for the AI persona below, from a written post.
{HOUSE_RULES}

Use {MIN_SHOTS} to {MAX_SHOTS} shots of two kinds. "avatar": the presenter talks to the camera. "scene": a cutaway
that illustrates the line while the voice carries on. Open with an avatar shot that says the hook in
the first three seconds, close on an avatar shot, and cut to scenes often in between.

line: the spoken words, in the persona's voice. No hashtags, emoji or stage directions. At most
{AVATAR_WORDS} words for avatar shots and {SCENE_WORDS} for scene shots.
frame_prompt: the still that starts the shot: subject, place, camera distance, light. Scenes must show
something specific to the line, never a generic stock image. No on-screen text or brands.
motion: one simple movement for the shot, such as a slow push in or steam rising.
shows_persona: true for avatar shots, and for scenes where the presenter appears.

{describe(card)}
Presenter: {spec['appearance']} {spec['wardrobe']}
Usual setting: {spec['setting']}"""
    prompt = f"Topic: {post['topic']}\nHook: {post['hook']}\nCaption: {post['caption']}\nGoal: {post['goal']}"
    ask = prompt
    for _ in range(MAX_REWRITES + 1):
        data, _ = llm.complete("director", system, ask, Storyboard, purpose="video",
                               ctx={"post": post, "spec": spec}, max_tokens=8000)
        shots = [s.model_dump() | {"shows_persona": s.shows_persona or s.kind == "avatar"} for s in data.shots]
        wrong = problems(shots, card["off_limits"])
        if not wrong:
            return shots
        ask = f"{prompt}\n\nYour last storyboard was sent back:\n{data.model_dump_json()}\nFix:\n" + "\n".join(wrong)
    raise LLMError("The director couldn't write a script that passes the checks. Last problem: " + wrong[0])
