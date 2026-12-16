# M1 proposed extension: recession probability model

Dec 11, 2026 · Troy · Status: parked, not scheduled · Related: [M1 design](m1-macro-and-data-layer.md), [M1 spec](../specs/m1-macro-and-data-layer.md), [classifier rules](../macro-cycle-classifier.md), [review copy](https://claude.ai/artifact/HDup8P1WFQbGtqRixcYWDN)

> **Parked (Dec 11, 2026).** Agreed as a standalone design, not part of M1 and not scheduled. Re-assess and re-evaluate this design when work on it actually starts: the data, the backtest results and the M1 build may have changed what fits. The implementation spec gets written then.

## Summary

M1 gains one more card: the probability of a US recession within the next 12 months, from a small probit model on three inputs (yield curve, credit spread, Sahm indicator). It is a second opinion beside the rule-based phase and never changes the phase, the regime, persistence or alerts.

- **Model:** probit regression, in the style of the [New York Fed's yield-curve recession model](https://www.newyorkfed.org/research/capital_markets/ycfaq), with three inputs and an intercept. Four numbers in total, each shown on the card.
- **Data:** only free FRED series with history back to the 1950s, read point-in-time, plus a short hand-entered table of NBER announcement dates.
- **Validation:** the same Phase 2 backtest harness as the classifier, fitted on 1970 to 2005 and checked untouched on 2006 to today.
- **Scope:** a proposed extension, not part of Phase 1. It is built after the Phase 2 backtest, which it reuses.
- It answers an open question already in the classifier doc: "Does Troy want a single recession probability number beside the phase label?"

## Why a small model beside the rules

The rules stay in charge of the phase, because the history is too short to train anything bigger and the phase labels exist only through the rules.

- **Few examples.** About 8 NBER recessions since 1970, roughly 670 monthly rows, most of them not in recession. A model with more than a handful of parameters will fit the past and fail on the next cycle.
- **No labels for Early, Mid or Late.** NBER dates only recessions. A model trained on rule-derived phases would just learn to copy the rules.
- **A changing economy.** The 1970s, 2008 and 2020 recessions had different causes, so fewer, well-understood inputs travel better than many.
- **Explainability.** Every verdict on the page shows its evidence. A probit's output splits into one contribution per input, so the card can say what drives it.
- **Deep learning is ruled out** for the same reasons, only more so.

What the model adds that the rules cannot: a graded reading ("35%") instead of a yes or no, and a leading view, since the yield curve and credit spreads tend to move a year or more before recessions while the Sahm rule confirms them.

## Behavior

The model answers one question each month: how likely is it that the US is in an NBER recession at some point in the next 12 months?

**Inputs.** Three monthly series, each with history from the 1950s, so the same inputs are used for fitting and for live readings:

1. **Yield curve:** 10-year Treasury minus 3-month bill, monthly. The single best-known recession predictor, and the input of the New York Fed's model.
2. **Credit spread:** Moody's Baa corporate yield minus the 10-year Treasury, monthly. The high-yield spread the rules use has only 3 years of history on FRED, so the model uses the long substitute both when fitting and live. That avoids the gap between tested and live inputs that the shadow variant exists to bridge.
3. **Sahm indicator,** real-time. It confirms recessions that have already started, which the curve and spread miss.

**When it runs.** With every official monthly run ([M1 design 6.4](m1-macro-and-data-layer.md#64-classifier-run)), after the phase is chosen, and only for the primary verdict's run month. The first-run seed and catch-up runs compute it too; a redo recomputes it with the redo. Weekly checks do not.

**Point-in-time.** Every input is read as known on the run date. The training outcomes are point-in-time as well: a month counts as recession or not only once NBER had announced the peak or trough that settles it. Until then, the months in doubt are left out of the fit. This stops the backtest from learning from recession dates nobody knew yet.

**Refitting.** The coefficients are refitted once a year, on the first monthly run in January, on all point-in-time data up to that date. Fixed coefficients through the year keep month-to-month changes on the card about the data, not the model.

**The card.** On the Market page, beside the headline and below the shadow line:

- "Recession within 12 months: 28%", with its change since last month and a sparkline since 1970 with NBER shading.
- What drives it: each input's contribution, for example "Curve inverted for 14 months: +18 points; credit spread: +4; Sahm: +1".
- A grey line naming the fit date and its out-of-sample record, for example "Model fitted Jan 2027; flagged 2 of 2 recessions since 2006 at 30% or more".

**What it never does.** It never changes the phase, the regime, persistence, the provisional flag or the confidence count. It raises no alerts: the classifier doc's five alert events stay the only ones. The rules and the model may disagree, and the page shows both without reconciling them.

## Data needed beyond M1

One new item: a hand-entered file of NBER turning points with their announcement dates. Everything else is already in the M1 catalog.

| Data | Why | Free source | Status |
| --- | --- | --- | --- |
| NBER peak and trough months since 1969, each with the date NBER announced it | Point-in-time training labels: a month counts as recession only once NBER had said so | [NBER announcements page](https://www.nber.org/research/business-cycle-dating/business-cycle-dating-committee-announcements), about 16 rows | New. Shared with the [decision tree extension](m1-ext-decision-tree.md), built once for both |
| Curve, Baa spread, Sahm indicator, NBER indicator | Inputs and outcome | FRED, already in the M1 catalog | No change |

**Not needed:**

- **Real-time vintages before ALFRED's coverage.** The curve and Baa spread are market yields that are not revised, and the Sahm series is real-time by construction, so their old values are what was known at the time.
- **Longer high-yield spread history.** The model uses Baa minus 10-year both when fitting and live.
- **ISM history** and **phase labels.** The model uses neither.

## Implementation sketch (for the future spec)

One config file, two tables, one reference file and one command, reusing the catalog series, the store, the point-in-time helper and the run calendar M1 already has.

**Series.** All monthly, and all already in the M1 catalog: the curve and credit series as the shadow variant's substitutes, the Sahm indicator as a classifier input, and the NBER indicator as a reference series. No new FRED series are needed.

| Model input | Catalog key | Source IDs | Used as |
| --- | --- | --- | --- |
| Curve | `curve_gs10_tb3ms` | `GS10` minus `TB3MS` | Level, points |
| Credit | `baa_10y` (monthly form) | `BAA` minus `GS10` | Level, points |
| Sahm | `sahm` | `SAHMREALTIME` | Level, points |
| Outcome | `usrec` | `USREC` | Outcome only, never an input |

Month m for the inputs is the latest month for which all three are published as of `as_of` (the same rule as [M1 spec 9.1](../specs/m1-macro-and-data-layer.md#91-monthly-values-and-transforms) for monthly series).

**Model.** P(recession in months m+1 to m+12) = Φ(b0 + b1 × curve + b2 × credit + b3 × sahm), where Φ is the standard normal distribution. Fitted by maximum likelihood (a standard probit routine such as statsmodels).

**Training outcomes.** y(t) = 1 when any month from t+1 to t+12 is an NBER recession month. At fit date F, y(t) is used only when months t+1 to t+12 are settled as of F. A month is settled when it falls on or before the latest NBER turning point announced before F, or when it is at least 24 months before F. Since 1980, NBER announced every peak 4 to 12 months after it and every trough 8 to 21 months after it ([announcements](https://www.nber.org/research/business-cycle-dating/business-cycle-dating-committee-announcements)), so 24 months is safe.

**NBER announcement dates.** A committed reference file, `config/reference/nber_turning_points.yaml`: one row per peak or trough since 1969 with its month, announcement date and a link to the announcement. Twelve turning points since 1980 have dated announcements on [NBER's announcements page](https://www.nber.org/research/business-cycle-dating/business-cycle-dating-committee-announcements); the four from 1969 to 1975 predate the dating committee and count as known from 1979.

**Config,** `config/models/m1_recession_probit.yaml`:

```yaml
version: 0.1
inputs: [curve_gs10_tb3ms, baa_10y, sahm]
outcome: usrec
horizon_months: 12
train_start: 1970-01-01
settled_after_months: 24     # (guess)
refit_month: 1               # January
```

**Tables.**

- `m1_recession_model`: one row per fit. `model_id`, `fit_as_of`, `train_start`, `train_end` (last settled month used), `coefficients` (JSON: intercept, curve, credit, sahm, each with standard error), `n_obs`, `n_positive`, `log_likelihood`, `config_hash`, `created_at`.
- `m1_recession_prob`: one row per monthly run. `run_month`, `as_of`, `verdict_id` (the primary verdict it sits beside), `model_id`, `probability`, `inputs` (JSON: value and month per input), `contributions` (JSON), `superseded` (follows the verdict's redo rules, [M1 design 6.5.2](m1-macro-and-data-layer.md#652-redoing-a-monthly-run)), `run_kind` (`monthly`, `seed`, `backtest`).

**Contributions.** For each input i: the probability with all inputs at their current values, minus the probability with input i set to its training mean. Shown largest first. They do not add up exactly to the total, because the probit curve is not linear; the card shows them as "about" **(guess: readable enough)**.

**Command.** `desk fit m1-recession [--as-of DATE]` fits and stores a model. The January monthly run calls it before computing the probability. Fitting about 670 rows takes well under a second.

**Tests.** Recovering known coefficients from synthetic data; the settled-month rule (a recession announced after F is not in a fit as of F); the outcome window m+1 to m+12; contributions on a hand-computed case; a redo replacing the probability row; and that no verdict, `m1_state` or alert row changes when the model runs or fails. A failed fit or missing input leaves the card showing the last good reading with its date, and the monthly run still succeeds.

## Validation

The model goes live only if it passes on the 2006-to-today test window it never saw, using the same Phase 2 harness, run calendar and point-in-time data as the classifier.

- **Split.** Fit once on 1970 to 2005, the classifier's tuning window, with the settled-month rule applied as of January 2006. Then run every monthly date from 2006 to today with those coefficients frozen. The test window holds two recessions (2008 to 2009 and 2020).
- **Pass bar (guess, for Troy to set).** The probability reaches 30% or more within the 12 months before each recession in the test window, and stays below 30% for at least 80% of the months that had no recession in the following 12.
- **Reported alongside:** area under the ROC curve and Brier score on the test window; a chart of the probability against NBER shading from 1970; and the months where the model and the rules' Recession flag disagree.
- **Sanity check.** The fitted curve coefficient should have the same sign and similar size as the published New York Fed model's. A large difference points to a data or label error, not a discovery.
- **If it fails,** the card is not shown and the report says why. Dropping an input or changing the horizon is a change Troy approves, not a tuning loop run until it passes.

## Scope and phasing

This is a proposed extension, outside Phase 1. Phase 1 ships the rule-based page as designed, with no recession-probability card and no placeholder for one.

| Step | When | Gate |
| --- | --- | --- |
| Add the NBER reference file (the series are already in the catalog) | Any time after Phase 0 | The file matches NBER's announcements page |
| Fit and validate | After the Phase 2 classifier backtest, reusing its harness | The pass bar above, reviewed by Troy |
| Show the card | After validation passes | The card renders from the store, and a failed fit leaves the verdict untouched |

This design stays a separate document from the M1 design and spec, which it does not change. The implementation section above is a sketch for the future spec, not the spec itself.

## Open questions and guesses

**For Troy to decide**

- [ ] **Horizon.** "A recession at any point in the next 12 months" (proposed) or the New York Fed's "in recession exactly 12 months from now"? The first suits a long-term investor and lets the Sahm input count; the second is directly comparable with the New York Fed's published number.
- [ ] **Three inputs or one.** Keep curve, credit and Sahm (proposed), or start with the curve alone, exactly like the New York Fed, and add inputs only if the backtest shows they help?
- [ ] **Pass bar.** Is "30% or more before each test-window recession, below 30% in at least 80% of quiet months" the right test?
- [ ] **Claude note.** Should the monthly note mention the probability when it moves a lot, or stay about the rules only (proposed, so the note never mixes the two)?

**Guesses in this draft**

- 24 months as the point after which a month counts as settled.
- Refitting once a year in January.
- Contributions shown as "about" being readable enough, though they do not add up exactly.
- Monthly Baa minus 10-year as a fair stand-in for credit stress before high-yield data existed.
