"""OpenAI access with token accounting: the game's own calls, themefinder's calls, and embeddings.

Every call made through an AI object adds its token usage to that object's Meter, under a purpose (agents,
generation, screen, run, ...), so the GM can see what each part of a game cost.
"""

import asyncio
import threading
import time
from collections import defaultdict

import numpy as np
import openai
from themefinder.llm import LLMResponse

from .config import Config

EMBED_CHARS = 24_000  # text-embedding-3 accepts ~8k tokens; longer texts are cut
EMBED_BATCH = 256


def usage_cost(rows, prices: dict) -> float:
    """Estimated US$ for rows of {"model", "input", "cached_input", "output"}; unpriced models count as 0."""
    total = 0.0
    for u in rows:
        p = prices.get(u["model"], {})
        total += sum(u.get(k, 0) * p.get(k, 0) for k in ("input", "cached_input", "output")) / 1e6
    return round(total, 4)


class Meter:
    """Token counts per (purpose, model). Safe across threads."""

    def __init__(self):
        self._usage = defaultdict(lambda: {"input": 0, "cached_input": 0, "output": 0, "calls": 0})
        self._lock = threading.Lock()

    def add(self, purpose: str, model: str, usage) -> None:
        if usage is None:
            return
        details = getattr(usage, "prompt_tokens_details", None)
        cached = getattr(details, "cached_tokens", 0) or 0
        with self._lock:
            u = self._usage[(purpose, model)]
            u["input"] += (getattr(usage, "prompt_tokens", 0) or 0) - cached
            u["cached_input"] += cached
            u["output"] += getattr(usage, "completion_tokens", 0) or 0
            u["calls"] += 1

    def rows(self, drain: bool = False) -> list[dict]:
        """[{"purpose", "model", "input", "cached_input", "output", "calls"}]; drain=True also resets the counts."""
        with self._lock:
            out = [{"purpose": p, "model": m, **u} for (p, m), u in self._usage.items()]
            if drain:
                self._usage.clear()
        return out

    def cost(self, prices: dict) -> float:
        return usage_cost(self.rows(), prices)


def api_key(cfg: Config) -> str:
    key = cfg.secret("OPENAI_API_KEY")
    if not key:
        raise RuntimeError(f"No OPENAI_API_KEY in the environment or {cfg.env_file}")
    return key


class AI:
    """Everything a job needs to call OpenAI: the game's models, a concurrency limit and a meter.
    Use inside the event loop that made it, and close it there (async with)."""

    def __init__(self, cfg: Config, models: dict, meter: Meter | None = None):
        self.models = models  # settings["models"]
        self.concurrency = int(models["concurrency"])
        self.meter = meter or Meter()
        self.client = openai.AsyncOpenAI(api_key=api_key(cfg), timeout=600, max_retries=5)
        self._limit: asyncio.Semaphore | None = None

    async def __aenter__(self) -> "AI":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def close(self) -> None:
        await self.client.close()

    @property
    def limit(self) -> asyncio.Semaphore:
        if self._limit is None:  # made lazily, inside the event loop that uses it
            self._limit = asyncio.Semaphore(self.concurrency)
        return self._limit

    async def parse(self, role: str, prompt: str, schema, temperature: float = 0, purpose: str | None = None,
                    system: str | None = None):
        """A structured call on the model for `role`; returns the parsed object."""
        model = self.models[role]
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        async with self.limit:
            r = await self.client.chat.completions.parse(model=model, temperature=temperature,
                                                          response_format=schema, messages=messages)
        self.meter.add(purpose or role, model, r.usage)
        parsed = r.choices[0].message.parsed
        if parsed is None:
            raise RuntimeError(f"The model refused or returned nothing: {r.choices[0].message.refusal}")
        return parsed

    async def embed(self, texts: list[str], purpose: str = "embeddings") -> np.ndarray:
        """Unit-length embeddings, so dot products are cosine similarities."""
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        model = self.models["embeddings"]

        async def batch(chunk: list[str]) -> list:
            async with self.limit:
                r = await self.client.embeddings.create(model=model, input=[t[:EMBED_CHARS] or " " for t in chunk])
            self.meter.add(purpose, model, r.usage)
            return [d.embedding for d in r.data]

        chunks = [texts[i: i + EMBED_BATCH] for i in range(0, len(texts), EMBED_BATCH)]
        v = np.array([x for part in await asyncio.gather(*(batch(c) for c in chunks)) for x in part], dtype=np.float32)
        return v / np.linalg.norm(v, axis=1, keepdims=True)

    def themefinder(self, purpose: str = "run") -> "ThemefinderLLM":
        return ThemefinderLLM(self, purpose)


class ThemefinderLLM:
    """themefinder's LLM interface on this AI's client and meter, at temperature 0 (as the government's production
    use of themefinder), so reruns differ as little as possible."""

    def __init__(self, ai: AI, purpose: str):
        self.ai, self.purpose, self.model = ai, purpose, ai.models["analysis"]

    async def ainvoke(self, prompt: str, output_model=None) -> LLMResponse:
        kwargs = {"model": self.model, "temperature": 0, "messages": [{"role": "user", "content": prompt}]}
        if output_model:
            r = await self.ai.client.chat.completions.parse(response_format=output_model, **kwargs)
            self.ai.meter.add(self.purpose, self.model, r.usage)
            return LLMResponse(parsed=r.choices[0].message.parsed)
        r = await self.ai.client.chat.completions.create(**kwargs)
        self.ai.meter.add(self.purpose, self.model, r.usage)
        return LLMResponse(parsed=r.choices[0].message.content)

    def invoke(self, prompt: str, output_model=None) -> LLMResponse:
        return asyncio.run(self.ainvoke(prompt, output_model))


def save_usage(game_id: int, meter: Meter, run_id: int | None = None) -> None:
    """Move the meter's counts into the usage table."""
    from .db import many
    rows = meter.rows(drain=True)
    many("INSERT INTO usage (game_id, run_id, purpose, model, input, cached_input, output, calls, at) "
         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
         [(game_id, run_id, u["purpose"], u["model"], u["input"], u["cached_input"], u["output"], u["calls"], time.time())
          for u in rows if u["calls"]])
