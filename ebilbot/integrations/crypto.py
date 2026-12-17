"""CoinPaprika quotes, Bitcoin dominance, and a NASDAQ link."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from ebilbot.cache import TtlCache
from ebilbot.domain.crypto import COIN_IDS, Quote, normalize_symbol, tradingview_link
from ebilbot.http_client import HttpClient

GLOBAL_URL = "https://api.coinpaprika.com/v1/global"
SEARCH_URL = "https://api.coinpaprika.com/v1/search"
TICKER_URL = "https://api.coinpaprika.com/v1/tickers"


class CryptoClient:
    def __init__(
        self,
        http: HttpClient,
        cache: TtlCache,
        *,
        quote_ttl: float = 60,
        search_ttl: float = 3600,
        dominance_ttl: float = 300,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.http = http
        self.cache = cache
        self.quote_ttl = quote_ttl
        self.search_ttl = search_ttl
        self.dominance_ttl = dominance_ttl
        self._clock = clock or time.time

    async def quotes(self, symbols: list[str]) -> list[Quote]:
        found: list[Quote] = []
        for raw in symbols:
            symbol = normalize_symbol(raw)
            if not symbol:
                continue
            if symbol == "btc.d":
                found.append(await self._dominance())
            elif symbol == "nasdaq":
                found.append(self._nasdaq())
            else:
                found.append(await self._coin(symbol))
        return found

    async def status(self) -> str:
        result = await self.http.request_json("GET", f"{TICKER_URL}/btc-bitcoin")
        return "ok" if result.status == 200 else "error"

    async def _coin(self, symbol: str) -> Quote:
        now = self._clock()
        cached = self.cache.get(f"quote:{symbol}", now)
        if isinstance(cached, Quote):
            return cached
        mapped = COIN_IDS.get(symbol)
        quote = await self._ticker(symbol, mapped) if mapped else None
        if quote is None:
            searched = await self._search_id(symbol)
            if searched and searched != mapped:
                quote = await self._ticker(symbol, searched)
        if quote is None:
            return Quote(symbol, "coin", None, None, tradingview_link(symbol))
        self.cache.set(f"quote:{symbol}", quote, now, self.quote_ttl)
        return quote

    async def _ticker(self, symbol: str, coin_id: str) -> Quote | None:
        result = await self.http.request_json("GET", f"{TICKER_URL}/{coin_id}")
        if result.status != 200 or not isinstance(result.data, dict):
            return None
        quotes = result.data.get("quotes")
        usd = quotes.get("USD") if isinstance(quotes, dict) else None
        if not isinstance(usd, dict) or not isinstance(usd.get("price"), (int, float)):
            return None
        change = usd.get("percent_change_24h")
        return Quote(
            symbol=symbol,
            kind="coin",
            price=float(usd["price"]),
            change_24h=float(change) if isinstance(change, (int, float)) else 0.0,
            link=tradingview_link(symbol),
        )

    async def _search_id(self, symbol: str) -> str | None:
        now = self._clock()
        cached = self.cache.get(f"search:{symbol}", now)
        if isinstance(cached, str):
            return cached or None
        result = await self.http.request_json(
            "GET",
            SEARCH_URL,
            params={"q": symbol, "c": "currencies", "limit": "10"},
        )
        coin_id = _pick_currency_id(result.data, symbol) if result.status == 200 else None
        if coin_id:
            self.cache.set(f"search:{symbol}", coin_id, now, self.search_ttl)
        return coin_id

    async def _dominance(self) -> Quote:
        now = self._clock()
        cached = self.cache.get("dominance", now)
        if isinstance(cached, Quote):
            return cached
        result = await self.http.request_json("GET", GLOBAL_URL)
        price: float | None = None
        if result.status == 200 and isinstance(result.data, dict):
            raw = result.data.get("bitcoin_dominance_percentage")
            if isinstance(raw, (int, float)):
                price = float(raw)
        quote = Quote(
            symbol="btc.d",
            kind="dominance",
            price=price,
            change_24h=None,
            link=tradingview_link("btc.d"),
            note="Bitcoin доминация на рынке",
        )
        if price is not None:
            self.cache.set("dominance", quote, now, self.dominance_ttl)
        return quote

    def _nasdaq(self) -> Quote:
        return Quote(
            symbol="nasdaq",
            kind="link",
            price=None,
            change_24h=None,
            link=tradingview_link("nasdaq"),
            note="Фондовый рынок США",
        )


def _pick_currency_id(payload: Any, symbol: str) -> str | None:
    if not isinstance(payload, dict):
        return None
    currencies = payload.get("currencies")
    if not isinstance(currencies, list):
        return None
    first: str | None = None
    for currency in currencies:
        if not isinstance(currency, dict):
            continue
        coin_id = currency.get("id")
        if not isinstance(coin_id, str):
            continue
        if first is None:
            first = coin_id
        if str(currency.get("symbol", "")).lower() == symbol:
            return coin_id
    return first
