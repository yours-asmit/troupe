"""Four agents against one big prompt, on the same five briefs and ten topics.

    ./bench.sh            full run on the provider in .env (asks before spending)
    ./bench.sh --topics 2 cheap pilot, saved as results/pilot.json
    ./bench.sh --stub     checks the plumbing for free; its numbers mean nothing
"""
import argparse
import json
import math
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Literal

from pydantic import BaseModel

from . import agents, checks, config, db, llm, stub

# Everyday topics that belong to nobody's niche.
TOPICS = ["rain", "Monday mornings", "saying no", "waiting in a queue", "starting over",
          "borrowing something", "a very small win", "changing your mind", "being early", "the last day of a holiday"]
LABELS = ["A", "B", "C", "D", "E"]


class Single(BaseModel):
    posts: list[agents.Draft]


class Guess(BaseModel):
    choice: Literal["A", "B", "C", "D", "E"]


def framed(topic: str) -> str:
    # Both arms get this exact wording, so topic and niche don't give the author away.
    return f"{topic} (write about this everyday topic itself and leave your niche out of it)"


def single_arm(model, brief) -> tuple[list[dict], float]:
    """The baseline: one well-written prompt that asks for everything at once."""
    system = f"""You write social posts as an AI influencer persona.
{agents.HOUSE_RULES}

Stay in one distinctive voice, and make every post different from the others.
hook: the first line, under 12 words. caption: 40 to 90 words, not repeating the hook.
hashtags: 3 to 5, each starting with #. image_prompt: one sentence, no real people or brands."""
    prompt = (f"<brief>\nNiche: {brief['niche']}\nName: {brief['name']}\nVoice notes: {brief['hint']}\n"
              f"Audience: {brief['audience']}\n</brief>\n\nWrite one post for each topic, in this order:\n" +
              "\n".join(f"{i}. {framed(t)}" for i, t in enumerate(brief["topics"], 1)))
    data, cost = model.complete("single", system, prompt, Single, purpose="bench", max_tokens=12000,
                                ctx={"brief": brief, "topics": brief["topics"]})
    if len(data.posts) < len(brief["topics"]):
        raise llm.LLMError(f"The single prompt returned {len(data.posts)} of {len(brief['topics'])} posts.")
    return [p.model_dump() for p in data.posts[:len(brief["topics"])]], cost


def pipeline_arm(model, brief) -> tuple[list[dict], float]:
    """Persona, writer and critic. The planner sits out because topics are fixed."""
    card, total = agents.create_persona(model, brief["niche"], brief["hint"], brief["audience"],
                                        brief["name"], purpose="bench")
    posts = []
    for i, topic in enumerate(brief["topics"], 1):
        entry = {"day": i, "pillar": "Everyday life", "format": "Photo", "topic": framed(topic), "goal": "comment"}
        post, cost = agents.produce_post(model, card, entry, posts, purpose="bench")
        total += cost
        posts.append(post | {"day": i})  # Flagged posts count too; dropping them would flatter this arm.
    return posts, total


def scrub(text: str, names: list[str]) -> str:
    return re.sub(r"\b(" + "|".join(map(re.escape, names)) + r")\b", "[name]", text, flags=re.I)


def judge(model, post, author, briefs, rng) -> tuple[bool, float]:
    """Guess the author from the original voice notes, never the expanded card."""
    order = rng.sample(range(len(briefs)), len(briefs))
    labels = LABELS[:len(briefs)]
    options = "\n".join(f"{label}: {briefs[i]['hint']}" for label, i in zip(labels, order))
    text = scrub(checks.text_of(post), [b["name"] for b in briefs])
    data, cost = model.complete(
        "judge", "You match a social post to the writer whose voice notes fit it best. Judge how it is "
                 "written, not what it is about. Always choose one.",
        f"Voice notes:\n{options}\n\nPost:\n{text}", Guess, purpose="judge", max_tokens=3000,
        ctx={"labels": labels, "text": text})
    return order[labels.index(data.choice)] == author, cost


def grams(text: str, n: int = 4) -> set:
    w = checks.words(text)
    return {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}


def repetition(by_persona: list[list[dict]]) -> tuple[float, float]:
    """Share of posts that reuse a four-word phrase from another post by the same
    persona, and the mean similarity of each post to its nearest neighbour."""
    reused, nearest = [], []
    for posts in by_persona:
        texts = [checks.text_of(p) for p in posts]
        sets = [grams(t) for t in texts]
        for i in range(len(texts)):
            others = [j for j in range(len(texts)) if j != i]
            reused.append(any(sets[i] & sets[j] for j in others))
            nearest.append(max((checks.similarity(texts[i], texts[j]) for j in others), default=0))
    return sum(reused) / len(reused), sum(nearest) / len(nearest)


def wilson(hits: int, n: int, z: float = 1.96) -> list[float]:
    p, d = hits / n, 1 + z * z / n
    mid, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return [(mid - half) / d, (mid + half) / d]


def mcnemar(a: list[bool], b: list[bool]) -> float:
    """Exact two-sided p-value for paired right/wrong answers."""
    only_a = sum(x and not y for x, y in zip(a, b))
    only_b = sum(y and not x for x, y in zip(a, b))
    n, k = only_a + only_b, min(only_a, only_b)
    return 1.0 if n == 0 else min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def run(model, n_topics: int = len(TOPICS), log=print) -> tuple[dict, dict]:
    briefs = [b | {"topics": TOPICS[:n_topics]} for b in stub.sample_cast()]
    arms, texts, marks, judge_cost = {}, {}, {}, 0.0
    for arm, build in (("single", single_arm), ("pipeline", pipeline_arm)):
        log(f"Writing: {arm}")
        with ThreadPoolExecutor(5) as pool:
            made = list(pool.map(lambda b: build(model, b), briefs))
        posts = [m[0] for m in made]
        cost = sum(m[1] for m in made)
        log(f"Judging: {arm}")
        rng = random.Random(7)  # Same seed per arm, so each pair sees the same option order.
        jobs = [(p, i, random.Random(rng.random())) for i, ps in enumerate(posts) for p in ps]
        with ThreadPoolExecutor(5) as pool:
            judged = list(pool.map(lambda j: judge(model, j[0], j[1], briefs, j[2]), jobs))
        marks[arm] = [ok for ok, _ in judged]
        judge_cost += sum(c for _, c in judged)
        reuse, nearest = repetition(posts)
        n = len(jobs)
        arms[arm] = {"posts": n, "cost_per_post": cost / n, "cost_total": cost,
                     "match_rate": sum(marks[arm]) / n, "match_ci95": wilson(sum(marks[arm]), n),
                     "repeat_rate": reuse, "nearest_similarity": nearest,
                     "rule_breaks": sum(bool(checks.safety_issues(j[0])) for j in jobs)}
        texts[arm] = {b["name"]: [{k: p[k] for k in ("hook", "caption")} for p in ps]
                      for b, ps in zip(briefs, posts)}
    return {"provider": model.provider.name, "model": model.provider.model, "date": date.today().isoformat(),
            "topics": n_topics, "chance": 1 / len(briefs), "judge_cost": judge_cost,
            "match_p_value": mcnemar(marks["pipeline"], marks["single"]), "arms": arms}, texts


def table(result: dict) -> str:
    p, s = result["arms"]["pipeline"], result["arms"]["single"]
    pct = lambda x: f"{100 * x:.0f}%"
    ci = lambda a: f"{pct(a['match_rate'])} ({pct(a['match_ci95'][0])} to {pct(a['match_ci95'][1])})"
    rows = [("", "Four agents", "One prompt"),
            ("Matched to the right persona (95% range)", ci(p), ci(s)),
            ("Reuses a phrase from the same persona", pct(p["repeat_rate"]), pct(s["repeat_rate"])),
            ("Similarity to nearest post", f"{p['nearest_similarity']:.2f}", f"{s['nearest_similarity']:.2f}"),
            ("Breaks a safety rule", f"{p['rule_breaks']} of {p['posts']}", f"{s['rule_breaks']} of {s['posts']}"),
            ("Cost per post", f"${p['cost_per_post']:.4f}", f"${s['cost_per_post']:.4f}")]
    lines = ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join([lines[0], "|---|---|---|", *lines[1:]])


def main():
    ap = argparse.ArgumentParser(prog="./bench.sh", description="Four agents against one prompt.")
    ap.add_argument("--stub", action="store_true", help="check the plumbing for free")
    ap.add_argument("--topics", type=int, default=len(TOPICS), choices=range(2, len(TOPICS) + 1), metavar="2-10")
    ap.add_argument("--yes", action="store_true", help="skip the spending question")
    args = ap.parse_args()
    config.load_env()
    db.init_schema()
    try:
        model = llm.from_env(force_stub=args.stub)
        if model.is_stub and not args.stub:
            sys.exit("No model is set up, so there's nothing to measure. Fill in .env (see .env.example), "
                     "or use --stub to check the plumbing.")
        n = 5 * args.topics
        if not model.is_stub:
            print(f"{model.provider.model}: {10 + 4 * n} to {10 + 8 * n} model calls. "
                  f"${llm.total_spend():.2f} of the ${model.budget:.2f} cap is already spent.")
            if not args.yes and input("Start? [y/N] ").strip().lower() != "y":
                sys.exit("Nothing was run.")
        result, texts = run(model, args.topics)
    except llm.LLMError as e:
        sys.exit(f"Benchmark stopped: {e}\nNo result was saved.")
    name = "stub-check" if model.is_stub else ("latest" if args.topics == len(TOPICS) else "pilot")
    config.RESULTS.mkdir(exist_ok=True)
    (config.RESULTS / f"{name}.json").write_text(json.dumps(result, indent=2) + "\n")
    (config.RESULTS / f"{name}-posts.json").write_text(json.dumps(texts, indent=2, ensure_ascii=False) + "\n")
    if model.is_stub:
        print("\nPLUMBING CHECK ONLY. This is templated text and a fake judge, not a measurement.")
    print("\n" + table(result))
    print(f"\nRandom guessing matches {100 * result['chance']:.0f}%. Paired p-value for the match rates: "
          f"{result['match_p_value']:.3f}. Judge calls cost ${result['judge_cost']:.4f}.")
    print(f"Saved results/{name}.json")


if __name__ == "__main__":
    main()
