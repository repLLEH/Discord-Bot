"""Twitch Helix client-credentials calls."""

from __future__ import annotations

from typing import Any

from ebilbot.http_client import HttpClient

TOKEN_URL = "https://id.twitch.tv/oauth2/token"
HELIX_URL = "https://api.twitch.tv/helix"


class TwitchClient:
    def __init__(self, http: HttpClient, client_id: str | None, client_secret: str | None) -> None:
        self.http = http
        self.client_id = client_id
        self.client_secret = client_secret
        self._access_token: str | None = None

    async def status(self) -> str:
        if not self.client_id or not self.client_secret:
            return "missing-key"
        token = await self._token()
        return "ok" if token else "error"

    async def user_exists(self, login: str) -> bool | None:
        payload = await self._helix("users", {"login": login})
        if payload is None:
            return None
        data = payload.get("data")
        return isinstance(data, list) and len(data) > 0

    async def streams(self, login: str) -> list[dict[str, Any]] | None:
        payload = await self._helix("streams", {"user_login": login})
        if payload is None:
            return None
        data = payload.get("data")
        if not isinstance(data, list):
            return None
        return [item for item in data if isinstance(item, dict)]

    async def _token(self) -> str | None:
        if self._access_token:
            return self._access_token
        if not self.client_id or not self.client_secret:
            return None
        result = await self.http.request_json(
            "POST",
            TOKEN_URL,
            params={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "grant_type": "client_credentials",
            },
        )
        if result.status != 200 or not isinstance(result.data, dict):
            return None
        token = result.data.get("access_token")
        if not isinstance(token, str) or not token:
            return None
        self._access_token = token
        return token

    async def _helix(self, endpoint: str, params: dict[str, str]) -> dict[str, Any] | None:
        for attempt in range(2):
            token = await self._token()
            if token is None or self.client_id is None:
                return None
            result = await self.http.request_json(
                "GET",
                f"{HELIX_URL}/{endpoint}",
                params=params,
                headers={"Client-ID": self.client_id, "Authorization": f"Bearer {token}"},
            )
            if result.status == 401 and attempt == 0:
                self._access_token = None
                continue
            if result.status != 200 or not isinstance(result.data, dict):
                return None
            return result.data
        return None
