"""One small interface in front of every model call.

`LLM.complete()` returns a validated Pydantic object, writes tokens and cost to
the `llm_calls` ledger, and refuses to start a call that could take total spend
past LLM_BUDGET_USD. Adding a provider means writing one `call()` method.
"""
import json
import os
import threading
import time
from dataclasses import dataclass

from pydantic import BaseModel, ValidationError

from . import config, db

# US dollars per million tokens (input, output), Claude API list prices.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


class LLMError(Exception):
    """A model call failed in a way the user can act on."""


class BudgetExceeded(LLMError):
    pass


class BadOutput(LLMError):
    """The reply didn't match the schema. Carries tokens, which were billed."""

    def __init__(self, message: str, tokens_in: int = 0, tokens_out: int = 0):
        super().__init__(message)
        self.tokens_in, self.tokens_out = tokens_in, tokens_out


@dataclass
class Reply:
    data: BaseModel
    tokens_in: int
    tokens_out: int


class StubProvider:
    """Templated text for demos and tests. Never a stand-in for real results."""
    name, model = "stub", "stub"

    def call(self, role, system, prompt, schema, max_tokens, ctx) -> Reply:
        from . import stub
        time.sleep(float(os.environ.get("STUB_DELAY", "0.12")))
        return Reply(schema.model_validate(stub.reply(role, ctx)), 0, 0)


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, model: str):
        import anthropic
        self.sdk, self.model = anthropic, model
        self.client = anthropic.Anthropic()
        # With nothing to sign in with, the SDK only complains at the first call.
        if not any(getattr(self.client, k, None) for k in ("api_key", "auth_token", "credentials")):
            raise LLMError("No Claude sign-in found. Run `ant auth login` or set ANTHROPIC_API_KEY, "
                           "or set LLM_PROVIDER=stub for demo mode.")

    def call(self, role, system, prompt, schema, max_tokens, ctx) -> Reply:
        sdk = self.sdk
        try:
            r = self.client.messages.create(
                model=self.model, max_tokens=max_tokens, system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={"effort": "low", "format": {
                    "type": "json_schema", "schema": strict_schema(schema)}})
        except sdk.AuthenticationError as e:
            raise LLMError("The API rejected the credentials. Run `ant auth login` "
                           "or check ANTHROPIC_API_KEY.") from e
        except sdk.RateLimitError as e:
            raise LLMError("Rate limited, even after retries. Try again shortly.") from e
        except sdk.APIStatusError as e:
            raise LLMError(f"The API returned {e.status_code}: {e.message}") from e
        except sdk.APIConnectionError as e:
            raise LLMError("Couldn't reach the API. Check your connection.") from e
        used = (r.usage.input_tokens, r.usage.output_tokens)
        if r.stop_reason == "refusal":
            raise BadOutput("The model declined this request.", *used)
        if r.stop_reason == "max_tokens":
            raise BadOutput("The reply was cut off at the token limit.", *used)
        text = "".join(b.text for b in r.content if b.type == "text")
        return Reply(parse(schema, text, *used), *used)


class OpenAICompatibleProvider:
    """Chat-completions endpoints: OpenAI, and others that copy its API."""
    name = "openai"

    def __init__(self, model: str):
        import httpx
        self.httpx, self.model = httpx, model
        key = os.environ.get("LLM_API_KEY")
        if not key:
            raise LLMError("LLM_PROVIDER=openai needs LLM_API_KEY.")
        base = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        self.client = httpx.Client(base_url=base, timeout=180,
                                   headers={"Authorization": f"Bearer {key}"})

    def call(self, role, system, prompt, schema, max_tokens, ctx) -> Reply:
        body = {
            "model": self.model, "max_completion_tokens": max_tokens,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": prompt}],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": schema.__name__, "strict": True, "schema": strict_schema(schema)}}}
        for attempt in range(3):
            try:
                r = self.client.post("/chat/completions", json=body)
            except self.httpx.HTTPError as e:
                raise LLMError(f"Couldn't reach the model endpoint: {e}") from e
            if r.status_code not in (429, 500, 502, 503) or attempt == 2:
                break
            time.sleep(2 ** attempt)
        if r.status_code != 200:
            raise LLMError(f"The model endpoint returned {r.status_code}: {r.text[:200]}")
        payload = r.json()
        usage = payload.get("usage") or {}
        used = (usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        text = payload["choices"][0]["message"].get("content") or ""
        return Reply(parse(schema, text, *used), *used)


def strict_schema(schema: type[BaseModel]) -> dict:
    """Both APIs want every object closed and every property required."""
    def close(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                node["additionalProperties"] = False
                node["required"] = list(node.get("properties", {}))
            for value in node.values():
                close(value)
        elif isinstance(node, list):
            for value in node:
                close(value)
        return node
    return close(schema.model_json_schema())


def parse(schema, text: str, tokens_in: int, tokens_out: int) -> BaseModel:
    try:
        return schema.model_validate(json.loads(text))
    except (ValueError, ValidationError) as e:
        raise BadOutput(f"The reply wasn't valid {schema.__name__} JSON.",
                        tokens_in, tokens_out) from e


class LLM:
    def __init__(self, provider, price=(0.0, 0.0), budget: float | None = None):
        self.provider, self.price, self.budget = provider, price, budget
        self._lock = threading.Lock()
        self._reserved = 0.0

    @property
    def is_stub(self) -> bool:
        return self.provider.name == "stub"

    def cost(self, tokens_in: int, tokens_out: int) -> float:
        return (tokens_in * self.price[0] + tokens_out * self.price[1]) / 1e6

    def complete(self, role: str, system: str, prompt: str, schema, *,
                 ctx: dict, purpose: str = "app", max_tokens: int = 6000):
        """Returns (validated object, cost in dollars). Retries bad JSON once."""
        spent = 0.0
        for attempt in (1, 2):
            # Worst case: two characters per input token and a full-length reply.
            # Holding that much back keeps parallel calls under the cap too.
            hold = self.cost((len(system) + len(prompt)) // 2 + 1000, max_tokens)
            self._reserve(hold)
            started = time.monotonic()
            try:
                reply = self.provider.call(role, system, prompt, schema, max_tokens, ctx)
                spent += self._log(purpose, role, reply.tokens_in, reply.tokens_out, started)
                return reply.data, spent
            except BadOutput as e:
                spent += self._log(purpose, role, e.tokens_in, e.tokens_out, started)
                if attempt == 2:
                    raise
            finally:
                with self._lock:
                    self._reserved -= hold

    def _reserve(self, hold: float) -> None:
        with self._lock:
            if self.budget is not None:
                left = self.budget - total_spend() - self._reserved
                if hold > left:
                    raise BudgetExceeded(
                        f"Stopped before going over the ${self.budget:.2f} cap. "
                        f"${total_spend():.2f} is spent. Raise LLM_BUDGET_USD to continue.")
            self._reserved += hold

    def _log(self, purpose, role, tokens_in, tokens_out, started) -> float:
        cost = self.cost(tokens_in, tokens_out)
        db.insert("llm_calls", purpose=purpose, role=role, provider=self.provider.name,
                  model=self.provider.model, tokens_in=tokens_in, tokens_out=tokens_out,
                  cost_usd=cost, seconds=time.monotonic() - started)
        return cost


def total_spend() -> float:
    return db.one("SELECT COALESCE(SUM(cost_usd), 0) AS c FROM llm_calls")["c"]


def from_env(force_stub: bool = False) -> LLM:
    """Real providers are opt-in: a stray API key alone never spends money."""
    name = "stub" if force_stub else os.environ.get("LLM_PROVIDER", "stub").strip().lower()
    if name == "stub":
        return LLM(StubProvider())
    if name not in ("anthropic", "openai"):
        raise LLMError(f"Unknown LLM_PROVIDER '{name}'. Use stub, anthropic or openai.")
    budget = config.number("LLM_BUDGET_USD")
    if not budget or budget <= 0:
        raise LLMError("Set LLM_BUDGET_USD before using a real provider.")
    model = os.environ.get("LLM_MODEL") or ("claude-opus-5-5" if name == "anthropic" else "")
    if not model:
        raise LLMError("LLM_PROVIDER=openai needs LLM_MODEL.")
    price = (config.number("LLM_PRICE_IN"), config.number("LLM_PRICE_OUT"))
    if None in price:
        price = PRICES.get(model)
    if not price:
        raise LLMError(f"No price known for {model}. Set LLM_PRICE_IN and LLM_PRICE_OUT "
                       "so the cap can be enforced.")
    provider = AnthropicProvider(model) if name == "anthropic" else OpenAICompatibleProvider(model)
    return LLM(provider, price, budget)
