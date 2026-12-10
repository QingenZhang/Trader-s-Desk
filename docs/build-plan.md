# Trader's desk: build plan v0.1

Dec 10, 2026 · Troy · Exported from the [original Claude Doc](https://claude.ai/artifact/X1aKA4ENb1J2iKL9nLSQCF). This file is now the source of truth; change it through pull requests.

## Summary

Build the desk as one Python project: scheduled jobs pull free data into a local DuckDB database, each module is a small engine that reads the database and writes its verdict back, and a Streamlit web dashboard shows the verdicts. Build it in seven phases that follow the spec's own order, so each phase ends in something Troy can use: the market page first, a sector allocation next, then stock research, and themes and catalysts last.

- **Recommended stack:** Python, DuckDB, Streamlit, scheduled runs on Troy's machine first, the Claude API for the written parts (theme proposals, moat drafts, theses, the weekly digest).
- **Biggest data risks:** CNN Fear and Greed has no API; free price APIs may cap 500 daily symbols; forward earnings estimates are not free. Each has a fallback below.
- **One conflict to settle:** the Claude API is paid per use, which sits uneasily with "free data only". The cheap alternative is to run those steps by hand in a Claude chat. See Open questions.
- Phase sizes are **(guess)**, assuming Claude Code writes the code and Troy reviews each phase.

Spec: [Trader's desk: v0.1 spec](spec.md). Rules this plan builds on: [Macro cycle classifier](macro-cycle-classifier.md) and [Investor profile weights](investor-profile-weights.md).

## Architecture and tech stack

The system has four parts that only talk through the database: ingest jobs, module engines, the dashboard, and an alert sender. That keeps each module testable on its own and lets the dashboard be swapped later without touching the logic.

```mermaid
flowchart LR
  S[Free sources: FRED, SEC EDGAR, Treasury, CNN, prices API] --> I[Ingest jobs]
  I --> DB[(DuckDB point-in-time store)]
  DB --> E[Module engines M1 to M8]
  E -- verdict records --> DB
  DB --> D[Streamlit dashboard]
  DB --> A[Alert sender]
```

Engines never call each other directly: M5 reads M1 to M4's verdicts from the store, and M7 writes its sub-portfolio back for M5 to review.

**Shared foundation every module uses:**

- **Universe table:** S&P 500 members with GICS sector and industry, ticker-to-CIK map from SEC's `company_tickers.json`, refreshed weekly. Member list from the SPY holdings file or Wikipedia's constituents page **(guess: verify which is reliable)**.
- **Point-in-time storage:** every value is stored with the date it was known, so backtests never use data that was not yet published.
- **History and percentile helper:** one function that returns a series, its 10 or 20-year percentile and a sparkline, used by every card (the spec's "every number shows its history" rule).
- **Verdict record:** each engine writes the same shape (module, date, verdict text, evidence list, confidence), so the dashboard and alerts treat all modules alike.

| Choice | Recommended | Alternatives | Why the recommendation |
| --- | --- | --- | --- |
| Language | Python | TypeScript | Best free libraries for FRED, EDGAR XBRL, pandas and backtesting |
| Data store | DuckDB file plus Parquet | SQLite; Postgres (Neon free tier) | Fast analytics on 500 stocks x decades, zero setup; move to Postgres only if the dashboard is hosted |
| Dashboard | Streamlit | FastAPI + Next.js; Plotly Dash | Python-only, a working page in days; Next.js looks better but roughly doubles front-end work **(guess)** |
| Scheduling and hosting | Cron on Troy's machine, dashboard on localhost | GitHub Actions cron + hosted Streamlit; a small paid VPS | No hosting decisions until the tool proves useful; revisit in Phase 6 |
| Prices | Tiingo free tier, end-of-day | Financial Modeling Prep, EODHD, Alpha Vantage free tiers; yfinance (unofficial) | Tiingo covers end-of-day history for US stocks; exact free limits not verified **(guess)** |
| Fundamentals | SEC EDGAR `companyfacts.zip`, nightly | Market data API ratios | Official, free, all 500 companies in one download; needs cleaning of XBRL tags |
| Written analysis | Claude API (Sonnet for drafts, Opus for theses) | Manual: run prompts in a Claude chat and paste results | Repeatable and scheduled, but paid per use (see Open questions) |
| Charts | Plotly | Altair | Interactive, works in Streamlit and any later front end |

SEC's [EDGAR APIs page](https://www.sec.gov/search-filings/edgar-application-programming-interfaces?ref=edgartools.io) confirms no API key is needed and bulk files are republished nightly around 3 a.m. ET.

## Build order

Seven phases, market layer first, because it runs entirely on free official data and is useful before any stock is picked. Each phase ends at a gate Troy checks before the next one starts. Sizes are S (about a week), M (two to three weeks), L (four or more) **(guess)**.

1. **Phase 0, Foundation (S):** project skeleton, universe table, point-in-time store, history helper, FRED and EDGAR ingest. Gate: the S&P 500 list, sectors and 20 years of FRED series load with one command.
2. **Phase 1, Market page (M):** M1 dashboard with the cycle classifier as headline, M2 sentiment and valuation. Gate: Troy reads the page weekly for two weeks and finds the verdicts sensible.
3. **Phase 2, Classifier backtest (S):** run the rules month by month from 1970 on ALFRED vintages. Gate: the pass bar in the classifier doc is met, or thresholds are changed and Troy approves.
4. **Phase 3, Sectors and first allocation (M):** M3 sector trackers, M5 v1 with the three profiles producing sector weights, sleeves and cash only. Gate: switching profile changes the allocation exactly as the weights doc says.
5. **Phase 4, Company pages (L):** M7 for 10 hand-picked names, then all 500. Gate: Troy spot-checks 10 companies against their 10-Ks and the numbers match.
6. **Phase 5, Full model portfolio (M):** M6 screener, M5 investigation tasks and the M7-to-M5 review loop. Gate: one click produces a complete model portfolio within every profile limit.
7. **Phase 6, Themes, catalysts, alerts (L):** M4 theme identifier, M8 monitor, macro alerts, hosting decision. Gate: Claude proposes at least three themes Troy finds credible, and a test alert arrives on the chosen channel.

## Module plans

Each module below lists how it is built, its data, what it needs first, the real choices, and milestones with the test that says a milestone is done.

### M1 Macro dashboard (Phase 1)

A rules engine, not a model: it applies the classifier doc's thresholds to FRED data monthly and writes the phase, regime, rule checklist and confidence.

- **Approach:** a nightly FRED pull of about 25 series; the classifier runs after each jobs report, with a weekly early-warning check on claims, spreads and the curve. Rules live in a config file so thresholds change without code changes.
- **Data:** FRED API (free key) for all series in the classifier table; ISM PMI typed in monthly from ISM's release, since it is no longer on FRED; ALFRED vintages for the backtest.
- **Depends on:** Phase 0 foundation only.
- **Choice, market-implied rate path:** (a) 2-year Treasury minus fed funds as a proxy, (b) scrape CME FedWatch, (c) leave it out. **Recommend (a):** free, on FRED, stable; FedWatch scraping breaks easily.

| Milestone | Done when |
| --- | --- |
| M1.1 Series loaded | All classifier inputs load with history from 1970 where it exists, and each shows its percentile |
| M1.2 Classifier live | Today's verdict prints as "phase, regime, n of m rules, months in phase" and matches a hand check |
| M1.3 Backtest (Phase 2) | Flags each NBER recession since 1970 within 3 months, at most one false signal per decade |
| M1.4 Headline page | The dashboard opens on the verdict, rule checklist, past-phase strip and indicator charts |

### M2 Market sentiment tracker (Phase 1)

One headline reading (CNN Fear and Greed) plus supporting indicators and market valuation, each shown against its own history.

- **Approach:** daily pull of the Fear and Greed reading, VIX and put/call; weekly AAII; breadth (share of S&P 500 above its 200-day average) computed from the price store; valuation computed bottom-up.
- **Data:** CNN page (unofficial), FRED for VIX (`VIXCLS`) **(guess: verify ID)**, CBOE for put/call, AAII weekly survey, Shiller's CAPE file, Tiingo prices for breadth.
- **Depends on:** Phase 0; price ingest for breadth.
- **Choice, Fear and Greed access:** (a) scrape CNN's page or the JSON its chart loads, with a manual-entry box as fallback, (b) manual weekly entry only, (c) rebuild the index from its seven public inputs. **Recommend (a) with fallback:** cheap and daily; the community scrapers (for example [fear-greed-index on PyPI](https://pypi.org/project/fear-greed-index)) show it works, but that package was last released in 2022, so expect breakage.
- **Choice, forward P/E:** consensus estimates are not free. (a) Use trailing P/E and earnings yield computed from EDGAR and prices, (b) type in FactSet Earnings Insight's weekly forward P/E. **Recommend (a) as the stored series, (b) as an optional weekly note.**

| Milestone | Done when |
| --- | --- |
| M2.1 Readings in | Fear and Greed, VIX, put/call, AAII spread and breadth update on schedule; a missed scrape shows a warning, not a blank |
| M2.2 Valuation | S&P 500 trailing P/E, CAPE and equity risk premium shown with 20-year percentile |
| M2.3 Verdict | Card reads like "Greed, valuation 85th percentile" with the evidence beneath |

### M3 Sector trackers (Phase 3)

Eleven sector cards and a ranking table, built from sector ETF prices and bottom-up sector earnings.

- **Approach:** relative returns of the 11 SPDR sector ETFs versus SPY over 1, 3, 6 and 12 months; sector trailing P/E and EPS growth aggregated from member companies' EDGAR data; a score combining relative strength, earnings growth and valuation percentile ranks the sectors.
- **Data:** Tiingo ETF prices; EDGAR fundamentals (shared with M7); FRED for sector drivers such as oil and the yield curve.
- **Depends on:** Phase 0, price ingest, the EDGAR fundamentals pipeline (an early slice of M7's work).
- **Choice, earnings data:** (a) bottom-up from EDGAR, trailing only, (b) FactSet weekly PDF for forward revisions. **Recommend (a)**, since it is automatic and consistent; add (b) by hand if forward revisions turn out to matter.
- Sector drivers stay one to three per sector, as in the spec **(guess)**, shown as small charts without driving the score at first.

| Milestone | Done when |
| --- | --- |
| M3.1 Performance | Ranking table of 11 sectors with relative returns updates weekly |
| M3.2 Earnings and valuation | Each card shows sector EPS growth and P/E percentile; totals reconcile to the index within a few percent |
| M3.3 Verdict | Each sector gets a label such as "leading, earnings-backed" from written rules, and M5 can read the rank |

### M4 Theme identifier (Phase 6)

Claude reads filings and news on a monthly cycle, proposes themes as structured records, and Troy approves which become active.

- **Approach:** count theme keywords across 10-K and 10-Q text and 8-K press releases by quarter to spot rising topics; Claude groups them into theme proposals with thesis, stage, indicators and beneficiaries; Troy clicks Approve or Reject on the dashboard; exposure per company is estimated from segment disclosures, with Claude's reasoning shown.
- **Data:** SEC EDGAR full-text search and filing text, thematic ETF holdings files, Google Trends (unofficial, via pytrends **(guess: may be blocked)**), a news API free tier.
- **Depends on:** M7's EDGAR text pipeline; the Claude API; M5 must accept theme sleeves.
- **Choice, how proposals are made:** (a) keyword trend counts plus Claude summarising, (b) Claude alone from news and filings each month, (c) Troy names themes and Claude only maps exposure. **Recommend (a):** the counts give evidence Troy can check, which suits the "show the evidence" principle.

| Milestone | Done when |
| --- | --- |
| M4.1 Signal counts | Keyword frequency by quarter across S&P 500 filings for a seed list of 20 topics |
| M4.2 Proposals | Claude proposes 3 to 8 themes a month, each with evidence links; Troy can approve or reject |
| M4.3 Exposure baskets | Each active theme lists 5 to 20 exposed companies with an estimated revenue share and a confidence level |

### M5 Portfolio constructor (Phase 3, completed in Phase 5)

A deterministic rules engine that turns the market verdicts and the chosen profile into sector weights, sleeves and investigation tasks, then reviews what the stock layer sends back.

- **Approach:** start from S&P 500 sector weights; tilt each sector by its M3 rank within the profile's maximum deviation; apply the cycle phase shifts to the sleeve mix and cash from the weights doc; split each sector budget into sleeves; emit one investigation task per sleeve. In Phase 5, check returned sub-portfolios for position caps, sleeve overlap and total exposure, and trim or send back.
- **Data:** M1, M2, M3, M4 verdict records; profile settings from a config file mirroring the weights doc; S&P 500 sector weights computed from market caps (EDGAR shares outstanding times price).
- **Depends on:** M1 and M3 for v1; M6 and M7 for the review loop; M4 for theme sleeves (until then the theme share goes to core).
- **Choice, how tilts are set:** (a) fixed rules from rank to tilt, (b) an optimiser (for example mean-variance with limits), (c) Claude proposes tilts and explains. **Recommend (a):** transparent, matches the spec's "rules anyone can check", and easy to test; an optimiser can come later.
- **Choice, M2 input:** the weights doc leaves open whether extreme Fear and Greed moves cash. Build it as an off-by-default setting.

| Milestone | Done when |
| --- | --- |
| M5.1 Sector allocation | For each profile, a table of 11 sector weights plus cash that sums to 100% and stays within limits |
| M5.2 Sleeves and tasks | Each sleeve becomes a task like "12% tech, theme sleeve, 3 to 5 names, max 4% each" |
| M5.3 Review loop | A sub-portfolio that breaks a cap is trimmed or returned with the reason, and the final portfolio passes every limit |
| M5.4 Explanation | Every weight on the page links to the rule and input that set it |

### M6 Stock picker (Phase 5)

A factor screener over the 500 names: hard filters first, then a weighted composite of quality, value, growth and income scores.

- **Approach:** compute factor inputs from EDGAR data and prices; convert each to a 0 to 100 percentile within the S&P 500 (and within sector, shown side by side); apply the task's filters; rank by the profile's weights; pass the top candidates to M7.
- **Data:** EDGAR fundamentals and Tiingo prices (both shared with M7).
- **Depends on:** M7's fundamentals pipeline; M5 tasks.
- **Choice, percentile basis:** (a) across the whole S&P 500, (b) within sector. **Recommend computing both and ranking on (b)** for sector sleeves, since banks and software are not comparable on ROIC or debt.

| Milestone | Done when |
| --- | --- |
| M6.1 Factor scores | All 500 names have four scores; a spot check of 10 matches hand calculation |
| M6.2 Task screen | Given a task, returns a ranked list with filter reasons for excluded names |
| M6.3 Handoff | Each candidate opens its M7 page in one click |

### M7 Fundamental and valuation analyzer (Phase 4)

The largest module: a cleaned financial history per company from EDGAR, a scorecard, three valuation methods, and a written thesis Claude drafts and Troy edits.

- **Approach:** parse `companyfacts.zip` nightly into a standard set of line items (revenue, operating income, FCF, debt, shares and so on), mapping the several XBRL tags companies use for each; compute margins, ROIC, growth and earnings-quality ratios; value with multiples versus own 10-year range and sector peers, a three-case DCF and a reverse DCF; discount rate = M1's 10-year yield plus an equity premium plus a credit-spread adjustment; Claude drafts the moat section and thesis from the latest 10-K, with breaking conditions that M8 watches.
- **Data:** SEC EDGAR XBRL facts and 10-K text; Tiingo prices; M1 rates.
- **Depends on:** Phase 0; M1 for the discount rate; Claude API for written parts.
- **Choice, XBRL cleaning:** (a) write our own tag mapping, (b) use an open-source library such as edgartools **(guess: check licence and quality)**. **Recommend (b) to start, (a) for tags it misses.**
- **Choice, DCF growth inputs without consensus:** (a) bear, base and bull from the company's own 3, 5 and 10-year history, (b) Troy enters assumptions per company. **Recommend (a) as default with (b) as an override**, so all 500 get a value and key holdings get judgement.

| Milestone | Done when |
| --- | --- |
| M7.1 Clean financials | 10 test companies' 10-year revenue, operating income and FCF match their 10-Ks within 1% |
| M7.2 Scorecard | Growth, profitability, balance sheet and earnings-quality scores for all 500 names |
| M7.3 Valuation | Fair-value range and buy-below price for all 500, recomputed when the 10-year yield moves |
| M7.4 Thesis | Claude-drafted moat and thesis with breaking conditions for each candidate; Troy's edits are kept across reruns |
| M7.5 Sub-portfolio | Given ranked candidates, M7 returns names passing both quality and price, with suggested weights, to M5 |

### M8 Catalyst and risk monitor (Phase 6)

A nightly scan of EDGAR filings and calendars for names in the model portfolio and watchlist, summarised in a weekly digest.

- **Approach:** poll EDGAR submissions for 8-K, Form 4, NT 10-K (late filing) and auditor change items; compute insider net buying; pull FINRA short interest twice a month; check M7 breaking conditions after each earnings filing; Claude writes the weekly digest. Macro alerts come from M1's rules, sent through the alert channel.
- **Data:** SEC EDGAR submissions API, FINRA short interest files, Federal Reserve and BLS release calendars, a news API free tier.
- **Depends on:** M7 theses and breaking conditions; M5 model portfolio; alert channel decision.
- **Choice, earnings dates:** free sources are patchy. (a) infer from each company's past filing dates, (b) a market data API's calendar endpoint if the free tier has it. **Recommend (a) first**, since it needs no new source.

| Milestone | Done when |
| --- | --- |
| M8.1 Filing feed | Any 8-K, Form 4 or late filing for a watched name appears on the dashboard within a day |
| M8.2 Risk flags | Auditor change, restatement, dilution over a set level and broken thesis conditions raise a flag |
| M8.3 Digest and alerts | Weekly digest on the dashboard; a test macro alert reaches the chosen channel |

## Open questions and risks

Three decisions are needed before the phases that use them; the rest are risks with a fallback already planned.

**Decisions for Troy**

- [ ] Claude API cost: pay per use for theme proposals, theses and the digest (likely a few dollars a month at this scale **(guess)**), or run those prompts by hand in a Claude chat? Needed by Phase 4.
- [ ] Hosting: keep the dashboard on Troy's machine, or host it so it opens from any device? Needed by Phase 6.
- [ ] Alert channel: email, Slack, or dashboard only? Needed by Phase 6.

**Risks and fallbacks**

| Risk | Effect | Fallback |
| --- | --- | --- |
| CNN changes its page or blocks scraping | M2 headline goes blank | Manual weekly entry box; later, rebuild the index from its public inputs |
| Free price API caps daily calls below 500 symbols | Stale prices for breadth and valuations | Stagger updates across the week (the spec allows a weekly refresh), or switch to another free tier |
| No free consensus estimates | No forward P/E or estimate revisions | Trailing measures from EDGAR; optional weekly FactSet numbers typed in |
| Survivorship bias in backtests | Factor and profile tests look better than reality | Store index membership history from now on; treat earlier backtests as rough |
| XBRL tags differ across companies | Wrong ratios for some names | Library mapping plus a 10-company reconciliation test that runs on every change |
| Classifier thresholds are guesses | Wrong phase drives the allocation | Phase 2 backtest gate before M5 uses the phase |

Guesses in this plan: phase sizes, Tiingo's free limits, the VIX series ID, Google Trends access, edgartools quality, and Claude API cost.
