"""Small JSON HTTP client used by external API integrations."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Mapping, Protocol

import aiohttp

logger = logging.getLogger(__name__)

# Ticker and forecast payloads are small. A larger body is a bad response,
# not something the process should parse into memory.
MAX_JSON_BYTES = 1_000_000


@dataclass(frozen=True)
class HttpResult:
    status: int
    data: Any


class HttpClient(Protocol):
    async def redirect_location(self, url: str) -> str | None: ...

    async def request_json(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResult: ...

    async def close(self) -> None: ...


class AiohttpHttpClient:
    """One shared ``aiohttp`` session for the process."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session
        self._closed = False

    async def redirect_location(self, url: str) -> str | None:
        """Return a redirect target for validation, never follow it automatically."""
        async with self._session.head(url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=5)) as response:
            if response.status in {301, 302, 303, 307, 308}:
                return response.headers.get("Location")
            return None

    async def request_json(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResult:
        safe_url = url.split("?", 1)[0]
        try:
            async with self._session.request(method, url, params=params, headers=headers) as response:
                raw = await response.content.read(MAX_JSON_BYTES + 1)
                if len(raw) > MAX_JSON_BYTES:
                    logger.warning("HTTP %s %s failed: response too large", method, safe_url)
                    return HttpResult(0, None)
                data = parse_json_bytes(raw)
                logger.debug("%s %s -> %s", method, safe_url, response.status)
                return HttpResult(response.status, data)
        except Exception as exc:
            # Exception text from aiohttp can include the request URL. Query
            # strings carry API keys, so only the exception type is logged.
            logger.warning("HTTP %s %s failed: %s", method, safe_url, type(exc).__name__)
            return HttpResult(0, None)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._session.close()


def parse_json_bytes(raw: bytes) -> Any:
    """Parse a response body. Invalid JSON becomes ``None`` and never raises."""

    if len(raw) > MAX_JSON_BYTES:
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    try:
        return json.loads(stripped.decode("utf-8"))
    except (UnicodeError, ValueError):
        return None
