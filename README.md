# Trader-s-Desk
A system that feeds the trader everything they need for informed decisions

## How the modules connect

Information flows down through three layers: the market layer says how aggressive to be and where to look, the portfolio constructor turns that into sector budgets and sleeves, and the stock layer fills each sleeve with names. This chart is copied from [docs/spec.md](docs/spec.md#how-the-modules-connect), which stays the source of truth.

```mermaid
flowchart TD
  subgraph Market layer
    M1[M1 Macro] & M2[M2 Sentiment] & M3[M3 Sectors] & M4[M4 Themes]
  end
  M1 & M2 & M3 & M4 --> M5[M5 Portfolio constructor]
  P[Investor profile] --> M5
  M5 -- investigation task per sleeve --> M6[M6 Stock picker]
  M6 -- ranked candidates --> M7[M7 Fundamental and valuation]
  M7 -- suggested sub-portfolio --> M5
  M1 -- 10y yield, credit spreads --> M7
  M8[M8 Catalyst and risk monitor] -- reopens thesis --> M7
```

See [docs/README.md](docs/README.md) for the full spec and design docs.

## Running the desk (M1 Macro, Phase 0 and 1)

Python 3.11 or later. From the repo root:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install --upgrade pip          # older pip cannot install a pyproject-only package in editable mode
pip install -e ".[dev]"

export FRED_API_KEY=...            # free key: https://fred.stlouisfed.org/docs/api/api_key.html
export ANTHROPIC_API_KEY=...       # for the monthly note; or `ant auth login`. Optional: without it the note is skipped

desk check --live                  # one real FRED call, to confirm the key and network
desk backfill                      # full vintage history for every catalog series (a few minutes)
desk enter ism 2026-11 48.2 --released 2026-12-01   # ISM PMI by hand; enter the last 27 months once
desk run m1                        # first run seeds 24 months, then prints today's verdict
desk dashboard                     # the Market page at http://localhost:8501
desk export                        # one row per month: phase, rules, inputs (CSV; --format parquet, --latest, --out)
```

Scheduled jobs (`desk schedule` prints a crontab, US Eastern): `desk nightly` at 06:30, `desk run m1 --weekly` on Thursdays, `desk run m1` on the first Friday and `desk run m1 --if-needed` the Monday after. Data lives in `./data` (git-ignored; set `DESK_DATA_DIR` to move it). `desk demo-db` builds a database of synthetic numbers to try the page without any keys, and `pytest` runs the tests offline.

Code map: `trader_desk/config/` holds the reviewed config (series catalog, classifier rules, settings), `store/` the DuckDB store and migrations, `ingest/` the FRED and manual-entry jobs, `engines/m1_macro/` the classifier, and `dashboard/` the Streamlit page. Behavior is described in [docs/design/m1-macro-and-data-layer.md](docs/design/m1-macro-and-data-layer.md).
