"""Web app: landing page, studio screens and exports."""
import base64
import binascii
import hmac
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import agents, avatar, checks, config, db, director, export, llm, media, stub, video
from .fleet import Fleet
from .samples import SAMPLES

HERE = Path(__file__).parent
DAY_CHOICES = (3, 7, 14, 30)

FLEET_SQL = """
SELECT p.*, r.state, r.stage, r.done, r.total, r.error,
  (SELECT COUNT(*) FROM posts WHERE persona_id=p.id) AS planned,
  (SELECT COUNT(*) FROM posts WHERE persona_id=p.id AND status!='planned') AS written,
  (SELECT COUNT(*) FROM posts WHERE persona_id=p.id AND status='ready') AS ready,
  (SELECT COUNT(*) FROM posts WHERE persona_id=p.id AND status='flagged') AS flagged,
  (SELECT COUNT(*) FROM posts WHERE persona_id=p.id AND status='approved') AS approved
FROM personas p
LEFT JOIN runs r ON r.id = (SELECT MAX(id) FROM runs WHERE persona_id=p.id)
"""
APPROVED_SQL = """SELECT posts.*, personas.name, personas.start_date FROM posts
JOIN personas ON personas.id = posts.persona_id WHERE posts.status='approved' """


def lines(text: str) -> list[str]:
    return [x.strip() for x in text.splitlines() if x.strip()]


def bench_result() -> dict | None:
    """Only a real benchmark counts. Stub runs are written to another file and
    are refused here as well."""
    path = config.RESULTS / "latest.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    return None if data.get("provider", "stub") == "stub" else data


def password_ok(header: str, password: str) -> bool:
    """HTTP Basic sign-in. Any username works; only the password counts."""
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        given = base64.b64decode(value, validate=True).partition(b":")[2]
    except (binascii.Error, ValueError):
        return False
    return hmac.compare_digest(given, password.encode())


def create_app(model: llm.LLM | None = None, provider=None) -> FastAPI:
    db.init()
    fleet = Fleet(model or llm.from_env())
    studio = video.Studio(fleet.llm, provider or media.from_env())

    @asynccontextmanager
    async def lifespan(_):
        yield
        for p in db.all("SELECT id FROM personas"):
            fleet.stop(p["id"])
        fleet.pool.shutdown(wait=False, cancel_futures=True)
        studio.pool.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title="Troupe", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.fleet, app.state.studio = fleet, studio
    app.state.spends = not (fleet.llm.is_stub and studio.media.is_stub)
    hosts = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver", *hosts])
    # Demo mode is free, so it's open to anyone. Real providers spend money, so they keep the sign-in.
    password = os.environ.get("STUDIO_PASSWORD", "") if app.state.spends else ""
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.mount("/media", StaticFiles(directory=media.media_dir()), name="media")
    pages = Jinja2Templates(directory=HERE / "templates")
    pages.env.globals.update(mask=avatar.svg, mask_color=avatar.color, ai_label=export.ai_label,
                             post_date=export.post_date, demo_mode=fleet.llm.is_stub, demo_media=studio.media.is_stub,
                             day_choices=DAY_CHOICES)

    @app.middleware("http")
    async def same_origin(request: Request, call_next):
        # Forms here can spend money, so other sites may not submit them.
        origin = request.headers.get("origin")
        if request.method == "POST" and origin and urlsplit(origin).netloc != request.headers.get("host"):
            return PlainTextResponse("Cross-site request refused.", 403)
        return await call_next(request)

    @app.middleware("http")
    async def sign_in(request: Request, call_next):
        # The landing page is public. The studio and everything it makes are not.
        public = request.url.path == "/" or request.url.path.startswith("/static/")
        if password and not public and not password_ok(request.headers.get("authorization", ""), password):
            return PlainTextResponse("Sign in to open the studio.", 401,
                                     {"WWW-Authenticate": 'Basic realm="Troupe studio", charset="UTF-8"'})
        response = await call_next(request)
        if password and not public:
            response.headers.setdefault("Cache-Control", "private, no-store")
        return response

    def page(request, template, status=200, **ctx):
        return pages.TemplateResponse(request, template, ctx, status_code=status)

    def go(url):
        return RedirectResponse(url, 303)

    def get_persona(persona_id: int) -> dict:
        p = db.one(FLEET_SQL + " WHERE p.id=?", persona_id)
        if not p:
            raise HTTPException(404, "That persona doesn't exist.")
        return p

    def is_active(p: dict) -> bool:
        return p["state"] in ("queued", "running")

    def valid_days(days: int) -> int:
        if days not in DAY_CHOICES:
            raise HTTPException(400, f"Choose one of {DAY_CHOICES} days.")
        return days

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return page(request, "error.html", exc.status_code, message=exc.detail)

    @app.exception_handler(404)
    async def not_found(request, exc):
        detail = getattr(exc, "detail", None)
        return page(request, "error.html", 404,
                    message=detail if detail and detail != "Not Found" else "There's nothing at this address.")

    # Landing

    @app.get("/")
    def landing(request: Request):
        return page(request, "landing.html", samples=SAMPLES, bench=bench_result())

    # Fleet

    @app.get("/studio")
    def fleet_page(request: Request):
        personas = db.all(FLEET_SQL + " ORDER BY p.id")
        events = db.all("""SELECT events.*, personas.name FROM events JOIN personas
                           ON personas.id=events.persona_id ORDER BY events.id DESC LIMIT 12""")
        return page(request, "fleet.html", personas=personas, events=events,
                    active=any(map(is_active, personas)), cast=stub.sample_cast(),
                    waiting=sum(p["ready"] + p["flagged"] for p in personas),
                    approved=sum(p["approved"] for p in personas))

    @app.post("/studio/cast")
    def sample_cast(days: int = Form(7)):
        valid_days(days)
        for b in stub.sample_cast():
            fleet.start(db.insert("personas", niche=b["niche"], name=b["name"], hint=b["hint"],
                                  audience_hint=b["audience"]), days)
        return go("/studio")

    @app.post("/studio/run-all")
    def run_all(days: int = Form(7)):
        valid_days(days)
        for p in db.all("SELECT id FROM personas"):
            fleet.start(p["id"], days)
        return go("/studio")

    @app.post("/studio/stop-all")
    def stop_all():
        for p in db.all("SELECT id FROM personas"):
            fleet.stop(p["id"])
        return go("/studio")

    # Personas

    @app.get("/studio/new")
    def new_page(request: Request):
        return page(request, "new.html", form={}, error="")

    @app.post("/studio/new")
    def create(request: Request, niche: str = Form(""), name: str = Form(""),
               hint: str = Form(""), audience: str = Form("")):
        form = {"niche": niche.strip()[:200], "name": name.strip()[:40],
                "hint": hint.strip()[:600], "audience": audience.strip()[:200]}
        if len(form["niche"]) < 3:
            return page(request, "new.html", 400, form=form, error="Describe the niche in a few words.")
        pid = db.insert("personas", niche=form["niche"], name=form["name"], hint=form["hint"],
                        audience_hint=form["audience"])
        fleet.start(pid, 0)
        return go(f"/studio/p/{pid}")

    @app.get("/studio/p/{pid}")
    def persona_page(request: Request, pid: int):
        # Posts first: they're saved together with the start date, so any post read here has one.
        posts = db.all("SELECT * FROM posts WHERE persona_id=? ORDER BY day", pid)
        p = get_persona(pid)
        casting = (p["avatar"] or {}).get("state") == "working"
        videos = db.all("SELECT * FROM videos WHERE persona_id=? ORDER BY id DESC", pid)
        return page(request, "persona.html", p=p, posts=posts, active=is_active(p), casting=casting,
                    base_limits=checks.BASE_LIMITS, voices=media.VOICES, videos=videos)

    @app.post("/studio/p/{pid}/run")
    def run(pid: int, days: int = Form(7)):
        get_persona(pid)
        fleet.start(pid, valid_days(days))
        return go(f"/studio/p/{pid}")

    @app.post("/studio/p/{pid}/stop")
    def stop(pid: int):
        get_persona(pid)
        fleet.stop(pid)
        return go(f"/studio/p/{pid}")

    @app.post("/studio/p/{pid}/card")
    def edit_card(pid: int, tagline: str = Form(""), audience: str = Form(""), voice: str = Form(""),
                  off_limits: str = Form(""), look: str = Form("")):
        p = get_persona(pid)
        if not p["card"] or is_active(p):
            raise HTTPException(409, "Wait for this run to finish before editing the persona.")
        if not lines(voice):
            raise HTTPException(400, "A persona needs at least one voice rule.")
        card = p["card"] | {"tagline": tagline.strip(), "audience": audience.strip(), "look": look.strip(),
                            "voice": lines(voice), "off_limits": agents.with_base_limits(lines(off_limits))}
        db.update("personas", pid, card=card)
        return go(f"/studio/p/{pid}")

    @app.post("/studio/p/{pid}/delete")
    def delete(pid: int):
        get_persona(pid)
        fleet.stop(pid)
        db.execute("DELETE FROM personas WHERE id=?", pid)
        video.delete_files(pid)
        return go("/studio")

    @app.post("/studio/p/{pid}/avatar")
    def make_avatar(pid: int, appearance: str = Form(""), wardrobe: str = Form(""), setting: str = Form(""),
                    voice: str = Form("")):
        p = get_persona(pid)
        if not p["card"]:
            raise HTTPException(409, "Wait until the persona is ready.")
        spec = None
        if appearance.strip():
            spec = {"appearance": appearance.strip(), "wardrobe": wardrobe.strip(), "setting": setting.strip(),
                    "voice": voice if voice in media.VOICES else next(iter(media.VOICES))}
        studio.cast(pid, spec)
        return go(f"/studio/p/{pid}")

    # Videos

    def get_video(vid: int) -> dict:
        v = db.one("""SELECT videos.*, personas.name, personas.card, posts.topic, posts.hook, posts.day FROM videos
                      JOIN personas ON personas.id=videos.persona_id JOIN posts ON posts.id=videos.post_id
                      WHERE videos.id=?""", vid)
        if not v:
            raise HTTPException(404, "That video doesn't exist.")
        v["shots"] = db.all("SELECT * FROM shots WHERE video_id=? ORDER BY pos", vid)
        v["cost"] = db.one("SELECT COALESCE(SUM(cost_usd),0) AS c FROM media_calls WHERE purpose=?", f"video:{vid}")["c"]
        v["active"] = v["state"] in ("drafting", "rendering")
        return v

    def render_video(request, vid, status=200, error=""):
        v = get_video(vid)
        return page(request, "video.html", status, v=v, error=error, left=video.remaining_cost(v["shots"]),
                    limits={"avatar": director.AVATAR_WORDS, "scene": director.SCENE_WORDS})

    @app.get("/studio/videos")
    def videos_page(request: Request):
        rows = db.all("SELECT id FROM videos ORDER BY id DESC")
        rows = [get_video(r["id"]) for r in rows]
        return page(request, "videos.html", videos=rows, active=any(v["active"] for v in rows))

    @app.post("/studio/post/{post_id}/video")
    def make_video(post_id: int):
        post = get_post(post_id)
        card = get_persona(post["persona_id"])["card"]
        if checks.safety_issues(post, card["off_limits"]):
            raise HTTPException(409, "Fix this post's safety issues before making a video from it.")
        return go(f"/studio/video/{studio.start(post)}")

    @app.get("/studio/video/{vid}")
    def video_page(request: Request, vid: int):
        return render_video(request, vid)

    @app.post("/studio/video/{vid}/{action}")
    def video_action(vid: int, action: str):
        v = get_video(vid)
        if action == "render":
            if not all(s["frame"] for s in v["shots"]):
                raise HTTPException(409, "Redraw the missing frames first.")
            studio.render(vid)
        elif action == "redraw":
            studio.redraw(vid)
        elif action == "retry":
            studio.retry(vid)
        elif action == "delete":
            if v["active"]:
                raise HTTPException(409, "Wait for this step to finish before deleting the video.")
            db.execute("DELETE FROM videos WHERE id=?", vid)
            for name in filter(None, [v["file"]] + [s[k] for s in v["shots"] for k in ("frame", "audio", "clip")]):
                (media.media_dir() / name).unlink(missing_ok=True)
            return go("/studio/videos")
        else:
            raise HTTPException(404, "Unknown action.")
        return go(f"/studio/video/{vid}")

    @app.post("/studio/shot/{shot_id}")
    def save_shot(request: Request, shot_id: int, line: str = Form(""), frame_prompt: str = Form(""),
                  motion: str = Form(""), action: str = Form("save")):
        shot = db.one("SELECT * FROM shots WHERE id=?", shot_id)
        if not shot:
            raise HTTPException(404, "That shot doesn't exist.")
        v = get_video(shot["video_id"])
        if v["state"] != "review":
            raise HTTPException(409, "Shots can be changed while the frames are waiting for your check.")
        error = studio.edit_shot(shot, line, frame_prompt, motion, v["card"]["off_limits"])
        if error:
            return render_video(request, v["id"], 400, f"Shot {shot['pos'] + 1}: {error}")
        if action == "redraw":
            db.update("shots", shot_id, frame="", clip="", job=None)
            studio.redraw(v["id"])
        return go(f"/studio/video/{v['id']}#shot-{shot['pos'] + 1}")

    # Review

    def get_post(post_id: int) -> dict:
        post = db.one("SELECT * FROM posts WHERE id=?", post_id)
        if not post or post["status"] == "planned":
            raise HTTPException(404, "That post hasn't been written yet.")
        return post

    def next_waiting(after: dict | None = None) -> str:
        waiting = db.all("SELECT id, persona_id, day FROM posts WHERE status IN ('ready','flagged') "
                         "ORDER BY persona_id, day")
        if not waiting:
            return "/studio"
        if after:
            here = (after["persona_id"], after["day"])
            later = [w for w in waiting if (w["persona_id"], w["day"]) > here]
            waiting = later or waiting
        return f"/studio/post/{waiting[0]['id']}"

    @app.get("/studio/review")
    def review():
        return go(next_waiting())

    def render_post(request, post, status=200, error=""):
        around = db.all("SELECT id, day FROM posts WHERE persona_id=? AND status!='planned' ORDER BY day",
                        post["persona_id"])
        i = next(n for n, x in enumerate(around) if x["id"] == post["id"])
        left = db.one("SELECT COUNT(*) AS n FROM posts WHERE status IN ('ready','flagged')")["n"]
        clip = db.one("SELECT id, state FROM videos WHERE post_id=? ORDER BY id DESC", post["id"])
        return page(request, "post.html", status, clip=clip, post=post, p=get_persona(post["persona_id"]), error=error,
                    left=left, prev=around[i - 1] if i else None,
                    next=around[i + 1] if i + 1 < len(around) else None)

    @app.get("/studio/post/{post_id}")
    def post_page(request: Request, post_id: int):
        return render_post(request, get_post(post_id))

    @app.post("/studio/post/{post_id}")
    def save_post(request: Request, post_id: int, action: str = Form(...), hook: str = Form(""),
                  caption: str = Form(""), hashtags: str = Form(""), image_prompt: str = Form("")):
        post = get_post(post_id)
        if action == "reopen":
            db.update("posts", post_id, status="flagged" if post["issues"] else "ready")
            return go(f"/studio/post/{post_id}")
        if action not in ("save", "approve"):
            raise HTTPException(400, "Unknown action.")
        new = {"hook": hook.strip(), "caption": caption.replace("\r\n", "\n").strip(),
               "hashtags": agents.clean_tags(hashtags.split()), "image_prompt": image_prompt.strip()}
        changed = any(post[k] != v for k, v in new.items())
        card = db.one("SELECT card FROM personas WHERE id=?", post["persona_id"])["card"]
        safety = checks.safety_issues(new, card["off_limits"])
        if changed:
            history = db.all("SELECT day, hook, caption FROM posts WHERE persona_id=? AND day<? "
                             "AND status!='planned'", post["persona_id"], post["day"])
            repeat = checks.repetition_issue(new, history)
            new |= {"issues": safety + ([repeat] if repeat else []), "edited": 1}
        error = ""
        if not new["hook"] or not new["caption"]:
            error = "A post needs a hook and a caption."
        elif action == "approve" and safety:
            error = "This can't be approved yet. Fix: " + "; ".join(safety) + "."
        if error:
            return render_post(request, post | new, 400, error)
        issues = new.get("issues", post["issues"])
        status = "approved" if action == "approve" else ("flagged" if issues else "ready")
        if action == "save" and not changed:
            status = post["status"]
        db.update("posts", post_id, status=status, **new)
        return go(next_waiting(post) if action == "approve" else f"/studio/post/{post_id}")

    # Costs and exports

    @app.get("/studio/costs")
    def costs(request: Request):
        rows = db.all("""SELECT provider, model, purpose, role, COUNT(*) AS calls, SUM(tokens_in) AS tokens_in,
                         SUM(tokens_out) AS tokens_out, SUM(cost_usd) AS cost, AVG(seconds) AS seconds
                         FROM llm_calls GROUP BY provider, model, purpose, role ORDER BY provider, purpose, cost DESC""")
        review = db.one("""SELECT COUNT(*) AS approved, COALESCE(SUM(edited=0),0) AS untouched
                           FROM posts WHERE status='approved' AND source!='stub'""")
        shots = db.all("""SELECT provider, model, role, COUNT(*) AS calls, SUM(cost_usd) AS cost FROM media_calls
                          GROUP BY provider, model, role ORDER BY provider, cost DESC""")
        made = db.one("""SELECT COUNT(*) AS n, AVG(seconds) AS seconds, AVG((SELECT SUM(cost_usd) FROM media_calls
                         WHERE purpose='video:' || videos.id)) AS cost FROM videos WHERE state='done' AND source!='stub'""")
        return page(request, "costs.html", rows=rows, total=llm.total_spend(), budget=fleet.llm.budget, review=review,
                    shots=shots, made=made, media_total=media.spend(), media_budget=studio.media.budget)

    def download(rows, kind, name):
        if kind not in ("csv", "md"):
            raise HTTPException(404, "Exports come as csv or md.")
        if not rows:
            raise HTTPException(404, "Nothing is approved yet. Approve a post, then export.")
        # The BOM makes Excel read the file as UTF-8.
        body, media = (("\ufeff" + export.to_csv(rows), "text/csv") if kind == "csv"
                       else (export.to_markdown(rows), "text/markdown"))
        return Response(body, media_type=f"{media}; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}.{kind}"'})

    @app.get("/studio/export.{kind}")
    def export_all(kind: str):
        return download(db.all(APPROVED_SQL + "ORDER BY posts.day, personas.id"), kind, "troupe-approved")

    @app.get("/studio/p/{pid}/export.{kind}")
    def export_one(pid: int, kind: str):
        get_persona(pid)
        return download(db.all(APPROVED_SQL + "AND personas.id=? ORDER BY posts.day", pid), kind,
                        f"troupe-persona-{pid}")

    return app
