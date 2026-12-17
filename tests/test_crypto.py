from typing import Any

from ebilbot.cache import TtlCache
from ebilbot.domain.crypto import format_price, normalize_symbol, quote_text
from ebilbot.domain.crypto import Quote
from ebilbot.integrations.crypto import GLOBAL_URL, SEARCH_URL, TICKER_URL, CryptoClient
from tests.fakes import FakeCtx, FakeHttp


def test_price_and_symbols() -> None:
    assert format_price(1234.5) == "$1,234.50"
    assert format_price(0.25) == "$0.250000"
    assert normalize_symbol("BTCD") == "btc.d"
    assert normalize_symbol(" Eth ") == "eth"
    text = quote_text(Quote("nasdaq", "link", None, None, "https://example.test", "Фондовый рынок США"))
    assert "TradingView" in text
    assert "Фондовый рынок США" in text


async def test_crypto_client_caches_quotes() -> None:
    http = FakeHttp()
    http.add(
        "GET",
        f"{TICKER_URL}/btc-bitcoin",
        200,
        {"quotes": {"USD": {"price": 100.0, "percent_change_24h": 1.5}}},
    )
    now = {"value": 1_000.0}
    client = CryptoClient(http, TtlCache(), quote_ttl=60, clock=lambda: now["value"])
    first = await client.quotes(["btc"])
    second = await client.quotes(["btc"])
    assert first[0].price == 100
    assert second[0].price == 100
    assert http.calls == [("GET", f"{TICKER_URL}/btc-bitcoin")]
    now["value"] += 61
    await client.quotes(["btc"])
    assert len(http.calls) == 2


async def test_crypto_client_search_dominance_and_nasdaq() -> None:
    http = FakeHttp()
    http.add("GET", SEARCH_URL, 200, {"currencies": [{"symbol": "PEPE", "id": "pepe-pepe"}, {"id": "other"}]})
    http.add(
        "GET",
        f"{TICKER_URL}/pepe-pepe",
        200,
        {"quotes": {"USD": {"price": 0.000012, "percent_change_24h": -2}}},
    )
    http.add("GET", GLOBAL_URL, 200, {"bitcoin_dominance_percentage": 54.25})
    client = CryptoClient(http, TtlCache(), clock=lambda: 10)
    quotes = await client.quotes(["pepe", "btc.d", "nasdaq"])
    assert quotes[0].price == 0.000012
    assert quotes[1].kind == "dominance"
    assert quotes[1].price == 54.25
    assert quotes[2].kind == "link"
    assert all("nasdaq" not in url for _, url in http.calls)


async def test_crypto_command_path_uses_default_symbols(harness: Any) -> None:
    cog = harness.bot.get_cog("CryptoFeature")
    assert cog is not None
    ctx = FakeCtx()
    await cog.crypto(ctx)
    embed = ctx.messages[0]["embed"]
    names = [field.name for field in embed.fields]
    assert names[:5] == ["BTC.D", "NASDAQ", "BTC", "ETH", "CRV"]
    assert "TradingView" in embed.fields[1].value
