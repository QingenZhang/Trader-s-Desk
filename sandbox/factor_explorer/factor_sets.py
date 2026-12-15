"""Factor set definitions for the explorer.

Each set names the factor columns it regresses on. The academic sets use
Ken French's published factors. The "Smart-beta ETF" set is our custom set:
it adds quality and low volatility, which Ken French's library doesn't
publish, by using iShares factor ETFs as long-only proxies.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class FactorSet:
    key: str
    label: str
    factors: tuple[str, ...]
    source: str  # "ff3", "ff5" or "etf"
    blurb: str


FACTOR_SETS: dict[str, FactorSet] = {
    s.key: s
    for s in [
        FactorSet(
            "capm", "CAPM", ("Mkt-RF",), "ff3",
            "Market only. Beta is how much the stock moves with the market.",
        ),
        FactorSet(
            "ff3", "Fama-French 3", ("Mkt-RF", "SMB", "HML"), "ff3",
            "Adds size (small minus big) and value (high minus low book-to-market).",
        ),
        FactorSet(
            "carhart", "Carhart 4", ("Mkt-RF", "SMB", "HML", "MOM"), "ff3",
            "FF3 plus momentum (past 12-month winners minus losers).",
        ),
        FactorSet(
            "ff5", "Fama-French 5", ("Mkt-RF", "SMB", "HML", "RMW", "CMA"), "ff5",
            "FF3 plus profitability (robust minus weak) and investment (conservative minus aggressive).",
        ),
        FactorSet(
            "etf", "Custom: smart-beta ETFs",
            ("Mkt-RF", "SIZE", "VALUE", "MOMENTUM", "QUALITY", "LOWVOL"), "etf",
            "Market plus iShares factor ETFs minus SPY (SIZE, VLUE, MTUM, QUAL, USMV). "
            "Adds quality and low volatility, which the academic sets lack. "
            "The ETFs start in 2011-2013, so this set has a shorter history.",
        ),
    ]
}

# Plain-English meaning of each factor, shown in the page's glossary.
FACTOR_GLOSSARY: dict[str, str] = {
    "Mkt-RF": "Market excess return (US stock market minus T-bills). Beta 1 moves one-for-one with the market.",
    "SMB": "Small minus big. Positive loading means the stock behaves like a small cap; negative like a large cap.",
    "HML": "High minus low book-to-price. Positive means value-like, negative means growth-like.",
    "MOM": "Momentum: last year's winners minus losers (skipping the latest month).",
    "RMW": "Robust minus weak profitability. Positive means it behaves like highly profitable firms.",
    "CMA": "Conservative minus aggressive investment. Positive means it behaves like firms that grow assets slowly.",
    "SIZE": "iShares MSCI USA Size Factor ETF (SIZE) minus SPY: tilt toward smaller, equal-weighted names.",
    "VALUE": "iShares MSCI USA Value Factor ETF (VLUE) minus SPY.",
    "MOMENTUM": "iShares MSCI USA Momentum Factor ETF (MTUM) minus SPY.",
    "QUALITY": "iShares MSCI USA Quality Factor ETF (QUAL) minus SPY: high ROE, stable earnings, low leverage.",
    "LOWVOL": "iShares MSCI USA Min Vol Factor ETF (USMV) minus SPY. Positive means defensive, low-volatility behavior.",
    "alpha": "Return not explained by the factors, annualized. Usually small and statistically weak.",
}

# ETF ticker behind each custom factor; each factor is ETF return minus SPY return.
ETF_FACTORS: dict[str, str] = {
    "SIZE": "SIZE",
    "VALUE": "VLUE",
    "MOMENTUM": "MTUM",
    "QUALITY": "QUAL",
    "LOWVOL": "USMV",
}
ETF_BENCHMARK = "SPY"
