# Design: M5 Portfolio constructor

Dec 11, 2026 · Troy · Status: draft for review · Build plan Phase 3 (M5 v1: cash, sleeves, sector weights) and Phase 5 (investigation tasks and the M7 review loop)

M5 turns the market read and the chosen investor profile into a suggested allocation, hands one investigation task per sleeve to the stock layer, and reviews the sub-portfolios that come back. This doc describes what M5 does and why. How to build it (input field lists, schemas, config files and their default values, commands and tests) is in the companion [implementation spec](../specs/m5-portfolio-constructor.md); an implementer reads both. **(guess)** marks unverified assumptions, **(open)** marks items that need Troy's decision, and **(proposed)** marks an interface another module's design still has to confirm.

**Why M5 is designed before M2 to M4.** Troy chose (2026-12-11) to design M5 ahead of M2, M3 and M4, so those designs know exactly what M5 needs from them. The build order in the build plan is unchanged. Everything M5 reads from M1 to M4 is described in section 4 as an interface marked **proposed**: each upstream design confirms or amends it. M5 also defines what it does when an input is missing (section 4.7), so it can run in Phase 3 before M4 exists.

Related docs: [implementation spec](../specs/m5-portfolio-constructor.md), [project spec](../spec.md), [investor profile weights](../investor-profile-weights.md), [classifier rules](../macro-cycle-classifier.md), [build plan](../build-plan.md), [M1 design](m1-macro-and-data-layer.md).

## 1. Summary

- **A deterministic rules engine, as the build plan recommends.** No optimiser and no Claude in the numbers. Every weight on the page traces to one rule, one config value and one input, so Troy can disagree with a specific step.
- **Five steps, always in the same order:** cash level from the profile range and cycle phase; sleeve mix (theme, core quality, defensive) from the profile's base mix plus the cycle shift; sector targets as S&P 500 weights tilted by M3's rank within the profile's maximum deviation; a sleeve-by-sector grid that places each sleeve's budget in sectors without breaking the sector targets; and one investigation task per cell of that grid.
- **All three profiles are computed on every run**, so switching profile on the page is instant and shows the same market read under different rules.
- **Inputs degrade gracefully.** Without M3, sector tilts come from a fixed cycle-phase table at reduced strength. Without M4, there is no theme sleeve and its share goes to core quality, as the build plan says. Without M2, nothing changes, because sentiment does not move the numbers unless Troy turns that setting on. Without a confirmed M1 phase, the allocation is neutral. The page always says which inputs were live and which fallback ran.
- **Outputs:** an allocation verdict per profile in the shared verdicts table, the sector targets, sleeves and tasks behind it, and (from Phase 5) the final model portfolio.
- **The review loop is bounded.** M7 returns a sub-portfolio per task; M5 checks it against position caps, sector and sleeve budgets, overlap between sleeves and name counts. M5 fixes what it can itself (trimming caps, moving excess to the next-ranked candidate), returns a task with reasons at most twice, then accepts what passes and places any shortfall by a fixed rule.
- **Claude writes one paragraph per profile per rebuild** explaining what changed and why. It never changes a number.
- **Section 11 lists readings of the weights doc** that this design had to choose because the doc is silent (for example cash in Late for Aggressive and Balanced). Each has a default here and is listed for Troy to confirm.

## 2. Scope

**In scope:** what M5 needs from M1, M2, M3, M4, the profile config and market data (proposed); fallbacks for each missing input; the construction rules for cash, sleeve mix, sector targets, the sleeve-by-sector grid and investigation tasks; what M5 hands M6 and M7 and what it expects back (proposed); the review loop; run cadence; the Claude-written note; the Portfolio page.

**Out of scope:** how M6 screens and how M7 values or weights names inside a task (their designs); how M3 ranks sectors and how M4 finds themes (their designs; only what they hand M5 is fixed here); real holdings, trades and tax (the spec: research tool only); any change to the build plan's phase order.

**Decisions carried in:** S&P 500 universe only; long-term horizon; three profiles (Aggressive growth, Balanced, Conservative) set every weight and limit, with the numbers in the weights doc accepted as drafted; neutral baseline is the S&P 500's own sector weights; sleeves are theme, core quality and defensive; Claude proposes themes and Troy approves; Fear & Greed stays a placeholder; free data only; Claude API for written parts; no options, shorting or leverage (the spec's guess, kept); fixed rules rather than an optimiser (build plan recommendation).

## 3. Architecture and cadence

M5 is an engine like M1: it reads only from the store and writes only to it, and never calls M1 to M4, M6 or M7 directly. A command-line run sequences the engines. Every run is a pure function of the rebuild date, the store and the two config files, reading upstream verdicts as of that date, so a past allocation can be reproduced and a later backtest can loop over dates the way the M1 backtest does. The package tree and commands are in spec 1 and spec 7.

| Run | When | What it does |
| --- | --- | --- |
| Monthly rebuild | After the M1 monthly run on jobs-report day (the spec's monthly rebuild) | Full allocation for all three profiles; new task set (Phase 5) |
| After a phase change | Not a separate run | The weights doc says cycle shifts take effect at the monthly rebuild after a phase change is confirmed. M1 confirms phases only on monthly runs, so the next monthly rebuild is the one right after it |
| On demand | After a config change, or for a past date | Same as monthly |
| Weekly | Never | M3's weekly rank changes do not move the allocation between monthly rebuilds, to keep the model portfolio stable. The page shows "M3 has changed since this allocation" when the latest rank differs **(guess)** |

```mermaid
flowchart LR
  V[(Upstream verdicts M1 to M4)] --> A[M5 allocate: all 3 profiles]
  A --> T[(Investigation tasks)]
  T --> S[M6 screen per task]
  S --> E[M7 sub-portfolio per task]
  E --> R[M5 review]
  R -- accepted --> P[(Model portfolio)]
  R -- returned with reasons, max 2 rounds --> S
```

The allocation (left half) is always computed for all three profiles. The stock loop (right half) runs for the **active profile** and for the others on demand, because each loop asks M7 for theses on new candidates **(guess: running all three loops monthly is affordable, but not needed until Troy wants to compare full portfolios)**.

## 4. Inputs (proposed)

### 4.1 How M5 treats every input

- M5 reads the latest verdict per module on or before the rebuild date from the shared verdicts table (M1 design), plus the shared foundation tables. Backtest verdicts are never used for a live rebuild.
- **Each input gets a status** on the run: live (fresh and valid), stale (older than its freshness limit), invalid (fails a contract check, such as 10 sector ranks instead of 11), or missing. Anything other than live triggers that input's fallback (4.7), and the page names it.
- **M5 records which upstream verdict it used** for every input, so an allocation stays explainable after the upstream module reruns.
- **Upstream modules own their contract.** When the M2, M3 or M4 design is written, it confirms or amends its subsection here and the field list in spec 2. Until then that field list is what M5 will be built against.

### 4.2 From M1: cycle phase and rate regime

- **Phase.** M5 uses the **confirmed** phase from the primary classifier, never the raw or candidate phase, so the allocation moves only when the classifier's persistence rule has been met. It drives cash (5.2), the sleeve shift (5.3) and the fallback sector tilts (5.4). Proposed amendments to M1: state that the verdict's phase label is the confirmed phase, and add the date the phase was confirmed, so the page can show "Late since Mar 2026".
- **Provisional flag and months in phase** are shown on the page; a provisional verdict does not stop the rebuild.
- **Shadow disagreement** (M1 design 6.9) is shown as a note on the Portfolio page and never changes the allocation.
- **Rate regime.** The weights doc has no rule that uses the regime, so v1 shows it in the reasoning and on the page but does not use it in any number. Whether it should (for example, a small underweight in rate-sensitive Real Estate and Utilities under Tightening) is **(open)**, question 6.

### 4.3 From M2: sentiment and market valuation

M2 hands over the Fear & Greed reading and its zone (null while it stays a placeholder, which is a normal value) and the S&P 500 valuation percentile versus 20 years.

**Use in M5:** none by default. The weights doc leaves open whether extreme sentiment should shift cash, and the build plan says to build it as an off-by-default setting. When Troy turns it on, extreme fear moves cash part of the way down its profile range, and extreme greed with a high valuation percentile moves it part of the way up, never outside the range **(guess on the sizes, spec 6)**. With the setting off, M2's reading is still shown beside the allocation.

### 4.4 From M3: sector ranking

M3 hands over a strict rank from 1 to 11 for the GICS sectors, plus its score and one-line read for display. **Use in M5:** the rank sets each sector's tilt (5.4). The weights doc says the deviation is "scaled by M3's sector rank", so M5 uses rank, not score. Using the score instead (so two close sectors get close tilts) is a later option M3's design can propose.

### 4.5 From M4: active themes

Claude proposes themes; Troy approves which become active. M5 reads only **active** themes: a theme becomes active only by Troy's approval, never by Claude. Each theme carries its stage, Troy's priority among active themes, and a member list with each company's share of revenue tied to the theme.

- **Which themes get budget:** active themes not in the fading stage, in Troy's priority order, up to a maximum count **(guess: 3)**. A fading theme gets no new budget and drops out at the next rebuild.
- **Split of the theme sleeve:** equal across the themes that get budget **(guess; an alternative is by M4's confidence)**.
- **Where a theme sits:** its sector mix is each member's market cap times its theme revenue share, summed by sector. Members with a small theme share do not count and are not eligible for the theme's tasks **(guess on the cutoff, spec 6)**.
- Themes do not go stale by date; they stay active until Troy deactivates them or M4 marks them fading.

### 4.6 From the profile config and market data

- **Profile settings** come from the weights doc, mirrored in a config file that a test keeps in step with the doc (spec 6).
- **Baseline S&P 500 sector weights** come from the SPY holdings file's per-company weights summed by sector, because that file reflects the index's float adjustment. If it is unavailable, M5 falls back to market caps computed from EDGAR shares outstanding and prices **(guess: whether the SPY file stays freely downloadable, checked in Phase 0)**. Share classes of one company are summed. Membership is taken as known on the rebuild date, so past rebuilds use past members.
- The baseline is stored with each run, so each allocation shows the index weights it was measured against. With no baseline at all, the run fails, since nothing can be computed.

### 4.7 Fallbacks when an input is missing

| Input not live | What M5 does | Page shows |
| --- | --- | --- |
| **M1 phase** (none confirmed yet, or stale) | Neutral posture: Mid row of the cycle table (base sleeve mix), cash at the midpoint of the profile range, and no phase-based tilts if M3 is also missing | "No confirmed cycle phase: neutral allocation" |
| **M1 regime** | Nothing changes (the regime moves no numbers in v1) | Regime shown as unknown |
| **M2** | Nothing changes (sentiment is off by default). If the sentiment setting is on, it is skipped for this run | "Sentiment unavailable: cash rule skipped" only when the setting is on |
| **M3** | Sector tilts come from the phase tilt table (5.4) at reduced strength. If M1 is also missing, sectors sit at S&P 500 weight | "Sector tilts from cycle phase table: no current sector ranking" |
| **M4** (not built, or no active theme) | No theme sleeve. Its share, after the cycle shift, goes to core quality (the build plan's rule) | "No active themes: theme share held in core quality" |
| **Baseline weights** | Run fails with a clear message; the page keeps the last good allocation | "Allocation from <date>: index weights unavailable" |

In Phase 3, M4 does not exist yet, so the theme-sleeve fallback is the normal state, and M2 may be a placeholder. Neither blocks the Phase 3 gate.

## 5. Construction rules

### 5.1 Order of steps

For each profile, every run:

1. **Cash** (5.2): from the profile's cash range and the confirmed phase.
2. **Sleeve mix** (5.3): base mix, plus the cycle shift, then the theme share folded into core if no theme gets budget. Expressed as a share of equity, where equity is 100% minus cash.
3. **Sector targets** (5.4): S&P 500 weight plus a tilt from M3's rank (or the phase table), within the profile's deviation limit. Expressed as a share of equity, then scaled by equity to get the share of the portfolio.
4. **Grid** (5.5): theme sleeves placed first, defensive next, core quality takes the rest of each sector. Sector targets are hard; sleeve totals are met exactly unless capacity runs out, which is reported.
5. **Tasks** (5.6): one per non-empty cell of the grid, after small cells are merged, each sized with a names range and a position cap.

Every number carries a reference to the rule that set it and the input it came from, which is what the page's "why this weight" links show (milestone M5.4).

### 5.2 Cash

| Phase | Rule | Source |
| --- | --- | --- |
| Early, Mid | Bottom of the profile's cash range | Weights doc, "how each setting is applied" |
| Late | Conservative: top of range (cycle table). Aggressive and Balanced: **midpoint of range** | Cycle table names only Conservative; the general rule says cash "moves up in Late". Midpoint is this design's reading, section 11 item 1 |
| Recession | Top of range, all profiles | Cycle table |
| No confirmed phase | Midpoint of range | Fallback 4.7 |

Then the optional sentiment adjustment (4.3), kept within the range. Resulting cash with the weights doc's numbers:

| Phase | Aggressive (0 to 5%) | Balanced (0 to 10%) | Conservative (5 to 20%) |
| --- | --- | --- | --- |
| Early, Mid | 0% | 0% | 5% |
| Late | 2.5% | 5% | 20% |
| Recession | 5% | 10% | 20% |

### 5.3 Sleeve mix

Start from the profile's base mix (theme / core / defensive, as a share of equity), apply the cycle row, then fold.

| Phase | Aggressive (base 40 / 50 / 10) | Balanced (base 20 / 60 / 20) | Conservative (base 10 / 50 / 40) |
| --- | --- | --- | --- |
| Early | Theme +5 from core: 45 / 45 / 10 | Core +5 from defensive: 20 / 65 / 15 | Core +5 from defensive: 10 / 55 / 35 |
| Mid | 40 / 50 / 10 | 20 / 60 / 20 | 10 / 50 / 40 |
| Late | 10 from theme to core: 30 / 60 / 10 | 10 to defensive, taken from theme and core in proportion: 17.5 / 52.5 / 30 | 15 to defensive, in proportion: 7.5 / 37.5 / 55 |
| Recession | 15 from theme, split equally to core and defensive: 25 / 57.5 / 17.5 | 15 to defensive, in proportion: 16.25 / 48.75 / 35 | 20 to defensive, in proportion: 6.67 / 33.33 / 60 |

- **Shifts with no stated source.** Where the cycle table says "N points to defensive" without saying from where, the points come from theme and core in proportion to their current size. Where the table says "from theme to core and defensive", the points split equally. Aggressive Early's "theme +5" comes from core. These are this design's readings (section 11 items 2 and 3).
- **Floor:** no sleeve goes below 0; a shift larger than its source takes what is there.
- **Fold:** if no theme gets budget (4.5, 4.7), the theme share after the shift moves to core. Shift then fold gives the same result as fold then shift, because the proportional rule commutes with the fold (for example Balanced Late without M4: 0 / 70 / 30 either way).
- **Tolerance:** sleeve totals are targets; the grid (5.5) and small-cell merging (5.6) may move them by a small tolerance (spec 6). A larger drift is a warning on the page, not an error.

### 5.4 Sector targets

All sector weights here are a share of equity, so a profile holding cash is still measured against the index on the part it invests. Deviation limits are applied on this basis **(guess: the weights doc does not say whether deviation is measured on equity or on the whole portfolio; measuring on equity keeps cash from counting as an underweight in every sector)**.

1. **Tilt score per sector,** from -1 to +1:
    - **With M3 live:** linear in rank, so rank 1 is +1, rank 6 is 0 and rank 11 is -1. The 11 scores sum to zero.
    - **Without M3, with a confirmed phase:** the score from a fixed sector-rotation table for the phase (a common textbook pattern: for example Staples, Utilities and Health Care up in Late and Recession, Financials and Industrials up in Early), scaled down because it is not tested on this desk's data. The table and its strength are in spec 6 **(guess; whether Troy wants it at all is question 4)**.
    - **Neither:** score 0 for every sector.
2. **Raw target** = S&P 500 weight + score times the profile's maximum deviation (10, 5 or 3 points).
3. **Bounds:** no more than S&P weight + maximum deviation; no less than S&P weight − maximum deviation, and never below a set share of the sector's S&P weight, so a profile cannot drop a small sector entirely (Balanced cannot take Real Estate to zero).
4. **Normalise to 100%:** bounds break the zero sum, so the difference is spread across sectors not at a bound, in proportion to their S&P weight, repeating until the total is 100% and every sector is within bounds. This always converges because the bounds bracket the S&P weights, which sum to 100%.
5. **Portfolio weight** = target times the equity share.

### 5.5 The sleeve-by-sector grid

Sleeves say *what kind* of stock; sector targets say *where*. The grid has one cell per sleeve (each theme is its own sleeve) and sector, with row totals equal to the sector targets and column totals equal to the sleeve budgets. M5 fills it in a fixed order, which is easier to explain than a fitting algorithm:

1. **Theme sleeves first,** in Troy's priority order. Each theme's budget is spread across sectors by its sector mix (4.5), capped in each sector at a set share of the sector's target, less what earlier themes already took. Budget that does not fit in one sector is spread over the theme's other sectors by the same mix; budget that fits nowhere goes to core quality and is reported as "theme capacity short by N points".
2. **Defensive sleeve next,** as a mandate (stable earnings, strong balance sheet, dependable dividends) rather than a list of sectors, because a 55% defensive sleeve (Conservative, Late) cannot fit inside Staples, Utilities and Health Care, which are about 17% of the index:
    - **Tier 1:** Consumer Staples, Utilities and Health Care, in proportion to their remaining room, each up to a set share of its target so each keeps some core quality.
    - **Tier 2:** what is left is spread over the other sectors in proportion to their remaining room. A tier-2 sector whose share would be smaller than the minimum cell size is dropped from tier 2 and the spread is redone, smallest first, so defensive budget lands in a few sectors in useful sizes instead of a sliver everywhere.
3. **Core quality takes the rest** of each sector. Its total is then exactly equity minus theme minus defensive.

Sector targets are never broken by the grid. Sleeve totals are met exactly unless theme capacity runs short (step 1), which is the only way the grid itself moves a sleeve.

### 5.6 Investigation tasks and sizing

Each non-empty cell becomes one investigation task, after small cells are merged.

- **Small cells:** a cell below the minimum cell size merges into the largest other cell in the same sector, so sector targets hold and sleeve totals move a little (within tolerance). A sector whose whole target is below the minimum stays as one core task, so every sector with a weight is still filled.
- **Average position** is equity divided by the midpoint of the profile's names range (Balanced at 5% cash: 95% / 25 = 3.8%).
- **Names per task:** enough that no name exceeds the profile's position cap, and otherwise the cell weight divided by the average position, rounded, with one name of slack above that.
- **Total names check:** if the tasks' names add up to more or less than the profile's names range, the average position is adjusted in small steps until they fit, or the run warns that the range cannot be met with these cells.
- **Mandate per sleeve type** (passed to M6 as filters; the M6 design defines the factors):
    - **Theme:** in the cell's sector and a member of the theme above the exposure cutoff; screened with the profile's weights.
    - **Core quality:** in the cell's sector, with a quality floor within the sector **(guess)**; screened with the profile's weights.
    - **Defensive:** in the cell's sector, with earnings-stability and balance-sheet filters; screened with one fixed defensive weight set that leans on quality and income, the same for every profile **(open, question 5)**.

### 5.7 Worked example (dummy numbers)

Balanced profile, Late cycle confirmed, M3 live, M4 not built. S&P weights and ranks are invented, and M5's own parameters are at their spec 6 defaults.

- **Cash:** Late, Balanced: midpoint of 0 to 10% = 5%. Equity 95%.
- **Sleeves:** Late shifts 10 to defensive (17.5 / 52.5 / 30), no themes, so fold: 0 / 70 / 30 of equity = core 66.5%, defensive 28.5% of the portfolio.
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

Real Estate hits its floor and Technology hits its maximum underweight; normalisation takes the 1.35 points Real Estate could not give up from the sectors not at a bound. Defensive fills Health Care, Staples and Utilities to 80% of their targets (19.49 points), and the remaining 9.01 points go to tier 2, where only Technology and Financials are large enough to take a useful share.

- **Tasks:** the Utilities core cell (0.85%) is below the minimum cell size and merges into Utilities defensive (4.23%); defensive drifts to 29.35%, within tolerance. That leaves 15 tasks; with an average position of 3.8% and a 5% cap, the names add up to 29, inside Balanced's 20 to 30. Two examples: "Fill a 20.6% Information Technology core quality sleeve, 5 to 6 names, max 5% each" and "Fill a 10.1% Health Care defensive sleeve, 3 to 4 names, max 5% each".

## 6. Outputs (proposed handoffs)

- **Allocation verdict.** One verdict per profile per rebuild in the shared verdicts table, with the profile as its variant. Headline: "Balanced · Late cycle · 5% cash · 15 sleeves" in Phase 3, and "Balanced · Late cycle · 5% cash · 27 names" once the portfolio is complete. Its evidence lists every rule applied with its input and config value; its note is the Claude paragraph (section 8).
- **The allocation behind it:** the S&P baseline and target for each sector with the rule and input that set it, the sleeve mix at each step (base, after shift, after fold, final), and the grid after merges. Kept per run, so last month's allocation can be compared with this month's.
- **Investigation tasks to M6 and M7 (proposed).** One per cell. Each says what to fill and within which limits: the sector, the sleeve type and theme, the weight to fill, the names range, the position cap, the eligibility filters and screen weights for M6, the margin of safety for M7, any names to avoid, last month's names in the cell (for the stability preference in 7.5), and a rule-generated rationale. M6 and M7 need no knowledge of other sleeves; M5 handles everything that spans tasks. Field list in spec 4.
- **The final model portfolio** (Phase 5): every name with its weight, sleeve, buy-below price and a rule-generated reason ("Rank 2 in Health Care defensive screen; 18% below fair value"), plus cash.

## 7. Review loop with M7

### 7.1 What comes back (proposed)

For each task, M7 submits the names it suggests with their weights, its valuation for each (fair value, buy-below price, price), and a ranked list of further names that also passed, so M5 can place trimmed weight without another round. If it cannot fill the task, it says why ("only 2 names below buy-below price"). Only names that pass both M7 verdicts (good business, price below buy-below) may be submitted (spec: "only names that pass both make the sub-portfolio"). Field list in spec 4.

### 7.2 Checks

Run per submission, then across all submissions of the run once every task has one.

| # | Check | Scope | On failure |
| --- | --- | --- | --- |
| C1 | Every name is in the task's sector, is an S&P 500 member on the rebuild date, and meets the task's eligibility (theme membership, sleeve filters) | Task | Remove the name; refill from the further names (adjust) |
| C2 | No name above the position cap | Task | Trim to the cap; excess to the next name (the weights doc's rule) (adjust) |
| C3 | Weights add up to the task's weight, within tolerance | Task | Scale weights if the names count allows; otherwise refill or return (adjust or return) |
| C4 | Names count within the task's range | Task | Too many: drop the lowest-ranked and reweight. Too few: refill from the further names, else return (adjust or return) |
| C5 | A name held by more than one task stays under the cap in total | Run | Trim it in the task where it ranks lower and refill that task (adjust) |
| C6 | Every sector total matches its target within tolerance and stays within the profile's deviation limit | Run | Should hold if C1 to C4 hold; a failure is a bug and fails the run |
| C7 | Sleeve totals within tolerance; cash within the profile range (except 7.4) | Run | Warning on the page |
| C8 | Total names within the profile's range | Run | Warning on the page |

Every check result is recorded with the names and weights before and after, so the page can show why a name was trimmed or swapped.

### 7.3 Adjust or return

- **Adjust** means M5 fixes the submission itself using names M7 already approved. This covers most cases and needs no new M7 work.
- **Return** happens only when M5 cannot fix the task from what it has: too few names, or the further names used up. The task goes back with a plain reason ("needs 2 more names in Health Care defensive; candidates exhausted") and any names to avoid. M6 then screens deeper (it may relax its rank cutoff, not the eligibility filters), and M7 submits again.
- **At most 2 returns per task.** After the last round, M5 accepts what passes, closes the task as partly filled, and places the shortfall by 7.4.

### 7.4 Shortfall: budget no name can fill

Long-term value discipline will sometimes mean too few names are below their buy-below price. M5 places the unfilled weight in this order:

1. **Core quality in the same sector,** if the task was theme or defensive and that sector's core task has room under its names range and position cap. This keeps the sector target.
2. **Cash, marked "waiting for price".** It shows as a separate line from the profile's cash, and it may take total cash above the profile's range; the page says so in amber.

Whether cash above the profile's range is acceptable, or the shortfall should instead go to other sectors, is **(open)**, question 3. Holding it as cash is the default because buying above the buy-below price would contradict M7's verdict.

### 7.5 The final model portfolio

When every task is accepted or closed, M5 writes the model portfolio and updates the verdict headline. The portfolio is the union of accepted names plus cash, with every weight traced to its task and every task traced to its cell's rules. The page shows it with the reasoning for each name.

**Stability between months:** at the next rebuild, a name in last month's portfolio that still passes both M7 verdicts and still fits its task is kept ahead of a higher-ranked newcomer unless the newcomer ranks clearly better in M6 **(guess on the margin, spec 6)**, so the model portfolio does not churn on small rank changes. This is a ranking preference passed to M6, not a holding record; the desk still tracks no real holdings.

### 7.6 Superseded runs

A new rebuild for a profile supersedes the previous one: the old run's open tasks are cancelled and late submissions for them are ignored. The last completed portfolio stays on the page until the new one completes, labelled with its date.

## 8. Claude API use in M5

- **What it writes:** one paragraph of at most 150 words per profile per rebuild: what changed since the last rebuild and which inputs drove it ("Late cycle confirmed in March moved 10 points to defensive; Energy rose to rank 1 in sectors"). It may not change a number, may not recommend trades in real holdings, and may not mention a name that is not in the allocation.
- **Input:** the current and previous allocation, sector targets, the evidence list and the input statuses. Stored data only.
- **Check:** every number it mentions must match a stored value, and every rule it mentions must be in the evidence; otherwise the note is dropped.
- **Failure:** the run completes without a note; the page shows the rule-generated reasons only.
- **Cost:** 3 calls per monthly rebuild, well under a dollar a year **(guess)**. Model and request settings follow M1's pattern (spec 8).
- **Not Claude:** task titles, rationales and per-name reasons are rule-generated templates, so they are deterministic and testable.

## 9. Dashboard: the Portfolio page

Built with Streamlit and Plotly, reading only the store, like the Market page.

1. **Profile switch:** three buttons, Aggressive growth / Balanced / Conservative. Switching is instant because all three allocations are precomputed.
2. **Headline:** "Balanced · Late cycle · 5% cash · 27 names", the rebuild date, and the Claude note beneath.
3. **Input strip:** one chip per input: M1 "Late, On hold, since Mar 2026" (green), M2 "Placeholder" (grey), M3 "Ranks as of Dec 5" (green), M4 "Not built: theme share in core" (amber). Clicking a chip shows the fallback rule if one ran. A shadow-classifier disagreement from M1 shows here too.
4. **Sleeve mix:** a small stepped bar, base mix to after cycle shift to after fold to final, so the effect of each rule is visible.
5. **Sector allocation table:** sector, S&P weight, target, active weight (bar), bound hit, tilt source and input (such as "M3 rank 2"), with a link per row to the rule (M5.4).
6. **Grid:** sectors by sleeve, cell weights, merged cells marked.
7. **Tasks** (Phase 5): each task's title, status, round, and the names accepted.
8. **Model portfolio** (Phase 5): names with weight, sleeve, buy-below versus price, and reason; "waiting for price" cash on its own line.
9. **Change since last rebuild:** sector weights and names added or removed.

## 10. Implementation spec

Input field lists, schemas, the task and submission contracts, the verdict record, config files and their default values (including the phase tilt table), commands, the Claude call settings, the test plan and the build plan's milestone checks are in the [implementation spec](../specs/m5-portfolio-constructor.md). Behavior is described only here; shapes and numbers only there, and profile numbers only in the weights doc.

## 11. Readings of the weights doc that need confirming

The weights doc is silent or ambiguous on these points. This design picks a default for each so the engine is fully specified; Troy confirms or changes them, and the weights doc is updated with the answer.

1. **Late-cycle cash for Aggressive and Balanced.** The cycle table sets cash only for Conservative in Late; the general rule says cash "moves up in Late". Default: midpoint of the range (2.5% and 5%).
2. **Where "N points to defensive" come from** (Balanced Late and Recession, Conservative Late and Recession). Default: from theme and core in proportion to their size.
3. **Splits the table leaves open.** Aggressive Early "theme +5": taken from core. Aggressive Recession "15 points from theme to core and defensive": split equally.
4. **What deviation is measured against.** Default: sector weights as a share of equity, not of the whole portfolio, so cash does not count as an underweight.
5. **"Scaled by M3's sector rank".** Default: linear in rank, full deviation at ranks 1 and 11, zero at rank 6.

## 12. Open questions

Goal-level choices for Troy. Each has a default the engine is built with until Troy decides.

- [ ] **(open) 1. Readings in section 11:** confirm or change the five defaults.
- [ ] **(open) 2. Granularity of investigation tasks.** One task per sleeve and sector (15 tasks in the worked example) matches the spec's "12% tech sleeve" example. The alternative is one task per sleeve spanning sectors (3 to 5 tasks), which is fewer but makes M6 and M7 juggle sector budgets. Default: per sleeve and sector.
- [ ] **(open) 3. Shortfall when too few names are below buy-below.** Hold it as "waiting for price" cash, even above the profile's cash range (default), or spread it over other sectors' core tasks?
- [ ] **(open) 4. Phase tilt table without M3.** Use the textbook rotation table at reduced strength until M3 exists (default), or leave sectors at S&P weight until M3 is built?
- [ ] **(open) 5. Defensive sleeve screen weights.** One defensive weight set for all profiles (default), or the profile's own weights with defensive filters only? This also touches the weights doc's open question on whether screen weights should vary.
- [ ] **(open) 6. Rate regime in the allocation.** Display only (default), or a rule such as a tilt away from Real Estate and Utilities under Tightening?
- [ ] **(open) 7. Theme sleeve split.** Up to 3 active themes, budget split equally (default), or weighted by M4's confidence or Troy's priority?
- [ ] Carried from the weights doc and still open: sentiment shifting cash (built off by default, 4.3), a separate income sleeve, cycle-dependent screen weights, how to test profile numbers.

**Proposed amendments to other docs** (made in those modules' designs, not here): M1 states that its phase label is the confirmed phase and adds the confirmation date (4.2); M2, M3 and M4 confirm or amend sections 4.3 to 4.5 and spec 2; M6 and M7 confirm or amend section 6, 7.1 and spec 4.

## 13. Guesses in this design

M3 weekly changes not moving the allocation between rebuilds; running the stock loop for the active profile only; sentiment cash step sizes; equal theme split and at most 3 themes; the theme exposure cutoff; SPY holdings file availability; deviation measured on equity; linear rank tilt; the phase tilt table and its reduced strength; the tier-1 defensive sectors; the core quality floor; the defensive screen weights; the incumbent rank margin; Claude note cost; the worked example's S&P weights and ranks. Every numeric parameter's default is a guess listed in spec 6.
