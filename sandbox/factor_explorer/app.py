"""Factor exposure explorer: a sandbox page for learning factor models.

Run from the repo root:
    streamlit run sandbox/factor_explorer/app.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import data
from factor_sets import FACTOR_GLOSSARY, FACTOR_SETS
from model import PERIODS_PER_YEAR, comparison_table, fit, rolling_betas, to_monthly
from prep import excess_returns, factor_frames

st.set_page_config(page_title="Factor exposure explorer", layout="wide")

# One colour per factor, kept fixed across every chart on the page.
FACTOR_COLORS = {
    "Mkt-RF": "#1f2933",
    "SMB": "#2a9d8f",
    "HML": "#e09f3e",
    "MOM": "#3a6ea5",
    "RMW": "#8e5ea2",
    "CMA": "#c8553d",
    "SIZE": "#2a9d8f",
    "VALUE": "#e09f3e",
    "MOMENTUM": "#3a6ea5",
    "QUALITY": "#8e5ea2",
    "LOWVOL": "#6c757d",
}
SET_COLORS = ["#1f2933", "#2a9d8f", "#3a6ea5", "#e09f3e", "#8e5ea2"]


# ---------------------------------------------------------------- loading


@st.cache_data(show_spinner="Downloading Ken French factors...", ttl=3600)
def load_french(freq: str, demo: bool) -> pd.DataFrame:
    if demo:
        daily = data.synthetic_dataset()["french_daily"]
        return to_monthly(daily) if freq == "monthly" else daily
    return data.french_factors(freq)


@st.cache_data(show_spinner="Downloading factor ETF prices...", ttl=3600)
def load_etf_returns(demo: bool) -> pd.DataFrame:
    if demo:
        return data.synthetic_dataset()["etf_returns"]
    return data.etf_returns_daily()


@st.cache_data(show_spinner="Downloading prices...", ttl=3600)
def load_prices(ticker: str, demo: bool) -> pd.Series:
    if demo:
        return data.synthetic_dataset()["prices"][ticker]
    return data.daily_prices([ticker])[ticker]


@st.cache_data(ttl=24 * 3600)
def load_universe(demo: bool) -> pd.DataFrame | None:
    if demo:
        names = list(data.synthetic_dataset()["prices"].columns)
        return pd.DataFrame({"ticker": names, "name": ["Synthetic stock"] * len(names), "sector": ["Demo"] * len(names)})
    return data.sp500_tickers()


# ---------------------------------------------------------------- sidebar

st.sidebar.header("Settings")
demo = st.sidebar.toggle(
    "Use synthetic demo data",
    value=os.environ.get("FACTOR_EXPLORER_DEMO") == "1",
    help="Made-up stocks with known loadings. Works offline; good for checking the maths.",
)

universe = load_universe(demo)
if universe is not None and not universe.empty:
    labels = [f"{r.ticker} · {r.name}" for r in universe.itertuples()]
    default = next((i for i, t in enumerate(universe["ticker"]) if t in ("AAPL", "DEMO-DRIFT")), 0)
    choice = st.sidebar.selectbox("Stock", labels, index=default)
    ticker = universe["ticker"].iloc[labels.index(choice)]
    sector = universe["sector"].iloc[labels.index(choice)]
else:
    st.sidebar.caption("Couldn't load the S&P 500 list, so type a ticker.")
    ticker = st.sidebar.text_input("Ticker", "AAPL").strip().upper()
    sector = None

set_keys = st.sidebar.multiselect(
    "Factor sets",
    options=list(FACTOR_SETS),
    default=["capm", "ff3", "carhart", "ff5"],
    format_func=lambda k: FACTOR_SETS[k].label,
)

freq = st.sidebar.radio(
    "Return frequency",
    ["monthly", "daily"],
    format_func=str.capitalize,
    help="Monthly is the academic convention and less noisy. Daily gives many more data points.",
)
this_year = pd.Timestamp.today().year
start_year = st.sidebar.slider("Start year", 1995, this_year - 3, this_year - 15)

if freq == "monthly":
    window = st.sidebar.slider("Rolling window (months)", 24, 120, 36, step=6)
else:
    window = st.sidebar.slider("Rolling window (trading days)", 63, 756, 252, step=21)

# ---------------------------------------------------------------- data

st.title("Factor exposure explorer")
st.caption(
    "Sandbox page for learning factor models. Regresses one stock's excess return on "
    "each chosen factor set: r − rf = α + β₁·F₁ + β₂·F₂ + … + ε."
)

if not set_keys:
    st.info("Pick at least one factor set in the sidebar.")
    st.stop()

try:
    french = load_french(freq, demo)
    etf_rets = load_etf_returns(demo) if "etf" in set_keys else None
    prices = load_prices(ticker, demo)
except Exception as exc:  # network or parsing failure
    st.error(f"Couldn't load data: {exc}")
    st.caption("Turn on synthetic demo data in the sidebar to try the page offline.")
    st.stop()

frames, rf = factor_frames(french, etf_rets, freq)
y = excess_returns(prices, rf, freq)
y = y[y.index >= f"{start_year}-01-01"]

results, errors = [], {}
for k in set_keys:
    if k not in frames:
        errors[k] = "No data."
        continue
    try:
        results.append(fit(k, y, frames[k], list(frames[k].columns), freq))
    except ValueError as exc:
        errors[k] = str(exc)
for k, msg in errors.items():
    st.warning(f"{FACTOR_SETS[k].label}: {msg}")
if not results:
    st.stop()

set_labels = {k: fs.label for k, fs in FACTOR_SETS.items()}
head = f"**{ticker}**" + (f" · {sector}" if sector else "")
last_factor_date = french.index.max()
note = f"{head} · {freq} returns from {y.index.min():%b %Y} to {last_factor_date:%b %Y}"
if prices.dropna().index.max() > last_factor_date + pd.offsets.MonthEnd(0):
    note += " · Ken French publishes factors with a lag of a month or two, so the latest prices are unused"
st.markdown(note + ".")

# ---------------------------------------------------------------- side by side

st.subheader("Exposures side by side")
st.caption(
    "Each cell is beta (t-stat). Newey-West t-stats; |t| above about 2 means the exposure is "
    "unlikely to be noise. Alpha is annualized. R² is the share of the stock's variance the set explains."
)
table = comparison_table(results, set_labels)
st.dataframe(table, width="stretch")

fig = go.Figure()
for i, r in enumerate(results):
    se = (r.betas / r.tstats[r.betas.index]).abs()
    fig.add_bar(
        name=set_labels[r.set_key],
        x=list(r.betas.index),
        y=r.betas.values,
        error_y=dict(type="data", array=(1.96 * se).values, thickness=1, width=3),
        marker_color=SET_COLORS[i % len(SET_COLORS)],
        hovertemplate="%{x}: %{y:.2f}<extra>" + set_labels[r.set_key] + "</extra>",
    )
fig.update_layout(
    barmode="group",
    height=380,
    margin=dict(l=10, r=10, t=30, b=10),
    yaxis_title="Beta (with 95% interval)",
    legend=dict(orientation="h", y=1.12),
    plot_bgcolor="white",
)
fig.add_hline(y=0, line_color="#999", line_width=1)
fig.update_yaxes(gridcolor="#eee")
st.plotly_chart(fig, width="stretch")

# ---------------------------------------------------------------- rolling

unit = "months" if freq == "monthly" else "trading days"
st.subheader(f"Rolling betas ({window} {unit})")
st.caption(
    "Each point is a regression over the trailing window ending that date. Watch how exposures drift "
    "as the business, the market or the stock's investor base changes."
)
tabs = st.tabs([set_labels[r.set_key] for r in results])
for tab, r in zip(tabs, results):
    with tab:
        rb = rolling_betas(y, frames[r.set_key], list(r.betas.index), window)
        if rb.empty:
            st.info(f"Not enough data for a {window}-{unit} window. Shorten the window or move the start year back.")
            continue
        f2 = go.Figure()
        for fac in r.betas.index:
            f2.add_scatter(
                x=rb.index, y=rb[fac], name=fac, mode="lines",
                line=dict(color=FACTOR_COLORS.get(fac), width=2),
            )
        f2.add_scatter(
            x=rb.index, y=rb["R2"], name="R²", mode="lines", yaxis="y2",
            line=dict(color="#bbb", width=1, dash="dot"),
        )
        f2.add_hline(y=0, line_color="#999", line_width=1)
        f2.update_layout(
            height=420,
            margin=dict(l=10, r=10, t=30, b=10),
            yaxis=dict(title="Beta", gridcolor="#eee"),
            yaxis2=dict(
                title="R²", overlaying="y", side="right", range=[0, 1],
                tickvals=[0, 0.25, 0.5, 0.75, 1], showgrid=False,
            ),
            legend=dict(orientation="h", y=1.1),
            plot_bgcolor="white",
            hovermode="x unified",
        )
        st.plotly_chart(f2, width="stretch")

# ---------------------------------------------------------------- help

with st.expander("What the factors mean"):
    for k in set_keys:
        fs = FACTOR_SETS[k]
        st.markdown(f"**{fs.label}.** {fs.blurb}")
    st.markdown("---")
    shown = []
    for r in results:
        shown += [f for f in r.betas.index if f not in shown]
    for f in [*shown, "alpha"]:
        st.markdown(f"- **{f}**: {FACTOR_GLOSSARY.get(f, '')}")

with st.expander("Things to try"):
    st.markdown(
        """
- Add factors one set at a time (CAPM → FF3 → Carhart → FF5) and watch alpha shrink and R² rise. Much of what looks like alpha under CAPM is exposure to another factor.
- Compare a tech name (NVDA, MSFT) with a bank (JPM) or a utility (DUK) on HML and RMW.
- Switch to daily returns: betas usually agree, t-stats get bigger because there are more points.
- Shorten the rolling window: the lines get noisier. That noise is why risk models shrink betas.
- The market beta moves less between sets than the smaller factors. The small factors are correlated with each other, so their betas trade places when you add or remove one.
"""
    )

st.caption(
    "Data: Kenneth R. French Data Library (factor returns), Yahoo Finance via yfinance (adjusted prices), "
    "Wikipedia (S&P 500 list). For learning only; not part of the desk's modules."
)
