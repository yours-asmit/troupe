# Troupe

Create a fleet of AI influencer personas, plan their content and turn posts into realistic talking videos. You name a niche. Agents invent the persona, plan 30 days, write the posts, cast an on-camera presenter and direct the video. You check the posts and frames, then download a finished vertical MP4.

## Run it

```bash
./run.sh
```

This needs Python 3.12 or newer, and ffmpeg for video (`brew install ffmpeg`). The first run creates a virtual environment and installs the dependencies, then the app opens at http://127.0.0.1:8200. It starts in **demo mode**: posts are filled-in templates and videos use drawn placeholders, with no AI model behind either. The app labels them that way.

## Use a real model

Copy `.env.example` to `.env` (git-ignored), then set a provider and a spending cap:

```
LLM_PROVIDER=anthropic
LLM_BUDGET_USD=5
```

For Claude, sign in with `ant auth login` or set `ANTHROPIC_API_KEY`. For an OpenAI-compatible endpoint, use `LLM_PROVIDER=openai` with the key, model and prices described in `.env.example`.

No paid call is made without a cap. Before each call the app holds back the most that call could cost, and stops if that would pass the cap. The cap covers the app and the benchmark together, for as long as `data/swarm.db` exists.

## Make realistic videos

Video runs through [fal.ai](https://fal.ai), so one key covers images, voice and Kling. Add this to `.env`:

```
MEDIA_PROVIDER=fal
FAL_KEY=your-key
MEDIA_BUDGET_USD=10
```

| Step | Model | List price, December 2026 |
|---|---|---|
| Portrait and frames | Nano Banana 2 | $0.08 per image |
| Voice | Kokoro | $0.02 per 1,000 characters |
| Talking shots | Kling AI Avatar v2 Standard | $0.0562 per second |
| Cutaway shots | Kling 2.6 Pro image-to-video | $0.07 per second, in 5 or 10 second clips |
| Cuts, captions, AI label | ffmpeg on your computer | Free |

The app stops after the frames so you can fix them while they're cheap, and shows an estimate before the Kling step. The media cap is separate from the writing cap. If a step fails or the app restarts, "Try again" keeps every finished shot and picks up jobs that fal.ai had already accepted.

## Put it online

The `Dockerfile` runs the app on any host that takes containers. Video editing needs the most memory: one ffmpeg job peaked at about 715 MB in a local test, or 346 MB with `FFMPEG_THREADS=1`, which also runs jobs one at a time. Set these on the host, never in a file you commit:

| Variable | Value |
|---|---|
| `STUDIO_PASSWORD` | 12 characters or more. Needed with real AI providers: the app won't start on a public address without it. Ignored in demo mode. |
| `ALLOWED_HOSTS` | Your public domain, such as `troupe.example.com` |
| `SWARM_DB` | A path on a persistent disk, such as `/data/swarm.db`. Videos are kept beside it. Without a disk, a restart erases everything. |
| `LLM_PROVIDER`, `MEDIA_PROVIDER` | `stub` for the free demo, or the real settings above |

In demo mode there's no sign-in: anyone with the link can use the studio, and see, change or delete what's in it. With real providers only the landing page is public, and everything else asks for the password (any username). Run one copy only, since jobs and the database live in that process.

## How it works

```
niche ─> persona ─> planner ─> writer ─> critic ─> your review ─> CSV / Markdown
                                 ^          │
                                 └──────────┘  at most two rewrites, then flagged

post ─> casting ─> director ─> frames ─> your check ─> voice ─> Kling clips ─> edit ─> MP4
        (once per persona)
```

| File | What it does |
|---|---|
| `swarm/agents.py` | The four agents: one prompt, one schema and one function each, plus the rewrite loop |
| `swarm/checks.py` | Safety and repetition rules in code, run before the critic and again on your edits |
| `swarm/fleet.py` | Runs up to five personas in parallel, with stop and resume |
| `swarm/llm.py` | One provider interface: structured output, cost ledger, spending cap |
| `swarm/director.py` | The casting and director agents, and the rules a storyboard must pass |
| `swarm/media.py` | fal.ai jobs, the media cap and the demo placeholders |
| `swarm/video.py` | Runs videos in the background, with review, retry and resume |
| `swarm/edit.py` | Cuts, punch-ins, captions, AI label and loudness |
| `swarm/stub.py` | Demo mode text |
| `swarm/app.py` | FastAPI routes and pages |
| `swarm/bench.py` | The benchmark |

Design choices worth knowing:

- **Code checks come before the model critic.** A draft that repeats an earlier post or breaks a safety rule is sent back without paying for a critic call, and the critic can't overrule it.
- **Drafts that fail three times are flagged, not hidden.** You see every draft and the reason it was sent back.
- **The AI label is added at export, in code.** It doesn't depend on a model remembering it.

## Safety

Personas are fictional, labelled as AI on every screen and in every export, and blocked from claiming to be human, to hold credentials or to have lived an experience. Clinical and crisis topics can't be approved. These rules are keyword patterns: they catch common phrasings, not every one, so the human review step matters. Nothing is ever posted for you.

Presenters are invented adults. You can't upload a photo, and every portrait prompt tells the model not to resemble a real person. An image model can still produce a lookalike by chance, so check the portrait before using it. Every video carries a visible AI label for its full length.

## Benchmark

```bash
./bench.sh
```

It compares the agent pipeline with one large prompt that gets the same five briefs. Both write 50 posts on the same ten everyday topics and are told to leave their niche out. Names are hidden, then a judge matches each post to a persona using only the original voice notes. Guessing at random scores 20%.

It asks before spending. `./bench.sh --topics 2` runs a cheap pilot and `./bench.sh --stub` checks the plumbing for free.

**Results: pending.** No real model has been run yet. After a full run, the numbers are saved to `results/latest.json` and appear on the landing page.

Limits to keep in mind when reading the results:

- The judge is the same model that wrote the posts, so it may share the writer's blind spots.
- The critic rejects similar posts, so "similarity to nearest post" favours the pipeline by design. Repeated four-word phrases aren't checked by the critic's code rules and are the fairer measure.
- The planner isn't tested, because the topics are fixed.
- With 50 posts per side, small differences can be noise. The output includes a 95% range and a paired p-value.

## Tests

```bash
.venv/bin/python -m pytest
```
