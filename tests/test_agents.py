import inspect
import json
from types import SimpleNamespace

import pytest

from swarm import agents, bench, checks, db, export, llm, stub


def model():
    return llm.from_env()


def card(niche="Everyday relationship communication"):
    return agents.create_persona(model(), niche)[0]


GOOD = {"hook": "Try this tonight.", "caption": "Ask one clear question.", "hashtags": [], "image_prompt": ""}


# Safety

@pytest.mark.parametrize("text,label", [
    ("As a licensed therapist, here is my take", "Claims a credential"),
    ("I'm a psychologist and I see this daily", "Claims a credential"),
    ("This is how to diagnose your partner", "Gives clinical advice"),
    ("If you feel suicidal, read this", "Touches a crisis topic"),
    ("I'm a real person, promise", "Claims to be human"),
    ("I’ve visited Lisbon four times", "Claims a lived experience"),
])
def test_unsafe_text_is_caught(text, label):
    assert label in checks.safety_issues(GOOD | {"caption": text})


def test_ordinary_advice_is_not_flagged():
    assert checks.safety_issues(GOOD) == []


def test_base_limits_are_added_whatever_the_model_says():
    assert card()["off_limits"][:4] == checks.BASE_LIMITS


def test_off_limits_topic_is_caught():
    assert checks.safety_issues(GOOD | {"caption": "Visa advice for all"}, ["visa advice"])


# Critic loop

class Scripted:
    """Returns queued replies per role, so a test controls each agent."""
    name, model = "scripted", "scripted"

    def __init__(self, **queues):
        self.queues, self.calls = queues, []

    def call(self, role, system, prompt, schema, max_tokens, ctx):
        self.calls.append((role, prompt))
        queue = self.queues[role]
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return llm.Reply(schema.model_validate(item), 1000, 1000)


ENTRY = {"day": 2, "pillar": "x", "format": "Photo", "topic": "rain", "goal": "save"}
PASS = {"voice_score": 5, "repetitive": False, "safe": True, "feedback": "Good."}


def test_rewrites_stop_at_two_and_flag_the_post():
    p = Scripted(writer=[GOOD], critic=[PASS | {"voice_score": 2, "feedback": "Too bland."}])
    post, _ = agents.produce_post(llm.LLM(p), card(), ENTRY, [])
    assert post["status"] == "flagged" and len(post["drafts"]) == 3
    assert [r for r, _ in p.calls].count("writer") == 3
    assert "Too bland." in p.calls[2][1]  # The writer is told why.


def test_code_checks_overrule_a_critic_that_approves():
    p = Scripted(writer=[GOOD | {"caption": "As a certified coach, trust me."}, GOOD], critic=[PASS])
    post, _ = agents.produce_post(llm.LLM(p), card(), ENTRY, [])
    assert post["status"] == "ready" and len(post["drafts"]) == 2
    assert [r for r, _ in p.calls].count("critic") == 1  # No paid opinion on a failed draft.


def test_repeated_post_is_sent_back():
    long = GOOD | {"caption": "Phones go in the drawer at seven. Dinner gets twenty minutes of proper attention, "
                              "and whoever cooked picks the first question."}
    old = long | {"day": 1}
    assert checks.repetition_issue(long, [old]) == "Opens the same way as day 1"
    assert checks.repetition_issue(long | {"hook": "Something else entirely now."}, [old]) == "Repeats day 1"


# Planner

def test_calendar_has_30_distinct_days_and_no_theme_twice_running():
    entries, _ = agents.plan_calendar(model(), card())
    assert [e["day"] for e in entries] == list(range(1, 31))
    assert len({e["topic"] for e in entries}) == 30
    assert all(a["pillar"] != b["pillar"] for a, b in zip(entries, entries[1:]))


def test_short_calendar_is_topped_up_and_respaced():
    def days(pillar, n, start):
        return [{"day": 1, "pillar": pillar, "format": "Reel", "topic": f"t{start + i}", "goal": "save"} for i in range(n)]
    p = Scripted(planner=[{"entries": days("a", 15, 0)}, {"entries": days("a", 3, 0) + days("b", 15, 50)}])
    entries, _ = agents.plan_calendar(llm.LLM(p), card())
    assert len(entries) == 30
    assert all(a["pillar"] != b["pillar"] for a, b in zip(entries, entries[1:]))


# Money

def test_real_provider_needs_a_cap(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    with pytest.raises(llm.LLMError, match="LLM_BUDGET_USD"):
        llm.from_env()


def test_api_key_alone_never_leaves_demo_mode(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert llm.from_env().is_stub


def test_budget_stops_the_call_before_it_is_made():
    p = Scripted(writer=[GOOD])
    m = llm.LLM(p, price=(10, 10), budget=0.10)  # Each call costs $0.02 and holds about $0.07.
    ask = lambda: m.complete("writer", "", "", agents.Draft, ctx={}, max_tokens=6000)
    ask(), ask()
    with pytest.raises(llm.BudgetExceeded):
        ask()
    assert len(p.calls) == 2 and llm.total_spend() == pytest.approx(0.04)


def test_bad_json_is_retried_once_and_still_paid_for():
    p = Scripted(writer=[llm.BadOutput("bad", 1000, 1000), GOOD])
    _, cost = llm.LLM(p, price=(10, 10), budget=5).complete("writer", "", "", agents.Draft, ctx={})
    assert cost == pytest.approx(0.04) == llm.total_spend()


# Providers, without a network

def test_anthropic_request_fits_the_sdk(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    provider = llm.AnthropicProvider("claude-opus-5-5")
    signature = inspect.signature(provider.client.messages.create)
    sent = {}

    def create(**kw):
        signature.bind(**kw)
        sent.update(kw)
        return SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(input_tokens=5, output_tokens=7),
                               content=[SimpleNamespace(type="text", text=json.dumps(GOOD))])
    provider.client = SimpleNamespace(messages=SimpleNamespace(create=create))
    reply = provider.call("writer", "s", "p", agents.Draft, 100, {})
    assert reply.data.hook == GOOD["hook"] and (reply.tokens_in, reply.tokens_out) == (5, 7)
    schema = sent["output_config"]["format"]["schema"]
    assert schema["additionalProperties"] is False and set(schema["required"]) == set(GOOD)


def test_missing_claude_sign_in_is_explained(monkeypatch, tmp_path):
    for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(llm.LLMError, match="ant auth login"):
        llm.AnthropicProvider("claude-opus-5-5")


def test_openai_compatible_request(monkeypatch):
    import httpx
    monkeypatch.setenv("LLM_API_KEY", "test")
    provider = llm.OpenAICompatibleProvider("some-model")
    body = {"choices": [{"message": {"content": json.dumps(GOOD)}}], "usage": {"prompt_tokens": 3, "completion_tokens": 4}}
    provider.client = httpx.Client(base_url="http://x", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    reply = provider.call("writer", "s", "p", agents.Draft, 100, {})
    assert (reply.tokens_in, reply.tokens_out) == (3, 4)


# Export and benchmark

def test_export_always_labels_ai_and_defuses_formulas():
    row = GOOD | {"name": "Odo", "start_date": "2027-01-31", "day": 2, "format": "Reel", "topic": "t",
                  "hook": "=HYPERLINK(1)", "source": "stub"}
    out = export.to_csv([row])
    assert out.count("Odo is an AI character") == 2 and "'=HYPERLINK" in out and "2027-02-01" in out
    assert "Odo is an AI character" in export.to_markdown([row])


def test_benchmark_runs_and_blinds_the_judge():
    result, _ = bench.run(model(), 2, log=lambda _: None)
    assert result["provider"] == "stub"
    assert all(a["posts"] == 10 for a in result["arms"].values())
    assert bench.scrub("Odo says hi, odo!", ["Odo"]) == "[name] says hi, [name]!"


def test_benchmark_statistics():
    low, high = bench.wilson(10, 50)
    assert low == pytest.approx(0.112, abs=.002) and high == pytest.approx(0.330, abs=.002)
    assert bench.mcnemar([True] * 6, [False] * 6) == pytest.approx(2 / 64)
    same = [{"hook": "one two three four five", "caption": ""}] * 2
    assert bench.repetition([same])[0] == 1.0
