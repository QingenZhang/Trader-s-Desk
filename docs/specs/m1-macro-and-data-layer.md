# Implementation spec: M1 Macro module and the shared data layer

Dec 11, 2026 · Troy · Companion to the [M1 design](../design/m1-macro-and-data-layer.md) · Build plan Phase 0 (foundation) and the M1 half of Phase 1

This spec says how to build what the design describes: table schemas, the series catalog, the rules file and its transforms, jobs and schedule, data checks, the Claude call and the tests. Behavior and the reasons for it live only in the design, referred to here as "design 6.5" and so on. Thresholds live only in the [classifier doc](../macro-cycle-classifier.md)'s Thresholds table. Once code exists, the committed config files and database migrations become the source for these shapes, and this spec points to them. Items marked **(guess)** are unverified assumptions.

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

- One command per job (`desk ingest fred`, `desk run m1 --as-of 2026-12-05`) so cron, a GitHub Actions schedule later, and tests all call the same entry points.
- `data/` is never committed. The DuckDB file can be rebuilt from sources with `desk backfill`.
- Config files are committed and are the reviewed source for thresholds, series IDs and schedule.

## 2. Schemas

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
| `stale_after_days` | INTEGER | Freshness limit for data checks (section 6) |
| `notes` | VARCHAR | Free text, including licence notes |

**`observations`**: every raw value, point-in-time.

| Column | Type | Notes |
| --- | --- | --- |
| `series_key` | VARCHAR | FK to `series` |
| `obs_date` | DATE | Period start |
| `value` | DOUBLE | Null allowed (FRED's `.` for missing) |
| `realtime_start` | DATE | See design 4.2 |
| `realtime_end` | DATE | See design 4.2 |
| `entered_by` | VARCHAR | `fred`, `alfred`, `manual:<name>` |

Primary key `(series_key, obs_date, realtime_start)`. Index on `(series_key, realtime_end)` for latest-value reads.

**Derived values are not stored.** Transforms (year-over-year, 3-month change, distance from a 12-month low and so on) are computed on the fly from `observations` by one transforms module that the classifier, the backtest and the dashboard all call. At about 30 series this takes milliseconds in DuckDB, it avoids a second copy that could drift from the raw data, and the dashboard's cache (design 4.1) means each result is computed once per ingest run. What a verdict actually used is still kept, in its `evidence` list.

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
| `run_kind` | VARCHAR | `monthly`, `weekly_check`, `seed` (design 6.5.1), `backtest` |
| `run_month` | DATE | First day of the jobs-report month the run belongs to; null for weekly checks (design 6.5.2) |
| `superseded_by` | VARCHAR | `verdict_id` of the redo that replaced this verdict; null for the official one. One official row per `module`, `run_kind`, `variant`, `run_month` |
| `variant` | VARCHAR | `primary` (live inputs) or `shadow` (substitute inputs), design 6.9; null for modules without variants |
| `headline` | VARCHAR | "Late cycle, On hold" |
| `label` | JSON | Machine-readable: `{"phase":"late","regime":"on_hold"}` |
| `confidence` | JSON | `{"rules_met":4,"rules_total":5,"rules_no_data":0,"months_in_phase":7}` |
| `provisional` | BOOLEAN | True when any rule lacked data and that could have changed the raw phase (design 6.4) |
| `evidence` | JSON | One entry per rule: `{rule_id, status, conditions}`, where `status` is `met`, `not_met` or `no_data` (design 6.3.1) and `conditions` lists each part as `{series_key, transform, month, value, threshold_key, threshold, status}`. A missing input has `value` null and `status` `no_data` |
| `note` | VARCHAR | Claude-written paragraph; null if the call failed |
| `config_hash` | VARCHAR | Hash of the rules YAML used, so old verdicts stay explainable after a threshold change |
| `created_at` | TIMESTAMP | |

**`m1_state`**: the classifier's persistence state, one row per monthly run and variant (design 6.5): `run_month`, `as_of`, `variant`, `verdict_id`, `superseded` (boolean; one official row per `run_month` and variant, design 6.5.2), `raw_phase`, `candidate_phase`, `candidate_count`, `confirmed_phase`, `confirmed_since`, `regime`, `regime_since`, `run_kind`.

**`alerts`**: `alert_id`, `rule_id`, `run_month`, `verdict_id`, `fired_at`, `as_of`, `before` (JSON), `after` (JSON), `message`, `m5_impact` (text), `delivered_via`, `delivered_at`, `acknowledged_at`, `retracted_at`, `retracted_reason`. At most one alert per `rule_id` and `run_month` for monthly rules (design 6.5.2).

**Shared foundation tables** (columns fixed now, filled by later phases):

- `universe`: `ticker`, `cik`, `name`, `gics_sector`, `gics_industry`, `added_date`, `removed_date`, `source`, `as_of`. Membership is stored as dated rows from day one, so survivorship history accumulates (the build plan's risk table).
- `prices_daily`: `ticker`, `date`, `close`, `adj_close`, `volume`, `source`. Lives in Parquet once it holds 500 names.
- `fundamentals_facts`: `cik`, `tag`, `unit`, `period_start`, `period_end`, `fiscal_period`, `form`, `filed_date`, `value`, `accession`. `filed_date` is the point-in-time date. Detailed in the M7 design.

## 3. Ingestion framework

Every job follows the same contract, so adding a source means writing one fetch-and-parse module:

1. **Plan**: read the series catalog and the last stored vintage date per series, then ask FRED's `series/vintagedates` endpoint for any vintage dates after it. A series with no new vintage is skipped, which also removes the need for guessed revision lookback windows.
2. **Fetch**: HTTP with a timeout, 3 retries with exponential backoff, and a client-side rate limiter. FRED allows 120 requests per minute per key ([rate-limit profile](https://apis.io/rate-limits/fred/fred-rate-limits/), not confirmed on a FRED-published page); the limiter is set to 60 per minute to leave headroom.
3. **Land**: write the raw response to `data/raw/`.
   For FRED this means `series/observations` with `vintage_dates` set to the new vintage dates (up to 2,000 per JSON request) and `output_type=2`, so each value arrives tagged with the vintage it belongs to. The nightly pull and `alfred_backfill` are the same code with a different date range, so there is one ingest path.
4. **Parse and upsert**: turn each vintage into `observations` rows, oldest vintage first. A value that is new or differs from the current row opens a row with `realtime_start` = that vintage date and closes the previous row's `realtime_end` at the day before. The upsert is idempotent: running the same job twice adds nothing.
5. **Check**: run the data checks (section 6) for the touched series.
6. **Record**: write the `ingest_runs` row. A failure on one series marks the run `partial` and carries on with the others.

Secrets: the FRED API key and the Anthropic credentials come from environment variables named in `settings.toml`, never from committed files.

## 4. Jobs

| Job | Source | What it does |
| --- | --- | --- |
| `fred_nightly` | FRED API `series/vintagedates`, then `series/observations` with `vintage_dates` | Pulls every new vintage (new and revised observations) for every catalog series, with real release dates |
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

The classifier's nine inputs first, then the dashboard-only series the project spec lists. FRED IDs were taken from the classifier doc and the project spec; the ones marked "verified" were checked on FRED on 2026-12-10, the rest are **(guess)** until the first `fred_metadata` run confirms them (the job fails loudly on any unknown ID).

**Classifier inputs**

| Key | Indicator | Source ID | Freq | Used by rules | Notes |
| --- | --- | --- | --- | --- | --- |
| `unrate` | Unemployment rate | `UNRATE` | m | E2, L1 | |
| `sahm` | Sahm rule, real-time | `SAHMREALTIME` | m | R1, alert 3 | Already real-time by construction |
| `claims_4wk` | Initial claims, 4-week average | `IC4WSA` | w | R2 | |
| `ism_mfg` | ISM manufacturing PMI | manual | m | R4, E1 | Not on FRED since 2016 ([FRED notice](https://news.research.stlouisfed.org/2016/06/institute-for-supply-management-data-to-be-removed-from-fred/)) |
| `indpro` | Industrial production | `INDPRO` | m | R4 | |
| `curve_10y3m` | 10-year minus 3-month Treasury | `T10Y3M` | d | E3, L3, alert 4 | Daily from 1982 **(guess)**; monthly average used by rules |
| `hy_oas` | ICE BofA US high-yield spread | `BAMLH0A0HYM2` | d | R3, E4, L5, alert 5 | Verified: FRED keeps only the last 3 years since April 2026 ([FRED series page](https://fred.stlouisfed.org/series/BAMLH0A0HYM2/analysis-correlation-spy-vol)); internal use only per ICE's terms. See design section 9 |
| `core_pce` | Core PCE price index | `PCEPILFE` | m | L2 | Year-over-year computed by the engine |
| `fed_funds` | Effective fed funds rate | `DFF` (daily), `FEDFUNDS` (monthly) | d, m | L4, regime | |
| `ust_2y` | 2-year Treasury yield | `DGS2` | d | Regime (market path proxy) | Build plan picked "2-year minus fed funds" as the proxy |

**Substitute inputs** (approved for the backtest; also used live by the shadow variant, design 6.9. The primary variant keeps the inputs above)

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

The complete file. `variants` follows design 6.9.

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

regime:                        # design 6.6
  fed_action: {series: fed_funds, window: regime.window_months, move: regime.move}
  market_path: {proxy: ust_2y_minus_fed_funds, threshold: regime.market_path}

alerts:                        # design 6.7
  alert3: {series: sahm, fire_gte: R1.level, rearm_below: alert3.rearm_below}
  alert4: {series: curve_10y3m, min_inverted_months: alert4.inverted_months}
  alert5: {series: hy_oas, frequency: daily, widening: alert5.hy_widening,
           window_trading_days: alert5.window_trading_days, rearm_days: alert5.rearm_days}

variants:                      # design 6.9
  primary: {}
  shadow:
    enabled: false             # until Phase 2 fits the rescaled thresholds (design 6.9)
    swap:
      hy_oas: {series: baa_10y, thresholds: rescaled}      # R3, E4, L5
      ism_mfg: {series: cfnai, thresholds: rescaled}       # R4, E1
      curve_10y3m: {series: curve_gs10_tb3ms, before: 1982-01-01}
```

- Operators are `gt`, `gte`, `lt`, `lte`, `eq`, `ne` and `is_true`, plus `any` and `all`. Adding a transform or operator is a code change; changing a number is a config change in both the YAML and the classifier doc's table.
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

## 12. Items to settle during the build

These came out of the readiness reviews and do not change behavior.

- **FRED request shape.** Section 3 asks for `output_type=2`, which returns every observation for every vintage. That is fine for monthly series but very large for the full-history backfill of daily series. FRED's `output_type=1` with a real-time range returns each value with its own `realtime_start` and `realtime_end`, which maps straight onto `observations` ([FRED docs](https://fred.stlouisfed.org/docs/api/fred/series_observations.html)). Pick at the first backfill; the upsert contract in section 3 is the same either way.
- **Phase 0 gate.** The build plan's Phase 0 gate includes the S&P 500 list and sectors, but the universe source is left to the M3 design (section 4, `universe_weekly`). Either narrow the gate to FRED for now or settle the universe source first.
- **Weekly alert state.** Alerts 3 to 5 fire on transitions (design 6.7). Whether the armed or re-armed state is derived each time from the `alerts` table and the previous evaluation, or stored, is an implementation choice.
