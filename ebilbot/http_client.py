"""Small JSON HTTP client used by external API integrations."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Mapping, Protocol

import aiohttp

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HttpResult:
    status: int
    data: Any


class HttpClient(Protocol):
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

    async def request_json(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResult:
        try:
            async with self._session.request(method, url, params=params, headers=headers) as response:
                try:
                    data = await response.json(content_type=None)
                except (aiohttp.ContentTypeError, ValueError):
                    data = None
                logger.debug("%s %s -> %s", method, url.split("?", 1)[0], response.status)
                return HttpResult(response.status, data)
        except aiohttp.ClientError as exc:
            logger.warning("HTTP %s %s failed: %s", method, url.split("?", 1)[0], exc)
            return HttpResult(0, None)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._session.close()
