# Macro cycle classifier: v0.1 rules

Dec 10, 2026 · Troy · Exported from the [original Claude Doc](https://claude.ai/artifact/Nc5LLX7VjM8Uct4ujjne8g). This file is now the source of truth; change it through pull requests.

The classifier labels the US economy with one of four cycle phases and one of three rate regimes, once a month, from fixed rules anyone can check. It is the headline of the macro dashboard (M1) and the main input to the portfolio constructor (M5). Every threshold here is a starting guess, to be calibrated against history before it drives allocation.

## Output and dashboard headline

- **Cycle phase:** Early, Mid, Late or Recession.
- **Rate regime:** Easing, On hold or Tightening.
- **Confidence:** how many of the phase's rules are met (for example 4 of 5), plus months in the current phase.
- **Run cadence:** monthly, after the jobs report; a weekly check on claims, spreads and the curve can raise an early warning but not change the phase on its own.

The dashboard opens with this verdict in large type, for example "Late cycle, On hold, 4 of 5 rules, 7 months". Under it sit the rule checklist (each rule green or grey with its current value), a strip of past phases since 1970, and only then the detailed indicator charts.

## Inputs

Nine indicators, all free. FRED series IDs are from memory and need checking before build; ISM PMI is no longer on FRED and comes from ISM's monthly release.

| Indicator | Source (FRED ID) | Transform used by the rules |
| --- | --- | --- |
| Unemployment rate | FRED `UNRATE` | Distance from its 12-month low; direction over 3 months |
| Sahm rule indicator | FRED `SAHMREALTIME` | Level (0.5 or more = triggered) |
| Initial jobless claims, 4-week average | FRED `IC4WSA` | Percent above its 52-week low |
| ISM manufacturing PMI | ISM release | Level vs 50; change over 3 months |
| Industrial production | FRED `INDPRO` | Year-over-year change and its direction |
| Yield curve, 10-year minus 3-month | FRED `T10Y3M` | Level; whether it was inverted in the past 24 months |
| High-yield credit spread | FRED `BAMLH0A0HYM2` | Level; change over 3 months |
| Core PCE inflation | FRED `PCEPILFE` | Year-over-year change vs the 2% target |
| Fed funds rate | FRED `FEDFUNDS` (or `DFF` daily) | Change over 6 months |

Market-implied rate path (CME FedWatch or fed funds futures) is a tenth input for the rate regime only. **(open)** No free official API; may need a proxy such as the 2-year yield minus fed funds.

## Phase rules

The phases are tested in a fixed order (Recession, then Early, then Late) and the first one whose threshold is met wins; if none is met, the phase is Mid. All thresholds are **(guess)** starting values.

**Recession** (needs 2 of 4)

- R1: Sahm rule indicator is 0.5 or higher.
- R2: claims 4-week average is 20% or more above its 52-week low.
- R3: high-yield spread is above 6.0% or has widened 2.0 points in 3 months.
- R4: ISM PMI below 45 and industrial production down year over year.

**Early** (needs 3 of 4, and only within 18 months after a Recession phase)

- E1: ISM PMI has risen 3 points or more over 3 months, from below 50.
- E2: unemployment has stopped rising (3-month change at or below 0).
- E3: yield curve 10y minus 3m is above 1.0 point.
- E4: high-yield spread has narrowed over 3 months.

**Late** (needs 3 of 5)

- L1: unemployment within 0.3 points of its 12-month low and no longer falling (3-month change at or above 0).
- L2: core PCE inflation above 2.5%.
- L3: yield curve 10y minus 3m below 0.25, or inverted at any point in the past 24 months.
- L4: Fed tightening, or not easing after fed funds rose 1.0 point or more from its lowest level in the prior 18 months (net rise, not the sum of every hike).
- L5: high-yield spread at least 0.75 points above its lowest level of the past 3 months, where that low was also its 12-month low.

**Missing data.** A rule whose input has no value for the month counts as "no data", not "not met". With one rule missing, Recession and Early need 2 of the remaining 3 and Late needs 3 of 4; with two missing, Late needs 2 of 3 and the other phases cannot be judged. A rule with two parts is only "no data" when the missing part could change its answer (R4 with no ISM value but industrial production up is "not met"). A verdict that missing data could have changed is shown as provisional, and a provisional month cannot complete a phase change. These are also the rules for the backtest run without the ISM rules.

**Mid** (default)

- None of the above thresholds met. Typically growth steady, PMI near or above 50, unemployment falling or flat, curve positive.

## Thresholds

Every number in the rules above, in one table. This table is what the rules config (`config/rules/m1_classifier.yaml`) must match; a test compares them key by key. Change a number here and in the config in the same pull request, and keep the prose above in step.

| Key | Rule | Parameter | Value |
| --- | --- | --- | --- |
| `recession.needs` | Recession | Rules needed (of 4) | 2 |
| `R1.level` | R1 | Sahm indicator at or above | 0.5 |
| `R2.pct_above_low` | R2 | Claims above 52-week low, % | 20 |
| `R3.level` | R3 | High-yield spread above, % | 6.0 |
| `R3.change_3m` | R3 | High-yield widening over 3 months, points | 2.0 |
| `R4.ism_level` | R4 | ISM PMI below | 45 |
| `R4.indpro_yoy` | R4 | Industrial production year over year below, % | 0 |
| `early.needs` | Early | Rules needed (of 4) | 3 |
| `early.window_months` | Early | Months after a Recession it is eligible | 18 |
| `E1.ism_change_3m` | E1 | ISM rise over 3 months, points | 3 |
| `E1.ism_start_below` | E1 | ISM level at start of window below | 50 |
| `E2.unrate_change_3m` | E2 | Unemployment 3-month change at or below | 0 |
| `E3.curve_level` | E3 | 10y minus 3m above, points | 1.0 |
| `E4.hy_change_3m` | E4 | High-yield 3-month change below, points | 0 |
| `late.needs` | Late | Rules needed (of 5) | 3 |
| `L1.unrate_from_low` | L1 | Unemployment within this of 12-month low, points | 0.3 |
| `L1.unrate_change_3m` | L1 | Unemployment 3-month change at or above ("no longer falling") | 0 |
| `L2.core_pce_yoy` | L2 | Core PCE year over year above, % | 2.5 |
| `L3.curve_level` | L3 | 10y minus 3m below, points | 0.25 |
| `L3.inverted_months` | L3 | Inverted at any point in the past, months | 24 |
| `L4.hikes_total` | L4 | Net rise from lowest fed funds in the window at least, points | 1.0 |
| `L4.hikes_window_months` | L4 | Window for those hikes, months | 18 |
| `L5.hy_change_3m` | L5 | High-yield above its 3-month low (which is also its 12-month low), points | 0.75 |
| `regime.window_months` | Regime | Fed funds lookback, months | 6 |
| `regime.move` | Regime | Fed funds move for Easing or Tightening, points | 0.5 |
| `regime.market_path` | Regime | Market-priced move over 12 months, points | 0.5 |
| `persistence.confirm_runs` | Persistence | Monthly runs to confirm a phase | 2 |
| `alert3.rearm_below` | Alert 3 | Sahm must fall below this before it can alert again **(guess)** | 0.4 |
| `alert4.inverted_months` | Alert 4 | Months inverted before an un-inversion alerts | 6 |
| `alert5.hy_widening` | Alert 5 | High-yield widening within one month, points | 1.5 |
| `alert5.window_trading_days` | Alert 5 | "One month" measured as this many trading days **(guess)** | 21 |
| `alert5.rearm_days` | Alert 5 | Days before it can alert again **(guess)** | 30 |

Missing-data thresholds (`*.needs_with_missing`) are listed in the Missing data paragraph above and in the config; they are counts, not calibrated values.

## Rate regime rules

The regime comes from what the Fed has done over 6 months, overridden by what the market expects when the two clearly disagree. Thresholds are **(guess)**.

| Regime | Rule |
| --- | --- |
| Easing | Fed funds down 0.5 points or more over 6 months, or the market prices 0.5 points or more of cuts over the next 12 months |
| Tightening | Fed funds up 0.5 points or more over 6 months, or the market prices 0.5 points or more of hikes over the next 12 months |
| On hold | Neither of the above |

If the 6-month change and the market path point opposite ways, the market path wins, because it leads the Fed's actions by a few months. **(open)** Whether a falling Fed balance sheet (quantitative tightening) should count toward Tightening.

## Persistence and major-change alerts

A phase changes only after the new reading holds for 2 monthly runs in a row, so one noisy data release cannot flip the allocation. The one exception: Recession takes effect at once when R1 (Sahm rule) is met.

These are the only events that send an alert. Everything else waits for the weekly briefing.

1. A confirmed change of cycle phase.
2. A change of rate regime.
3. The Sahm rule triggering.
4. The yield curve un-inverting after 6 or more months inverted (historically close to recession onset).
5. The high-yield spread widening 1.5 points or more within one month. **(guess)**

Each alert names the rule that fired, the values before and after, and what M5 would change in the allocation as a result.

## Validation and open questions

Before the classifier drives allocation, it is run month by month on history from 1970 using only data available at the time (FRED's ALFRED vintages), and checked against NBER recession dates.

- Pass bar **(guess)**: flags Recession within 3 months of each NBER start, with no more than one false Recession signal per decade.
- Phase durations should look plausible: Early 1 to 2 years, Mid several years, Late 1 to 2 years.
- Thresholds are tuned once on 1970 to 2005 and checked untouched on 2006 to today, to avoid fitting the past.
- **Backtest substitutes (decided 2026-12-10):** FRED keeps only 3 years of the high-yield spread and has no ISM PMI, so the backtest uses Moody's Baa minus 10-year Treasury (`BAA10Y`, and `BAA` minus `GS10` before it) for the high-yield rules, the Chicago Fed National Activity Index (`CFNAI`) for the ISM rules, and `GS10` minus `TB3MS` for the curve before 1982. Thresholds for the substitutes are rescaled to their own history, and results are reported with and without the ISM rules. The live classifier keeps the inputs in the table above for the headline, and, once the backtest has fitted the substitutes' thresholds, also computes a shadow verdict on them every month so the live thresholds are always compared with the backtested version; disagreements are flagged on the dashboard, never alerted. Details: [M1 design, section 9](design/m1-macro-and-data-layer.md#9-findings-that-change-the-classifier-doc).

**Open questions**

- [ ] Is 2 consecutive months the right persistence, or should Late also need 3?
- [ ] Should valuation or earnings (S&P 500 forward EPS revisions) be a rule input, or stay in M2 only?
- [ ] Does Troy want a single "recession probability" number beside the phase label?
- [ ] Which proxy to use for the market-implied rate path?
