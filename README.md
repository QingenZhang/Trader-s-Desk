# Trader-s-Desk
A system that feeds the trader everything they need for informed decisions

## How the modules connect

Information flows down through three layers: the market layer says how aggressive to be and where to look, the portfolio constructor turns that into sector budgets and sleeves, and the stock layer fills each sleeve with names. This chart is copied from [docs/spec.md](docs/spec.md#how-the-modules-connect), which stays the source of truth.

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

See [docs/README.md](docs/README.md) for the full spec and design docs.
