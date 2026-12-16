# Implementation spec: M5 Portfolio constructor

Dec 11, 2026 · Troy · Companion to the [M5 design](../design/m5-portfolio-constructor.md) · Build plan Phase 3 (M5 v1) and Phase 5 (tasks and the review loop)

This spec says how to build what the design describes: input field lists, schemas, the task and submission contracts, the verdict record, config files and their defaults, commands, the Claude call and the tests. Behavior and the reasons for it live only in the design, referred to here as "design 5.4" and so on. Profile numbers live only in the [weights doc](../investor-profile-weights.md). Once code exists, the committed config files and database migrations become the source for these shapes, and this spec points to them. Items marked **(guess)** are unverified assumptions; **(proposed)** marks a contract another module's design still has to confirm.

## 1. Project layout

Follows the [M1 spec, section 1](m1-macro-and-data-layer.md#1-project-layout).

```
trader_desk/
  config/
    profiles.yaml              # the weights doc's numbers, mirrored (section 6.1)
    rules/m5_constructor.yaml  # M5's own parameters and defaults (section 6.2)
  engines/m5_portfolio/
    inputs.py                  # reads and validates the upstream contracts (section 2)
    allocate.py                # cash, sleeve mix, sector targets, grid (design 5.2 to 5.5)
    tasks.py                   # investigation tasks (design 5.6)
    review.py                  # checks and adjustments (design 7)
    note.py                    # Claude paragraph (section 8)
  dashboard/pages/03_portfolio.py
```

## 2. Input contracts (proposed)

M5 reads the latest verdict per module with `as_of` on or before the rebuild date and `run_kind` not `backtest` (design 4.1). Each input's status (`live`, `stale`, `invalid`, `missing`) and the `verdict_id` used are stored on `m5_runs.inputs`.

### 2.1 M1

| Field | Where | Notes |
| --- | --- | --- |
| `label.phase` | `verdicts`, module `m1`, `variant = primary`, `run_kind = monthly` | Confirmed phase (design 4.2) |
| `label.regime` | Same record | Display only in v1 |
| `provisional` | Same record | Display |
| `confidence.months_in_phase` | Same record | Display |
| `label.confirmed_since` | **Proposed amendment** to M1's label | DATE; display |
| Shadow phase | `verdicts`, `variant = shadow`, same `as_of` | Display only |

### 2.2 M2

| Field | Type | Notes |
| --- | --- | --- |
| `label.fear_greed` | INTEGER 0 to 100, or null | Null is normal while it is a placeholder |
| `label.fear_greed_zone` | VARCHAR | `extreme_fear`, `fear`, `neutral`, `greed`, `extreme_greed` |
| `label.valuation_pctile` | DOUBLE 0 to 100 | Versus 20 years |

### 2.3 M3

One row per GICS sector, in the verdict's `evidence` list or a table M3 owns:

| Field | Type | Notes |
| --- | --- | --- |
| `gics_sector` | VARCHAR | Exactly as in `universe.gics_sector` |
| `rank` | INTEGER 1 to 11 | 1 = strongest; no ties |
| `score` | DOUBLE | Display only in v1 |
| `label` | VARCHAR | M3's one-line read |

**Contract checks:** exactly 11 rows, ranks 1 to 11 each used once, sector names match the universe. A failure sets the input `invalid`.

### 2.4 M4

Tables M4 owns (names to be fixed by M4's design): `m4_themes` and `m4_theme_members`.

| Field | Type | Notes |
| --- | --- | --- |
| `theme_id` | VARCHAR | Stable across months |
| `name`, `thesis` | VARCHAR | |
| `status` | VARCHAR | M5 reads `active` only; set only by Troy's approval |
| `stage` | VARCHAR | `emerging`, `accelerating`, `mainstream`, `fading` |
| `priority` | INTEGER | Troy's order; 1 = first |
| `approved_at` | TIMESTAMP | |
| Members: `ticker`, `exposure_share`, `confidence` | per theme | `exposure_share` 0 to 1 |

### 2.5 Baseline and universe

| Need | Source | Notes |
| --- | --- | --- |
| Members and sectors | `universe` (M1 spec, section 2) | Dated rows; membership as of `as_of` |
| Sector weights | SPY holdings file, summed by sector; fallback EDGAR shares outstanding times `prices_daily.close` | Share classes summed by company |
| Market caps | As above | For theme sector mixes |

Freshness limits for every input are in section 6.2.

## 3. Schemas

Every table also gets `ingested_at` and `ingest_run_id`, as in the M1 spec.

**`m5_runs`**: one row per profile per rebuild.

| Column | Type | Notes |
| --- | --- | --- |
| `m5_run_id` | VARCHAR PK | ULID |
| `as_of` | DATE | Rebuild date |
| `profile` | VARCHAR | `aggressive`, `balanced`, `conservative` |
| `run_kind` | VARCHAR | `monthly`, `on_demand`, `backtest` |
| `inputs` | JSON | Per input: `{status, verdict_id, as_of}` for m1, m2, m3, m4, baseline |
| `fallbacks` | JSON | Fallback rules applied (design 4.7) |
| `cash`, `equity` | DOUBLE | % of portfolio |
| `sleeve_mix` | JSON | Base, after shift, after fold, final; each `{theme, core, defensive}`, with per-theme split |
| `warnings` | JSON | Sleeve drift, theme capacity short, names range not met |
| `config_hash` | VARCHAR | Hash of both config files |
| `status` | VARCHAR | `allocated`, `tasks_open`, `complete`, `superseded`, `failed` |

**`m5_sector_targets`**: 11 rows per run: `m5_run_id`, `gics_sector`, `sp500_weight`, `tilt_source` (`m3`, `phase_table`, `none`), `tilt_input` (rank or phase), `tilt_score`, `raw_target`, `bound_hit` (`floor`, `min`, `max`, null), `target_equity`, `target_portfolio`, `rule_ref`.

**`m5_cells`**: the grid after merges: `cell_id`, `m5_run_id`, `sleeve_type` (`theme`, `core`, `defensive`), `theme_id` (null unless theme), `gics_sector`, `weight` (% of portfolio), `merged_from` (cell ids merged in), `rule_ref`.

**`m5_tasks`**: section 4.1. **`m5_submissions`**: section 4.2.

**`m5_reviews`**: one row per check result: `submission_id` (null for run-level checks), `m5_run_id`, `check_id` (`C1` to `C8`, design 7.2), `result` (`pass`, `adjusted`, `returned`, `warning`), `detail` (JSON: names and weights before and after), `rule_ref`.

**`m5_portfolio`**: `m5_run_id`, `ticker`, `weight`, `task_ids` (more than one if a name sits in two sleeves), `sleeve_types`, `gics_sector`, `buy_below`, `price_at_review`, `m7_thesis_id`, `reason`. Cash, and "waiting for price" cash (design 7.4), are rows with `ticker` = `CASH` and `CASH_WAITING`.

`rule_ref` values are dotted keys naming the design rule, such as `cash.phase.late`, `sleeve.shift.late`, `tilt.m3.rank`, `grid.defensive.tier2`, `task.merge`.

## 4. Contracts with M6 and M7 (proposed)

### 4.1 `m5_tasks`

| Field | Type | Notes |
| --- | --- | --- |
| `task_id` | VARCHAR PK | ULID |
| `m5_run_id`, `profile`, `as_of` | | |
| `cell_id`, `sleeve_type`, `theme_id`, `gics_sector` | | The cell |
| `title` | VARCHAR | "Fill a 12% Information Technology theme sleeve, theme AI infrastructure, 3 to 5 names, max 4% each" |
| `target_weight` | DOUBLE | % of portfolio |
| `weight_tolerance` | DOUBLE | From section 6.2 |
| `names_min`, `names_max` | INTEGER | Design 5.6 |
| `max_position` | DOUBLE | Profile cap |
| `eligibility` | JSON | `{gics_sector, theme_id, min_exposure_share, sleeve_filters}` |
| `screen_weights` | JSON | `{quality, value, growth, income}` |
| `margin_of_safety` | DOUBLE | For M7 |
| `exclude_tickers` | JSON | Filled on a returned task |
| `incumbents` | JSON | Last month's names in this cell |
| `round` | INTEGER | 1 to 3 |
| `status` | VARCHAR | `open`, `submitted`, `accepted`, `returned`, `closed_partial`, `cancelled` |
| `rationale` | VARCHAR | Rule-generated |

Sizing (design 5.6): `names_min = max(1, ceil(target_weight / max_position))`; target `= max(names_min, round(target_weight / avg_position))`; `names_max = target + 1`; `avg_position = equity / midpoint(names range)`.

### 4.2 `m5_submissions`

| Field | Type | Notes |
| --- | --- | --- |
| `submission_id` | VARCHAR PK | |
| `task_id`, `round` | | |
| `holdings` | JSON | `[{ticker, weight, m6_rank, fair_value, buy_below, price, quality_score, thesis_id}]`; `weight` in % of portfolio |
| `next_candidates` | JSON | Same shape, in M6 rank order, with suggested weights |
| `shortfall_reason` | VARCHAR | Null when filled |
| `submitted_at` | TIMESTAMP | |

## 5. Verdict record

One row per profile per rebuild in `verdicts` (M1 spec, section 2): `module = m5`, `variant` = profile key, `run_kind` as in `m5_runs`.

- `headline`: design 6.
- `label`: `{"cash":5.0,"sleeves":{"theme":0,"core":70,"defensive":30},"overweights":["Energy","Health Care"],"underweights":["Information Technology","Consumer Discretionary"]}`.
- `confidence`: `{"inputs_live":["m1","m3"],"fallbacks":["m4_no_theme"],"provisional_upstream":false}`.
- `evidence`: `[{rule_ref, input, value, config_key}]`.
- `note`: section 8; null if dropped or failed.

## 6. Configuration

### 6.1 `config/profiles.yaml`

Mirrors the weights doc. Extract:

```yaml
balanced:
  sleeve_mix: {theme: 20, core: 60, defensive: 20}     # % of equity
  cash_range: [0, 10]
  max_sector_deviation: 5        # points, on equity weights (design 5.4)
  max_position: 5
  names: [20, 30]
  screen_weights: {quality: 35, value: 25, growth: 30, income: 10}
  margin_of_safety: 20
  cycle:
    early:     {shift: [{points: 5, from: defensive, to: core}], cash: min}
    mid:       {shift: [], cash: min}
    late:      {shift: [{points: 10, from: proportional, to: defensive}], cash: mid}
    recession: {shift: [{points: 15, from: proportional, to: defensive}], cash: max}
```

`from: proportional`, `from: theme, to: [core, defensive], split: equal` and `cash: mid` encode the design's readings (design 11); the parity test compares only the values the weights doc states.

### 6.2 `config/rules/m5_constructor.yaml`

All defaults are **(guess)** until Troy reviews the design.

```yaml
tilt:
  rank_formula: linear            # score = (6 - rank) / 5
  floor_share: 0.25               # min sector weight as share of S&P weight
  fallback_strength: 0.5          # scale on the phase table
  phase_table: { ... }            # section 6.3
themes:
  max_themes: 3
  split: equal
  min_exposure_share: 0.2
  theme_cap_share: 0.75           # of a sector's target
defensive:
  tier1: [Consumer Staples, Utilities, Health Care]
  defensive_cap_share: 0.80       # of a tier-1 sector's target
  screen_weights: {quality: 45, value: 20, growth: 0, income: 35}
core:
  quality_floor_pctile: 50        # within sector
sizing:
  min_cell: 1.5                   # % of portfolio
  sleeve_tolerance: 2.5           # points of equity
  weight_tolerance: 0.25          # points, per task
  avg_position_step: 0.10         # names-range adjustment
review:
  max_returns: 2
  incumbent_rank_margin: 5
  sector_tolerance: 0.5           # points, check C6
  shortfall_order: [same_sector_core, cash_waiting_for_price]
sentiment_cash:
  enabled: false
  step_share_of_range: 0.333
  greed_valuation_pctile: 80
active_profile: balanced          # which profile runs the stock loop
freshness_days: {m1: 45, m2: 10, m3: 14, baseline: 7}
```

### 6.3 Phase tilt table (fallback only)

Scores before `fallback_strength` (design 5.4). They need not sum to zero; normalisation restores the total.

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

## 7. Commands and schedule

- `desk run m5 [--as-of DATE]`: allocation for all three profiles; writes `m5_runs`, `m5_sector_targets`, `m5_cells`, `verdicts`; in Phase 5 also `m5_tasks`. Supersedes open runs for the same profile (design 7.6).
- `desk run portfolio --profile P [--as-of DATE]`: `run m5`, then loops M6, M7 and the M5 review for profile P until every task is `accepted` or `closed_partial`, then writes `m5_portfolio`.
- Schedule: `desk monthly` (M1 spec) calls `desk run m5` after `desk run m1`, then `desk run portfolio --profile <active_profile>` once Phase 5 exists.

## 8. Claude note call

Behavior is in design 8. Same request pattern as the [M1 spec, section 10](m1-macro-and-data-layer.md#10-claude-note-call):

- Model `claude-opus-5-5`, effort `low`, structured output with required fields `note` (string, at most 150 words), `numbers_mentioned` (array of numbers) and `rules_mentioned` (array of `rule_ref` values).
- Server-side refusal fallback (beta `server-side-fallback-2026-07-01`, `fallbacks: "default"`); on `refusal` or any error, `note = null`.
- After the call, drop the note if any number does not match a stored value of the run to one decimal place, or any rule is not in `evidence`.

## 9. Testing

| Layer | Tests |
| --- | --- |
| Config parity | Every number in the weights doc's starting-weights table and cycle table matches `profiles.yaml` for the same profile and setting, parsed by row label and column; no extra keys on either side |
| Input contracts | One fixture per upstream module per status (`live`, `stale`, `invalid`, `missing`); M3 with 10 ranks or a duplicated rank is `invalid`; M4 reads only `active` themes; M1 reads the primary confirmed phase, never shadow |
| Fallbacks | Each row of design 4.7 as a case, including M1 and M3 both missing (S&P weights, base mix, mid cash) |
| Cash | The design 5.2 table, every profile and phase, plus the sentiment setting on and off, clamped to range |
| Sleeve mix | The design 5.3 table, every profile and phase, with and without themes; shift-then-fold equals fold-then-shift; no sleeve below 0 |
| Sector targets | Rank formula; bounds (floor, minimum, maximum); normalisation sums to 100 and respects bounds; all scores zero gives S&P weights; phase table at `fallback_strength` |
| Grid | Row totals equal sector targets; column totals equal sleeve budgets; theme capacity short reported; tier-2 defensive drops cells below `min_cell` and refills |
| Tasks | Small-cell merge keeps sector totals; sizing formula in 4.1; names sum within the profile range; every sector with weight has a task |
| Worked example | Design 5.7 reproduced exactly as a golden test |
| Review | Each check C1 to C8 with a passing and a failing submission; trim-and-refill from `next_candidates`; return after candidates exhausted; at most `max_returns`; shortfall placed by `shortfall_order`; overlap trimmed in the lower-ranked task |
| Supersede | A new rebuild cancels open tasks and ignores late submissions |
| Claude note | Mocked; a note with a number that does not match a stored value is dropped; a failed call leaves the run complete |
| Property tests | For random valid inputs: weights non-negative, portfolio sums to 100%, every sector within its deviation limit, no name above its cap |
| Dashboard | Smoke test against a fixture database for each profile |

No test calls the Claude API or an external source.

**Milestone checks from the build plan:** M5.1 is met when each profile's table of 11 sector weights plus cash sums to 100% and stays within limits; M5.2 when each cell becomes a task like the examples in design 5.7; M5.3 when a sub-portfolio that breaks a cap is trimmed or returned with its reason and the final portfolio passes C1 to C8; M5.4 when every weight on the page links to its rule and input. The Phase 3 gate ("switching profile changes the allocation exactly as the weights doc says") is the config parity test plus the cash and sleeve-mix tests.

## 10. Items to settle during the build

These do not change behavior.

- **SPY holdings file.** Confirm the file is freely downloadable and stable in format during Phase 0; otherwise the computed-cap fallback becomes the primary source.
- **Where M3's per-sector rows live** (verdict `evidence` or an M3 table) is M3's design choice; `inputs.py` reads through one adapter so either works.
