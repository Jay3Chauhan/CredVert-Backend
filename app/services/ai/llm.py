"""
Free language models behind one streaming call.

Every provider here speaks the OpenAI chat format. They are tried in order. A provider that
hits its limit rests for a while. Switching happens only before the first word, so a reader
never sees two half answers.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Optional

import httpx
from loguru import logger

from app.core.config import settings

_FIRST_TOKEN_SECONDS = 12.0
_HEDGE_SECONDS = 4.0  # Ask the next model too if the first has not started by then.
_REST_SECONDS = {"minute": 60.0, "day": 3600.0, "broken": 1800.0, "flaky": 20.0, "slow": 90.0}


class LLMUnavailable(Exception):
    """No provider could start an answer."""


@dataclass(frozen=True, slots=True)
class Target:
    provider: str
    model: str
    url: str
    key: str
    extra: tuple[tuple[str, Any], ...] = ()

    @property
    def name(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass(slots=True)
class Chunk:
    text: str
    model: str
    truncated: bool = False


def _targets() -> list[Target]:
    providers = (
        (
            "gemini",
            f"{settings.GEMINI_BASE_URL}/openai/chat/completions",
            settings.GEMINI_API_KEY,
            settings.GEMINI_CHAT_MODELS,
            # No temperature or top_p. Current Gemini models ignore them, and Google asks
            # callers to leave them out because later models may reject them.
            (("reasoning_effort", "low"),),
        ),
        (
            "groq",
            "https://api.groq.com/openai/v1/chat/completions",
            settings.GROQ_API_KEY,
            settings.GROQ_CHAT_MODELS,
            (("reasoning_effort", "low"), ("temperature", 0.1)),
        ),
        (
            "openrouter",
            "https://openrouter.ai/api/v1/chat/completions",
            settings.OPENROUTER_API_KEY,
            settings.OPENROUTER_CHAT_MODELS,
            (("temperature", 0.1),),
        ),
    )
    return [
        Target(name, model.strip(), url, key, extra)
        for name, url, key, models, extra in providers
        if key
        for model in models.split(",")
        if model.strip()
    ]


class LLMRouter:
    def __init__(self) -> None:
        self._resting: dict[str, float] = {}

    def configured(self) -> bool:
        return bool(settings.AI_ENABLED and _targets())

    def available(self) -> list[Target]:
        now = time.monotonic()
        return [t for t in _targets() if self._resting.get(t.name, 0) <= now]

    def _rest(self, target: Target, reason: str) -> None:
        self._resting[target.name] = time.monotonic() + _REST_SECONDS[reason]

    async def stream(self, messages: list[dict[str, str]]) -> AsyncIterator[Chunk]:
        """
        Yields text from the first model that starts answering. Raises LLMUnavailable only if
        nothing was yielded.

        A free model is sometimes slow to start. After a few seconds the next one is asked too,
        and whichever speaks first is used, so nobody waits for a full timeout.
        """
        waiting = self.available()
        running: dict[asyncio.Task[Chunk], tuple[Target, AsyncIterator[Chunk]]] = {}
        deadline = time.monotonic() + _FIRST_TOKEN_SECONDS

        def start_next() -> None:
            target = waiting.pop(0)
            stream = self._call(target, messages)
            running[asyncio.ensure_future(anext(stream))] = (target, stream)

        winner: Optional[tuple[Target, AsyncIterator[Chunk], Chunk]] = None
        try:
            while winner is None and (waiting or running):
                if waiting:
                    start_next()
                patience = _HEDGE_SECONDS if waiting else max(0.1, deadline - time.monotonic())
                finished, _ = await asyncio.wait(
                    running, timeout=patience, return_when=asyncio.FIRST_COMPLETED
                )
                for task in finished:
                    target, stream = running.pop(task)
                    try:
                        first = task.result()
                    except StopAsyncIteration:
                        logger.warning(f"{target.name} returned an empty answer.")
                    except (httpx.HTTPError, _ProviderError) as exc:
                        if not isinstance(exc, _ProviderError):
                            self._rest(target, "flaky")
                        logger.warning(f"{target.name} failed: {type(exc).__name__} {exc}")
                    else:
                        if winner is None:
                            winner = (target, stream, first)
                            continue
                    await stream.aclose()
                if not finished and not waiting and time.monotonic() >= deadline:
                    break
        finally:
            for task, (target, stream) in running.items():
                # Too slow this time, so it goes to the back of the queue for a while.
                self._rest(target, "slow")
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await stream.aclose()

        if winner is None:
            raise LLMUnavailable
        target, stream, first = winner
        try:
            yield first
            async for chunk in stream:
                yield chunk
        except (httpx.HTTPError, _ProviderError) as exc:
            logger.warning(f"{target.name} stopped midway: {type(exc).__name__} {exc}")
            yield Chunk("", target.name, truncated=True)
        finally:
            await stream.aclose()

    async def _call(self, target: Target, messages: list[dict[str, str]]) -> AsyncIterator[Chunk]:
        body = {
            "model": target.model,
            "messages": messages,
            "stream": True,
            "max_tokens": settings.AI_MAX_OUTPUT_TOKENS,
            **dict(target.extra),
        }
        timeout = httpx.Timeout(settings.AI_LLM_TIMEOUT_SECONDS, connect=5)
        async with (
            httpx.AsyncClient(timeout=timeout) as client,
            client.stream(
                "POST", target.url, json=body, headers={"Authorization": f"Bearer {target.key}"}
            ) as response,
        ):
            if response.status_code != 200:
                detail = (await response.aread()).decode(errors="replace")
                self._rest(target, _reason(response.status_code, detail))
                raise _ProviderError(f"HTTP {response.status_code}: {detail[:300]}")
            spoke = False
            reason = None
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if error := event.get("error"):
                    self._rest(target, "flaky")
                    raise _ProviderError(str(error)[:300])
                choice = (event.get("choices") or [{}])[0]
                text = (choice.get("delta") or {}).get("content") or ""
                reason = choice.get("finish_reason") or reason
                truncated = choice.get("finish_reason") == "length"
                if text or truncated:
                    spoke = True
                    yield Chunk(text, target.name, truncated)
            if not spoke:
                raise _ProviderError(f"no text, finish reason {reason!r}")
            if reason not in ("stop", "length"):
                # The provider cut the answer off, for example with a content filter.
                logger.warning(f"{target.name} ended early, finish reason {reason!r}")
                yield Chunk("", target.name, truncated=True)


class _ProviderError(Exception):
    pass


def _reason(status: int, detail: str) -> str:
    if status == 429:
        lowered = detail.lower()
        return "day" if "perday" in lowered or "per day" in lowered else "minute"
    # A wrong key, a retired model, or a rejected request will not fix itself in seconds.
    return "broken" if status in (400, 401, 402, 403, 404) else "flaky"


llm_router = LLMRouter()
