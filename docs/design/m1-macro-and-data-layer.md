# Design: M1 Macro module and the shared data layer

Dec 10, 2026 · Troy · Status: draft for review · Build plan Phase 0 (foundation) and the M1 half of Phase 1

This is the detailed design for the first two things the build plan builds: the shared data layer every module uses, and the M1 Macro dashboard with the cycle classifier as its headline. It describes what M1 does and why. How to build it (schemas, the series catalog, the rules file, transforms, jobs, data checks and tests) is in the companion [implementation spec](../specs/m1-macro-and-data-layer.md); an implementer reads both. Items marked **(guess)** are unverified assumptions, and **(open)** items need Troy's decision. Everything else was either decided by Troy or checked against a source on 2026-12-10.

Related docs: [implementation spec](../specs/m1-macro-and-data-layer.md), [project spec](../spec.md), [classifier rules](../macro-cycle-classifier.md), [investor profile weights](../investor-profile-weights.md), [build plan](../build-plan.md).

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

## 3. Architecture

Four parts with one-way dependencies: `ingest` writes observations to the store, `engines` read the store and write verdicts back, `dashboard` reads only the store, and `cli` exposes one command per job. Nothing calls anything else directly. The package tree is in spec 1.

- One command per job (`desk ingest fred`, `desk run m1`) so cron, a GitHub Actions schedule later, and tests all call the same entry points.
- The database is never committed and can be rebuilt from sources with `desk backfill`.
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
- `realtime_start` always comes from FRED's vintage dates, for the nightly pull and the backfill alike. A plain `series/observations` call does not give release dates: with no real-time parameters FRED treats the request as "as of today" and stamps every value with today's date. So every FRED job asks for vintages explicitly (spec 3), and `realtime_start` is the vintage date on which FRED first showed that value. For most series this is the official release day; where FRED posted late, it is the posting day, which is the conservative choice for point-in-time replay.
- Manually entered values (ISM) use the official release date as `realtime_start`, not the entry date, and record the entry date separately.

### 4.3 Ingestion, refresh and checks

- **One ingest path.** Every FRED value is fetched with its vintage, so `realtime_start` is the real release date (4.2). The nightly pull and the full-history backfill are the same code over different date ranges, and rerunning a job adds nothing. A failing series marks the run partial; the others carry on.
- **Schedule.** A nightly pull at 06:30 ET; the monthly classifier run on jobs-report day, keyed off the new payrolls figure arriving rather than the calendar, with a Monday rerun only when needed (6.5.2); a weekly check on Thursday after jobless claims. Every `m1` run fetches its own inputs before evaluating, so it sees releases published that morning. Jobs run one after another so they never compete for the database, and a machine that was asleep catches up because every job asks what is new since its last run.
- **Data checks** run after each ingest (staleness, gaps, jumps, discontinued series, missing rule inputs, truncated history), and open warnings show at the top of the page. A missing rule input never stops a monthly run: the rule becomes "no data" (6.3.1, 6.4). The truncated-history check is how the high-yield change in section 9 would have been caught.
- **Every number shows its history.** One helper gives each card its point-in-time series, recent changes and percentile, over 20 years by default, because 10 years would sit entirely inside the post-2008 low-rate period **(guess)**.

Details: schemas spec 2, ingestion spec 3, jobs spec 4, schedule spec 5, checks spec 6, history helper spec 7.

## 5. Claude API use in M1

Troy decided to use the Claude API for written parts. M1's written part is small:

- **What it writes:** a note of at most 120 words per monthly run, and per alert, explaining what changed since the last run and which rules moved, in plain language. It may not change the verdict and may not give investment advice.
- **Input:** the current and previous verdict records, the evidence lists, and the values of the changed indicators. No free web content, so the note is grounded only in stored data.
- **Model:** `claude-opus-5-5` at low effort, returning the note and the list of rules it mentions (settings in spec 10). A check after the call confirms every rule it mentions exists in the evidence; otherwise the note is dropped.
- **Cost:** about 12 calls a year plus alerts, a few thousand tokens each, so well under a dollar a year at current prices **(guess)**.
- **Failure:** if the call fails, the verdict is written with `note = null` and the dashboard shows the rule checklist only. The monthly run never fails because of the note.
- **Backtest:** no notes are generated for backtest runs.

## 6. M1 Macro module

### 6.1 Inputs

- **Nine classifier inputs**: unemployment, the real-time Sahm indicator, initial claims, ISM manufacturing PMI, industrial production, the 10-year minus 3-month curve, the high-yield spread, core PCE and fed funds, plus the 2-year yield for the rate regime's market-path proxy. All come from FRED except the ISM PMI, which Troy enters by hand (6.2).
- **Three substitutes** for the shadow variant and the backtest (6.9, section 9): Moody's Baa minus 10-year for the high-yield spread, the Chicago Fed National Activity Index for ISM, and monthly 10-year minus 3-month bill for the curve before 1982.
- **About 20 dashboard-only series** shown as cards (growth, labor, inflation, rates, liquidity and credit, other), plus the NBER recession indicator for chart shading. Payrolls also triggers the monthly run.
- The high-yield and investment-grade spreads are kept only 3 years on FRED and are for internal use per ICE's terms (section 9).

The full catalog with source IDs, frequencies, which rules use each series and which IDs are verified is in spec 8.

### 6.2 ISM PMI manual entry

ISM publishes the manufacturing PMI on the first business day of each month in a free report on ismworld.org. FRED removed ISM data in 2016, and ISM's own historical data is not free in bulk **(guess)**.

- The dashboard shows an "Enter ISM PMI" box from the release day until a value is entered, with the month pre-filled. CLI entry is the alternative.
- Validation: value between 25 and 75, month not already entered (a correction replaces it and keeps the old row closed, as with any revision).
- Until a month's PMI is entered, rules R4 and E1 show "no data" and the thresholds in 6.4 apply, so the verdict is provisional where it matters. When the value is entered (with its official release date as `realtime_start`, so it was legitimately known on the run date), the latest month's run is redone and replaces the provisional verdict (6.5.2).
- **Initial history:** the live rules need at least 4 months (E1 looks back 3 months). Troy types in the last 27 months once from ISM's monthly reports, so the first-run seed (6.5.1) has ISM values for all 24 replayed months **(guess: about 20 minutes)**.

### 6.3 Rules

The classifier doc is the source of truth for thresholds; `config/rules/m1_classifier.yaml` is its machine copy, holding every number under the same key as the classifier doc's Thresholds table, so a test can check they match (spec 9). Rules are built from a fixed set of transforms (3-month change, year over year, distance from a 12-month low, inverted within the past 24 months and so on). Adding a transform is a code change; changing a number is a change to the classifier doc and the config in the same pull request.

Monthly values: each monthly series uses its latest published month; daily series use the mean of the last complete calendar month, never the partial current one; weekly claims stay weekly (spec 9.1).

#### 6.3.1 Three-valued logic

Every condition returns met, not met or no data. `all` and `any` combine them so that missing data only matters when it could change the answer:

- `all`: not met if any part is not met; otherwise no data if any part has no data; otherwise met.
- `any`: met if any part is met; otherwise no data if any part has no data; otherwise not met.

So R4 with no ISM value but industrial production up year over year is "not met", not "no data", because ISM could not change it. Only a rule that ends as no data counts toward `needs_with_missing` (6.4).

#### 6.3.2 Readings chosen for the ambiguous rules

The classifier doc's prose allows more than one reading for three rules. The design picks one, and the doc's prose now states it:

- **L1 "no longer falling"**: the 3-month change in unemployment is at or above 0 (a new key, `L1.unrate_change_3m` = 0). This mirrors E2's window, so one noisy month cannot flip it. Alternative not taken: the 1-month change.
- **L4 "hikes totalling 1.0 point in the prior 18 months"**: the net rise of monthly fed funds from its lowest point in the past 18 months to now, not the sum of every hike. Net rise is not inflated by small up-and-down moves in monthly averages, and it shrinks automatically once the Fed starts cutting. "On hold" means `fed_action` is not `easing`. L4 uses the Fed's own moves only; the market-path proxy is not part of it, so an uncalibrated proxy cannot move a phase rule.
- **L5 "up 0.75 points over 3 months, from its 12-month low"**: the spread is at least 0.75 above its lowest monthly value of the past 3 months, and that low was also the lowest of the past 12 months. That is the literal reading: a fresh widening off the cycle low. Alternative not taken: 0.75 above the 12-month low at any time, which keeps firing long after the widening.
- **"Inverted"** (L3, alert 4) means a negative monthly mean of `curve_10y3m`, not a single negative day.

### 6.4 Classifier run

For a given `as_of` date (the day of the jobs report for live monthly runs; the historical jobs-report dates in 7 for the backtest):

1. **Assemble inputs.** For each input, read the point-in-time series as of `as_of` and build monthly values as in spec 9.1 (daily series by calendar-month mean **(guess: mean rather than month-end, to reduce noise)**; weekly claims stay weekly). Each series' month m is its latest month published by `as_of`.
2. **Compute transforms** named in the rules file (spec 9.1).
3. **Evaluate rules.** Each rule returns met, not met, or no data, with its value and threshold, combining parts with the three-valued logic in 6.3.1.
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

The weekly check runs steps 1 to 4 on the latest data, with the same month rule (spec 9.1), and stores a `weekly_check` verdict. Claims move it every week; the daily inputs move it once a month, and alert 5 reads daily data directly. It can raise alerts 3 to 5 and show "early warning: Recession rules 1 of 4 met" on the page, but it never changes `m1_state` (the classifier doc: a weekly check cannot change the phase on its own).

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

- **Fed action:** change in the monthly average fed funds rate over the last `regime.window_months` (6) months, the same `fed_action` transform L4 uses (spec 9.1). Down 0.5 points or more is Easing; up 0.5 or more is Tightening; otherwise On hold.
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

## 8. Implementation spec

Schemas, the series catalog, the rules file, transforms, jobs, schedule, data checks, the Claude call settings, the test plan and the build plan's milestone checks are in the [implementation spec](../specs/m1-macro-and-data-layer.md). Behavior is described only here; shapes and numbers only there, and thresholds only in the classifier doc.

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
- [x] Derived values: computed on the fly, not stored (spec 2), per the 2026-12-11 review.
- [ ] Carried from the classifier doc and still open: persistence for Late (2 or 3 runs), quantitative tightening and the regime, a single recession-probability number, valuation as a rule input.

## 11. Guesses in this design

FRED's morning availability time; the 60-second writer retry being enough; raw-file retention; jump-check threshold; 20-year default lookback; Claude note cost; FRED IDs not marked verified; `T10Y3M` and `CFNAI` start dates; ISM bulk history not being free; monthly averaging of daily inputs; Mid-phase confidence wording; regime proxy threshold and no regime persistence; alert 3 re-arm level and alert 5 measurement window; ALFRED vintage coverage before the 1990s, including payrolls vintages for the run calendar; golden test months; time for Troy to enter 27 months of PMI; 24 months being enough for the first-run seed to wash out its starting assumption.
