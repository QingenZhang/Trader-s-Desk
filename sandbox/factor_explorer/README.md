# Factor exposure explorer (sandbox)

A learning page, not one of the desk's modules. Pick one S&P 500 stock and one or more factor sets, and see its exposures side by side, plus rolling-window betas so you can watch them drift.

```bash
pip install -r sandbox/factor_explorer/requirements.txt
streamlit run sandbox/factor_explorer/app.py
```

Turn on **Use synthetic demo data** in the sidebar (or set `FACTOR_EXPLORER_DEMO=1`) to run it offline on made-up stocks with known loadings.

## What it does

For each chosen set it runs `r − rf = α + Σ βᵢ·Fᵢ + ε` and shows beta and t-stat per factor, annualized alpha, R², observation count and period. T-stats use Newey-West (HAC) standard errors. You can choose monthly or daily returns, a start year and the rolling window length.

| Set | Factors | Source |
| --- | --- | --- |
| CAPM | Mkt-RF | Ken French 3-factor file |
| Fama-French 3 | Mkt-RF, SMB, HML | Ken French 3-factor file |
| Carhart 4 | FF3 + MOM | Ken French 3-factor and momentum files |
| Fama-French 5 | Mkt-RF, SMB, HML, RMW, CMA | Ken French 5-factor (2x3) file |
| Custom: smart-beta ETFs | Mkt-RF, SIZE, VALUE, MOMENTUM, QUALITY, LOWVOL | iShares SIZE, VLUE, MTUM, QUAL, USMV, each minus SPY |

The custom set adds quality and low volatility, which the academic library doesn't publish, using free ETF prices. The ETFs are long-only, so each factor is the ETF's return minus SPY's. History starts around 2013, so this set covers a shorter period.

## Data (all free)

- Factor returns: [Kenneth R. French Data Library](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html), daily and monthly CSVs. Published with a lag of a month or two.
- Prices: Yahoo Finance through `yfinance`, dividend-adjusted.
- S&P 500 list: Wikipedia's constituents table. If it can't be loaded, the page shows a ticker box instead.

Downloads are cached in `sandbox/factor_explorer/.cache/explorer.duckdb` (factors for 7 days, prices for 12 hours). Delete the file to force a refresh.

## Files

- `app.py`: the Streamlit page.
- `factor_sets.py`: set definitions and the glossary.
- `data.py`: downloads, Ken French CSV parser, DuckDB cache, synthetic data.
- `prep.py`: builds per-set factor frames and excess returns.
- `model.py`: full-period OLS, rolling OLS and the comparison table.
- `tests/`: `pytest sandbox/factor_explorer/tests`.
