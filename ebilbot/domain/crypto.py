"""Coin symbols, price text, and TradingView links."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

DEFAULT_SYMBOLS: tuple[str, ...] = ("btc.d", "nasdaq", "btc", "eth", "crv")

COIN_IDS: dict[str, str] = {
    "btc": "btc-bitcoin",
    "eth": "eth-ethereum",
    "usdt": "usdt-tether",
    "bnb": "bnb-binance-coin",
    "xrp": "xrp-xrp",
    "ada": "ada-cardano",
    "doge": "doge-dogecoin",
    "matic": "matic-polygon",
    "sol": "sol-solana",
    "dot": "dot-polkadot",
    "avax": "avax-avalanche",
    "crv": "crv-curve-dao-token",
    "uni": "uni-uniswap",
    "link": "link-chainlink",
    "ltc": "ltc-litecoin",
    "atom": "atom-cosmos",
    "near": "near-near-protocol",
    "ftm": "ftm-fantom",
    "algo": "algo-algorand",
    "icp": "icp-internet-computer",
    "apt": "apt-aptos",
    "op": "op-optimism",
    "arb": "arb-arbitrum",
    "sui": "sui-sui",
}

QuoteKind = Literal["coin", "dominance", "link"]


@dataclass(frozen=True)
class Quote:
    symbol: str
    kind: QuoteKind
    price: float | None
    change_24h: float | None
    link: str | None
    note: str | None = None


def normalize_symbol(symbol: str) -> str:
    value = symbol.strip().lower()
    if value in {"btcd", "btc.d"}:
        return "btc.d"
    return value


def tradingview_link(symbol: str) -> str:
    if symbol == "btc.d":
        return "https://www.tradingview.com/symbols/CRYPTOCAP-BTC.D/"
    if symbol == "nasdaq":
        return "https://www.tradingview.com/symbols/NASDAQ-NDX/"
    return f"https://www.tradingview.com/symbols/BINANCE-{symbol.upper()}USDT/"


def format_price(price: float) -> str:
    if price >= 1:
        return f"${price:,.2f}"
    return f"${price:.6f}"


def format_change(change: float) -> tuple[str, str]:
    emoji = "📈" if change >= 0 else "📉"
    return emoji, f"{change:+.2f}%"


def quote_text(quote: Quote) -> str:
    if quote.kind == "dominance":
        if quote.price is None:
            return "❌ Данные недоступны"
        return f"**{quote.price:.2f}%**\n💡 {quote.note}\n📈 [TradingView]({quote.link})"
    if quote.kind == "link":
        return f"📊 {quote.note}\n📈 [TradingView]({quote.link})"
    if quote.price is None:
        return "❌ Данные недоступны"
    price = format_price(quote.price)
    if quote.change_24h is None:
        return price
    emoji, change = format_change(quote.change_24h)
    return f"{price}\n{emoji} {change}"
