# Trader's desk: v0.1 spec

Dec 10, 2026 · Troy · Exported from the [original Claude Doc](https://claude.ai/artifact/6om9AUKgQp383fdmj3GAsT). This file is now the source of truth; change it through pull requests.

## Purpose and scope

The trader's desk is a research tool for one long-term US stock investor. It goes from "what is the market environment" to "which S&P 500 stocks would make a sensible portfolio, at what price, and why", and ends in suggestions. It does not track or manage Troy's real holdings. Items marked **(guess)** or **(open)** still need a decision.

- **User:** an individual investor who holds stocks for years, not days. The tool suggests a model portfolio; Troy decides what to actually do. **(guess: no options, no shorting, no leverage)**
- **Universe:** S&P 500 constituents only, for now.
- **Form factor:** a web dashboard, led by the macro cycle verdict.
- **Data:** free sources only, for now.
- **Cadence:** weekly market review, monthly portfolio rebuild. Daily data is collected but rarely acted on.
- **Out of scope for v0.1:** monitoring Troy's real portfolio (a possible later option), intraday trading signals, technical analysis, order execution, non-US markets, crypto, tax-lot optimization.

**Design principles**

1. Top-down context, bottom-up research. Macro and sentiment set the posture, the portfolio constructor turns it into sector budgets, and stock research fills them.
2. Every number shows its history and its percentile versus its own past, so "high" and "low" have meaning.
3. Each module ends in a short verdict (for example "Late cycle, On hold") plus the evidence behind it, so the investor can disagree with the reasoning.
4. Free, official sources first (FRED, SEC EDGAR, Treasury).

## Dimensions of information

Ten dimensions cover what a long-term investor weighs, running from the whole economy down to a single company. The first four describe the environment; the last six describe a stock.

| # | Dimension | Question it answers | Typical update cadence |
| --- | --- | --- | --- |
| 1 | Macro | Where are we in the economic and rate cycle? | Monthly (data releases), daily for rates |
| 2 | Liquidity and credit | Is money getting easier or tighter? | Weekly |
| 3 | Market sentiment and positioning | Are investors fearful or euphoric? | Daily to weekly |
| 4 | Market valuation | Is the market as a whole cheap or expensive? | Monthly |
| 5 | Sectors and industries | Which parts of the market are leading, and why? | Weekly |
| 6 | Themes | Which multi-year trends (AI, energy transition, reshoring) are pulling capital? | Monthly |
| 7 | Fundamentals | Is the business growing, profitable and financially sound? | Quarterly (earnings) |
| 8 | Valuation (stock) | Is the price reasonable for what the business is worth? | Daily price, quarterly inputs |
| 9 | Quality and moat | Can the business defend its returns for 5 to 10 years? | Yearly, with event updates |
| 10 | Catalysts and risk | What could change the story: earnings dates, insider moves, guidance, regulation? | Event-driven |

## Modules at a glance

Eight modules in three layers, numbered in the order information flows: four market modules set the context, the portfolio constructor (M5) turns it into an allocation, and three stock modules fill each part of the allocation with specific names.

| Module | Layer | Dimensions covered | Main output |
| --- | --- | --- | --- |
| M1 Macro dashboard | Market | Macro, liquidity and credit | Cycle phase and rate regime (the dashboard headline) |
| M2 Market sentiment tracker | Market | Sentiment and positioning, market valuation | Fear and Greed reading and how stretched the market is |
| M3 Sector trackers | Market | Sectors and industries | Sector ranking: leading, improving, lagging |
| M4 Theme identifier | Market | Themes | Themes Claude proposes, their stage, and the stocks exposed |
| M5 Portfolio constructor | Portfolio | Market-layer outputs, investor profile | Sector allocation, sleeve mandates, position limits, investigation tasks |
| M6 Stock picker (screener) | Stock | All, as filters | Ranked candidates for one sleeve |
| M7 Fundamental and valuation analyzer | Stock | Fundamentals, quality and moat, valuation | Quality scorecard, thesis, fair-value range, buy-below price |
| M8 Catalyst and risk monitor | Stock | Catalysts and risk | Event calendar and risk flags for the watchlist and model portfolio |

## Investor profiles

Three profiles set every weight and limit in M5, M6 and M7, so switching profile rebuilds the suggested portfolio from the same market read. The values are placeholders here; the numbers and the rules for applying them are discussed in [Investor profile weights](investor-profile-weights.md).

| Setting | Aggressive growth | Balanced | Conservative |
| --- | --- | --- | --- |
| Sleeve mix: theme / core quality / defensive | TBD | TBD | TBD |
| Cash range | TBD | TBD | TBD |
| Max sector deviation from S&P 500 weight | TBD | TBD | TBD |
| Max single position | TBD | TBD | TBD |
| Names in the model portfolio | TBD | TBD | TBD |
| M6 screen weights: quality / value / growth / income | TBD | TBD | TBD |
| Margin of safety required by M7 | TBD | TBD | TBD |
| Response to each cycle phase | TBD | TBD | TBD |

The neutral baseline for every profile is the S&P 500's own sector weights.

## Module details

Each module lists what it shows, its key indicators, candidate data sources, and its verdict. Sources are candidates to verify.

### M1 Macro dashboard

Shows where the US economy sits in the cycle and which way rates and liquidity are moving. Its verdict is the headline of the whole dashboard.

- **Growth:** real GDP growth, ISM manufacturing and services PMI, industrial production, retail sales.
- **Labor:** unemployment rate, nonfarm payrolls, initial jobless claims, Sahm rule indicator.
- **Inflation:** CPI and core CPI, core PCE, 5-year breakeven inflation.
- **Rates and Fed:** fed funds rate and market-implied path, 2-year and 10-year Treasury yields, 10y minus 2y and 10y minus 3m curve, real 10-year yield.
- **Liquidity and credit:** Fed balance sheet, M2 growth, high-yield and investment-grade credit spreads, Chicago Fed financial conditions index (NFCI).
- **Other:** US dollar index, oil price, corporate profits.
- **Sources:** FRED covers most of this for free; BLS, BEA and Treasury as primaries; ISM releases.
- **Verdict:** cycle phase (Early, Mid, Late, Recession) plus rate regime (Easing, On hold, Tightening), shown first in large type with the rules behind it. The rules are defined in [Macro cycle classifier](macro-cycle-classifier.md).

### M2 Market sentiment tracker

Shows how fearful or greedy investors are and how stretched market valuation is. For a long-term investor this is mostly a contrarian signal.

- **Headline reading:** CNN Fear and Greed index, used as the reference reading for now because it is the easiest to implement. **(open)** It has no official API, so it may need scraping or a manual weekly entry.
- **Supporting indicators:** VIX, AAII bull/bear spread, CBOE put/call ratio, share of S&P 500 stocks above their 200-day average.
- **Market valuation:** S&P 500 forward P/E, Shiller CAPE, equity risk premium (earnings yield minus real 10-year yield).
- **Sources:** CNN, CBOE, AAII (free); Shiller's data for CAPE; FactSet Earnings Insight for forward P/E.
- **Verdict:** fear/greed zone plus a valuation percentile versus 20 years.

### M3 Sector trackers

One tracker per GICS sector (11). Shows which sectors lead and whether the move is backed by earnings.

- **Performance:** 1, 3, 6 and 12-month returns relative to the S&P 500, using sector ETFs (XLK, XLF, XLE and so on).
- **Earnings:** forward EPS growth and estimate revisions, from FactSet's free weekly report.
- **Valuation:** sector forward P/E versus its own 10-year history and versus the market.
- **Sector drivers:** one to three per sector, for example oil price for energy, yield curve for financials, semiconductor billings for tech. **(guess)**
- **Verdict:** a sector ranking and a one-line read for each, such as "leading, earnings-backed".

### M4 Theme identifier

Claude proposes multi-year themes on its own; Troy approves which ones become active and get a theme sleeve in M5.

- **Detection signals:** rising mentions in earnings calls and 10-K filings, capex announcements, policy and legislation, thematic ETF launches and flows, search trends.
- **Theme record:** name, two-sentence thesis, stage (emerging, accelerating, mainstream, fading), indicators to watch, beneficiaries and losers.
- **Exposure mapping:** share of each S&P 500 company's revenue tied to the theme, from segment disclosures.
- **Sources:** SEC EDGAR full-text search, public earnings call material, Google Trends, thematic ETF holdings files, news.
- **Verdict:** proposed and active themes with stage and confidence, each with a stock basket.

### M5 Portfolio constructor

Turns the market read into a suggested allocation. It decides how much goes where; the stock layer decides which names.

- **Inputs:** M1 cycle phase and rate regime, M2 sentiment and valuation, M3 sector ranking, M4 active themes, and the chosen investor profile.
- **Sector allocation:** a target weight per GICS sector, set as overweight, neutral or underweight against S&P 500 sector weights, within the profile's limits, plus a cash level.
- **Sleeves:** each sector budget, or part of it, gets a mandate: theme sleeve, defensive sleeve or core quality sleeve, in the profile's mix.
- **Investigation tasks:** one per sleeve, for example "fill a 12% tech sleeve, theme AI infrastructure, 3 to 5 names, max 4% each". **(numbers illustrative)**
- **Review loop:** M7 returns a suggested sub-portfolio. M5 checks it against limits, overlap between sleeves and total exposure, then accepts it or sends it back.
- **Verdict:** the suggested model portfolio: allocation table, sleeves, names and weights, with the reasoning for each.

### M6 Stock picker (screener)

Takes one investigation task from M5 and turns it into a ranked candidate list from the S&P 500. It filters and ranks; it does not decide.

- **Filters:** sector or theme membership, quality floor (ROIC, debt), growth floor, valuation ceiling.
- **Factor scores:** quality, value, growth and income, each 0 to 100 within the S&P 500, combined with the profile's weights.
- **Sources:** SEC EDGAR financial data plus a free-tier market data API for prices.
- **Output:** ranked candidates for the sleeve; each name opens in M7.

### M7 Fundamental and valuation analyzer

One page per company: is it a good business, and is it a good price? Both verdicts are kept side by side so a great business at a bad price stays visible.

- **Growth:** revenue, EPS and free cash flow growth over 3, 5 and 10 years; segment mix.
- **Profitability:** gross, operating and FCF margins; ROIC versus cost of capital.
- **Balance sheet:** net debt to EBITDA, interest coverage, share count trend.
- **Earnings quality:** FCF versus net income, stock-based compensation as a share of revenue.
- **Moat and management:** competitive position, pricing power, capital allocation record. **(guess: Claude drafts from filings, Troy edits)**
- **Valuation:** P/E, EV/EBITDA, P/FCF and FCF yield versus the stock's own 10-year range and peers; a simple DCF with bear, base and bull cases; a reverse DCF showing the growth the price implies. The DCF discount rate comes from M1's 10-year yield and credit spreads.
- **Sources:** SEC EDGAR XBRL data and 10-K text; free-tier price data. Consensus estimates are left out while v1 is free-only.
- **Verdict:** quality scorecard, written thesis with what would break it, fair-value range, and a buy-below price set by the profile's margin of safety.

### M8 Catalyst and risk monitor

Watches the watchlist and the suggested model portfolio for events that could change a thesis.

- **Calendar:** earnings dates, ex-dividend dates, index changes, FOMC and major macro releases.
- **Signals:** insider buying and selling (Form 4), guidance changes, short interest.
- **Risk flags:** auditor change, restatement, late filing, large dilution, thesis-breaker conditions from M7.
- **Sources:** SEC EDGAR filings feed (8-K, Form 4), FINRA short interest, company IR pages, a news API free tier.
- **Output:** a weekly digest on the dashboard. Immediate alerts are reserved for major macro changes from M1; stock events wait for the digest. **(open)** Alert channel.

## How the modules connect

Information flows down through three layers: the market layer says how aggressive to be and where to look, the portfolio constructor turns that into sector budgets and sleeves, and the stock layer fills each sleeve with names.

```mermaid
flowchart TD
  subgraph Market layer
    M1[M1 Macro] & M2[M2 Sentiment] & M3[M3 Sectors] & M4[M4 Themes]
  end
  M1 & M2 & M3 & M4 --> M5[M5 Portfolio constructor]
  P[Investor profile] --> M5
  M5 -- investigation task per sleeve --> M6[M6 Stock picker]
  M6 -- ranked candidates --> M7[M7 Fundamental and valuation]
  M7 -- suggested sub-portfolio --> M5
  M1 -- 10y yield, credit spreads --> M7
  M8[M8 Catalyst and risk monitor] -- reopens thesis --> M7
```

- **M1 to M4 into M5:** cycle phase, sentiment, sector ranking and active themes set the sector over- and underweights, the cash level and which sleeves exist, within the investor profile's limits.
- **M5 to M6:** each sleeve becomes an investigation task with its sector, theme or mandate, size and limits.
- **M6 to M7:** candidates are judged on business quality and price together; only names that pass both make the sub-portfolio.
- **M7 back to M5:** the suggested sub-portfolio returns for review against limits, overlap between sleeves and total exposure.
- **M1 to M7:** the 10-year yield and credit spreads set the DCF discount rate, so a rate move re-prices every fair value at once.
- **M8 to M7:** an event (earnings miss, insider selling, guidance cut) reopens the thesis; a broken thesis frees budget back to M5.

## Data sources

Free official sources cover macro, filings and most sentiment inputs, and v1 uses free sources only. Vendor names are candidates from memory and 2026 API roundups ([Alpha Vantage review](https://www.alphavantage.co/best_stock_market_api_review), [GitHub comparison](https://github.com/financialdatanet/financial-data-api-comparison)); terms not yet checked.

| Source | Cost | Feeds modules | Notes |
| --- | --- | --- | --- |
| FRED (St. Louis Fed) | Free API | M1, M2, M3 | Most macro, rates, spreads, NFCI in one place |
| BLS, BEA, US Treasury | Free | M1, M8 | Primary sources behind FRED; release calendars |
| SEC EDGAR (XBRL, full-text search, filings feed) | Free API | M4, M6, M7, M8 | Official financials, 8-K, Form 4; needs cleaning |
| CNN Fear and Greed | Free web | M2 | Reference sentiment reading; no official API **(guess)** |
| CBOE, AAII, FINRA | Free, mostly weekly | M2, M8 | VIX, put/call, survey, short interest |
| FactSet Earnings Insight | Free weekly PDF | M2, M3 | Index and sector forward EPS, P/E, revisions |
| Market data API free tier (Financial Modeling Prep, Tiingo, EODHD, Alpha Vantage, Massive) | Free tier | M3, M6, M7 | Prices and ratios; free-tier limits may bind on 500 stocks **(guess)** |
| News API | Free tier | M4, M8 | Event detection and theme signals |
| Google Trends | Free, unofficial access | M4 | Early theme interest |
| Consensus estimates, transcripts feed | Paid | M7 | Deferred while v1 is free-only |

## Open questions

Decided so far: web dashboard, free data only, S&P 500 universe, three investor profiles, Claude proposes themes, CNN Fear and Greed as the sentiment reference, alerts only for major macro changes, no technical analysis, no tracking of real holdings.

- [ ] **Profile numbers:** weights and limits for each profile, discussed in the weights doc.
- [ ] **Fear and Greed access:** scrape, or enter the reading by hand each week?
- [ ] **Alert channel:** email, Slack, or on the dashboard only?
- [ ] **Free-tier limits:** if a free market data API can't cover 500 stocks, is a slower weekly refresh acceptable?
- [ ] **Holdings later:** if real-portfolio monitoring is added one day, should it be a separate tool?

**Guesses made in this draft:** no options, shorting or leverage; review cadence; all profile numbers; per-sector driver lists; classifier thresholds.

## Suggested next steps

Start with the market layer, because it runs entirely on free data and is useful on its own.

1. Build M1 and M2 as the first page of the web dashboard, led by the cycle verdict.
2. Backtest the classifier rules against past recessions.
3. Add M3 sector trackers and a first M5 with the three profiles: sector over- and underweights only, no stock picking yet.
4. Add M7 for a handful of S&P 500 names, using SEC EDGAR data.
5. Connect M5 to M6 so each sleeve issues an investigation task.
6. Add M4 themes (for theme sleeves) and M8.
