# Design: M5 Portfolio constructor

Dec 11, 2026 · Troy · Status: draft for review · Build plan Phase 3 (M5 v1: cash, sleeves, sector weights) and Phase 5 (investigation tasks and the M7 review loop)

This is the detailed design for M5, the module that turns the market read and the chosen investor profile into a suggested allocation, hands one investigation task per sleeve to the stock layer, and reviews the sub-portfolios that come back. It is written so a later thread can implement it without asking questions. It contains no implementation code; table schemas and config examples are part of the design. Items marked **(guess)** are unverified assumptions, **(open)** items need Troy's decision, and **(proposed)** marks an interface that another module's design still has to confirm.

**Why M5 is designed before M2 to M4.** Troy chose (2026-12-11) to design M5 ahead of M2, M3 and M4, so that those designs know exactly what M5 needs from them. The build order in the build plan is unchanged. To limit rework, everything M5 reads from M1 to M4 is written in section 4 as an interface spec marked **proposed**: each upstream design confirms or amends its contract, and an amendment lands as a PR to this doc. M5 also defines what it does when an input is missing (section 4.8), so it can run in Phase 3 before M4 exists.

Related docs: [spec](../spec.md), [investor profile weights](../investor-profile-weights.md), [classifier rules](../macro-cycle-classifier.md), [build plan](../build-plan.md), [M1 Macro and data layer](m1-macro-and-data-layer.md).

## 1. Summary

- **A deterministic rules engine, as the build plan recommends.** No optimiser and no Claude in the numbers. Every weight on the page traces to one rule, one config value and one input, so Troy can disagree with a specific step.
- **Five steps, always in the same order:** cash level from the profile range and cycle phase; sleeve mix (theme, core quality, defensive) from the profile's base mix plus the cycle shift; sector targets as S&P 500 weights tilted by M3's rank within the profile's maximum deviation; a sleeve-by-sector grid that places each sleeve's budget in sectors without breaking the sector targets; and one investigation task per cell of that grid.
- **All three profiles are computed on every run**, so switching profile on the page is instant and shows the same market read under different rules (the spec's "switching profile rebuilds the suggested portfolio from the same market read").
- **Inputs degrade gracefully.** Without M3, sector tilts come from a fixed cycle-phase table at half strength. Without M4, there is no theme sleeve and its share goes to core quality, as the build plan says. Without M2, nothing changes, because sentiment does not move the numbers unless Troy turns that setting on. Without a confirmed M1 phase, the allocation is neutral. The page always says which inputs were live and which fallback ran.
- **Outputs:** an allocation verdict per profile in the shared `verdicts` table, M5's own tables for sector targets, sleeves and tasks, and (from Phase 5) the final model portfolio.
- **The review loop is bounded.** M7 returns a sub-portfolio per task; M5 checks it against position caps, sector and sleeve budgets, overlap between sleeves and name counts. M5 fixes what it can itself (trimming caps, moving excess to the next-ranked candidate), returns a task with reasons at most twice, then accepts what passes and places any shortfall by a fixed rule.
- **Claude writes one paragraph per profile per rebuild** explaining what changed and why. It never changes a number.
- **Section 12 lists readings of the weights doc** that this design had to choose because the doc is silent (for example cash in Late for Aggressive and Balanced). Each has a default here and is listed for Troy to confirm.

## 2. Scope

**In scope:** M5's input contracts (proposed) from M1, M2, M3, M4, the profile config and market data; fallbacks for each missing input; the construction rules for cash, sleeve mix, sector targets, the sleeve-by-sector grid and investigation tasks; the task contract to M6 and M7 (proposed); the sub-portfolio contract back from M7 (proposed); the review loop; schemas; run cadence; the Claude-written note; the Portfolio page; config files; testing.

**Out of scope:** how M6 screens and how M7 values or weights names inside a task (their designs); how M3 ranks sectors and how M4 finds themes (their designs; only the shape of what they hand M5 is fixed here); real holdings, trades and tax (the spec: research tool only); any change to the build plan's phase order.

**Decisions carried in:** S&P 500 universe only; long-term horizon; three profiles (Aggressive growth, Balanced, Conservative) set every weight and limit, with the numbers in the weights doc accepted as drafted; neutral baseline is the S&P 500's own sector weights; sleeves are theme, core quality and defensive; Claude proposes themes and Troy approves; Fear & Greed stays a placeholder; free data only; Claude API for written parts; no options, shorting or leverage (the spec's guess, kept); fixed rules rather than an optimiser (build plan recommendation).

## 3. Where M5 sits

### 3.1 Package layout

M5 follows the layout in the [M1 design, section 3](m1-macro-and-data-layer.md#3-project-layout):

```
trader_desk/
  config/
    profiles.yaml              # the weights doc's numbers, mirrored key by key (section 9.1)
    rules/m5_constructor.yaml  # M5's own parameters: tilt mapping, fallback table, sizing (section 9.2)
  engines/m5_portfolio/
    inputs.py                  # reads and validates the upstream contracts (section 4)
    allocate.py                # cash, sleeve mix, sector targets, grid (section 5)
    tasks.py                   # investigation tasks (section 5.6)
    review.py                  # sub-portfolio checks and adjustments (section 7)
    note.py                    # Claude paragraph (section 8)
  dashboard/pages/03_portfolio.py
```

Like every engine, M5 reads only from the store and writes only to it. It never calls M1 to M4, M6 or M7 directly; the orchestrating CLI command sequences the engines (3.3).

### 3.2 Cadence and triggers

| Run | When | What it does |
| --- | --- | --- |
| Monthly rebuild | After the M1 monthly run on jobs-report day (the spec's monthly rebuild) | Full allocation for all three profiles; new task set (Phase 5) |
| Phase-change rebuild | Not a separate run | The weights doc says cycle shifts take effect at the monthly rebuild after a phase change is confirmed. Since M1 confirms phases only on monthly runs, the next monthly rebuild is the one right after it |
| On-demand rebuild | `desk run m5 --as-of <date>` | Same as monthly; used after a config change or for a past date |
| Weekly refresh | Never | M3's weekly rank changes do not move the allocation between monthly rebuilds, to keep the model portfolio stable. The page shows "M3 has changed since this allocation" when the latest weekly rank differs **(guess)** |

Every run is a pure function of `(as_of, store, profiles.yaml, m5_constructor.yaml)`, reading upstream verdicts as of that date, so a past allocation can be reproduced and a later backtest can loop over dates the way the M1 backtest does.

### 3.3 Run sequence

```mermaid
flowchart LR
  V[(Upstream verdicts M1 to M4)] --> A[M5 allocate: all 3 profiles]
  A --> T[(m5_tasks)]
  T --> S[M6 screen per task]
  S --> E[M7 sub-portfolio per task]
  E --> R[M5 review]
  R -- accepted --> P[(m5_portfolio)]
  R -- returned with reasons, max 2 rounds --> S
```

`desk run portfolio --profile balanced` runs the whole sequence for one profile. The allocation (left half) is always computed for all three profiles; the stock loop (right half) runs for the **active profile** set in `settings.toml` and for the others on demand, because each loop asks M7 for theses on new candidates **(guess: running all three loops monthly is affordable, but not needed until Troy wants to compare full portfolios)**.

## 4. Input contracts (proposed)

### 4.1 Conventions for every input

- **Source of truth is the `verdicts` table** (M1 design, 4.3) plus the shared foundation tables. M5 reads the latest verdict per module with `as_of` on or before the rebuild date and `run_kind` not `backtest`, unless a contract below names a module-specific table.
- **Each input gets a status** recorded on the M5 run: `live` (fresh and valid), `stale` (older than its freshness limit), `invalid` (fails a contract check, such as 10 sector ranks instead of 11), or `missing` (no record). Anything other than `live` triggers that input's fallback (4.8), and the page names it.
- **M5 stores the `verdict_id` of every input it used**, so an allocation stays explainable after the upstream module reruns.
- **Upstream modules own their contract.** When the M2, M3 or M4 design is written, it either confirms its subsection here or amends it in the same PR. Until then the fields below are what M5 will be built against.

### 4.2 From M1: cycle phase and rate regime

M1 is designed and merged, so this contract mostly restates its verdict record. One proposed amendment is marked.

| Field | Where | Use in M5 |
| --- | --- | --- |
| `label.phase` | `verdicts`, module `m1`, `variant = primary`, `run_kind = monthly` | Cash level (5.2), sleeve shift (5.3), fallback sector tilts (5.4) |
| `label.regime` | Same record | Shown in the reasoning; does not move numbers in v1 (see below) |
| `provisional` | Same record | Shown on the page; does not stop the rebuild |
| `confidence.months_in_phase` | Same record | Shown on the page |
| `label.confirmed_since` | **Proposed amendment** to M1's label | Lets M5 show "Late since Mar 2026" without reading `m1_state` |
| Shadow disagreement | `verdicts`, `variant = shadow`, same `as_of` | Shown as a note on the Portfolio page; never changes the allocation |

- **Which phase.** M5 uses the **confirmed** phase, never the raw or candidate phase, so the allocation moves only when the classifier's persistence rule has been met. Proposed: M1's design states that `label.phase` is the confirmed phase (its 6.8 headline already shows the confirmed one; the verdict schema does not say so explicitly).
- **Freshness:** stale after 45 days **(guess)**, which tolerates a late jobs report but not a missed month.
- **Rate regime.** The weights doc has no rule that uses the regime, so v1 shows it in the reasoning and on the page but does not use it in any number. Whether it should (for example, a small underweight in rate-sensitive Real Estate and Utilities under Tightening) is **(open)**, question 6.

### 4.3 From M2: sentiment and market valuation (proposed)

| Field | Type | Notes |
| --- | --- | --- |
| `label.fear_greed` | INTEGER 0 to 100, or null | CNN Fear & Greed reading. Stays a placeholder until its access method is decided (Troy, 2026-12-10), so null is a normal value |
| `label.fear_greed_zone` | VARCHAR | `extreme_fear`, `fear`, `neutral`, `greed`, `extreme_greed` |
| `label.valuation_pctile` | DOUBLE 0 to 100 | S&P 500 valuation percentile versus 20 years (the spec's M2 verdict) |
| `as_of` | DATE | Freshness: stale after 10 days **(guess)** |

**Use in M5:** none by default. The weights doc leaves open whether extreme sentiment should shift cash, and the build plan says to build it as an off-by-default setting. When Troy turns on `sentiment_cash.enabled`, extreme fear moves cash one third of the way down its profile range, and extreme greed with a valuation percentile at or above 80 moves it one third of the way up, never outside the range **(guess on both sizes)**. With the setting off, M2's reading is still shown on the page beside the allocation.

### 4.4 From M3: sector ranking (proposed)

M3 writes one verdict per weekly run; its `evidence` list or a dedicated table holds one row per GICS sector:

| Field | Type | Notes |
| --- | --- | --- |
| `gics_sector` | VARCHAR | The 11 GICS sector names exactly as in `universe.gics_sector` |
| `rank` | INTEGER 1 to 11 | 1 = strongest. No ties; M3 breaks ties |
| `score` | DOUBLE | M3's composite score. Shown, not used, in v1 |
| `label` | VARCHAR | M3's one-line read, such as "leading, earnings-backed" |
| `as_of` | DATE | Freshness: stale after 14 days **(guess)** |

**Contract checks:** exactly 11 rows, ranks 1 to 11 each used once, sector names match the universe. A failed check makes the input `invalid`.

**Use in M5:** the rank sets each sector's tilt (5.4). The weights doc says the deviation is "scaled by M3's sector rank", so M5 uses rank, not score. Using the score instead (so two close sectors get close tilts) is a later option M3's design can propose.

### 4.5 From M4: active themes (proposed)

Claude proposes themes; Troy approves which become active. M5 reads only **active** themes, from a table M4 owns (`m4_themes` plus `m4_theme_members`; names to be fixed by M4's design):

| Field | Type | Notes |
| --- | --- | --- |
| `theme_id` | VARCHAR | Stable across months |
| `name`, `thesis` | VARCHAR | Shown on tasks and the page |
| `status` | VARCHAR | M5 reads `active` only. `active` is set by Troy's approval, never by Claude |
| `stage` | VARCHAR | `emerging`, `accelerating`, `mainstream`, `fading` |
| `priority` | INTEGER | Troy's order among active themes, set when approving; 1 = first |
| `approved_at` | TIMESTAMP | |
| Members: `ticker`, `exposure_share`, `confidence` | per theme | `exposure_share` is the share of the company's revenue tied to the theme, 0 to 1 (spec) |

**Use in M5:**

- **Which themes get budget:** active themes not in the `fading` stage, in Troy's priority order, up to `max_themes` (default 3 **(guess)**). A fading theme keeps no new budget; it drops out at the next rebuild.
- **Split of the theme sleeve:** equal across the themes that get budget **(guess; an alternative is by M4's confidence)**.
- **Sector mix of a theme:** each member's market cap times its `exposure_share`, summed by GICS sector and normalised to 1. This decides where a theme's budget sits in the grid (5.5).
- **Members with `exposure_share` below 0.2** do not count toward the sector mix and are not eligible for the theme's tasks **(guess)**.
- **Freshness:** themes do not go stale by date; they stay active until Troy deactivates them or M4 marks them fading.

### 4.6 From the profile config

`config/profiles.yaml` mirrors the weights doc exactly (9.1). M5 reads, per profile: sleeve base mix, cash range, maximum sector deviation, maximum single position, names range, screen weights (passed through to M6), margin of safety (passed through to M7), and the cycle-response table. A parity test keeps the YAML and the weights doc in step (section 11).

### 4.7 From market data: the S&P 500 baseline

| Need | Source | Notes |
| --- | --- | --- |
| Members and GICS sectors | `universe` table (M1 design, 4.3) | Dated rows, so a past rebuild uses the membership known then |
| S&P 500 sector weights (the baseline) | **Primary:** the SPY holdings file's per-company weights, summed by sector. **Fallback:** market caps computed as EDGAR shares outstanding times `prices_daily.close` | SPY's file reflects the index's float adjustment, which the computed caps lack. Whether the SPY file stays freely downloadable is **(guess: check in Phase 0)**. Share classes of one company (GOOGL, GOOG) are summed |
| Market caps per company | Computed as above | Used for theme sector mixes (4.5) |
| Freshness | Weights as of the last trading day on or before `as_of` | Stale after 7 days; with no baseline at all, the run fails, since nothing can be computed |

The baseline is stored per run (`m5_sector_targets.sp500_weight`), so each allocation shows the index weights it was measured against.

### 4.8 Fallbacks when an input is missing

| Input not live | What M5 does | Page shows |
| --- | --- | --- |
| **M1 phase** (none confirmed yet, or stale) | Neutral posture: Mid row of the cycle table (base sleeve mix), cash at the midpoint of the profile range, and no phase-based tilts if M3 is also missing | "No confirmed cycle phase: neutral allocation" |
| **M1 regime** | Nothing changes (the regime moves no numbers in v1) | Regime shown as unknown |
| **M2** | Nothing changes (sentiment is off by default). If `sentiment_cash` is on, it is skipped for this run | "Sentiment unavailable: cash rule skipped" only when the setting is on |
| **M3** | Sector tilts come from the **phase tilt table** (5.4) at half strength. If M1 is also missing, sectors sit at S&P 500 weight | "Sector tilts from cycle phase table: no current sector ranking" |
| **M4** (not built, or no active theme) | No theme sleeve. Its share, after the cycle shift, goes to core quality (the build plan's rule) | "No active themes: theme share held in core quality" |
| **Baseline weights** | Run fails with a clear message; the page keeps the last good allocation | "Allocation from <date>: index weights unavailable" |

In Phase 3, M4 does not exist yet, so the theme-sleeve fallback is the normal state, and M2 may be a placeholder. Neither blocks the Phase 3 gate.

## 5. Construction rules

### 5.1 Order of steps

For each profile, every run:

1. **Cash** (5.2): from the profile's cash range and the confirmed phase.
2. **Sleeve mix** (5.3): base mix, plus the cycle shift, then the theme share folded into core if no theme gets budget. Expressed as % of equity, where equity = 100% minus cash.
3. **Sector targets** (5.4): S&P 500 weight plus a tilt from M3's rank (or the phase table), within the profile's deviation limit. Expressed as % of equity; multiplied by equity to get % of portfolio.
4. **Grid** (5.5): theme sleeves placed first, defensive next, core quality takes the rest of each sector. Sector targets are hard; sleeve totals are met exactly unless capacity runs out, which is reported.
5. **Tasks** (5.6): one per non-empty cell of the grid, after small cells are merged, each sized with a names range and a position cap.

Every number carries a `rule_ref` (such as `cash.phase.late` or `tilt.m3.rank`) and the input it came from, which is what the page's "why this weight" links show (M5.4 milestone).

### 5.2 Cash

| Phase | Rule | Source |
| --- | --- | --- |
| Early, Mid | Bottom of the profile's cash range | Weights doc, "how each setting is applied" |
| Late | Conservative: top of range (cycle table). Aggressive and Balanced: **midpoint of range** | Cycle table names only Conservative; the general rule says cash "moves up in Late". Midpoint is this design's reading, section 12 item 1 |
| Recession | Top of range, all profiles | Cycle table |
| No confirmed phase | Midpoint of range | Fallback 4.8 |

Then the optional sentiment adjustment (4.3), clamped to the range. Resulting cash with the drafted numbers:

| Phase | Aggressive (0 to 5%) | Balanced (0 to 10%) | Conservative (5 to 20%) |
| --- | --- | --- | --- |
| Early, Mid | 0% | 0% | 5% |
| Late | 2.5% | 5% | 20% |
| Recession | 5% | 10% | 20% |

### 5.3 Sleeve mix

Start from the profile's base mix (theme / core / defensive, % of equity), apply the cycle row, then fold.

| Phase | Aggressive (base 40 / 50 / 10) | Balanced (base 20 / 60 / 20) | Conservative (base 10 / 50 / 40) |
| --- | --- | --- | --- |
| Early | Theme +5 from core: 45 / 45 / 10 | Core +5 from defensive: 20 / 65 / 15 | Core +5 from defensive: 10 / 55 / 35 |
| Mid | 40 / 50 / 10 | 20 / 60 / 20 | 10 / 50 / 40 |
| Late | 10 from theme to core: 30 / 60 / 10 | 10 to defensive, taken from theme and core in proportion: 17.5 / 52.5 / 30 | 15 to defensive, in proportion: 7.5 / 37.5 / 55 |
| Recession | 15 from theme, split equally to core and defensive: 25 / 57.5 / 17.5 | 15 to defensive, in proportion: 16.25 / 48.75 / 35 | 20 to defensive, in proportion: 6.67 / 33.33 / 60 |

- **Shifts with no stated source.** Where the cycle table says "N points to defensive" without saying from where, the points come from theme and core in proportion to their current size. Where the table says "from theme to core and defensive", the points split equally. Aggressive Early's "theme +5" comes from core. These are this design's readings (section 12 items 2 and 3).
- **Floor:** no sleeve goes below 0; a shift larger than its source takes what is there.
- **Fold:** if no theme gets budget (4.5, 4.8), the theme share after the shift moves to core. Applying the shift before the fold means the result is the same whichever order a reader does it in, because the proportional rule commutes with the fold (for example Balanced Late without M4: 0 / 70 / 30 either way).
- **Tolerance:** sleeve totals are targets; the grid (5.5) and small-cell merging (5.6) may move them by up to `sleeve_tolerance` (default 2.5 points of equity **(guess)**). A larger drift is shown as a warning, not an error.

### 5.4 Sector targets

All sector numbers here are % of equity, so a profile with 20% cash is still measured against the index on the part it invests. Deviation limits are applied on this basis **(guess: the weights doc does not say whether deviation is measured on equity or on the whole portfolio; measuring on equity keeps cash from counting as an underweight in every sector)**.

1. **Tilt score per sector,** from -1 to +1:
   - **With M3 live:** `score = (6 - rank) / 5`, so rank 1 is +1, rank 6 is 0, rank 11 is -1. The 11 scores sum to zero.
   - **Without M3, with a confirmed phase:** the phase tilt table below, times `fallback_strength` (default 0.5).
   - **Neither:** score 0 for every sector.
2. **Raw target** = S&P 500 weight + score times the profile's maximum deviation (10, 5 or 3 points).
3. **Bounds:** at most S&P weight + max deviation; at least the larger of S&P weight - max deviation and `floor_share` (default 25% **(guess)**) of the S&P weight. The floor keeps a profile from dropping a small sector entirely; for example Balanced cannot take Real Estate at 2.2% to zero.
4. **Normalise to 100%:** clamping breaks the zero sum, so the difference is spread across sectors that are not at a bound, in proportion to their S&P weight, repeating until the total is 100% and every sector is within bounds. This always converges because the bounds bracket the S&P weights, which sum to 100%.
5. **Portfolio weight** = target times equity share.

**Phase tilt table (fallback only).** A conventional sector-rotation reading, used only when M3 is not live. Scores are before `fallback_strength`. **(guess: the table is a common textbook pattern, not tested on this desk's data; whether Troy wants it at all is question 4)**

| Sector | Early | Mid | Late | Recession |
| --- | --- | --- | --- | --- |
| Information Technology | +0.5 | +1 | -0.5 | -0.5 |
| Financials | +1 | 0 | 0 | -1 |
| Consumer Discretionary | +1 | 0 | -1 | -0.5 |
| Communication Services | 0 | +0.5 | 0 | 0 |
| Health Care | -0.5 | 0 | +1 | +1 |
| Industrials | +1 | +0.5 | 0 | -1 |
| Consumer Staples | -1 | -0.5 | +1 | +1 |
| Energy | 0 | 0 | +1 | -0.5 |
| Utilities | -1 | -0.5 | +0.5 | +1 |
| Real Estate | +0.5 | 0 | -0.5 | 0 |
| Materials | +0.5 | 0 | +0.5 | -0.5 |

The scores need not sum to zero; step 4 restores the total.

### 5.5 The sleeve-by-sector grid

Sleeves say *what kind* of stock; sector targets say *where*. The grid has one cell per sleeve (each theme is its own sleeve) and sector, with row totals equal to the sector targets and column totals equal to the sleeve budgets. M5 fills it in a fixed order, which is easier to explain than a fitting algorithm:

1. **Theme sleeves first,** in Troy's priority order. Each theme's budget is spread across sectors by its sector mix (4.5), capped in each sector at `theme_cap_share` (default 75% **(guess)**) of that sector's target minus what earlier themes already took. Budget that does not fit in one sector is spread over the theme's other sectors by the same mix; budget that fits nowhere goes to core quality and is reported as "theme capacity short by N points".
2. **Defensive sleeve next,** as a mandate (stable earnings, strong balance sheet, dependable dividends) rather than a list of sectors, because a 55% defensive sleeve (Conservative, Late) cannot fit inside Staples, Utilities and Health Care, which are about 17% of the index:
   - **Tier 1:** Consumer Staples, Utilities and Health Care, in proportion to their remaining room, each up to `defensive_cap_share` (default 80% **(guess)**) of its target, so each keeps some core quality.
   - **Tier 2:** what is left is spread over the other sectors in proportion to their remaining room. A tier-2 sector whose share would be below `min_cell` is dropped from tier 2 and the spread is redone, smallest first, so defensive budget lands in a few sectors in useful sizes instead of 0.3% everywhere.
3. **Core quality takes the rest** of each sector. Its total is then exactly equity minus theme minus defensive.

Sector targets are never broken by the grid. Sleeve totals are met exactly unless theme capacity runs short (step 1), which is the only way the grid itself moves a sleeve.

### 5.6 Investigation tasks and sizing

Each non-empty cell becomes one investigation task, after small cells are merged.

- **Small cells:** a cell below `min_cell` (default 1.5% of portfolio **(guess)**) merges into the largest other cell in the same sector, so sector targets hold and sleeve totals move a little (within `sleeve_tolerance`). A sector whose whole target is below `min_cell` stays as one core task, so every sector with a weight is still filled.
- **Average position** = equity divided by the midpoint of the profile's names range (Balanced: 95% / 25 = 3.8% at 5% cash).
- **Names per task:** at least `ceil(cell weight / max position)` and at least 1; target `max(that minimum, round(cell weight / average position))`; the range given to M6 and M7 is target to target + 1.
- **Total names check:** if the sum of targets falls outside the profile's names range, the average position is adjusted (one step of ±10%, repeated **(guess)**) and targets recomputed until it falls inside, or the run warns that the range cannot be met with these cells.
- **Mandate per sleeve type** (passed to M6 as filters; the M6 design fixes the factor definitions):

| Sleeve type | Eligibility | Screen weights passed to M6 |
| --- | --- | --- |
| Theme | GICS sector of the cell, and member of the theme with `exposure_share` of at least 0.2 | The profile's screen weights |
| Core quality | GICS sector of the cell; quality score at or above the 50th percentile within sector **(guess)** | The profile's screen weights |
| Defensive | GICS sector of the cell; earnings stability and balance-sheet filters (M6 design to define) | Fixed defensive set: quality 45 / value 20 / growth 0 / income 35, for every profile **(open, question 5)** |

### 5.7 Worked example (dummy numbers)

Balanced profile, Late cycle confirmed, M3 live, M4 not built. S&P weights and ranks are invented for the example.

- **Cash:** Late, Balanced: midpoint of 0 to 10% = 5%. Equity 95%.
- **Sleeves:** Late shifts 10 to defensive (17.5 / 52.5 / 30), no themes, so fold: 0 / 70 / 30 of equity = core 66.5%, defensive 28.5% of portfolio.
- **Sector targets:** maximum deviation 5 points, tilts from rank.

| Sector | Rank | S&P | Raw | Target (equity) | Active | Target (portfolio) | Defensive | Core |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Energy | 1 | 3.0 | 8.00 | 7.94 | +4.94 | 7.54 | 0 | 7.54 |
| Health Care | 2 | 9.5 | 13.50 | 13.30 | +3.80 | 12.64 | 10.11 | 2.53 |
| Consumer Staples | 3 | 5.0 | 8.00 | 7.90 | +2.90 | 7.50 | 6.00 | 1.50 |
| Utilities | 4 | 2.5 | 4.50 | 4.45 | +1.95 | 4.23 | 3.38 | 0.85 |
| Financials | 5 | 13.5 | 14.50 | 14.22 | +0.72 | 13.51 | 3.03 | 10.47 |
| Industrials | 6 | 8.5 | 8.50 | 8.32 | -0.18 | 7.91 | 0 | 7.91 |
| Materials | 7 | 2.3 | 1.30 | 1.25 | -1.05 | 1.19 | 0 | 1.19 |
| Communication Services | 8 | 10.0 | 8.00 | 7.79 | -2.21 | 7.40 | 0 | 7.40 |
| Real Estate | 9 | 2.2 | -0.80 | 0.55 | -1.65 | 0.52 | 0 | 0.52 |
| Consumer Discretionary | 10 | 10.5 | 6.50 | 6.28 | -4.22 | 5.97 | 0 | 5.97 |
| Information Technology | 11 | 33.0 | 28.00 | 28.00 | -5.00 | 26.60 | 5.97 | 20.63 |
| **Total** | | 100 | | 100 | 0 | 95.00 | 28.50 | 66.50 |

Real Estate hits its floor (25% of 2.2%) and Technology hits its maximum underweight; normalisation takes the 1.35 points Real Estate could not give up from the sectors not at a bound. Defensive fills Health Care, Staples and Utilities to 80% of their targets (19.49 points), and the remaining 9.01 points go to tier 2, where only Technology and Financials are large enough to take a share above 1.5%.

- **Tasks:** the Utilities core cell (0.85%) is below `min_cell` and merges into Utilities defensive (4.23%); defensive drifts to 29.35%, within tolerance. That leaves 15 tasks; with an average position of 3.8% and a 5% cap, the names targets sum to 29, inside Balanced's 20 to 30. Two examples as tasks would read: "Fill a 20.6% Information Technology core quality sleeve, 5 to 6 names, max 5% each" and "Fill a 10.1% Health Care defensive sleeve, 3 to 4 names, max 5% each".

## 6. Outputs

### 6.1 Schemas

Every table also gets `ingested_at` and `ingest_run_id`, as in the M1 design.

**`m5_runs`**: one row per profile per rebuild.

| Column | Type | Notes |
| --- | --- | --- |
| `m5_run_id` | VARCHAR PK | ULID |
| `as_of` | DATE | Rebuild date |
| `profile` | VARCHAR | `aggressive`, `balanced`, `conservative` |
| `run_kind` | VARCHAR | `monthly`, `on_demand`, `backtest` |
| `inputs` | JSON | Per input: `{status, verdict_id, as_of}` for m1, m2, m3, m4, baseline |
| `fallbacks` | JSON | List of fallback rules applied (4.8) |
| `cash`, `equity` | DOUBLE | % of portfolio |
| `sleeve_mix` | JSON | Base, after shift, after fold, final after merges, each `{theme, core, defensive}`, with per-theme split |
| `warnings` | JSON | Sleeve drift, theme capacity short, names range not met |
| `config_hash` | VARCHAR | Hash of `profiles.yaml` and `m5_constructor.yaml` |
| `status` | VARCHAR | `allocated`, `tasks_open`, `complete`, `superseded`, `failed` |

**`m5_sector_targets`**: 11 rows per run: `m5_run_id`, `gics_sector`, `sp500_weight`, `tilt_source` (`m3`, `phase_table`, `none`), `tilt_input` (rank or phase), `tilt_score`, `raw_target`, `bound_hit` (`floor`, `min`, `max`, null), `target_equity`, `target_portfolio`, `rule_ref`.

**`m5_cells`**: the grid after merges: `cell_id`, `m5_run_id`, `sleeve_type` (`theme`, `core`, `defensive`), `theme_id` (null unless theme), `gics_sector`, `weight` (% of portfolio), `merged_from` (list of cell ids merged in), `rule_ref`.

**`m5_tasks`**: one per cell; the contract in 6.2.

**`m5_submissions`**, **`m5_reviews`**: section 7.

**`m5_portfolio`**: the final model portfolio per run (7.5): `m5_run_id`, `ticker`, `weight`, `task_ids` (more than one if a name sits in two sleeves), `sleeve_types`, `gics_sector`, `buy_below`, `price_at_review`, `m7_thesis_id`, `reason` (rule-generated text, such as "Rank 2 in Health Care defensive screen; 18% below fair value").

### 6.2 Investigation task contract to M6 and M7 (proposed)

What M5 writes in `m5_tasks`, for the M6 and M7 designs to confirm or amend:

| Field | Type | Notes |
| --- | --- | --- |
| `task_id` | VARCHAR PK | ULID |
| `m5_run_id`, `profile`, `as_of` | | Which allocation asked |
| `sleeve_type`, `theme_id`, `gics_sector` | | The cell |
| `title` | VARCHAR | "Fill a 12% Information Technology theme sleeve, theme AI infrastructure, 3 to 5 names, max 4% each" |
| `target_weight` | DOUBLE | % of portfolio |
| `weight_tolerance` | DOUBLE | Accepted shortfall or excess, default 0.25 points **(guess)** |
| `names_min`, `names_max` | INTEGER | From 5.6 |
| `max_position` | DOUBLE | The profile's cap |
| `eligibility` | JSON | Sector, theme membership and minimum exposure, sleeve filters (5.6) |
| `screen_weights` | JSON | `{quality, value, growth, income}` for M6 |
| `margin_of_safety` | DOUBLE | For M7's buy-below price |
| `exclude_tickers` | JSON | Names M5 asks not to use (filled on a returned task, 7.3) |
| `round` | INTEGER | 1, then 2 or 3 if returned |
| `status` | VARCHAR | `open`, `submitted`, `accepted`, `returned`, `closed_partial`, `cancelled` |
| `rationale` | VARCHAR | Rule-generated: which rules and inputs set this cell |

M6 reads open tasks and writes its ranked candidates (its own table); M7 reads those and writes a submission (7.1). Neither module needs to know about the other sleeves; M5 handles everything that spans tasks.

### 6.3 Verdict record

One row per profile per rebuild in the shared `verdicts` table:

- `module` = `m5`, `variant` = the profile key (the column exists for variants; for M5 the variants are the profiles), `run_kind` as in `m5_runs`.
- `headline`: "Balanced · Late cycle · 5% cash · 15 sleeves" in Phase 3; "Balanced · Late cycle · 5% cash · 27 names" once the portfolio is complete.
- `label`: `{"cash":5.0,"sleeves":{"theme":0,"core":70,"defensive":30},"overweights":["Energy","Health Care"],"underweights":["Information Technology","Consumer Discretionary"]}`.
- `confidence`: `{"inputs_live":["m1","m3"],"fallbacks":["m4_no_theme"],"provisional_upstream":false}`.
- `evidence`: one entry per rule applied, with its input value and config key.
- `note`: the Claude paragraph (section 8).

## 7. Review loop with M7

### 7.1 Sub-portfolio contract from M7 (proposed)

**`m5_submissions`**: one row per task per round.

| Field | Type | Notes |
| --- | --- | --- |
| `submission_id` | VARCHAR PK | |
| `task_id`, `round` | | |
| `holdings` | JSON | List of `{ticker, weight, m6_rank, fair_value, buy_below, price, quality_score, thesis_id}`; `weight` in % of portfolio |
| `next_candidates` | JSON | Further names that passed both quality and price, in M6 rank order, with suggested weights; M5 uses them to place trimmed weight without another round |
| `shortfall_reason` | VARCHAR | M7's reason if it could not fill the task, such as "only 2 names below buy-below price" |
| `submitted_at` | TIMESTAMP | |

Only names that pass both M7 verdicts (good business and price below buy-below) may be in `holdings` or `next_candidates` (spec: "only names that pass both make the sub-portfolio").

### 7.2 Checks

Run per submission, then across all submissions of the run once every task has one.

| # | Check | Scope | On failure |
| --- | --- | --- | --- |
| C1 | Every holding is in the task's sector, is an S&P 500 member as of `as_of`, and meets the task's eligibility (theme membership, sleeve filters) | Task | Remove the name; refill from `next_candidates` (adjust) |
| C2 | No holding above `max_position` | Task | Trim to the cap; excess to the next candidate (the weights doc's rule) (adjust) |
| C3 | Holdings sum to `target_weight` within `weight_tolerance` | Task | Scale weights if the names count allows; otherwise refill or return (adjust or return) |
| C4 | Names count within `names_min` to `names_max` | Task | Too many: drop the lowest-ranked and reweight. Too few: refill from `next_candidates`, else return (adjust or return) |
| C5 | A name held by more than one task stays under `max_position` in total | Run | Trim it in the task where it ranks lower and refill that task from its candidates (adjust) |
| C6 | Every sector total within its target ± the larger of 0.5 points or the task tolerances; within the profile's deviation limit from the S&P weight | Run | Should hold if C1 to C4 hold; a failure is a bug and fails the run |
| C7 | Sleeve totals within `sleeve_tolerance`; cash within its profile range (except 7.4) | Run | Warning on the page |
| C8 | Total names within the profile's range | Run | Warning on the page |

Every check writes a row to **`m5_reviews`**: `submission_id` (or null for run checks), `check_id`, `result` (`pass`, `adjusted`, `returned`, `warning`), `detail` (JSON: names and weights before and after), `rule_ref`.

### 7.3 Adjust or return

- **Adjust** means M5 fixes the submission itself using the names M7 already approved (`next_candidates`). This covers most cases and needs no new M7 work.
- **Return** happens only when M5 cannot fix the task from what it has: too few names, or the candidate list exhausted. The task gets `status = returned`, `round + 1`, an `exclude_tickers` list if relevant, and a plain reason ("needs 2 more names in Health Care defensive; candidates exhausted"). M6 then screens deeper (it may relax its rank cutoff, not the eligibility filters), and M7 submits again.
- **At most 2 returns per task** (3 rounds in all). After the last round, M5 accepts what passes, marks the task `closed_partial`, and places the shortfall by 7.4.

### 7.4 Shortfall: budget no name can fill

Long-term value discipline will sometimes mean too few names are below their buy-below price. M5 places the unfilled weight in this order:

1. **Core quality in the same sector,** if the task was theme or defensive and that sector's core task has room under its names range and position cap. This keeps the sector target.
2. **Cash, marked "waiting for price".** The run shows it as a separate line from the profile's cash, and it may take total cash above the profile's range; the page says so in amber.

Whether cash above the profile's range is acceptable, or the shortfall should instead go to the other sectors, is **(open)**, question 3. Holding it as cash is the default because buying above the buy-below price would contradict M7's verdict.

### 7.5 The final model portfolio

When every task is `accepted` or `closed_partial`, M5 writes `m5_portfolio`, sets the run to `complete`, and updates the verdict headline. The portfolio is the union of accepted holdings plus cash, with every weight traced to its task and every task traced to its cell rules. The page shows it with the reasoning for each name (spec: "names and weights, with the reasoning for each").

**Stability between months:** at the next monthly rebuild, a name in last month's portfolio that still passes both M7 verdicts and still fits its task is kept ahead of a higher-ranked newcomer unless the newcomer's M6 rank is at least 5 places better **(guess)**, so the model portfolio does not churn on small rank changes. This is a ranking preference passed to M6 as `incumbents` on the task, not a holding record; the desk still tracks no real holdings.

### 7.6 Superseded runs

A new rebuild for a profile supersedes the previous one: open tasks of the old run become `cancelled`, the old run becomes `superseded`, and submissions still arriving for cancelled tasks are ignored. The last `complete` run stays on the page until the new one completes, labelled with its date.

## 8. Claude API use in M5

- **What it writes:** one paragraph of at most 150 words per profile per rebuild: what changed since the last rebuild and which inputs drove it ("Late cycle confirmed in March moved 10 points to defensive; Energy rose to rank 1 in sectors"). It may not change a number, may not recommend trades in real holdings, and may not mention a name that is not in the allocation.
- **Input:** the current and previous `m5_runs` rows, sector targets, the evidence list, and the input statuses. Stored data only.
- **Model and settings:** same pattern as M1: `claude-opus-5-5`, effort `low`, structured output with fields `note`, `numbers_mentioned` and `rules_mentioned`, server-side refusal fallback on.
- **Check:** every number in `numbers_mentioned` must match a stored value to one decimal place, and every rule must exist in the evidence; otherwise the note is dropped.
- **Failure:** the run completes with `note = null`; the page shows the rule-generated reasons only.
- **Cost:** 3 calls per monthly rebuild, a few thousand tokens each, well under a dollar a year **(guess)**.
- **Not Claude:** task titles, rationales and per-name reasons are rule-generated templates, so they are deterministic and testable.

## 9. Configuration

### 9.1 `config/profiles.yaml`

Mirrors the weights doc key by key. Extract:

```yaml
balanced:
  sleeve_mix: {theme: 20, core: 60, defensive: 20}     # % of equity
  cash_range: [0, 10]
  max_sector_deviation: 5        # points, on equity weights (5.4)
  max_position: 5
  names: [20, 30]
  screen_weights: {quality: 35, value: 25, growth: 30, income: 10}
  margin_of_safety: 20
  cycle:
    early:     {shift: [{points: 5, from: defensive, to: core}], cash: min}
    mid:       {shift: [], cash: min}
    late:      {shift: [{points: 10, from: proportional, to: defensive}], cash: mid}   # cash: reading, section 12
    recession: {shift: [{points: 15, from: proportional, to: defensive}], cash: max}
```

`from: proportional` and `cash: mid` are this design's readings of the weights doc (section 12); the parity test (section 11) compares only the values the doc states.

### 9.2 `config/rules/m5_constructor.yaml`

M5's own parameters, all **(guess)** until Troy reviews them:

```yaml
tilt:
  rank_formula: linear            # score = (6 - rank) / 5
  floor_share: 0.25               # min sector weight as share of S&P weight
  fallback_strength: 0.5
  phase_table: { ... }            # section 5.4
themes:
  max_themes: 3
  split: equal
  min_exposure_share: 0.2
  theme_cap_share: 0.75
defensive:
  tier1: [Consumer Staples, Utilities, Health Care]
  defensive_cap_share: 0.80
  screen_weights: {quality: 45, value: 20, growth: 0, income: 35}
sizing:
  min_cell: 1.5                   # % of portfolio
  sleeve_tolerance: 2.5           # points of equity
  weight_tolerance: 0.25
review:
  max_returns: 2
  incumbent_rank_margin: 5
  shortfall_order: [same_sector_core, cash_waiting_for_price]
sentiment_cash:
  enabled: false
  step_share_of_range: 0.333
  greed_valuation_pctile: 80
freshness_days: {m1: 45, m2: 10, m3: 14, baseline: 7}
```

## 10. Dashboard: the Portfolio page

Built with Streamlit and Plotly, reading only the store, like the Market page.

1. **Profile switch:** three buttons, Aggressive growth / Balanced / Conservative. Switching is instant because all three allocations are precomputed.
2. **Headline:** "Balanced · Late cycle · 5% cash · 27 names", the rebuild date, and the Claude note beneath.
3. **Input strip:** one chip per input: M1 "Late, On hold, since Mar 2026" (green), M2 "Placeholder" (grey), M3 "Ranks as of Dec 5" (green), M4 "Not built: theme share in core" (amber). Clicking a chip shows the fallback rule if one ran. A shadow-classifier disagreement from M1 shows here too.
4. **Sleeve mix:** a small stepped bar, base mix to after cycle shift to after fold to final, so the effect of each rule is visible.
5. **Sector allocation table:** sector, S&P weight, target, active weight (bar), bound hit, tilt source and input (such as "M3 rank 2"), with a link per row to the rule (M5.4).
6. **Grid:** sectors by sleeve, cell weights, merged cells marked.
7. **Tasks** (Phase 5): each task's title, status, round, and the names accepted.
8. **Model portfolio** (Phase 5): holdings table with weight, sleeve, buy-below versus price, and reason; "waiting for price" cash shown on its own line.
9. **Change since last rebuild:** sector weights and names added or removed.

## 11. Testing

| Layer | Tests |
| --- | --- |
| Config parity | Every number in the weights doc's starting-weights table and cycle table matches `profiles.yaml` for the same profile and setting, parsed by row label and column; no extra keys on either side |
| Input contracts | One fixture per upstream module per status (`live`, `stale`, `invalid`, `missing`); M3 with 10 ranks or a duplicated rank is `invalid`; M4 reads only `active` themes; M1 reads the primary confirmed phase, never shadow |
| Fallbacks | Each row of 4.8 as a case, including M1 and M3 both missing (S&P weights, base mix, mid cash) |
| Cash | The 5.2 table, every profile and phase, plus the sentiment setting on and off, clamped to range |
| Sleeve mix | The 5.3 table, every profile and phase, with and without themes; shift-then-fold gives the same result as fold-then-shift; no sleeve below 0 |
| Sector targets | Rank formula; bounds (floor, minimum, maximum); normalisation sums to 100 and respects bounds; all scores zero gives S&P weights; phase table at half strength |
| Grid | Row totals equal sector targets; column totals equal sleeve budgets; theme capacity short reported; tier-2 defensive drops cells below `min_cell` and refills |
| Tasks | Small-cell merge keeps sector totals; names targets sum within the profile range; every sector with weight has a task |
| Worked example | Section 5.7 reproduced exactly as a golden test |
| Review | Each check C1 to C8 with a passing and a failing submission; trim-and-refill from `next_candidates`; return after candidates exhausted; at most 2 returns; shortfall placed by 7.4; overlap trimmed in the lower-ranked task |
| Supersede | A new rebuild cancels open tasks and ignores late submissions |
| Claude note | Mocked; a note with a number that does not match a stored value is dropped; a failed call leaves the run complete |
| Property tests | For random valid inputs: weights non-negative, portfolio sums to 100%, every sector within its deviation limit, no name above its cap |
| Dashboard | Smoke test against a fixture database for each profile |

No test calls the Claude API or an external source.

**Milestone checks from the build plan:** M5.1 is met when each profile's table of 11 sector weights plus cash sums to 100% and stays within limits; M5.2 when each cell becomes a task like the examples in 5.7; M5.3 when a sub-portfolio that breaks a cap is trimmed or returned with its reason and the final portfolio passes C1 to C8; M5.4 when every weight on the page links to its rule and input. The Phase 3 gate ("switching profile changes the allocation exactly as the weights doc says") is the config parity test plus the cash and sleeve-mix tables above.

## 12. Readings of the weights doc that need confirming

The weights doc is silent or ambiguous on these points. This design picks a default for each so the engine is fully specified; Troy confirms or changes them, and the weights doc is updated in the same PR as the answer.

1. **Late-cycle cash for Aggressive and Balanced.** The cycle table sets cash only for Conservative in Late; the general rule says cash "moves up in Late". Default: midpoint of the range (2.5% and 5%).
2. **Where "N points to defensive" come from** (Balanced Late and Recession, Conservative Late and Recession). Default: from theme and core in proportion to their size.
3. **Splits the table leaves open.** Aggressive Early "theme +5": taken from core. Aggressive Recession "15 points from theme to core and defensive": split equally.
4. **What deviation is measured against.** Default: sector weights as a share of equity, not of the whole portfolio, so cash does not count as an underweight.
5. **"Scaled by M3's sector rank".** Default: linear in rank, full deviation at ranks 1 and 11, zero at rank 6.

## 13. Open questions

Goal-level choices for Troy. Each has a default the engine is built with until Troy decides.

- [ ] **(open) 1. Readings in section 12:** confirm or change the five defaults.
- [ ] **(open) 2. Granularity of investigation tasks.** One task per sleeve and sector (15 tasks in the worked example) matches the spec's "12% tech sleeve" example. The alternative is one task per sleeve spanning sectors (3 to 5 tasks), which is fewer but makes M6 and M7 juggle sector budgets. Default: per sleeve and sector.
- [ ] **(open) 3. Shortfall when too few names are below buy-below.** Hold it as "waiting for price" cash, even above the profile's cash range (default), or spread it over other sectors' core tasks?
- [ ] **(open) 4. Phase tilt table without M3.** Use the textbook rotation table at half strength until M3 exists (default), or leave sectors at S&P weight until M3 is built?
- [ ] **(open) 5. Defensive sleeve screen weights.** Use one defensive weight set for all profiles (default: quality 45 / value 20 / growth 0 / income 35), or the profile's own weights with defensive filters only? This also touches the weights doc's open question on whether screen weights should vary.
- [ ] **(open) 6. Rate regime in the allocation.** Display only (default), or a rule such as a tilt away from Real Estate and Utilities under Tightening?
- [ ] **(open) 7. Theme sleeve split.** Up to 3 active themes, budget split equally (default), or weighted by M4's confidence or Troy's priority?
- [ ] Carried from the weights doc and still open: sentiment shifting cash (built off by default, 4.3), a separate income sleeve, cycle-dependent screen weights, how to test profile numbers.

**Proposed amendments to other docs** (made in those modules' design PRs, not here): M1 states that `label.phase` is the confirmed phase and adds `confirmed_since` (4.2); M2, M3 and M4 confirm or amend sections 4.3 to 4.5; M6 and M7 confirm or amend sections 6.2 and 7.1.

## 14. Guesses in this design

Freshness limits for every input; M3 weekly changes not moving the allocation between rebuilds; running the stock loop for the active profile only; sentiment cash step sizes; equal theme split, `max_themes` 3 and minimum exposure 0.2; SPY holdings file availability; deviation measured on equity; linear rank tilt; 25% sector floor; the phase tilt table and its half strength; theme cap 75% and defensive cap 80% of a sector; tier-1 defensive sectors; `min_cell` 1.5%; sleeve tolerance 2.5 points; weight tolerance 0.25 points; names-range adjustment step; core quality floor at the 50th percentile within sector; defensive screen weights; incumbent rank margin of 5; Claude note cost; the worked example's S&P weights and ranks.
