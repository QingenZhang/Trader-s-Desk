# Design: M1 Macro module and the shared data layer

Dec 10, 2026 · Troy · Status: draft for review · Build plan Phase 0 (foundation) and the M1 half of Phase 1

This is the detailed design for the first two things the build plan builds: the shared data layer every module uses, and the M1 Macro dashboard with the cycle classifier as its headline. It is written so a later thread can implement it without asking questions. It contains no implementation code; table schemas and config examples are part of the design. Items marked **(guess)** are unverified assumptions, and **(open)** items need Troy's decision. Everything else was either decided by Troy or checked against a source on 2026-12-10.

Related docs: [spec](../spec.md), [classifier rules](../macro-cycle-classifier.md), [investor profile weights](../investor-profile-weights.md), [build plan](../build-plan.md).

## 1. Summary

- **One Python package, one DuckDB file.** Ingest jobs write raw observations to DuckDB with the date each value became known (point-in-time). Engines read the store and write verdict records back. Streamlit reads only the store. Nothing calls anything else directly.
- **M1 pulls about 30 FRED series nightly** plus one manually entered series (ISM manufacturing PMI). The classifier runs from a YAML rules file that mirrors the classifier doc exactly, so a threshold change is a config change, reviewed in a PR.
- **Persistence and alerts are a small state machine** stored in the database: a candidate phase must hold for 2 monthly runs to be confirmed, Sahm triggers Recession at once, and the five alert rules fire only on transitions.
- **Claude writes one short paragraph per monthly run** explaining what changed (Claude API, as Troy decided). The verdict itself is always rule-based; the paragraph never changes it.
- **Two findings change the classifier doc** (section 9): FRED now keeps only 3 years of the ICE BofA high-yield spread, and ISM PMI history is not freely downloadable. Both break the 1970-onward backtest as written, and both have substitutes.
- **Two classifier variants run side by side** (section 6.9): the *primary* variant uses the live inputs and drives the headline; the *shadow* variant swaps in the substitutes and is the one the backtest validates. Once the Phase 2 backtest has fitted the shadow's thresholds, every monthly run writes both and the dashboard flags when they disagree, so the untested live thresholds are checked against a backtested twin. Until then only the primary runs.

## 2. Scope

**In scope:** project layout, storage, point-in-time model, schemas, ingestion framework and jobs for FRED/ALFRED and manual entry, refresh schedule, data quality checks, the history and percentile helper, the verdict record, M1 series catalog and transforms, classifier and rate regime implementation, persistence, alert rules, the M1 dashboard page, the Claude-written monthly note, testing, and the hooks the Phase 2 backtest needs.

**Shared foundation pieces specified only to the level other modules need now:** the S&P 500 universe table, the price store and the SEC EDGAR ingest. Their columns are fixed here so later designs plug in; their source details belong to the M2, M3 and M7 designs.

**Out of scope:** M2 sentiment (Fear & Greed stays a placeholder, per Troy), the backtest itself (Phase 2; only its hooks are here), hosting, and the alert channel (still open, section 10).

**Decisions carried in:** Python, DuckDB, Streamlit, local first; free data only; S&P 500 only; no technicals; alerts only for major macro changes; Claude API for written parts; profile numbers as drafted.

## 3. Project layout

Proposed package layout for the repo. Names are suggestions; the boundaries are the design.

```
trader_desk/
  config/
    settings.toml          # paths, schedule, API key env var names
    sources/fred.yaml      # series catalog (section 6.1)
    rules/m1_classifier.yaml   # thresholds and rule definitions (section 6.3)
  store/                   # DuckDB connection, migrations, point-in-time query helpers
  ingest/                  # one module per source: fred.py, alfred.py, manual.py, edgar.py, prices.py, universe.py
  engines/m1_macro/        # transforms, classifier, regime, persistence, alerts, note writer
  dashboard/               # Streamlit app; pages/01_market.py first
  cli.py                   # `desk ingest fred`, `desk run m1`, `desk backfill`, `desk check`
tests/
data/                      # git-ignored: desk.duckdb, raw/ landing files, logs/
```

- One command per job (`desk ingest fred`, `desk run m1 --as-of 2026-12-05`) so cron, a GitHub Actions schedule later, and tests all call the same entry points.
- `data/` is never committed. The DuckDB file can be rebuilt from sources with `desk backfill`.
- Config files are committed and are the reviewed source for thresholds, series IDs and schedule.

## 4. Data layer

### 4.1 Storage

- **DuckDB file** `data/desk.duckdb` holds every table below. DuckDB allows either one process with a read-write connection or several processes with read-only connections, but not both at the same time. A dashboard that keeps a read-only connection open would therefore block every scheduled job from writing. The rules that follow from this:
  - **No long-lived connections.** Every process, the dashboard included, opens a connection for one unit of work and closes it. One helper in `store/` (`with store.read():` / `with store.write():`) is the only way to get a connection.
  - **Dashboard reads are short and cached.** Each page load opens a read-only connection, runs its queries, closes it, and caches the results in Streamlit (`st.cache_data`) keyed by the latest `ingest_run_id`, so most page views never touch the file.
  - **Writers wait briefly.** `store.write()` takes a lock file (`data/desk.lock`) and retries the open for up to 60 seconds if a reader holds the file, then fails the job with a clear message. Jobs already run one after another from `desk nightly`, so writers never compete with each other.
  - **Dashboard writes** (the ISM entry box) go through the same `store.write()` helper, so they wait for a running job instead of colliding with it.
  - If contention ever shows up in practice, the fallback is for jobs to write to `desk.duckdb` and copy it to `desk_read.duckdb` at the end of each run, with the dashboard reading only the copy.
- **Raw landing files**: each fetch also saves the raw API response under `data/raw/<source>/<yyyy-mm-dd>/` (JSON or CSV, gzip). That makes a bad parse fixable without refetching, and keeps an audit trail. Old raw files can be pruned after 90 days **(guess)**.
- **Parquet** is used only for large bulk sources later (EDGAR company facts, daily prices for 500 names), queried by DuckDB in place. M1 needs none.

### 4.2 Point-in-time model

Every stored value carries three dates, so any past run can be replayed with only what was known then:

| Field | Meaning | Example (October payrolls) |
| --- | --- | --- |
| `obs_date` | The period the value describes (first day of the period for monthly and quarterly data) | 2026-10-01 |
| `realtime_start` | First date this value was known (the release or vintage date) | 2026-11-06 |
| `realtime_end` | Last date it was the current value; `9999-12-31` while still current | 2026-12-04 (revised in the next report) |

- A revision does not overwrite anything. The old row gets its `realtime_end` closed, and a new row starts.
- "Latest" queries use `realtime_end = '9999-12-31'`. "As of date D" queries use `realtime_start <= D AND realtime_end >= D`. Both live in one helper in `store/` so no engine writes this SQL by hand.
- `realtime_start` always comes from FRED's vintage dates, for the nightly pull and the backfill alike. A plain `series/observations` call does not give release dates: with no real-time parameters FRED treats the request as "as of today" and stamps every value with today's date. So every FRED job asks for vintages explicitly (4.4), and `realtime_start` is the vintage date on which FRED first showed that value. For most series this is the official release day; where FRED posted late, it is the posting day, which is the conservative choice for point-in-time replay.
- Manually entered values (ISM) use the official release date as `realtime_start`, not the entry date, and record the entry date separately.

### 4.3 Schemas

Core tables. Types are DuckDB types. Every table also gets `ingested_at TIMESTAMP` and `ingest_run_id` (not repeated below).

**`series`**: one row per series the desk knows about. Loaded from `config/sources/fred.yaml`.

| Column | Type | Notes |
| --- | --- | --- |
| `series_key` | VARCHAR PK | Desk-internal name, such as `unrate`; stable even if the source ID changes |
| `source` | VARCHAR | `fred`, `manual`, `derived` |
| `source_id` | VARCHAR | FRED ID such as `UNRATE`; null for derived |
| `title`, `units` | VARCHAR | From FRED metadata |
| `frequency` | VARCHAR | `d`, `w`, `m`, `q` |
| `seasonal_adj` | VARCHAR | `SA`, `NSA`, `SAAR` |
| `module` | VARCHAR | Owning module (`m1`); shared series list several |
| `history_start` | DATE | First observation available |
| `stale_after_days` | INTEGER | Freshness limit for data checks (section 4.7) |
| `notes` | VARCHAR | Free text, including licence notes |

**`observations`**: every raw value, point-in-time.

| Column | Type | Notes |
| --- | --- | --- |
| `series_key` | VARCHAR | FK to `series` |
| `obs_date` | DATE | Period start |
| `value` | DOUBLE | Null allowed (FRED's `.` for missing) |
| `realtime_start` | DATE | See 4.2 |
| `realtime_end` | DATE | See 4.2 |
| `entered_by` | VARCHAR | `fred`, `alfred`, `manual:<name>` |

Primary key `(series_key, obs_date, realtime_start)`. Index on `(series_key, realtime_end)` for latest-value reads.

**Derived values are not stored.** Transforms (year-over-year, 3-month change, distance from a 12-month low and so on) are computed on the fly from `observations` by one transforms module that the classifier, the backtest and the dashboard all call. At about 30 series this takes milliseconds in DuckDB, it avoids a second copy that could drift from the raw data, and the dashboard's cache (4.1) means each result is computed once per ingest run. What a verdict actually used is still kept, in its `evidence` list.

**`ingest_runs`**: one row per job execution.

| Column | Type | Notes |
| --- | --- | --- |
| `ingest_run_id` | VARCHAR PK | ULID |
| `job` | VARCHAR | `fred_nightly`, `alfred_backfill`, `manual_ism` |
| `started_at`, `finished_at` | TIMESTAMP | |
| `status` | VARCHAR | `ok`, `partial`, `failed` |
| `rows_new`, `rows_revised` | INTEGER | |
| `errors` | JSON | Per-series errors |

**`data_checks`**: one row per check result per run (`check_name`, `series_key`, `severity` = `info`/`warn`/`fail`, `message`, `run_id`). The dashboard shows open warnings at the top of the page.

**`verdicts`**: the common record every engine writes (the build plan's "verdict record").

| Column | Type | Notes |
| --- | --- | --- |
| `verdict_id` | VARCHAR PK | ULID |
| `module` | VARCHAR | `m1` |
| `as_of` | DATE | Data cut-off the run used |
| `run_kind` | VARCHAR | `monthly`, `weekly_check`, `seed` (6.5.1), `backtest` |
| `run_month` | DATE | First day of the jobs-report month the run belongs to; null for weekly checks (6.5.2) |
| `superseded_by` | VARCHAR | `verdict_id` of the redo that replaced this verdict; null for the official one. One official row per `module`, `run_kind`, `variant`, `run_month` |
| `variant` | VARCHAR | `primary` (live inputs) or `shadow` (substitute inputs), section 6.9; null for modules without variants |
| `headline` | VARCHAR | "Late cycle, On hold" |
| `label` | JSON | Machine-readable: `{"phase":"late","regime":"on_hold"}` |
| `confidence` | JSON | `{"rules_met":4,"rules_total":5,"rules_no_data":0,"months_in_phase":7}` |
| `provisional` | BOOLEAN | True when any rule lacked data and that could have changed the raw phase (6.4) |
| `evidence` | JSON | One entry per rule: `{rule_id, status, conditions}`, where `status` is `met`, `not_met` or `no_data` (6.3.2) and `conditions` lists each part as `{series_key, transform, month, value, threshold_key, threshold, status}`. A missing input has `value` null and `status` `no_data` |
| `note` | VARCHAR | Claude-written paragraph; null if the call failed |
| `config_hash` | VARCHAR | Hash of the rules YAML used, so old verdicts stay explainable after a threshold change |
| `created_at` | TIMESTAMP | |

**`m1_state`**: the classifier's persistence state, one row per monthly run and variant (section 6.5): `run_month`, `as_of`, `variant`, `verdict_id`, `superseded` (boolean; one official row per `run_month` and variant, 6.5.2), `raw_phase`, `candidate_phase`, `candidate_count`, `confirmed_phase`, `confirmed_since`, `regime`, `regime_since`, `run_kind`.

**`alerts`**: `alert_id`, `rule_id`, `run_month`, `verdict_id`, `fired_at`, `as_of`, `before` (JSON), `after` (JSON), `message`, `m5_impact` (text), `delivered_via`, `delivered_at`, `acknowledged_at`, `retracted_at`, `retracted_reason`. At most one alert per `rule_id` and `run_month` for monthly rules (6.5.2).

**Shared foundation tables** (columns fixed now, filled by later phases):

- `universe`: `ticker`, `cik`, `name`, `gics_sector`, `gics_industry`, `added_date`, `removed_date`, `source`, `as_of`. Membership is stored as dated rows from day one, so survivorship history accumulates (the build plan's risk table).
- `prices_daily`: `ticker`, `date`, `close`, `adj_close`, `volume`, `source`. Lives in Parquet once it holds 500 names.
- `fundamentals_facts`: `cik`, `tag`, `unit`, `period_start`, `period_end`, `fiscal_period`, `form`, `filed_date`, `value`, `accession`. `filed_date` is the point-in-time date. Detailed in the M7 design.

### 4.4 Ingestion framework

Every job follows the same contract, so adding a source means writing one fetch-and-parse module:

1. **Plan**: read the series catalog and the last stored vintage date per series, then ask FRED's `series/vintagedates` endpoint for any vintage dates after it. A series with no new vintage is skipped, which also removes the need for guessed revision lookback windows.
2. **Fetch**: HTTP with a timeout, 3 retries with exponential backoff, and a client-side rate limiter. FRED allows 120 requests per minute per key ([rate-limit profile](https://apis.io/rate-limits/fred/fred-rate-limits/), not confirmed on a FRED-published page); the limiter is set to 60 per minute to leave headroom.
3. **Land**: write the raw response to `data/raw/`.
   For FRED this means `series/observations` with `vintage_dates` set to the new vintage dates (up to 2,000 per JSON request) and `output_type=2`, so each value arrives tagged with the vintage it belongs to. The nightly pull and `alfred_backfill` are the same code with a different date range, so there is one ingest path.
4. **Parse and upsert**: turn each vintage into `observations` rows, oldest vintage first. A value that is new or differs from the current row opens a row with `realtime_start` = that vintage date and closes the previous row's `realtime_end` at the day before. The upsert is idempotent: running the same job twice adds nothing.
5. **Check**: run the data checks (4.7) for the touched series.
6. **Record**: write the `ingest_runs` row. A failure on one series marks the run `partial` and carries on with the others.

Secrets: the FRED API key and the Anthropic credentials come from environment variables named in `settings.toml`, never from committed files.

### 4.5 Jobs

| Job | Source | What it does |
| --- | --- | --- |
| `fred_nightly` | FRED API `series/vintagedates`, then `series/observations` with `vintage_dates` | Pulls every new vintage (new and revised observations) for every catalog series, with real release dates |
| `fred_metadata` | FRED API `series` | Refreshes titles, units, last-updated dates weekly; flags discontinued series |
| `alfred_backfill` | Same calls as `fred_nightly`, over all vintage dates since the series began | One-off (and rerunnable) load of full vintage history for the backtest and for the first live load. Up to 2,000 vintage dates per JSON request ([FRED docs](https://fred.stlouisfed.org/docs/api/fred/series_observations.html)) |
| `manual_ism` | Dashboard form or `desk enter ism 2026-11 48.2 --released 2026-12-01` | Records ISM manufacturing PMI (section 6.2) |
| `universe_weekly` | SEC `company_tickers.json` plus the member list source | Phase 0 shared table; source choice deferred to the M3 design |
| `edgar_nightly` | SEC `companyfacts.zip` | Phase 0 shared table; detailed in the M7 design |

### 4.6 Refresh cadence

All times US Eastern. Scheduled with cron on Troy's machine for now (build plan decision). Jobs run one after another from a single `desk nightly` command so they never contend for the DuckDB writer.

| When | Job | Why then |
| --- | --- | --- |
| Daily 06:30 | `fred_nightly`, then data checks | FRED has the prior day's rates and spreads by then **(guess)**; also picks up any release from the day before |
| Thursday 10:00 | `m1` weekly check (fetches its inputs first) | Initial claims publish Thursday 08:30 ET, after the 06:30 pull, so the check runs its own fetch first; checks claims, spreads and the curve for early warnings and alert rules 3 to 5 |
| First Friday of the month, 10:00, and again the following Monday 06:45 | `m1` monthly run (fetches its inputs first) | The jobs report publishes 08:30 ET on most first Fridays. The Monday rerun runs only if Friday's verdict was provisional, Friday's run failed, or an input has a new vintage since; it replaces Friday's verdict as described in 6.5.2 |
| After ISM release (first business day, 10:00 ET) | Reminder on the dashboard to enter the PMI | ISM is manual (section 6.2) |
| Sunday 07:00 | `fred_metadata`, `universe_weekly` | Low priority |

- **(guess)** Jobs-report dates shift (holidays, government shutdowns). The monthly run therefore keys off the payrolls series itself: it runs once `PAYEMS` has a new observation for the prior month, checked at each scheduled slot, rather than trusting the calendar.
- **Every `m1` run fetches before it evaluates.** `desk run m1` (monthly, weekly or redo) starts with the same ingest as `fred_nightly`, limited to the classifier inputs and `PAYEMS`, so it sees releases published after the 06:30 pull (payrolls at 08:30 on Friday, claims at 08:30 on Thursday). Only then does the monthly run check whether `PAYEMS` has the prior month. The fetch is the normal idempotent ingest (4.4), so running it twice in a morning adds nothing.
- If the machine is asleep at the scheduled time, the next run catches up because every job asks "what is new since the last stored value", not "what happened today".

### 4.7 Data quality checks

Run after each ingest; results go to `data_checks` and the top of the dashboard.

| Check | Rule | Severity |
| --- | --- | --- |
| Staleness | Latest `obs_date` older than `stale_after_days` for the series | warn |
| Gaps | A missing period inside the history of a monthly or weekly series | warn |
| Jumps | Change larger than 6 standard deviations of the series' own changes **(guess)** | warn |
| Discontinued | FRED metadata says the series ended, or its notes mention discontinuation | fail |
| Rule input missing | Any classifier input has no value for the as-of month | fail: the monthly run still writes a verdict, marks the affected rules "no data", applies the missing-data thresholds (6.4) and marks the verdict provisional when it matters |
| History truncation | Earliest available `obs_date` is later than the catalog's `history_start` | warn (this is how the ICE BofA change in section 9 would have been caught) |

### 4.8 History and percentile helper

One store-level function used by every dashboard card (the spec's "every number shows its history" principle):

- **Input:** `series_key` (raw, or raw plus a named transform computed on the fly), `as_of`, lookback (`10y`, `20y`, or `full`).
- **Output:** the series up to `as_of` (point-in-time), latest value and its date, change over 1, 3 and 12 periods, percentile of the latest value within the lookback window, and min, median and max of the window.
- **Percentile definition:** share of observations in the window at or below the latest value, 0 to 100. Computed on the series' native frequency. **(guess)** 20 years is the default lookback for M1, because 10 years would sit entirely inside the post-2008 low-rate period.

## 5. Claude API use in M1

Troy decided to use the Claude API for written parts. M1's written part is small:

- **What it writes:** a note of at most 120 words per monthly run, and per alert, explaining what changed since the last run and which rules moved, in plain language. It may not change the verdict and may not give investment advice.
- **Input:** the current and previous verdict records, the evidence lists, and the values of the changed indicators. No free web content, so the note is grounded only in stored data.
- **Model and settings:** `claude-opus-5-5` (the current default model), effort `low` because the task is short and fully specified, structured output with fields `note` and `rules_mentioned`, and the server-side refusal fallback (`fallbacks: "default"`) turned on. A check after the call confirms every rule it mentions exists in the evidence; otherwise the note is dropped.
- **Cost:** about 12 calls a year plus alerts, a few thousand tokens each, so well under a dollar a year at current prices **(guess)**.
- **Failure:** if the call fails, the verdict is written with `note = null` and the dashboard shows the rule checklist only. The monthly run never fails because of the note.
- **Backtest:** no notes are generated for backtest runs.

## 6. M1 Macro module

### 6.1 Series catalog

The classifier's nine inputs first, then the dashboard-only series the spec lists. FRED IDs were taken from the classifier doc and the spec; the ones marked "verified" were checked on FRED on 2026-12-10, the rest are **(guess)** until the first `fred_metadata` run confirms them (the job fails loudly on any unknown ID).

**Classifier inputs**

| Key | Indicator | Source ID | Freq | Used by rules | Notes |
| --- | --- | --- | --- | --- | --- |
| `unrate` | Unemployment rate | `UNRATE` | m | E2, L1 | |
| `sahm` | Sahm rule, real-time | `SAHMREALTIME` | m | R1, alert 3 | Already real-time by construction |
| `claims_4wk` | Initial claims, 4-week average | `IC4WSA` | w | R2 | |
| `ism_mfg` | ISM manufacturing PMI | manual | m | R4, E1 | Not on FRED since 2016 ([FRED notice](https://news.research.stlouisfed.org/2016/06/institute-for-supply-management-data-to-be-removed-from-fred/)) |
| `indpro` | Industrial production | `INDPRO` | m | R4 | |
| `curve_10y3m` | 10-year minus 3-month Treasury | `T10Y3M` | d | E3, L3, alert 4 | Daily from 1982 **(guess)**; monthly average used by rules |
| `hy_oas` | ICE BofA US high-yield spread | `BAMLH0A0HYM2` | d | R3, E4, L5, alert 5 | Verified: FRED keeps only the last 3 years since April 2026 ([FRED series page](https://fred.stlouisfed.org/series/BAMLH0A0HYM2/analysis-correlation-spy-vol)); internal use only per ICE's terms. See section 9 |
| `core_pce` | Core PCE price index | `PCEPILFE` | m | L2 | Year-over-year computed by the engine |
| `fed_funds` | Effective fed funds rate | `DFF` (daily), `FEDFUNDS` (monthly) | d, m | L4, regime | |
| `ust_2y` | 2-year Treasury yield | `DGS2` | d | Regime (market path proxy) | Build plan picked "2-year minus fed funds" as the proxy |

**Substitute inputs** (approved for the backtest; also used live by the shadow variant, section 6.9. The primary variant keeps the inputs above)

| Key | Indicator | Source ID | Replaces | Notes |
| --- | --- | --- | --- | --- |
| `baa_10y` | Moody's Baa yield minus 10-year Treasury | `BAA10Y` (daily), or `BAA` minus `GS10` (monthly, longer) | `hy_oas` before its 3-year window | Investment-grade, not high-yield; thresholds must be rescaled **(guess)** |
| `cfnai` | Chicago Fed National Activity Index | `CFNAI` | `ism_mfg` history | Free from 1967 **(guess)**; a broad activity index, not a survey |
| `curve_gs10_tb3ms` | 10-year minus 3-month, monthly | `GS10` minus `TB3MS` | `curve_10y3m` before 1982 | |

**Dashboard-only series** (spec's M1 list; shown as cards, not used by rules)

| Group | Series (source ID) |
| --- | --- |
| Growth | Real GDP growth (`A191RL1Q225SBEA`), retail sales (`RSAFS`), ISM services (manual, optional) |
| Labor | Nonfarm payrolls (`PAYEMS`, also the monthly-run trigger) |
| Inflation | CPI (`CPIAUCSL`), core CPI (`CPILFESL`), 5-year breakeven (`T5YIE`) |
| Rates | 10-year yield (`DGS10`), 10y minus 2y (`T10Y2Y`), real 10-year yield (`DFII10`) |
| Liquidity and credit | Fed balance sheet (`WALCL`), M2 (`M2SL`), investment-grade spread (`BAMLC0A0CM`, same ICE 3-year limit), NFCI (`NFCI`) |
| Other | Dollar index (`DTWEXBGS`), WTI oil (`DCOILWTICO`), corporate profits (`CP`) |
| Reference | NBER recession indicator (`USREC`) for chart shading and the backtest |

About 30 series in total, so the nightly pull is about 30 vintage-date requests plus one observations request for each series that has a new vintage, well under the rate limit.

### 6.2 ISM PMI manual entry

ISM publishes the manufacturing PMI on the first business day of each month in a free report on ismworld.org. FRED removed ISM data in 2016, and ISM's own historical data is not free in bulk **(guess)**.

- The dashboard shows an "Enter ISM PMI" box from the release day until a value is entered, with the month pre-filled. CLI entry is the alternative.
- Validation: value between 25 and 75, month not already entered (a correction replaces it and keeps the old row closed, as with any revision).
- Until a month's PMI is entered, rules R4 and E1 show "no data" and the thresholds in 6.4 apply, so the verdict is provisional where it matters. When the value is entered (with its official release date as `realtime_start`, so it was legitimately known on the run date), the latest month's run is redone and replaces the provisional verdict (6.5.2).
- **Initial history:** the live rules need at least 4 months (E1 looks back 3 months). Troy types in the last 27 months once from ISM's monthly reports, so the first-run seed (6.5.1) has ISM values for all 24 replayed months **(guess: about 20 minutes)**.

### 6.3 Rules configuration

The classifier doc is the source of truth for thresholds; `config/rules/m1_classifier.yaml` is its machine copy. Every number lives in one place in the doc, its "Thresholds" table (one row per parameter, with a stable key such as `R3.level`).

**How the YAML maps to the table.** The YAML holds a flat `thresholds` map whose keys and values are exactly the table's. Rules never contain a number; they name a key (`threshold: R3.level`). The parity test (section 8) therefore has two simple checks: the `thresholds` map equals the table, key for key and value for value, and every key a rule names exists in the map while every key in the map is named by at least one rule, regime, persistence or alert entry. Lookback windows that the prose fixes ("over 3 months", "12-month low", "52-week low") are part of the transform's name, not parameters; windows the table lists (`L3.inverted_months`, `L4.hikes_window_months`, `early.window_months`, `regime.window_months`) are referenced by key like any other number. The missing-data counts (`needs_with_missing`) are structural and live only in the YAML, as the classifier doc says.

#### 6.3.1 Monthly values and transforms

- **Month m** depends on the series' frequency. Monthly and quarterly series: the latest month with a published value as of `as_of` (payrolls and unemployment are usually one month behind `as_of`, core PCE two). Daily series: the last complete calendar month before the month of `as_of`, so the partial current month is never used by a rule; on a jobs-report Friday that is the prior month. Weekly claims: the latest published week.
- **Daily series** (`hy_oas`, `curve_10y3m`, `ust_2y`) become monthly values by the calendar-month mean. A complete month with fewer than 10 daily values (a data outage, not the calendar) is missing. **Weekly claims** are used at their native weekly frequency (R2 says "52-week").
- **Monthly fed funds** uses `FEDFUNDS` (already a monthly mean); `DFF` is only for the daily card.
- Transforms, all computed on the fly (4.3). x(m-k) means the monthly value k months before m.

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

#### 6.3.2 Three-valued logic

Every condition returns met, not met or no data. `all` and `any` combine them so that missing data only matters when it could change the answer:

- `all`: not met if any part is not met; otherwise no data if any part has no data; otherwise met.
- `any`: met if any part is met; otherwise no data if any part has no data; otherwise not met.

So R4 with no ISM value but industrial production up year over year is "not met", not "no data", because ISM could not change it. Only a rule that ends as no data counts toward `needs_with_missing` (6.4).

#### 6.3.3 Readings chosen for the ambiguous rules

The classifier doc's prose allows more than one reading for three rules. The design picks one, and the doc's prose now states it:

- **L1 "no longer falling"**: the 3-month change in unemployment is at or above 0 (a new key, `L1.unrate_change_3m` = 0). This mirrors E2's window, so one noisy month cannot flip it. Alternative not taken: the 1-month change.
- **L4 "hikes totalling 1.0 point in the prior 18 months"**: the net rise of monthly fed funds from its lowest point in the past 18 months to now, not the sum of every hike. Net rise is not inflated by small up-and-down moves in monthly averages, and it shrinks automatically once the Fed starts cutting. "On hold" means `fed_action` is not `easing`. L4 uses the Fed's own moves only; the market-path proxy is not part of it, so an uncalibrated proxy cannot move a phase rule.
- **L5 "up 0.75 points over 3 months, from its 12-month low"**: the spread is at least 0.75 above its lowest monthly value of the past 3 months, and that low was also the lowest of the past 12 months. That is the literal reading: a fresh widening off the cycle low. Alternative not taken: 0.75 above the 12-month low at any time, which keeps firing long after the widening.
- **"Inverted"** (L3, alert 4) means a negative monthly mean of `curve_10y3m`, not a single negative day.

#### 6.3.4 The rules file

The complete file. `variants` follows section 6.9.

```yaml
version: 0.2

thresholds:                    # identical to the classifier doc's Thresholds table
  recession.needs: 2
  R1.level: 0.5
  R2.pct_above_low: 20
  R3.level: 6.0
  R3.change_3m: 2.0
  R4.ism_level: 45
  R4.indpro_yoy: 0
  early.needs: 3
  early.window_months: 18
  E1.ism_change_3m: 3
  E1.ism_start_below: 50
  E2.unrate_change_3m: 0
  E3.curve_level: 1.0
  E4.hy_change_3m: 0
  late.needs: 3
  L1.unrate_from_low: 0.3
  L1.unrate_change_3m: 0
  L2.core_pce_yoy: 2.5
  L3.curve_level: 0.25
  L3.inverted_months: 24
  L4.hikes_total: 1.0
  L4.hikes_window_months: 18
  L5.hy_change_3m: 0.75
  regime.window_months: 6
  regime.move: 0.5
  regime.market_path: 0.5
  persistence.confirm_runs: 2
  alert3.rearm_below: 0.4
  alert4.inverted_months: 6
  alert5.hy_widening: 1.5
  alert5.window_trading_days: 21
  alert5.rearm_days: 30

phases:
  recession:
    order: 1
    needs: recession.needs
    needs_with_missing: {1: 2, 2: unknown}
    rules:
      R1: {series: sahm, transform: level, op: gte, threshold: R1.level, immediate: true}
      R2: {series: claims_4wk, transform: pct_above_low_52w, op: gte, threshold: R2.pct_above_low}
      R3:
        any:
          - {series: hy_oas, transform: level, op: gt, threshold: R3.level}
          - {series: hy_oas, transform: change_3m, op: gte, threshold: R3.change_3m}
      R4:
        all:
          - {series: ism_mfg, transform: level, op: lt, threshold: R4.ism_level}
          - {series: indpro, transform: yoy_pct, op: lt, threshold: R4.indpro_yoy}

  early:
    order: 2
    needs: early.needs
    needs_with_missing: {1: 2, 2: unknown}
    eligible_after_recession_months: early.window_months
    rules:
      E1:
        all:
          - {series: ism_mfg, transform: change_3m, op: gte, threshold: E1.ism_change_3m}
          - {series: ism_mfg, transform: level_3m_ago, op: lt, threshold: E1.ism_start_below}
      E2: {series: unrate, transform: change_3m, op: lte, threshold: E2.unrate_change_3m}
      E3: {series: curve_10y3m, transform: level, op: gt, threshold: E3.curve_level}
      E4: {series: hy_oas, transform: change_3m, op: lt, threshold: E4.hy_change_3m}

  late:
    order: 3
    needs: late.needs
    needs_with_missing: {1: 3, 2: 2, 3: unknown}
    rules:
      L1:
        all:
          - {series: unrate, transform: above_low_12m, op: lte, threshold: L1.unrate_from_low}
          - {series: unrate, transform: change_3m, op: gte, threshold: L1.unrate_change_3m}
      L2: {series: core_pce, transform: yoy_pct, op: gt, threshold: L2.core_pce_yoy}
      L3:
        any:
          - {series: curve_10y3m, transform: level, op: lt, threshold: L3.curve_level}
          - {series: curve_10y3m, transform: inverted_within, window: L3.inverted_months, op: is_true}
      L4:
        any:
          - {series: fed_funds, transform: fed_action, op: eq, value: tightening}
          - all:
              - {series: fed_funds, transform: fed_action, op: ne, value: easing}
              - {series: fed_funds, transform: rise_from_low, window: L4.hikes_window_months,
                 op: gte, threshold: L4.hikes_total}
      L5:
        all:
          - {series: hy_oas, transform: above_low_3m, op: gte, threshold: L5.hy_change_3m}
          - {series: hy_oas, transform: low_3m_is_low_12m, op: is_true}

  mid: {order: 4, default: true}

persistence:
  confirm_runs: persistence.confirm_runs
  immediate_exits: [R1]

regime:                        # section 6.6
  fed_action: {series: fed_funds, window: regime.window_months, move: regime.move}
  market_path: {proxy: ust_2y_minus_fed_funds, threshold: regime.market_path}

alerts:                        # section 6.7
  alert3: {series: sahm, fire_gte: R1.level, rearm_below: alert3.rearm_below}
  alert4: {series: curve_10y3m, min_inverted_months: alert4.inverted_months}
  alert5: {series: hy_oas, frequency: daily, widening: alert5.hy_widening,
           window_trading_days: alert5.window_trading_days, rearm_days: alert5.rearm_days}

variants:                      # section 6.9
  primary: {}
  shadow:
    enabled: false             # until Phase 2 fits the rescaled thresholds (6.9)
    swap:
      hy_oas: {series: baa_10y, thresholds: rescaled}      # R3, E4, L5
      ism_mfg: {series: cfnai, thresholds: rescaled}       # R4, E1
      curve_10y3m: {series: curve_gs10_tb3ms, before: 1982-01-01}
```

- Operators are `gt`, `gte`, `lt`, `lte`, `eq`, `ne` and `is_true`, plus `any` and `all`. Adding a transform or operator is a code change; changing a number is a config change in both the YAML and the classifier doc's table.
- Each condition records its series, transform, month, value and threshold, which become the verdict's evidence list.

### 6.4 Classifier run

For a given `as_of` date (the day of the jobs report for live monthly runs; the historical jobs-report dates in 7 for the backtest):

1. **Assemble inputs.** For each input, read the point-in-time series as of `as_of` and build monthly values as in 6.3.1 (daily series by calendar-month mean **(guess: mean rather than month-end, to reduce noise)**; weekly claims stay weekly). Each series' month m is its latest month published by `as_of`.
2. **Compute transforms** named in the rules file (6.3.1).
3. **Evaluate rules.** Each rule returns met, not met, or no data, with its value and threshold, combining parts with the three-valued logic in 6.3.2.
4. **Pick the raw phase.** Test phases in order Recession, Early, Late; the first whose count of met rules reaches its threshold wins; otherwise Mid. A rule whose input has no value for the month is "no data", never "not met":
   - The threshold comes from `needs` when every rule of the phase has data, and from `needs_with_missing` (keyed by the number of rules without data) otherwise. Recession and Early drop from "2 of 4" and "3 of 4" to "2 of 3"; Late drops from "3 of 5" to "3 of 4", then "2 of 3".
   - When the table says `unknown` (too few rules left to judge), the phase can be neither confirmed nor ruled out. Testing continues down the order, and the verdict is provisional.
   - The verdict is also **provisional** when a phase earlier in the order fell short only because of missing rules, that is, when the missing rules, had they been met, would have reached the full `needs`. Otherwise the missing data could not have changed the answer, and the verdict is not provisional.
   - The same thresholds define the backtest run "without the ISM rules" (R4 and E1 treated as no data), so that run needs no separate rules. Early is only eligible within 18 months after the last confirmed Recession, taken from `m1_state`.
5. **Compute the regime** (6.6).
6. **Apply persistence** (6.5) to get the confirmed phase. A provisional run can start or extend a candidate but cannot complete a confirmation; the candidate waits for a run with full data. The Sahm exit (R1) is unaffected, since R1 needs only its own input.
7. **Write** the verdict record and the `m1_state` row; evaluate alert rules (6.7); request the Claude note (5).
8. **Confidence** is reported as "rules met of rules in the confirmed phase", plus months in the confirmed phase. For Mid, which has no rules, confidence shows how far the nearest other phase is from its threshold, for example "Mid; Late 2 of 5, needs 3" **(guess: this reads better than a blank)**.

Live monthly runs do steps 1 to 7 once per enabled variant (6.9; until Phase 2 that is primary only); only the primary variant raises alerts and gets a Claude note.

The weekly check runs steps 1 to 4 on the latest data, with the same month rule (6.3.1), and stores a `weekly_check` verdict. Claims move it every week; the daily inputs move it once a month, and alert 5 reads daily data directly. It can raise alerts 3 to 5 and show "early warning: Recession rules 1 of 4 met" on the page, but it never changes `m1_state` (the classifier doc: a weekly check cannot change the phase on its own).

### 6.5 Persistence

State kept in `m1_state` after each monthly run:

| Situation | Result |
| --- | --- |
| Raw phase equals confirmed phase | No change; candidate cleared |
| Raw phase differs, and equals the existing candidate | Candidate count + 1; at 2, the candidate becomes the confirmed phase and alert 1 fires |
| Raw phase differs from both | It becomes the new candidate with count 1 |
| R1 (Sahm) met | Confirmed phase becomes Recession at once, candidate cleared, alerts 1 and 3 fire |
| A monthly slot is missed (machine off, run failed all week) | The next `desk run m1` first catches up each missing slot in order, at its historical jobs-report date from `m1_run_calendar`, point-in-time, the same way the first-run seed does (6.5.1). Catch-up rows are `run_kind = monthly` with `catch_up = true` in `confidence`; they record alerts but do not deliver them or request notes. The current month then runs normally and fires alerts on any transition from the caught-up state. So every calendar month has a run and "2 runs in a row" always means 2 consecutive months |

Months in phase counts from `confirmed_since`. The classifier doc's open question (should Late need 3 runs?) is a single config value, `confirm_runs`, which can become per-phase later without schema change.

#### 6.5.1 First run: seeding the state

Persistence needs a previous month, and a classifier started cold would show no confirmed phase for two months. So the first `desk run m1` on an empty `m1_state` (or `desk seed m1` on demand) first replays the past 24 monthly slots:

- Run dates come from `m1_run_calendar` (section 7), and inputs are read point-in-time from the `alfred_backfill` load, so each replayed month sees only what was known on its jobs-report day.
- The first replayed month has no history, so its confirmed phase is its raw phase and the last Recession is taken as more than 18 months ago (correct today: the last NBER recession ended in 2020). 24 months is enough for that assumption to wash out and covers Early's 18-month window **(guess)**.
- Replayed rows are written with `run_kind = seed`: verdicts and `m1_state`, but no alerts and no Claude notes. The phase history strip shows them, marked "replayed".
- The ISM rules need values for the replayed months, so the initial ISM entry (6.2) covers 27 months: 24 seeded months plus E1's 3-month lookback. Without them, every replayed month would be provisional and could never complete a confirmation.
- When the Phase 2 backtest runs, its own `m1_state_backtest` is separate; the seed rows stay as the live history's starting point.

#### 6.5.2 Redoing a monthly run

A month can be computed more than once: the Monday rerun after a late FRED posting, an ISM value entered after the jobs report, or a manual redo after a fix. The rules:

- **One official verdict per month.** Each monthly run belongs to a `run_month` (the calendar month of its jobs report, stored as the first of the month). For each `run_month` and variant there is exactly one official verdict and one official `m1_state` row. A redo writes new rows and sets `superseded_by` on the old ones, which stay for the audit trail.
- **A redo starts from the previous month's official state**, never from the row it replaces. So redoing a month any number of times gives the same result as running it once with the same data, and a candidate count cannot be advanced twice in one month.
- **Only the latest month can be redone.** Once the next month's run has happened, a month is frozen: it records what the desk knew and said at the time, and later months were built on it. A correction to an older month shows up through the normal revision data in the next run, not by rewriting history.
- **When a redo happens:**
  - *Monday rerun:* runs only if Friday's verdict was provisional, Friday's run failed, or a classifier input has a new vintage since Friday. Otherwise it is skipped.
  - *ISM entered late:* redoes the month at once. ISM normally publishes on the first business day, before the jobs report, so this is the rare case.
  - *Manual:* `desk run m1 --redo` redoes the latest month.
- **The redo's `as_of` is the redo date,** so it uses everything known by then, including the late value that caused it.
- **Alerts from a replaced verdict.** Alerts are keyed by (`rule_id`, `run_month`), so a redo that reaches the same alert does not fire it again. If the redo no longer supports an alert the replaced verdict fired, the alert gets `retracted_at` and the banner changes to "Retracted after rerun on (date)"; the retraction goes through the same delivery path as the alert. If the redo produces a new alert, it fires then. In practice this is rare: a provisional verdict cannot complete a phase change (6.4), so alert 1 is almost never fired by a verdict that later gets redone; R1 and alert 3 depend only on the Sahm series.
- **The Claude note** is regenerated for the new official verdict.
- **Weekly checks** always read the latest official state, so they need no change.

### 6.6 Rate regime

- **Fed action:** change in the monthly average fed funds rate over the last `regime.window_months` (6) months, the same `fed_action` transform L4 uses (6.3.1). Down 0.5 points or more is Easing; up 0.5 or more is Tightening; otherwise On hold.
- **Market path proxy:** 2-year Treasury yield minus the fed funds rate, monthly average. Below -0.5 means the market prices cuts; above +0.5 means it prices hikes **(guess: the 2-year minus fed funds spread is a rough stand-in for 12-month expectations, and the same 0.5 threshold is not calibrated)**.
- **Combination:** if the two point in opposite directions (one says Easing and the other Tightening, or Fed action On hold while the market path clearly signals a move), the market path wins, as the classifier doc says.
- **Persistence:** the doc does not set one for the regime. Proposed: none, because the 6-month window already smooths it, but the alert for a regime change (alert 2) fires only on monthly runs **(guess)**.
- Quantitative tightening (the open question in the classifier doc) is shown on the page as the Fed balance sheet card but does not count toward the regime until Troy decides.

### 6.7 Alert rules

The classifier doc's five events are the only alerts. Each fires on a transition only, never repeatedly while the condition holds.

| # | Event | Evaluated | Fires when | Re-arms when |
| --- | --- | --- | --- | --- |
| 1 | Confirmed phase change | Monthly | `confirmed_phase` differs from the previous month's | Next change |
| 2 | Rate regime change | Monthly | `regime` differs from the previous month's | Next change |
| 3 | Sahm rule triggers | Monthly and weekly | `sahm` crosses from below 0.5 to 0.5 or above | It falls back below 0.5 **(guess: below 0.4, to avoid flapping)** |
| 4 | Curve un-inverts after 6+ months inverted | Weekly | Monthly average of `curve_10y3m` turns positive after at least 6 consecutive negative months | It is inverted again for 6 months |
| 5 | High-yield spread widens 1.5+ points within one month | Weekly | Latest daily `hy_oas` minus its minimum over the previous 21 trading days is at least 1.5 **(guess on the measurement window)** | 30 days after firing |

- **Content** (from the classifier doc): which rule fired, values before and after, and what M5 would change. Until M5 exists, the last part is the profile doc's cycle-response row for the new phase, for each profile, stated as text ("Balanced would move 10 points to defensive").
- **Delivery:** written to `alerts` and shown as a banner at the top of the dashboard until acknowledged. External delivery waits for the alert-channel decision **(open)**; the sender is a separate function behind an interface so email or Slack can be added without touching the rules.
- **Backtest runs never send alerts**; they record them in the backtest results so the Phase 2 review can count false alarms.

### 6.8 Dashboard: the Market page, M1 half

Order follows the classifier doc's headline description. Built with Streamlit and Plotly.

1. **Status strip:** data freshness ("FRED updated 06:31 today"), any open data-check warnings, any unacknowledged alert banner, and the ISM entry reminder when due.
2. **Headline:** large type, for example "Late cycle · On hold", with "4 of 5 rules · 7 months in phase" beneath, and the Claude note under that. A provisional verdict carries an amber "Provisional: ISM PMI not entered" tag naming the missing inputs. Beside it, one line for the shadow variant: "Backtested version agrees" in grey, or "Backtested version says Mid" in amber when the two differ (6.9). Until the shadow is enabled after Phase 2, the line reads "Backtested version: after Phase 2" in grey.
3. **Rule checklist:** one row per rule of the confirmed phase and of the nearest competing phase: rule text, current value, threshold, met (green) or not (grey), or no data (amber). A toggle shows all 13 rules.
4. **Phase history strip:** a horizontal band of confirmed phases by month since the start of stored history, with NBER recessions shaded. Before the backtest exists, the strip starts at the first seeded month (6.5.1), with seeded months marked "replayed".
5. **Indicator cards:** one per series in 6.1, grouped as in the spec (growth, labor, inflation, rates, liquidity and credit, other). Each card shows the latest value and date, change, 20-year percentile, and a 5-year sparkline; clicking opens the full chart with NBER shading and the rule threshold drawn as a line where one applies.
6. **Weekly early-warning box:** the latest weekly check's Recession rule count and anything that moved since the monthly run.

The page reads only from the store, through short cached connections (4.1), so it loads instantly and shows the last good state when a job fails. M2's half (Fear & Greed placeholder, valuation) sits below it in the Phase 1 build.

### 6.9 Primary and shadow variants

Troy decided the live classifier keeps the original inputs (high-yield spread, ISM PMI) while the 1970 backtest uses substitutes. That leaves the live thresholds untested, because the backtest validates a different set of inputs. The bridge is to run both once the shadow has calibrated thresholds:

- **Primary** uses the inputs in the classifier doc and drives the headline, persistence, alerts and the Claude note. Nothing about Troy's decision changes.
- **Shadow** is the same rules file with the substitute inputs swapped in (`variants.shadow.swap` in 6.3) and their rescaled thresholds. It is exactly the classifier the Phase 2 backtest validates, so it carries a track record back to 1970.
- **Off until Phase 2.** The shadow's rescaled thresholds only exist once the Phase 2 backtest has fitted them, and the mapping from ISM-style rules to CFNAI is part of that work. Until then `variants.shadow.enabled` is `false`, monthly runs write the primary verdict only, and the dashboard shows the grey placeholder line (6.8). Phase 2 adds the shadow thresholds to the YAML under their own keys (for example `shadow.R3.level`) and to the classifier doc's Thresholds table, so the parity test covers them, then sets `enabled: true`. The swap mapping in 6.3 is already in place.
- Once enabled, each live monthly run writes one verdict and one `m1_state` row per variant. Shadow persistence is tracked separately, so its confirmed phase is a true replay of the backtested logic.
- **Disagreement:** when the confirmed phases differ, the dashboard shows the amber line in 6.8 and the verdict evidence lists which swapped rules differ. A disagreement never fires an alert; it is a prompt to look, not a signal.
- **Calibrating the primary thresholds:** the overlap months, when both inputs exist (FRED's 3 years of high-yield history plus everything the desk stores from now on, and every ISM month Troy enters), are compared rule by rule in the backtest report. If the high-yield or ISM rules disagree with their substitutes more than about one month in five **(guess)**, the primary thresholds get revisited in a PR.
- **Exit:** if the overlap shows the substitutes are as good, switching the headline to the shadow variant is one config line. That is Troy's call, not automatic.

## 7. Phase 2 backtest hooks

The backtest is a later phase, but the design makes it cheap:

- The classifier is a pure function of `(as_of, store, rules config)`, so the backtest is a loop over historical run dates calling the same code with `run_kind = backtest`, writing to `verdicts` and a separate `m1_state_backtest`. The backtest runs the shadow variant (6.9) for its full history and the primary variant only where its inputs exist.
- **Run dates match live.** Live monthly runs happen on jobs-report day, when one more month of labor data is known than at the month-end before it. So the backtest's `as_of` dates are the historical jobs-report dates, not month-ends: for each month, the first `PAYEMS` vintage date that contains the prior month's payrolls. This list comes from `series/vintagedates` for `PAYEMS` and is stored as `m1_run_calendar` (`month`, `as_of`, `source` = `payems_vintage` or `fallback`). **(guess)** Where ALFRED has no payrolls vintages for early years, the fallback is the first Friday of the month, flagged in the results.
- **Weekly checks** in the backtest run on each Thursday between those dates, so alerts 3 to 5 are counted the way they would have fired live.
- `alfred_backfill` loads vintages for every classifier input. **(guess)** ALFRED vintage coverage for many series starts in the 1990s or later; for earlier months, the backtest uses the first-release value where ALFRED has it and the current value otherwise, and flags those months as "revised data" in the results.
- The backtest's pass bar and train/test split come from the classifier doc and are not restated here.

## 8. Testing

| Layer | Tests |
| --- | --- |
| Point-in-time store | A job can write while the dashboard process has served a page (no connection left open); the writer waits and then fails cleanly if a reader holds the file; revision handling (a changed value closes the old row and opens a new one), idempotent reruns, "as of" queries return the value known on that date and not a later revision |
| Ingestion | Vintage handling: a recorded response with two vintages of the same month produces two rows with the right `realtime_start` dates, and a value is never stamped with the fetch date; parsing of recorded FRED responses (fixtures saved from real calls, including `.` missing values and revisions); retry and rate limiter behavior with a fake clock; partial failure marks the run `partial` and keeps other series |
| Transforms | Each transform in 6.3.1 against hand-computed values, including the "Needs" cases that return no data (a month missing inside a window, fewer than 10 daily values) |
| Rules | One test per rule at, just above and just below its threshold; three-valued `any`/`all` (6.3.2), including R4 with ISM missing but industrial production up, which must be "not met"; the L4 and L5 readings in 6.3.3, including a Fed that hiked 1.5 then cut 0.5 (L4 met only while not easing) and a spread that widened off a low older than 3 months (L5 not met) |
| Phase selection | Order (Recession wins over Late when both qualify), Early only within 18 months of a Recession, Mid default; each `needs_with_missing` entry, `unknown` falling through as provisional, and a missing rule that could not have changed the answer leaving the verdict non-provisional |
| Backtest calendar | `m1_run_calendar` picks the first `PAYEMS` vintage holding the prior month, falls back to the first Friday only where no vintage exists, and the backtest's data for a month matches what a live run on that date would see |
| Persistence | Table in 6.5 as cases, including the Sahm immediate exit, a missed month, and a provisional run that cannot complete a confirmation |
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

**Milestone checks from the build plan:** M1.1 is met when every catalog series loads with history and percentile; M1.2 when `desk run m1` prints "phase, regime, n of m rules, months in phase" and matches a hand check of the rules on that month's data; M1.4 when the page in 6.8 renders from the store.

## 9. Findings that change the classifier doc

Checked on 2026-12-10. **Troy approved the substitutes below on 2026-12-10**, and the classifier doc's validation section now records them.

1. **High-yield spread history.** FRED's `BAMLH0A0HYM2` holds only the last 3 years of data since April 2026 (ICE's licensing), per the [series page](https://fred.stlouisfed.org/series/BAMLH0A0HYM2/analysis-correlation-spy-vol). Live rules R3, E4 and L5 and alert 5 still work, since they look back at most 12 months. The 1970-onward backtest cannot use it.
   **Proposal:** keep the high-yield spread for live use, and store the Moody's Baa minus 10-year spread (`BAA10Y`, and `BAA` minus `GS10` before it) for the backtest with thresholds rescaled to that series' own history. The desk also starts accumulating its own high-yield history from now on, since stored observations are never deleted.
2. **ISM PMI history.** ISM data left FRED in 2016 and is not freely downloadable in bulk **(guess on the bulk part)**. Live use works through manual entry (6.2), but the backtest needs 50 years of it for R4 and E1.
   **Proposal:** for the backtest only, substitute the Chicago Fed National Activity Index (`CFNAI`), with thresholds rescaled, and report the backtest both with and without the two ISM rules.
   **Bridge (added 2026-12-11 after review):** because the backtest validates the substitutes, not the live inputs, every live run also computes a shadow verdict on the substitutes and flags disagreement (6.9).
3. **Curve history.** `T10Y3M` starts in 1982 **(guess)**. For earlier backtest months, use monthly 10-year minus 3-month bill (`GS10` minus `TB3MS`). This one needs no threshold change.

## 10. Open questions

- [x] Backtest substitutes in section 9: approved by Troy (2026-12-10). The backtest runs from 1970 with rescaled thresholds and reports results with and without the ISM rules.
- [ ] **(open)** Alert channel: dashboard banner only for now, or email (simplest to add next)? Needed before alerts leave the dashboard.
- [ ] **(open)** Rate regime: is "2-year minus fed funds beyond ±0.5" an acceptable market-path proxy, given it is uncalibrated?
- [x] Derived values: computed on the fly, not stored (4.3), per the 2026-12-11 review.
- [ ] Carried from the classifier doc and still open: persistence for Late (2 or 3 runs), quantitative tightening and the regime, a single recession-probability number, valuation as a rule input.

## 11. Guesses in this design

FRED's morning availability time; the 60-second writer retry being enough; raw-file retention; jump-check threshold; 20-year default lookback; Claude note cost; FRED IDs not marked verified; `T10Y3M` and `CFNAI` start dates; ISM bulk history not being free; monthly averaging of daily inputs; Mid-phase confidence wording; regime proxy threshold and no regime persistence; alert 3 re-arm level and alert 5 measurement window; ALFRED vintage coverage before the 1990s, including payrolls vintages for the run calendar; golden test months; time for Troy to enter 27 months of PMI; 24 months being enough for the first-run seed to wash out its starting assumption.
