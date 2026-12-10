# Investor profile weights: v0.1 rules

Dec 10, 2026 · Troy · Exported from the [original Claude Doc](https://claude.ai/artifact/VTWaFqTwjVL1JcswSS5HQU). This file is now the source of truth; change it through pull requests.

Three investor profiles (Aggressive growth, Balanced, Conservative) set every weight and limit the trader's desk uses to build a suggested portfolio. This doc is where the numbers get discussed; the main spec only names the settings. Every number below is a **(guess)** starting point.

## Starting weights and limits

| Setting | Aggressive growth | Balanced | Conservative |
| --- | --- | --- | --- |
| Sleeve mix: theme / core quality / defensive (% of equity) | 40 / 50 / 10 | 20 / 60 / 20 | 10 / 50 / 40 |
| Cash range | 0 to 5% | 0 to 10% | 5 to 20% |
| Max sector deviation from S&P 500 weight | 10 points | 5 points | 3 points |
| Max single position | 8% | 5% | 4% |
| Names in the model portfolio | 15 to 20 | 20 to 30 | 25 to 35 |
| Screen weights: quality / value / growth / income | 25 / 10 / 60 / 5 | 35 / 25 / 30 / 10 | 40 / 30 / 10 / 20 |
| Margin of safety required | 10% | 20% | 30% |

The neutral baseline for every profile is the S&P 500's own sector weights; profiles differ only in how far they may stray from it.

## How each setting is applied

| Setting | Used by | Rule |
| --- | --- | --- |
| Sleeve mix | M5 Portfolio constructor | Splits the equity budget into theme, core quality and defensive sleeves before sector budgets are filled |
| Cash range | M5 | Cash sits at the bottom of the range in Early and Mid phases, and moves up in Late and Recession (see the cycle section) |
| Max sector deviation | M5 | Each sector's target weight = S&P 500 weight plus or minus up to this many points, scaled by M3's sector rank |
| Max single position | M5, when reviewing a sub-portfolio | Any name above the cap is trimmed and the excess goes to the next-ranked candidate in the same sleeve |
| Names in the portfolio | M5 | Sets how many names each sleeve's investigation task asks for |
| Screen weights | M6 Stock picker | Composite score = weighted sum of quality, value, growth and income scores (each 0 to 100 within the S&P 500) |
| Margin of safety | M7 Fundamental and valuation analyzer | Buy-below price = fair value minus this percentage; names above it stay on the watchlist |

**Factor definitions (guess):** quality = ROIC, margin stability and balance sheet strength; value = FCF yield and P/E versus history; growth = 3-year revenue and EPS growth; income = dividend yield and payout stability.

## Response to the macro cycle

The cycle phase from the classifier shifts the sleeve mix and cash level within each profile's limits. Shifts take effect at the monthly rebuild after a phase change is confirmed.

| Cycle phase | Aggressive growth | Balanced | Conservative |
| --- | --- | --- | --- |
| Early | Theme sleeve +5 points; cash at minimum | Core +5 points from defensive; cash at minimum | Core +5 points from defensive |
| Mid | Base mix | Base mix | Base mix |
| Late | 10 points from theme to core | 10 points to defensive | 15 points to defensive; cash to top of range |
| Recession | 15 points from theme to core and defensive; cash to top of range | 15 points to defensive; cash to top of range | 20 points to defensive; cash to top of range |

## Open questions

- [ ] Are three sleeve types enough, or should there be a separate income or dividend sleeve?
- [ ] Should extreme readings in Fear and Greed also shift cash, or only the cycle phase?
- [ ] Should the screen weights move with the cycle too, or stay fixed per profile?
- [ ] How should profile numbers be tested: backtest the full rules, or judge them by eye on a few past years?
