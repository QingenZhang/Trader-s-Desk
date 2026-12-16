# M1 proposed extension: decision tree cross-check

Dec 16, 2026 · Troy · Status: parked, not scheduled · Related: [M1 design](m1-macro-and-data-layer.md), [M1 spec](../specs/m1-macro-and-data-layer.md), [classifier rules](../macro-cycle-classifier.md), [recession probability model](m1-ext-recession-probability.md), [review copy](https://claude.ai/artifact/8WgKGRz4611NXGYAjRJZLF)

> **Parked (Dec 16, 2026).** Agreed for now as a standalone design, not part of M1 and not scheduled. Troy wants a deeper review of this design before work on it starts: re-assess and re-evaluate it then, because the data, the backtest results and the M1 build may have changed what fits. The implementation spec gets written then.

## Summary

A depth-2 decision tree, refitted each year on point-in-time data, gives a second opinion on the hand-written Recession rules and reports where its own split points land compared with the rule thresholds. It never changes the verdict and sends no alerts.

- **Question it answers:** given only what was known on the run date, is the US in an NBER recession this month? That is the same question the Recession rules answer, so the two can be compared directly.
- **Inputs:** the classifier's own rule readings, on the long-history substitute inputs the backtest already uses. No new FRED series.
- **What it produces:** a threshold check for the Phase 2 backtest ("the tree splits the Sahm indicator at 0.42; rule R1 uses 0.5") and one grey line on the Market page saying whether the tree agrees with the rules this month.
- **Validation:** walk-forward. Each January the tree is refitted on everything settled before that date and scored on the 12 months after it, from 1985 to today.
- **Relation to the probit:** a sibling of the parked [recession probability model](m1-ext-recession-probability.md). Both reuse the Phase 2 harness and the same NBER announcement file, and are built after the classifier backtest.

## Why a shallow tree

The tree is kept to two levels because the history holds about 8 recessions, and a deeper tree would memorize them.

- **Few examples.** About 670 monthly rows since 1970, of which roughly 90 are recession months spread over 8 episodes. Neighbouring months are nearly copies of each other, so the real sample is closer to 8 events than to 90 rows.
- **Two levels is enough to be useful.** A depth-2 tree makes at most 3 splits and has 4 leaves. That is the same size as the Recession rules (two conditions out of four), so it can be read and compared rule for rule.
- **What a tree adds that the probit does not.** The probit gives a graded probability from fixed inputs. The tree picks its own inputs and its own cut points, which makes it a check on the rule thresholds: if the data keeps choosing a cut far from the hand-written one, the threshold deserves a second look in the backtest.
- **What it does not add.** It cannot discover new phases or a better classifier. With 8 events, any split it finds is a hint for Troy to weigh, not a finding.
- **Deep learning and large ensembles are ruled out.** A random forest or boosted trees would fit the 8 episodes perfectly and say nothing about the ninth, and they lose the one-line explanation that every verdict on the page carries.

## Behavior

### Target: NBER recession this month (proposed)

The tree learns one yes-or-no label per month: was this month inside an NBER recession? This is proposed because it is the only label that exists outside the rules, and it is the same question the Recession rules answer, so their thresholds can be checked against it.

The alternatives, listed as an open question below:

- **Recession within the next 12 months,** the probit's target. Makes the tree a direct rival to the probit, but no longer a check on the Recession rules, which describe the present.
- **The classifier's own phase labels (Early, Mid, Late, Recession).** Rejected as the main target: a tree trained on rule output can only learn to copy the rules, so agreement would prove nothing. It is still useful once, as a sanity test that a depth-2 tree can reproduce the rules from their own inputs.
- **Phase labels derived from NBER dates,** for example Early as the 18 months after a trough and Late as the 12 months before a peak. This would let the tree check the Early and Late rules too, but the cut-offs are choices, not facts, and Troy would set them.

### Inputs

The rule readings the classifier already computes, on the substitute inputs that have history from 1970 (the same ones the shadow variant and the backtest use). Using rule readings, not raw series, is what makes a split comparable with a threshold.

| Reading | Rule it mirrors | Source |
| --- | --- | --- |
| Sahm indicator, level | R1 | `SAHMREALTIME` |
| Claims 4-week average, % above 52-week low | R2 | `IC4WSA` |
| Baa minus 10-year, level and 3-month change | R3, E4, L5 | `BAA` minus `GS10` |
| CFNAI, 3-month average | R4, E1 (ISM stand-in) | `CFNAI` |
| Industrial production, year over year | R4 | `INDPRO` |
| Curve 10y minus 3m, level; inverted in past 24 months | E3, L3 | `GS10` minus `TB3MS` |
| Unemployment, 3-month change and distance from 12-month low | E2, L1 | `UNRATE` |
| Core PCE, year over year | L2 | `PCEPILFE` |
| Fed funds, net rise from 18-month low | L4 | `FEDFUNDS` |

Every reading is taken as known on the run date, from the point-in-time store.

### Fitting

- **Shape:** at most 2 levels, at least 24 months in every leaf **(guess)**, and recession months weighted up so the tree does not just answer "no" everywhere (about 13% of months are recession months).
- **Settled labels only:** a month is used for fitting only once NBER had announced the turning point that settles it, with the same 24-month rule as the probit. Months still in doubt on the fit date are left out.
- **Refit:** once a year, on the first monthly run in January, on every settled month up to that date. The tree stays fixed through the year.
- **Stored per fit:** the splits (reading, cut point, direction), the count of recession and non-recession months in each leaf, and the fit date.

### What the page shows

One grey line on the Market page, below the shadow line and the probit card if that exists:

> Tree check (fitted Jan 2027): no recession. Sahm 0.21 is below its split of 0.42; that leaf held 3 recession months out of 402. Agrees with the rules.

When the tree and the Recession rules disagree, the line says so and names the split that decided it. It is not reconciled, and it never changes the phase, regime, persistence, provisional flag or confidence count. It raises no alerts and stays out of the Claude note.

### What goes in the backtest report

The main output is a section of the Phase 2 report, not the page line:

- Each refit's tree, side by side from 1985 to today, so it is visible whether the same reading and roughly the same cut keep winning.
- For each reading the tree uses, its split points over the years beside the rule threshold for that reading, rescaled to the substitute input.
- The months where the tree and the Recession rules disagree, with the NBER answer for each.

## Validation

The tree is tested by walking forward through time on point-in-time data, never with random splits, because random splits let a month be predicted from its own neighbours.

- **Walk-forward.** Starting in January 1985, when the training data holds 4 recessions, fit on everything settled up to January of year Y, then score each run month of year Y with that frozen tree. Repeat every year to today. Run dates and inputs come from the Phase 2 harness, so each scored month sees exactly what the classifier saw.
- **Untouched window.** The 2006-to-today part of the walk is reported on its own, so the tree, the probit and the rules can be compared on the same two recessions (2008 to 2009 and 2020) that none of them was tuned on.
- **Pass bar (guess, for Troy to set).** The tree flags each walk-forward recession within 3 months of its NBER start (the rules' own bar), and has no more false recession months than the rules over the same period.
- **Stability.** Reported beside the score: how many of the yearly refits pick the same first split, and how far its cut point moves. A tree whose first split jumps between unrelated readings from year to year is too unstable to show on the page, whatever its score.
- **Reported alongside:** hit rate and false-alarm rate per decade, months of warning or lag at each recession, and the disagreement months with the rules.
- **If it fails,** the page line is not shown and the threshold comparison is still reported, marked as not validated. Changing the depth, leaf size or inputs is a change Troy approves, not a tuning loop run until it passes.

## Data needed beyond M1, for both extensions

The probit needs one new item, the NBER announcement file. The tree needs that file plus real-time history for the revised series it reads, because its inputs, unlike the probit's, get revised after release.

The probit's three inputs are market rates (curve, Baa spread) or real-time by construction (Sahm), so their old values are what was known at the time. The tree also reads unemployment, industrial production, core PCE and CFNAI, which are revised, sometimes heavily, and ALFRED's vintage history for many of them starts in the 1990s or later (already flagged as a guess in the M1 design).

| Data | Needed by | Why | Free source | Status |
| --- | --- | --- | --- | --- |
| NBER peak and trough months with announcement dates, since 1969 | Both | Point-in-time labels: a month counts as recession only once NBER had said so | [NBER announcements page](https://www.nber.org/research/business-cycle-dating/business-cycle-dating-committee-announcements), hand-entered, about 16 rows | Not in M1; designed in the probit doc as `config/reference/nber_turning_points.yaml`. Build it once for both |
| Real-time vintages of unemployment, industrial production, core PCE and payrolls before ALFRED's coverage | Tree (and the classifier backtest itself) | Without them, pre-1990s months use revised data the rules never saw, which flatters both the rules and the tree | [Philadelphia Fed Real-Time Data Set for Macroeconomists](https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/real-time-data-set-for-macroeconomists) **(guess: exact series and start dates to check)** | Not in M1. Fills the "revised data" gap the M1 design already flags for the Phase 2 backtest |
| A real-time stand-in for ISM before 2001 | Tree | CFNAI was launched in 2001; its earlier values are estimated with hindsight from today's data, so they are not point-in-time | Philadelphia Fed manufacturing survey, general activity index, from 1968, barely revised ([historical data](https://www.philadelphiafed.org/surveys-and-data/mbos-historical-data)) **(guess)** | Not in M1. Alternative: keep CFNAI and mark pre-2001 months as not point-in-time |
| Phase labels for Early, Mid and Late | Tree, only if the target becomes phases | No official source dates them; NBER dates only recessions | Derived from NBER dates with cut-offs Troy sets | Not needed for the proposed target |

**Not needed:**

- **Longer high-yield spread history.** Both models use Baa minus 10-year for fitting and live, so the 3-year FRED limit on the ICE series does not matter. No free high-yield series goes back before the late 1980s anyway.
- **ISM history itself.** ISM sells its back history; the stand-ins above avoid it.
- **More FRED series.** Every other input is already in the M1 catalog as a rule input or a substitute.
- **Market returns.** Forward S&P 500 and sector returns after each phase are a separate idea, for M3 and M5. They would need a long free return history such as Robert Shiller's monthly S&P data, but neither model here uses them.

## Scope and phasing

This is a parked extension outside Phase 1. Phase 1 ships the rule-based page as designed, with no tree line and no placeholder for one. This design stays separate from the M1 design and spec, which it does not change, and its implementation spec is written only when work starts.

| Step | When | Gate |
| --- | --- | --- |
| NBER announcement file (shared with the probit) | Any time after Phase 0 | Matches NBER's announcements page |
| Real-time history for revised inputs | With the Phase 2 backtest, which needs it too | Pre-1990s months no longer marked "revised data" |
| Walk-forward fit and threshold report | After the Phase 2 classifier backtest, reusing its harness | The pass bar and stability check, reviewed by Troy |
| Page line | After validation passes | Renders from the store; a failed fit leaves the verdict untouched |

## Open questions and guesses

**For Troy to decide**

- [ ] **Target.** NBER recession this month (proposed, checks the Recession rules), recession within 12 months (rivals the probit), or phase labels derived from NBER dates (checks Early and Late too, with cut-offs Troy sets)?
- [ ] **Depth.** 2 levels (proposed) or 3? Three gives up to 8 leaves, several of which would hold only one recession.
- [ ] **Page line or report only.** Show the grey line on the Market page, or keep the tree in the backtest report as a tool for reviewing thresholds?
- [ ] **Pass bar.** Is "each recession within 3 months, no more false alarms than the rules" the right test?
- [ ] **Pre-2001 activity input.** Philadelphia Fed survey as a real-time stand-in, or CFNAI with those months marked?

**Guesses in this draft**

- At least 24 months per leaf, and recession months weighted up.
- 1985 as the first walk-forward year (4 recessions in training).
- 24 months as the point after which a month counts as settled, shared with the probit.
- The Philadelphia Fed real-time and survey data cover these series from the late 1960s.

## Sources

- [NBER business cycle dating announcements](https://www.nber.org/research/business-cycle-dating/business-cycle-dating-committee-announcements)
- [Philadelphia Fed Real-Time Data Set for Macroeconomists](https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/real-time-data-set-for-macroeconomists)
- [Philadelphia Fed Manufacturing Business Outlook Survey history](https://www.philadelphiafed.org/surveys-and-data/mbos-historical-data)
- [Chicago Fed CFNAI historical data](https://www.chicagofed.org/research/data/cfnai/historical-data)
