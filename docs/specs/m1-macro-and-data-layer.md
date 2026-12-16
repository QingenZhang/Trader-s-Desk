# Implementation spec: M1 Macro module and the shared data layer

Dec 11, 2026 · Troy · Companion to the [M1 design](../design/m1-macro-and-data-layer.md) · Build plan Phase 0 (foundation) and the M1 half of Phase 1

This spec says how to build what the design describes: table schemas, the series catalog, the rules file and its transforms, jobs and schedule, data checks, the Claude call and the tests. Behavior and the reasons for it live only in the design, referred to here as "design 6.5" and so on. Thresholds live only in the [classifier doc](../macro-cycle-classifier.md)'s Thresholds table. Once code exists, the committed config files and database migrations become the source for these shapes, and this spec points to them. Items marked **(guess)** are unverified assumptions.

**Code exists (Dec 16, 2026).** The package is in [`trader_desk/`](../../trader_desk/). Where this spec and the code differ on a shape, the committed files win: table shapes in [`store/migrations/`](../../trader_desk/store/migrations/), the series catalog in [`config/sources/fred.yaml`](../../trader_desk/config/sources/fred.yaml), the rules in [`config/rules/m1_classifier.yaml`](../../trader_desk/config/rules/m1_classifier.yaml), settings and schedule in [`config/settings.toml`](../../trader_desk/config/settings.toml). Sections 2, 8 and 9.2 now point there instead of repeating them. Decisions taken during the build are in section 12.

## 1. Project layout

Proposed package layout for the repo. Names are suggestions; the boundaries are the design.

```
trader_desk/
  config/
    settings.toml          # paths, schedule, API key env var names
    sources/fred.yaml      # series catalog (design 6.1)
    rules/m1_classifier.yaml   # thresholds and rule definitions (design 6.3)
  store/                   # DuckDB connection, migrations, point-in-time query helpers
  ingest/                  # one module per source: fred.py, alfred.py, manual.py, edgar.py, prices.py, universe.py
  engines/m1_macro/        # transforms, classifier, regime, persistence, alerts, note writer
  dashboard/               # Streamlit app; pages/01_market.py first
  cli.py                   # `desk ingest fred`, `desk run m1`, `desk backfill`, `desk check`
tests/
data/                      # git-ignored: desk.duckdb, raw/ landing files, logs/
```

- As built: `ingest/` has `fred.py`, `manual.py`, `checks.py`, `jobs.py` (job entry points) and `http.py`; ALFRED backfill is `fred.py` with the full date range; EDGAR, prices and universe ingest wait for their designs. `engines/m1_macro/` splits into `inputs`, `transforms`, `rules`, `classifier`, `persistence`, `alerts`, `calendar`, `note` and `runner`. The dashboard is one page, `dashboard/app.py`, with the data in `view.py` and the HTML in `render.py`. `demo.py` builds a synthetic database for trying the page offline (`desk demo-db`).
- One command per job (`desk ingest fred`, `desk run m1 --as-of 2026-12-05`) so cron, a GitHub Actions schedule later, and tests all call the same entry points.
- `data/` is never committed. The DuckDB file can be rebuilt from sources with `desk backfill`.
- Config files are committed and are the reviewed source for thresholds, series IDs and schedule.

## 2. Schemas

Source: [`trader_desk/store/migrations/001_init.sql`](../../trader_desk/store/migrations/001_init.sql). Migrations run in file order when a writer opens the database and are recorded in `schema_migrations`; a schema change is a new numbered file, never an edit to an applied one.

Tables: `series` (catalog plus FRED metadata), `observations` (point-in-time values, primary key `series_key, obs_date, realtime_start`), `ingest_runs`, `data_checks`, `verdicts` (the common verdict record), `m1_state`, `alerts`, `m1_run_calendar` (design 7), and the shared foundation tables `universe`, `prices_daily` and `fundamentals_facts`, created empty for later phases. Every table carries `ingested_at` and `ingest_run_id`.

The JSON columns of `verdicts`: `label` holds the confirmed phase, regime, raw phase, candidate, per-phase counts, regime detail and missing inputs; `confidence` holds rules met, total, no data, months in phase (or the nearest phase for Mid) and `catch_up`; `evidence` holds one entry per rule, `{rule_id, phase, status, conditions}`, each condition `{series_key, transform, month, value, threshold_key, threshold, op, status}`.

**Derived values are not stored.** Transforms (year-over-year, 3-month change, distance from a 12-month low and so on) are computed on the fly from `observations` by one transforms module that the classifier, the backtest and the dashboard all call. At about 30 series this takes milliseconds in DuckDB, it avoids a second copy that could drift from the raw data, and the dashboard's cache (design 4.1) means each result is computed once per ingest run. What a verdict actually used is still kept, in its `evidence` list.

## 3. Ingestion framework

Every job follows the same contract, so adding a source means writing one fetch-and-parse module:

1. **Plan**: read the series catalog and the last stored vintage date per series, then ask FRED's `series/vintagedates` endpoint for any vintage dates after it. A series with no new vintage is skipped, which also removes the need for guessed revision lookback windows.
2. **Fetch**: HTTP with a timeout, 3 retries with exponential backoff, and a client-side rate limiter. FRED allows 120 requests per minute per key ([rate-limit profile](https://apis.io/rate-limits/fred/fred-rate-limits/), not confirmed on a FRED-published page); the limiter is set to 60 per minute to leave headroom.
3. **Land**: write the raw response to `data/raw/`.
   For FRED this means `series/observations` with `output_type=1` and a real-time range from the first new vintage date (or FRED's earliest date for the backfill) to `9999-12-31`, so each value arrives with its own `realtime_start` and `realtime_end` (decided at build, section 12). The nightly pull and `alfred_backfill` are the same code with a different date range, so there is one ingest path. Code: [`ingest/fred.py`](../../trader_desk/ingest/fred.py).
4. **Parse and upsert**: turn each vintage into `observations` rows, oldest vintage first. A value that is new or differs from the current row opens a row with `realtime_start` = that vintage date and closes the previous row's `realtime_end` at the day before. The upsert is idempotent: running the same job twice adds nothing.
5. **Check**: run the data checks (section 6) for the touched series.
6. **Record**: write the `ingest_runs` row. A failure on one series marks the run `partial` and carries on with the others.

Secrets: the FRED API key and the Anthropic credentials come from environment variables named in `settings.toml`, never from committed files.

## 4. Jobs

| Job | Source | What it does |
| --- | --- | --- |
| `fred_nightly` | FRED API `series/vintagedates`, then `series/observations` with `output_type=1` and a real-time range | Pulls every new vintage (new and revised observations) for every catalog series, with real release dates |
| `fred_metadata` | FRED API `series` | Refreshes titles, units, last-updated dates weekly; flags discontinued series |
| `alfred_backfill` | Same calls as `fred_nightly`, over all vintage dates since the series began | One-off (and rerunnable) load of full vintage history for the backtest and for the first live load. Up to 2,000 vintage dates per JSON request ([FRED docs](https://fred.stlouisfed.org/docs/api/fred/series_observations.html)) |
| `manual_ism` | Dashboard form or `desk enter ism 2026-11 48.2 --released 2026-12-01` | Records ISM manufacturing PMI (design 6.2) |
| `universe_weekly` | SEC `company_tickers.json` plus the member list source | Phase 0 shared table; source choice deferred to the M3 design |
| `edgar_nightly` | SEC `companyfacts.zip` | Phase 0 shared table; detailed in the M7 design |

## 5. Refresh cadence

All times US Eastern. Scheduled with cron on Troy's machine for now (build plan decision). Jobs run one after another from a single `desk nightly` command so they never contend for the DuckDB writer.

| When | Job | Why then |
| --- | --- | --- |
| Daily 06:30 | `fred_nightly`, then data checks | FRED has the prior day's rates and spreads by then **(guess)**; also picks up any release from the day before |
| Thursday 10:00 | `m1` weekly check (fetches its inputs first) | Initial claims publish Thursday 08:30 ET, after the 06:30 pull, so the check runs its own fetch first; checks claims, spreads and the curve for early warnings and alert rules 3 to 5 |
| First Friday of the month, 10:00, and again the following Monday 06:45 | `m1` monthly run (fetches its inputs first) | The jobs report publishes 08:30 ET on most first Fridays. The Monday rerun runs only if Friday's verdict was provisional, Friday's run failed, or an input has a new vintage since; it replaces Friday's verdict as described in design 6.5.2 |
| After ISM release (first business day, 10:00 ET) | Reminder on the dashboard to enter the PMI | ISM is manual (design 6.2) |
| Sunday 07:00 | `fred_metadata`, `universe_weekly` | Low priority |

- **(guess)** Jobs-report dates shift (holidays, government shutdowns). The monthly run therefore keys off the payrolls series itself: it runs once `PAYEMS` has a new observation for the prior month, checked at each scheduled slot, rather than trusting the calendar.
- **Every `m1` run fetches before it evaluates.** `desk run m1` (monthly, weekly or redo) starts with the same ingest as `fred_nightly`, limited to the classifier inputs and `PAYEMS`, so it sees releases published after the 06:30 pull (payrolls at 08:30 on Friday, claims at 08:30 on Thursday). Only then does the monthly run check whether `PAYEMS` has the prior month. The fetch is the normal idempotent ingest (section 3), so running it twice in a morning adds nothing.
- If the machine is asleep at the scheduled time, the next run catches up because every job asks "what is new since the last stored value", not "what happened today".

## 6. Data quality checks

Run after each ingest; results go to `data_checks` and the top of the dashboard.

| Check | Rule | Severity |
| --- | --- | --- |
| Staleness | Latest `obs_date` older than `stale_after_days` for the series | warn |
| Gaps | A missing period inside the history of a monthly or weekly series | warn |
| Jumps | Change larger than 6 standard deviations of the series' own changes **(guess)** | warn |
| Discontinued | FRED metadata says the series ended, or its notes mention discontinuation | fail |
| Rule input missing | Any classifier input has no value for the as-of month | fail: the monthly run still writes a verdict, marks the affected rules "no data", applies the missing-data thresholds (design 6.4) and marks the verdict provisional when it matters |
| History truncation | Earliest available `obs_date` is later than the catalog's `history_start` | warn (this is how the ICE BofA change in design section 9 would have been caught) |

## 7. History and percentile helper

One store-level function used by every dashboard card (the spec's "every number shows its history" principle):

- **Input:** `series_key` (raw, or raw plus a named transform computed on the fly), `as_of`, lookback (`10y`, `20y`, or `full`).
- **Output:** the series up to `as_of` (point-in-time), latest value and its date, change over 1, 3 and 12 periods, percentile of the latest value within the lookback window, and min, median and max of the window.
- **Percentile definition:** share of observations in the window at or below the latest value, 0 to 100. Computed on the series' native frequency. **(guess)** 20 years is the default lookback for M1, because 10 years would sit entirely inside the post-2008 low-rate period.

## 8. Series catalog

Source: [`trader_desk/config/sources/fred.yaml`](../../trader_desk/config/sources/fred.yaml). It lists every series with its desk key, FRED ID, frequency, the rules that read it, its dashboard group and card transform, `history_start` and `stale_after_days`, plus `m1_run_inputs`, the series `desk run m1` refreshes before it evaluates. Classifier inputs: `unrate`, `sahm`, `claims_4wk`, `ism_mfg` (manual), `indpro`, `curve_10y3m`, `hy_oas`, `core_pce`, `fed_funds` (monthly `FEDFUNDS`; `DFF` is the daily card), `ust_2y`. Substitutes for the shadow variant and backtest: `baa_10y`, `baa`, `gs10`, `tb3ms`, `cfnai`. About 20 dashboard-only series and `usrec` for NBER shading.

Only `BAMLH0A0HYM2` is marked verified; the other IDs are **(guess)** until the first `desk ingest fred --metadata` run, which fails loudly on an unknown ID. `ism_mfg` carries `expected_month_lag: 1`: the rules expect last month's PMI on a jobs-report day, so a month not yet entered is "no data" (design 6.2) rather than falling back to the month before.

## 9. Rules configuration

The classifier doc's Thresholds table is the source of every number (design 6.3); `config/rules/m1_classifier.yaml` is its machine copy.

**How the YAML maps to the table.** The YAML holds a flat `thresholds` map whose keys and values are exactly the table's. Rules never contain a number; they name a key (`threshold: R3.level`). The parity test (section 11) therefore has two simple checks: the `thresholds` map equals the table, key for key and value for value, and every key a rule names exists in the map while every key in the map is named by at least one rule, regime, persistence or alert entry. Lookback windows that the prose fixes ("over 3 months", "12-month low", "52-week low") are part of the transform's name, not parameters; windows the table lists (`L3.inverted_months`, `L4.hikes_window_months`, `early.window_months`, `regime.window_months`) are referenced by key like any other number. The missing-data counts (`needs_with_missing`) are structural and live only in the YAML, as the classifier doc says.

### 9.1 Monthly values and transforms

- **Month m** depends on the series' frequency. Monthly and quarterly series: the latest month with a published value as of `as_of` (payrolls and unemployment are usually one month behind `as_of`, core PCE two). Daily series: the last complete calendar month before the month of `as_of`, so the partial current month is never used by a rule; on a jobs-report Friday that is the prior month. Weekly claims: the latest published week.
- **Daily series** (`hy_oas`, `curve_10y3m`, `ust_2y`) become monthly values by the calendar-month mean. A complete month with fewer than 10 daily values (a data outage, not the calendar) is missing. **Weekly claims** are used at their native weekly frequency (R2 says "52-week").
- **Monthly fed funds** uses `FEDFUNDS` (already a monthly mean); `DFF` is only for the daily card.
- Transforms, all computed on the fly (section 2). x(m-k) means the monthly value k months before m.

| Transform | Definition | Needs |
| --- | --- | --- |
| `level` | x(m) | x(m) |
| `change_3m` | x(m) - x(m-3) | x(m), x(m-3) |
| `level_3m_ago` | x(m-3) | x(m-3) |
| `yoy_pct` | 100 × (x(m) / x(m-12) - 1) | x(m), x(m-12) |
| `above_low_12m` | x(m) - min(x(m-11) … x(m)), in points | at least 10 of the 12 months, including x(m) |
| `above_low_3m` | x(m) - min(x(m-3) … x(m)), in points | all 4 months |
| `low_3m_is_low_12m` | true when min(x(m-3) … x(m)) equals min(x(m-11) … x(m)) | as `above_low_12m` |
| `pct_above_low_52w` | 100 × (x(w) / min(x(w-51) … x(w)) - 1) on the latest weekly value w | at least 48 of the 52 weeks, including x(w) |
| `inverted_within(n)` | true when any monthly value from x(m-n+1) to x(m) is below 0 | at least n - 2 of the n months |
| `rise_from_low(n)` | x(m) - min(x(m-n) … x(m)), in points | at least n - 2 of the n + 1 months, including x(m) |
| `fed_action` | with k = `regime.window_months`: `tightening` if fed funds x(m) - x(m-k) ≥ `regime.move`, `easing` if ≤ -`regime.move`, else `on_hold` | x(m), x(m-k) |

A transform whose "Needs" are not met returns no data.

### 9.2 The rules file

Source: [`trader_desk/config/rules/m1_classifier.yaml`](../../trader_desk/config/rules/m1_classifier.yaml) (version 0.2), written from this section's original text. It holds the flat `thresholds` map, the phases with their rules, `needs` and `needs_with_missing`, persistence, regime, alerts and `variants` (shadow `enabled: false` until Phase 2). A shadow variant with `thresholds: rescaled` refuses to run until its rescaled thresholds are listed under `variants.shadow.thresholds`.

- Operators are `gt`, `gte`, `lt`, `lte`, `eq`, `ne` and `is_true`, plus `any` and `all`. Adding a transform or operator is a code change ([`engines/m1_macro/transforms.py`](../../trader_desk/engines/m1_macro/transforms.py)); changing a number is a config change in both the YAML and the classifier doc's table.
- Each condition records its series, transform, month, value and threshold, which become the verdict's evidence list.

## 10. Claude note call

Behavior is in design 5. Request settings:

- Model `claude-opus-5-5` through the Messages API with the official Python SDK. Effort `low` via `output_config.effort`; thinking is left at its default (it cannot be turned off on this model).
- Structured output via `output_config.format` with a JSON schema of two required fields: `note` (string, at most 120 words) and `rules_mentioned` (array of rule IDs).
- Server-side refusal fallback: beta `server-side-fallback-2026-07-01` with `fallbacks: "default"`. Check `stop_reason` before reading content; on `refusal` or any error, write `note = null`.
- After the call, drop the note if any ID in `rules_mentioned` is not in the verdict's evidence.
- Credentials from the environment variable named in `settings.toml`. Tests mock the call (section 11).

## 11. Testing

| Layer | Tests |
| --- | --- |
| Point-in-time store | A job can write while the dashboard process has served a page (no connection left open); the writer waits and then fails cleanly if a reader holds the file; revision handling (a changed value closes the old row and opens a new one), idempotent reruns, "as of" queries return the value known on that date and not a later revision |
| Ingestion | Vintage handling: a recorded response with two vintages of the same month produces two rows with the right `realtime_start` dates, and a value is never stamped with the fetch date; parsing of recorded FRED responses (fixtures saved from real calls, including `.` missing values and revisions); retry and rate limiter behavior with a fake clock; partial failure marks the run `partial` and keeps other series |
| Transforms | Each transform in design section 9.1 against hand-computed values, including the "Needs" cases that return no data (a month missing inside a window, fewer than 10 daily values) |
| Rules | One test per rule at, just above and just below its threshold; three-valued `any`/`all` (design 6.3.1), including R4 with ISM missing but industrial production up, which must be "not met"; the L4 and L5 readings in design 6.3.2, including a Fed that hiked 1.5 then cut 0.5 (L4 met only while not easing) and a spread that widened off a low older than 3 months (L5 not met) |
| Phase selection | Order (Recession wins over Late when both qualify), Early only within 18 months of a Recession, Mid default; each `needs_with_missing` entry, `unknown` falling through as provisional, and a missing rule that could not have changed the answer leaving the verdict non-provisional |
| Backtest calendar | `m1_run_calendar` picks the first `PAYEMS` vintage holding the prior month, falls back to the first Friday only where no vintage exists, and the backtest's data for a month matches what a live run on that date would see |
| Persistence | Table in design 6.5 as cases, including the Sahm immediate exit, a missed month, and a provisional run that cannot complete a confirmation |
| First run | On an empty `m1_state`, the first run seeds 24 months as `seed` rows with no alerts or notes, then writes the current month; the headline shows a confirmed phase on day one; a second run does not seed again |
| Catch-up and fetch | A run after a skipped month first fills that month at its historical date, delivers no alerts for it, then runs the current month; every `m1` run calls the ingest before evaluating, and a Friday run whose fixture adds payrolls at 08:30 sees them |
| Month rule | On a first-Friday `as_of`, daily inputs use the prior complete month and never the partial current one; a complete month with fewer than 10 values is no data |
| Redo | Redoing the latest month twice gives the same official verdict and state as once; the candidate count advances at most once per month; an older month cannot be redone; the Monday rerun is skipped when Friday was complete and nothing new arrived; an alert reached again is not refired; an alert the redo no longer supports is retracted |
| Regime | Fed-action cases, market-path override when they disagree |
| Variants | With `shadow.enabled: false`, a run writes only the primary verdict and the page shows the placeholder line; with a fixture that enables it, one live run writes a primary and a shadow verdict; the swap uses the substitute series and rescaled thresholds; only primary raises alerts or requests a note; a phase disagreement shows on the page but fires nothing |
| Alerts | Each rule fires once on its transition, not while the condition holds, and re-arms as specified; backtest runs never deliver |
| Config parity | The YAML's `thresholds` map equals the Thresholds table in `docs/macro-cycle-classifier.md` key for key and value for value; every key a rule, regime, persistence or alert entry names exists in the map; every map key is named at least once; no rule contains a literal number. The prose rule lines are not parsed |
| Golden months | Five or six historical months with known inputs (for example a month inside 2008 and one in mid-2019) produce the expected raw phase; inputs are stored as fixtures so the test needs no network **(guess: which months; chosen when implementing)** |
| Claude note | The call is mocked in tests; one test checks a note mentioning a rule not in the evidence is rejected; a failed call leaves `note` null and the run succeeds |
| Dashboard | A smoke test renders the page against a fixture database without errors |

No test calls FRED or the Claude API. A separate `desk check --live` command does one real FRED call and one metadata check for manual use.

**Milestone checks from the build plan:** M1.1 is met when every catalog series loads with history and percentile; M1.2 when `desk run m1` prints "phase, regime, n of m rules, months in phase" and matches a hand check of the rules on that month's data; M1.4 when the page in design 6.8 renders from the store.

## 12. Decisions taken during the build

These came out of the readiness reviews and the build (Dec 16, 2026). None changes behavior in the design.

- **FRED request shape.** `output_type=1` with a real-time range, not `output_type=2`. Each value comes with its own `realtime_start` and `realtime_end`, which map straight onto `observations`, and daily series stay small. FRED clips `realtime_start` to the query window, so the upsert treats a version whose value matches the stored row as a no-op; clipping never rewrites a release date. A series FRED reports as not in ALFRED falls back to current values stamped with the fetch date.
- **Dates are FRED's (US Eastern).** Every default "today" (run date, real-time params, checks, the page) comes from [`clock.py`](../../trader_desk/clock.py), not the machine's local date, so a machine ahead of New York never sends FRED a real-time date in its future. A series already holding today's vintage is not asked about newer ones. The vintage check asks from the last stored vintage, not the day after, because FRED answers an empty `series/vintagedates` range with HTTP 500. `desk --debug` prints each request URL with the key masked. If the vintage list fails on FRED's side (5xx), the nightly fetches from the day after the last stored vintage instead of skipping the series. Long-range requests are split into windows of 1,900 vintages (FRED's limit is 2,000).
- **`desk export`** writes one row per official month (verdict, rule statuses, input values as known at the run, or at the latest vintage with `--latest`) to CSV or Parquet through a read-only connection ([`export.py`](../../trader_desk/export.py)). Not in the design; added at Troy's request for analysis outside the desk.
- **Phase 0 gate.** Narrowed to FRED for now: `universe`, `prices_daily` and `fundamentals_facts` exist with their columns but nothing fills them until the M3 and M7 designs settle their sources. The build plan's gate text still mentions the S&P 500 list; that is Troy's call to update.
- **Weekly alert state.** Derived each time from the `alerts` table and the point-in-time inputs, not stored ([`alerts.py`](../../trader_desk/engines/m1_macro/alerts.py)).
- **Monday rerun trigger.** "An input has a new vintage since Friday" is read as "a rule input (series, month, value) differs from Friday's evidence", because daily inputs get a new vintage every day and would otherwise trigger a rerun every Monday.
- **Provisional on a reduced threshold.** A phase that wins only on its `needs_with_missing` threshold (for example Late at 2 of 3 with two rules missing) is marked provisional, since full data could have said otherwise (classifier doc: "a verdict that missing data could have changed is shown as provisional").
- **Months in phase** count from the first month of the confirmed candidate run, not the month the confirmation completed.
- **Claude note.** `client.beta.messages.create` with beta `server-side-fallback-2026-07-01` and `fallbacks: "default"`, `output_config.effort: low`, a JSON schema output. Requests go out after the database connection is closed.
- **Golden months** are December 2008 (Recession), June 2019 (Mid, with L3 and L4 met) and July 2009 (Early rules qualify, Recession wins on order). Their inputs are approximate values typed from memory, not ALFRED downloads, because the build sandbox cannot reach FRED; refresh them when Phase 2 loads real vintages.
- **FRED fixtures** in `tests/fixtures/fred/` follow FRED's documented JSON shape but were written by hand for the same reason. Record real ones with a key and keep the file names.
