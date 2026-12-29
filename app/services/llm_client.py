"""Shared asynchronous OpenAI client with bounded, classified retries."""
import asyncio
import json
import logging
import os
import random

import httpx

from app.config import Level3Settings

logger = logging.getLogger(__name__)
_URL = "https://api.openai.com/v1/chat/completions"
_RETRYABLE = {408, 409, 429, 500, 502, 503, 504}


class DomainExtractionError(RuntimeError):
    """Level 3 failed."""


class FatalModelError(DomainExtractionError):
    """Retrying or continuing with other chunks cannot help (credentials, quota, bad request)."""


class TruncatedOutput(DomainExtractionError):
    """The response hit the output token limit."""


class OpenAIClient:
    def __init__(self, settings: Level3Settings, api_key: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None, backoff_seconds: float = 1.0) -> None:
        self._settings = settings
        self._key = (api_key or os.getenv("OPENAI_API_KEY", "")).strip()
        if not self._key:
            raise FatalModelError("Missing OPENAI_API_KEY")
        self._transport = transport
        self._backoff = backoff_seconds
        self._client: httpx.AsyncClient | None = None
        self._resume_at = 0.0
        self.requests = 0

    async def __aenter__(self) -> "OpenAIClient":
        self._client = httpx.AsyncClient(timeout=self._settings.timeout_seconds, transport=self._transport,
                                         headers={"Authorization": f"Bearer {self._key}"})
        self._resume_at = 0.0
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    def _request(self, system: str, user: str, schema: dict) -> dict:
        request = {
            "model": self._settings.model, "store": False,
            "max_completion_tokens": self._settings.max_output_tokens,
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "extraction", "strict": True, "schema": schema}},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if self._settings.reasoning_effort:
            request["reasoning_effort"] = self._settings.reasoning_effort
        return request

    async def complete(self, system: str, user: str, schema: dict) -> tuple[dict, dict]:
        """Return (parsed JSON, token usage)."""
        if self._client is None:
            raise DomainExtractionError("Use the client as an async context manager")
        loop = asyncio.get_running_loop()
        request = self._request(system, user, schema)
        failure = "no response"
        for attempt in range(self._settings.max_retries + 1):
            # A rate limit seen by one request pauses all of them.
            await asyncio.sleep(max(self._resume_at - loop.time(), 0))
            delay = self._backoff * 2 ** attempt * (1 + random.random())
            try:
                self.requests += 1
                response = await self._client.post(_URL, json=request)
            except httpx.TransportError as exc:
                failure = type(exc).__name__
            else:
                if response.status_code < 400:
                    return self._parse(response)
                code = self._error_code(response)
                failure = f"HTTP {response.status_code} {code}".strip()
                if code == "insufficient_quota" or response.status_code not in _RETRYABLE:
                    raise FatalModelError(f"Level 3 model {failure}")
                if response.status_code == 429:
                    retry_after = response.headers.get("retry-after", "")
                    if retry_after.replace(".", "", 1).isdigit():
                        delay = max(delay, min(float(retry_after), 60))
                    self._resume_at = loop.time() + delay
            if attempt < self._settings.max_retries:
                logger.warning("Level 3 request retry attempt=%d reason=%s", attempt + 1, failure)
                await asyncio.sleep(delay)
        raise DomainExtractionError(f"Level 3 model request failed: {failure}")

    @staticmethod
    def _error_code(response: httpx.Response) -> str:
        try:
            return str(response.json()["error"].get("code") or "")[:60]
        except (ValueError, KeyError, TypeError, AttributeError):
            return ""

    @staticmethod
    def _parse(response: httpx.Response) -> tuple[dict, dict]:
        try:
            body = response.json()
            choice = body["choices"][0]
            if choice.get("finish_reason") == "length":
                raise TruncatedOutput("Model response truncated")
            if choice.get("finish_reason") != "stop" or choice["message"].get("refusal"):
                raise DomainExtractionError("Model did not complete extraction")
            return json.loads(choice["message"]["content"]), body.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError):
            raise DomainExtractionError("Invalid model response") from None
